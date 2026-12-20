"""
Data Contract Bridge xuất dữ liệu chuẩn hóa từ VAS-Forensic-Risk sang VN-Equity-Valuation.
Mỗi mã cổ phiếu xuất 1 file JSON chuẩn tại exports/forensic_gate_<SYMBOL>.json gồm:
  - Phân loại ngành chuẩn định giá: REAL_ESTATE_DEV vs CONSTRUCTION
  - forensic_score, raw_score, risk_level, distressed_flag
  - forensic_risk_premium_bps (cộng vào WACC / Ke)
  - asset_haircuts (khấu trừ bảo thủ Hàng tồn kho & Khoản phải thu)
  - dynamic_accounting (số liệu năm mới nhất & quý mới nhất từ API)
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src.config import BASE_DIR, SECTOR_REAL_ESTATE, UNIVERSE
from src.data_fetcher import fetch_company_financials
from src.forensic_engine import evaluate_company
from src.vas_mapper import load_notes_override, map_vas_annual

EXPORTS_DIR = BASE_DIR / "exports"


def _to_float(val: Any, default: float | None = None) -> float | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    try:
        return round(float(val), 4)
    except (TypeError, ValueError):
        return default


def _compute_forensic_adjustments(
    row: pd.Series, sector: str, flags: list[dict[str, Any]] | None = None
) -> tuple[int, float, str, dict[str, float]]:
    """
    Quy đổi điểm Forensic (0–100) sang tham số định giá:
      - forensic_risk_premium_bps = Base Premium theo điểm + 50 bps * số cờ MEDIUM + 150 bps * số cờ HIGH
        (Red-Flag Override: không bao giờ bằng 0 bps nếu còn bất kỳ cờ MEDIUM/HIGH nào)
      - required_margin_of_safety_pct: biên an toàn yêu cầu (15% AN TOÀN / 30% CẢNH BÁO / 100% DISTRESSED)
      - asset_haircuts: chỉ áp cho tồn kho ngoài DCF (BĐS) hoặc phải thu vượt ngưỡng chưa trích lập đủ Mã 137 (XD)
    """
    score = float(row.get("risk_score", 0.0) or 0.0)
    raw_score = float(row.get("raw_score", score) or 0.0)
    high_flags = int(row.get("high_flags", 0) or 0)
    med_flags = int(row.get("medium_flags", 0) or 0)
    other_recv_pct = float(row.get("other_recv_to_assets", 0.0) or 0.0)
    dso = float(row.get("dso_days", 0.0) or 0.0)
    adv_inv = float(row.get("advances_to_inv", 0.5) if pd.notna(row.get("advances_to_inv")) else 0.5)

    # 1. Base Premium theo điểm tổng hợp + Phạt cộng thêm theo từng cờ đơn lẻ (Red-Flag Override)
    if raw_score < 25.0:
        base_bps = 0
    elif raw_score < 35.0:
        base_bps = 25
    elif raw_score < 50.0:
        base_bps = 75
    elif raw_score < 60.0:
        base_bps = 100
    else:
        base_bps = 150

    # One surcharge per independent risk category; several flags within the same driver do not stack.
    driver_severity: dict[str, str] = {}
    for flag in flags or []:
        severity = str(flag.get("severity", "")).upper()
        category = str(flag.get("category", "")).strip()
        if category and severity in {"HIGH", "MEDIUM"}:
            if driver_severity.get(category) != "HIGH":
                driver_severity[category] = severity
    driver_surcharge_bps = sum(100 if severity == "HIGH" else 40 for severity in driver_severity.values())
    # Backward-compatible fallback for callers that do not provide flag details.
    if not flags:
        driver_surcharge_bps = (100 if high_flags else 0) + (40 if med_flags else 0)
    floor_override_bps = 100 if bool(row.get("floor_triggered", False)) else 0
    premium_bps = min(800, base_bps + driver_surcharge_bps + floor_override_bps)
    if high_flags + med_flags > 0 and premium_bps == 0:
        premium_bps = 40

    # 2. Biên an toàn yêu cầu (Margin of Safety) & Khuyến nghị cổng lọc
    if score < 35.0:
        mos_pct = 0.15
        stance = "ĐỦ ĐIỀU KIỆN ĐỊNH GIÁ (Biên an toàn >= 15%)"
    elif score < 60.0:
        mos_pct = 0.30
        stance = "THẬN TRỌNG (Yêu cầu biên an toàn >= 30%)"
    else:
        mos_pct = 1.00
        stance = "KHÔNG KHUYẾN NGHỊ MUA (Rủi ro cao / Distressed)"

    # 3. Khấu trừ tài sản sổ sách bảo thủ (chỉ áp cho tài sản ngoài DCF / vượt ngưỡng chưa dự phòng)
    stalled_inv = _to_float(row.get("stalled_inventory_bn"), 0.0) or 0.0
    proj_inv_bn = _to_float(row.get("project_inventory"), 0.0) or 0.0
    if sector == SECTOR_REAL_ESTATE:
        inv_haircut = 0.05 if score < 35.0 else (0.15 if score < 60.0 else 0.30)
        if adv_inv < 0.15 and score >= 35.0:
            inv_haircut = min(0.35, inv_haircut + 0.05)
        recv_haircut = 0.05 if other_recv_pct < 0.10 else (0.15 if other_recv_pct < 0.20 else 0.25)
    else:
        inv_haircut = 0.05 if score < 35.0 else 0.10
        recv_haircut = 0.05 if (dso < 120 and score < 35.0) else (0.15 if score < 60.0 else 0.25)
        if high_flags >= 4:
            recv_haircut = min(0.35, recv_haircut + 0.05)

    if stalled_inv > 0 and proj_inv_bn > 0:
        stalled_ratio = min(1.0, stalled_inv / proj_inv_bn)
        inv_haircut = max(inv_haircut, min(0.50, 0.50 * stalled_ratio))

    return premium_bps, mos_pct, stance, {
        "inventory_haircut_pct": round(inv_haircut, 4),
        "receivables_haircut_pct": round(recv_haircut, 4),
    }


def _extract_latest_quarter(
    raw_data: dict[str, Any],
    st_inv_anom: bool = False,
    restricted_cash_bn: float = 0.0,
) -> dict[str, Any]:
    """Trích xuất nhanh các biến kế toán động từ kỳ Quý mới nhất có trong raw JSON (có chốt chặn chống trừ kép tiền phong tỏa)."""
    bs_q = raw_data.get("sections", {}).get("BALANCE_SHEET", {}).get("quarters", [])
    if not bs_q:
        return {}

    def _q_key(r: dict[str, Any]) -> tuple[int, int]:
        return (int(r.get("yearReport") or 0), int(r.get("lengthReport") or 0))

    latest = max(bs_q, key=_q_key)
    yr = int(latest.get("yearReport") or 0)
    qtr = int(latest.get("lengthReport") or 0)
    scale = 1e9

    def _g(k: str) -> float:
        v = latest.get(k)
        return round(float(v) / scale, 2) if v is not None else 0.0

    inv_short = _g("bsa15")
    lt_wip = _g("bsa164")
    adv_st = _g("bsa58")
    adv_lt = _g("bsa170")
    q_eq = _g("bsa78")
    q_nci = _g("bsa210") if abs(_g("bsa210")) > 1e-6 else _g("bsa95")
    q_charter = _g("bsa80")
    q_treasury = _g("bsa83")
    q_ta = _g("bsa53") if abs(_g("bsa53")) > 1e-6 else _g("bsa96")
    q_cash_core = _g("bsa2")
    q_trading_net = max(0.0, _g("bsa6") + _g("bsa7"))
    q_st_htm = max(0.0, _g("bsa5") - q_trading_net)
    q_excluded = max(q_st_htm if st_inv_anom else 0.0, max(0.0, float(restricted_cash_bn or 0.0)))
    q_eff_cash = round(max(0.0, (q_cash_core + q_st_htm) - q_excluded), 2)
    return {
        "latest_quarter_label": f"Q{qtr}/{yr}" if yr and qtr else "N/A",
        "quarter_total_assets_bn": q_ta,
        "quarter_project_inventory_bn": round(inv_short + lt_wip, 2),
        "quarter_customer_advances_bn": round(adv_st + adv_lt, 2),
        "quarter_trade_and_poc_recv_bn": round(_g("bsa9") + _g("bsa12"), 2),
        "quarter_other_and_loan_recv_bn": round(_g("bsa13") + _g("bsa27") + _g("bsa159") + _g("bsa162"), 2),
        "quarter_cash_core_bn": q_cash_core,
        "quarter_effective_cash_bn": q_eff_cash,
        "quarter_st_debt_bn": _g("bsa56"),
        "quarter_total_debt_bn": round(_g("bsa56") + _g("bsa71") + _g("bsa173"), 2),
        "quarter_equity_bn": q_eq,
        "quarter_nci_bn": q_nci,
        "quarter_parent_equity_bn": round(q_eq - q_nci, 2),
        "quarter_charter_capital_bn": q_charter,
        "quarter_treasury_shares_cost_bn": q_treasury,
        "statutory_shares_mn": round(q_charter / 10.0, 2) if q_charter > 0 else 0.0,
    }


def build_forensic_contract(symbol: str, sector_override: str | None = None) -> dict[str, Any]:
    """Xây dựng payload JSON Data Contract chuẩn cho 1 mã cổ phiếu."""
    sym = symbol.upper().strip()
    meta = UNIVERSE.get(sym, {"name": f"Doanh nghiệp {sym}", "sector": sector_override or SECTOR_REAL_ESTATE})
    sector = sector_override or meta["sector"]

    notes_df = load_notes_override()
    raw = fetch_company_financials(sym)
    df_vas = map_vas_annual(raw, notes_df=notes_df)
    df_eval, flags_by_year = evaluate_company(df_vas, sector=sector)

    if df_eval.empty:
        raise ValueError(f"Không có dữ liệu BCTC cho mã {sym}")

    last = df_eval.iloc[-1]
    yr = int(last["year"])
    year_flags = flags_by_year.get(yr, [])
    premium_bps, mos_pct, stance, haircuts = _compute_forensic_adjustments(last, sector, year_flags)
    raw_score = float(last.get("raw_score", last["risk_score"]) or 0.0)
    base_bps = 0 if raw_score < 25.0 else 25 if raw_score < 35.0 else 75 if raw_score < 50.0 else 100 if raw_score < 60.0 else 150
    driver_severity: dict[str, str] = {}
    for flag in year_flags:
        sev, category = str(flag.get("severity", "")).upper(), str(flag.get("category", "")).strip()
        if category and sev in {"HIGH", "MEDIUM"} and driver_severity.get(category) != "HIGH":
            driver_severity[category] = sev
    driver_surcharge_bps = sum(100 if sev == "HIGH" else 40 for sev in driver_severity.values())
    if not year_flags:
        driver_surcharge_bps = (100 if int(last.get("high_flags", 0) or 0) else 0) + (40 if int(last.get("medium_flags", 0) or 0) else 0)
    floor_override_bps = 100 if bool(last.get("floor_triggered", False)) else 0
    premium_breakdown = {
        "base_bps_from_raw_score": base_bps,
        "driver_surcharge_bps": driver_surcharge_bps,
        "floor_override_bps": floor_override_bps,
        "total_bps": premium_bps,
    }
    sector_val = "REAL_ESTATE_DEV" if sector == SECTOR_REAL_ESTATE else "CONSTRUCTION"
    distressed = bool(float(last["risk_score"]) >= 60.0 or bool(last.get("floor_triggered", False)))

    fin_inc_last = _to_float(last.get("fin_income"), 0.0) or 0.0
    bcc_last = _to_float(last.get("verified_bcc_profit_bn"), 0.0) or 0.0
    bcc_adj = min(max(0.0, bcc_last), max(0.0, fin_inc_last))
    adj_core_ebit_last = (float(last.get("core_ebit", 0.0) or 0.0)) + bcc_adj
    ebitda_est = adj_core_ebit_last + float(last.get("depreciation", 0.0) or 0.0)
    rc_last = _to_float(last.get("restricted_cash_bn"), 0.0) or 0.0
    q_info = _extract_latest_quarter(
        raw,
        st_inv_anom=bool(last.get("st_inv_anomaly", False)),
        restricted_cash_bn=rc_last,
    )

    contract: dict[str, Any] = {
        "schema_version": "1.2",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_system": "VAS-Forensic-Risk v2.2",
        "symbol": sym,
        "company_name": meta.get("name", sym),
        "sector": sector_val,
        "fiscal_year": yr,
        "forensic_gate": {
            "forensic_score": _to_float(last["risk_score"], 0.0),
            "raw_score": _to_float(last.get("raw_score", last["risk_score"]), 0.0),
            "risk_level": str(last["risk_level"]),
            "distressed_flag": distressed,
            "investment_stance": stance,
            "required_margin_of_safety_pct": mos_pct,
            "floor_triggered": bool(last.get("floor_triggered", False)),
            "floor_reason": str(last.get("floor_reason", "") or ""),
            "high_flags": int(last["high_flags"]),
            "medium_flags": int(last["medium_flags"]),
            "forensic_risk_premium_bps": premium_bps,
            "premium_breakdown": premium_breakdown,
            "asset_haircuts": haircuts,
            "red_flags_summary": [f"[{f['severity']}] {f['title']}" for f in year_flags],
        },
        "dynamic_accounting": {
            "unit": "Tỷ VND",
            "revenue_bn": _to_float(last["revenue"], 0.0),
            "gross_profit_bn": _to_float(last["gross_profit"], 0.0),
            "core_ebit_bn": round(adj_core_ebit_last, 2),
            "ebitda_est_bn": round(ebitda_est, 2),
            "net_income_bn": _to_float(last["net_income"], 0.0),
            "cfo_bn": _to_float(last["cfo"], 0.0),
            "cfo_3y_sum_bn": _to_float(last["cfo_3y_sum"], 0.0),
            "total_assets_bn": _to_float(last["total_assets"], 0.0),
            "effective_cash_bn": _to_float(last["effective_cash_buf"], 0.0),
            "st_debt_bn": _to_float(last["st_debt"], 0.0),
            "total_debt_bn": _to_float(last["total_debt"], 0.0),
            "net_debt_bn": round(float(last["total_debt"]) - float(last["effective_cash_buf"]), 2),
            "equity_bn": _to_float(last["equity"], 0.0),
            "non_controlling_interest_bn": _to_float(last.get("non_controlling_interest", 0.0), 0.0),
            "parent_equity_bn": _to_float(last.get("parent_equity", last["equity"]), 0.0),
            "project_inventory_bn": _to_float(last["project_inventory"], 0.0),
            "customer_advances_bn": _to_float(last["customer_advances"], 0.0),
            "trade_and_poc_recv_bn": round(float(last["trade_receivables"]) + float(last["poc_receivables"]), 2),
            "bad_debt_provision_bn": _to_float(last.get("total_bad_debt_provision", 0.0), 0.0),
            "dso_days": _to_float(last.get("dso_days", 120.0), 120.0),
            "dpo_days": _to_float(last.get("dpo_days", 90.0), 90.0),
            "other_and_loan_recv_bn": _to_float(last["other_and_loan_receivables"], 0.0),
            **q_info,
        },
    }
    return contract


def export_forensic_contract(symbol: str, out_dir: Path = EXPORTS_DIR, sector_override: str | None = None) -> Path:
    """Xuất file JSON Data Contract cho 1 mã."""
    out_dir.mkdir(parents=True, exist_ok=True)
    contract = build_forensic_contract(symbol, sector_override=sector_override)
    out_path = out_dir / f"forensic_gate_{symbol.upper()}.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(contract, f, ensure_ascii=False, indent=2)
    return out_path
