"""
VAS Mapper (Thông tư 200) — Chuẩn hóa dữ liệu BCTC 2 lớp:
  - Layer 1: BCTC tự động (CĐKT, KQKD, LCTT, Thuyết minh cơ bản từ API)
  - Layer 2: File CSV/Excel bổ sung Thuyết minh trọng yếu (trái phiếu đáo hạn 12T,
             phải thu bên liên quan / BCC, dự án tồn kho vướng pháp lý, ghi chú kiểm toán)
Đơn vị chuẩn sau chuẩn hóa: Tỷ VND (chia 1e9 nếu số liệu gốc là VND).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.config import DATA_DIR, LAYER2_CSV_COLUMNS, START_YEAR

DEFAULT_NOTES_CSV = DATA_DIR / "layer2_notes.csv"

# Canonical concepts -> Vietcap IQ field IDs. TT99 mappings remain empty until
# its IQ presentation is validated field by field against published statements.
STANDARD_FIELD_MAPS: dict[str, dict[str, str]] = {
    "TT200_2014": {
        "cash": "bsa2", "st_investments": "bsa5", "trading_securities": "bsa6",
        "trading_securities_provision": "bsa7", "current_assets": "bsa1",
        "current_liabilities": "bsa55", "st_debt": "bsa56", "lt_debt": "bsa71",
        "total_assets": "bsa53", "total_liabilities": "bsa54", "revenue": "isa3",
        "net_income": "isa20", "parent_net_income": "isa22", "cfo": "cfa18",
        "cfi": "cfa26", "cff": "cfa34", "fx_cash_effect": "cfa37",
    },
    "TT99_2025": {},  # Populate only after validating TT99-era IQ data.
}


def resolve_accounting_standard(fiscal_year: int, fy_start_month: int = 1) -> str:
    """Resolve the accounting regime from fiscal year-end year and start month."""
    month = int(fy_start_month)
    if not 1 <= month <= 12:
        raise ValueError("fy_start_month must be between 1 and 12")
    # TT99 applies to years starting on/after 2026-01-01. With a non-January
    # start, the first qualifying fiscal year ends in 2027.
    cutoff_fy_end_year = 2026 if month == 1 else 2027
    return "TT99_2025" if int(fiscal_year) >= cutoff_fy_end_year else "TT200_2014"


def _num(row: dict[str, Any], key: str, default: float = 0.0) -> float:
    val = row.get(key)
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def ensure_notes_template(path: Path = DEFAULT_NOTES_CSV) -> Path:
    """Tạo file mẫu Layer 2 Thuyết minh BCTC nếu chưa tồn tại."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        template = pd.DataFrame(
            columns=LAYER2_CSV_COLUMNS
        )
        template.to_csv(path, index=False, encoding="utf-8-sig")
    return path


def load_notes_override(path: Path = DEFAULT_NOTES_CSV) -> pd.DataFrame:
    ensure_notes_template(path)
    df = pd.read_csv(path, encoding="utf-8-sig")
    if not df.empty:
        df["symbol"] = df["symbol"].astype(str).str.upper().str.strip()
        df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    return df


def map_vas_annual(
    raw_data: dict[str, Any],
    notes_df: pd.DataFrame | None = None,
    min_year: int = START_YEAR - 2,  # Lấy từ 2017 để kiểm chứng đủ 3Y (2019-2020) & Beneish M-Score
    fy_start_month: int = 1,
) -> pd.DataFrame:
    """
    Ánh xạ dữ liệu thô Vietcap IQ -> DataFrame chuẩn VAS (đơn vị: Tỷ VND),
    sắp xếp tăng dần theo năm đến năm kiểm toán mới nhất có sẵn.
    """
    sym = raw_data.get("symbol", "")
    sections = raw_data.get("sections", {})

    bs_map = {int(r["yearReport"]): r for r in sections.get("BALANCE_SHEET", {}).get("years", []) if r.get("yearReport")}
    is_map = {int(r["yearReport"]): r for r in sections.get("INCOME_STATEMENT", {}).get("years", []) if r.get("yearReport")}
    cf_map = {int(r["yearReport"]): r for r in sections.get("CASH_FLOW", {}).get("years", []) if r.get("yearReport")}
    nt_map = {int(r["yearReport"]): r for r in sections.get("NOTE", {}).get("years", []) if r.get("yearReport")}

    all_years = sorted(y for y in (set(bs_map) & set(is_map)) if y >= min_year)
    if not all_years:
        return pd.DataFrame()

    scale = 1e9  # Vietcap IQ lưu đơn vị VND -> quy đổi sang Tỷ VND
    rows: list[dict[str, Any]] = []

    for y in all_years:
        bs = bs_map.get(y, {})
        inc = is_map.get(y, {})
        cf = cf_map.get(y, {})
        nt = nt_map.get(y, {})

        # --- CÂN ĐỐI KẾ TOÁN (Tỷ VND - Mã Thông tư 200) ---
        current_assets = _num(bs, "bsa1") / scale           # Mã 100: Tài sản ngắn hạn
        cash = _num(bs, "bsa2") / scale                     # Mã 110: Tiền và các khoản tương đương tiền
        st_investments = _num(bs, "bsa5") / scale           # Mã 120: Đầu tư tài chính ngắn hạn
        st_trading_sec_gross = _num(bs, "bsa6") / scale    # Mã 121: Chứng khoán kinh doanh trước dự phòng
        st_trading_sec_provision = _num(bs, "bsa7") / scale # Mã 122: Dự phòng; Vietcap trả dấu âm
        st_trading_sec_net = max(0.0, st_trading_sec_gross + st_trading_sec_provision)
        st_htm_inv = max(0.0, st_investments - st_trading_sec_net)  # Mã 123 (ước tách): Đầu tư nắm giữ đến ngày đáo hạn
        cash_and_st_inv = cash + st_htm_inv

        st_receivables = _num(bs, "bsa8") / scale           # Mã 130: Các khoản phải thu ngắn hạn
        trade_receivables = _num(bs, "bsa9") / scale        # Mã 131: Phải thu ngắn hạn của khách hàng
        advances_to_suppliers = _num(bs, "bsa10") / scale   # Mã 132: Trả trước cho người bán ngắn hạn
        poc_receivables = _num(bs, "bsa12") / scale         # Mã 134: Phải thu theo tiến độ KH HĐ xây dựng
        other_st_receivables = _num(bs, "bsa13") / scale    # Mã 136: Phải thu ngắn hạn khác
        st_loan_receivables = _num(bs, "bsa159") / scale    # Mã 135: Phải thu về cho vay ngắn hạn
        bad_debt_provision = abs(_num(bs, "bsa14")) / scale # Mã 137: Dự phòng phải thu ngắn hạn khó đòi (chuẩn hóa dương)

        inventory = _num(bs, "bsa15") / scale               # Mã 140: Hàng tồn kho (ròng)
        lt_receivables = _num(bs, "bsa24") / scale          # Mã 210: Các khoản phải thu dài hạn
        other_lt_receivables = _num(bs, "bsa27") / scale    # Mã 216: Phải thu dài hạn khác
        lt_loan_receivables = _num(bs, "bsa162") / scale    # Mã 215: Phải thu về cho vay dài hạn
        lt_bad_debt_provision = abs(_num(bs, "bsa28")) / scale  # Mã 219: Dự phòng phải thu dài hạn khó đòi
        total_bad_debt_provision = bad_debt_provision + lt_bad_debt_provision

        fixed_assets = _num(bs, "bsa29") / scale            # Mã 220: Tài sản cố định
        ppe_net = _num(bs, "bsa30") / scale                 # Mã 221: TSCĐ hữu hình
        investment_property = _num(bs, "bsa40") / scale     # Mã 230: Bất động sản đầu tư
        lt_wip_assets = _num(bs, "bsa163") / scale          # Mã 240: Tài sản dở dang dài hạn
        lt_wip_production = _num(bs, "bsa164") / scale      # Mã 241: Chi phí SXKD dở dang dài hạn (dự án BĐS)
        cip = _num(bs, "bsa188") / scale                    # Mã 242: Chi phí XDCB dở dang

        total_assets = _num(bs, "bsa53") / scale            # Mã 270: Tổng cộng tài sản
        total_liabilities = _num(bs, "bsa54") / scale       # Mã 300: Nợ phải trả
        current_liabilities = _num(bs, "bsa55") / scale     # Mã 310: Nợ ngắn hạn
        st_debt = _num(bs, "bsa56") / scale                 # Mã 320: Vay và nợ thuê tài chính ngắn hạn
        accounts_payable = _num(bs, "bsa57") / scale        # Mã 311: Phải trả người bán ngắn hạn
        customer_advances_st = _num(bs, "bsa58") / scale    # Mã 312: Người mua trả tiền trước ngắn hạn
        customer_advances_lt = _num(bs, "bsa170") / scale   # Mã 332: Người mua trả tiền trước dài hạn
        customer_advances = customer_advances_st + customer_advances_lt

        lt_liabilities = _num(bs, "bsa67") / scale          # Mã 330: Nợ dài hạn
        lt_debt = _num(bs, "bsa71") / scale                 # Mã 338: Vay và nợ thuê tài chính dài hạn
        convertible_bonds = _num(bs, "bsa173") / scale      # Mã 339: Trái phiếu chuyển đổi
        total_debt = st_debt + lt_debt + convertible_bonds

        equity = _num(bs, "bsa78") / scale                  # Mã 400: Vốn chủ sở hữu
        nci_raw = _num(bs, "bsa210")
        if abs(nci_raw) < 1e-6:
            nci_raw = _num(bs, "bsa95")
        non_controlling_interest = nci_raw / scale          # Mã 429: Lợi ích cổ đông không kiểm soát (NCI)
        parent_equity = equity - non_controlling_interest   # VCSH thuộc cổ đông công ty mẹ
        retained_earnings = _num(bs, "bsa90") / scale       # Mã 421: Lợi nhuận sau thuế chưa phân phối

        # --- KẾT QUẢ KINH DOANH (Tỷ VND - Mã Thông tư 200) ---
        revenue = _num(inc, "isa3") / scale                 # Mã 10: Doanh thu thuần
        cogs = abs(_num(inc, "isa4")) / scale               # Mã 11: Giá vốn hàng bán
        gross_profit = _num(inc, "isa5") / scale            # Mã 20: Lợi nhuận gộp
        fin_income = _num(inc, "isa6") / scale              # Mã 21: Doanh thu hoạt động tài chính
        fin_expense = abs(_num(inc, "isa7")) / scale        # Mã 22: Chi phí tài chính
        interest_expense = abs(_num(inc, "isa8")) / scale   # Mã 23: Chi phí lãi vay
        selling_expense = abs(_num(inc, "isa9")) / scale    # Mã 25: Chi phí bán hàng
        admin_expense = abs(_num(inc, "isa10")) / scale     # Mã 26: Chi phí quản lý doanh nghiệp
        sga_expense = selling_expense + admin_expense
        core_ebit = gross_profit - selling_expense - admin_expense  # Core EBIT (thuần vận hành, loại thu nhập tài chính)
        operating_profit = _num(inc, "isa11") / scale       # Mã 30: Lợi nhuận thuần từ HĐKD
        ebt = _num(inc, "isa16") / scale                    # Mã 50: Tổng lợi nhuận kế toán trước thuế
        ebit = ebt + interest_expense                       # EBIT gốc (gồm cả thu nhập tài chính / khác)
        net_income = _num(inc, "isa20") / scale             # Mã 60: Lợi nhuận sau thuế TNDN
        parent_net_income = _num(inc, "isa22") / scale      # Mã 61: LNST của cổ đông công ty mẹ

        # --- LƯU CHUYỂN TIỀN TỆ (Tỷ VND - Mã Thông tư 200) ---
        depreciation = abs(_num(cf, "cfa2")) / scale        # Mã 02: Khấu hao TSCĐ và BĐSĐT
        provision_expense = _num(cf, "cfa3") / scale        # Mã 03: Các khoản dự phòng
        interest_paid = abs(_num(cf, "cfa14")) / scale      # Mã 14: Tiền lãi vay đã trả (gồm cả lãi vốn hóa thực chi)
        cfo = _num(cf, "cfa18") / scale                     # Mã 20: Lưu chuyển tiền thuần từ HĐKD
        cfi = _num(cf, "cfa26") / scale                     # Mã 30: Lưu chuyển tiền thuần từ HĐĐT
        cff = _num(cf, "cfa34") / scale                     # Mã 40: Lưu chuyển tiền thuần từ HĐTC
        net_cf = cfo + cfi + cff                            # Mã 50: Lưu chuyển tiền thuần trong kỳ
        cf_cash_begin = _num(cf, "cfa36") / scale           # Mã 60: Tiền và tương đương tiền đầu kỳ
        fx_cash_effect = _num(cf, "cfa37") / scale          # Mã 61: Ảnh hưởng thay đổi tỷ giá hối đoái quy đổi ngoại tệ
        cf_cash_end = _num(cf, "cfa38") / scale             # Mã 70: Tiền và tương đương tiền cuối kỳ
        capex = abs(_num(cf, "cfa19")) / scale              # Mã 21: Tiền chi mua sắm, xây dựng TSCĐ
        debt_proceeds = abs(_num(cf, "cfa29")) / scale      # Mã 33: Tiền thu từ đi vay
        debt_repayment = abs(_num(cf, "cfa30")) / scale     # Mã 34: Tiền trả nợ gốc vay

        # --- THUYẾT MINH CƠ BẢN TỪ API (Layer 1 Note) ---
        lt_debt_due_12m = _num(nt, "noc67") / scale
        bonds_issued_lt = _num(nt, "noc96") / scale

        # Tổng phải thu bất thường (phải thu khác + cho vay ngắn & dài hạn)
        other_and_loan_receivables = (
            other_st_receivables
            + other_lt_receivables
            + st_loan_receivables
            + lt_loan_receivables
        )
        # Tổng tồn kho dự án (tồn kho ngắn hạn + chi phí SXKD dở dang dài hạn)
        project_inventory = inventory + lt_wip_production

        rows.append(
            {
                "symbol": sym,
                "year": y,
                "accounting_standard": resolve_accounting_standard(y, fy_start_month),
                "period_type": "ANNUAL",
                "current_assets": current_assets,
                "cash": cash,
                "st_investments": st_investments,
                "st_trading_sec": st_trading_sec_net,
                "st_htm_inv": st_htm_inv,
                "st_trading_sec_gross": st_trading_sec_gross,
                "st_trading_sec_provision": st_trading_sec_provision,
                "st_trading_sec_net": st_trading_sec_net,
                "cash_and_st_inv": cash_and_st_inv,
                "st_receivables": st_receivables,
                "trade_receivables": trade_receivables,
                "advances_to_suppliers": advances_to_suppliers,
                "poc_receivables": poc_receivables,
                "other_st_receivables": other_st_receivables,
                "st_loan_receivables": st_loan_receivables,
                "bad_debt_provision": bad_debt_provision,
                "lt_bad_debt_provision": lt_bad_debt_provision,
                "total_bad_debt_provision": total_bad_debt_provision,
                "inventory": inventory,
                "lt_receivables": lt_receivables,
                "other_lt_receivables": other_lt_receivables,
                "lt_loan_receivables": lt_loan_receivables,
                "other_and_loan_receivables": other_and_loan_receivables,
                "fixed_assets": fixed_assets,
                "ppe_net": ppe_net,
                "investment_property": investment_property,
                "lt_wip_assets": lt_wip_assets,
                "lt_wip_production": lt_wip_production,
                "project_inventory": project_inventory,
                "cip": cip,
                "total_assets": total_assets,
                "total_liabilities": total_liabilities,
                "current_liabilities": current_liabilities,
                "st_debt": st_debt,
                "accounts_payable": accounts_payable,
                "customer_advances_st": customer_advances_st,
                "customer_advances_lt": customer_advances_lt,
                "customer_advances": customer_advances,
                "lt_liabilities": lt_liabilities,
                "lt_debt": lt_debt,
                "total_debt": total_debt,
                "equity": equity,
                "non_controlling_interest": non_controlling_interest,
                "parent_equity": parent_equity,
                "retained_earnings": retained_earnings,
                "revenue": revenue,
                "cogs": cogs,
                "gross_profit": gross_profit,
                "fin_income": fin_income,
                "fin_expense": fin_expense,
                "interest_expense": interest_expense,
                "selling_expense": selling_expense,
                "admin_expense": admin_expense,
                "sga_expense": sga_expense,
                "core_ebit": core_ebit,
                "operating_profit": operating_profit,
                "ebt": ebt,
                "ebit": ebit,
                "net_income": net_income,
                "parent_net_income": parent_net_income,
                "depreciation": depreciation,
                "provision_expense": provision_expense,
                "interest_paid": interest_paid,
                "cfo": cfo,
                "cfi": cfi,
                "cff": cff,
                "net_cf": net_cf,
                "cf_cash_begin": cf_cash_begin,
                "fx_cash_effect": fx_cash_effect,
                "cf_cash_end": cf_cash_end,
                "capex": capex,
                "debt_proceeds": debt_proceeds,
                "debt_repayment": debt_repayment,
                "lt_debt_due_12m": lt_debt_due_12m,
                "bonds_issued_lt": bonds_issued_lt,
            }
        )

    df = pd.DataFrame(rows).sort_values("year").reset_index(drop=True)

    # --- GHÉP LAYER 2: THUYẾT MINH BỔ SUNG (NẾU CÓ) ---
    layer2_cols = [col for col in LAYER2_CSV_COLUMNS if col not in {"symbol", "year"}]
    for col in layer2_cols:
        df[col] = np.nan if col.endswith("_bn") else ""

    if notes_df is not None and not notes_df.empty:
        sub = notes_df[notes_df["symbol"] == sym].copy()
        if not sub.empty:
            sub = sub.drop_duplicates(subset=["year"], keep="last").set_index("year")
            for idx, r in df.iterrows():
                yr = int(r["year"])
                if yr in sub.index:
                    for col in layer2_cols:
                        if col in sub.columns and pd.notna(sub.loc[yr, col]):
                            df.at[idx, col] = sub.loc[yr, col]

    return df
