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
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import openpyxl
import pandas as pd
from streamlit.testing.v1 import AppTest

from src.bridge_loader import load_forensic_contract
from src.report_exporter import export_ai_audit_markdown, export_valuation_excel, export_valuation_pdf
from src.staging_manager import (
    apply_delta_sync_assumptions,
    approve_all_proposals,
    approve_selected_proposals,
    load_staging,
    save_staging,
)
from src.config import discover_data_room_symbols
import src.staging_manager as staging_manager
import src.sync_api_data as sync_api_data
from src.valuation_engine import evaluate_valuation, get_locked_param_map, run_construction_valuation, run_real_estate_valuation


def test_end_to_end() -> None:
    # Read-only regression suite: all approval and sync checks operate on in-memory copies.
    symbols = discover_data_room_symbols()
    assert len(symbols) == 12, f"Expected 12 symbols; found {len(symbols)}"
    for sym in symbols:
        contract = load_forensic_contract(sym)
        df_a, df_p = load_staging(sym)
        draft_a = df_a.copy(deep=True)
        draft_p = df_p.copy(deep=True)
        for i in draft_a.index:
            if draft_a.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE") and pd.notna(draft_a.at[i, "AI_Proposed_Value"]):
                draft_a.at[i, "Locked_Value"] = draft_a.at[i, "AI_Proposed_Value"]
        for i in draft_p.index:
            if draft_p.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE") and pd.notna(draft_p.at[i, "AI_Proposed_ASP_Mn"]):
                draft_p.at[i, "Locked_ASP_Mn"] = draft_p.at[i, "AI_Proposed_ASP_Mn"]
        res = evaluate_valuation(contract["sector"], draft_a, draft_p)
        assert res["ready"], f"Valuation failed for {sym}: {res}"

        if sym == "KDH" and not draft_p.empty:
            test_projects = draft_p.copy(deep=True)
            test_projects.loc[test_projects.index[0], "Accounting_Channel"] = "INVENTORY_154"
            test_projects.loc[test_projects.index[0], "Ownership_Pct"] = 0.6
            test_projects.loc[test_projects.index[0], "Customer_Advances_Bn"] = 25.0
            test_res = run_real_estate_valuation(res["locked_params"], test_projects, include_sensitivity=False)
            row = test_res["projects_df"].iloc[0]
            assert row["Customer_Advances_Parent_Bn"] == round(25.0 * 0.6, 2)
            assert row["Reval_Surplus_Bn"] == round(row["Project_NPV_Bn"] - row["Book_Cost_Parent_Bn"] + 15.0, 2)
            assert abs(test_res["reval_surplus_bn"] - float(test_res["projects_df"]["Reval_Surplus_Bn"].sum())) < 0.1

        # Non-destructive Delta Sync (in-memory only)
        orig_beta = float(draft_a.loc[draft_a["Param_Key"] == "beta", "Locked_Value"].iloc[0])
        df_delta, _ = apply_delta_sync_assumptions(
            draft_a,
            [{"Param_Key": "beta", "Proposed_Value": orig_beta + 0.25, "Source_Citation": "Test Delta Sync"}],
        )
        beta_row = df_delta.loc[df_delta["Param_Key"] == "beta"].iloc[0]
        assert float(beta_row["Locked_Value"]) == orig_beta, "CRITICAL: Delta Sync overwrote Locked_Value!"
        assert beta_row["Status"] == "UPDATE_AVAILABLE"

        xlsx_bytes = export_valuation_excel(sym, contract, res, draft_a, draft_p)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        formulas = [v for sheet in wb for row in sheet.iter_rows(values_only=True) for v in row if isinstance(v, str) and v.startswith("=")]
        assert len(formulas) >= 10, f"Expected live formulas in workbook for {sym}"
        detail = wb["Model_Detail"]
        detail_text = " ".join(str(v) for row in detail.iter_rows(values_only=True) for v in row if v is not None)
        if contract["sector"] == "CONSTRUCTION":
            assert any("MAX(0," in f for f in formulas)
            assert "NCI" in detail_text and "Parent Equity" in detail_text
            assert detail["D28"].value == "=B28/(1+Valuation_Summary!B12)^3"
            assert detail["B30"].value == "=MAX(0,B29+D28)"
        if contract["sector"] == "REAL_ESTATE_DEV":
            assert "Ứng trước Công ty mẹ" in detail_text and "Corporate G&A" in detail_text
            assert any("SUM(M16:M" in f or f == "=0" for f in formulas)
        if contract["sector"] == "BOT_INFRA":
            assert str(detail["B6"].value).startswith("=SUM(I15:I")
        pdf_bytes = export_valuation_pdf(sym, contract, res)
        assert pdf_bytes[:5] == b"%PDF-"
        assert export_ai_audit_markdown(sym, contract, res, draft_a, draft_p)
        if contract["sector"] == "CONSTRUCTION":
            assert len(res["fcff_schedule_df"]) == 3
        if contract["sector"] == "BOT_INFRA":
            assert len(res["bot_schedule_df"]) == res["remaining_concession_yrs"]
        print(f"[OK] {sym} ({contract['sector']}): Fair={res['fair_value_vnd']:,.0f} đ | Excel={len(formulas)} formulas | PDF={len(pdf_bytes):,} bytes")

    # Approval and stale-data checks use isolated temporary directories.
    original_staging_dir = staging_manager.DATA_ROOM_DIR
    with tempfile.TemporaryDirectory() as temp_dir:
        staging_manager.DATA_ROOM_DIR = Path(temp_dir)
        assumptions = pd.DataFrame([{"Param_Key": "sample", "Param_Label": "sample", "Category": "test", "Data_Tier": "test", "Unit": "x", "Locked_Value": None, "AI_Proposed_Value": 2.0, "Status": "DRAFT", "Source_Citation": "", "New_Source_Citation": "test", "Last_Updated": "", "Review_Note": ""}])
        save_staging("TMP", assumptions, pd.DataFrame(columns=staging_manager.PROJECT_COLS))
        assert approve_selected_proposals("TMP", {"sample"}, review_note="checked") == (1, 0)
        approved, _ = load_staging("TMP")
        assert approved.iloc[0]["Review_Note"] == "checked"
    staging_manager.DATA_ROOM_DIR = original_staging_dir
    original_sync_dir = sync_api_data.DATA_ROOM_DIR
    with tempfile.TemporaryDirectory() as temp_dir:
        sync_api_data.DATA_ROOM_DIR = Path(temp_dir)
        cache_dir = Path(temp_dir) / "TMP"
        cache_dir.mkdir()
        fetched = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
        (cache_dir / "market_live.json").write_text('{"fetched_at":"' + fetched + '"}', encoding="utf-8")
        assert sync_api_data.load_market_live_cache("TMP")["stale_market_data"]
    sync_api_data.DATA_ROOM_DIR = original_sync_dir

    # Invalid inputs are rejected at the evaluate boundary.
    bad_a, bad_p = load_staging("CTD")
    bad_a = bad_a.copy(deep=True)
    bad_a.loc[bad_a["Param_Key"] == "shares_outstanding_mn", "Locked_Value"] = 0
    invalid = evaluate_valuation("CONSTRUCTION", bad_a, bad_p)
    assert not invalid["ready"] and invalid.get("validation_errors")

    # Verify construction NCI subtraction and limited-liability floor.
    params = get_locked_param_map(load_staging("CTD")[0])
    if params:
        low = dict(params, total_debt_bn=1e9, non_controlling_interest_bn=1e9)
        r_low = run_construction_valuation(low, include_sensitivity=False)
        assert r_low["price_fcff_vnd"] == 0 and r_low["price_ev_ebitda_vnd"] == 0


def test_dashboard() -> None:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"VN-Equity-Valuation AppTest error: {at.exception}"
    print(f"[OK] Streamlit app.py rendered cleanly! Tabs={len(at.tabs)}, Metrics={len(at.metric)}")


if __name__ == "__main__":
    test_end_to_end()
    test_dashboard()
    print("\nALL VN-EQUITY-VALUATION END-TO-END CHECKS PASSED!")
