"""
Lõi Forensic Accounting & Risk Scoring Engine chuẩn VAS (Thông tư 200) — Phiên bản v2.0.
Khắc phục triệt để các sai lệch kế toán đặc thù tại Việt Nam:
  - Khớp nối CĐKT–LCTT: kiểm soát chênh lệch Tiền lõi (Mã 110) & tăng đột biến ĐTNH (Mã 120/123)
  - Core EBIT (loại thu nhập tài chính phi cốt lõi) & ICR Chuẩn hóa (chống bẫy chậm trả lãi < 4.5%)
  - CFO/LNST 3Y không hardcode -1.00x; hiển thị chính xác lỗ lũy kế & đốt tiền thực tế
  - Gỡ Altman Z'' khỏi thang chấm điểm 100 (giữ tham khảo phụ lục vì bị bóp méo bởi tồn kho BĐS)
  - Điều kiện tương tác ngành BĐS (không phạt oan tích lũy quỹ đất ít vay, bắt rủi ro đình trệ tài sản)
  - Trục đặc thù Xây dựng & Hạ tầng: (Phải thu KH + Tiến độ Mã 134)/VCSH, DSO - DPO, kiểm soát né trích lập Mã 137
  - Tách Layer 2 Thuyết minh thành Overlay & Cơ chế Sàn rủi ro (Risk Floor Override)
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from src.academic_models import compute_academic_metrics

from src.config import (
    BENEISH_THRESHOLD,
    SECTOR_REAL_ESTATE,
    START_YEAR,
)


def _safe_div(num: float, den: float, default: float = np.nan) -> float:
    if den is None or np.isnan(den) or abs(den) < 1e-9:
        return default
    if num is None or np.isnan(num):
        return default
    return float(num / den)


def _clip(val: float, lo: float, hi: float) -> float:
    if np.isnan(val):
        return np.nan
    return float(max(lo, min(hi, val)))


def compute_forensic_metrics(df_vas: pd.DataFrame) -> pd.DataFrame:
    """Tính toàn bộ chỉ số Forensic chuẩn VAS theo chuỗi thời gian năm."""
    if df_vas.empty:
        return df_vas.copy()

    df = df_vas.sort_values("year").reset_index(drop=True).copy()
    n = len(df)

    metric_cols = [
        "gross_margin",
        "asset_turnover",
        "core_roa",
        "cfo_3y_sum",
        "ni_3y_sum",
        "cfo_3y_to_avg_assets",
        "cfo_to_ni",
        "cfo_to_ni_3y",
        "accrual_ratio",
        "effective_cash_buf",
        "cash_recon_gap",
        "delta_st_htm_inv",
        "equity_non_ni_change",
        "st_debt_to_cash",
        "adv_suppliers_to_assets",
        "adv_suppliers_yoy",
        "debt_rollover_ratio",
        "nci_to_equity",
        "parent_ni_share",
        "net_debt_to_equity",
        "avg_total_debt",
        "eff_interest_raw",
        "eff_interest_norm",
        "interest_rate_implied",
        "icr_reported",
        "icr_cash",
        "icr_norm",
        "dso_days",
        "dpo_days",
        "dso_minus_dpo",
        "op_recv_to_equity",
        "prov_to_recv",
        "recv_to_assets",
        "other_recv_to_assets",
        "poc_recv_to_rev",
        "proj_inv_to_assets",
        "proj_inv_yoy",
        "net_debt_yoy",
        "advances_to_inv",
        "beneish_m_score",
        "altman_zpp",
        "dsri",
        "gmi",
        "aqi",
        "sgi",
        "depi",
        "sgai",
        "lvgi",
        "tata",
    ]
    for c in metric_cols:
        df[c] = np.nan

    bool_cols = [
        "cash_recon_anomaly",
        "st_inv_anomaly",
        "equity_jump_anomaly",
        "is_icr_stressed",
        "non_core_ebit_anomaly",
    ]
    for c in bool_cols:
        df[c] = False

    for i in range(n):
        r = df.iloc[i]
        ta = r["total_assets"]
        rev = r["revenue"]
        cogs = r["cogs"]
        ni = r["net_income"]
        cfo = r["cfo"]
        cfi = r["cfi"]
        net_cf = r["net_cf"]
        eq = r["equity"]
        tl = r["total_liabilities"]
        core_ebit = r["core_ebit"]
        ebit = r["ebit"]
        gross_profit = r["gross_profit"]
        fin_income_val = float(r.get("fin_income", 0.0) or 0.0)
        bcc_l2_raw = r.get("verified_bcc_profit_bn", np.nan)
        bcc_adj = (
            min(float(bcc_l2_raw), max(0.0, fin_income_val))
            if (pd.notna(bcc_l2_raw) and float(bcc_l2_raw) > 0.0)
            else 0.0
        )
        adj_core_ebit = core_ebit + bcc_adj
        cash_core = r["cash"]
        st_htm = r["st_htm_inv"]
        df.at[i, "adv_suppliers_to_assets"] = _safe_div(r.get("advances_to_suppliers", np.nan), ta)
        if i > 0 and df.iloc[i - 1].get("advances_to_suppliers", 0.0) > 0:
            df.at[i, "adv_suppliers_yoy"] = _safe_div(
                r.get("advances_to_suppliers", np.nan) - df.iloc[i - 1].get("advances_to_suppliers", 0.0),
                df.iloc[i - 1].get("advances_to_suppliers", 0.0),
            )
        repayment = float(r.get("debt_repayment", 0.0) or 0.0)
        if repayment > 10.0:
            df.at[i, "debt_rollover_ratio"] = _safe_div(r.get("debt_proceeds", np.nan), repayment)
        df.at[i, "nci_to_equity"] = _safe_div(r.get("non_controlling_interest", np.nan), eq) if eq > 0 else np.nan
        df.at[i, "parent_ni_share"] = _safe_div(r.get("parent_net_income", np.nan), ni) if ni > 10.0 else np.nan

        df.at[i, "gross_margin"] = _safe_div(gross_profit, rev)
        df.at[i, "asset_turnover"] = _safe_div(rev, ta)
        df.at[i, "core_roa"] = _safe_div(adj_core_ebit, ta)
        df.at[i, "cfo_to_ni"] = _safe_div(cfo, ni) if ni > 0 else np.nan
        df.at[i, "accrual_ratio"] = _safe_div(ni - cfo, ta)

        # Tổng CFO & Tổng LNST trượt 3 năm (KHÔNG hardcode -1.00x khi lỗ lũy kế)
        w_start = max(0, i - 2)
        cfo_3y = float(df.loc[w_start:i, "cfo"].sum())
        ni_3y = float(df.loc[w_start:i, "net_income"].sum())
        avg_ta_3y = float(df.loc[w_start:i, "total_assets"].mean())
        df.at[i, "cfo_3y_sum"] = cfo_3y
        df.at[i, "ni_3y_sum"] = ni_3y
        df.at[i, "cfo_3y_to_avg_assets"] = _safe_div(cfo_3y, avg_ta_3y)
        if ni_3y > 0:
            df.at[i, "cfo_to_ni_3y"] = _safe_div(cfo_3y, ni_3y)

        # --- KIỂM SOÁT KHỚP NỐI CĐKT–LCTT & ĐỆM THANH KHOẢN ---
        st_inv_anom = False
        cash_recon_anom = False
        eq_jump_anom = False
        if i > 0:
            p = df.iloc[i - 1]
            delta_cash = cash_core - p["cash"]
            fx_cash_effect = float(r.get("fx_cash_effect", 0.0) or 0.0)
            recon_gap = delta_cash - (net_cf + fx_cash_effect)
            df.at[i, "cash_recon_gap"] = recon_gap
            cash_prev_safe = max(float(p["cash"]), 1.0)
            # Khớp nối Tiền – LCTT: chuẩn hóa theo quy mô Tiền đầu kỳ (>5% & >100 tỷ) hoặc >1% Tổng TS
            if (abs(recon_gap) / cash_prev_safe > 0.05 and abs(recon_gap) > 100.0) or (
                ta > 0 and abs(recon_gap) / ta > 0.01 and abs(recon_gap) > 50.0
            ):
                cash_recon_anom = True

            # Quy tắc 2: ĐTNH HTM tăng đột biến (> 50% YoY và > 2% Tổng TS) NHƯNG KHÔNG có dòng tiền chi đầu tư CFI tương ứng
            delta_htm = st_htm - p["st_htm_inv"]
            df.at[i, "delta_st_htm_inv"] = delta_htm
            htm_yoy_jump = (p["st_htm_inv"] <= 1.0) or (delta_htm / p["st_htm_inv"] > 0.50)
            if ta > 0 and delta_htm > 0.02 * ta and htm_yoy_jump:
                cfi_outflow = max(0.0, -cfi)
                if cfi >= 0.0 or delta_htm > (cfi_outflow * 1.2 + 0.01 * ta):
                    st_inv_anom = True

            # Biến động VCSH bất thường hai chiều ngoài LNST (hoán đổi nợ / tăng vốn HOẶC mua CP quỹ / rút vốn lớn)
            eq_non_ni = (eq - p["equity"]) - ni
            df.at[i, "equity_non_ni_change"] = eq_non_ni
            if p["equity"] > 0 and (abs(eq_non_ni) / p["equity"]) >= 0.05 and abs(eq_non_ni) >= 500.0:
                eq_jump_anom = True

            # Tốc độ tăng trưởng Tồn kho dự án YoY (dùng cho YoY Growth Penalty Nhóm 3)
            if float(p["project_inventory"]) > 10.0:
                df.at[i, "proj_inv_yoy"] = (float(r["project_inventory"]) - float(p["project_inventory"])) / float(p["project_inventory"])

        df.at[i, "cash_recon_anomaly"] = cash_recon_anom
        df.at[i, "st_inv_anomaly"] = st_inv_anom
        df.at[i, "equity_jump_anomaly"] = eq_jump_anom

        # Đệm tiền mặt hiệu dụng (chốt chặn chống trừ kép giữa Layer 1 ST Inv Jump và Layer 2 restricted_cash_bn):
        # Tiền_bị_loại_tổng = max(Mã 123 nếu ST Inv Jump, restricted_cash_bn)
        restricted_cash_raw = r.get("restricted_cash_bn", np.nan)
        restricted_cash = float(restricted_cash_raw) if (pd.notna(restricted_cash_raw) and float(restricted_cash_raw) > 0) else 0.0
        excluded_by_st_inv = st_htm if st_inv_anom else 0.0
        total_cash_excluded = max(excluded_by_st_inv, restricted_cash)
        eff_cash = max(0.0, (cash_core + st_htm) - total_cash_excluded)
        df.at[i, "effective_cash_buf"] = eff_cash

        if i > 0:
            p = df.iloc[i - 1]
            p_eff_cash = float(df.at[i - 1, "effective_cash_buf"]) if pd.notna(df.at[i - 1, "effective_cash_buf"]) else (float(p["cash"]) + float(p["st_htm_inv"]))
            p_net_debt = float(p["total_debt"]) - p_eff_cash
            cur_net_debt_now = float(r["total_debt"]) - eff_cash
            if p_net_debt > 100.0:
                df.at[i, "net_debt_yoy"] = (cur_net_debt_now - p_net_debt) / p_net_debt

        cash_buf_safe = max(eff_cash, 0.01)
        df.at[i, "st_debt_to_cash"] = _safe_div(r["st_debt"], cash_buf_safe)
        net_debt = r["total_debt"] - eff_cash
        df.at[i, "net_debt_to_equity"] = _safe_div(net_debt, eq) if eq > 0 else np.nan

        # --- CORE EBIT & ICR CHUẨN HÓA (CHỐNG BẪY CHẬM TRẢ LÃI) ---
        avg_debt = r["total_debt"] if i == 0 else (r["total_debt"] + df.iloc[i - 1]["total_debt"]) / 2.0
        df.at[i, "avg_total_debt"] = avg_debt

        int_exp = r["interest_expense"]
        int_paid = r["interest_paid"]
        eff_int_raw = max(int_exp, int_paid)
        df.at[i, "eff_interest_raw"] = eff_int_raw
        df.at[i, "icr_reported"] = _safe_div(ebit, int_exp) if int_exp > 0.01 else np.nan
        df.at[i, "icr_cash"] = _safe_div(core_ebit, eff_int_raw) if eff_int_raw > 0.01 else np.nan

        implied_rate = _safe_div(eff_int_raw, avg_debt) if avg_debt > 0.1 else np.nan
        df.at[i, "interest_rate_implied"] = implied_rate

        cap_int_l2 = r.get("capitalized_interest_bn", np.nan)
        is_stressed = False
        if pd.notna(cap_int_l2) and float(cap_int_l2) >= 0.0:
            # Ưu tiên Layer 2: max(Lãi vay KQKD + Lãi vay vốn hóa, Lãi vay thực trả LCTT)
            eff_int_base = max(int_exp + float(cap_int_l2), int_paid)
        else:
            eff_int_base = eff_int_raw

        # Luôn kiểm tra sàn lãi suất 8% khi nợ vay trọng yếu, có nợ ròng dương, và lãi suất hàm ý < 4.5%
        implied_check = _safe_div(eff_int_base, avg_debt) if avg_debt > 0.1 else np.nan
        debt_material = (ta > 0) and (avg_debt / ta >= 0.10) and (net_debt > 0.0)
        if debt_material and pd.notna(implied_check) and implied_check < 0.045:
            eff_int_norm = avg_debt * 0.08
            is_stressed = True
        else:
            eff_int_norm = eff_int_base

        df.at[i, "eff_interest_norm"] = eff_int_norm
        df.at[i, "is_icr_stressed"] = is_stressed
        df.at[i, "icr_norm"] = _safe_div(adj_core_ebit, eff_int_norm) if eff_int_norm > 0.01 else np.nan

        # Bất thường lợi nhuận phi cốt lõi (so sánh EBIT với Core EBIT đã cộng LN BCC xác minh)
        if (
            ebit > 0
            and gross_profit > 0
            and (ebit > (gross_profit + bcc_adj) * 1.10)
            and ((ebit - adj_core_ebit) >= 100.0 or (ta > 0 and (ebit - adj_core_ebit) / ta > 0.005))
        ):
            df.at[i, "non_core_ebit_anomaly"] = True

        # --- PHẢI THU, TIẾN ĐỘ, DỰ PHÒNG & TỒN KHO ĐẶC THÙ VAS ---
        op_recv = r["trade_receivables"] + r["poc_receivables"]
        df.at[i, "dso_days"] = _safe_div(op_recv, rev) * 365.0 if rev > 0 else np.nan
        df.at[i, "dpo_days"] = _safe_div(r["accounts_payable"], cogs) * 365.0 if cogs > 0 else np.nan
        if pd.notna(df.at[i, "dso_days"]) and pd.notna(df.at[i, "dpo_days"]):
            df.at[i, "dso_minus_dpo"] = df.at[i, "dso_days"] - df.at[i, "dpo_days"]
        df.at[i, "op_recv_to_equity"] = _safe_div(op_recv, eq) if eq > 0 else np.nan

        total_recv_net = r["st_receivables"] + r["lt_receivables"]
        total_prov = r["total_bad_debt_provision"]
        df.at[i, "prov_to_recv"] = _safe_div(total_prov, total_recv_net + total_prov) if (total_recv_net + total_prov) > 0.1 else np.nan
        df.at[i, "recv_to_assets"] = _safe_div(total_recv_net, ta)
        df.at[i, "other_recv_to_assets"] = _safe_div(r["other_and_loan_receivables"], ta)
        df.at[i, "poc_recv_to_rev"] = _safe_div(r["poc_receivables"], rev) if rev > 0 else np.nan
        df.at[i, "proj_inv_to_assets"] = _safe_div(r["project_inventory"], ta)
        df.at[i, "advances_to_inv"] = (
            _safe_div(r["customer_advances"], r["project_inventory"]) if r["project_inventory"] > 0.1 else np.nan
        )

        # Altman Z''-Score gốc (CHỈ ĐỂ THAM KHẢO PHỤ LỤC — KHÔNG CHẤM ĐIỂM)
        x1 = _safe_div(r["current_assets"] - r["current_liabilities"], ta, 0.0)
        x2 = _safe_div(r["retained_earnings"], ta, 0.0)
        x3 = _safe_div(ebit, ta, 0.0)
        x4 = _safe_div(eq, tl, 0.0) if tl > 0 else 5.0
        df.at[i, "altman_zpp"] = 3.25 + 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4

        # Beneish M-Score (cần năm t-1)
        if i > 0:
            p = df.iloc[i - 1]
            # DSRI: ưu tiên Phải thu KH (Mã 131), chỉ dùng Mã 130 nếu Mã 131 thiếu
            use_trade = (r["trade_receivables"] > 0.01) and (p["trade_receivables"] > 0.01)
            rec_t = _safe_div(r["trade_receivables"] if use_trade else r["st_receivables"], rev)
            rec_p = _safe_div(p["trade_receivables"] if use_trade else p["st_receivables"], p["revenue"])
            dsri = _clip(_safe_div(rec_t, rec_p, 1.0), 0.2, 5.0)

            # GMI: khi biên LNG năm nay <= 1% (hoặc âm) trong khi năm trước dương -> chạm trần xấu nhất 5.0
            gm_t = _safe_div(gross_profit, rev, 0.0)
            gm_p = _safe_div(p["gross_profit"], p["revenue"], 0.0)
            if gm_t <= 0.01:
                gmi = 5.0 if gm_p > 0.01 else 1.0
            else:
                gmi = _clip(_safe_div(gm_p, gm_t, 1.0), 0.2, 5.0)

            hard_t = r["current_assets"] + r["ppe_net"] + r["investment_property"]
            hard_p = p["current_assets"] + p["ppe_net"] + p["investment_property"]
            aq_t = 1.0 - _safe_div(hard_t, ta, 1.0)
            aq_p = 1.0 - _safe_div(hard_p, p["total_assets"], 1.0)
            aqi = _clip(_safe_div(aq_t, aq_p, 1.0), 0.2, 5.0) if aq_p > 0.01 else 1.0

            sgi = _clip(_safe_div(rev, p["revenue"], 1.0), 0.2, 5.0)

            # DEPI: dùng tổng TSCĐ (Mã 220 gồm cả TSCĐ vô hình BOT) + BĐS đầu tư ở mẫu số (khớp phạm vi Mã 02 LCTT)
            dep_base_t = r["depreciation"] + r["fixed_assets"] + r["investment_property"]
            dep_base_p = p["depreciation"] + p["fixed_assets"] + p["investment_property"]
            dep_rate_t = _safe_div(r["depreciation"], dep_base_t, 0.0)
            dep_rate_p = _safe_div(p["depreciation"], dep_base_p, 0.0)
            depi = _clip(_safe_div(dep_rate_p, dep_rate_t, 1.0), 0.2, 3.0) if dep_rate_t > 0.005 else 1.0

            sga_t = _safe_div(r["sga_expense"], rev, 0.0)
            sga_p = _safe_div(p["sga_expense"], p["revenue"], 0.0)
            sgai = _clip(_safe_div(sga_t, sga_p, 1.0), 0.2, 4.0) if sga_p > 0.005 else 1.0

            lev_t = _safe_div(tl, ta, 0.0)
            lev_p = _safe_div(p["total_liabilities"], p["total_assets"], 0.0)
            lvgi = _clip(_safe_div(lev_t, lev_p, 1.0), 0.2, 3.0) if lev_p > 0.01 else 1.0

            tata = _clip(_safe_div(ni - cfo, ta, 0.0), -0.5, 0.5)

            m_score = (
                -4.84
                + 0.92 * dsri
                + 0.528 * gmi
                + 0.404 * aqi
                + 0.892 * sgi
                + 0.115 * depi
                - 0.172 * sgai
                + 4.679 * tata
                - 0.327 * lvgi
            )
            df.at[i, "dsri"] = dsri
            df.at[i, "gmi"] = gmi
            df.at[i, "aqi"] = aqi
            df.at[i, "sgi"] = sgi
            df.at[i, "depi"] = depi
            df.at[i, "sgai"] = sgai
            df.at[i, "lvgi"] = lvgi
            df.at[i, "tata"] = tata
            df.at[i, "beneish_m_score"] = m_score

    return df


def _add_flag(
    flags: list[dict[str, str]],
    severity: str,
    category: str,
    title: str,
    detail: str,
) -> None:
    flags.append(
        {
            "severity": severity,
            "category": category,
            "title": title,
            "detail": detail,
        }
    )


def score_row_forensic(row: pd.Series, sector: str) -> dict[str, Any]:
    """
    Chấm điểm rủi ro Forensic (0–100, thuần Layer 1) + Lớp ghi đè Sàn rủi ro (Risk Floor & Layer 2 Overlay).
    """
    flags: list[dict[str, str]] = []
    layer2_flags: list[dict[str, str]] = []
    breakdown: list[dict[str, Any]] = []
    score = 0.0

    st_debt_cash = row.get("st_debt_to_cash", np.nan)
    net_d_e = row.get("net_debt_to_equity", np.nan)
    icr_norm = row.get("icr_norm", np.nan)
    is_icr_stressed = bool(row.get("is_icr_stressed", False))
    implied_rate = row.get("interest_rate_implied", np.nan)
    cfo = float(row.get("cfo", 0.0) or 0.0)
    ni = float(row.get("net_income", 0.0) or 0.0)
    cfo_3y = float(row.get("cfo_3y_sum", 0.0) or 0.0)
    ni_3y = float(row.get("ni_3y_sum", 0.0) or 0.0)
    cfo_ni_3y = row.get("cfo_to_ni_3y", np.nan)
    accrual = row.get("accrual_ratio", np.nan)
    other_recv = row.get("other_recv_to_assets", np.nan)
    recv_assets = row.get("recv_to_assets", np.nan)
    dso = row.get("dso_days", np.nan)
    dso_minus_dpo = row.get("dso_minus_dpo", np.nan)
    op_recv_eq = row.get("op_recv_to_equity", np.nan)
    prov_to_recv = row.get("prov_to_recv", np.nan)
    proj_inv = row.get("proj_inv_to_assets", np.nan)
    adv_inv = row.get("advances_to_inv", np.nan)
    asset_to = row.get("asset_turnover", np.nan)
    core_roa = row.get("core_roa", np.nan)
    gm = row.get("gross_margin", np.nan)
    m_score = row.get("beneish_m_score", np.nan)
    eff_cash = float(row.get("effective_cash_buf", 0.0) or 0.0)
    eq_val = float(row.get("equity", 0.0) or 0.0)

    st_inv_anom = bool(row.get("st_inv_anomaly", False))
    cash_recon_anom = bool(row.get("cash_recon_anomaly", False))
    eq_jump_anom = bool(row.get("equity_jump_anomaly", False))
    non_core_ebit_anom = bool(row.get("non_core_ebit_anomaly", False))

    if sector == SECTOR_REAL_ESTATE:
        # ================= PROFILE BẤT ĐỘNG SẢN =================
        low_leverage_safe = (
            pd.notna(net_d_e) and net_d_e < 0.60 and pd.notna(st_debt_cash) and st_debt_cash < 1.00
        )

        # 1. THANH KHOẢN & NỢ NGẮN HẠN (Tối đa 30 điểm)
        liq_pts = 0.0
        if pd.notna(st_debt_cash):
            if st_debt_cash >= 2.5:
                liq_pts += 12.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Thanh khoản & Nợ ngắn hạn",
                    "Nợ vay ngắn hạn vượt xa đệm tiền mặt khả dụng",
                    f"Vay ngắn hạn / Tiền mặt khả dụng = {st_debt_cash:.2f}x (ngưỡng rủi ro >= 2.5x). Áp lực đáo hạn cao.",
                )
            elif st_debt_cash >= 1.2:
                liq_pts += 6.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Thanh khoản & Nợ ngắn hạn",
                    "Đệm tiền mặt mỏng so với vay ngắn hạn",
                    f"Vay ngắn hạn / Tiền mặt khả dụng = {st_debt_cash:.2f}x. Cần theo dõi dòng tiền đáo hạn.",
                )

        if eq_val <= 0:
            liq_pts += 9.0
            _add_flag(
                flags,
                "HIGH",
                "Thanh khoản & Nợ ngắn hạn",
                "Âm vốn chủ sở hữu",
                f"Vốn chủ sở hữu = {eq_val:,.1f} tỷ VND (<= 0). Rủi ro mất khả năng thanh toán nghiêm trọng.",
            )
        elif pd.notna(net_d_e):
            if net_d_e >= 1.2:
                liq_pts += 9.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Thanh khoản & Nợ ngắn hạn",
                    "Đòn bẩy nợ vay ròng quá cao",
                    f"Nợ vay ròng / VCSH = {net_d_e:.2f}x (vượt ngưỡng an toàn BĐS 1.2x).",
                )
            elif net_d_e >= 0.7:
                liq_pts += 4.5

        if pd.notna(icr_norm):
            icr_tag = " [đã áp sàn lãi suất 8%]" if is_icr_stressed else ""
            if icr_norm < 1.5:
                liq_pts += 9.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Thanh khoản & Nợ ngắn hạn",
                    "Khả năng trả lãi từ vận hành lõi yếu",
                    f"Core EBIT / Lãi vay chuẩn hóa = {icr_norm:.2f}x (< 1.5x){icr_tag}. Gánh nặng lãi vay đe dọa lợi nhuận lõi.",
                )
            elif icr_norm < 3.0:
                liq_pts += 4.5

        liq_capped = min(30.0, liq_pts)
        score += liq_capped
        breakdown.append(
            {
                "group": "Thanh khoản & Nợ ngắn hạn",
                "score": round(liq_capped, 1),
                "max_score": 30.0,
                "metrics": f"Vay NH/Tiền={st_debt_cash:.2f}x | Nợ ròng/VCSH={net_d_e:.2f}x | ICR chuẩn hóa={icr_norm:.2f}x"
                if pd.notna(st_debt_cash) and pd.notna(net_d_e) and pd.notna(icr_norm)
                else "Kiểm tra Vay NH/Tiền, Nợ ròng/VCSH, ICR chuẩn hóa",
            }
        )

        # 2. CHẤT LƯỢNG DÒNG TIỀN (Tối đa 25 điểm — có điều kiện tương tác đòn bẩy thấp)
        cf_pts = 0.0
        if ni_3y <= 0 and cfo_3y < 0:
            cf_pts += 15.0
            _add_flag(
                flags,
                "HIGH",
                "Chất lượng Dòng tiền",
                "Lỗ lũy kế 3 năm kèm đốt tiền mặt kinh doanh",
                f"Lũy kế 3 năm: LNST = {ni_3y:,.1f} tỷ VND, CFO = {cfo_3y:,.1f} tỷ VND. Doanh nghiệp vừa thua lỗ vừa thâm hụt dòng tiền thực.",
            )
        elif ni_3y <= 0 and cfo_3y >= 0:
            cf_pts += 6.0
            _add_flag(
                flags,
                "MEDIUM",
                "Chất lượng Dòng tiền",
                "Lỗ lũy kế 3 năm dù dòng tiền kinh doanh dương",
                f"Lũy kế 3 năm: LNST = {ni_3y:,.1f} tỷ VND (<= 0), CFO = {cfo_3y:,.1f} tỷ VND. Cần kiểm tra chất lượng thu hồi vốn/bán tài sản.",
            )
        elif pd.notna(cfo_ni_3y):
            if cfo_ni_3y < 0.0:
                cf_pts += 15.0
                if not low_leverage_safe:
                    _add_flag(
                        flags,
                        "HIGH",
                        "Chất lượng Dòng tiền",
                        "CFO tích lũy 3 năm âm dù có báo lãi",
                        f"Tổng CFO 3 năm = {cfo_3y:,.1f} tỷ so với Tổng LNST 3 năm = {ni_3y:,.1f} tỷ (CFO/LNST = {cfo_ni_3y:.2f}x).",
                    )
                else:
                    _add_flag(
                        flags,
                        "MEDIUM",
                        "Chất lượng Dòng tiền",
                        "CFO tích lũy 3 năm âm (đã giảm nhẹ do đòn bẩy an toàn)",
                        f"Tổng CFO 3 năm = {cfo_3y:,.1f} tỷ (LNST 3Y = {ni_3y:,.1f} tỷ); cần đối chiếu tiến độ tích lũy quỹ đất.",
                    )
            elif cfo_ni_3y < 0.5:
                cf_pts += 8.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Chất lượng Dòng tiền",
                    "Tỷ lệ chuyển hóa lợi nhuận thành tiền thấp (3 năm)",
                    f"Tổng CFO / Tổng LNST (3 năm) = {cfo_ni_3y:.2f}x (< 0.5x).",
                )

        if cfo < 0 and ni > 0:
            cf_pts += 5.0
        if pd.notna(accrual) and accrual > 0.08:
            cf_pts += 5.0
            if not low_leverage_safe:
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Chất lượng Dòng tiền",
                    "Tỷ trọng lợi nhuận dồn tích (Accruals) cao",
                    f"(LNST - CFO) / Tổng tài sản = {accrual*100:.1f}% (> 8%).",
                )

        if low_leverage_safe and ni_3y > 0:
            cf_pts *= 0.5

        cf_capped = min(25.0, cf_pts)
        score += cf_capped
        cf_str = f"CFO 3Y={cfo_3y:,.0f} tỷ / LNST 3Y={ni_3y:,.0f} tỷ"
        if pd.notna(cfo_ni_3y):
            cf_str = f"CFO/LNST (3Y)={cfo_ni_3y:.2f}x | Accrual={accrual*100:.1f}%" if pd.notna(accrual) else f"CFO/LNST (3Y)={cfo_ni_3y:.2f}x"
        breakdown.append(
            {
                "group": "Chất lượng Dòng tiền",
                "score": round(cf_capped, 1),
                "max_score": 25.0,
                "metrics": cf_str + (" (đòn bẩy thấp)" if (low_leverage_safe and ni_3y > 0) else ""),
            }
        )

        # 3. TỒN KHO DỰ ÁN & SỨC BÁN / ĐÌNH TRỆ TÀI SẢN (Tối đa 20 điểm)
        inv_pts = 0.0
        if pd.notna(proj_inv) and proj_inv > 0.45:
            if pd.notna(adv_inv) and adv_inv < 0.15:
                if low_leverage_safe:
                    inv_pts += 5.0
                    _add_flag(
                        flags,
                        "MEDIUM",
                        "Tồn kho dự án & Sức bán",
                        "Tồn kho dự án cao, trả trước thấp (đòn bẩy thấp)",
                        f"Tồn kho dự án = {proj_inv*100:.1f}% Tổng TS, Trả trước / Tồn kho = {adv_inv*100:.1f}%. Áp lực tài chính thấp nhờ đòn bẩy an toàn.",
                    )
                else:
                    inv_pts += 15.0
                    _add_flag(
                        flags,
                        "HIGH",
                        "Tồn kho dự án & Sức bán",
                        "Tồn kho dự án lớn nhưng Người mua trả tiền trước rất thấp",
                        f"Tồn kho dự án = {proj_inv*100:.1f}% Tổng TS, nhưng Người mua trả trước / Tồn kho chỉ {adv_inv*100:.1f}% (< 15%) trong khi đòn bẩy cao.",
                    )
            elif pd.notna(adv_inv) and adv_inv < 0.30:
                inv_pts += 3.5 if low_leverage_safe else 7.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Tồn kho dự án & Sức bán",
                    "Tỷ lệ bán hàng trả trước ở mức trung bình thấp",
                    f"Người mua trả trước / Tồn kho dự án = {adv_inv*100:.1f}% (Tồn kho = {proj_inv*100:.1f}% Tổng TS).",
                )
        elif pd.notna(adv_inv) and adv_inv < 0.10 and pd.notna(proj_inv) and proj_inv > 0.25:
            inv_pts += 4.0 if low_leverage_safe else 8.0

        # Kiểm soát rủi ro đình trệ tài sản (tổng quát, không hardcode tên mã)
        stagnant_assets = (
            pd.notna(proj_inv)
            and proj_inv >= 0.35
            and pd.notna(asset_to)
            and asset_to < 0.12
            and ((pd.notna(core_roa) and core_roa < 0.02) or (pd.notna(other_recv) and other_recv >= 0.15))
        )
        if stagnant_assets:
            inv_pts += 8.0
            _add_flag(
                flags,
                "MEDIUM",
                "Tồn kho dự án & Sức bán",
                "Rủi ro đình trệ tài sản / vòng quay dự án quá chậm",
                f"Tồn kho dự án = {proj_inv*100:.1f}% Tổng TS nhưng Doanh thu/Tổng TS chỉ {asset_to*100:.1f}% và Core Operating ROA = {(core_roa or 0)*100:.1f}%.",
            )

        # YoY Growth Penalty 2 tầng: Tồn kho dự án tăng > 50% YoY đi kèm Nợ vay ròng tăng > 40% YoY
        inv_yoy = row.get("proj_inv_yoy", np.nan)
        nd_yoy = row.get("net_debt_yoy", np.nan)
        if pd.notna(inv_yoy) and inv_yoy > 0.50 and pd.notna(nd_yoy) and nd_yoy > 0.40:
            if pd.isna(adv_inv) or adv_inv < 0.30:
                inv_pts += 5.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Tồn kho dự án & Sức bán",
                    "Mở rộng tồn kho & đòn bẩy nợ ròng quá nóng khi sức bán yếu (YoY Growth Penalty)",
                    f"Tồn kho dự án tăng +{inv_yoy*100:.1f}% YoY đi kèm Nợ vay ròng tăng +{nd_yoy*100:.1f}% YoY trong khi Trả trước/Tồn kho chỉ {(adv_inv or 0)*100:.1f}% (< 30%).",
                )
            else:
                inv_pts += 3.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Tồn kho dự án & Sức bán",
                    "Tốc độ mở rộng tồn kho & nợ ròng rất nhanh dù sức bán tốt (YoY Growth Penalty)",
                    f"Tồn kho dự án tăng +{inv_yoy*100:.1f}% YoY đi kèm Nợ vay ròng tăng +{nd_yoy*100:.1f}% YoY (Trả trước/Tồn kho = {adv_inv*100:.1f}%). Cần giám sát rủi ro thực thi và áp lực đáo hạn nợ.",
                )

        inv_capped = min(20.0, inv_pts)
        score += inv_capped
        breakdown.append(
            {
                "group": "Tồn kho dự án & Sức bán",
                "score": round(inv_capped, 1),
                "max_score": 20.0,
                "metrics": f"Tồn kho DA/TS={proj_inv*100:.1f}% | Trả trước/TK={adv_inv*100:.1f}% | DT/TS={asset_to*100:.1f}%"
                if pd.notna(proj_inv) and pd.notna(adv_inv) and pd.notna(asset_to)
                else "Kiểm tra Tồn kho dự án và Người mua trả tiền trước",
            }
        )

        # 4. PHẢI THU BẤT THƯỜNG / HỢP TÁC ĐẦU TƯ BCC (Tối đa 15 điểm)
        recv_pts = 0.0
        if pd.notna(other_recv):
            if other_recv >= 0.20:
                recv_pts += 15.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Phải thu bất thường / BCC",
                    "Phải thu khác & Cho vay chiếm tỷ trọng rất lớn",
                    f"(Phải thu khác + Cho vay NH & DH) / Tổng TS = {other_recv*100:.1f}% (>= 20%). Cần soi gấp Thuyết minh BCC & bên liên quan.",
                )
            elif other_recv >= 0.10:
                recv_pts += 8.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Phải thu bất thường / BCC",
                    "Phải thu khác & Cho vay ở mức đáng lưu ý",
                    f"(Phải thu khác + Cho vay NH & DH) / Tổng TS = {other_recv*100:.1f}% (>= 10%).",
                )

        recv_capped = min(15.0, recv_pts)
        score += recv_capped
        breakdown.append(
            {
                "group": "Phải thu bất thường / BCC",
                "score": round(recv_capped, 1),
                "max_score": 15.0,
                "metrics": f"(Phải thu khác + Cho vay)/TS={other_recv*100:.1f}%"
                if pd.notna(other_recv)
                else "Kiểm tra Phải thu khác & Cho vay (Mã 135, 136, 215, 216)",
            }
        )

    else:
        # ================= PROFILE XÂY DỰNG & HẠ TẦNG (35 / 15 / 30 / 10 / 10) =================
        eq_val = float(row.get("equity", 0.0) or 0.0)
        rev_val = float(row.get("revenue", 0.0) or 0.0)
        core_ebit_val = float(row.get("core_ebit", 0.0) or 0.0)
        core_ebit_margin = _safe_div(core_ebit_val, rev_val) if rev_val > 0 else np.nan
        net_cash_pos = (eq_val > 0) and pd.notna(net_d_e) and net_d_e <= 0.0

        # 1. PHẢI THU, TIẾN ĐỘ & CHIẾM DỤNG VỐN (Tối đa 35 điểm)
        recv_pts = 0.0
        op_recv_val = float(row.get("trade_receivables", 0.0) or 0.0) + float(row.get("poc_receivables", 0.0) or 0.0)
        if eq_val <= 0 and op_recv_val > 0:
            recv_pts += 14.0
            _add_flag(
                flags,
                "HIGH",
                "Phải thu & Thu hồi vốn",
                "Âm vốn chủ sở hữu trong khi còn dư nợ phải thu hoạt động",
                f"VCSH = {eq_val:,.1f} tỷ VND (<= 0) và (Phải thu KH + Tiến độ HĐXD) = {op_recv_val:,.1f} tỷ VND.",
            )
        elif pd.notna(op_recv_eq):
            if op_recv_eq >= 1.5:
                recv_pts += 14.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Phải thu & Thu hồi vốn",
                    "Phải thu khách hàng & Tiến độ HĐXD vượt xa vốn chủ sở hữu",
                    f"(Phải thu KH Mã 131 + Tiến độ Mã 134) / VCSH = {op_recv_eq:.2f}x (>= 1.5x). Rủi ro mất cân đối vốn nếu chủ đầu tư chậm trả.",
                )
            elif op_recv_eq >= 0.9:
                recv_pts += 7.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Phải thu & Thu hồi vốn",
                    "Phải thu hoạt động ở mức cao so với vốn chủ sở hữu",
                    f"(Phải thu KH Mã 131 + Tiến độ Mã 134) / VCSH = {op_recv_eq:.2f}x (>= 0.9x).",
                )

        if pd.notna(dso_minus_dpo):
            if dso_minus_dpo >= 100:
                recv_pts += 9.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Phải thu & Thu hồi vốn",
                    "Bị chủ đầu tư chiếm dụng vốn kéo dài (DSO vượt xa DPO)",
                    f"DSO - DPO = {dso_minus_dpo:.0f} ngày (DSO = {dso:.0f} ngày). Dòng tiền thu chậm hơn rất nhiều so với thời hạn trả nhà cung cấp.",
                )
            elif dso_minus_dpo >= 50:
                recv_pts += 4.5
        elif pd.notna(dso) and dso >= 180:
            recv_pts += 9.0
            _add_flag(
                flags,
                "HIGH",
                "Phải thu & Thu hồi vốn",
                "Kỳ thu tiền bình quân (DSO) kéo dài bất thường",
                f"DSO = {dso:.0f} ngày (>= 180 ngày).",
            )

        if pd.notna(recv_assets):
            if recv_assets >= 0.50:
                recv_pts += 7.0
                _add_flag(
                    flags,
                    "HIGH",
                    "Phải thu & Thu hồi vốn",
                    "Khoản phải thu chiếm hơn nửa Tổng tài sản",
                    f"Tổng phải thu / Tổng tài sản = {recv_assets*100:.1f}% (>= 50%).",
                )
            elif recv_assets >= 0.35:
                recv_pts += 3.5

        # Dự phòng phải thu khó đòi (Mã 137): KHÔNG phạt cơ học khi trích lập bảo thủ
        if pd.notna(dso) and dso > 150 and pd.notna(prov_to_recv) and prov_to_recv < 0.03:
            recv_pts += 5.0
            _add_flag(
                flags,
                "MEDIUM",
                "Phải thu & Thu hồi vốn",
                "Nghi ngờ né trích lập dự phòng phải thu khó đòi (Mã 137)",
                f"DSO kéo dài {dso:.0f} ngày (> 150 ngày) nhưng Dự phòng / Tổng phải thu gộp chỉ {prov_to_recv*100:.1f}% (< 3%).",
            )
        elif pd.notna(prov_to_recv) and prov_to_recv >= 0.10 and (eq_val <= 0 or (pd.notna(net_d_e) and net_d_e >= 1.0)):
            recv_pts += 5.0
            _add_flag(
                flags,
                "HIGH",
                "Phải thu & Thu hồi vốn",
                "Dự phòng nợ xấu lớn đi kèm đòn bẩy cao bào mòn VCSH",
                f"Dự phòng / Phải thu gộp = {prov_to_recv*100:.1f}% đồng thời đòn bẩy nợ vay ròng cao.",
            )

        recv_capped = min(35.0, recv_pts)
        score += recv_capped
        breakdown.append(
            {
                "group": "Phải thu, Tiến độ & Chiếm dụng vốn",
                "score": round(recv_capped, 1),
                "max_score": 35.0,
                "metrics": f"(PT KH+Tiến độ)/VCSH={op_recv_eq:.2f}x | DSO-DPO={dso_minus_dpo:.0f}d | DP/PT={(prov_to_recv or 0)*100:.1f}%"
                if pd.notna(op_recv_eq) and pd.notna(dso_minus_dpo)
                else "Kiểm tra Phải thu KH + Tiến độ (Mã 134), DSO-DPO, Dự phòng (Mã 137)",
            }
        )

        # 2. CHẤT LƯỢNG DÒNG TIỀN (Tối đa 15 điểm)
        cf_pts = 0.0
        if ni_3y <= 0 and cfo_3y < 0:
            cf_pts += 15.0
            _add_flag(
                flags,
                "HIGH",
                "Chất lượng Dòng tiền",
                "Lỗ lũy kế 3 năm kèm dòng tiền kinh doanh âm",
                f"Lũy kế 3 năm: LNST = {ni_3y:,.1f} tỷ VND, CFO = {cfo_3y:,.1f} tỷ VND.",
            )
        elif ni_3y <= 0 and cfo_3y >= 0:
            cf_pts += 6.0
            _add_flag(
                flags,
                "MEDIUM",
                "Chất lượng Dòng tiền",
                "Lỗ lũy kế 3 năm (CFO dương chủ yếu từ thu hồi/thu hẹp quy mô)",
                f"Lũy kế 3 năm: LNST = {ni_3y:,.1f} tỷ VND, CFO = +{cfo_3y:,.1f} tỷ VND.",
            )
        elif pd.notna(cfo_ni_3y):
            if cfo_ni_3y < 0.0:
                cf_pts += 10.0
                _add_flag(
                    flags,
                    "HIGH" if not net_cash_pos else "MEDIUM",
                    "Chất lượng Dòng tiền",
                    "Dòng tiền kinh doanh (CFO) tích lũy 3 năm âm",
                    f"Tổng CFO 3 năm = {cfo_3y:,.1f} tỷ so với Tổng LNST 3 năm = {ni_3y:,.1f} tỷ (CFO/LNST = {cfo_ni_3y:.2f}x).",
                )
            elif cfo_ni_3y < 0.5:
                cf_pts += 5.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Chất lượng Dòng tiền",
                    "CFO 3 năm thấp hơn nhiều so với lợi nhuận kế toán",
                    f"Tổng CFO / Tổng LNST (3 năm) = {cfo_ni_3y:.2f}x (< 0.5x).",
                )

        if cfo < 0 and ni > 0:
            cf_pts += 3.0
        if pd.notna(accrual) and accrual > 0.06:
            cf_pts += 2.0

        if net_cash_pos and ni_3y > 0:
            cf_pts *= 0.6

        cf_capped = min(15.0, cf_pts)
        score += cf_capped
        cf_str = f"CFO 3Y={cfo_3y:,.0f} tỷ / LNST 3Y={ni_3y:,.0f} tỷ"
        if pd.notna(cfo_ni_3y):
            cf_str = f"CFO/LNST (3Y)={cfo_ni_3y:.2f}x | Accrual={accrual*100:.1f}%" if pd.notna(accrual) else f"CFO/LNST (3Y)={cfo_ni_3y:.2f}x"
        breakdown.append(
            {
                "group": "Chất lượng Dòng tiền",
                "score": round(cf_capped, 1),
                "max_score": 15.0,
                "metrics": cf_str + (" (tiền mặt ròng dương)" if (net_cash_pos and ni_3y > 0) else ""),
            }
        )

        # 3. ĐÒN BẨY & THANH KHOẢN (Tối đa 30 điểm — giảm mạnh nếu vị thế tiền mặt ròng dương)
        lev_pts = 0.0
        if eq_val <= 0:
            lev_pts = 30.0
            _add_flag(
                flags,
                "HIGH",
                "Đòn bẩy & Thanh khoản",
                "Âm vốn chủ sở hữu (Mất cân đối tài chính nghiêm trọng)",
                f"VCSH = {eq_val:,.1f} tỷ VND (<= 0).",
            )
        elif net_cash_pos:
            if pd.notna(icr_norm) and icr_norm < 1.5:
                lev_pts += 3.0
        else:
            if pd.notna(st_debt_cash):
                if st_debt_cash >= 2.5:
                    lev_pts += 12.0
                    _add_flag(
                        flags,
                        "HIGH",
                        "Đòn bẩy & Thanh khoản",
                        "Nợ vay ngắn hạn áp đảo tiền mặt khả dụng",
                        f"Vay ngắn hạn / Tiền mặt khả dụng = {st_debt_cash:.2f}x (>= 2.5x).",
                    )
                elif st_debt_cash >= 1.3:
                    lev_pts += 6.0

            if pd.notna(net_d_e):
                if net_d_e >= 1.5:
                    lev_pts += 10.0
                    _add_flag(
                        flags,
                        "HIGH",
                        "Đòn bẩy & Thanh khoản",
                        "Đòn bẩy tài chính rất cao cho ngành xây dựng",
                        f"Nợ vay ròng / VCSH = {net_d_e:.2f}x (>= 1.5x).",
                    )
                elif net_d_e >= 0.8:
                    lev_pts += 5.0

            # Hybrid Check đa ngành (Xây lắp lai BĐS/BOT): nếu (Tồn kho dự án + Phải thu DH) / Tổng TS > 35%
            ta_val = float(row.get("total_assets", 0.0) or 0.0)
            hybrid_ratio = _safe_div(
                float(row.get("project_inventory", 0.0) or 0.0) + float(row.get("lt_receivables", 0.0) or 0.0),
                ta_val,
            )
            if (
                pd.notna(hybrid_ratio)
                and hybrid_ratio > 0.35
                and pd.notna(net_d_e)
                and net_d_e >= 1.0
                and (cfo_3y < 0 or (pd.notna(cfo_ni_3y) and cfo_ni_3y < 0.3))
            ):
                lev_pts += 4.0
                _add_flag(
                    flags,
                    "MEDIUM",
                    "Đòn bẩy & Thanh khoản",
                    "Cảnh báo Hybrid Check (Xây lắp lai BĐS/BOT có đòn bẩy & dòng tiền căng)",
                    f"(Tồn kho dự án + Phải thu DH) / Tổng TS = {hybrid_ratio*100:.1f}% (> 35%) đi kèm Nợ ròng/VCSH = {net_d_e:.2f}x và dòng tiền 3Y yếu.",
                )

            if pd.notna(icr_norm):
                icr_tag = " [đã áp sàn lãi suất 8%]" if is_icr_stressed else ""
                if icr_norm < 1.5:
                    lev_pts += 8.0
                    _add_flag(
                        flags,
                        "HIGH",
                        "Đòn bẩy & Thanh khoản",
                        "Lợi nhuận vận hành lõi không đủ bù chi phí lãi vay",
                        f"Core EBIT / Lãi vay chuẩn hóa = {icr_norm:.2f}x (< 1.5x){icr_tag}.",
                    )
                elif icr_norm < 2.5:
                    lev_pts += 4.0

        lev_capped = min(30.0, lev_pts)
        score += lev_capped
        breakdown.append(
            {
                "group": "Đòn bẩy & Thanh khoản",
                "score": round(lev_capped, 1),
                "max_score": 30.0,
                "metrics": f"Nợ ròng/VCSH={net_d_e:.2f}x | Vay NH/Tiền={st_debt_cash:.2f}x | ICR chuẩn hóa={icr_norm:.2f}x"
                if pd.notna(net_d_e) and pd.notna(st_debt_cash) and pd.notna(icr_norm)
                else ("Âm VCSH" if eq_val <= 0 else ("Vị thế tiền mặt ròng dương (Nợ ròng <= 0)" if net_cash_pos else "Kiểm tra đòn bẩy & trả lãi")),
            }
        )

        # 4. SỨC KHỎE LỢI NHUẬN LÕI (Tối đa 10 điểm — phạt cả Core EBIT âm / biên Core EBIT < 2%)
        prof_pts = 0.0
        if ni < 0:
            prof_pts += 5.0
            _add_flag(
                flags,
                "HIGH",
                "Sức khỏe lợi nhuận lõi",
                "Kinh doanh thua lỗ ròng",
                f"LNST = {ni:,.1f} tỷ VND, bào mòn vốn chủ sở hữu.",
            )
        if core_ebit_val < 0:
            prof_pts += 5.0
            _add_flag(
                flags,
                "HIGH",
                "Sức khỏe lợi nhuận lõi",
                "Hoạt động kinh doanh cốt lõi thua lỗ (Core EBIT âm)",
                f"Core EBIT = {core_ebit_val:,.1f} tỷ VND (< 0). Nếu LNST dương thì chủ yếu đến từ thu nhập tài chính / bất thường.",
            )
        elif pd.notna(core_ebit_margin) and core_ebit_margin < 0.02:
            prof_pts += 3.0
            _add_flag(
                flags,
                "MEDIUM",
                "Sức khỏe lợi nhuận lõi",
                "Biên lợi nhuận vận hành lõi quá mỏng (< 2%)",
                f"Biên Core EBIT = {core_ebit_margin*100:.1f}% (Core EBIT = {core_ebit_val:,.1f} tỷ).",
            )
        if pd.notna(gm) and gm < 0.05:
            prof_pts += 3.0
            _add_flag(
                flags,
                "MEDIUM",
                "Sức khỏe lợi nhuận lõi",
                "Biên lợi nhuận gộp cực mỏng (< 5%)",
                f"Biên LNG = {gm*100:.1f}%, rất dễ chuyển lỗ khi giá vật liệu tăng hoặc phải trích lập dự phòng.",
            )

        prof_capped = min(10.0, prof_pts)
        score += prof_capped
        breakdown.append(
            {
                "group": "Sức khỏe lợi nhuận lõi",
                "score": round(prof_capped, 1),
                "max_score": 10.0,
                "metrics": f"Core EBIT={core_ebit_val:,.1f} tỷ | LNST={ni:,.1f} tỷ | Biên LNG={gm*100:.1f}%"
                if pd.notna(gm)
                else f"Core EBIT={core_ebit_val:,.1f} tỷ | LNST={ni:,.1f} tỷ",
            }
        )

    # ================= 5. BẤT THƯỜNG KẾ TOÁN & DỮ LIỆU (THUẦN LAYER 1 — TỐI ĐA 10 ĐIỂM) =================
    anom_pts = 0.0
    anom_notes: list[str] = []

    if pd.notna(m_score) and m_score > BENEISH_THRESHOLD:
        anom_pts += 3.0
        anom_notes.append(f"M-Score={m_score:.2f}")
        _add_flag(
            flags,
            "MEDIUM",
            "Bất thường Kế toán & Dữ liệu",
            "Beneish M-Score vượt ngưỡng tham chiếu (lưu ý đặc thù VAS)",
            f"M-Score = {m_score:.2f} (> {BENEISH_THRESHOLD}). Tham chiếu nghi vấn dồn tích/tăng trưởng bất thường; cần đối chiếu tiến độ bàn giao.",
        )

    recon_pts = 0.0
    if st_inv_anom:
        recon_pts = 3.0
        anom_notes.append("Tăng ĐTNH phi tiền tệ")
        _add_flag(
            flags,
            "HIGH",
            "Bất thường Kế toán & Dữ liệu",
            "Đầu tư tài chính ngắn hạn tăng đột biến không khớp LCTT",
            f"ΔĐTNH (Mã 120/123) = +{row.get('delta_st_htm_inv', 0.0):,.1f} tỷ nhưng không có dòng tiền chi đầu tư tương ứng trên CFI. Đã tách khỏi đệm tiền mặt để tránh đẹp ảo; cần kiểm tra tiền bị phong tỏa / tái phân loại.",
        )
    elif cash_recon_anom:
        recon_pts = 3.0
        anom_notes.append("Lệch khớp nối Tiền–LCTT")
        _add_flag(
            flags,
            "HIGH",
            "Bất thường Kế toán & Dữ liệu",
            "Độ lệch khớp nối giữa Tiền mặt CĐKT và LCTT",
            f"ΔTiền (Mã 110) - Net CF = {row.get('cash_recon_gap', 0.0):+,.1f} tỷ VND. Cần kiểm tra ảnh hưởng tỷ giá cuối kỳ (Mã 61 LCTT), hợp nhất/thoái vốn công ty con hoặc sai số dữ liệu nguồn.",
        )
    if eq_jump_anom:
        recon_pts = max(recon_pts, 2.0)
        eq_chg = float(row.get("equity_non_ni_change", 0.0) or 0.0)
        anom_notes.append("Biến động VCSH ngoài LNST")
        if eq_chg >= 0:
            _add_flag(
                flags,
                "MEDIUM",
                "Bất thường Kế toán & Dữ liệu",
                "Vốn chủ sở hữu tăng đột biến ngoài lợi nhuận sau thuế",
                f"VCSH tăng thêm +{eq_chg:,.1f} tỷ ngoài LNST. Cần kiểm tra Thuyết minh về hoán đổi nợ thành cổ phần hoặc phát hành tăng vốn.",
            )
        else:
            _add_flag(
                flags,
                "MEDIUM",
                "Bất thường Kế toán & Dữ liệu",
                "Vốn chủ sở hữu giảm đột biến ngoài lợi nhuận sau thuế",
                f"VCSH giảm {eq_chg:,.1f} tỷ ngoài LNST. Cần kiểm tra Thuyết minh về mua cổ phiếu quỹ, chia cổ tức vượt lãi hoặc rút vốn cổ đông thiểu số.",
            )
    anom_pts += recon_pts

    earn_int_pts = 0.0
    if is_icr_stressed:
        earn_int_pts += 2.5
        anom_notes.append(f"Lãi trả/Nợ={(implied_rate or 0)*100:.1f}%")
        _add_flag(
            flags,
            "HIGH",
            "Bất thường Kế toán & Dữ liệu",
            "Tỷ lệ lãi vay thực chi trên tổng nợ thấp bất thường (nghi ngờ hoãn trả lãi)",
            f"Max(Lãi KQKD, Lãi thực trả) / Nợ vay BQ chỉ {(implied_rate or 0)*100:.2f}% (< 4.5%). Hệ thống đã áp sàn lãi suất chuẩn hóa 8%/năm để tránh thưởng điểm ảo cho doanh nghiệp chậm trả lãi.",
        )
    if non_core_ebit_anom:
        earn_int_pts += 2.0
        anom_notes.append("EBIT > LNG (phi cốt lõi)")
        _add_flag(
            flags,
            "MEDIUM",
            "Bất thường Kế toán & Dữ liệu",
            "EBIT vượt Lợi nhuận gộp do phụ thuộc thu nhập tài chính phi cốt lõi",
            f"EBIT gốc = {row.get('ebit', 0.0):,.1f} tỷ > Lợi nhuận gộp = {row.get('gross_profit', 0.0):,.1f} tỷ (Core EBIT = {row.get('core_ebit', 0.0):,.1f} tỷ). Đã dùng Core EBIT để đánh giá năng lực trả lãi thực.",
        )
    anom_pts += min(4.0, earn_int_pts)

    anom_capped = min(10.0, anom_pts)
    score += anom_capped
    breakdown.append(
        {
            "group": "Bất thường Kế toán & Dữ liệu (Layer 1)",
            "score": round(anom_capped, 1),
            "max_score": 10.0,
            "metrics": " | ".join(anom_notes) if anom_notes else (f"M-Score={m_score:.2f} | Khớp nối bình thường" if pd.notna(m_score) else "Khớp nối CĐKT–LCTT bình thường"),
        }
    )

    raw_score = min(100.0, round(score, 1))
    score = raw_score

    # Shadow Score P1: informational VAS signals kept separate from the production score.
    shadow_flags: list[dict[str, Any]] = []
    shadow_risk_delta = 0.0
    adv_suppliers_to_assets = float(row.get("adv_suppliers_to_assets", np.nan))
    adv_suppliers_yoy = float(row.get("adv_suppliers_yoy", np.nan))
    if pd.notna(adv_suppliers_to_assets) and adv_suppliers_to_assets >= 0.12:
        shadow_risk_delta += 4.0
        shadow_flags.append({"severity": "HIGH", "category": "Ứng trước nhà cung cấp", "points": 4.0,
                             "detail": f"Trả trước NCC / Tổng tài sản = {adv_suppliers_to_assets:.1%} (≥12%)."})
    elif (pd.notna(adv_suppliers_to_assets) and adv_suppliers_to_assets >= 0.08
          and pd.notna(adv_suppliers_yoy) and adv_suppliers_yoy > 0.50):
        shadow_risk_delta += 2.0
        shadow_flags.append({"severity": "MEDIUM", "category": "Ứng trước nhà cung cấp", "points": 2.0,
                             "detail": f"Trả trước NCC / Tổng tài sản = {adv_suppliers_to_assets:.1%}; tăng YoY {adv_suppliers_yoy:.1%}."})

    debt_rollover_ratio = float(row.get("debt_rollover_ratio", np.nan))
    eff_cash = float(row.get("effective_cash_buf", 0.0) or 0.0)
    debt_repayment = float(row.get("debt_repayment", 0.0) or 0.0)
    debt_rollover_stress = (float(row.get("st_debt_to_cash", np.nan)) >= 1.5
                            and (float(row.get("cfo", 0.0) or 0.0) < 0 or cfo_3y < 0)
                            and ((pd.notna(debt_rollover_ratio) and debt_rollover_ratio >= 1.1)
                                 or debt_repayment > eff_cash * 1.5))
    if debt_rollover_stress:
        shadow_risk_delta += 4.0
        shadow_flags.append({"severity": "HIGH", "category": "Tái cấp vốn / đảo nợ", "points": 4.0,
                             "detail": f"Áp lực thanh khoản kèm Debt Rollover={debt_rollover_ratio:.2f}x; trả nợ gốc {debt_repayment:,.1f} tỷ so với tiền khả dụng {eff_cash:,.1f} tỷ."})

    nci_to_equity = float(row.get("nci_to_equity", np.nan))
    parent_ni_share = float(row.get("parent_ni_share", np.nan))
    if pd.notna(nci_to_equity) and nci_to_equity >= 0.35:
        shadow_risk_delta += 2.0
        shadow_flags.append({"severity": "INFO", "category": "NCI / VCSH", "points": 2.0,
                             "detail": f"NCI / VCSH = {nci_to_equity:.1%}; xem thuyết minh về cam kết mua lại/put option, không mặc định coi là nợ."})
    ni = float(row.get("net_income", 0.0) or 0.0)
    if ni > 50.0 and pd.notna(parent_ni_share) and parent_ni_share < 0.50:
        shadow_risk_delta += 2.0
        shadow_flags.append({"severity": "MEDIUM", "category": "LNST thuộc cổ đông mẹ", "points": 2.0,
                             "detail": f"LNST cổ đông mẹ / LNST hợp nhất = {parent_ni_share:.1%} dù LNST hợp nhất >50 tỷ."})

    # ================= LAYER 2 THUYẾT MINH (OVERLAY ĐỘC LẬP) =================
    bonds_due = row.get("bonds_due_12m_bn", np.nan)
    rp_recv = row.get("related_party_recv_bn", np.nan)
    stalled_inv = row.get("stalled_inventory_bn", np.nan)
    audit_q_raw = str(row.get("audit_qualification", "") or "").strip()
    audit_q_low = audit_q_raw.lower()
    audit_severe_keywords = (
        "hoạt động liên tục",
        "ngoại trừ",
        "từ chối",
        "trái ngược",
        "qualified",
        "adverse",
        "disclaimer",
        "going concern",
    )
    layer2_severe = False

    if pd.notna(bonds_due) and float(bonds_due) > 0:
        if eff_cash <= 0:
            layer2_severe = True
            _add_flag(
                layer2_flags,
                "HIGH",
                "Thuyết minh (Layer 2)",
                "Trái phiếu đáo hạn 12 tháng khi tiền mặt khả dụng bằng 0",
                f"Trái phiếu đáo hạn 12T = {float(bonds_due):,.1f} tỷ VND trong khi đệm tiền mặt khả dụng = 0 tỷ VND.",
            )
        else:
            ratio_b = float(bonds_due) / eff_cash
            if ratio_b >= 1.0:
                layer2_severe = True
                _add_flag(
                    layer2_flags,
                    "HIGH",
                    "Thuyết minh (Layer 2)",
                    "Trái phiếu đáo hạn 12 tháng vượt toàn bộ tiền mặt khả dụng",
                    f"Trái phiếu đáo hạn 12T = {float(bonds_due):,.1f} tỷ ({ratio_b:.2f}x đệm tiền mặt khả dụng).",
                )
    if pd.notna(rp_recv) and row.get("total_assets", 0.0) > 0 and (float(rp_recv) / row["total_assets"]) >= 0.10:
        _add_flag(
            layer2_flags,
            "HIGH",
            "Thuyết minh (Layer 2)",
            "Phải thu bên liên quan / BCC vượt 10% Tổng tài sản",
            f"Phải thu bên liên quan = {float(rp_recv):,.1f} tỷ ({float(rp_recv) / row['total_assets']*100:.1f}% Tổng TS).",
        )
    if pd.notna(stalled_inv) and float(stalled_inv) > 0:
        ta_l2 = float(row.get("total_assets", 0.0) or 0.0)
        proj_inv_l2 = float(row.get("project_inventory", 0.0) or 0.0)
        eq_l2 = float(row.get("equity", 0.0) or 0.0)
        stalled_to_ta = (float(stalled_inv) / ta_l2) if ta_l2 > 0 else 0.0
        stalled_to_inv = (float(stalled_inv) / proj_inv_l2) if proj_inv_l2 > 0 else np.nan
        if stalled_to_ta >= 0.15 or (pd.notna(stalled_to_inv) and stalled_to_inv >= 0.30):
            if stalled_to_ta >= 0.25 or (eq_l2 > 0 and float(stalled_inv) >= eq_l2):
                layer2_severe = True
            _add_flag(
                layer2_flags,
                "HIGH",
                "Thuyết minh (Layer 2)",
                "Tồn kho dự án vướng pháp lý / đình trệ ở mức trọng yếu",
                f"Tồn kho vướng pháp lý = {float(stalled_inv):,.1f} tỷ ({stalled_to_ta*100:.1f}% Tổng TS"
                + (f"; {stalled_to_inv*100:.1f}% Tồn kho dự án)." if pd.notna(stalled_to_inv) else ")."),
            )
        elif stalled_to_ta >= 0.05:
            _add_flag(
                layer2_flags,
                "MEDIUM",
                "Thuyết minh (Layer 2)",
                "Có tồn kho dự án vướng pháp lý / chậm tiến độ",
                f"Tồn kho vướng pháp lý = {float(stalled_inv):,.1f} tỷ ({stalled_to_ta*100:.1f}% Tổng TS).",
            )
    if audit_q_low and any(kw in audit_q_low for kw in audit_severe_keywords):
        layer2_severe = True
        _add_flag(
            layer2_flags,
            "HIGH",
            "Thuyết minh (Layer 2)",
            f"Ý kiến kiểm toán bất thường ({audit_q_raw})",
            "Kiểm toán có ý kiến ngoại trừ, từ chối, trái ngược hoặc nhấn mạnh trọng yếu về khả năng hoạt động liên tục.",
        )

    # ================= CƠ CHẾ SÀN RỦI RO (RISK FLOOR OVERRIDE) =================
    all_flags = flags + layer2_flags
    high_cnt = sum(1 for f in all_flags if f["severity"] == "HIGH")
    med_cnt = sum(1 for f in all_flags if f["severity"] == "MEDIUM")

    floor_reasons: list[str] = []
    high_floor_triggered = False
    warn_floor_triggered = False

    if float(row.get("equity", 0.0) or 0.0) <= 0:
        high_floor_triggered = True
        floor_reasons.append("Âm vốn chủ sở hữu (VCSH <= 0)")
    if high_cnt >= 3:
        high_floor_triggered = True
        floor_reasons.append(f"Kích hoạt {high_cnt} cờ HIGH (>= 3)")
    if pd.notna(st_debt_cash) and st_debt_cash >= 5.0 and cfo_3y < 0:
        high_floor_triggered = True
        floor_reasons.append(f"Vi phạm sàn thanh khoản sinh tồn (Vay NH/Tiền = {st_debt_cash:.2f}x >= 5x & CFO 3Y < 0)")
    if layer2_severe:
        high_floor_triggered = True
        floor_reasons.append("Cờ trọng yếu từ Thuyết minh Layer 2 (Kiểm toán / Trái phiếu đáo hạn / Tồn kho vướng pháp lý)")

    if not high_floor_triggered and high_cnt >= 1:
        warn_floor_triggered = True
        floor_reasons.append(f"Có {high_cnt} cờ HIGH (1–2H) — không được xếp loại AN TOÀN (sàn tối thiểu 36.0)")

    floor_triggered = high_floor_triggered
    floor_lifted = False
    if high_floor_triggered and raw_score < 60.0:
        score = 60.0
        floor_lifted = True
    elif warn_floor_triggered and raw_score < 36.0:
        score = 36.0
        floor_lifted = True

    if score >= 60.0 or high_floor_triggered:
        risk_level = "RỦI RO CAO"
    elif score >= 35.0 or warn_floor_triggered:
        risk_level = "CẢNH BÁO"
    else:
        risk_level = "AN TOÀN"

    return {
        "raw_score": raw_score,
        "risk_score": score,
        "risk_level": risk_level,
        "high_flags": high_cnt,
        "medium_flags": med_cnt,
        "flags": all_flags,
        "breakdown": breakdown,
        "floor_triggered": floor_triggered,
        "floor_lifted": floor_lifted,
        "floor_reason": "; ".join(floor_reasons),
        "shadow_risk_delta": shadow_risk_delta,
        "shadow_flags": shadow_flags,
    }


def evaluate_company(
    df_vas: pd.DataFrame,
    sector: str,
    min_display_year: int = START_YEAR,
) -> tuple[pd.DataFrame, dict[int, list[dict[str, str]]]]:
    """Chạy toàn bộ chuỗi Forensic cho 1 công ty và trả về bảng kết quả + dict Red Flags theo năm."""
    df_m = compute_academic_metrics(compute_forensic_metrics(df_vas))
    if df_m.empty:
        return df_m, {}

    df_m = df_m[df_m["year"] >= min_display_year].reset_index(drop=True)
    flags_by_year: dict[int, list[dict[str, str]]] = {}

    raw_scores: list[float] = []
    scores: list[float] = []
    levels: list[str] = []
    high_counts: list[int] = []
    med_counts: list[int] = []
    breakdowns: list[list[dict[str, Any]]] = []
    floor_flags: list[bool] = []
    floor_lifted_flags: list[bool] = []
    floor_reasons: list[str] = []
    shadow_deltas: list[float] = []
    shadow_flags_by_row: list[list[dict[str, Any]]] = []

    for _, row in df_m.iterrows():
        res = score_row_forensic(row, sector)
        yr = int(row["year"])
        raw_scores.append(res["raw_score"])
        scores.append(res["risk_score"])
        levels.append(res["risk_level"])
        high_counts.append(res["high_flags"])
        med_counts.append(res["medium_flags"])
        breakdowns.append(res["breakdown"])
        floor_flags.append(res["floor_triggered"])
        floor_lifted_flags.append(res["floor_lifted"])
        floor_reasons.append(res["floor_reason"])
        shadow_deltas.append(res["shadow_risk_delta"])
        shadow_flags_by_row.append(res["shadow_flags"])
        flags_by_year[yr] = res["flags"]

    df_m["raw_score"] = raw_scores
    df_m["risk_score"] = scores
    df_m["risk_level"] = levels
    df_m["high_flags"] = high_counts
    df_m["medium_flags"] = med_counts
    df_m["score_breakdown"] = breakdowns
    df_m["floor_triggered"] = floor_flags
    df_m["floor_lifted"] = floor_lifted_flags
    df_m["floor_reason"] = floor_reasons
    df_m["shadow_risk_delta"] = shadow_deltas
    df_m["shadow_flags"] = shadow_flags_by_row
    return df_m, flags_by_year
