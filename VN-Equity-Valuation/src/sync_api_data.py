"""
Module kéo dữ liệu độc lập (sync_api_data.py) — TÁCH BIỆT HOÀN TOÀN với Valuation Engine!
Phân tầng dữ liệu:
  1. API_LIVE: Kéo giá cổ phiếu, số cổ phiếu lưu hành, Beta từ Vietcap IQ + số dư kế toán động
     từ Data Contract Bridge của VAS-Forensic-Risk (gồm cả kỳ Quý mới nhất).
  2. API_WEB_DRAFT: Nạp giả định ngoài BCTC (quỹ đất/NSA/giá bán KDH, Backlog CTD...) kèm trích dẫn
     vào cột AI_Proposed_Value thông qua cơ chế Non-destructive Delta Sync (KHÔNG ghi đè Locked_Value).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.bridge_loader import load_forensic_contract
from src.config import (
    DATA_ROOM_DIR,
    MAX_MARKET_DATA_AGE_DAYS,
    DEFAULT_ERP,
    DEFAULT_RF_RATE,
    DEFAULT_TAX_RATE,
    DEFAULT_TERMINAL_G,
    SECTOR_BOT_INFRA,
    SECTOR_REAL_ESTATE,
)
from src.staging_manager import (
    apply_delta_sync_assumptions,
    apply_delta_sync_projects,
    load_staging,
    save_staging,
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Origin": "https://iq.vietcap.com.vn",
    "Referer": "https://iq.vietcap.com.vn/",
}


def fetch_market_live_vietcap(symbol: str, timeout: int = 15) -> dict[str, Any]:
    """
    Kéo giá cổ phiếu, số cổ phiếu lưu hành (triệu CP), Beta và Market Cap từ Vietcap IQ API.
    Tích hợp Corporate Action Guard: so chéo (price * shares) vs API marketCap; lệch > 5% -> gắn cờ cảnh báo.
    """
    sym = symbol.upper().strip()
    out: dict[str, Any] = {
        "symbol": sym,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "Vietcap IQ API",
        "current_price_vnd": None,
        "shares_outstanding_mn": None,
        "beta": None,
        "api_market_cap_bn": None,
        "calc_market_cap_bn": None,
        "statutory_shares_mn": None,
        "treasury_shares_cost_bn": None,
        "share_mismatch_pct": 0.0,
        "shares_overridden": False,
        "corporate_action_warning": False,
        "corporate_action_note": "",
    }
    try:
        url = f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{sym}"
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json().get("data", {}) if isinstance(resp.json(), dict) else {}
            price = data.get("currentPrice") or data.get("closePrice") or data.get("price")
            shares = data.get("numberOfSharesMktCap") or data.get("outstandingShare") or data.get("listedShare")
            beta = data.get("beta") or data.get("beta5Y") or data.get("beta2Y")
            mkt_cap_raw = data.get("marketCap") or data.get("marketCapVnd")
            if price is not None:
                out["current_price_vnd"] = float(price)
            if shares is not None:
                sh = float(shares)
                out["shares_outstanding_mn"] = round(sh / 1e6, 2) if sh > 1e5 else round(sh, 2)
            if beta is not None:
                out["beta"] = round(float(beta), 2)
            if mkt_cap_raw is not None:
                mc = float(mkt_cap_raw)
                out["api_market_cap_bn"] = round(mc / 1e9, 2) if mc > 1e8 else round(mc, 2)
            if out["current_price_vnd"] and out["shares_outstanding_mn"]:
                out["calc_market_cap_bn"] = round(out["current_price_vnd"] * out["shares_outstanding_mn"] / 1000.0, 2)
    except Exception as exc:
        out["error"] = str(exc)

    d = DATA_ROOM_DIR / sym
    d.mkdir(parents=True, exist_ok=True)
    with (d / "market_live.json").open("w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return out


def load_market_live_cache(symbol: str) -> dict[str, Any]:
    p = DATA_ROOM_DIR / symbol.upper().strip() / "market_live.json"
    if p.exists():
        with p.open("r", encoding="utf-8") as f:
            data = json.load(f)
        try:
            fetched = datetime.strptime(data.get("fetched_at", ""), "%Y-%m-%d %H:%M:%S")
            data["market_data_age_days"] = max(0, (datetime.now() - fetched).days)
            data["stale_market_data"] = data["market_data_age_days"] > MAX_MARKET_DATA_AGE_DAYS
            if data["stale_market_data"]:
                data["stale_warning_note"] = (
                    f"Dữ liệu thị trường đã cũ: cập nhật lúc {data.get('fetched_at')} "
                    f"({data['market_data_age_days']} ngày trước; ngưỡng {MAX_MARKET_DATA_AGE_DAYS} ngày)."
                )
            else:
                data["stale_warning_note"] = ""
        except (TypeError, ValueError):
            pass
        return data
    return {}


def load_web_draft_seed_info(symbol: str) -> dict[str, Any]:
    """Return optional freshness and verification metadata from the web seed."""
    seed_path = DATA_ROOM_DIR / symbol.upper().strip() / "raw_docs" / "web_draft_seed.json"
    defaults: dict[str, Any] = {"as_of_date": None, "verified": False, "source_note": ""}
    if not seed_path.exists():
        return defaults
    try:
        with seed_path.open("r", encoding="utf-8") as f:
            metadata = json.load(f).get("metadata", {})
        return {**defaults, **{key: metadata.get(key, default) for key, default in defaults.items()}}
    except (OSError, json.JSONDecodeError, AttributeError, TypeError):
        return defaults


def _load_web_draft_seeds(symbol: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Đọc file web_draft_seed.json trong data_room/<SYMBOL>/raw_docs/ (nếu có) —
    thiết kế hoàn toàn Data-driven, không hardcode mã cổ phiếu vào engine.
    """
    seed_path = DATA_ROOM_DIR / symbol.upper().strip() / "raw_docs" / "web_draft_seed.json"
    if not seed_path.exists():
        return [], []
    with seed_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("assumptions", []), data.get("projects", [])


def sync_company_data(symbol: str, fetch_live_api: bool = True) -> dict[str, Any]:
    """
    Chạy đồng bộ 2 tầng (API_LIVE + API_WEB_DRAFT) vào assumptions_staging.xlsx
    bằng Non-destructive Delta Sync (TUYỆT ĐỐI KHÔNG GHI ĐÈ Locked_Value).
    """
    sym = symbol.upper().strip()
    contract = load_forensic_contract(sym)
    sector = contract["sector"]
    fg = contract["forensic_gate"]
    acc = contract["dynamic_accounting"]

    mkt = fetch_market_live_vietcap(sym) if fetch_live_api else load_market_live_cache(sym)
    q_lbl = acc.get("latest_quarter_label", f"FY{contract['fiscal_year']}")

    # Ưu tiên số liệu quý mới nhất cho các biến kế toán động (CĐKT), dùng quarter_effective_cash_bn đã qua chốt chặn chống trừ kép
    ta_live = acc.get("quarter_total_assets_bn") or acc.get("total_assets_bn", 0.0)
    cash_live = (
        acc.get("quarter_effective_cash_bn")
        if acc.get("quarter_effective_cash_bn") is not None
        else (acc.get("quarter_cash_core_bn") or acc.get("effective_cash_bn", 0.0))
    )
    debt_live = acc.get("quarter_total_debt_bn") or acc.get("total_debt_bn", 0.0)
    eq_live = acc.get("quarter_equity_bn") or acc.get("equity_bn", 0.0)
    nci_live = acc.get("quarter_nci_bn") if acc.get("quarter_nci_bn") is not None else acc.get("non_controlling_interest_bn", 0.0)
    inv_live = acc.get("quarter_project_inventory_bn") or acc.get("project_inventory_bn", 0.0)
    adv_live = acc.get("quarter_customer_advances_bn") or acc.get("customer_advances_bn", 0.0)
    recv_live = acc.get("quarter_trade_and_poc_recv_bn") or acc.get("trade_and_poc_recv_bn", 0.0)
    other_recv_live = acc.get("quarter_other_and_loan_recv_bn") or acc.get("other_and_loan_recv_bn", 0.0)
    prov_live = acc.get("bad_debt_provision_bn", 0.0) or 0.0

    # --- CORPORATE ACTION GUARD BẰNG VỐN ĐIỀU LỆ VAS (MÃ 411) ---
    statutory_shares_mn = float(acc.get("statutory_shares_mn") or 0.0)
    treasury_cost_bn = float(acc.get("quarter_treasury_shares_cost_bn") or 0.0)
    api_shares_mn = mkt.get("shares_outstanding_mn")
    shares_proposal = api_shares_mn
    shares_cite = f"Vietcap IQ Live ({mkt.get('fetched_at', '')})"
    mkt["statutory_shares_mn"] = round(statutory_shares_mn, 2) if statutory_shares_mn > 0 else None
    mkt["treasury_shares_cost_bn"] = round(treasury_cost_bn, 2)
    mkt["shares_overridden"] = False
    mkt["corporate_action_warning"] = False
    mkt["block_auto_approve_shares"] = False
    mkt["corporate_action_severe"] = False
    mkt["share_mismatch_pct"] = 0.0
    mkt["corporate_action_note"] = ""
    price = mkt.get("current_price_vnd")
    market_cap = mkt.get("api_market_cap_bn")
    implied_shares_mn = round(float(market_cap) * 1000.0 / float(price), 2) if market_cap and price and float(price) > 0 else None
    mkt["implied_shares_mn"] = implied_shares_mn
    if shares_proposal is None and implied_shares_mn is not None:
        shares_proposal = implied_shares_mn
        shares_cite = f"Implied shares = Market Cap / Price ({mkt.get('fetched_at', '')})"
    legs = [("API shares", api_shares_mn), ("Implied shares", implied_shares_mn), ("VAS 411/10", statutory_shares_mn or None)]
    valid_legs = [(name, float(value)) for name, value in legs if value is not None and float(value) > 0]
    mismatches = []
    max_diff = 0.0
    for i, (name_a, value_a) in enumerate(valid_legs):
        for name_b, value_b in valid_legs[i + 1:]:
            diff = abs(value_a - value_b) / max(value_a, value_b)
            max_diff = max(max_diff, diff)
            if diff > 0.05:
                mismatches.append(f"{name_a} vs {name_b}: {diff:.1%}")
    if mismatches:
        severe = max_diff > 0.40
        mkt["share_mismatch_pct"] = round(max_diff, 4)
        mkt["corporate_action_warning"] = True
        mkt["block_auto_approve_shares"] = True
        mkt["corporate_action_severe"] = severe
        values = "; ".join(f"{name}={float(value):,.2f}M" if value is not None else f"{name}=thiếu" for name, value in legs)
        mkt["corporate_action_note"] = (
            f"[DATA_WARNING: Corporate Action Guard 3 chân] {values}. Lệch: "
            + "; ".join(mismatches)
            + (" [NGHIÊM TRỌNG >40%]" if severe else "")
            + ". Không tự động khóa số cổ phiếu; cần xác minh thủ công."
        )

    # Persist three-leg cross-check without replacing API shares with charter capital.
    d_sym = DATA_ROOM_DIR / sym
    d_sym.mkdir(parents=True, exist_ok=True)
    with (d_sym / "market_live.json").open("w", encoding="utf-8") as f:
        json.dump(mkt, f, ensure_ascii=False, indent=2)

    proposals: list[dict[str, Any]] = [
        # --- TẦNG API_LIVE (Thị trường & Kế toán động) ---
        {
            "Param_Key": "current_price_vnd",
            "Param_Label": "Giá cổ phiếu hiện tại",
            "Category": "Thị trường (API_LIVE)",
            "Data_Tier": "API_LIVE",
            "Unit": "VND/CP",
            "Proposed_Value": mkt.get("current_price_vnd"),
            "Source_Citation": f"Vietcap IQ Live ({mkt.get('fetched_at', '')})",
        },
        {
            "Param_Key": "shares_outstanding_mn",
            "Param_Label": "Số cổ phiếu lưu hành",
            "Category": "Thị trường (API_LIVE)",
            "Data_Tier": "API_LIVE",
            "Unit": "Triệu CP",
            "Proposed_Value": shares_proposal,
            "Source_Citation": shares_cite,
        },
        {
            "Param_Key": "total_assets_bn",
            "Param_Label": f"Tổng tài sản ({q_lbl} — Mã 270)",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(ta_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "beta",
            "Param_Label": "Hệ số Beta cổ phiếu",
            "Category": "Thị trường (API_LIVE)",
            "Data_Tier": "API_LIVE",
            "Unit": "x",
            "Proposed_Value": mkt.get("beta") or 1.05,
            "Source_Citation": f"Vietcap IQ Live / Mặc định 1.05 ({mkt.get('fetched_at', '')})",
        },
        {
            "Param_Key": "cash_bn",
            "Param_Label": f"Tiền & ĐTNH khả dụng ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(cash_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "total_debt_bn",
            "Param_Label": f"Tổng nợ vay ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(debt_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "equity_bn",
            "Param_Label": f"Tổng Vốn chủ sở hữu ({q_lbl} — Mã 400)",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(eq_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "non_controlling_interest_bn",
            "Param_Label": f"Lợi ích cổ đông không kiểm soát — NCI ({q_lbl} — Mã 429)",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(nci_live or 0.0), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl} — Mã 429)",
        },
        {
            "Param_Key": "project_inventory_bn",
            "Param_Label": f"Hàng tồn kho dự án ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(inv_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "customer_advances_bn",
            "Param_Label": f"Người mua trả tiền trước ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(adv_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "trade_and_poc_recv_bn",
            "Param_Label": f"Phải thu KH & Tiến độ HĐXD ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(recv_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "other_and_loan_recv_bn",
            "Param_Label": f"Phải thu khác & Cho vay / BCC ({q_lbl})",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(other_recv_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge ({q_lbl})",
        },
        {
            "Param_Key": "bad_debt_provision_bn",
            "Param_Label": f"Dự phòng phải thu khó đòi (FY{contract['fiscal_year']} — Mã 137+219)",
            "Category": "Kế toán động (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ VND",
            "Proposed_Value": round(float(prov_live), 2),
            "Source_Citation": f"VAS-Forensic-Risk Bridge (FY{contract['fiscal_year']})",
        },
        {
            "Param_Key": "receivables_haircut_pct",
            "Param_Label": "Khấu trừ phần phải thu vượt ngưỡng / rủi ro (Forensic)",
            "Category": "Forensic Gate (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ lệ (0.15 = 15%)",
            "Proposed_Value": float(fg["asset_haircuts"]["receivables_haircut_pct"]),
            "Source_Citation": f"VAS-Forensic-Risk Gate (Score={fg['forensic_score']})",
        },
        # --- THAM SỐ CHI PHÍ VỐN (WACC) & FORENSIC PREMIUM ---
        {
            "Param_Key": "rf_rate",
            "Param_Label": "Lãi suất phi rủi ro (TPCP 10Y VN)",
            "Category": "Chi phí vốn (WACC)",
            "Data_Tier": "ANALYST_INPUT",
            "Unit": "Tỷ lệ (0.032 = 3.2%)",
            "Proposed_Value": DEFAULT_RF_RATE,
            "Source_Citation": "knowledge_base/macro_policy_notes.md",
        },
        {
            "Param_Key": "erp",
            "Param_Label": "Phần bù rủi ro vốn cổ phần (ERP VN)",
            "Category": "Chi phí vốn (WACC)",
            "Data_Tier": "ANALYST_INPUT",
            "Unit": "Tỷ lệ (0.075 = 7.5%)",
            "Proposed_Value": DEFAULT_ERP,
            "Source_Citation": "knowledge_base/macro_policy_notes.md",
        },
        {
            "Param_Key": "cost_of_debt_pretax",
            "Param_Label": "Chi phí nợ vay trước thuế (Kd)",
            "Category": "Chi phí vốn (WACC)",
            "Data_Tier": "ANALYST_INPUT",
            "Unit": "Tỷ lệ (0.09 = 9.0%)",
            "Proposed_Value": 0.09,
            "Source_Citation": "Mặt bằng lãi suất vay DN BĐS/XD VN 2026",
        },
        {
            "Param_Key": "tax_rate",
            "Param_Label": "Thuế suất TNDN",
            "Category": "Chi phí vốn (WACC)",
            "Data_Tier": "ANALYST_INPUT",
            "Unit": "Tỷ lệ (0.20 = 20%)",
            "Proposed_Value": DEFAULT_TAX_RATE,
            "Source_Citation": "Luật thuế TNDN Việt Nam",
        },
        {
            "Param_Key": "forensic_risk_premium_bps",
            "Param_Label": "Phần bù rủi ro quản trị Forensic (trần 0–150 bps)",
            "Category": "Forensic Gate (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "bps (25 = 0.25%)",
            "Proposed_Value": int(fg["forensic_risk_premium_bps"]),
            "Source_Citation": f"VAS-Forensic-Risk Gate v1.1 (Score={fg['forensic_score']})",
        },
        {
            "Param_Key": "required_margin_of_safety_pct",
            "Param_Label": "Biên an toàn yêu cầu (Margin of Safety)",
            "Category": "Forensic Gate (Bridge)",
            "Data_Tier": "API_LIVE",
            "Unit": "Tỷ lệ (0.15 = 15%)",
            "Proposed_Value": float(fg.get("required_margin_of_safety_pct", 0.15)),
            "Source_Citation": f"VAS-Forensic-Risk Gate ({fg.get('investment_stance', fg['risk_level'])})",
        },
    ]

    if sector == SECTOR_REAL_ESTATE:
        proposals.extend(
            [
                {
                    "Param_Key": "inventory_haircut_pct",
                    "Param_Label": "Khấu trừ bảo thủ tồn kho chưa triển khai (Forensic)",
                    "Category": "Forensic Gate (Bridge)",
                    "Data_Tier": "API_LIVE",
                    "Unit": "Tỷ lệ (0.05 = 5%)",
                    "Proposed_Value": float(fg["asset_haircuts"]["inventory_haircut_pct"]),
                    "Source_Citation": f"VAS-Forensic-Risk Gate (Score={fg['forensic_score']})",
                },
                {
                    "Param_Key": "corp_overhead_pct",
                    "Param_Label": "Chi phí quản lý công ty mẹ (Corporate G&A / RNAV)",
                    "Category": "Định giá BĐS (RNAV)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.03 = 3%)",
                    "Proposed_Value": 0.03,
                    "Source_Citation": "Tách riêng PV chi phí bộ máy công ty mẹ (tránh gộp mờ vào NAV Discount)",
                },
                {
                    "Param_Key": "nav_discount_pct",
                    "Param_Label": "Chiết khấu định giá RNAV thị trường",
                    "Category": "Định giá BĐS (RNAV)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.10 = 10%)",
                    "Proposed_Value": 0.10,
                    "Source_Citation": "Chiết khấu RNAV chuẩn cho chủ đầu tư quỹ đất sạch",
                },
            ]
        )
    elif sector == SECTOR_BOT_INFRA:
        rev_base = max(100.0, float(acc.get("revenue_bn", 0.0) or 0.0))
        proposals.extend(
            [
                {
                    "Param_Key": "annual_toll_rev_bn",
                    "Param_Label": "Doanh thu thu phí BOT chuẩn hóa / năm",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Tỷ VND",
                    "Proposed_Value": round(rev_base * 0.70, 1),
                    "Source_Citation": f"Ước tính khởi tạo từ Doanh thu FY{contract['fiscal_year']} — Cần cập nhật từ BCTC/IR",
                },
                {
                    "Param_Key": "toll_ebitda_margin",
                    "Param_Label": "Biên EBITDA mảng thu phí BOT",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.75 = 75%)",
                    "Proposed_Value": 0.75,
                    "Source_Citation": "Chuẩn biên dòng tiền trạm thu phí BOT giao thông",
                },
                {
                    "Param_Key": "toll_traffic_growth",
                    "Param_Label": "Tăng trưởng lưu lượng & giá vé BOT (g/năm)",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.06 = 6.0%)",
                    "Proposed_Value": 0.06,
                    "Source_Citation": "Tăng trưởng lưu lượng xe dài hạn tại Việt Nam",
                },
                {
                    "Param_Key": "remaining_concession_yrs",
                    "Param_Label": "Thời hạn thu phí BOT bình quân còn lại",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Năm",
                    "Proposed_Value": 16.0,
                    "Source_Citation": "Thời hạn nhượng quyền PPP/BOT bình quân còn lại",
                },
                {
                    "Param_Key": "toll_maint_capex_pct",
                    "Param_Label": "Chi phí duy tu & bảo trì trạm / DT thu phí",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.05 = 5%)",
                    "Proposed_Value": 0.05,
                    "Source_Citation": "Định mức duy tu định kỳ hạ tầng giao thông",
                },
                {
                    "Param_Key": "other_assets_net_bn",
                    "Param_Label": "Giá trị mảng Xây lắp / BĐS & tài sản ngoài BOT (sau Haircut)",
                    "Category": "Định giá Hạ tầng BOT (SOTP)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Tỷ VND",
                    "Proposed_Value": round(max(0.0, float(inv_live) * (1.0 - float(fg["asset_haircuts"]["inventory_haircut_pct"]))), 1),
                    "Source_Citation": "Tài sản / dự án ngoài BOT sau Forensic Haircut",
                },
                {
                    "Param_Key": "target_ev_ebitda",
                    "Param_Label": "Hệ số EV/EBITDA mục tiêu nhóm Hạ tầng BOT",
                    "Category": "Định giá Hạ tầng BOT (So sánh)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "x",
                    "Proposed_Value": 9.0,
                    "Source_Citation": "Bội số EV/EBITDA trung bình doanh nghiệp hạ tầng thu phí ASEAN/VN",
                },
            ]
        )
    else:
        rev_base = max(100.0, float(acc.get("revenue_bn", 0.0) or 0.0))
        proposals.extend(
            [
                {
                    "Param_Key": "backlog_fdi_infra_bn",
                    "Param_Label": "Backlog nhóm FDI & Hạ tầng công",
                    "Category": "Định giá Xây dựng (Backlog)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Tỷ VND",
                    "Proposed_Value": round(rev_base * 0.9, 1),
                    "Source_Citation": f"Ước tính khởi tạo từ Doanh thu FY{contract['fiscal_year']} — Cần cập nhật Backlog thật từ ĐHĐCĐ",
                },
                {
                    "Param_Key": "backlog_residential_bn",
                    "Param_Label": "Backlog nhóm BĐS dân dụng",
                    "Category": "Định giá Xây dựng (Backlog)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Tỷ VND",
                    "Proposed_Value": round(rev_base * 0.6, 1),
                    "Source_Citation": f"Ước tính khởi tạo từ Doanh thu FY{contract['fiscal_year']} — Cần cập nhật Backlog thật từ ĐHĐCĐ",
                },
                {
                    "Param_Key": "ebitda_margin_fdi_infra",
                    "Param_Label": "Biên EBITDA nhóm FDI & Hạ tầng công",
                    "Category": "Định giá Xây dựng (FCFF)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.048 = 4.8%)",
                    "Proposed_Value": 0.048,
                    "Source_Citation": "Biên lợi nhuận cao hơn nhờ chuẩn FDI & hạ tầng",
                },
                {
                    "Param_Key": "ebitda_margin_residential",
                    "Param_Label": "Biên EBITDA nhóm BĐS dân dụng",
                    "Category": "Định giá Xây dựng (FCFF)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.032 = 3.2%)",
                    "Proposed_Value": 0.032,
                    "Source_Citation": "Cạnh tranh gay gắt & rủi ro tiến độ thanh toán CĐT",
                },
                {
                    "Param_Key": "normalized_rev_bn",
                    "Param_Label": "Doanh thu chuẩn hóa năm tới (từ Backlog)",
                    "Category": "Định giá Xây dựng (FCFF)",
                    "Data_Tier": "API_WEB_DRAFT",
                    "Unit": "Tỷ VND",
                    "Proposed_Value": round(float(acc.get("revenue_bn", 0.0)), 1),
                    "Source_Citation": f"BCTC FY{contract['fiscal_year']}",
                },
                {
                    "Param_Key": "dso_days_norm",
                    "Param_Label": "Kỳ thu tiền bình quân chuẩn hóa (DSO)",
                    "Category": "Định giá Xây dựng (ΔNWC)",
                    "Data_Tier": "API_LIVE",
                    "Unit": "Ngày",
                    "Proposed_Value": round(float(acc.get("dso_days", 140.0) or 140.0), 1),
                    "Source_Citation": f"VAS-Forensic-Risk Bridge (FY{contract['fiscal_year']})",
                },
                {
                    "Param_Key": "dpo_days_norm",
                    "Param_Label": "Kỳ trả tiền bình quân chuẩn hóa (DPO)",
                    "Category": "Định giá Xây dựng (ΔNWC)",
                    "Data_Tier": "API_LIVE",
                    "Unit": "Ngày",
                    "Proposed_Value": round(float(acc.get("dpo_days", 95.0) or 95.0), 1),
                    "Source_Citation": f"VAS-Forensic-Risk Bridge (FY{contract['fiscal_year']})",
                },
                {
                    "Param_Key": "nwc_rev_growth",
                    "Param_Label": "Tốc độ tăng trưởng DT chu kỳ (tính ΔNWC)",
                    "Category": "Định giá Xây dựng (ΔNWC)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.05 = 5%)",
                    "Proposed_Value": 0.05,
                    "Source_Citation": "Giả định tăng trưởng chu kỳ để ước tính vốn lưu động tăng thêm",
                },
                {
                    "Param_Key": "capex_to_rev",
                    "Param_Label": "Tỷ lệ CapEx duy trì / Doanh thu",
                    "Category": "Định giá Xây dựng (FCFF)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.01 = 1.0%)",
                    "Proposed_Value": 0.01,
                    "Source_Citation": "Đặc thù tài sản nhẹ (asset-light) nhà thầu xây lắp",
                },
                {
                    "Param_Key": "terminal_growth",
                    "Param_Label": "Tăng trưởng dài hạn (Terminal g)",
                    "Category": "Định giá Xây dựng (FCFF)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "Tỷ lệ (0.03 = 3.0%)",
                    "Proposed_Value": DEFAULT_TERMINAL_G,
                    "Source_Citation": "knowledge_base/macro_policy_notes.md",
                },
                {
                    "Param_Key": "target_pb_multiple",
                    "Param_Label": "Hệ số P/B mục tiêu (trên VCSH điều chỉnh)",
                    "Category": "Định giá Xây dựng (So sánh)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "x",
                    "Proposed_Value": 1.15,
                    "Source_Citation": "Bội số P/B trung bình chu kỳ ngành xây dựng VN",
                },
                {
                    "Param_Key": "target_ev_ebitda",
                    "Param_Label": "Hệ số EV/EBITDA mục tiêu",
                    "Category": "Định giá Xây dựng (So sánh)",
                    "Data_Tier": "ANALYST_INPUT",
                    "Unit": "x",
                    "Proposed_Value": 6.5,
                    "Source_Citation": "Bội số EV/EBITDA nhóm nhà thầu xây lắp",
                },
            ]
        )

    if sector == SECTOR_CONSTRUCTION:
        proposals.append({"Param_Key": "depreciation_to_rev", "Param_Label": "Khấu hao / Doanh thu chuẩn hóa", "Category": "Định giá Xây dựng (FCFF)", "Data_Tier": "ANALYST_INPUT", "Unit": "Tỷ lệ", "Proposed_Value": 0.012, "Source_Citation": "Giả định tùy chọn; cần rà soát theo doanh nghiệp"})
    elif sector == SECTOR_BOT_INFRA:
        proposals.extend([
            {"Param_Key": "toll_dep_to_ebitda", "Param_Label": "Khấu hao / EBITDA BOT", "Category": "Định giá BOT", "Data_Tier": "ANALYST_INPUT", "Unit": "Tỷ lệ", "Proposed_Value": 0.35, "Source_Citation": "Giả định tùy chọn; cần rà soát theo dự án"},
            {"Param_Key": "major_overhaul_cycle_yrs", "Param_Label": "Chu kỳ đại tu", "Category": "Định giá BOT", "Data_Tier": "ANALYST_INPUT", "Unit": "Năm", "Proposed_Value": 5.0, "Source_Citation": "Giả định tùy chọn; cần rà soát theo dự án"},
            {"Param_Key": "major_overhaul_pct", "Param_Label": "Đại tu / Doanh thu thu phí", "Category": "Định giá BOT", "Data_Tier": "ANALYST_INPUT", "Unit": "Tỷ lệ", "Proposed_Value": 0.08, "Source_Citation": "Giả định tùy chọn; cần rà soát theo dự án"},
        ])

    # Nạp thêm dữ liệu API_WEB_DRAFT thật từ raw_docs/web_draft_seed.json (nếu có)
    web_assumptions, web_projects = _load_web_draft_seeds(sym)
    prop_by_key = {p["Param_Key"]: p for p in proposals}
    for wa in web_assumptions:
        k = wa["Param_Key"]
        if k in prop_by_key:
            prop_by_key[k]["Proposed_Value"] = wa["Proposed_Value"]
            prop_by_key[k]["Source_Citation"] = wa["Source_Citation"]
            prop_by_key[k]["Data_Tier"] = wa.get("Data_Tier", "API_WEB_DRAFT")
        else:
            proposals.append(wa)

    # Lọc bỏ các đề xuất giá trị None để tránh làm bẩn staging
    valid_proposals = [p for p in proposals if p.get("Proposed_Value") is not None]

    df_a_old, df_p_old = load_staging(sym)
    df_a_new, st_a = apply_delta_sync_assumptions(df_a_old, valid_proposals)
    df_p_new, st_p = (apply_delta_sync_projects(df_p_old, web_projects) if web_projects else (df_p_old, {"added": 0, "update_available": 0, "unchanged": 0}))

    out_path = save_staging(sym, df_a_new, df_p_new)
    return {
        "symbol": sym,
        "staging_path": str(out_path),
        "market_live": mkt,
        "assumptions_stats": st_a,
        "projects_stats": st_p,
    }


if __name__ == "__main__":
    syms = sys.argv[1:] if len(sys.argv) > 1 else ["KDH", "CTD"]
    for s in syms:
        res = sync_company_data(s, fetch_live_api=True)
        print(f"[OK] Sync {s}: assumptions={res['assumptions_stats']} | projects={res['projects_stats']} | price={res['market_live'].get('current_price_vnd')}")
