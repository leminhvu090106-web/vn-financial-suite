"""
Kiểm chứng chéo (Backtest) mô hình VAS Forensic Risk trên 12 mã đối xứng
từ năm 2019 đến năm kiểm toán mới nhất có trên thị trường.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import SECTOR_LABELS, UNIVERSE
from src.data_fetcher import fetch_company_financials
from src.forensic_engine import evaluate_company
from src.vas_mapper import load_notes_override, map_vas_annual


def main() -> None:
    notes_df = load_notes_override()
    matrix_rows: list[dict] = []

    for sym, meta in UNIVERSE.items():
        raw = fetch_company_financials(sym)
        df_vas = map_vas_annual(raw, notes_df=notes_df)
        df_eval, flags_by_year = evaluate_company(df_vas, sector=meta["sector"])

        row_info = {
            "Symbol": sym,
            "Sector": SECTOR_LABELS[meta["sector"]],
            "Cohort": meta["cohort"],
        }
        for _, r in df_eval.iterrows():
            yr = int(r["year"])
            row_info[str(yr)] = f"{r['risk_score']:4.1f}"

        if not df_eval.empty:
            last = df_eval.iloc[-1]
            row_info["Latest_Level"] = last["risk_level"]
            row_info["Latest_Flags"] = f"{int(last['high_flags'])}H/{int(last['medium_flags'])}M"
        matrix_rows.append(row_info)

    df_summary = pd.DataFrame(matrix_rows)
    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 160)
    print("\n=== MA TRAN DIEM RUI RO FORENSIC (0 = AN TOAN -> 100 = RUI RO CAO) ===")
    print(df_summary.to_string(index=False))

    # In chi tiết Red Flags năm 2021 (trước khủng hoảng 2022) cho 2 ca kinh điển: NVL & HBC vs KDH & CTD
    print("\n=== KIEM CHUNG CANH BAO SOM NAM 2021 (TRUOC KHUNG HOANG 2022) ===")
    for sym in ["KDH", "NVL", "CTD", "HBC"]:
        meta = UNIVERSE[sym]
        raw = fetch_company_financials(sym)
        df_vas = map_vas_annual(raw, notes_df=notes_df)
        df_eval, flags_by_year = evaluate_company(df_vas, sector=meta["sector"])
        sub = df_eval[df_eval["year"] == 2021]
        if not sub.empty:
            r = sub.iloc[0]
            print(f"\n[{sym} - {meta['cohort']}] 2021: Score={r['risk_score']:.1f} ({r['risk_level']}) | Z''={r['altman_zpp']:.2f} | M={r['beneish_m_score']:.2f}")
            for f in flags_by_year.get(2021, []):
                print(f"   - [{f['severity']}] {f['title']}: {f['detail']}")


if __name__ == "__main__":
    main()
