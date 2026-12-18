"""
Web Dashboard tương tác cho hệ thống VAS-Forensic-Risk.
Chạy bằng lệnh: streamlit run app.py
"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.config import (
    BENEISH_THRESHOLD,
    SECTOR_CONSTRUCTION,
    SECTOR_LABELS,
    SECTOR_REAL_ESTATE,
    UNIVERSE,
)
from src.data_fetcher import fetch_company_financials
from src.exporter import (
    compute_sector_medians,
    export_ai_audit_pack_md,
    export_company_pdf,
    export_to_excel,
)
from src.forensic_engine import evaluate_company
from src.vas_mapper import DEFAULT_NOTES_CSV, load_notes_override, map_vas_annual

st.set_page_config(
    page_title="VAS-Forensic-Risk | Cảnh báo rủi ro BCTC",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ================= CSS TÙY CHỈNH NHẸ =================
st.markdown(
    """
    <style>
    .risk-badge {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 999px;
        font-weight: 700;
        font-size: 0.9rem;
    }
    .risk-high { background-color: #FEE2E2; color: #991B1B; border: 1px solid #FCA5A5; }
    .risk-med  { background-color: #FEF3C7; color: #92400E; border: 1px solid #FCD34D; }
    .risk-safe { background-color: #DCFCE7; color: #166534; border: 1px solid #86EFAC; }
    .flag-card {
        padding: 10px 14px;
        border-radius: 8px;
        margin-bottom: 8px;
        border-left: 5px solid;
    }
    .flag-high { background-color: #FEF2F2; border-left-color: #DC2626; color: #1F2937; }
    .flag-med  { background-color: #FFFBEB; border-left-color: #D97706; color: #1F2937; }
    .flag-safe { background-color: #F0FDF4; border-left-color: #16A34A; color: #1F2937; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner="Đang tải và chấm điểm dữ liệu 12 doanh nghiệp chuẩn VAS...")
def load_all_evaluations(notes_mtime: float, force_refresh: bool = False):
    notes_df = load_notes_override()
    all_vas_full: dict[str, pd.DataFrame] = {}
    all_evals: dict[str, pd.DataFrame] = {}
    all_flags: dict[str, dict[int, list[dict[str, str]]]] = {}
    matrix_rows: list[dict] = []

    for sym, meta in UNIVERSE.items():
        raw = fetch_company_financials(sym, force_refresh=force_refresh)
        df_vas = map_vas_annual(raw, notes_df=notes_df)
        df_eval, flags_by_year = evaluate_company(df_vas, sector=meta["sector"])
        all_vas_full[sym] = df_vas
        all_evals[sym] = df_eval
        all_flags[sym] = flags_by_year

        row_info = {
            "Mã CP": sym,
            "Doanh nghiệp": meta["name"],
            "Ngành": SECTOR_LABELS[meta["sector"]],
            "Nhóm": meta["cohort"],
        }
        for _, r in df_eval.iterrows():
            row_info[str(int(r["year"]))] = round(float(r["risk_score"]), 1)

        if not df_eval.empty:
            last = df_eval.iloc[-1]
            row_info["Điểm mới nhất"] = round(float(last["risk_score"]), 1)
            row_info["Mức rủi ro"] = str(last["risk_level"])
            row_info["Cờ (H/M)"] = f"{int(last['high_flags'])}H / {int(last['medium_flags'])}M"
        matrix_rows.append(row_info)

    summary_df = pd.DataFrame(matrix_rows)
    return summary_df, all_evals, all_flags, all_vas_full


@st.cache_data(show_spinner="Đang tải & chấm điểm BCTC mã tra cứu từ Vietcap IQ...")
def load_single_company(symbol: str, sector: str, notes_mtime: float, force_refresh: bool = False):
    notes_df = load_notes_override()
    raw = fetch_company_financials(symbol, force_refresh=force_refresh)
    df_vas = map_vas_annual(raw, notes_df=notes_df)
    if df_vas.empty:
        return pd.DataFrame(), {}, pd.DataFrame()
    df_eval, flags_by_year = evaluate_company(df_vas, sector=sector)
    return df_eval, flags_by_year, df_vas


def _risk_badge_html(level: str) -> str:
    if "RỦI RO CAO" in level:
        cls = "risk-high"
    elif "CẢNH BÁO" in level:
        cls = "risk-med"
    else:
        cls = "risk-safe"
    return f'<span class="risk-badge {cls}">{level}</span>'


def _fmt_ratio(val, suffix="x", pct=False) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    if pct:
        return f"{val * 100:.1f}%"
    return f"{val:.2f}{suffix}"


# ================= SIDEBAR =================
st.sidebar.title("🛡️ VAS-Forensic-Risk")
st.sidebar.caption("Hệ thống cảnh báo rủi ro BCTC chuẩn Thông tư 200")

notes_mtime = DEFAULT_NOTES_CSV.stat().st_mtime if DEFAULT_NOTES_CSV.exists() else 0.0

if st.sidebar.button("🔄 Cập nhật BCTC mới từ API", width="stretch"):
    load_all_evaluations.clear()
    load_single_company.clear()
    with st.spinner("Đang làm mới dữ liệu từ Vietcap IQ..."):
        summary_df, all_evals, all_flags, all_vas_full = load_all_evaluations(notes_mtime, force_refresh=True)
    st.sidebar.success("Đã cập nhật xong BCTC mới nhất!")
else:
    summary_df, all_evals, all_flags, all_vas_full = load_all_evaluations(notes_mtime, force_refresh=False)

st.sidebar.divider()
lookup_mode = st.sidebar.radio(
    "Nguồn mã cổ phiếu thẩm định",
    options=["12 mã mẫu đối xứng", "Tra cứu mã bất kỳ"],
    index=0,
)

if lookup_mode == "12 mã mẫu đối xứng":
    symbol_options = list(UNIVERSE.keys())
    selected_symbol = st.sidebar.selectbox(
        "Chọn mã cổ phiếu thẩm định",
        options=symbol_options,
        index=symbol_options.index("NVL") if "NVL" in symbol_options else 0,
        format_func=lambda s: f"{s} — {UNIVERSE[s]['name']} ({SECTOR_LABELS[UNIVERSE[s]['sector']]})",
    )
    df_comp = all_evals[selected_symbol]
    flags_comp = all_flags[selected_symbol]
    df_vas_comp = all_vas_full[selected_symbol]
    meta_comp = UNIVERSE[selected_symbol]
else:
    raw_sym = st.sidebar.text_input(
        "Nhập mã cổ phiếu (BĐS / Xây dựng)",
        value="DXG",
        max_chars=10,
        help="Ví dụ: DXG, CEO, TCH, HDG, PC1, LCG, DPG...",
    )
    selected_symbol = raw_sym.strip().upper() or "DXG"
    custom_sector = st.sidebar.selectbox(
        "Chọn Profile ngành chấm điểm",
        options=[SECTOR_REAL_ESTATE, SECTOR_CONSTRUCTION],
        format_func=lambda s: SECTOR_LABELS[s],
    )
    if selected_symbol in UNIVERSE and UNIVERSE[selected_symbol]["sector"] == custom_sector:
        df_comp = all_evals[selected_symbol]
        flags_comp = all_flags[selected_symbol]
        df_vas_comp = all_vas_full[selected_symbol]
        meta_comp = UNIVERSE[selected_symbol]
    else:
        df_comp, flags_comp, df_vas_comp = load_single_company(selected_symbol, custom_sector, notes_mtime, force_refresh=False)
        meta_comp = {
            "name": UNIVERSE[selected_symbol]["name"] if selected_symbol in UNIVERSE else f"Doanh nghiệp {selected_symbol}",
            "sector": custom_sector,
            "cohort": "Tra cứu ngoài danh mục mẫu",
        }

years_available = sorted([int(y) for y in df_comp["year"].tolist()], reverse=True) if not df_comp.empty else []
selected_year = st.sidebar.selectbox(
    "Chọn năm đánh giá chi tiết",
    options=years_available,
    index=0 if years_available else None,
)

sector_filter = st.sidebar.radio(
    "Lọc ngành ở Tab Tổng quan",
    options=["Tất cả", "Bất động sản", "Xây dựng & Hạ tầng"],
    index=0,
)

# Nút xuất Excel & PDF
st.sidebar.divider()
st.sidebar.subheader("📥 Xuất báo cáo Audit Trail")

sector_medians = (
    compute_sector_medians(all_evals, UNIVERSE, meta_comp["sector"], selected_year)
    if selected_year is not None
    else {}
)

excel_bytes = export_to_excel(
    summary_df,
    df_comp,
    flags_comp,
    selected_symbol,
    meta_comp,
    df_vas_full=df_vas_comp,
)
st.sidebar.download_button(
    label=f"📊 Tải Excel công thức sống ({selected_symbol})",
    data=excel_bytes,
    file_name=f"VAS_Forensic_{selected_symbol}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    width="stretch",
)

pdf_bytes = export_company_pdf(
    df_comp,
    flags_comp,
    selected_symbol,
    meta_comp,
    selected_year=selected_year,
    sector_medians=sector_medians,
)
st.sidebar.download_button(
    label=f"📄 Tải PDF Tear Sheet ({selected_symbol} - {selected_year})",
    data=pdf_bytes,
    file_name=f"VAS_Forensic_{selected_symbol}_{selected_year}.pdf",
    mime="application/pdf",
    width="stretch",
)

ai_pack_bytes = export_ai_audit_pack_md(
    df_comp,
    flags_comp,
    selected_symbol,
    meta_comp,
    selected_year=selected_year,
    sector_medians=sector_medians,
    summary_df=summary_df,
    df_vas_full=df_vas_comp,
)
st.sidebar.download_button(
    label=f"🤖 Tải gói kiểm chứng cho AI ({selected_symbol} - {selected_year}.md)",
    data=ai_pack_bytes,
    file_name=f"AI_Audit_Pack_Forensic_{selected_symbol}_{selected_year}.md",
    mime="text/markdown",
    width="stretch",
    help="Xuất file Markdown chứa toàn bộ số liệu BCTC Thông tư 200, khớp nối LCTT, phân rã 5 nhóm điểm, 8 biến Beneish M-Score, Red Flags & Layer 2 để gửi sang Claude/ChatGPT/Gemini kiểm chứng chéo.",
)

# ================= MAIN LAYOUT =================
st.title("🛡️ VAS-Forensic-Risk — Thẩm định Rủi ro BCTC Doanh nghiệp")
st.caption("Kiểm chứng đối xứng 12 doanh nghiệp Bất động sản & Xây dựng/Hạ tầng (2019 – mới nhất) • Chuẩn VAS Thông tư 200")

tab_overview, tab_detail, tab_notes = st.tabs(
    ["📋 Tổng quan 12 doanh nghiệp", f"🔍 Soi chi tiết: {selected_symbol}", "📝 Thuyết minh bổ sung (Layer 2)"]
)

# ================= TAB 1: TỔNG QUAN 12 MÃ =================
with tab_overview:
    df_view = summary_df.copy()
    if sector_filter != "Tất cả":
        df_view = df_view[df_view["Ngành"] == sector_filter].reset_index(drop=True)

    n_safe = int((df_view["Mức rủi ro"] == "AN TOÀN").sum())
    n_warn = int((df_view["Mức rủi ro"] == "CẢNH BÁO").sum())
    n_high = int((df_view["Mức rủi ro"] == "RỦI RO CAO").sum())
    avg_score = df_view["Điểm mới nhất"].mean() if not df_view.empty else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Điểm rủi ro TB (năm mới nhất)", f"{avg_score:.1f} / 100")
    c2.metric("🟢 An toàn (< 35)", f"{n_safe} mã")
    c3.metric("🟡 Cảnh báo (35 – 59.9)", f"{n_warn} mã")
    c4.metric("🔴 Rủi ro cao (>= 60)", f"{n_high} mã")

    st.subheader("Bản đồ nhiệt (Heatmap) Điểm rủi ro Forensic theo năm")
    year_cols = [c for c in df_view.columns if c.isdigit()]
    if year_cols and not df_view.empty:
        heat_df = df_view.set_index("Mã CP")[year_cols]
        fig_heat = px.imshow(
            heat_df,
            text_auto=".1f",
            aspect="auto",
            color_continuous_scale=[
                (0.0, "#16A34A"),
                (0.35, "#FEF08A"),
                (0.60, "#F97316"),
                (1.0, "#DC2626"),
            ],
            zmin=0,
            zmax=100,
            labels={"x": "Năm kiểm toán", "y": "Mã cổ phiếu", "color": "Điểm rủi ro"},
        )
        fig_heat.update_layout(height=420, margin=dict(l=20, r=20, t=20, b=20))
        st.plotly_chart(fig_heat, width="stretch")

    st.subheader("Ma trận điểm rủi ro chi tiết")

    def _color_level(val):
        if val == "RỦI RO CAO":
            return "background-color: #FEE2E2; color: #991B1B; font-weight: bold;"
        if val == "CẢNH BÁO":
            return "background-color: #FEF3C7; color: #92400E; font-weight: bold;"
        if val == "AN TOÀN":
            return "background-color: #DCFCE7; color: #166534; font-weight: bold;"
        return ""

    styled_df = df_view.style.map(_color_level, subset=["Mức rủi ro"])
    st.dataframe(styled_df, width="stretch", hide_index=True)

# ================= TAB 2: SOI CHI TIẾT DOANH NGHIỆP =================
with tab_detail:
    if df_comp.empty or selected_year is None:
        st.warning(f"Không có dữ liệu BCTC cho mã {selected_symbol}.")
    else:
        row_yr = df_comp[df_comp["year"] == selected_year].iloc[0]
        st.markdown(
            f"### {selected_symbol} — {meta_comp['name']} &nbsp; {_risk_badge_html(str(row_yr['risk_level']))}",
            unsafe_allow_html=True,
        )
        st.caption(
            f"Ngành: **{SECTOR_LABELS[meta_comp['sector']]}** | Nhóm đối chiếu: **{meta_comp['cohort']}** | Năm đánh giá: **{selected_year}**"
        )

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Điểm Forensic", f"{row_yr['risk_score']:.1f} / 100")
        k2.metric("Cờ cảnh báo", f"{int(row_yr['high_flags'])}H / {int(row_yr['medium_flags'])}M")
        k3.metric(
            "Vay NH / Tiền khả dụng",
            _fmt_ratio(row_yr["st_debt_to_cash"], suffix="x"),
            help="Đã kiểm soát khớp nối CĐKT–LCTT & trừ tiền phong tỏa Layer 2 (nếu có)",
        )
        icr_help = "Core EBIT / Lãi vay chuẩn hóa (đang áp sàn lãi suất 8%)" if bool(row_yr.get("is_icr_stressed", False)) else "Core EBIT / Lãi vay chuẩn hóa"
        k4.metric(
            "ICR Chuẩn hóa",
            _fmt_ratio(row_yr["icr_norm"], suffix="x"),
            help=icr_help,
        )
        c3_sum = float(row_yr.get("cfo_3y_sum", 0) or 0)
        n3_sum = float(row_yr.get("ni_3y_sum", 0) or 0)
        if pd.isna(row_yr["cfo_to_ni_3y"]) and n3_sum <= 0:
            cfo3_display = "Lỗ & CFO âm" if c3_sum < 0 else "Lỗ, CFO dương"
        else:
            cfo3_display = _fmt_ratio(row_yr["cfo_to_ni_3y"], suffix="x")
        k5.metric(
            "CFO / LNST (3Y)",
            cfo3_display,
            help=f"Tổng CFO 3Y = {c3_sum:,.1f} tỷ | Tổng LNST 3Y = {n3_sum:,.1f} tỷ | CFO 3Y / TS BQ = {_fmt_ratio(row_yr.get('cfo_3y_to_avg_assets'), suffix='', pct=True)}",
        )

        if bool(row_yr.get("floor_lifted", False)):
            st.error(
                f"🚨 **Cơ chế Sàn rủi ro (Risk Floor) đã nâng điểm từ {float(row_yr.get('raw_score', 0)):.1f} lên {float(row_yr['risk_score']):.1f}:** "
                f"{row_yr.get('floor_reason', '')}"
            )

        # Phân rã điểm rủi ro theo từng nhóm
        st.subheader(f"🧩 Phân rã điểm rủi ro theo từng nhóm — Năm {selected_year}")
        b_list = row_yr.get("score_breakdown") if "score_breakdown" in row_yr.index else None
        if isinstance(b_list, list) and b_list:
            bd_df = pd.DataFrame(b_list)
            bd_df["pct_used"] = (bd_df["score"] / bd_df["max_score"].replace(0, 1) * 100.0).round(1)
            bd_df["label"] = bd_df.apply(lambda r: f"{r['score']:.1f} / {r['max_score']:.0f}", axis=1)

            def _bar_color(pct: float) -> str:
                if pct >= 70:
                    return "#DC2626"
                if pct >= 40:
                    return "#F59E0B"
                return "#16A34A"

            b_col1, b_col2 = st.columns([1.15, 1.35])
            with b_col1:
                fig_bd = go.Figure()
                fig_bd.add_trace(
                    go.Bar(
                        y=bd_df["group"],
                        x=bd_df["max_score"],
                        orientation="h",
                        name="Điểm tối đa nhóm",
                        marker_color="#E5E7EB",
                        hoverinfo="skip",
                    )
                )
                fig_bd.add_trace(
                    go.Bar(
                        y=bd_df["group"],
                        x=bd_df["score"],
                        orientation="h",
                        name="Điểm thực tế",
                        marker_color=[_bar_color(p) for p in bd_df["pct_used"]],
                        text=bd_df["label"],
                        textposition="outside",
                    )
                )
                fig_bd.update_layout(
                    barmode="overlay",
                    xaxis_title="Điểm rủi ro",
                    yaxis=dict(autorange="reversed"),
                    height=260,
                    showlegend=False,
                    margin=dict(l=10, r=45, t=10, b=20),
                )
                st.plotly_chart(fig_bd, width="stretch")

            with b_col2:
                bd_view = bd_df[["group", "label", "pct_used", "metrics"]].rename(
                    columns={
                        "group": "Nhóm tiêu chí",
                        "label": "Điểm / Tối đa",
                        "pct_used": "Tỷ lệ (%)",
                        "metrics": "Chỉ số cấu thành chính",
                    }
                )
                st.dataframe(bd_view, width="stretch", hide_index=True, height=250)

        # Red Flags
        st.subheader(f"🚩 Danh sách Red Flags — Năm {selected_year}")
        yr_flags = flags_comp.get(selected_year, [])
        if not yr_flags:
            st.markdown(
                '<div class="flag-card flag-safe"><b>✅ AN TOÀN:</b> Không ghi nhận cờ cảnh báo rủi ro trọng yếu nào trong năm này.</div>',
                unsafe_allow_html=True,
            )
        else:
            for f in yr_flags:
                cls = "flag-high" if f["severity"] == "HIGH" else "flag-med"
                icon = "🔴" if f["severity"] == "HIGH" else "🟡"
                st.markdown(
                    f'<div class="flag-card {cls}">'
                    f"<b>{icon} [{f['severity']}] {f['category']} — {f['title']}</b><br/>"
                    f"<span>{f['detail']}</span>"
                    f"</div>",
                    unsafe_allow_html=True,
                )

        # 4 biểu đồ Plotly (2x2)
        st.subheader("📈 Biểu đồ phân tích chuỗi thời gian")
        col_l, col_r = st.columns(2)

        with col_l:
            fig_score = go.Figure()
            fig_score.add_trace(
                go.Scatter(
                    x=df_comp["year"],
                    y=df_comp["risk_score"],
                    mode="lines+markers+text",
                    text=[f"{v:.1f}" for v in df_comp["risk_score"]],
                    textposition="top center",
                    line=dict(color="#1B365D", width=3),
                    marker=dict(size=9),
                    name="Điểm Forensic",
                )
            )
            fig_score.add_hline(y=60, line_dash="dash", line_color="#DC2626", annotation_text="Rủi ro cao (60)")
            fig_score.add_hline(y=35, line_dash="dash", line_color="#D97706", annotation_text="Cảnh báo (35)")
            fig_score.update_layout(
                title="Diễn biến Điểm rủi ro Forensic (0–100)",
                yaxis=dict(range=[0, 105]),
                xaxis=dict(dtick=1),
                height=340,
                margin=dict(l=20, r=20, t=45, b=20),
            )
            st.plotly_chart(fig_score, width="stretch")

        with col_r:
            fig_cf = go.Figure()
            fig_cf.add_trace(go.Bar(x=df_comp["year"], y=df_comp["net_income"], name="LNST (Tỷ)", marker_color="#3B82F6"))
            fig_cf.add_trace(go.Bar(x=df_comp["year"], y=df_comp["cfo"], name="CFO (Tỷ)", marker_color="#10B981"))
            fig_cf.update_layout(
                title="Chất lượng lợi nhuận: LNST vs Dòng tiền kinh doanh (CFO)",
                barmode="group",
                xaxis=dict(dtick=1),
                height=340,
                margin=dict(l=20, r=20, t=45, b=20),
            )
            st.plotly_chart(fig_cf, width="stretch")

        col_l2, col_r2 = st.columns(2)
        with col_l2:
            fig_liq = go.Figure()
            fig_liq.add_trace(go.Bar(x=df_comp["year"], y=df_comp["st_debt"], name="Vay ngắn hạn (Tỷ)", marker_color="#EF4444"))
            fig_liq.add_trace(go.Bar(x=df_comp["year"], y=df_comp["cash_and_st_inv"], name="Tiền & ĐTNH (Tỷ)", marker_color="#22C55E"))
            fig_liq.update_layout(
                title="Thanh khoản ngắn hạn: Vay ngắn hạn vs Tiền & ĐTNH",
                barmode="group",
                xaxis=dict(dtick=1),
                height=340,
                margin=dict(l=20, r=20, t=45, b=20),
            )
            st.plotly_chart(fig_liq, width="stretch")

        with col_r2:
            if meta_comp["sector"] == SECTOR_REAL_ESTATE:
                fig_sec = go.Figure()
                fig_sec.add_trace(go.Bar(x=df_comp["year"], y=df_comp["project_inventory"], name="Tồn kho dự án (Tỷ)", marker_color="#F59E0B"))
                fig_sec.add_trace(go.Bar(x=df_comp["year"], y=df_comp["customer_advances"], name="Người mua trả trước (Tỷ)", marker_color="#0EA5E9"))
                fig_sec.update_layout(
                    title="Đặc thù BĐS: Tồn kho dự án vs Người mua trả tiền trước",
                    barmode="group",
                    xaxis=dict(dtick=1),
                    height=340,
                    margin=dict(l=20, r=20, t=45, b=20),
                )
            else:
                fig_sec = go.Figure()
                fig_sec.add_trace(
                    go.Bar(
                        x=df_comp["year"],
                        y=df_comp["dso_days"],
                        name="DSO (Ngày)",
                        marker_color="#F97316",
                        text=[f"{v:.0f}" if pd.notna(v) else "" for v in df_comp["dso_days"]],
                        textposition="outside",
                    )
                )
                fig_sec.add_hline(y=180, line_dash="dash", line_color="#DC2626", annotation_text="Ngưỡng rủi ro (180 ngày)")
                fig_sec.update_layout(
                    title="Đặc thù Xây dựng: Kỳ thu tiền bình quân DSO (Ngày)",
                    xaxis=dict(dtick=1),
                    height=340,
                    margin=dict(l=20, r=20, t=45, b=20),
                )
            st.plotly_chart(fig_sec, width="stretch")

        with st.expander("📑 Xem bảng chỉ số Forensic chi tiết qua các năm (gồm Altman Z'' tham khảo)"):
            display_cols = [
                "year", "raw_score", "risk_score", "risk_level", "st_debt_to_cash", "net_debt_to_equity",
                "icr_cash", "icr_norm", "is_icr_stressed", "cfo_to_ni_3y", "cfo_3y_to_avg_assets", "accrual_ratio",
                "beneish_m_score", "dso_days", "dso_minus_dpo", "op_recv_to_equity", "prov_to_recv",
                "other_recv_to_assets", "proj_inv_to_assets", "advances_to_inv", "core_roa", "altman_zpp",
            ]
            cols_ok = [c for c in display_cols if c in df_comp.columns]
            st.dataframe(df_comp[cols_ok], width="stretch", hide_index=True)

# ================= TAB 3: THUYẾT MINH BỔ SUNG (LAYER 2) =================
with tab_notes:
    notes_df = load_notes_override()
    target_yr = selected_year if selected_year is not None else 2025

    st.subheader(f"📝 Nhập Thuyết minh bổ sung (Layer 2) — {selected_symbol} (Năm {target_yr})")
    st.info(
        f"Đang mở khung nhập riêng cho **{selected_symbol} — Năm {target_yr}** (theo mã & năm bạn chọn ở thanh bên trái). "
        "Dữ liệu lưu tại `data/layer2_notes.csv` và tự động đồng bộ sang Mục 6 PDF & sheet `Layer2_ThuyetMinh` trên Excel."
    )

    # Tìm dòng hiện có của (selected_symbol, target_yr) nếu đã lưu trước đó
    existing_mask = (notes_df["symbol"] == selected_symbol) & (notes_df["year"] == target_yr) if not notes_df.empty else pd.Series(dtype=bool)
    cur_row = notes_df[existing_mask].iloc[-1] if (not notes_df.empty and existing_mask.any()) else None

    def _init_num(col: str) -> float | None:
        if cur_row is not None and col in cur_row.index and pd.notna(cur_row[col]):
            try:
                return float(cur_row[col])
            except (TypeError, ValueError):
                return None
        return None

    audit_options = [
        "",
        "Chấp nhận toàn phần",
        "Nhấn mạnh - Hoạt động liên tục",
        "Ngoại trừ",
        "Trái ngược",
        "Từ chối",
    ]
    cur_audit = str(cur_row["audit_qualification"]).strip() if (cur_row is not None and "audit_qualification" in cur_row.index and pd.notna(cur_row["audit_qualification"])) else ""
    if cur_audit and cur_audit not in audit_options:
        audit_options.append(cur_audit)
    cur_note = str(cur_row["analyst_note"]).strip() if (cur_row is not None and "analyst_note" in cur_row.index and pd.notna(cur_row["analyst_note"])) else ""

    with st.form(key=f"layer2_form_{selected_symbol}_{target_yr}"):
        fc1, fc2, fc3 = st.columns(3)
        v_bonds = fc1.number_input("Trái phiếu đáo hạn 12T (Tỷ VND)", value=_init_num("bonds_due_12m_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Để trống nếu chưa có")
        v_rp = fc2.number_input("Phải thu bên LQ / BCC (Tỷ VND)", value=_init_num("related_party_recv_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Để trống nếu chưa có")
        v_cap_int = fc3.number_input("Lãi vay vốn hóa trong kỳ (Tỷ VND)", value=_init_num("capitalized_interest_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Để trống nếu chưa có")

        fc4, fc5, fc6 = st.columns(3)
        v_restr = fc4.number_input("Tiền bị phong tỏa / ký quỹ (Tỷ VND)", value=_init_num("restricted_cash_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Để trống nếu chưa có")
        v_stall = fc5.number_input("Tồn kho vướng pháp lý (Tỷ VND)", value=_init_num("stalled_inventory_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Để trống nếu chưa có")
        v_bcc_prof = fc6.number_input("Lợi nhuận BCC xác minh (Tỷ VND)", value=_init_num("verified_bcc_profit_bn"), min_value=0.0, step=10.0, format="%.1f", placeholder="Cộng vào Core EBIT cho BĐS", help="Lợi nhuận chia sẻ từ hợp đồng BCC hạch toán ở Doanh thu tài chính Mã 21 đã xác minh từ Thuyết minh kiểm toán.")

        v_audit = st.selectbox(
            "Ý kiến kiểm toán",
            options=audit_options,
            index=audit_options.index(cur_audit),
            format_func=lambda x: "— Chưa cập nhật —" if x == "" else x,
        )

        v_note = st.text_input("Ghi chú từ Thuyết minh BCTC", value=cur_note, placeholder="VD: BCKT kiểm toán ngày ..., thuyết minh số ...")
        submitted = st.form_submit_button(f"💾 Lưu thuyết minh cho {selected_symbol} ({target_yr}) & Tính lại điểm", type="primary")

    if submitted:
        new_entry = {
            "symbol": selected_symbol,
            "year": int(target_yr),
            "bonds_due_12m_bn": v_bonds,
            "related_party_recv_bn": v_rp,
            "capitalized_interest_bn": v_cap_int,
            "restricted_cash_bn": v_restr,
            "stalled_inventory_bn": v_stall,
            "verified_bcc_profit_bn": v_bcc_prof,
            "audit_qualification": v_audit,
            "analyst_note": v_note,
        }
        updated_df = notes_df[~existing_mask].copy() if (not notes_df.empty and existing_mask.any()) else notes_df.copy()
        updated_df = pd.concat([updated_df, pd.DataFrame([new_entry])], ignore_index=True)
        updated_df["symbol"] = updated_df["symbol"].astype(str).str.upper().str.strip()
        updated_df["year"] = pd.to_numeric(updated_df["year"], errors="coerce").astype("Int64")
        updated_df.to_csv(DEFAULT_NOTES_CSV, index=False, encoding="utf-8-sig")
        load_all_evaluations.clear()
        load_single_company.clear()
        st.success(f"Đã lưu Thuyết minh Layer 2 cho {selected_symbol} ({target_yr})! Đang tính lại toàn bộ hệ thống...")
        st.rerun()

    st.divider()
    with st.expander("📋 Xem & chỉnh sửa toàn bộ bảng data/layer2_notes.csv (tất cả doanh nghiệp)", expanded=False):
        edited_notes = st.data_editor(
            notes_df,
            num_rows="dynamic",
            width="stretch",
            column_config={
                "symbol": st.column_config.TextColumn("Mã CP", help="Nhập mã viết hoa, VD: NVL, HBC, VHM, DXG...", required=True),
                "year": st.column_config.NumberColumn("Năm", min_value=2019, max_value=2030, step=1, format="%d", required=True),
                "bonds_due_12m_bn": st.column_config.NumberColumn("Trái phiếu đáo hạn 12T (Tỷ)", format="%.1f"),
                "related_party_recv_bn": st.column_config.NumberColumn("Phải thu bên LQ / BCC (Tỷ)", format="%.1f"),
                "capitalized_interest_bn": st.column_config.NumberColumn("Lãi vay vốn hóa (Tỷ)", format="%.1f"),
                "restricted_cash_bn": st.column_config.NumberColumn("Tiền bị phong tỏa / ký quỹ (Tỷ)", format="%.1f"),
                "stalled_inventory_bn": st.column_config.NumberColumn("Tồn kho vướng pháp lý (Tỷ)", format="%.1f"),
                "verified_bcc_profit_bn": st.column_config.NumberColumn("LN BCC xác minh (Tỷ)", format="%.1f"),
                "audit_qualification": st.column_config.SelectboxColumn(
                    "Ý kiến kiểm toán",
                    options=[
                        "Chấp nhận toàn phần",
                        "Nhấn mạnh - Hoạt động liên tục",
                        "Ngoại trừ",
                        "Trái ngược",
                        "Từ chối",
                    ],
                ),
                "analyst_note": st.column_config.TextColumn("Ghi chú analyst"),
            },
        )
        if st.button("💾 Lưu toàn bộ bảng & Tính lại điểm"):
            clean_df = edited_notes.dropna(subset=["symbol", "year"]).copy()
            clean_df["symbol"] = clean_df["symbol"].astype(str).str.upper().str.strip()
            clean_df["year"] = clean_df["year"].astype(int)
            clean_df.to_csv(DEFAULT_NOTES_CSV, index=False, encoding="utf-8-sig")
            load_all_evaluations.clear()
            load_single_company.clear()
            st.success("Đã lưu toàn bộ bảng Layer 2! Đang tính lại...")
            st.rerun()
