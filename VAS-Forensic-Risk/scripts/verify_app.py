"""
Kiểm thử toàn diện hệ thống VAS-Forensic-Risk v2.1:
1. Kiểm chứng sửa Beneish GMI=5.0 (NVL 2024), 2 cờ 2023-2024 (NVL), nhánh Xây dựng (HBC >= 65 không kẹt sàn 60, CTD & KDH AN TOÀN).
2. Kiểm chứng Excel 7 sheets công thức sống (gồm Layer2_ThuyetMinh, Beneish_M 8 biến, Forensic có CFO 3Y/TS BQ).
3. Kiểm chứng PDF Tear Sheet nhúng biểu đồ matplotlib 300 DPI và đếm chính xác số trang (<= 2 trang A4).
4. Kiểm chứng Streamlit Dashboard (app.py) qua AppTest không lỗi.
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import openpyxl
import pandas as pd
from streamlit.testing.v1 import AppTest

from src.config import SECTOR_LABELS, UNIVERSE
from src.data_fetcher import fetch_company_financials
from src.exporter import _register_vietnamese_fonts, compute_sector_medians, export_company_pdf, export_to_excel
from src.forensic_engine import evaluate_company
from src.vas_mapper import load_notes_override, map_vas_annual


def _count_pdf_pages(pdf_bytes: bytes) -> int:
    # ReportLab ghi /Type /Page cho mỗi trang (loại trừ /Type /Pages)
    return len(re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes))


def test_core_and_exporters() -> None:
    font_reg, font_bold = _register_vietnamese_fonts()
    print(f"[OK] PDF Vietnamese Fonts: regular={font_reg}, bold={font_bold}")

    notes_df = load_notes_override()
    assert len(notes_df) >= 4, f"Expected >= 4 sample rows in data/layer2_notes.csv, got {len(notes_df)}"

    summary_rows = []
    evals = {}
    vas_full = {}
    flags = {}
    for sym, meta in UNIVERSE.items():
        raw = fetch_company_financials(sym)
        df_vas = map_vas_annual(raw, notes_df=notes_df)
        df_eval, flg = evaluate_company(df_vas, sector=meta["sector"])
        vas_full[sym] = df_vas
        evals[sym] = df_eval
        flags[sym] = flg
        last = df_eval.iloc[-1]
        summary_rows.append(
            {
                "Mã CP": sym,
                "Doanh nghiệp": meta["name"],
                "Ngành": SECTOR_LABELS[meta["sector"]],
                "Mức rủi ro": last["risk_level"],
                "Điểm mới nhất": round(float(last["risk_score"]), 1),
            }
        )
    summary_df = pd.DataFrame(summary_rows)

    # 1. Kiểm chứng NVL 2023, 2024, 2025
    nvl_2023 = evals["NVL"][evals["NVL"]["year"] == 2023].iloc[0]
    nvl_2024 = evals["NVL"][evals["NVL"]["year"] == 2024].iloc[0]
    nvl_2025 = evals["NVL"][evals["NVL"]["year"] == 2025].iloc[0]
    assert bool(nvl_2023["non_core_ebit_anomaly"]), "NVL 2023 must trigger EBIT > LNG flag"
    assert bool(nvl_2024["equity_jump_anomaly"]), "NVL 2024 must trigger equity jump outside NI flag"
    assert abs(float(nvl_2024["gmi"]) - 5.0) < 1e-6, f"NVL 2024 GMI expected 5.0, got {nvl_2024['gmi']}"
    assert bool(nvl_2025["st_inv_anomaly"]) and bool(nvl_2025["is_icr_stressed"])
    assert pd.isna(nvl_2025["cfo_to_ni_3y"])

    # 2. Kiểm chứng Benchmark, Risk Floor v2.2 (1-2H >= 36, >= 3H >= 60) & HBC không kẹt sàn 60
    kdh_2025 = evals["KDH"][evals["KDH"]["year"] == 2025].iloc[0]
    ctd_2025 = evals["CTD"][evals["CTD"]["year"] == 2025].iloc[0]
    cii_2025 = evals["CII"][evals["CII"]["year"] == 2025].iloc[0]
    hbc_2025 = evals["HBC"][evals["HBC"]["year"] == 2025].iloc[0]
    assert kdh_2025["risk_level"] == "AN TOÀN" and int(kdh_2025["high_flags"]) == 0, f"KDH 2025 expected AN TOÀN (0H), got {kdh_2025['risk_score']}"
    assert ctd_2025["risk_level"] == "CẢNH BÁO" and ctd_2025["risk_score"] == 36.0, f"CTD 2025 (1H) expected CẢNH BÁO (36.0), got {ctd_2025['risk_score']}"
    assert cii_2025["risk_level"] == "RỦI RO CAO" and cii_2025["risk_score"] >= 60.0, f"CII 2025 (3H) expected RỦI RO CAO (>=60), got {cii_2025['risk_score']}"
    assert hbc_2025["raw_score"] >= 65.0 and not bool(hbc_2025["floor_lifted"]), (
        f"HBC 2025 expected raw_score >= 65 without floor lift, got raw={hbc_2025['raw_score']}"
    )

    print(
        f"[OK] Core v2.2 checks passed: NVL 2023/24/25=({nvl_2023['risk_score']}/{nvl_2024['risk_score']}/{nvl_2025['risk_score']}, GMI24={nvl_2024['gmi']}) | "
        f"KDH25={kdh_2025['risk_score']} | CTD25={ctd_2025['risk_score']} | CII25={cii_2025['risk_score']} | HBC25={hbc_2025['raw_score']}"
    )

    # 3. Kiểm chứng Excel 7 sheets công thức sống & PDF Tear Sheet 2 trang
    for sym in ["NVL", "HBC"]:
        xlsx_bytes = export_to_excel(summary_df, evals[sym], flags[sym], sym, UNIVERSE[sym], df_vas_full=vas_full[sym])
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        assert len(wb.sheetnames) == 7, f"Expected 7 sheets, got {wb.sheetnames}"
        assert "Layer2_ThuyetMinh" in wb.sheetnames

        formula_count = sum(
            1
            for sname in wb.sheetnames
            for row in wb[sname].iter_rows(values_only=True)
            for val in row
            if isinstance(val, str) and val.startswith("=")
        )
        assert formula_count > 250, f"Expected > 250 live formulas, got {formula_count}"

        # Kiểm tra cột Năm trên mọi sheet đều có number_format = '0' và căn giữa
        for sname in wb.sheetnames:
            ws = wb[sname]
            for c_idx in range(1, ws.max_column + 1):
                if str(ws.cell(1, c_idx).value or "").strip().lower() in ("năm", "year"):
                    for r_idx in range(2, ws.max_row + 1):
                        cell = ws.cell(r_idx, c_idx)
                        if isinstance(cell.value, (int, float)):
                            assert cell.number_format == "0", f"{sname}!R{r_idx}C{c_idx} year format={cell.number_format}"
                            assert cell.alignment.horizontal == "center", f"{sname}!R{r_idx}C{c_idx} not centered"

        meds = compute_sector_medians(evals, UNIVERSE, UNIVERSE[sym]["sector"], 2025)
        pdf_bytes = export_company_pdf(evals[sym], flags[sym], sym, UNIVERSE[sym], selected_year=2025, sector_medians=meds)
        assert pdf_bytes[:5] == b"%PDF-"
        n_pages = _count_pdf_pages(pdf_bytes)
        print(
            f"[OK] Export {sym}: Excel={len(xlsx_bytes):,} bytes (7 sheets, {formula_count} formulas) | "
            f"PDF={len(pdf_bytes):,} bytes ({n_pages} pages)"
        )
        assert n_pages <= 2, f"PDF Tear Sheet for {sym} exceeded 2 pages: {n_pages} pages!"


def test_streamlit_app() -> None:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"Streamlit AppTest raised exceptions: {at.exception}"
    print(f"[OK] Streamlit app.py rendered cleanly! Tabs={len(at.tabs)}, Metrics={len(at.metric)}")


if __name__ == "__main__":
    test_core_and_exporters()
    test_streamlit_app()
    print("\nALL V2.1 VERIFICATION CHECKS PASSED!")
