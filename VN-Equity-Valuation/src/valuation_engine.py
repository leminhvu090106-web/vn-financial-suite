"""
Lõi Định giá Cổ phiếu tách biệt 2 ngành (valuation_engine.py v1.1) — 0 GỌI API!
  - CHỈ tính toán trên cột Locked_Value (và Locked_ASP_Mn).
  - Ngành BĐS (REAL_ESTATE_DEV):
      RNAV = sum(NPV_100%_i * Ownership_i * (1 - Legal_Discount_i))
             + Other_Landbank * (1 - Inventory_Haircut) - Net_Debt
      trong đó NPV_100% tính trên Net_ASP = ASP * Net_ASP_Factor và chỉ chiết khấu Remaining_Cash_Inflow_%.
  - Ngành Xây dựng (CONSTRUCTION):
      Blended = 40% Normalized FCFF (có ΔNWC theo DSO-DPO & tách 2 nhóm Backlog FDI/Hạ tầng vs Dân dụng)
              + 30% Adjusted P/B (chỉ áp Haircut lên phải thu vượt ngưỡng CHƯA trích lập dự phòng Mã 137)
              + 30% EV/EBITDA
"""
from __future__ import annotations

from typing import Any
from datetime import datetime

import pandas as pd

from src.config import SECTOR_BOT_INFRA, SECTOR_REAL_ESTATE
from src.staging_manager import get_locked_param_map


def compute_wacc(params: dict[str, float]) -> dict[str, float]:
    """Tính WACC chuẩn Tài chính Doanh nghiệp (cộng Forensic Risk Premium có Red-Flag Override)."""
    rf = params["rf_rate"]
    erp = params["erp"]
    beta = params["beta"]
    kd_pre = params["cost_of_debt_pretax"]
    tax = params["tax_rate"]
    prem_bps = max(0.0, params.get("forensic_risk_premium_bps", 0.0))
    if params["current_price_vnd"] < 0 or params["shares_outstanding_mn"] <= 0:
        raise ValueError("Giá cổ phiếu không được âm và số cổ phiếu lưu hành phải lớn hơn 0.")
    if params["tax_rate"] < 0 or params["tax_rate"] > 1:
        raise ValueError("Thuế suất TNDN (tax_rate) phải nằm trong khoảng 0–1.")

    ke_base = rf + beta * erp
    ke_adj = ke_base + (prem_bps / 10000.0)
    kd_after = kd_pre * (1.0 - tax)

    mkt_cap_bn = params["current_price_vnd"] * params["shares_outstanding_mn"] / 1000.0
    if mkt_cap_bn < 0:
        raise ValueError("Vốn hóa thị trường (mkt_cap_bn) không được âm.")
    total_debt_bn = max(0.0, params.get("total_debt_bn", 0.0))
    total_cap = mkt_cap_bn + total_debt_bn
    we = mkt_cap_bn / total_cap if total_cap > 0 else 1.0
    wd = total_debt_bn / total_cap if total_cap > 0 else 0.0
    wacc = we * ke_adj + wd * kd_after
    if wacc <= -0.99:
        raise ValueError("WACC phải lớn hơn -99%.")

    return {
        "ke_base": round(ke_base, 5),
        "ke_adj": round(ke_adj, 5),
        "kd_after_tax": round(kd_after, 5),
        "mkt_cap_bn": round(mkt_cap_bn, 2),
        "weight_equity": round(we, 4),
        "weight_debt": round(wd, 4),
        "wacc": round(wacc, 5),
    }


def _discount_project_100pct(
    nsa_sqm: float,
    base_asp_mn: float,
    asp_shock: float,
    net_asp_factor: float,
    dev_cost_pct: float,
    remaining_inflow_pct: float,
    book_cost_100pct_bn: float,
    tax_rate: float,
    start_year: int,
    delivery_years: int,
    wacc: float,
    base_year: int | None = None,
) -> tuple[float, float, float]:
    """
    Tính Doanh thu thu thuần còn lại, CapEx còn lại và NPV 100% dự án (chuẩn TCDN, không trừ kép Book_Cost):
      - Total_Net_Rev_100 = NSA * Base_ASP * Net_ASP_Factor / 1000 (100% dự án, cố định theo kịch bản cơ sở).
      - Total_Dev_Cost_100 = Total_Net_Rev_100 * Dev_Cost_Pct (cố định khi ASP biến động -> giữ Đòn bẩy hoạt động thật).
      - Remaining_Capex_100 = max(0, Total_Dev_Cost_100 - Book_Cost_100pct): TUYỆT ĐỐI KHÔNG nhân với Remaining_Inflow_Pct.
      - Thuế TNDN (CIT) bảo toàn lá chắn thuế Book_Cost:
          Accounting_Profit_Remaining = Shocked_Net_Rev_Rem - (Total_Dev_Cost_100 * Remaining_Inflow_Pct)
          CIT = max(0, Accounting_Profit_Remaining * tax_rate)
      - Future_CF_100 = Shocked_Net_Rev_Rem - Remaining_Capex_100 - CIT -> chiết khấu theo WACC.
    """
    base_year = datetime.now().year if base_year is None else base_year
    total_net_rev_100 = nsa_sqm * (base_asp_mn * net_asp_factor) / 1000.0
    total_dev_cost_100 = total_net_rev_100 * dev_cost_pct
    remaining_capex_100 = max(0.0, total_dev_cost_100 - max(0.0, book_cost_100pct_bn))

    shocked_net_rev_rem = total_net_rev_100 * (1.0 + asp_shock) * remaining_inflow_pct
    accounting_profit_rem = shocked_net_rev_rem - (total_dev_cost_100 * remaining_inflow_pct)
    cit_100 = max(0.0, accounting_profit_rem * tax_rate)
    future_cf_100 = shocked_net_rev_rem - remaining_capex_100 - cit_100

    n_yrs = max(1, int(delivery_years))
    # Lịch dòng tiền S-curve thực tế của dự án BĐS:
    #   - CapEx còn lại chi tập trung các năm đầu (front-loaded): trọng số giảm dần (n, n-1, ..., 1)
    #   - Thu tiền bán hàng & nộp thuế TNDN tập trung các năm bàn giao (back-loaded): trọng số tăng dần (1, 2, ..., n)
    w_denom = float(n_yrs * (n_yrs + 1) / 2.0)
    npv_100 = 0.0
    for k in range(n_yrs):
        w_capex = float(n_yrs - k) / w_denom
        w_inflow = float(k + 1) / w_denom
        cf_k = (shocked_net_rev_rem * w_inflow) - (remaining_capex_100 * w_capex) - (cit_100 * w_inflow)
        year = int(start_year) + k
        if year >= base_year:
            t = year - base_year + 1
            npv_100 += cf_k / ((1.0 + wacc) ** t)
    return round(shocked_net_rev_rem, 2), round(remaining_capex_100, 2), round(npv_100, 2)


def run_real_estate_valuation(
    params: dict[str, float],
    df_projects: pd.DataFrame,
    wacc_override: float | None = None,
    asp_shock: float = 0.0,
    include_sensitivity: bool = True,
) -> dict[str, Any]:
    """
    Công thức RNAV chuẩn TCDN trên nền VCSH Cổ đông Công ty mẹ (Parent Equity = Equity - NCI Mã 429):
      RNAV = Parent_Equity_Bn
             + sum(PV(Remaining_Inflow - Remaining_Capex - CIT)_i * Ownership_i * (1 - Legal_Discount_i) - Book_Cost_Parent_i)
             - Remaining_Inventory_154 * Inventory_Haircut
             - Excess_Other_Recv_Above_10pct_TA * Receivables_Haircut
    """
    wacc_info = compute_wacc(params)
    wacc = wacc_override if wacc_override is not None else wacc_info["wacc"]
    tax = params["tax_rate"]

    ta_bn = max(0.0, params.get("total_assets_bn", 0.0))
    eq_total_bn = max(0.0, params.get("equity_bn", 0.0))
    nci_bn = max(0.0, params.get("non_controlling_interest_bn", 0.0))
    parent_eq_bn = max(0.0, eq_total_bn - nci_bn)
    proj_inv_total = max(0.0, params.get("project_inventory_bn", 0.0))
    other_recv_total = max(0.0, params.get("other_and_loan_recv_bn", 0.0))
    prov_bn = max(0.0, params.get("bad_debt_provision_bn", 0.0))

    proj_rows: list[dict[str, Any]] = []
    total_proj_rnav = 0.0
    total_proj_book_parent = 0.0
    total_proj_book_154 = 0.0
    total_proj_book_bcc138 = 0.0
    neg_surplus_names: list[str] = []

    for _, p in df_projects.iterrows():
        asp_locked = p.get("Locked_ASP_Mn")
        if asp_locked is None or pd.isna(asp_locked):
            continue
        base_asp = float(asp_locked)
        asp_eff = base_asp * (1.0 + asp_shock)
        nsa = float(p.get("NSA_Sqm", 0.0) or 0.0)
        net_asp_f = float(p.get("Net_ASP_Factor", 0.82) if pd.notna(p.get("Net_ASP_Factor")) else 0.82)
        dev_cost = float(p.get("Dev_Cost_Pct", 0.55) if pd.notna(p.get("Dev_Cost_Pct")) else 0.55)
        rem_inflow = float(p.get("Remaining_Cash_Inflow_Pct", 1.0) if pd.notna(p.get("Remaining_Cash_Inflow_Pct")) else 1.0)
        own = float(p.get("Ownership_Pct", 1.0) if pd.notna(p.get("Ownership_Pct")) else 1.0)
        legal_disc = float(p.get("Legal_Discount_Pct", 0.15) if pd.notna(p.get("Legal_Discount_Pct")) else 0.15)
        s_yr = int(p.get("Start_Year", 2026) or 2026)
        d_yrs = int(p.get("Delivery_Years", 3) or 3)
        channel = str(p.get("Accounting_Channel", "INVENTORY_154") or "INVENTORY_154").strip().upper()
        book_cost = float(p.get("Book_Cost_Bn", 0.0) if pd.notna(p.get("Book_Cost_Bn")) else 0.0)
        advances = float(p.get("Customer_Advances_Bn", 0.0) if pd.notna(p.get("Customer_Advances_Bn", 0.0)) else 0.0)
        if not 0 <= own <= 1 or not 0 <= legal_disc <= 1 or not 0 <= rem_inflow <= 1:
            raise ValueError(f"Dự án {p.get('Project_Name', '')}: Ownership_Pct, Legal_Discount_Pct và Remaining_Cash_Inflow_Pct phải nằm trong khoảng 0–1.")

        # Quy đổi Book_Cost đồng nhất giữa tầng 100% dự án và tầng Cổ đông Công ty mẹ theo kênh VAS
        if channel == "INVENTORY_154":
            # Hợp nhất 100% trên CĐKT (phần thiểu số đã tách ở NCI Mã 429)
            book_cost_100pct = book_cost
            book_cost_parent = round(book_cost * own, 2)
        else:
            # JV_ASSOC_222 / BCC_RECEIVABLE_138: CĐKT công ty mẹ chỉ ghi đúng phần vốn góp theo Ownership_Pct
            book_cost_100pct = (book_cost / own) if own > 0 else book_cost
            book_cost_parent = round(book_cost, 2)

        net_rev_rem, rem_capex_100, npv_100 = _discount_project_100pct(
            nsa, base_asp, asp_shock, net_asp_f, dev_cost, rem_inflow, book_cost_100pct, tax, s_yr, d_yrs, wacc
        )
        rnav_contrib = round(npv_100 * own * (1.0 - legal_disc), 2)
        # Trừ Book_Cost_Parent đúng 1 lần duy nhất vì Remaining_Capex đã loại Book_Cost đã chi
        adv_parent = round(advances * own, 2) if channel == "INVENTORY_154" else round(advances, 2)
        surplus = round(rnav_contrib - book_cost_parent + adv_parent, 2)
        if surplus < 0:
            neg_surplus_names.append(f"{p['Project_Name']} ({surplus:+,.1f} tỷ)")

        total_proj_rnav += rnav_contrib
        total_proj_book_parent += book_cost_parent
        if channel == "INVENTORY_154":
            total_proj_book_154 += book_cost
        elif channel == "BCC_RECEIVABLE_138":
            total_proj_book_bcc138 += book_cost

        proj_rows.append(
            {
                "Project_Name": str(p["Project_Name"]),
                "Accounting_Channel": channel,
                "Book_Cost_Bn": round(book_cost, 2),
                "Book_Cost_Parent_Bn": book_cost_parent,
                "Customer_Advances_Bn": advances,
                "Customer_Advances_Parent_Bn": adv_parent,
                "Remaining_Capex_100_Bn": rem_capex_100,
                "Ownership_Pct": own,
                "NSA_Sqm": nsa,
                "ASP_Mn": round(asp_eff, 1),
                "Net_ASP_Factor": net_asp_f,
                "Remaining_Inflow_Pct": rem_inflow,
                "Legal_Discount_Pct": legal_disc,
                "Net_Rev_Remaining_Bn": net_rev_rem,
                "NPV_100pct_Bn": npv_100,
                "Project_NPV_Bn": rnav_contrib,
                "Reval_Surplus_Bn": surplus,
                "Delivery": f"{s_yr}–{s_yr + d_yrs - 1}",
                "Legal_Status": str(p.get("Legal_Status", "") or ""),
            }
        )

    total_proj_adv_parent = round(sum(float(row["Customer_Advances_Parent_Bn"]) for row in proj_rows), 2)
    reval_surplus_total = round(total_proj_rnav - total_proj_book_parent + total_proj_adv_parent, 2)
    model_warnings: list[str] = []
    if total_proj_book_154 > proj_inv_total:
        model_warnings.append(
            f"[MODEL_WARNING: Book Cost Exceeds Inventory] Tổng giá vốn dự án kênh INVENTORY_154 ({total_proj_book_154:,.1f} tỷ) "
            f"vượt Tồn kho dự án trên CĐKT ({proj_inv_total:,.1f} tỷ). Cần đối chiếu lại Book_Cost_Bn."
        )
    if params.get("customer_advances_bn", 0.0) > 0 and any(float(row["Remaining_Inflow_Pct"]) < 0.99 and float(row["Customer_Advances_Bn"]) == 0 for row in proj_rows):
        model_warnings.append(
            "[MODEL_WARNING: Unallocated Customer Advances] Có dự án có Remaining_Inflow_Pct < 100% nhưng Customer_Advances_Bn = 0 "
            "trong khi doanh nghiệp có số dư Người mua trả tiền trước (Mã 312). Cần phân bổ Customer_Advances_Bn theo dự án để tránh trừ kép RNAV."
        )
    if neg_surplus_names:
        model_warnings.append(
            "[MODEL_WARNING: Negative Project Surplus] Có dự án cho thặng dư đánh giá lại âm: "
            + ", ".join(neg_surplus_names)
            + ". Cần rà soát lại giả định ASP, NSA, Legal_Discount hoặc Book_Cost_Bn."
        )

    # Asset Haircut Waterfall:
    # (1) Tồn kho còn lại: CHỈ trừ Book_Cost của kênh INVENTORY_154 ra khỏi Tổng tồn kho dự án
    remaining_inv_bn = max(0.0, proj_inv_total - total_proj_book_154)
    inv_haircut = params.get("inventory_haircut_pct", 0.05)
    inv_haircut_bn = round(remaining_inv_bn * inv_haircut, 2)

    # (2) Phải thu vượt ngưỡng rủi ro (BĐS): chỉ áp haircut lên phần Phải thu khác & Cho vay (Mã 135,136,215,216)
    #     vượt ngưỡng an toàn 10% Tổng tài sản (sau khi đã trừ vốn BCC đã DCF và dự phòng Mã 137+219)
    safe_other_recv_cap = round(0.10 * ta_bn, 2) if ta_bn > 0 else 0.0
    risky_recv_rem_bn = max(0.0, other_recv_total - total_proj_book_bcc138 - prov_bn - safe_other_recv_cap)
    recv_haircut = params.get("receivables_haircut_pct", 0.05)
    recv_haircut_bn = round(risky_recv_rem_bn * recv_haircut, 2)

    cash_bn = params.get("cash_bn", 0.0)
    debt_bn = params.get("total_debt_bn", 0.0)
    net_debt_bn = debt_bn - cash_bn
    corp_overhead_pct = max(0.0, params.get("corp_overhead_pct", 0.03))
    nav_disc = params.get("nav_discount_pct", 0.10)
    mos_pct = params.get("required_margin_of_safety_pct", 0.15)
    shares_mn = params["shares_outstanding_mn"]
    cur_price = params["current_price_vnd"]

    rnav_pre_overhead_bn = max(0.0, parent_eq_bn + reval_surplus_total - inv_haircut_bn - recv_haircut_bn)
    corp_overhead_bn = round(rnav_pre_overhead_bn * corp_overhead_pct, 2)
    rnav_gross_bn = max(0.0, rnav_pre_overhead_bn - corp_overhead_bn)
    rnav_target_bn = max(0.0, rnav_gross_bn * (1.0 - nav_disc))
    fair_value_vnd = (rnav_target_bn * 1000.0) / shares_mn if shares_mn > 0 else 0.0
    buy_below_vnd = fair_value_vnd * max(0.0, 1.0 - mos_pct)
    upside_pct = (fair_value_vnd / cur_price - 1.0) if cur_price > 0 else 0.0

    # Cố định trục Ma trận độ nhạy 5x5 cho REAL_ESTATE_DEV: (WACC vs ASP) với Operating Leverage thật
    sensitivity = None
    if include_sensitivity:
        wacc_grid = [round(wacc + dw, 4) for dw in (-0.02, -0.01, 0.0, 0.01, 0.02)]
        asp_grid = [-0.15, -0.075, 0.0, 0.075, 0.15]
        sens_data = {}
        for da in asp_grid:
            col_lbl = f"ASP {da*100:+.1f}%"
            sens_data[col_lbl] = [
                round(run_real_estate_valuation(params, df_projects, wacc_override=w, asp_shock=da, include_sensitivity=False)["fair_value_vnd"], 0)
                for w in wacc_grid
            ]
        sensitivity = pd.DataFrame(sens_data, index=[f"WACC {w*100:.2f}%" for w in wacc_grid])

    return {
        "method": "RNAV trên nền Parent Equity (trừ NCI) + S-curve Project DCF + Asset Haircut + Corporate G&A",
        "wacc_info": wacc_info,
        "wacc_used": round(wacc, 5),
        "projects_df": pd.DataFrame(proj_rows),
        "model_warnings": model_warnings,
        "equity_bn": round(eq_total_bn, 2),
        "nci_bn": round(nci_bn, 2),
        "parent_equity_bn": round(parent_eq_bn, 2),
        "total_proj_npv_bn": round(total_proj_rnav, 2),
        "total_proj_adv_parent_bn": total_proj_adv_parent,
        "reval_surplus_bn": reval_surplus_total,
        "remaining_inv_bn": round(remaining_inv_bn, 2),
        "inv_haircut_bn": inv_haircut_bn,
        "safe_other_recv_cap_bn": safe_other_recv_cap,
        "risky_recv_rem_bn": round(risky_recv_rem_bn, 2),
        "recv_haircut_bn": recv_haircut_bn,
        "corp_overhead_pct": round(corp_overhead_pct, 4),
        "corp_overhead_bn": corp_overhead_bn,
        "cash_bn": round(cash_bn, 2),
        "total_debt_bn": round(debt_bn, 2),
        "net_debt_bn": round(net_debt_bn, 2),
        "rnav_gross_bn": round(rnav_gross_bn, 2),
        "rnav_target_bn": round(rnav_target_bn, 2),
        "fair_value_vnd": round(fair_value_vnd, 0),
        "required_mos_pct": round(mos_pct, 4),
        "buy_below_vnd": round(buy_below_vnd, 0),
        "current_price_vnd": round(cur_price, 0),
        "upside_pct": round(upside_pct, 4),
        "sensitivity": sensitivity,
    }


def run_construction_valuation(
    params: dict[str, float],
    wacc_override: float | None = None,
    margin_shock: float = 0.0,
    dso_shock_days: float = 0.0,
    include_sensitivity: bool = True,
) -> dict[str, Any]:
    """
    Định giá Xây dựng (Blended 40% FCFF + 30% Adjusted P/B + 30% EV/EBITDA):
      - Tách 2 nhóm Backlog (FDI/Hạ tầng công vs BĐS dân dụng) -> Biên EBITDA gia quyền
      - Tính ΔNWC theo (DSO - DPO) * Tăng trưởng DT chu kỳ
      - Adjusted P/B chỉ áp Haircut lên phần phải thu vượt ngưỡng (>0.9x VCSH) CHƯA trích lập dự phòng Mã 137
    """
    wacc_info = compute_wacc(params)
    wacc = wacc_override if wacc_override is not None else wacc_info["wacc"]
    tax = params["tax_rate"]

    bl_fdi = params.get("backlog_fdi_infra_bn", 0.0)
    bl_res = params.get("backlog_residential_bn", 0.0)
    total_backlog = bl_fdi + bl_res
    w_fdi = bl_fdi / total_backlog if total_backlog > 0 else 0.5
    w_res = bl_res / total_backlog if total_backlog > 0 else 0.5

    m_fdi = params.get("ebitda_margin_fdi_infra", 0.048)
    m_res = params.get("ebitda_margin_residential", 0.032)
    blended_ebitda_m = max(0.005, (w_fdi * m_fdi + w_res * m_res) + margin_shock)

    rev_norm = params["normalized_rev_bn"]
    capex_r = params["capex_to_rev"]
    term_g = params["terminal_growth"]
    dso_norm = params.get("dso_days_norm", 140.0) + dso_shock_days
    dpo_norm = params.get("dpo_days_norm", 95.0)
    nwc_g = params.get("nwc_rev_growth", 0.05)

    cash_bn = params.get("cash_bn", 0.0)
    debt_bn = params.get("total_debt_bn", 0.0)
    net_debt_bn = debt_bn - cash_bn
    eq_total_bn = params["equity_bn"]
    nci_bn = max(0.0, params.get("non_controlling_interest_bn", 0.0))
    parent_eq_bn = max(0.0, eq_total_bn - nci_bn)
    recv_bn = params.get("trade_and_poc_recv_bn", 0.0)
    prov_bn = params.get("bad_debt_provision_bn", 0.0)
    recv_haircut = params.get("receivables_haircut_pct", 0.15)
    target_pb = params["target_pb_multiple"]
    target_ev_ebitda = params["target_ev_ebitda"]
    mos_pct = params.get("required_margin_of_safety_pct", 0.15)
    shares_mn = params["shares_outstanding_mn"]
    cur_price = params["current_price_vnd"]

    # 1. Normalized FCFF có ΔNWC theo (DSO - DPO) (40%) — chặn sàn Limited Liability >= 0
    depreciation_r = max(0.0, params.get("depreciation_to_rev", 0.012))
    rev_1 = rev_norm
    rev_0 = rev_1 / (1.0 + nwc_g) if (1.0 + nwc_g) > 0.1 else rev_1
    g_2 = 0.5 * (nwc_g + term_g)
    rev_2 = rev_1 * (1.0 + g_2)
    rev_3 = rev_2 * (1.0 + term_g)
    schedule_rows = []
    pv_explicit = 0.0
    prev_rev = rev_0
    for year, revenue in enumerate((rev_1, rev_2, rev_3), start=1):
        ebitda_t = revenue * blended_ebitda_m
        dep_t = revenue * depreciation_r
        ebit_t = ebitda_t - dep_t
        tax_t = max(0.0, ebit_t) * tax
        capex_t = revenue * capex_r
        dnwc_t = (revenue - prev_rev) * ((dso_norm - dpo_norm) / 365.0)
        fcff_t = ebitda_t - tax_t - capex_t - dnwc_t
        pv_fcff_t = fcff_t / ((1.0 + wacc) ** year)
        pv_explicit += pv_fcff_t
        schedule_rows.append({"Year": year, "Revenue_Bn": revenue, "EBITDA_Bn": ebitda_t, "Depreciation_Bn": dep_t, "EBIT_Bn": ebit_t, "Tax_Bn": tax_t, "CapEx_Bn": capex_t, "Delta_NWC_Bn": dnwc_t, "FCFF_Bn": fcff_t, "PV_FCFF_Bn": pv_fcff_t})
        prev_rev = revenue
    ebitda_norm = rev_1 * blended_ebitda_m
    delta_nwc_bn = schedule_rows[0]["Delta_NWC_Bn"]
    fcff_norm = schedule_rows[0]["FCFF_Bn"]
    denom = max(wacc - term_g, 0.025)
    model_warnings = [
        "[MODEL_WARNING: WACC <= Terminal Growth] WACC nhỏ hơn hoặc bằng tăng trưởng dài hạn (g); mô hình FCFF đang áp sàn mẫu số 2.5% — cần rà soát lại giả định WACC/g."
    ] if wacc <= term_g else []
    terminal_value = max(0.0, schedule_rows[2]["FCFF_Bn"] * (1.0 + term_g) / denom)
    pv_terminal = terminal_value / ((1.0 + wacc) ** 3)
    ev_fcff = max(0.0, pv_explicit + pv_terminal)
    eq_fcff = max(0.0, ev_fcff - net_debt_bn - nci_bn)
    price_fcff = (eq_fcff * 1000.0) / shares_mn if shares_mn > 0 else 0.0

    # 2. Adjusted P/B trên nền Parent Equity (trừ NCI Mã 429) — KHÔNG phạt trùng dự phòng Mã 137 (30%)
    excess_recv_bn = max(0.0, recv_bn - 0.90 * parent_eq_bn)
    unprovisioned_excess_bn = max(0.0, excess_recv_bn - prov_bn)
    recv_haircut_bn = unprovisioned_excess_bn * recv_haircut
    adj_equity_bn = max(0.0, parent_eq_bn - recv_haircut_bn)
    eq_pb = max(0.0, adj_equity_bn * target_pb)
    price_pb = (eq_pb * 1000.0) / shares_mn if shares_mn > 0 else 0.0

    # 3. EV/EBITDA (30%) — chặn sàn Limited Liability >= 0
    ev_mult = ebitda_norm * target_ev_ebitda
    eq_mult = max(0.0, ev_mult - net_debt_bn - nci_bn)
    price_ev_ebitda = (eq_mult * 1000.0) / shares_mn if shares_mn > 0 else 0.0

    fair_value_vnd = 0.40 * price_fcff + 0.30 * price_pb + 0.30 * price_ev_ebitda
    buy_below_vnd = fair_value_vnd * max(0.0, 1.0 - mos_pct)
    upside_pct = (fair_value_vnd / cur_price - 1.0) if cur_price > 0 else 0.0
    backlog_cov = total_backlog / rev_norm if rev_norm > 0 else 0.0

    # Ma trận độ nhạy chính 5x5: Biên EBITDA x WACC + bảng kiểm tra độ nhạy DSO trong ΔNWC
    sensitivity = None
    dso_sensitivity = None
    if include_sensitivity:
        wacc_grid = [round(wacc + dw, 4) for dw in (-0.02, -0.01, 0.0, 0.01, 0.02)]
        m_grid = [-0.010, -0.005, 0.0, 0.005, 0.010]
        sens_data = {}
        for dm in m_grid:
            col_lbl = f"EBITDA {(blended_ebitda_m + dm)*100:.2f}%"
            sens_data[col_lbl] = [
                round(run_construction_valuation(params, wacc_override=w, margin_shock=dm, include_sensitivity=False)["fair_value_vnd"], 0)
                for w in wacc_grid
            ]
        sensitivity = pd.DataFrame(sens_data, index=[f"WACC {w*100:.2f}%" for w in wacc_grid])

        dso_rows = []
        for dd in (-30, -15, 0, 15, 30):
            r_d = run_construction_valuation(params, dso_shock_days=dd, include_sensitivity=False)
            dso_rows.append(
                {
                    "Kịch bản DSO": f"{dso_norm + dd:.0f} ngày ({dd:+d}d)",
                    "ΔNWC (Tỷ VND)": r_d["delta_nwc_bn"],
                    "FCFF Chuẩn hóa (Tỷ)": r_d["fcff_norm_bn"],
                    "Giá FCFF (VND/CP)": r_d["price_fcff_vnd"],
                    "Giá Blended (VND/CP)": r_d["fair_value_vnd"],
                }
            )
        dso_sensitivity = pd.DataFrame(dso_rows)

    return {
        "model_warnings": model_warnings,
        "method": "Blended (40% Normalized FCFF có ΔNWC + 30% Adjusted P/B chuẩn Mã 137 + 30% EV/EBITDA)",
        "wacc_info": wacc_info,
        "wacc_used": round(wacc, 5),
        "backlog_fdi_infra_bn": round(bl_fdi, 1),
        "backlog_residential_bn": round(bl_res, 1),
        "backlog_bn": round(total_backlog, 1),
        "backlog_coverage_yrs": round(backlog_cov, 2),
        "blended_ebitda_margin": round(blended_ebitda_m, 4),
        "ebitda_norm_bn": round(ebitda_norm, 2),
        "fcff_schedule_df": pd.DataFrame(schedule_rows),
        "pv_fcff_explicit_bn": round(pv_explicit, 2),
        "pv_terminal_bn": round(pv_terminal, 2),
        "delta_nwc_bn": round(delta_nwc_bn, 2),
        "fcff_norm_bn": round(fcff_norm, 2),
        "excess_recv_bn": round(excess_recv_bn, 2),
        "unprovisioned_excess_bn": round(unprovisioned_excess_bn, 2),
        "recv_haircut_bn": round(recv_haircut_bn, 2),
        "equity_bn": round(eq_total_bn, 2),
        "nci_bn": round(nci_bn, 2),
        "parent_equity_bn": round(parent_eq_bn, 2),
        "adj_equity_bn": round(adj_equity_bn, 2),
        "net_debt_bn": round(net_debt_bn, 2),
        "price_fcff_vnd": round(price_fcff, 0),
        "price_pb_vnd": round(price_pb, 0),
        "price_ev_ebitda_vnd": round(price_ev_ebitda, 0),
        "fair_value_vnd": round(fair_value_vnd, 0),
        "required_mos_pct": round(mos_pct, 4),
        "buy_below_vnd": round(buy_below_vnd, 0),
        "current_price_vnd": round(cur_price, 0),
        "upside_pct": round(upside_pct, 4),
        "sensitivity": sensitivity,
        "dso_sensitivity": dso_sensitivity,
    }


def run_bot_infra_valuation(
    params: dict[str, float],
    wacc_override: float | None = None,
    traffic_g_override: float | None = None,
    include_sensitivity: bool = True,
) -> dict[str, Any]:
    """
    Khung định giá chuyên biệt cho nhóm Hạ tầng & BOT thu phí (HHV, CII):
      - 60% SOTP + BOT Toll-Road DCF (chiết khấu dòng tiền thu phí hữu hạn theo thời hạn nhượng quyền còn lại)
      - 40% EV/EBITDA nhóm Hạ tầng thu phí
      - Ma trận độ nhạy 5×5: WACC vs Tăng trưởng lưu lượng & giá vé (g)
    """
    wacc_info = compute_wacc(params)
    wacc = wacc_override if wacc_override is not None else wacc_info["wacc"]
    tax = params["tax_rate"]

    toll_rev = max(0.0, params["annual_toll_rev_bn"])
    toll_ebitda_m = params["toll_ebitda_margin"]
    g_traffic = traffic_g_override if traffic_g_override is not None else params["toll_traffic_growth"]
    rem_yrs = max(1, int(round(params["remaining_concession_yrs"])))
    maint_capex_pct = max(0.0, params.get("toll_maint_capex_pct", 0.05))
    toll_dep_ratio = min(1.0, max(0.0, params.get("toll_dep_to_ebitda", 0.35)))
    overhaul_cycle = max(1, int(round(params.get("major_overhaul_cycle_yrs", 5.0))))
    overhaul_pct = max(0.0, params.get("major_overhaul_pct", 0.08))
    other_assets_bn = max(0.0, params.get("other_assets_net_bn", 0.0))
    target_ev_ebitda = params["target_ev_ebitda"]

    cash_bn = params.get("cash_bn", 0.0)
    debt_bn = params.get("total_debt_bn", 0.0)
    net_debt_bn = debt_bn - cash_bn
    eq_total_bn = max(0.0, params.get("equity_bn", 0.0))
    nci_bn = max(0.0, params.get("non_controlling_interest_bn", 0.0))
    parent_eq_bn = max(0.0, eq_total_bn - nci_bn)
    mos_pct = params.get("required_margin_of_safety_pct", 0.15)
    shares_mn = params["shares_outstanding_mn"]
    cur_price = params["current_price_vnd"]

    # 1) BOT Toll-Road DCF (60%): chiết khấu từng năm đến hết thời hạn thu phí
    pv_bot_concessions = 0.0
    fcf_yr1 = 0.0
    total_overhaul = 0.0
    bot_rows = []
    for t in range(1, rem_yrs + 1):
        rev_t = toll_rev * ((1.0 + g_traffic) ** t)
        ebitda_t = rev_t * toll_ebitda_m
        # Thuế TNDN thực tế trên thu phí (sau khấu hao hạ tầng ~40% EBITDA) & duy tu định kỳ
        depreciation_t = ebitda_t * toll_dep_ratio
        ebt_est_t = ebitda_t - depreciation_t
        tax_t = max(0.0, ebt_est_t) * tax
        maint_t = rev_t * maint_capex_pct
        overhaul_t = rev_t * overhaul_pct if overhaul_pct > 0 and t % overhaul_cycle == 0 else 0.0
        total_overhaul += overhaul_t
        fcf_t = ebitda_t - tax_t - maint_t - overhaul_t
        pv_t = fcf_t / ((1.0 + wacc) ** t)
        if t == 1:
            fcf_yr1 = fcf_t
        pv_bot_concessions += pv_t
        bot_rows.append({"Year": t, "Revenue_Bn": rev_t, "EBITDA_Bn": ebitda_t, "Depreciation_Bn": depreciation_t, "Tax_Bn": tax_t, "Maintenance_Bn": maint_t, "Overhaul_Bn": overhaul_t, "FCF_Bn": fcf_t, "PV_FCF_Bn": pv_t})

    ev_sotp_bn = pv_bot_concessions + other_assets_bn
    eq_sotp_bn = max(0.0, ev_sotp_bn - net_debt_bn - nci_bn)
    price_sotp = (eq_sotp_bn * 1000.0) / shares_mn if shares_mn > 0 else 0.0

    # 2) EV/EBITDA Hạ tầng (40%)
    ebitda_toll_bn = toll_rev * toll_ebitda_m
    ev_mult_bn = ebitda_toll_bn * target_ev_ebitda + other_assets_bn * 0.5
    eq_mult_bn = max(0.0, ev_mult_bn - net_debt_bn - nci_bn)
    price_ev_ebitda = (eq_mult_bn * 1000.0) / shares_mn if shares_mn > 0 else 0.0

    fair_value_vnd = max(0.0, 0.60 * price_sotp + 0.40 * price_ev_ebitda)
    buy_below_vnd = fair_value_vnd * max(0.0, 1.0 - mos_pct)
    upside_pct = (fair_value_vnd / cur_price - 1.0) if cur_price > 0 else 0.0

    sensitivity = None
    if include_sensitivity:
        wacc_grid = [round(wacc + dw, 4) for dw in (-0.015, -0.0075, 0.0, 0.0075, 0.015)]
        g_grid = [round(max(0.0, g_traffic + dg), 4) for dg in (-0.02, -0.01, 0.0, 0.01, 0.02)]
        sens_data = {}
        for gv in g_grid:
            col_lbl = f"Traffic g {gv*100:.1f}%"
            sens_data[col_lbl] = [
                round(run_bot_infra_valuation(params, wacc_override=w, traffic_g_override=gv, include_sensitivity=False)["fair_value_vnd"], 0)
                for w in wacc_grid
            ]
        sensitivity = pd.DataFrame(sens_data, index=[f"WACC {w*100:.2f}%" for w in wacc_grid])

    return {
        "method": "Blended Hạ tầng BOT (60% SOTP + Toll-Road DCF hữu hạn + 40% EV/EBITDA Hạ tầng)",
        "wacc_info": wacc_info,
        "wacc_used": round(wacc, 5),
        "model_warnings": [],
        "bot_schedule_df": pd.DataFrame(bot_rows),
        "total_overhaul_bn": round(total_overhaul, 2),
        "annual_toll_rev_bn": round(toll_rev, 1),
        "toll_ebitda_bn": round(ebitda_toll_bn, 1),
        "remaining_concession_yrs": rem_yrs,
        "toll_traffic_growth": round(g_traffic, 4),
        "fcf_yr1_bn": round(fcf_yr1, 1),
        "pv_bot_concessions_bn": round(pv_bot_concessions, 1),
        "other_assets_net_bn": round(other_assets_bn, 1),
        "ev_sotp_bn": round(ev_sotp_bn, 1),
        "equity_bn": round(eq_total_bn, 2),
        "nci_bn": round(nci_bn, 2),
        "parent_equity_bn": round(parent_eq_bn, 2),
        "net_debt_bn": round(net_debt_bn, 2),
        "price_sotp_vnd": round(price_sotp, 0),
        "price_ev_ebitda_vnd": round(price_ev_ebitda, 0),
        "fair_value_vnd": round(fair_value_vnd, 0),
        "required_mos_pct": round(mos_pct, 4),
        "buy_below_vnd": round(buy_below_vnd, 0),
        "current_price_vnd": round(cur_price, 0),
        "upside_pct": round(upside_pct, 4),
        "sensitivity": sensitivity,
    }


def evaluate_valuation(
    sector: str,
    df_assumptions: pd.DataFrame,
    df_projects: pd.DataFrame,
) -> dict[str, Any]:
    """Điểm vào chuẩn cho Valuation Engine — CHỈ chạy khi đủ tham số ở cột Locked_Value."""
    locked = get_locked_param_map(df_assumptions)
    required_common = [
        "current_price_vnd",
        "shares_outstanding_mn",
        "beta",
        "rf_rate",
        "erp",
        "cost_of_debt_pretax",
        "tax_rate",
        "cash_bn",
        "total_debt_bn",
    ]
    if sector == SECTOR_REAL_ESTATE:
        required_keys = required_common + ["inventory_haircut_pct", "nav_discount_pct"]
    elif sector == SECTOR_BOT_INFRA:
        required_keys = required_common + [
            "annual_toll_rev_bn",
            "toll_ebitda_margin",
            "toll_traffic_growth",
            "remaining_concession_yrs",
            "target_ev_ebitda",
        ]
    else:
        required_keys = required_common + [
            "backlog_fdi_infra_bn",
            "backlog_residential_bn",
            "ebitda_margin_fdi_infra",
            "ebitda_margin_residential",
            "normalized_rev_bn",
            "dso_days_norm",
            "dpo_days_norm",
            "nwc_rev_growth",
            "capex_to_rev",
            "terminal_growth",
            "equity_bn",
            "bad_debt_provision_bn",
            "receivables_haircut_pct",
            "target_pb_multiple",
            "target_ev_ebitda",
        ]

    missing = [k for k in required_keys if k not in locked]

    if missing:
        return {
            "ready": False,
            "missing_locked_params": missing,
            "message": "Chưa đủ giả định ở trạng thái LOCKED. Vui lòng duyệt khóa các tham số DRAFT trong Tab Data Room & Delta Sync trước khi định giá.",
        }

    validation_errors = []
    if locked.get("current_price_vnd", 0) < 0:
        validation_errors.append("Giá cổ phiếu hiện tại không được âm.")
    if locked.get("shares_outstanding_mn", 0) <= 0:
        validation_errors.append("Số cổ phiếu lưu hành phải lớn hơn 0.")
    for key in ("tax_rate", "nav_discount_pct", "corp_overhead_pct"):
        if key in locked and not 0 <= locked[key] <= 1:
            validation_errors.append(f"Tham số {key} phải nằm trong khoảng 0–1.")
    if sector == SECTOR_REAL_ESTATE and not 0 <= locked.get("inventory_haircut_pct", 0) <= 1:
        validation_errors.append("Tham số inventory_haircut_pct phải nằm trong khoảng 0–1.")
    if validation_errors:
        return {"ready": False, "validation_errors": validation_errors, "message": "Giả định đầu vào không hợp lệ: " + " ".join(validation_errors)}

    try:
        compute_wacc(locked)
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        return {"ready": False, "validation_errors": [str(exc)], "message": f"Không thể định giá do đầu vào không hợp lệ: {exc}"}

    if sector == SECTOR_REAL_ESTATE:
        res = run_real_estate_valuation(locked, df_projects)
    elif sector == SECTOR_BOT_INFRA:
        res = run_bot_infra_valuation(locked)
    else:
        res = run_construction_valuation(locked)
    res["ready"] = True
    res["validation_errors"] = []
    res["locked_params"] = locked
    return res
