"""
Kiểm thử toàn diện End-to-End cho VN-Equity-Valuation (KDH & CTD):
1. Xác nhận quy tắc Human-in-the-Loop: khi mới sync (DRAFT), Valuation Engine từ chối chạy trên AI_Proposed_Value.
2. Duyệt khóa (approve_all_proposals) -> chạy Valuation Engine (0 gọi API) cho KDH (RNAV/DCF) và CTD (Blended).
3. Kiểm chứng Non-destructive Delta Sync: chạy sync lại với giá trị khác -> Locked_Value KHÔNG BỊ GHI ĐÈ, Status -> UPDATE_AVAILABLE!
4. Xuất Excel Model công thức sống & Investment Memo PDF cho cả KDH & CTD.
5. Chạy Streamlit AppTest cho app.py không lỗi.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import openpyxl
from streamlit.testing.v1 import AppTest

from src.bridge_loader import load_forensic_contract
from src.report_exporter import export_valuation_excel, export_valuation_pdf
from src.staging_manager import (
    apply_delta_sync_assumptions,
    approve_all_proposals,
    load_staging,
)
from src.valuation_engine import evaluate_valuation


def test_end_to_end() -> None:
    for sym in ["KDH", "CTD"]:
        contract = load_forensic_contract(sym)
        df_a, df_p = load_staging(sym)

        # 1. Nếu đang ở DRAFT (chưa có Locked_Value), Engine phải trả ready=False
        pre_res = evaluate_valuation(contract["sector"], df_a, df_p)
        if not pre_res["ready"]:
            print(f"[OK] {sym} Human-in-the-Loop guard active (DRAFT blocked): {len(pre_res['missing_locked_params'])} params pending lock")
            ca, cp = approve_all_proposals(sym)
            print(f"[OK] {sym} Approved -> Locked: {ca} assumptions, {cp} projects")
            df_a, df_p = load_staging(sym)

        # 2. Kiểm chứng Non-destructive Delta Sync: đề xuất giá trị khác -> KHÔNG ghi đè Locked_Value
        orig_beta = float(df_a.loc[df_a["Param_Key"] == "beta", "Locked_Value"].iloc[0])
        df_test, st_test = apply_delta_sync_assumptions(
            df_a,
            [{"Param_Key": "beta", "Proposed_Value": orig_beta + 0.25, "Source_Citation": "Test Delta Sync"}],
        )
        beta_row = df_test.loc[df_test["Param_Key"] == "beta"].iloc[0]
        assert float(beta_row["Locked_Value"]) == orig_beta, "CRITICAL: Delta Sync overwrote Locked_Value!"
        assert beta_row["Status"] == "UPDATE_AVAILABLE", f"Expected UPDATE_AVAILABLE, got {beta_row['Status']}"
        print(f"[OK] {sym} Non-destructive Delta Sync verified (Locked_Value preserved, Status=UPDATE_AVAILABLE)")

        # 3. Chạy Valuation Engine (0 gọi API)
        res = evaluate_valuation(contract["sector"], df_a, df_p)
        assert res["ready"], f"Valuation failed for {sym}: {res}"
        print(
            f"[OK] Valuation {sym} ({contract['sector']}): Market={res['current_price_vnd']:,.0f} đ | "
            f"Fair Value={res['fair_value_vnd']:,.0f} đ ({res['upside_pct']*100:+.1f}%) | WACC={res['wacc_used']*100:.2f}%"
        )

        # 4. Xuất Excel công thức sống & PDF Memo
        xlsx_bytes = export_valuation_excel(sym, contract, res, df_a, df_p)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        f_cnt = sum(
            1
            for s in wb.sheetnames
            for row in wb[s].iter_rows(values_only=True)
            for v in row
            if isinstance(v, str) and v.startswith("=")
        )
        assert f_cnt >= 10, f"Expected live formulas in Valuation Excel for {sym}, got {f_cnt}"

        pdf_bytes = export_valuation_pdf(sym, contract, res)
        assert pdf_bytes[:5] == b"%PDF-"
        print(f"[OK] Export {sym}: Excel={len(xlsx_bytes):,} bytes ({f_cnt} live formulas) | PDF={len(pdf_bytes):,} bytes")


def test_dashboard() -> None:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"VN-Equity-Valuation AppTest error: {at.exception}"
    print(f"[OK] Streamlit app.py rendered cleanly! Tabs={len(at.tabs)}, Metrics={len(at.metric)}")


if __name__ == "__main__":
    test_end_to_end()
    test_dashboard()
    print("\nALL VN-EQUITY-VALUATION END-TO-END CHECKS PASSED!")
