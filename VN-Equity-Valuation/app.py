"""
Web Dashboard Định giá Cổ phiếu — VN-Equity-Valuation (Data-driven).
Tách biệt hoàn toàn luồng gọi API (sync_api_data.py) với lõi tính toán (valuation_engine.py).
Chạy bằng lệnh: streamlit run app.py --server.port 8502
"""
from __future__ import annotations

import pandas as pd
from datetime import datetime
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.bridge_loader import list_available_bridge_symbols, load_forensic_contract
from src.config import (
    SECTOR_BOT_INFRA,
    SECTOR_LABELS,
    SECTOR_REAL_ESTATE,
    discover_data_room_symbols,
)
from src.report_exporter import (
    export_ai_audit_markdown,
    export_valuation_excel,
    export_valuation_pdf,
)
from src.staging_manager import approve_all_proposals, approve_selected_proposals, load_staging, save_staging
from src.sync_api_data import load_market_live_cache, sync_company_data
from src.valuation_engine import evaluate_valuation

st.set_page_config(
    page_title="VN-Equity-Valuation | Định giá BĐS & Xây dựng",
    page_icon="💎",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ================= SIDEBAR =================
st.sidebar.title("💎 VN-Equity-Valuation")
st.sidebar.caption("Định giá chuyên biệt BĐS (RNAV/DCF) & Xây dựng (FCFF/PB/EV-EBITDA)")

symbols = discover_data_room_symbols()
bridge_symbols = list_available_bridge_symbols()
missing_in_room = [s for s in bridge_symbols if s not in symbols]

if missing_in_room:
    if st.sidebar.button(f"➕ Đồng bộ {len(missing_in_room)} mã mới từ VAS-Forensic-Risk", width="stretch"):
        with st.spinner("Đang đồng bộ mã mới từ Bridge..."):
            for ms in missing_in_room:
                sync_company_data(ms, fetch_live_api=True)
        st.rerun()

if not symbols:
    st.error("Chưa có thư mục doanh nghiệp nào trong `data_room/`. Hãy bấm nút đồng bộ từ VAS-Forensic-Risk.")
    st.stop()


def _format_symbol_label(sym: str) -> str:
    try:
        c = load_forensic_contract(sym)
        sec_short = "BOT" if c["sector"] == SECTOR_BOT_INFRA else ("BĐS" if c["sector"] == SECTOR_REAL_ESTATE else "XD")
        lvl = c["forensic_gate"]["risk_level"]
        return f"{sym} — {c['company_name']} [{sec_short} | {lvl}]"
    except Exception:
        return sym


default_idx = symbols.index("KDH") if "KDH" in symbols else 0
selected_symbol = st.sidebar.selectbox(
    f"Chọn mã cổ phiếu ({len(symbols)} mã BĐS & Xây dựng)",
    options=symbols,
    index=default_idx,
    format_func=_format_symbol_label,
)

try:
    contract = load_forensic_contract(selected_symbol)
except FileNotFoundError as exc:
    st.error(str(exc))
    st.stop()

sector = contract["sector"]
fg = contract["forensic_gate"]
acc = contract["dynamic_accounting"]

st.sidebar.divider()
if st.sidebar.button("🔄 Đồng bộ API_LIVE & Delta Sync", width="stretch", help="Kéo giá/CP lưu hành mới & đẩy đề xuất vào AI_Proposed_Value (KHÔNG ghi đè Locked_Value)"):
    with st.spinner(f"Đang chạy Non-destructive Delta Sync cho {selected_symbol}..."):
        sync_res = sync_company_data(selected_symbol, fetch_live_api=True)
    st.sidebar.success(
        f"Đồng bộ xong! Giả định: +{sync_res['assumptions_stats']['added']} mới, "
        f"{sync_res['assumptions_stats']['update_available']} cần duyệt."
    )
    st.rerun()

df_assumptions, df_projects = load_staging(selected_symbol)
val_res = evaluate_valuation(sector, df_assumptions, df_projects)

st.sidebar.divider()
st.sidebar.subheader("📥 Xuất báo cáo Định giá")
ai_md_bytes = export_ai_audit_markdown(selected_symbol, contract, val_res, df_assumptions, df_projects)
st.sidebar.download_button(
    label=f"🤖 Tải gói kiểm chứng cho AI ({selected_symbol}.md)",
    data=ai_md_bytes,
    file_name=f"AI_Audit_Pack_{selected_symbol}.md",
    mime="text/markdown",
    width="stretch",
    help="Gom trọn Forensic Gate, BCTC Q3/2026 vs FY2025, Giả định và Kết quả định giá vào 1 file Markdown sạch để gửi cho ChatGPT / Claude / Gemini phản biện chéo.",
)
if val_res.get("ready"):
    xlsx_bytes = export_valuation_excel(selected_symbol, contract, val_res, df_assumptions, df_projects)
    st.sidebar.download_button(
        label=f"📊 Tải Excel Model ({selected_symbol})",
        data=xlsx_bytes,
        file_name=f"VN_Valuation_{selected_symbol}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
    )
    pdf_bytes = export_valuation_pdf(selected_symbol, contract, val_res)
    st.sidebar.download_button(
        label=f"📄 Tải Investment Memo PDF ({selected_symbol})",
        data=pdf_bytes,
        file_name=f"VN_Valuation_Memo_{selected_symbol}.pdf",
        mime="application/pdf",
        width="stretch",
    )
else:
    st.sidebar.info("Duyệt khóa giả định ở Tab 2 để bật nút xuất Excel & PDF.")

# ================= HEADER =================
st.title(f"💎 {selected_symbol} — {contract['company_name']}")
st.caption(
    f"Ngành: **{SECTOR_LABELS.get(sector, sector)}** | "
    f"Dữ liệu Forensic Gate: **{contract['source_system']}** (FY{contract['fiscal_year']} / {acc.get('latest_quarter_label', 'N/A')})"
)

tab_gate, tab_staging, tab_val = st.tabs(
    [
        "🛡️ Bước 1: Pre-Valuation Gate (Forensic)",
        "📂 Bước 2: Data Room & Delta Sync",
        "💎 Bước 3: Định giá & Ma trận độ nhạy",
    ]
)

# ================= TAB 1: PRE-VALUATION GATE =================
with tab_gate:
    st.subheader("Kết quả sàng lọc tự động từ Data Contract (`VAS-Forensic-Risk`)")
    if fg["distressed_flag"]:
        st.error("🚨 CẢNH BÁO DISTRESSED: Doanh nghiệp có điểm Forensic >= 60 hoặc kích hoạt Sàn rủi ro. Cẩn trọng Value Trap khi định giá!")
    else:
        st.success(f"✅ VƯỢT QUA CỔNG LỌC FORENSIC: {fg['risk_level']} ({fg['forensic_score']:.1f}/100)")

    g1, g2, g3, g4, g5 = st.columns(5)
    g1.metric("Điểm Forensic", f"{fg['forensic_score']:.1f} / 100")
    g2.metric("Biên an toàn yêu cầu", f"{fg.get('required_margin_of_safety_pct', 0.15)*100:.0f}%", help=fg.get("investment_stance", ""))
    g3.metric(
        "Forensic Risk Premium",
        f"+{fg['forensic_risk_premium_bps']} bps",
        help=f"Base theo điểm + 50 bps × {fg['medium_flags']} MEDIUM + 150 bps × {fg['high_flags']} HIGH",
    )
    g4.metric("Haircut Tồn kho ngoài DCF", f"{fg['asset_haircuts']['inventory_haircut_pct']*100:.0f}%")
    g5.metric("Haircut PT vượt ngưỡng", f"{fg['asset_haircuts']['receivables_haircut_pct']*100:.0f}%")

    q_lbl = acc.get("latest_quarter_label", "N/A")
    fy_lbl = f"FY{contract['fiscal_year']}"
    st.subheader(f"So sánh biến động kế toán động ({q_lbl} vs {fy_lbl})")

    comp_spec = [
        ("Hàng tồn kho dự án", float(acc.get("project_inventory_bn", 0.0) or 0.0), float(acc.get("quarter_project_inventory_bn", acc.get("project_inventory_bn", 0.0)) or 0.0)),
        ("Người mua trả tiền trước", float(acc.get("customer_advances_bn", 0.0) or 0.0), float(acc.get("quarter_customer_advances_bn", acc.get("customer_advances_bn", 0.0)) or 0.0)),
        ("Phải thu KH & Tiến độ HĐXD", float(acc.get("trade_and_poc_recv_bn", 0.0) or 0.0), float(acc.get("quarter_trade_and_poc_recv_bn", acc.get("trade_and_poc_recv_bn", 0.0)) or 0.0)),
        ("Vốn chủ sở hữu", float(acc.get("equity_bn", 0.0) or 0.0), float(acc.get("quarter_equity_bn", acc.get("equity_bn", 0.0)) or 0.0)),
    ]

    a_cols = st.columns(4)
    comp_rows = []
    for col_ui, (lbl, fy_val, q_val) in zip(a_cols, comp_spec):
        ytd_pct = ((q_val / fy_val) - 1.0) * 100.0 if abs(fy_val) > 1e-6 else None
        delta_txt = f"{ytd_pct:+.1f}% YTD" if ytd_pct is not None else "N/A"
        col_ui.metric(f"{lbl} ({q_lbl})", f"{q_val:,.1f} tỷ", delta=delta_txt, help=f"Kỳ gốc {fy_lbl}: {fy_val:,.1f} tỷ VND")
        comp_rows.append(
            {
                "Chỉ tiêu kế toán động": lbl,
                f"Kỳ gốc {fy_lbl} (Tỷ VND)": round(fy_val, 1),
                f"Kỳ hiện tại {q_lbl} (Tỷ VND)": round(q_val, 1),
                "Chênh lệch (Tỷ VND)": round(q_val - fy_val, 1),
                "Biến động (% YTD)": f"{ytd_pct:+.1f}%" if ytd_pct is not None else "N/A",
            }
        )
    st.dataframe(pd.DataFrame(comp_rows), width="stretch", hide_index=True)

    st.subheader("Red Flags tóm tắt từ Forensic Gate")
    if fg.get("red_flags_summary"):
        for rf_txt in fg["red_flags_summary"]:
            st.warning(rf_txt)
    else:
        st.info("Không có Red Flag trọng yếu.")

# ================= TAB 2: DATA ROOM & DELTA SYNC =================
with tab_staging:
    st.subheader(f"Hồ sơ giả định `data_room/{selected_symbol}/assumptions_staging.xlsx`")
    st.info(
        "**Cơ chế Non-destructive Delta Sync (Human-in-the-Loop):** Valuation Engine **CHỈ tính trên cột `Locked_Value`**. "
        "Mọi giá trị do API/AI mới quét về nằm ở cột `AI_Proposed_Value` (`DRAFT` / `UPDATE_AVAILABLE`) và không bao giờ ghi đè `Locked_Value`."
    )

    market_cache = load_market_live_cache(selected_symbol)
    if market_cache.get("corporate_action_warning"):
        st.error(market_cache.get("corporate_action_note", "Corporate Action Guard: manual share-count review required."))
    if market_cache.get("stale_market_data"):
        st.warning(market_cache.get("stale_warning_note", "Dữ liệu thị trường đã quá hạn."))
    review_note = st.text_input("Ghi chú duyệt / lý do chỉnh sửa (Review_Note)", key=f"review_note_{selected_symbol}")

    pending_a = df_assumptions[df_assumptions["Status"].isin(["DRAFT", "UPDATE_AVAILABLE"])] if not df_assumptions.empty else df_assumptions
    pending_p = df_projects[df_projects["Status"].isin(["DRAFT", "UPDATE_AVAILABLE"])] if not df_projects.empty else df_projects
    with st.expander("Duyệt chọn lọc từng dòng", expanded=False):
        a_keys = st.multiselect("Tham số cần duyệt", pending_a["Param_Key"].astype(str).tolist() if not pending_a.empty else [], key=f"approve_a_{selected_symbol}")
        p_names = st.multiselect("Dự án cần duyệt", pending_p["Project_Name"].astype(str).tolist() if not pending_p.empty else [], key=f"approve_p_{selected_symbol}")
        if a_keys:
            st.dataframe(pending_a[pending_a["Param_Key"].isin(a_keys)], hide_index=True)
        if p_names:
            st.dataframe(pending_p[pending_p["Project_Name"].isin(p_names)], hide_index=True)
        if st.button("✅ Duyệt & Khóa các dòng đã chọn", key=f"approve_selected_{selected_symbol}"):
            if market_cache.get("block_auto_approve_shares") and "shares_outstanding_mn" in a_keys:
                st.error("Corporate Action Guard yêu cầu xác minh và khóa số cổ phiếu thủ công.")
            else:
                approve_selected_proposals(selected_symbol, a_keys, p_names, review_note)
                st.rerun()

    n_pending_a = int(df_assumptions["Status"].isin(["DRAFT", "UPDATE_AVAILABLE"]).sum()) if not df_assumptions.empty else 0
    n_pending_p = int(df_projects["Status"].isin(["DRAFT", "UPDATE_AVAILABLE"]).sum()) if not df_projects.empty else 0

    b1, b2 = st.columns([1, 2])
    if b1.button(f"✅ Duyệt & Khóa tất cả đề xuất ({n_pending_a + n_pending_p} dòng)", type="primary", width="stretch"):
        market_cache = load_market_live_cache(selected_symbol)
        guarded_shares = bool(market_cache.get("block_auto_approve_shares"))
        ca, cp = approve_all_proposals(selected_symbol, skip_keys={"shares_outstanding_mn"} if guarded_shares else None, review_note=review_note)
        if guarded_shares:
            st.warning("Corporate Action Guard đang chặn duyệt tự động số cổ phiếu. Hãy xác minh nguồn và khóa `shares_outstanding_mn` thủ công.")
        st.success(f"Đã duyệt khóa {ca} giả định và {cp} dự án vào Locked_Value! Valuation Engine đã cập nhật tức thì.")
        st.rerun()

    st.markdown("#### 1. Bảng giả định chung (`Key_Assumptions`)")
    edited_a = st.data_editor(
        df_assumptions,
        width="stretch",
        hide_index=True,
        disabled=["Param_Key", "Data_Tier", "AI_Proposed_Value", "Status", "New_Source_Citation", "Last_Updated"],
        column_config={
            "Locked_Value": st.column_config.NumberColumn("Locked_Value (Engine dùng)", format="%.4f"),
            "AI_Proposed_Value": st.column_config.NumberColumn("AI_Proposed_Value (Nháp)", format="%.4f"),
        },
    )

    edited_p = df_projects
    if sector == SECTOR_REAL_ESTATE:
        st.markdown("#### 2. Danh mục dự án BĐS (`Project_RNAV`)")
        edited_p = st.data_editor(
            df_projects,
            width="stretch",
            num_rows="dynamic",
            hide_index=True,
            disabled=["AI_Proposed_ASP_Mn", "Status", "New_Source_Citation"],
            column_config={
                "Accounting_Channel": st.column_config.SelectboxColumn(
                    "Accounting_Channel",
                    options=["INVENTORY_154", "JV_ASSOC_222", "BCC_RECEIVABLE_138"],
                    help="INVENTORY_154: Tồn kho hợp nhất | JV_ASSOC_222: Liên doanh/Liên kết | BCC_RECEIVABLE_138: Hợp tác KD",
                ),
                "Book_Cost_Bn": st.column_config.NumberColumn("Book_Cost_Bn (Tỷ)", format="%.1f", help="Giá vốn sổ sách dự án để trừ khỏi NPV tránh tính trùng VCSH"),
                "Customer_Advances_Bn": st.column_config.NumberColumn("Ứng trước KH (Tỷ)", format="%.1f", help="Người mua trả tiền trước (Mã 312) phân bổ cho dự án để tránh trừ kép RNAV"),
                "Ownership_Pct": st.column_config.NumberColumn("Ownership_%", format="%.2f"),
                "NSA_Sqm": st.column_config.NumberColumn("NSA (m2)", format="%.0f"),
                "Locked_ASP_Mn": st.column_config.NumberColumn("Locked_ASP_Mn (Tr/m2)", format="%.1f"),
                "AI_Proposed_ASP_Mn": st.column_config.NumberColumn("AI_Proposed_ASP_Mn", format="%.1f"),
                "Net_ASP_Factor": st.column_config.NumberColumn("Net_ASP_Factor", format="%.2f", help="Loại VAT 10% + ~8% chiết khấu & phí BH"),
                "Dev_Cost_Pct": st.column_config.NumberColumn("Chi phí PT (%)", format="%.2f"),
                "Remaining_Cash_Inflow_Pct": st.column_config.NumberColumn("Remaining_Inflow_%", format="%.2f", help="Chỉ chiết khấu dòng tiền chưa thu"),
                "Legal_Discount_Pct": st.column_config.NumberColumn("Legal_Discount_%", format="%.2f", help="Chiết khấu theo giai đoạn pháp lý"),
            },
        )

    if st.button("💾 Lưu chỉnh sửa tay vào Locked_Value (Tính lại tức thì, 0 gọi API)"):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        for i in edited_a.index:
            if pd.notna(edited_a.at[i, "Locked_Value"]):
                edited_a.at[i, "Status"] = "LOCKED"
                edited_a.at[i, "Last_Updated"] = now_str
                if review_note:
                    edited_a.at[i, "Review_Note"] = review_note
        if sector == SECTOR_REAL_ESTATE and not edited_p.empty:
            for i in edited_p.index:
                if pd.notna(edited_p.at[i, "Locked_ASP_Mn"]):
                    edited_p.at[i, "Status"] = "LOCKED"
                    if review_note:
                        edited_p.at[i, "Review_Note"] = review_note
                edited_p.at[i, "Last_Updated"] = now_str
        save_staging(selected_symbol, edited_a, edited_p)
        st.success("Đã lưu `Locked_Value` mới và tính lại định giá tức thì!")
        st.rerun()

# ================= TAB 3: ĐỊNH GIÁ & MA TRẬN ĐỘ NHẠY =================
with tab_val:
    if not val_res.get("ready"):
        st.warning(val_res.get("message", "Chưa đủ giả định Locked_Value."))
        if val_res.get("missing_locked_params"):
            st.write("**Danh sách tham số đang thiếu `Locked_Value`:**", val_res.get("missing_locked_params", []))
        if val_res.get("validation_errors"):
            for ve in val_res["validation_errors"]:
                st.error(ve)
        st.stop()

    for warning in val_res.get("model_warnings", []):
        st.warning(warning)
    upside_pct = val_res["upside_pct"] * 100.0
    w = val_res["wacc_info"]

    v1, v2, v3, v4, v5 = st.columns(5)
    v1.metric("Giá thị trường", f"{val_res['current_price_vnd']:,.0f} đ")
    v2.metric("GIÁ MỤC TIÊU", f"{val_res['fair_value_vnd']:,.0f} đ", delta=f"{upside_pct:+.1f}%")
    v3.metric(
        "Giá mua tối đa (sau MoS)",
        f"{val_res['buy_below_vnd']:,.0f} đ",
        help=f"Đã trừ Biên an toàn yêu cầu {val_res['required_mos_pct']*100:.0f}% từ Forensic Gate",
    )
    v4.metric("WACC điều chỉnh", f"{val_res['wacc_used']*100:.2f}%", help=f"Ke_adj={w['ke_adj']*100:.2f}% | Kd_after={w['kd_after_tax']*100:.2f}%")
    if sector == SECTOR_REAL_ESTATE:
        v5.metric("RNAV sau chiết khấu", f"{val_res['rnav_target_bn']:,.0f} tỷ")
    elif sector == SECTOR_BOT_INFRA:
        v5.metric(
            "PV Dòng tiền BOT",
            f"{val_res['pv_bot_concessions_bn']:,.0f} tỷ",
            help=f"DT thu phí={val_res['annual_toll_rev_bn']:,.0f} tỷ/năm | Còn {val_res['remaining_concession_yrs']} năm thu phí",
        )
    else:
        v5.metric(
            "Độ phủ Backlog",
            f"{val_res['backlog_coverage_yrs']:.2f} năm",
            help=f"FDI/HT={val_res['backlog_fdi_infra_bn']:,.0f} tỷ | Dân dụng={val_res['backlog_residential_bn']:,.0f} tỷ",
        )

    st.divider()
    col_left, col_right = st.columns([1.2, 1.0])

    with col_left:
        if sector == SECTOR_REAL_ESTATE:
            st.subheader("Cấu trúc Định giá RNAV trên nền VCSH & Project DCF")
            if val_res["projects_df"].empty:
                st.info(
                    "Chưa có dự án bóc tách trong `Project_RNAV` — hệ thống đang định giá bảo thủ trên nền **Vốn chủ sở hữu sổ sách trừ Haircut Tồn kho** "
                    "(chưa cộng thặng dư đánh giá lại quỹ đất). Thêm dự án ở Tab 2 để tính thêm Thặng dư dự án."
                )
            fig_wf = go.Figure(
                go.Waterfall(
                    orientation="v",
                    measure=["relative", "relative", "relative", "relative", "relative", "total"],
                    x=["Parent Equity", "+ Thặng dư S-curve", "- HC Tồn kho", "- HC Phải thu", "- G&A Công ty mẹ", "RNAV Trước CK"],
                    y=[
                        val_res["parent_equity_bn"],
                        val_res["reval_surplus_bn"],
                        -val_res["inv_haircut_bn"],
                        -val_res["recv_haircut_bn"],
                        -val_res.get("corp_overhead_bn", 0.0),
                        val_res["rnav_gross_bn"],
                    ],
                    text=[
                        f"{val_res['parent_equity_bn']:,.0f}",
                        f"{val_res['reval_surplus_bn']:+,.0f}",
                        f"-{val_res['inv_haircut_bn']:,.0f}",
                        f"-{val_res['recv_haircut_bn']:,.0f}",
                        f"-{val_res.get('corp_overhead_bn', 0.0):,.0f}",
                        f"{val_res['rnav_gross_bn']:,.0f}",
                    ],
                    textposition="outside",
                )
            )
            fig_wf.update_layout(height=360, yaxis_title="Tỷ VND", margin=dict(l=15, r=15, t=20, b=20))
            st.plotly_chart(fig_wf, width="stretch")
            if not val_res["projects_df"].empty:
                st.dataframe(val_res["projects_df"], width="stretch", hide_index=True)
        elif sector == SECTOR_BOT_INFRA:
            st.subheader("Cấu trúc Định giá Hạ tầng & BOT thu phí (SOTP + EV/EBITDA)")
            bot_df = pd.DataFrame(
                [
                    {"Phương pháp": "SOTP + BOT Toll-Road DCF (60%)", "Giá (VND/CP)": val_res["price_sotp_vnd"]},
                    {"Phương pháp": "EV / EBITDA Hạ tầng (40%)", "Giá (VND/CP)": val_res["price_ev_ebitda_vnd"]},
                    {"Phương pháp": "GIÁ MỤC TIÊU BLENDED BOT", "Giá (VND/CP)": val_res["fair_value_vnd"]},
                ]
            )
            fig_bot = px.bar(
                bot_df,
                x="Phương pháp",
                y="Giá (VND/CP)",
                text_auto=",.0f",
                color="Phương pháp",
                color_discrete_sequence=["#0EA5E9", "#10B981", "#1B365D"],
            )
            fig_bot.add_hline(y=val_res["current_price_vnd"], line_dash="dash", line_color="#DC2626", annotation_text="Giá thị trường")
            fig_bot.update_layout(height=360, showlegend=False, margin=dict(l=15, r=15, t=20, b=20))
            st.plotly_chart(fig_bot, width="stretch")
            st.caption(
                f"PV dòng tiền thu phí ({val_res['remaining_concession_yrs']} năm, g={val_res['toll_traffic_growth']*100:.1f}%): "
                f"**{val_res['pv_bot_concessions_bn']:,.0f} tỷ** | Tài sản ngoài BOT: **{val_res['other_assets_net_bn']:,.0f} tỷ** | "
                f"Nợ vay ròng: **{val_res['net_debt_bn']:,.0f} tỷ** | NCI: **{val_res['nci_bn']:,.0f} tỷ**."
            )
        else:
            st.subheader("So sánh 3 Phương pháp Định giá Xây dựng (Blended)")
            methods_df = pd.DataFrame(
                [
                    {"Phương pháp": "Normalized FCFF (40%)", "Giá (VND/CP)": val_res["price_fcff_vnd"]},
                    {"Phương pháp": "Adjusted P/B sau Haircut (30%)", "Giá (VND/CP)": val_res["price_pb_vnd"]},
                    {"Phương pháp": "EV / EBITDA (30%)", "Giá (VND/CP)": val_res["price_ev_ebitda_vnd"]},
                    {"Phương pháp": "GIÁ MỤC TIÊU BLENDED", "Giá (VND/CP)": val_res["fair_value_vnd"]},
                ]
            )
            fig_bar = px.bar(
                methods_df,
                x="Phương pháp",
                y="Giá (VND/CP)",
                text_auto=",.0f",
                color="Phương pháp",
                color_discrete_sequence=["#3B82F6", "#10B981", "#F59E0B", "#1B365D"],
            )
            fig_bar.add_hline(y=val_res["current_price_vnd"], line_dash="dash", line_color="#DC2626", annotation_text="Giá thị trường")
            fig_bar.update_layout(height=360, showlegend=False, margin=dict(l=15, r=15, t=20, b=20))
            st.plotly_chart(fig_bar, width="stretch")

            st.markdown("#### Dự báo FCFF 3 năm và Terminal Value")
            st.dataframe(val_res["fcff_schedule_df"], hide_index=True, width="stretch")
            st.caption(f"PV FCFF 3 năm: {val_res['pv_fcff_explicit_bn']:,.2f} tỷ | PV Terminal Value: {val_res['pv_terminal_bn']:,.2f} tỷ")

    if sector == SECTOR_BOT_INFRA:
        with st.expander("Lịch dòng tiền BOT và đại tu định kỳ"):
            st.dataframe(val_res["bot_schedule_df"], hide_index=True, width="stretch")
            st.caption(f"Tổng chi phí đại tu trong thời hạn nhượng quyền: {val_res['total_overhaul_bn']:,.2f} tỷ VND")

    with col_right:
        st.subheader("Ma trận Độ nhạy 5×5 (Sensitivity Matrix)")
        sens_df: pd.DataFrame = val_res["sensitivity"]
        fig_sens = px.imshow(
            sens_df,
            text_auto=",.0f",
            aspect="auto",
            color_continuous_scale="RdYlGn",
            labels={"color": "VND/CP"},
        )
        fig_sens.update_layout(height=360, margin=dict(l=10, r=10, t=20, b=20))
        st.plotly_chart(fig_sens, width="stretch")
        st.dataframe(sens_df.style.format("{:,.0f}"), width="stretch")
        if sector not in (SECTOR_REAL_ESTATE, SECTOR_BOT_INFRA) and val_res.get("dso_sensitivity") is not None:
            st.markdown("#### Kiểm tra Độ nhạy DSO trong ΔNWC (Tác động lên FCFF & Giá mục tiêu)")
            st.dataframe(val_res["dso_sensitivity"], width="stretch", hide_index=True)

    # --- ĐỐI CHIẾU DẢI ĐỊNH GIÁ P/B & BỐI CẢNH LỊCH SỬ ---
    st.divider()
    st.subheader("📊 Đối chiếu Bội số P/B (Thị trường vs Mục tiêu) & Nền tảng VCSH")
    shares_mn_cur = float(val_res.get("locked_params", {}).get("shares_outstanding_mn", 0.0) or 0.0)
    parent_eq_cur = float(val_res.get("parent_equity_bn", 0.0) or 0.0)
    bvps_vnd = (parent_eq_cur * 1000.0 / shares_mn_cur) if shares_mn_cur > 0 else 0.0
    pb_market = (val_res["current_price_vnd"] / bvps_vnd) if bvps_vnd > 0 else 0.0
    pb_target = (val_res["fair_value_vnd"] / bvps_vnd) if bvps_vnd > 0 else 0.0
    pb_buy = (val_res["buy_below_vnd"] / bvps_vnd) if bvps_vnd > 0 else 0.0

    pb1, pb2, pb3, pb4 = st.columns(4)
    pb1.metric("BVPS Công ty mẹ (trừ NCI)", f"{bvps_vnd:,.0f} đ/CP")
    pb2.metric("P/B Thị trường hiện tại", f"{pb_market:.2f}x")
    pb3.metric("P/B Hàm ý tại Giá mục tiêu", f"{pb_target:.2f}x")
    pb4.metric("P/B tại Vùng mua tối đa (MoS)", f"{pb_buy:.2f}x")

    pb_band_df = pd.DataFrame(
        [
            {"Vùng định giá": "Giá mua tối đa (sau MoS)", "P/B (x)": round(pb_buy, 2)},
            {"Vùng định giá": "Thị trường hiện tại", "P/B (x)": round(pb_market, 2)},
            {"Vùng định giá": "Giá mục tiêu (Fair Value)", "P/B (x)": round(pb_target, 2)},
            {"Vùng định giá": "Ngưỡng P/B = 1.0x (Sổ sách)", "P/B (x)": 1.0},
        ]
    )
    fig_pb = px.bar(
        pb_band_df,
        x="Vùng định giá",
        y="P/B (x)",
        text_auto=".2f",
        color="Vùng định giá",
        color_discrete_sequence=["#16A34A", "#DC2626", "#1B365D", "#94A3B8"],
    )
    fig_pb.update_layout(height=280, showlegend=False, margin=dict(l=15, r=15, t=15, b=15))
    st.plotly_chart(fig_pb, width="stretch")
