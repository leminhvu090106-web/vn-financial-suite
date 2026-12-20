"""Academic forensic indicators for reference and research use only."""
from __future__ import annotations

import numpy as np
import pandas as pd


def compute_academic_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Add Richardson RSST, Dechow F-Score Model 1, and Montier C-Score columns.

    These indicators are append-only outputs and do not modify the production risk score.
    Monetary values are expected to be in VND billions, consistent with ``map_vas_annual``.
    """
    out = df.sort_values("year").reset_index(drop=True).copy()
    numeric_cols = [
        "delta_wc", "delta_nco", "delta_fin", "rsst_accruals", "chg_rec", "chg_inv",
        "soft_assets", "chg_cs", "chg_roa", "actual_issuance", "dechow_f_score",
        "montier_c_score",
    ]
    for col in numeric_cols:
        out[col] = np.nan
    out["montier_c_triggers"] = [[] for _ in range(len(out))]

    def val(row: pd.Series, key: str) -> float:
        x = row.get(key, np.nan)
        try:
            x = float(x)
        except (TypeError, ValueError):
            return np.nan
        return x if np.isfinite(x) else np.nan

    for i in range(1, len(out)):
        cur, prev = out.iloc[i], out.iloc[i - 1]
        ta, ta_prev = val(cur, "total_assets"), val(prev, "total_assets")
        avg_ta = (ta + ta_prev) / 2.0 if pd.notna(ta) and pd.notna(ta_prev) else np.nan
        if not pd.notna(avg_ta) or avg_ta <= 0:
            continue

        cur_wc = (val(cur, "current_assets") - val(cur, "cash") - val(cur, "st_investments")) - (val(cur, "current_liabilities") - val(cur, "st_debt"))
        prev_wc = (val(prev, "current_assets") - val(prev, "cash") - val(prev, "st_investments")) - (val(prev, "current_liabilities") - val(prev, "st_debt"))
        cur_nco = (ta - val(cur, "current_assets")) - (val(cur, "total_liabilities") - val(cur, "current_liabilities") - val(cur, "lt_debt"))
        prev_nco = (ta_prev - val(prev, "current_assets")) - (val(prev, "total_liabilities") - val(prev, "current_liabilities") - val(prev, "lt_debt"))
        delta_wc, delta_nco = cur_wc - prev_wc, cur_nco - prev_nco
        delta_fin = (val(cur, "st_investments") - val(prev, "st_investments")) - (val(cur, "total_debt") - val(prev, "total_debt"))
        rsst = float(np.clip((delta_wc + delta_nco + delta_fin) / avg_ta, -1.5, 1.5))
        chg_rec = (val(cur, "st_receivables") - val(prev, "st_receivables")) / avg_ta
        chg_inv = (val(cur, "inventory") - val(prev, "inventory")) / avg_ta
        soft_assets = (ta - val(cur, "cash") - val(cur, "ppe_net")) / ta if ta > 0 else np.nan

        cash_sales = val(cur, "revenue") - (val(cur, "trade_receivables") - val(prev, "trade_receivables"))
        prior_cash_sales = val(prev, "revenue") - (val(prev, "trade_receivables") - val(out.iloc[i - 2], "trade_receivables")) if i >= 2 else np.nan
        chg_cs = float(np.clip(cash_sales / prior_cash_sales - 1.0, -1.0, 2.0)) if pd.notna(prior_cash_sales) and prior_cash_sales > 0 else np.nan
        roa = val(cur, "net_income") / ta if ta > 0 else np.nan
        roa_prev = val(prev, "net_income") / ta_prev if ta_prev > 0 else np.nan
        chg_roa = roa - roa_prev if pd.notna(roa) and pd.notna(roa_prev) else np.nan
        issuance = float(val(cur, "debt_proceeds") > 0 or val(cur, "equity_non_ni_change") > 50.0)

        out.at[i, "delta_wc"] = delta_wc
        out.at[i, "delta_nco"] = delta_nco
        out.at[i, "delta_fin"] = delta_fin
        out.at[i, "rsst_accruals"] = rsst
        out.at[i, "chg_rec"] = chg_rec
        out.at[i, "chg_inv"] = chg_inv
        out.at[i, "soft_assets"] = soft_assets
        out.at[i, "chg_cs"] = chg_cs
        out.at[i, "chg_roa"] = chg_roa
        out.at[i, "actual_issuance"] = issuance
        if all(pd.notna(x) for x in (chg_rec, chg_inv, soft_assets, chg_cs, chg_roa)):
            pv = (-7.893 + 0.790 * rsst + 2.518 * chg_rec + 1.191 * chg_inv
                  + 1.979 * soft_assets + 0.171 * chg_cs - 0.932 * chg_roa + 1.029 * issuance)
            pv = float(np.clip(pv, -15.0, 5.0))
            prob = 1.0 / (1.0 + np.exp(-pv))
            out.at[i, "dechow_f_score"] = prob / 0.0037

        triggers: list[str] = []
        spread = val(cur, "net_income") - val(cur, "cfo")
        prev_spread = val(prev, "net_income") - val(prev, "cfo")
        if spread > 0 and spread > prev_spread:
            triggers.append("Dồn tích NI−CFO dương và tăng YoY")
        if val(cur, "dso_days") > val(prev, "dso_days"):
            triggers.append("DSO tăng YoY")
        dsi = val(cur, "inventory") / val(cur, "cogs") * 365.0 if val(cur, "cogs") > 0 else np.nan
        dsi_prev = val(prev, "inventory") / val(prev, "cogs") * 365.0 if val(prev, "cogs") > 0 else np.nan
        if pd.notna(dsi) and pd.notna(dsi_prev) and dsi > dsi_prev:
            triggers.append("Số ngày tồn kho (DSI) tăng YoY")
        if val(cur, "other_recv_to_assets") - val(prev, "other_recv_to_assets") > 0.01:
            triggers.append("Phải thu khác / tài sản tăng trên 1 điểm %")
        if val(cur, "depi") > 1.05:
            triggers.append("Tỷ lệ khấu hao giảm (DEPI > 1,05)")
        if ta / ta_prev - 1.0 > 0.10:
            triggers.append("Tổng tài sản tăng trên 10% YoY")
        out.at[i, "montier_c_triggers"] = triggers
        out.at[i, "montier_c_score"] = len(triggers)

    return out
