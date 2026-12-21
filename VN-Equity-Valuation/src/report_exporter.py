"""
Xuất báo cáo định giá cổ phiếu cho VN-Equity-Valuation:
  - Excel Valuation Model (.xlsx): chứa công thức Excel sống liên kết giữa các sheet.
  - Investment Memo PDF (.pdf): Phiếu định giá A4 hỗ trợ tiếng Việt có dấu.
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.config import SECTOR_BOT_INFRA, SECTOR_LABELS, SECTOR_REAL_ESTATE
from src.sync_api_data import load_market_live_cache

_FONT_REG = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONT_READY = False


def _register_vn_fonts() -> tuple[str, str]:
    global _FONT_READY, _FONT_REG, _FONT_BOLD
    if _FONT_READY:
        return _FONT_REG, _FONT_BOLD
    for r_n, r_p, b_n, b_p in [
        ("ArialVN", "C:/Windows/Fonts/arial.ttf", "ArialVNBold", "C:/Windows/Fonts/arialbd.ttf"),
        ("TahomaVN", "C:/Windows/Fonts/tahoma.ttf", "TahomaVNBold", "C:/Windows/Fonts/tahomabd.ttf"),
        ("DejaVuVN", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuVNBold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("LiberationVN", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "LiberationVNBold", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]:
        if Path(r_p).exists() and Path(b_p).exists():
            try:
                pdfmetrics.registerFont(TTFont(r_n, r_p))
                pdfmetrics.registerFont(TTFont(b_n, b_p))
                _FONT_REG, _FONT_BOLD, _FONT_READY = r_n, b_n, True
                return _FONT_REG, _FONT_BOLD
            except Exception:
                continue
    _FONT_READY = True
    return _FONT_REG, _FONT_BOLD


def _style_ws(ws, pct_cells: set[tuple[int, int]] | None = None) -> None:
    hdr_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    hdr_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Arial", size=10, color="1F2937")
    formula_font = Font(name="Arial", size=10, bold=True, color="0F4C81")
    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    pct_cells = pct_cells or set()

    for c in range(1, ws.max_column + 1):
        cell = ws.cell(1, c)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 25

    for r in range(2, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            cell = ws.cell(r, c)
            cell.border = border
            val = cell.value
            is_f = isinstance(val, str) and val.startswith("=")
            cell.font = formula_font if is_f else body_font
            if is_f or (isinstance(val, (int, float)) and not isinstance(val, bool)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if (r, c) in pct_cells:
                    cell.number_format = "0.0%"
                else:
                    cell.number_format = "#,##0.0" if (isinstance(val, (int, float)) and abs(val) >= 100) else "#,##0.00"
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    for c in range(1, ws.max_column + 1):
        max_l = max((14 if str(ws.cell(r, c).value or "").startswith("=") else len(str(ws.cell(r, c).value or "")) for r in range(1, ws.max_row + 1)), default=10)
        ws.column_dimensions[get_column_letter(c)].width = min(max(max_l + 4, 14), 48)
    ws.freeze_panes = "A2"


def export_valuation_excel(
    symbol: str,
    contract: dict[str, Any],
    val_res: dict[str, Any],
    df_assumptions: pd.DataFrame,
    df_projects: pd.DataFrame,
) -> bytes:
    """Xuất Excel Valuation Model công thức sống (3 sheets)."""
    wb = Workbook()
    sector = contract["sector"]
    fg = contract["forensic_gate"]
    p = val_res["locked_params"]
    w = val_res["wacc_info"]

    # --- Sheet 1: Valuation_Summary (WACC & Output công thức sống) ---
    ws1 = wb.active
    ws1.title = "Valuation_Summary"
    ws1.append(["Hạng mục định giá", "Giá trị", "Đơn vị / Ghi chú"])
    pct_s1: set[tuple[int, int]] = set()

    rows_s1 = [
        ("Mã cổ phiếu / Doanh nghiệp", f"{symbol} — {contract['company_name']}", SECTOR_LABELS.get(sector, sector)),
        ("Điểm Forensic Gate (Pre-Valuation)", fg["forensic_score"], f"{fg['risk_level']} (Distressed={fg['distressed_flag']})"),
        ("Phần bù rủi ro Forensic (cộng Ke)", p.get("forensic_risk_premium_bps", 0.0) / 10000.0, "Tỷ lệ (%)"),
        ("Lãi suất phi rủi ro (Rf)", p["rf_rate"], "TPCP 10Y VN"),
        ("Phần bù rủi ro vốn cổ phần (ERP)", p["erp"], "Thị trường VN"),
        ("Hệ số Beta", p["beta"], "x"),
        ("Chi phí vốn CSH điều chỉnh (Ke_adj)", "=B5+B7*B6+B4", "Rf + Beta*ERP + Forensic Premium"),
        ("Chi phí nợ sau thuế (Kd_after_tax)", f"={p['cost_of_debt_pretax']}*(1-{p['tax_rate']})", "Kd * (1 - Tax)"),
        ("Tỷ trọng vốn chủ (We)", w["weight_equity"], "Vốn hóa / (Vốn hóa + Nợ vay)"),
        ("Tỷ trọng nợ vay (Wd)", "=1-B10", "Nợ vay / (Vốn hóa + Nợ vay)"),
        ("WACC điều chỉnh Forensic", "=B10*B8+B11*B9", "Chiết khấu dòng tiền"),
        ("Giá cổ phiếu hiện tại", p["current_price_vnd"], "VND/CP (API_LIVE)"),
        ("Số cổ phiếu lưu hành", p["shares_outstanding_mn"], "Triệu CP (API_LIVE)"),
        ("GIÁ MỤC TIÊU (FAIR VALUE)", "=Model_Detail!B2", "VND/CP (Liên kết Model_Detail)"),
        ("Biên an toàn yêu cầu (Margin of Safety)", p.get("required_margin_of_safety_pct", 0.15), fg.get("investment_stance", "")),
        ("GIÁ MUA TỐI ĐA (Sau Biên an toàn)", "=B15*(1-B16)", "VND/CP — Điểm mua an toàn"),
        ("Tiềm năng tăng / giảm (Upside)", "=IFERROR(B15/B13-1, 0)", "% so với giá hiện tại"),
    ]
    for idx, row in enumerate(rows_s1, start=2):
        ws1.append(list(row))
        if idx in (4, 5, 6, 8, 9, 10, 11, 12, 16, 18):
            pct_s1.add((idx, 2))
    _style_ws(ws1, pct_cells=pct_s1)

    # --- Sheet 2: Model_Detail (Công thức sống theo đặc thù ngành) ---
    ws2 = wb.create_sheet(title="Model_Detail")
    pct_s2: set[tuple[int, int]] = set()
    if sector == SECTOR_REAL_ESTATE:
        ws2.append(["Chỉ tiêu RNAV trên nền Parent Equity (trừ NCI Mã 429)", "Giá trị", "Đơn vị"])
        ws2.append(["GIÁ MỤC TIÊU / CỔ PHIẾU (VND)", "=IFERROR(B12*1000/Valuation_Summary!B14,0)", "VND/CP"])
        ws2.append(["Tổng VCSH (Mã 400)", val_res["equity_bn"], "Tỷ VND"])
        ws2.append(["Trừ: Lợi ích cổ đông không kiểm soát (NCI — Mã 429)", val_res["nci_bn"], "Tỷ VND"])
        ws2.append(["VCSH Cổ đông Công ty mẹ (Parent Equity)", "=MAX(0,B3-B4)", "Tỷ VND"])
        project_count = len(val_res["projects_df"])
        first_row = 16
        last_row = first_row + project_count - 1
        ws2.append(["(+) Tổng thặng dư đánh giá lại dự án DCF (đã cộng Ứng trước)", f"=SUM(M{first_row}:M{last_row})" if project_count else "=0", "Tỷ VND"])
        ws2.append(["(-) Haircut Tồn kho còn lại (INVENTORY_154)", f"={val_res['remaining_inv_bn']}*{p['inventory_haircut_pct']}", "Tỷ VND"])
        ws2.append(["(-) Haircut Phải thu vượt ngưỡng / BCC còn lại", f"={val_res['risky_recv_rem_bn']}*{p.get('receivables_haircut_pct', 0.05)}", "Tỷ VND"])
        ws2.append(["RNAV Trước G&A Công ty mẹ", "=MAX(0,B5+B6-B7-B8)", "Tỷ VND"])
        ws2.append(["(-) Chi phí quản lý công ty mẹ (Corporate G&A)", f"=B9*{p.get('corp_overhead_pct', 0.03)}", "Tỷ VND"])
        ws2.append(["Chiết khấu RNAV thị trường", p["nav_discount_pct"], "%"])
        ws2.append(["RNAV sau G&A & Chiết khấu thị trường", "=MAX(0,MAX(0,B9-B10)*(1-B11))", "Tỷ VND"])
        pct_s2.add((11, 2))
        ws2.append([])
        ws2.append([
            "Tên dự án",
            "Kênh VAS",
            "Giá vốn 100% (Tỷ)",
            "Giá vốn Công ty mẹ (Tỷ)",
            "SH (%)",
            "NSA (m2)",
            "ASP (Tr/m2)",
            "Net ASP",
            "Rem. Inflow",
            "Legal Disc.",
            "NPV 100% (Tỷ)",
            "Ứng trước Công ty mẹ (Tỷ)",
            "Thặng dư RNAV (Tỷ)",
        ])
        r_idx = first_row
        for _, pr in val_res["projects_df"].iterrows():
            ws2.append([
                pr["Project_Name"],
                pr["Accounting_Channel"],
                pr["Book_Cost_Bn"],
                pr["Book_Cost_Parent_Bn"],
                pr["Ownership_Pct"],
                pr["NSA_Sqm"],
                pr["ASP_Mn"],
                pr["Net_ASP_Factor"],
                pr["Remaining_Inflow_Pct"],
                pr["Legal_Discount_Pct"],
                pr["NPV_100pct_Bn"],
                pr["Customer_Advances_Parent_Bn"],
                f"=K{r_idx}*E{r_idx}*(1-J{r_idx})-D{r_idx}+L{r_idx}",
            ])
            for c_p in (5, 8, 9, 10):
                pct_s2.add((r_idx, c_p))
            r_idx += 1
    elif sector == SECTOR_BOT_INFRA:
        ws2.append(["Chỉ tiêu Định giá Hạ tầng & BOT thu phí (SOTP)", "Giá trị", "Đơn vị / Công thức"])
        ws2.append(["GIÁ MỤC TIÊU BLENDED BOT (VND/CP)", "=0.6*B9+0.4*B12", "60% BOT Toll DCF (SOTP) + 40% EV/EBITDA"])
        ws2.append(["Doanh thu thu phí BOT chuẩn hóa / năm", val_res["annual_toll_rev_bn"], "Tỷ VND"])
        ws2.append(["EBITDA mảng thu phí BOT", val_res["toll_ebitda_bn"], "Tỷ VND"])
        ws2.append(["Thời hạn thu phí bình quân còn lại", val_res["remaining_concession_yrs"], "Năm"])
        ws2.append(["PV Dòng tiền trạm thu phí BOT (DCF)", val_res["pv_bot_concessions_bn"], "Tỷ VND"])
        ws2.append(["Giá trị tài sản / mảng ngoài BOT", val_res["other_assets_net_bn"], "Tỷ VND"])
        ws2.append(["Nợ vay ròng + NCI (Mã 429)", val_res["net_debt_bn"] + val_res["nci_bn"], "Tỷ VND"])
        ws2.append(["Giá mục tiêu — BOT SOTP DCF (60%)", "=MAX(0,B6+B7-B8)*1000/Valuation_Summary!B14", "VND/CP"])
        ws2.append(["EV theo EV/EBITDA Hạ tầng", f"=B4*{p['target_ev_ebitda']}+B7*0.5", "Tỷ VND"])
        ws2.append(["Nợ vay ròng + NCI (Mã 429)", "=B8", "Tỷ VND"])
        ws2.append(["Giá mục tiêu — EV/EBITDA Hạ tầng (40%)", "=MAX(0,B10-B11)*1000/Valuation_Summary!B14", "VND/CP"])
        bot_first = 15
        bot_last = bot_first + len(val_res["bot_schedule_df"]) - 1
        ws2.cell(row=6, column=2, value=f"=SUM(I{bot_first}:I{bot_last})" if bot_last >= bot_first else "=0")
        ws2.append([])
        ws2.append(["Năm", "DT thu phí (Tỷ)", "EBITDA (Tỷ)", "Khấu hao (Tỷ)", "Thuế TNDN (Tỷ)", "Duy tu (Tỷ)", "Đại tu định kỳ (Tỷ)", "FCF (Tỷ)", "PV FCF (Tỷ)"])
        for offset, (_, bot_row) in enumerate(val_res["bot_schedule_df"].iterrows()):
            r = bot_first + offset
            ws2.append([int(bot_row["Year"]), f"=$B$3*(1+{p['toll_traffic_growth']})^A{r}", f"=B{r}*{p['toll_ebitda_margin']}", f"=C{r}*{p.get('toll_dep_to_ebitda',0.35)}", f"=MAX(0,C{r}-D{r})*{p['tax_rate']}", f"=B{r}*{p.get('toll_maint_capex_pct',0.05)}", f"=IF(AND({p.get('major_overhaul_pct',0.08)}>0,MOD(A{r},{max(1,int(round(p.get('major_overhaul_cycle_yrs',5.0))))})=0),B{r}*{p.get('major_overhaul_pct',0.08)},0)", f"=C{r}-E{r}-F{r}-G{r}", f"=H{r}/(1+Valuation_Summary!B12)^A{r}"])
    else:
        ws2.append(["Chỉ tiêu Blended Valuation (Xây dựng)", "Giá trị", "Đơn vị / Công thức"])
        ws2.append(["GIÁ MỤC TIÊU BLENDED (VND/CP)", "=0.4*B11+0.3*B18+0.3*B22", "40% FCFF 3Y + 30% Adj P/B + 30% EV/EBITDA"])
        ws2.append(["Backlog FDI & Hạ tầng công", p["backlog_fdi_infra_bn"], "Tỷ VND"])
        ws2.append(["Backlog BĐS dân dụng", p["backlog_residential_bn"], "Tỷ VND"])
        ws2.append(["Tổng Backlog chuyển tiếp", "=B3+B4", "Tỷ VND"])
        ws2.append(["Doanh thu chuẩn hóa năm 1", p["normalized_rev_bn"], "Tỷ VND"])
        ws2.append(["Biên EBITDA gia quyền 2 nhóm Backlog", f"=IFERROR((B3*{p['ebitda_margin_fdi_infra']}+B4*{p['ebitda_margin_residential']})/B5,0.04)", "%"])
        ws2.append(["EBITDA chuẩn hóa năm 1", "=B6*B7", "Tỷ VND"])
        ws2.append(["ΔNWC năm 1 theo (DSO - DPO)", "=H25", "Tỷ VND"])
        ws2.append(["FCFF năm 1 (sau D&A, Thuế, CapEx, ΔNWC)", "=I25", "Tỷ VND"])
        ws2.append(["Giá mục tiêu — FCFF 3 năm + TV (40%)", f"=MAX(0,B30-({p['total_debt_bn']}-{p['cash_bn']})-{val_res['nci_bn']})*1000/Valuation_Summary!B14", "VND/CP"])
        ws2.append(["Tổng VCSH (Mã 400)", val_res["equity_bn"], "Tỷ VND"])
        ws2.append(["Trừ: Lợi ích cổ đông không kiểm soát (NCI — Mã 429)", val_res["nci_bn"], "Tỷ VND"])
        ws2.append(["VCSH Cổ đông Công ty mẹ (Parent Equity)", "=MAX(0,B12-B13)", "Tỷ VND"])
        ws2.append(["Phải thu vượt ngưỡng (>0.9x Parent Equity)", f"=MAX(0,{p.get('trade_and_poc_recv_bn',0.0)}-0.9*B14)", "Tỷ VND"])
        ws2.append(["Phần vượt ngưỡng CHƯA trích dự phòng Mã 137", f"=MAX(0,B15-{p.get('bad_debt_provision_bn',0.0)})", "Tỷ VND"])
        ws2.append(["VCSH Công ty mẹ điều chỉnh (Adjusted BV)", f"=MAX(0,B14-B16*{p['receivables_haircut_pct']})", "Tỷ VND"])
        ws2.append(["Giá mục tiêu — Adjusted P/B (30%)", f"=B17*{p['target_pb_multiple']}*1000/Valuation_Summary!B14", "VND/CP"])
        ws2.append(["EV theo EV/EBITDA mục tiêu", f"=B8*{p['target_ev_ebitda']}", "Tỷ VND"])
        ws2.append(["Nợ vay ròng", f"={p['total_debt_bn']}-{p['cash_bn']}", "Tỷ VND"])
        ws2.append(["Trừ: Lợi ích cổ đông không kiểm soát (NCI — Mã 429)", val_res["nci_bn"], "Tỷ VND"])
        ws2.append(["Giá mục tiêu — EV/EBITDA (30%)", "=MAX(0,B19-B20-B21)*1000/Valuation_Summary!B14", "VND/CP"])
        ws2.append([])
        ws2.append(["Năm", "Doanh thu (Tỷ)", "EBITDA (Tỷ)", "Khấu hao (Tỷ)", "EBIT (Tỷ)", "Thuế TNDN (Tỷ)", "CapEx (Tỷ)", "ΔNWC (Tỷ)", "FCFF (Tỷ)", "PV FCFF (Tỷ)"])
        margin_formula = f"=IFERROR((B3*{p['ebitda_margin_fdi_infra']}+B4*{p['ebitda_margin_residential']})/B5,0.5*({p['ebitda_margin_fdi_infra']}+{p['ebitda_margin_residential']}))"
        ws2.append([1, "=B6", f"=B25*({margin_formula[1:]})", f"=B25*{max(0.0,p.get('depreciation_to_rev',0.012))}", "=C25-D25", f"=MAX(0,E25)*{p['tax_rate']}", f"=B25*{p['capex_to_rev']}", f"=IF(1+{p.get('nwc_rev_growth',0.05)}>0.1,(B25-B25/(1+{p.get('nwc_rev_growth',0.05)}))*({p['dso_days_norm']}-{p['dpo_days_norm']})/365,0)", "=C25-F25-G25-H25", "=I25/(1+Valuation_Summary!B12)^A25"])
        ws2.append([2, f"=B25*(1+0.5*({p.get('nwc_rev_growth',0.05)}+{p['terminal_growth']}))", f"=B26*({margin_formula[1:]})", f"=B26*{max(0.0,p.get('depreciation_to_rev',0.012))}", "=C26-D26", f"=MAX(0,E26)*{p['tax_rate']}", f"=B26*{p['capex_to_rev']}", f"=(B26-B25)*({p['dso_days_norm']}-{p['dpo_days_norm']})/365", "=C26-F26-G26-H26", "=I26/(1+Valuation_Summary!B12)^A26"])
        ws2.append([3, f"=B26*(1+{p['terminal_growth']})", f"=B27*({margin_formula[1:]})", f"=B27*{max(0.0,p.get('depreciation_to_rev',0.012))}", "=C27-D27", f"=MAX(0,E27)*{p['tax_rate']}", f"=B27*{p['capex_to_rev']}", f"=(B27-B26)*({p['dso_days_norm']}-{p['dpo_days_norm']})/365", "=C27-F27-G27-H27", "=I27/(1+Valuation_Summary!B12)^A27"])
        ws2.append(["Terminal Value (Năm 3)", "=MAX(0,I27*(1+"+str(p['terminal_growth'])+")/MAX(Valuation_Summary!B12-"+str(p['terminal_growth'])+",0.025))", "PV Terminal Value", "=B28/(1+Valuation_Summary!B12)^3"])
        ws2.append(["Tổng PV FCFF 3 năm", "=SUM(J25:J27)", "PV Terminal Value", "=D28"])
        ws2.append(["Tổng EV theo FCFF 3Y + TV", "=MAX(0,B29+D28)", "", ""])
        pct_s2.add((7, 2))
    _style_ws(ws2, pct_cells=pct_s2)

    # --- Sheet 3: Locked_Assumptions (Audit Trail) ---
    ws3 = wb.create_sheet(title="Locked_Assumptions")
    ws3.append(list(df_assumptions.columns))
    for _, r in df_assumptions.iterrows():
        ws3.append([None if (isinstance(v, float) and pd.isna(v)) else v for v in r.tolist()])
    _style_ws(ws3)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_valuation_pdf(symbol: str, contract: dict[str, Any], val_res: dict[str, Any]) -> bytes:
    """Xuất Investment Memo / Valuation Tear Sheet chuẩn A4 PDF."""
    font_reg, font_bold = _register_vn_fonts()
    sector = contract["sector"]
    fg = contract["forensic_gate"]
    w = val_res["wacc_info"]

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm, bottomMargin=13 * mm)
    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("TVN", parent=styles["Title"], fontName=font_bold, fontSize=14.5, leading=18, textColor=colors.HexColor("#1B365D"), spaceAfter=3)
    s_sub = ParagraphStyle("SVN", parent=styles["Normal"], fontName=font_reg, fontSize=8.5, leading=12, textColor=colors.HexColor("#4B5563"), spaceAfter=6)
    s_h2 = ParagraphStyle("H2VN", parent=styles["Heading2"], fontName=font_bold, fontSize=10.5, leading=13.5, textColor=colors.HexColor("#1B365D"), spaceBefore=7, spaceAfter=4)
    s_body = ParagraphStyle("BVN", parent=styles["Normal"], fontName=font_reg, fontSize=8.3, leading=11.5, textColor=colors.HexColor("#1F2937"))

    upside = val_res["upside_pct"] * 100.0
    up_bg = colors.HexColor("#DCFCE7") if upside >= 10 else (colors.HexColor("#FEF3C7") if upside >= -10 else colors.HexColor("#FEE2E2"))
    up_fg = colors.HexColor("#166534") if upside >= 10 else (colors.HexColor("#92400E") if upside >= -10 else colors.HexColor("#991B1B"))

    story = [
        Paragraph(f"INVESTMENT MEMO & ĐỊNH GIÁ CỔ PHIẾU — {symbol}", s_title),
        Paragraph(
            f"<b>Doanh nghiệp:</b> {contract['company_name']} &nbsp;|&nbsp; "
            f"<b>Ngành:</b> {SECTOR_LABELS.get(sector, sector)} &nbsp;|&nbsp; "
            f"<b>Ngày xuất:</b> {datetime.now().strftime('%d/%m/%Y %H:%M')}<br/>"
            f"<b>Phương pháp:</b> {val_res['method']}",
            s_sub,
        ),
        Paragraph("1. Tóm tắt Định giá & Cổng lọc Rủi ro (Pre-Valuation Gate)", s_h2),
    ]

    kpi = Table(
        [
            ["Giá thị trường", "Giá mục tiêu", "Upside / Downside", "WACC điều chỉnh", "Forensic Gate"],
            [
                f"{val_res['current_price_vnd']:,.0f} đ",
                f"{val_res['fair_value_vnd']:,.0f} đ",
                f"{upside:+.1f}%",
                f"{val_res['wacc_used']*100:.2f}%",
                f"{fg['forensic_score']:.1f} ({fg['risk_level']})",
            ],
        ],
        colWidths=[34 * mm, 36 * mm, 36 * mm, 34 * mm, 40 * mm],
    )
    kpi.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font_bold),
                ("FONTNAME", (0, 1), (-1, 1), font_bold),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (2, 1), (2, 1), up_bg),
                ("TEXTCOLOR", (2, 1), (2, 1), up_fg),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(kpi)
    story.append(Spacer(1, 3 * mm))
    story.append(
        Paragraph(
            f"<b>Cổng lọc Forensic:</b> Phần bù quản trị = <b>+{fg['forensic_risk_premium_bps']} bps</b> (trần 150 bps) | "
            f"Biên an toàn yêu cầu = <b>{val_res.get('required_mos_pct', 0.15)*100:.0f}%</b> → "
            f"<b>Giá mua tối đa = {val_res.get('buy_below_vnd', 0):,.0f} đ/CP</b> | "
            f"Khấu trừ Tồn kho ngoài DCF = <b>{fg['asset_haircuts']['inventory_haircut_pct']*100:.0f}%</b> | "
            f"Khấu trừ Phải thu vượt ngưỡng = <b>{fg['asset_haircuts']['receivables_haircut_pct']*100:.0f}%</b>.",
            s_body,
        )
    )

    story.append(Paragraph("2. Chi tiết Mô hình Định giá theo đặc thù ngành", s_h2))
    if sector == SECTOR_REAL_ESTATE:
        p_rows = [["Dự án trọng điểm", "SH", "NSA (m2)", "ASP (Tr/m2)", "NPV (Tỷ)", "Bàn giao"]]
        for _, pr in val_res["projects_df"].iterrows():
            p_rows.append([
                Paragraph(str(pr["Project_Name"]), s_body),
                f"{pr['Ownership_Pct']*100:.0f}%",
                f"{pr['NSA_Sqm']:,.0f}",
                f"{pr['ASP_Mn']:,.1f}",
                f"{pr['Project_NPV_Bn']:,.1f}",
                str(pr["Delivery"]),
            ])
        p_tbl = Table(p_rows, colWidths=[68 * mm, 16 * mm, 24 * mm, 24 * mm, 24 * mm, 24 * mm])
        p_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), font_bold),
                    ("FONTNAME", (0, 1), (-1, -1), font_reg),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.0),
                    ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ]
            )
        )
        story.append(p_tbl)
    elif sector == SECTOR_BOT_INFRA:
        b_rows = [
            ["Phương pháp thành phần (Hạ tầng BOT)", "Trọng số", "Giá trị hợp lý (VND/CP)", "Ghi chú cốt lõi"],
            ["SOTP + BOT Toll-Road DCF", "60%", f"{val_res['price_sotp_vnd']:,.0f}", f"PV BOT={val_res['pv_bot_concessions_bn']:,.0f} tỷ ({val_res['remaining_concession_yrs']} năm) + Ngoài BOT={val_res['other_assets_net_bn']:,.0f} tỷ"],
            ["EV / EBITDA Hạ tầng", "40%", f"{val_res['price_ev_ebitda_vnd']:,.0f}", f"EBITDA BOT={val_res['toll_ebitda_bn']:,.0f} tỷ | Nợ ròng={val_res['net_debt_bn']:,.0f} tỷ"],
            ["GIÁ MỤC TIÊU BLENDED BOT", "100%", f"{val_res['fair_value_vnd']:,.0f}", f"Upside/Downside: {upside:+.1f}%"],
        ]
        b_tbl = Table(b_rows, colWidths=[48 * mm, 18 * mm, 36 * mm, 78 * mm])
        b_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), font_bold),
                    ("FONTNAME", (0, 1), (-1, -2), font_reg),
                    ("FONTNAME", (0, -1), (-1, -1), font_bold),
                    ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F3F4F6")),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                    ("ALIGN", (1, 0), (2, -1), "CENTER"),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(b_tbl)
    else:
        c_rows = [
            ["Phương pháp thành phần", "Trọng số", "Giá trị hợp lý (VND/CP)", "Ghi chú cốt lõi"],
            ["Normalized FCFF", "40%", f"{val_res['price_fcff_vnd']:,.0f}", f"EBITDA={val_res['ebitda_norm_bn']:,.0f} tỷ | Backlog={val_res['backlog_bn']:,.0f} tỷ ({val_res['backlog_coverage_yrs']:.2f}x)"],
            ["Adjusted P/B (sau Haircut)", "30%", f"{val_res['price_pb_vnd']:,.0f}", f"VCSH điều chỉnh = {val_res['adj_equity_bn']:,.0f} tỷ"],
            ["EV / EBITDA", "30%", f"{val_res['price_ev_ebitda_vnd']:,.0f}", f"Nợ vay ròng = {val_res['net_debt_bn']:,.0f} tỷ"],
            ["GIÁ MỤC TIÊU BLENDED", "100%", f"{val_res['fair_value_vnd']:,.0f}", f"Upside/Downside: {upside:+.1f}%"],
        ]
        c_tbl = Table(c_rows, colWidths=[46 * mm, 18 * mm, 36 * mm, 80 * mm])
        c_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), font_bold),
                    ("FONTNAME", (0, 1), (-1, -2), font_reg),
                    ("FONTNAME", (0, -1), (-1, -1), font_bold),
                    ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F3F4F6")),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                    ("ALIGN", (1, 0), (2, -1), "CENTER"),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(c_tbl)

    if val_res.get("sensitivity") is not None:
        story.append(Paragraph("3. Ma trận độ nhạy Giá mục tiêu (VND/CP)", s_h2))
        sens: pd.DataFrame = val_res["sensitivity"]
        s_rows = [["WACC \\ Biến nhạy"] + list(sens.columns)]
        for idx_lbl, r in sens.iterrows():
            s_rows.append([str(idx_lbl)] + [f"{float(v):,.0f}" for v in r.tolist()])
        s_tbl = Table(s_rows, colWidths=[35 * mm] + [29 * mm] * len(sens.columns))
        s_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), font_bold),
                    ("FONTNAME", (0, 1), (-1, -1), font_reg),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.0),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ]
            )
        )
        story.append(s_tbl)

    doc.build(story)
    return buf.getvalue()


def _df_to_md_table(df: pd.DataFrame) -> str:
    """Chuyển DataFrame sang bảng Markdown sạch (không cần phụ thuộc tabulate)."""
    if df is None or df.empty:
        return "_Không có dữ liệu._"
    cols = [str(c) for c in df.columns]
    lines = [
        "| " + " | ".join(cols) + " |",
        "| " + " | ".join(["---"] * len(cols)) + " |",
    ]
    for _, r in df.iterrows():
        cells = []
        for v in r.tolist():
            if v is None or (isinstance(v, float) and pd.isna(v)):
                cells.append("—")
            elif isinstance(v, float):
                cells.append(f"{v:,.4f}" if abs(v) < 10 else f"{v:,.1f}")
            else:
                cells.append(str(v).replace("\n", " ").replace("|", "/"))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def export_ai_audit_markdown(
    symbol: str,
    contract: dict[str, Any],
    val_res: dict[str, Any],
    df_assumptions: pd.DataFrame,
    df_projects: pd.DataFrame,
) -> bytes:
    """
    Xuất 1 file Markdown duy nhất (AI_Audit_Pack_<SYMBOL>.md) gom trọn dữ liệu của cả 2 dự án
    (VAS-Forensic-Risk + VN-Equity-Valuation) để bất kỳ AI nào (ChatGPT, Claude, Gemini...)
    đọc và phản biện chéo chính xác 100%.
    """
    sector = contract["sector"]
    fg = contract["forensic_gate"]
    acc = contract["dynamic_accounting"]
    q_lbl = acc.get("latest_quarter_label", "N/A")
    fy_lbl = f"FY{contract['fiscal_year']}"

    mkt_live = load_market_live_cache(symbol)
    ca_warn = bool(mkt_live.get("corporate_action_warning", False))
    ca_note = str(mkt_live.get("corporate_action_note", "") or "")

    locked_prem = val_res.get("locked_params", {}).get("forensic_risk_premium_bps") if val_res.get("ready") else None
    bridge_prem = fg["forensic_risk_premium_bps"]
    if locked_prem is not None and abs(float(locked_prem) - float(bridge_prem)) > 1e-3:
        prem_note = f"**Đang khóa trong Engine: `+{locked_prem:.0f} bps`** | Đề xuất mới từ Gate: `+{bridge_prem} bps` (`UPDATE_AVAILABLE` — chờ duyệt khóa ở Tab 2)"
    else:
        prem_note = f"`+{bridge_prem} bps` *(Base theo điểm + 50 bps/MEDIUM + 150 bps/HIGH)*"

    lines: list[str] = [
        f"# AI AUDIT PACK — {symbol} ({contract['company_name']})",
        "",
    ]
    if ca_warn:
        lines.extend([f"> ⚠️ **{ca_note}**", ""])
    if mkt_live.get("stale_market_data"):
        lines.extend([f"> ⚠️ **{mkt_live.get('stale_warning_note', 'Dữ liệu thị trường đã cũ.')}**", ""])
    lines.append(
        f"- Corporate Action Guard 3 chân: API={mkt_live.get('shares_outstanding_mn')}M | implied={mkt_live.get('implied_shares_mn')}M | VAS 411/10={mkt_live.get('statutory_shares_mn')}M | warning={mkt_live.get('corporate_action_warning', False)} | block_auto_approve={mkt_live.get('block_auto_approve_shares', False)} | severe={mkt_live.get('corporate_action_severe', False)}"
    )
    for mw in val_res.get("model_warnings", []):
        lines.extend([f"> ⚠️ **{mw}**", ""])
    stat_sh = mkt_live.get("statutory_shares_mn")
    api_sh = mkt_live.get("shares_outstanding_mn")
    sh_diff = mkt_live.get("share_mismatch_pct", 0.0) * 100.0
    sh_ov = "ĐÃ OVERRIDE BẰNG MÃ 411/10" if mkt_live.get("shares_overridden") else "Giữ số API"
    lines.extend([
        f"- **Ngày xuất:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- **Ngành:** {SECTOR_LABELS.get(sector, sector)} (`{sector}`)",
        f"- **Hệ thống nguồn:** `{contract['source_system']}` → `VN-Equity-Valuation v1.5`",
        f"- **Kỳ dữ liệu:** {fy_lbl} (BCTC năm) & {q_lbl} (CĐKT quý mới nhất) | **Đơn vị tài chính:** Tỷ VND",
        f"- **Corporate Action Guard (VAS Mã 411):** API Shares = `{api_sh}`M vs Vốn điều lệ VAS Mã 411/10 = `{stat_sh}`M (Lệch: `{sh_diff:.2f}%` | Trạng thái: `{sh_ov}` | CP quỹ Mã 415: `{mkt_live.get('treasury_shares_cost_bn', 0.0)}` tỷ)",
        "",
        "---",
        "## 1. Pre-Valuation Gate (Từ VAS-Forensic-Risk)",
        "",
        f"- **Điểm Forensic:** `{fg['forensic_score']}/100` (Điểm gốc Layer 1: `{fg['raw_score']}`)",
        f"- **Xếp loại rủi ro:** **{fg['risk_level']}** (`distressed_flag = {fg['distressed_flag']}`)",
        f"- **Khuyến nghị cổng lọc:** {fg.get('investment_stance', '')}",
        f"- **Cờ cảnh báo:** `{fg['high_flags']} HIGH` / `{fg['medium_flags']} MEDIUM`",
        f"- **Forensic Risk Premium (cộng vào Ke/WACC):** {prem_note}",
        f"- **Biên an toàn yêu cầu (Margin of Safety):** `{fg.get('required_margin_of_safety_pct', 0.15)*100:.0f}%`",
        f"- **Asset Haircuts:** Tồn kho ngoài DCF = `{fg['asset_haircuts']['inventory_haircut_pct']*100:.0f}%` | Phải thu vượt ngưỡng = `{fg['asset_haircuts']['receivables_haircut_pct']*100:.0f}%`",
        "",
        "### Danh sách Red Flags",
    ])
    if fg.get("red_flags_summary"):
        for rf in fg["red_flags_summary"]:
            lines.append(f"- {rf}")
    else:
        lines.append("- Không ghi nhận Red Flag trọng yếu.")

    # Mục 2: BCTC & Biến động Q3/2026 vs FY2025
    lines.extend(["", "---", f"## 2. Dữ liệu Kế toán & Biến động ({q_lbl} vs {fy_lbl})", ""])
    comp_rows = []
    for lbl, fy_k, q_k in [
        ("Hàng tồn kho dự án", "project_inventory_bn", "quarter_project_inventory_bn"),
        ("Người mua trả tiền trước", "customer_advances_bn", "quarter_customer_advances_bn"),
        ("Phải thu KH & Tiến độ HĐXD", "trade_and_poc_recv_bn", "quarter_trade_and_poc_recv_bn"),
        ("Vốn chủ sở hữu", "equity_bn", "quarter_equity_bn"),
        ("Tiền mặt lõi / khả dụng", "effective_cash_bn", "quarter_cash_core_bn"),
        ("Tổng nợ vay", "total_debt_bn", "quarter_total_debt_bn"),
    ]:
        fy_v = float(acc.get(fy_k, 0.0) or 0.0)
        q_v = float(acc.get(q_k, fy_v) or 0.0)
        ytd = f"{((q_v / fy_v) - 1.0)*100:+.1f}%" if abs(fy_v) > 1e-6 else "N/A"
        comp_rows.append({
            "Chỉ tiêu (Tỷ VND)": lbl,
            fy_lbl: round(fy_v, 1),
            q_lbl: round(q_v, 1),
            "Chênh lệch": round(q_v - fy_v, 1),
            "% YTD": ytd,
        })
    lines.append(_df_to_md_table(pd.DataFrame(comp_rows)))
    lines.extend([
        "",
        f"**Chỉ tiêu KQKD & LCTT ({fy_lbl}):** "
        f"Doanh thu = `{acc.get('revenue_bn', 0):,.1f}` tỷ | "
        f"LNG = `{acc.get('gross_profit_bn', 0):,.1f}` tỷ | "
        f"Core EBIT = `{acc.get('core_ebit_bn', 0):,.1f}` tỷ | "
        f"EBITDA ước tính = `{acc.get('ebitda_est_bn', 0):,.1f}` tỷ | "
        f"LNST = `{acc.get('net_income_bn', 0):,.1f}` tỷ | "
        f"CFO = `{acc.get('cfo_bn', 0):,.1f}` tỷ | "
        f"CFO 3Y = `{acc.get('cfo_3y_sum_bn', 0):,.1f}` tỷ | "
        f"Dự phòng Mã 137+219 = `{acc.get('bad_debt_provision_bn', 0):,.1f}` tỷ | "
        f"DSO = `{acc.get('dso_days', 0):.0f}` ngày | DPO = `{acc.get('dpo_days', 0):.0f}` ngày.",
    ])

    # Mục 3: Hồ sơ giả định (assumptions_staging.xlsx)
    lines.extend(["", "---", "## 3. Bảng Giả định Đầu vào (`assumptions_staging.xlsx`)", ""])
    a_cols = [c for c in ["Param_Key", "Param_Label", "Data_Tier", "Unit", "Locked_Value", "AI_Proposed_Value", "Status", "Source_Citation"] if c in df_assumptions.columns]
    lines.append(_df_to_md_table(df_assumptions[a_cols]))

    if sector == SECTOR_REAL_ESTATE and not df_projects.empty:
        lines.extend(["", "### Danh mục Dự án BĐS (`Project_RNAV`)", ""])
        p_cols = [c for c in ["Project_Name", "Accounting_Channel", "Book_Cost_Bn", "Ownership_Pct", "NSA_Sqm", "Locked_ASP_Mn", "Net_ASP_Factor", "Dev_Cost_Pct", "Remaining_Cash_Inflow_Pct", "Legal_Discount_Pct", "Start_Year", "Delivery_Years", "Status"] if c in df_projects.columns]
        lines.append(_df_to_md_table(df_projects[p_cols]))

    # Mục 4: Kết quả định giá
    lines.extend(["", "---", "## 4. Kết quả Định giá & Ma trận Độ nhạy", ""])
    if not val_res.get("ready"):
        lines.append(f"_Chưa chạy định giá do thiếu giả định ở trạng thái LOCKED: {val_res.get('missing_locked_params', [])}_")
    else:
        w = val_res["wacc_info"]
        lines.extend([
            f"- **Phương pháp:** {val_res['method']}",
            f"- **Giá thị trường:** `{val_res['current_price_vnd']:,.0f} VND/CP`",
            f"- **GIÁ MỤC TIÊU (Fair Value):** **`{val_res['fair_value_vnd']:,.0f} VND/CP`** (`{val_res['upside_pct']*100:+.1f}%`)",
            f"- **Giá mua tối đa (sau Biên an toàn {val_res['required_mos_pct']*100:.0f}%):** **`{val_res['buy_below_vnd']:,.0f} VND/CP`**",
            f"- **WACC điều chỉnh:** `{val_res['wacc_used']*100:.2f}%` (`Ke_base = {w['ke_base']*100:.2f}%`, `Ke_adj = {w['ke_adj']*100:.2f}%`, `Kd_after = {w['kd_after_tax']*100:.2f}%`, `We = {w['weight_equity']*100:.1f}%`, `Wd = {w['weight_debt']*100:.1f}%`)",
            "",
        ])
        if sector == SECTOR_REAL_ESTATE:
            lines.extend([
                "### Thác Định giá RNAV (Parent Equity + Project DCF + Asset Haircut Waterfall)",
                f"- Tổng VCSH ({q_lbl} — Mã 400): `{val_res['equity_bn']:,.1f}` tỷ | Trừ NCI (Mã 429): `-{val_res['nci_bn']:,.1f}` tỷ → **Parent Equity = `{val_res['parent_equity_bn']:,.1f}` tỷ**",
                f"- (+) Thặng dư đánh giá lại dự án DCF (3 kênh VAS): `{val_res['reval_surplus_bn']:+,.1f}` tỷ",
                f"- (-) Haircut Tồn kho còn lại (INVENTORY_154: `{val_res['remaining_inv_bn']:,.1f}` tỷ): `-{val_res['inv_haircut_bn']:,.1f}` tỷ",
                f"- (-) Haircut Phải thu khác & Cho vay vượt ngưỡng 10% TS (Ngưỡng an toàn = `{val_res.get('safe_other_recv_cap_bn', 0.0):,.1f}` tỷ | Vượt ngưỡng sau trừ BCC & Dự phòng = `{val_res['risky_recv_rem_bn']:,.1f}` tỷ): `-{val_res['recv_haircut_bn']:,.1f}` tỷ",
                f"- (-) Chi phí quản lý công ty mẹ (Corporate G&A = `{val_res.get('corp_overhead_pct', 0.03)*100:.1f}%`): `-{val_res.get('corp_overhead_bn', 0.0):,.1f}` tỷ",
                f"- (=) RNAV trước chiết khấu NAV: `{val_res['rnav_gross_bn']:,.1f}` tỷ → Sau chiết khấu NAV: **`{val_res['rnav_target_bn']:,.1f}` tỷ**",
            ])
            if not val_res["projects_df"].empty:
                lines.extend(["", _df_to_md_table(val_res["projects_df"])])
        elif sector == SECTOR_BOT_INFRA:
            lines.extend([
                "### Cấu trúc Định giá Hạ tầng & BOT thu phí (SOTP + Toll-Road DCF)",
                f"- Doanh thu thu phí BOT chuẩn hóa: `{val_res['annual_toll_rev_bn']:,.1f}` tỷ/năm | EBITDA BOT: `{val_res['toll_ebitda_bn']:,.1f}` tỷ | Thời hạn thu phí còn lại: `{val_res['remaining_concession_yrs']}` năm | Tăng trưởng lưu lượng (g): `{val_res['toll_traffic_growth']*100:.1f}%`/năm",
                f"- PV Dòng tiền trạm thu phí BOT: `{val_res['pv_bot_concessions_bn']:,.1f}` tỷ + Tài sản ngoài BOT: `{val_res['other_assets_net_bn']:,.1f}` tỷ = EV SOTP: `{val_res['ev_sotp_bn']:,.1f}` tỷ",
                f"- Trừ Nợ vay ròng (`{val_res['net_debt_bn']:,.1f}` tỷ) & NCI Mã 429 (`{val_res['nci_bn']:,.1f}` tỷ)",
                f"- **60% SOTP + BOT Toll-Road DCF:** `{val_res['price_sotp_vnd']:,.0f}` đ | **40% EV/EBITDA Hạ tầng:** `{val_res['price_ev_ebitda_vnd']:,.0f}` đ",
                f"- Tổng đại tu theo lịch: `{val_res.get('total_overhaul_bn', 0.0):,.2f}` tỷ VND",
                "",
                _df_to_md_table(val_res.get("bot_schedule_df")),
            ])
        else:
            lines.extend([
                "### Cấu trúc Blended Valuation (Xây dựng)",
                f"- Backlog: Tổng `{val_res['backlog_bn']:,.1f}` tỷ (FDI/Hạ tầng `{val_res['backlog_fdi_infra_bn']:,.1f}` tỷ | Dân dụng `{val_res['backlog_residential_bn']:,.1f}` tỷ) → Độ phủ `{val_res['backlog_coverage_yrs']:.2f}` năm",
                f"- Biên EBITDA gia quyền: `{val_res['blended_ebitda_margin']*100:.2f}%` → EBITDA chuẩn hóa = `{val_res['ebitda_norm_bn']:,.1f}` tỷ | ΔNWC = `{val_res['delta_nwc_bn']:,.1f}` tỷ | FCFF = `{val_res['fcff_norm_bn']:,.1f}` tỷ",
                f"- Adjusted P/B: Phải thu vượt ngưỡng (>0.9x VCSH) = `{val_res['excess_recv_bn']:,.1f}` tỷ | Chưa dự phòng Mã 137 = `{val_res['unprovisioned_excess_bn']:,.1f}` tỷ | Khấu trừ = `{val_res['recv_haircut_bn']:,.1f}` tỷ → VCSH điều chỉnh = `{val_res['adj_equity_bn']:,.1f}` tỷ",
                f"- **40% Normalized FCFF:** `{val_res['price_fcff_vnd']:,.0f}` đ | **30% Adjusted P/B:** `{val_res['price_pb_vnd']:,.0f}` đ | **30% EV/EBITDA:** `{val_res['price_ev_ebitda_vnd']:,.0f}` đ",
                "",
                "### Lịch FCFF 3 năm và Terminal Value",
                _df_to_md_table(val_res.get("fcff_schedule_df")),
                f"PV FCFF explicit = `{val_res.get('pv_fcff_explicit_bn', 0.0):,.2f}` tỷ; PV terminal = `{val_res.get('pv_terminal_bn', 0.0):,.2f}` tỷ.",
            ])

        if val_res.get("sensitivity") is not None:
            sens_df = val_res["sensitivity"].reset_index().rename(columns={"index": "Trục dọc \\ Trục ngang"})
            lines.extend(["", "### Ma trận Độ nhạy 5×5 (VND/CP)", "", _df_to_md_table(sens_df)])

        if val_res.get("dso_sensitivity") is not None:
            lines.extend(["", "### Độ nhạy DSO trong ΔNWC", "", _df_to_md_table(val_res["dso_sensitivity"])])

    lines.extend([
        "",
        "---",
        "## 5. Gợi ý câu hỏi kiểm chứng chéo cho AI",
        "1. Kiểm tra tính nhất quán kế toán chuẩn VAS (Thông tư 200) giữa số liệu BCTC, Red Flags và các giả định đầu vào.",
        "2. Đánh giá xem WACC, Forensic Risk Premium, Haircuts và giả định ASP/Backlog đã sát thực tế chu kỳ ngành chưa, có chỗ nào phạt kép hoặc quá lạc quan không.",
        "3. Chỉ ra các rủi ro ngoài bảng (pháp lý dự án, đáo hạn trái phiếu, dòng tiền chủ đầu tư) cần kiểm tra thêm trong Thuyết minh BCTC kiểm toán.",
    ])

    return ("\n".join(lines) + "\n").encode("utf-8")

