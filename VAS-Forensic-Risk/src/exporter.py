"""
Module xuất báo cáo thẩm định rủi ro VAS-Forensic-Risk (v2.1):
  - Excel Audit Trail (.xlsx): 7 sheets chứa CÔNG THỨC EXCEL SỐNG (=IFERROR, =SUM, ...)
    gồm Tong_Quan_12_Ma, BCTC_VAS, Forensic (có CFO 3Y/TS BQ, tách N/A lỗ/âm VCSH),
    Beneish_M (8 biến, GMI chạm trần 5.0, DSRI Mã 131, DEPI gồm BĐSĐT), PhanRa, RedFlags, Layer2_ThuyetMinh.
  - PDF Tear Sheet (.pdf): Gọn chuẩn 2 trang A4, nhúng dải 2 biểu đồ matplotlib 300 DPI (2019–2025),
    bảng đối chiếu Trung vị mẫu ngành (n=6) + Ngưỡng an toàn tuyệt đối, phân rã 5 nhóm, Red Flags và Layer 2.
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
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
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.config import SECTOR_LABELS, SECTOR_REAL_ESTATE
from src.vas_mapper import load_notes_override

from xml.sax.saxutils import escape as _xml_escape_raw

# ================= HỖ TRỢ FONT TIẾNG VIỆT CHO PDF & MATPLOTLIB =================
_FONT_REGISTERED = False
_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"


def _xml_esc(val: Any) -> str:
    """Escape ký tự XML (&, <, >) trước khi đưa vào ReportLab Paragraph để chống crash."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return _xml_escape_raw(str(val))


def _safe_str(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() == "nan" else s


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    try:
        num = float(val)
        return default if pd.isna(num) else num
    except (TypeError, ValueError):
        return default


def _safe_sheet_title(prefix: str, symbol: str) -> str:
    clean_sym = "".join(ch for ch in str(symbol) if ch not in r':\/?*[]')[:18] or "DN"
    return f"{prefix}_{clean_sym}"[:31]


def _register_vietnamese_fonts() -> tuple[str, str]:
    global _FONT_REGISTERED, _FONT_REGULAR, _FONT_BOLD
    if _FONT_REGISTERED:
        return _FONT_REGULAR, _FONT_BOLD

    mpl_ttf_dir = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    candidates = [
        ("ArialVN", "C:/Windows/Fonts/arial.ttf", "ArialVNBold", "C:/Windows/Fonts/arialbd.ttf"),
        ("TahomaVN", "C:/Windows/Fonts/tahoma.ttf", "TahomaVNBold", "C:/Windows/Fonts/tahomabd.ttf"),
        ("SegoeVN", "C:/Windows/Fonts/segoeui.ttf", "SegoeVNBold", "C:/Windows/Fonts/segoeuib.ttf"),
        ("DejaVuVN", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuVNBold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("LiberationVN", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "LiberationVNBold", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ("MplDejaVuVN", str(mpl_ttf_dir / "DejaVuSans.ttf"), "MplDejaVuVNBold", str(mpl_ttf_dir / "DejaVuSans-Bold.ttf")),
    ]
    for reg_name, reg_path, bold_name, bold_path in candidates:
        if Path(reg_path).exists() and Path(bold_path).exists():
            try:
                pdfmetrics.registerFont(TTFont(reg_name, reg_path))
                pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                _FONT_REGULAR = reg_name
                _FONT_BOLD = bold_name
                _FONT_REGISTERED = True
                return _FONT_REGULAR, _FONT_BOLD
            except Exception:
                continue

    _FONT_REGISTERED = True
    return _FONT_REGULAR, _FONT_BOLD


def _fmt_num(val: Any, suffix: str = "", decimals: int = 2, pct: bool = False) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "N/A"
    try:
        num = float(val)
        if pct:
            return f"{num * 100:.{decimals}f}%"
        return f"{num:,.{decimals}f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def compute_sector_medians(
    all_evals: dict[str, pd.DataFrame],
    universe: dict[str, dict[str, str]],
    sector: str,
    year: int,
) -> dict[str, float]:
    """Tính Trung vị mẫu ngành (n=6) cho năm đánh giá từ các doanh nghiệp cùng ngành."""
    metric_keys = [
        "st_debt_to_cash",
        "net_debt_to_equity",
        "icr_norm",
        "cfo_to_ni_3y",
        "cfo_3y_to_avg_assets",
        "proj_inv_to_assets",
        "advances_to_inv",
        "other_recv_to_assets",
        "asset_turnover",
        "core_roa",
        "op_recv_to_equity",
        "dso_minus_dpo",
        "recv_to_assets",
        "prov_to_recv",
        "gross_margin",
    ]
    rows = []
    for sym, meta in universe.items():
        if meta.get("sector") != sector:
            continue
        df_c = all_evals.get(sym)
        if df_c is None or df_c.empty:
            continue
        sub = df_c[df_c["year"] == year]
        if not sub.empty:
            rows.append(sub.iloc[0])

    if not rows:
        return {}

    df_sec = pd.DataFrame(rows)
    medians: dict[str, float] = {}
    for k in metric_keys:
        if k in df_sec.columns:
            ser = pd.to_numeric(df_sec[k], errors="coerce").dropna()
            if not ser.empty:
                medians[k] = float(ser.median())
    return medians


def _build_history_chart_png(company_df: pd.DataFrame, symbol: str) -> io.BytesIO:
    """
    Vẽ dải ngang gồm 2 biểu đồ đặt cạnh nhau (figsize=(10, 2.8), 300 DPI):
      - Trái: Đường Điểm Forensic 2019–2025 có ngưỡng 35 & 60 + nhãn số trên từng điểm
      - Phải: Cột đôi LNST vs. CFO (tỷ VND) 2019–2025 có trục 0 rõ ràng
    """
    plt.rcParams["font.sans-serif"] = ["Arial", "DejaVu Sans", "Tahoma"]
    plt.rcParams["axes.unicode_minus"] = False

    df = company_df.sort_values("year").reset_index(drop=True)
    years = [int(y) for y in df["year"].tolist()]
    scores = [float(s) for s in df["risk_score"].tolist()]
    ni_vals = [float(v) for v in df["net_income"].tolist()]
    cfo_vals = [float(v) for v in df["cfo"].tolist()]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.0, 2.75), dpi=300)
    fig.patch.set_facecolor("white")

    # Biểu đồ trái: Điểm Forensic 2019–2025
    ax1.plot(years, scores, color="#1B365D", linewidth=2.2, marker="o", markersize=5.5, zorder=3)
    ax1.axhline(60, color="#DC2626", linestyle="--", linewidth=1.1, label="Rủi ro cao (60)")
    ax1.axhline(35, color="#D97706", linestyle="--", linewidth=1.1, label="Cảnh báo (35)")
    for x, y in zip(years, scores):
        ax1.annotate(
            f"{y:.1f}",
            (x, y),
            textcoords="offset points",
            xytext=(0, 6),
            ha="center",
            fontsize=7.5,
            fontweight="bold",
            color="#111827",
        )
    ax1.set_title(f"Diễn biến Điểm Forensic {symbol} ({years[0]}–{years[-1]})", fontsize=9.5, fontweight="bold", color="#1B365D", pad=8)
    ax1.set_ylim(0, 108)
    ax1.set_xticks(years)
    ax1.tick_params(axis="both", labelsize=8)
    ax1.grid(axis="y", linestyle=":", alpha=0.45)
    ax1.legend(loc="lower right", fontsize=7, frameon=True, framealpha=0.85)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    # Biểu đồ phải: Cột đôi LNST vs CFO (tỷ VND)
    x_pos = np.arange(len(years))
    bar_w = 0.36
    ax2.bar(x_pos - bar_w / 2, ni_vals, width=bar_w, color="#2563EB", label="LNST (Tỷ)")
    ax2.bar(x_pos + bar_w / 2, cfo_vals, width=bar_w, color="#10B981", label="CFO (Tỷ)")
    ax2.axhline(0, color="#111827", linewidth=1.0)
    ax2.set_title(f"LNST vs. Dòng tiền HĐKD (CFO) — Tỷ VND", fontsize=9.5, fontweight="bold", color="#1B365D", pad=8)
    ax2.set_xticks(x_pos)
    ax2.set_xticklabels([str(y) for y in years], fontsize=8)
    ax2.tick_params(axis="y", labelsize=8)
    ax2.grid(axis="y", linestyle=":", alpha=0.45)
    ax2.legend(loc="best", fontsize=7.5, frameon=True, framealpha=0.85)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    plt.tight_layout(pad=1.0)
    img_buf = io.BytesIO()
    fig.savefig(img_buf, format="png", dpi=300, bbox_inches="tight")
    plt.close(fig)
    img_buf.seek(0)
    return img_buf


# ================= XUẤT EXCEL AUDIT TRAIL (7 SHEETS CÔNG THỨC SỐNG) =================
def _style_sheet(ws, risk_col_idx: int | None = None, pct_cols: set[int] | None = None) -> None:
    header_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Arial", size=10, color="1F2937")
    formula_font = Font(name="Arial", size=10, color="0F4C81")
    thin_side = Side(style="thin", color="D1D5DB")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    fill_high = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    font_high = Font(name="Arial", size=10, bold=True, color="991B1B")
    fill_med = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    font_med = Font(name="Arial", size=10, bold=True, color="92400E")
    fill_safe = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    font_safe = Font(name="Arial", size=10, bold=True, color="166534")

    pct_cols = pct_cols or set()
    year_cols = {
        col_idx
        for col_idx in range(1, ws.max_column + 1)
        if str(ws.cell(row=1, column=col_idx).value or "").strip().lower() in ("năm", "year")
    }

    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    ws.row_dimensions[1].height = 28

    for row_idx in range(2, ws.max_row + 1):
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            val = cell.value
            cell.border = border

            is_formula = isinstance(val, str) and val.startswith("=")
            cell.font = formula_font if is_formula else body_font

            if col_idx in year_cols and isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "0"
            elif is_formula:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "0.0%" if col_idx in pct_cols else "#,##0.00"
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if col_idx in pct_cols:
                    cell.number_format = "0.0%"
                elif abs(val) >= 1000:
                    cell.number_format = "#,##0.0"
                elif not float(val).is_integer():
                    cell.number_format = "0.00"
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

            if risk_col_idx and col_idx == risk_col_idx and isinstance(val, str):
                uval = val.upper()
                cell.alignment = Alignment(horizontal="center", vertical="center")
                if "RỦI RO CAO" in uval or uval == "HIGH":
                    cell.fill = fill_high
                    cell.font = font_high
                elif "CẢNH BÁO" in uval or uval == "MEDIUM":
                    cell.fill = fill_med
                    cell.font = font_med
                elif "AN TOÀN" in uval:
                    cell.fill = fill_safe
                    cell.font = font_safe

    for col_idx in range(1, ws.max_column + 1):
        max_len = 0
        col_letter = get_column_letter(col_idx)
        for row_idx in range(1, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                sval = str(val)
                max_len = max(max_len, 14 if sval.startswith("=") else len(sval))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 13), 48)

    ws.freeze_panes = "A2"


def _write_df_to_sheet(ws, df: pd.DataFrame) -> None:
    ws.append(list(df.columns))
    for _, r in df.iterrows():
        row_vals = [None if (isinstance(v, float) and pd.isna(v)) else v for v in r.tolist()]
        ws.append(row_vals)


def export_to_excel(
    summary_df: pd.DataFrame,
    company_df: pd.DataFrame,
    flags_by_year: dict[int, list[dict[str, str]]],
    symbol: str,
    meta: dict[str, str],
    df_vas_full: pd.DataFrame | None = None,
    notes_df: pd.DataFrame | None = None,
) -> bytes:
    """Xuất báo cáo Audit Trail 7 sheets ra bytes (.xlsx) với công thức Excel sống."""
    wb = Workbook()

    # --- Sheet 1: Tổng quan 12 mã ---
    ws_sum = wb.active
    ws_sum.title = "Tong_Quan_12_Ma"
    if summary_df is not None and not summary_df.empty:
        _write_df_to_sheet(ws_sum, summary_df)
        risk_col = None
        for idx, col_name in enumerate(summary_df.columns, start=1):
            if "Mức rủi ro" in str(col_name) or "Latest_Level" in str(col_name):
                risk_col = idx
                break
        _style_sheet(ws_sum, risk_col_idx=risk_col)
    else:
        ws_sum.append(["Thông báo"])
        ws_sum.append(["Chưa có dữ liệu tổng quan."])

    if company_df is None or company_df.empty or "year" not in company_df.columns:
        ws_empty = wb.create_sheet(title=_safe_sheet_title("Thong_Bao", symbol))
        ws_empty.append(["Thông báo"])
        ws_empty.append([f"Không có dữ liệu BCTC cho mã {symbol}."])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    vas_src = (
        df_vas_full.sort_values("year").reset_index(drop=True)
        if (df_vas_full is not None and not df_vas_full.empty and "year" in df_vas_full.columns)
        else company_df.sort_values("year").reset_index(drop=True)
    )
    vas_sheet_name = _safe_sheet_title("BCTC_VAS", symbol)

    vas_spec = [
        ("year", "Năm"),                                                    # A
        ("total_assets", "Tổng tài sản (Mã 270)"),                          # B
        ("current_assets", "Tài sản ngắn hạn (Mã 100)"),                    # C
        ("cash", "Tiền & TĐ tiền (Mã 110)"),                                # D
        ("st_htm_inv", "ĐTNH không gồm CKKD (Mã 123)"),                     # E
        ("st_receivables", "Phải thu ngắn hạn (Mã 130)"),                   # F
        ("trade_receivables", "Phải thu KH ngắn hạn (Mã 131)"),             # G
        ("poc_receivables", "Phải thu tiến độ HĐXD (Mã 134)"),              # H
        ("other_and_loan_receivables", "Phải thu khác & Cho vay (Mã 135,136,215,216)"),  # I
        ("lt_receivables", "Phải thu dài hạn (Mã 210)"),                    # J
        ("total_bad_debt_provision", "Dự phòng PT khó đòi (Mã 137+219)"),   # K
        ("project_inventory", "Tồn kho dự án (Mã 140+241)"),                # L
        ("ppe_net", "TSCĐ hữu hình (Mã 221)"),                              # M
        ("investment_property", "BĐS đầu tư (Mã 230)"),                     # N
        ("total_liabilities", "Tổng nợ phải trả (Mã 300)"),                 # O
        ("current_liabilities", "Nợ ngắn hạn (Mã 310)"),                    # P
        ("accounts_payable", "Phải trả người bán NH (Mã 311)"),             # Q
        ("customer_advances", "Người mua trả tiền trước (Mã 312+332)"),     # R
        ("st_debt", "Vay ngắn hạn (Mã 320)"),                               # S
        ("total_debt", "Tổng nợ vay (Mã 320+338+339)"),                     # T
        ("equity", "Vốn chủ sở hữu (Mã 400)"),                              # U
        ("retained_earnings", "LNST chưa phân phối (Mã 421)"),              # V
        ("revenue", "Doanh thu thuần (Mã 10)"),                             # W
        ("cogs", "Giá vốn hàng bán (Mã 11)"),                               # X
        ("gross_profit", "Lợi nhuận gộp (Mã 20)"),                          # Y
        ("sga_expense", "CP Bán hàng & QLDN (Mã 25+26)"),                   # Z
        ("core_ebit", "Core EBIT (LNG - BH - QLDN)"),                       # AA (formula)
        ("ebit", "EBIT gốc (EBT + Lãi vay)"),                               # AB
        ("interest_expense", "Chi phí lãi vay KQKD (Mã 23)"),               # AC
        ("net_income", "Lợi nhuận sau thuế (Mã 60)"),                       # AD
        ("depreciation", "Khấu hao TSCĐ (LCTT Mã 02)"),                     # AE
        ("interest_paid", "Lãi vay thực trả (LCTT Mã 14)"),                 # AF
        ("cfo", "CFO — Dòng tiền HĐKD (Mã 20)"),                            # AG
        ("cfi", "CFI — Dòng tiền HĐĐT (Mã 30)"),                            # AH
        ("cff", "CFF — Dòng tiền HĐTC (Mã 40)"),                            # AI
        ("net_cf", "Net CF (CFO+CFI+CFF)"),                                 # AJ (formula)
    ]

    # --- Sheet 2: BCTC_VAS_<sym> ---
    ws_vas = wb.create_sheet(title=vas_sheet_name)
    ws_vas.append([lbl for _, lbl in vas_spec])
    year_to_vas_row: dict[int, int] = {}
    for idx, r in vas_src.iterrows():
        excel_r = idx + 2
        yr = int(r["year"])
        year_to_vas_row[yr] = excel_r
        row_vals = []
        for key, _ in vas_spec:
            if key == "core_ebit":
                row_vals.append(f"=Y{excel_r}-Z{excel_r}")
            elif key == "net_cf":
                row_vals.append(f"=SUM(AG{excel_r}:AI{excel_r})")
            else:
                v = r.get(key, None)
                row_vals.append(None if (isinstance(v, float) and pd.isna(v)) else v)
        ws_vas.append(row_vals)
    _style_sheet(ws_vas)

    # --- Sheet 3: Chỉ số Forensic (100% CÔNG THỨC SỐNG) ---
    ws_met = wb.create_sheet(title=f"Forensic_{symbol}")
    met_headers = [
        "Năm",                                  # A (1)
        "Điểm gốc Layer 1",                     # B (2)
        "Điểm cuối cùng (0-100)",               # C (3)
        "Xếp loại rủi ro",                      # D (4)
        "Sàn rủi ro (Risk Floor)",              # E (5)
        "Đệm tiền khả dụng (Tỷ)",               # F (6, formula)
        "Vay NH / Tiền khả dụng",               # G (7, formula)
        "Nợ vay ròng / VCSH",                   # H (8, formula)
        "ICR (KQKD gốc)",                       # I (9, formula)
        "ICR Thực chi (Gốc)",                   # J (10, formula)
        "ICR Chuẩn hóa (Chấm điểm)",            # K (11, formula)
        "Áp sàn lãi suất 8%",                   # L (12)
        "Tổng CFO 3Y (Tỷ)",                     # M (13, formula)
        "Tổng LNST 3Y (Tỷ)",                    # N (14, formula)
        "CFO / LNST (3Y)",                      # O (15, formula)
        "CFO 3Y / Tổng TS BQ (%)",              # P (16, formula, %)
        "Ghi chú cửa sổ 3Y",                    # Q (17)
        "Accrual Ratio",                        # R (18, formula, %)
        "Biên LNG",                             # S (19, formula, %)
        "Core Operating ROA",                   # T (20, formula, %)
        "Vòng quay TS (DT/TS)",                 # U (21, formula, %)
        "Tồn kho DA / TS",                      # V (22, formula, %)
        "Trả trước / Tồn kho DA",               # W (23, formula, %)
        "Phải thu khác & Cho vay / TS",         # X (24, formula, %)
        "(PT KH + Tiến độ) / VCSH",             # Y (25, formula)
        "DSO (Ngày)",                           # Z (26, formula)
        "DPO (Ngày)",                           # AA (27, formula)
        "DSO - DPO (Ngày)",                     # AB (28, formula)
        "Dự phòng / Tổng PT gộp",               # AC (29, formula, %)
        "Altman Z'' (Tham khảo VAS)",           # AD (30, formula)
    ]
    ws_met.append(met_headers)

    vref = f"'{vas_sheet_name}'"
    for idx, r in company_df.sort_values("year").reset_index(drop=True).iterrows():
        er = idx + 2
        yr = int(r["year"])
        vr = year_to_vas_row.get(yr, er)
        vr_3y_start = max(2, vr - 2)
        n_yrs_win = vr - vr_3y_start + 1
        win_note = f"Lũy kế {n_yrs_win}Y ({int(vas_src.iloc[vr_3y_start-2]['year'])}–{yr})" if n_yrs_win < 3 else f"Lũy kế 3Y ({yr-2}–{yr})"

        is_stressed_txt = "CÓ (8%)" if bool(r.get("is_icr_stressed", False)) else "KHÔNG"
        if bool(r.get("floor_lifted", False)):
            floor_txt = f"ÉP SÀN 60: {r.get('floor_reason', '')}"
        elif bool(r.get("floor_triggered", False)):
            floor_txt = f"Điểm gốc >= 60 ({r.get('floor_reason', '')})"
        else:
            floor_txt = "Không"

        if bool(r.get("is_icr_stressed", False)):
            if vr > 2:
                icr_norm_f = f'=IFERROR({vref}!AA{vr}/(AVERAGE({vref}!T{vr-1}:{vref}!T{vr})*0.08), "")'
            else:
                icr_norm_f = f'=IFERROR({vref}!AA{vr}/({vref}!T{vr}*0.08), "")'
        elif pd.notna(r.get("capitalized_interest_bn", None)):
            cap_i = float(r["capitalized_interest_bn"])
            icr_norm_f = f'=IFERROR({vref}!AA{vr}/({vref}!AC{vr}+{cap_i:.4f}), "")'
        else:
            icr_norm_f = f'=IF(MAX({vref}!AC{vr},{vref}!AF{vr})>0.01, {vref}!AA{vr}/MAX({vref}!AC{vr},{vref}!AF{vr}), "")'

        # Chốt chặn chống trừ kép trên công thức Excel: MAX(0, (Mã 110 + Mã 123) - MAX(Mã 123 nếu ST Inv Jump, restricted_cash_bn))
        rc_val = float(r["restricted_cash_bn"]) if (pd.notna(r.get("restricted_cash_bn", None)) and float(r["restricted_cash_bn"]) > 0) else 0.0
        st_anom_flag = bool(r.get("st_inv_anomaly", False))
        if st_anom_flag and rc_val > 0:
            eff_cash_f = f"=MAX(0, ({vref}!D{vr}+{vref}!E{vr})-MAX({vref}!E{vr},{rc_val:.4f}))"
        elif st_anom_flag:
            eff_cash_f = f"={vref}!D{vr}"
        elif rc_val > 0:
            eff_cash_f = f"=MAX(0, ({vref}!D{vr}+{vref}!E{vr})-{rc_val:.4f})"
        else:
            eff_cash_f = f"={vref}!D{vr}+{vref}!E{vr}"

        ws_met.append(
            [
                yr,
                round(float(r.get("raw_score", r["risk_score"])), 1),
                round(float(r["risk_score"]), 1),
                str(r["risk_level"]),
                floor_txt,
                eff_cash_f,
                f'=IFERROR({vref}!S{vr}/MAX(F{er},0.01), "")',
                f'=IF({vref}!U{vr}>0, ({vref}!T{vr}-F{er})/{vref}!U{vr}, "N/A (Âm VCSH)")',
                f'=IF({vref}!AC{vr}>0.01, {vref}!AB{vr}/{vref}!AC{vr}, "")',
                f'=IF(MAX({vref}!AC{vr},{vref}!AF{vr})>0.01, {vref}!AA{vr}/MAX({vref}!AC{vr},{vref}!AF{vr}), "")',
                icr_norm_f,
                is_stressed_txt,
                f"=SUM({vref}!AG{vr_3y_start}:{vref}!AG{vr})",
                f"=SUM({vref}!AD{vr_3y_start}:{vref}!AD{vr})",
                f'=IF(N{er}>0, IFERROR(M{er}/N{er}, ""), IF(M{er}<0, "N/A (Lỗ & CFO âm)", "N/A (Lỗ, CFO dương)"))',
                f'=IFERROR(M{er}/AVERAGE({vref}!B{vr_3y_start}:{vref}!B{vr}), "")',
                win_note,
                f'=IFERROR(({vref}!AD{vr}-{vref}!AG{vr})/{vref}!B{vr}, "")',
                f'=IFERROR({vref}!Y{vr}/{vref}!W{vr}, "")',
                f'=IFERROR({vref}!AA{vr}/{vref}!B{vr}, "")',
                f'=IFERROR({vref}!W{vr}/{vref}!B{vr}, "")',
                f'=IFERROR({vref}!L{vr}/{vref}!B{vr}, "")',
                f'=IF({vref}!L{vr}>0.1, {vref}!R{vr}/{vref}!L{vr}, "")',
                f'=IFERROR({vref}!I{vr}/{vref}!B{vr}, "")',
                f'=IF({vref}!U{vr}>0, ({vref}!G{vr}+{vref}!H{vr})/{vref}!U{vr}, "N/A (Âm VCSH)")',
                f'=IF({vref}!W{vr}>0, ({vref}!G{vr}+{vref}!H{vr})/{vref}!W{vr}*365, "")',
                f'=IF({vref}!X{vr}>0, {vref}!Q{vr}/{vref}!X{vr}*365, "")',
                f'=IF(AND(ISNUMBER(Z{er}),ISNUMBER(AA{er})), Z{er}-AA{er}, "")',
                f'=IF(({vref}!F{vr}+{vref}!J{vr}+{vref}!K{vr})>0.1, {vref}!K{vr}/({vref}!F{vr}+{vref}!J{vr}+{vref}!K{vr}), "")',
                f"=3.25+6.56*IFERROR(({vref}!C{vr}-{vref}!P{vr})/{vref}!B{vr},0)+3.26*IFERROR({vref}!V{vr}/{vref}!B{vr},0)+6.72*IFERROR({vref}!AB{vr}/{vref}!B{vr},0)+1.05*IF({vref}!O{vr}>0,{vref}!U{vr}/{vref}!O{vr},5)",
            ]
        )
    _style_sheet(ws_met, risk_col_idx=4, pct_cols={16, 18, 19, 20, 21, 22, 23, 24, 29})

    # --- Sheet 4: Chi tiết 8 biến Beneish M-Score (CÔNG THỨC SỐNG) ---
    ws_m = wb.create_sheet(title=f"Beneish_M_{symbol}")
    ws_m.append(["Năm", "DSRI (Mã 131)", "GMI", "AQI", "SGI", "DEPI (TSCĐ+BĐSĐT)", "SGAI", "LVGI", "TATA", "Beneish M-Score", "Cảnh báo (> -1.78)"])
    for idx, r in company_df.sort_values("year").reset_index(drop=True).iterrows():
        er = idx + 2
        yr = int(r["year"])
        vr = year_to_vas_row.get(yr, er)
        if vr <= 2:
            ws_m.append([yr, "", "", "", "", "", "", "", "", "", "Thiếu năm t-1"])
            continue
        vp = vr - 1
        # DSRI ưu tiên Mã 131 (G), fallback Mã 130 (F) nếu Mã 131 = 0
        dsri_f = (
            f"=MIN(5,MAX(0.2,IFERROR("
            f"(IF(AND({vref}!G{vr}>0.01,{vref}!G{vp}>0.01),{vref}!G{vr},{vref}!F{vr})/{vref}!W{vr})/"
            f"(IF(AND({vref}!G{vr}>0.01,{vref}!G{vp}>0.01),{vref}!G{vp},{vref}!F{vp})/{vref}!W{vp}),1)))"
        )
        # GMI: biên LNG <= 1% trong khi năm trước > 1% -> chạm trần xấu nhất 5.0
        gmi_f = (
            f"=IF(IFERROR({vref}!Y{vr}/{vref}!W{vr},0)<=0.01,"
            f"IF(IFERROR({vref}!Y{vp}/{vref}!W{vp},0)>0.01,5,1),"
            f"MIN(5,MAX(0.2,IFERROR(({vref}!Y{vp}/{vref}!W{vp})/({vref}!Y{vr}/{vref}!W{vr}),1))))"
        )
        aqi_f = f"=MIN(5,MAX(0.2,IF((1-IFERROR(({vref}!C{vp}+{vref}!M{vp}+{vref}!N{vp})/{vref}!B{vp},1))>0.01,IFERROR((1-({vref}!C{vr}+{vref}!M{vr}+{vref}!N{vr})/{vref}!B{vr})/(1-({vref}!C{vp}+{vref}!M{vp}+{vref}!N{vp})/{vref}!B{vp}),1),1)))"
        sgi_f = f"=MIN(5,MAX(0.2,IFERROR({vref}!W{vr}/{vref}!W{vp},1)))"
        # DEPI: mẫu số cộng TSCĐ hữu hình (M) + BĐS đầu tư (N)
        depi_f = (
            f"=MIN(3,MAX(0.2,IF(IFERROR({vref}!AE{vr}/({vref}!AE{vr}+{vref}!M{vr}+{vref}!N{vr}),0)>0.005,"
            f"IFERROR(({vref}!AE{vp}/({vref}!AE{vp}+{vref}!M{vp}+{vref}!N{vp}))/"
            f"({vref}!AE{vr}/({vref}!AE{vr}+{vref}!M{vr}+{vref}!N{vr})),1),1)))"
        )
        sgai_f = f"=MIN(4,MAX(0.2,IF(IFERROR({vref}!Z{vp}/{vref}!W{vp},0)>0.005,IFERROR(({vref}!Z{vr}/{vref}!W{vr})/({vref}!Z{vp}/{vref}!W{vp}),1),1)))"
        lvgi_f = f"=MIN(3,MAX(0.2,IF(IFERROR({vref}!O{vp}/{vref}!B{vp},0)>0.01,IFERROR(({vref}!O{vr}/{vref}!B{vr})/({vref}!O{vp}/{vref}!B{vp}),1),1)))"
        tata_f = f"=MIN(0.5,MAX(-0.5,IFERROR(({vref}!AD{vr}-{vref}!AG{vr})/{vref}!B{vr},0)))"
        m_f = f"=-4.84+0.92*B{er}+0.528*C{er}+0.404*D{er}+0.892*E{er}+0.115*F{er}-0.172*G{er}+4.679*I{er}-0.327*H{er}"
        flag_f = f'=IF(J{er}>-1.78,"VƯỢT NGƯỠNG","Bình thường")'
        ws_m.append([yr, dsri_f, gmi_f, aqi_f, sgi_f, depi_f, sgai_f, lvgi_f, tata_f, m_f, flag_f])
    ws_m.append(["Ghi chú:", "DEPI dùng Khấu hao Mã 02 LCTT / (Mã 02 + TSCĐ HH Mã 221 + BĐSĐT Mã 230). Lưu ý Mã 02 LCTT theo Thông tư 200 có thể bao gồm cả khấu hao TSCĐ vô hình."])
    _style_sheet(ws_m)

    # --- Sheet 5: Phân rã điểm rủi ro theo 5 nhóm ---
    if "score_breakdown" in company_df.columns:
        ws_bd = wb.create_sheet(title=f"PhanRa_{symbol}")
        ws_bd.append(["Năm", "Nhóm tiêu chí", "Điểm thực tế", "Điểm tối đa", "Tỷ lệ chiếm dụng", "Chỉ số cấu thành chính"])
        cur_r = 2
        for _, r in company_df.sort_values("year", ascending=False).iterrows():
            yr = int(r["year"])
            b_list = r["score_breakdown"] if isinstance(r["score_breakdown"], list) else []
            start_r = cur_r
            for item in b_list:
                ws_bd.append([yr, item["group"], float(item["score"]), float(item["max_score"]), f"=IFERROR(C{cur_r}/D{cur_r},0)", item.get("metrics", "")])
                cur_r += 1
            if b_list:
                fl_note = f"Ép sàn 60: {r.get('floor_reason', '')}" if bool(r.get("floor_lifted", False)) else "Điểm gốc đã phản ánh đúng mức rủi ro"
                ws_bd.append([yr, "TỔNG ĐIỂM LAYER 1", f"=SUM(C{start_r}:C{cur_r-1})", f"=SUM(D{start_r}:D{cur_r-1})", f"=IFERROR(C{cur_r}/D{cur_r},0)", fl_note])
                cur_r += 1
        _style_sheet(ws_bd, pct_cols={5})

    # --- Sheet 6: Chi tiết Red Flags ---
    ws_flg = wb.create_sheet(title=_safe_sheet_title("RedFlags", symbol))
    flag_rows = []
    for yr in sorted(flags_by_year.keys(), reverse=True):
        yr_flags = flags_by_year.get(yr, [])
        if not yr_flags:
            flag_rows.append({"Mã CP": symbol, "Năm": yr, "Mức độ": "AN TOÀN", "Nhóm rủi ro": "Tổng quan", "Cảnh báo": "Không ghi nhận Red Flag trọng yếu", "Chi tiết": "Các chỉ tiêu định lượng nằm trong ngưỡng an toàn."})
        else:
            for f in yr_flags:
                flag_rows.append({"Mã CP": symbol, "Năm": yr, "Mức độ": f["severity"], "Nhóm rủi ro": f["category"], "Cảnh báo": f["title"], "Chi tiết": f["detail"]})
    if not flag_rows:
        flag_rows.append({"Mã CP": symbol, "Năm": "", "Mức độ": "AN TOÀN", "Nhóm rủi ro": "Tổng quan", "Cảnh báo": "Không ghi nhận Red Flag trọng yếu", "Chi tiết": ""})
    _write_df_to_sheet(ws_flg, pd.DataFrame(flag_rows))
    _style_sheet(ws_flg, risk_col_idx=3)

    # --- Sheet 7: Layer2_ThuyetMinh (ưu tiên notes_df truyền từ session_state trên Cloud) ---
    ws_l2 = wb.create_sheet(title="Layer2_ThuyetMinh")
    notes_src = notes_df.copy() if (notes_df is not None) else load_notes_override()
    l2_rename = {
        "symbol": "Mã CP",
        "year": "Năm",
        "bonds_due_12m_bn": "Trái phiếu đáo hạn 12T (Tỷ)",
        "related_party_recv_bn": "Phải thu bên LQ / BCC (Tỷ)",
        "capitalized_interest_bn": "Lãi vay vốn hóa (Tỷ)",
        "restricted_cash_bn": "Tiền bị phong tỏa / ký quỹ (Tỷ)",
        "stalled_inventory_bn": "Tồn kho vướng pháp lý (Tỷ)",
        "verified_bcc_profit_bn": "Lợi nhuận BCC xác minh (Tỷ)",
        "audit_qualification": "Ý kiến kiểm toán",
        "analyst_note": "Ghi chú từ Thuyết minh BCTC",
    }
    _write_df_to_sheet(ws_l2, notes_src.rename(columns=l2_rename))
    _style_sheet(ws_l2)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================= XUẤT PDF TEAR SHEET 2 TRANG A4 =================
def export_company_pdf(
    company_df: pd.DataFrame,
    flags_by_year: dict[int, list[dict[str, str]]],
    symbol: str,
    meta: dict[str, str],
    selected_year: int | None = None,
    sector_medians: dict[str, float] | None = None,
) -> bytes:
    """Xuất Phiếu Thẩm Định Rủi Ro Forensic (gọn 2 trang A4) tích hợp biểu đồ lịch sử 2019–2025."""
    font_reg, font_bold = _register_vietnamese_fonts()
    sector_medians = sector_medians or {}

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=11 * mm,
        bottomMargin=11 * mm,
        title=f"VAS Forensic Risk Tear Sheet - {symbol}",
    )

    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("TitleVN", parent=styles["Title"], fontName=font_bold, fontSize=14, leading=17, textColor=colors.HexColor("#1B365D"), spaceAfter=2)
    s_sub = ParagraphStyle("SubVN", parent=styles["Normal"], fontName=font_reg, fontSize=8.3, leading=11.5, textColor=colors.HexColor("#4B5563"), spaceAfter=5)
    s_h2 = ParagraphStyle("H2VN", parent=styles["Heading2"], fontName=font_bold, fontSize=10, leading=13, textColor=colors.HexColor("#1B365D"), spaceBefore=5, spaceAfter=3)
    s_body = ParagraphStyle("BodyVN", parent=styles["Normal"], fontName=font_reg, fontSize=8.0, leading=10.8, textColor=colors.HexColor("#1F2937"))
    s_small = ParagraphStyle("SmallVN", parent=styles["Normal"], fontName=font_reg, fontSize=7.3, leading=9.8, textColor=colors.HexColor("#6B7280"))

    if company_df.empty:
        doc.build([Paragraph(f"PHIẾU THẨM ĐỊNH RỦI RO FORENSIC — {symbol}", s_title), Paragraph("Không có dữ liệu BCTC.", s_body)])
        return buf.getvalue()

    if selected_year is None or selected_year not in company_df["year"].values:
        target_row = company_df.iloc[-1]
        selected_year = int(target_row["year"])
    else:
        target_row = company_df[company_df["year"] == selected_year].iloc[0]

    sector = meta.get("sector", SECTOR_REAL_ESTATE)
    sector_label = SECTOR_LABELS.get(sector, sector)
    risk_score = float(target_row["risk_score"])
    risk_level = str(target_row["risk_level"])
    floor_lifted = bool(target_row.get("floor_lifted", False))

    if risk_score >= 60 or floor_lifted:
        level_bg, level_fg = colors.HexColor("#FEE2E2"), colors.HexColor("#991B1B")
    elif risk_score >= 35:
        level_bg, level_fg = colors.HexColor("#FEF3C7"), colors.HexColor("#92400E")
    else:
        level_bg, level_fg = colors.HexColor("#DCFCE7"), colors.HexColor("#166534")

    story = []
    # Header trung lập + minh bạch nguồn kiểm toán
    story.append(Paragraph(f"PHIẾU THẨM ĐỊNH RỦI RO FORENSIC — {_xml_esc(symbol)}", s_title))
    story.append(
        Paragraph(
            f"<b>Doanh nghiệp:</b> {_xml_esc(meta.get('name', symbol))} &nbsp;|&nbsp; "
            f"<b>Ngành thẩm định:</b> {_xml_esc(sector_label)} &nbsp;|&nbsp; "
            f"<b>BCTC Hợp nhất Năm {selected_year}</b> (Cần đối chiếu trạng thái kiểm toán)<br/>"
            f"<b>Ngày xuất:</b> {datetime.now().strftime('%d/%m/%Y %H:%M')} &nbsp;|&nbsp; "
            f"<b>Khung chuẩn:</b> VAS (Thông tư 200) — Mẫu chuyên biệt {_xml_esc(sector_label)}",
            s_sub,
        )
    )

    # 1. Tóm tắt điều hành (chỉ in hậu tố Ép bởi Sàn rủi ro khi floor_lifted == True)
    story.append(Paragraph("1. Tóm tắt đánh giá rủi ro (Executive Summary)", s_h2))
    level_display = f"{risk_level} (Ép bởi Sàn rủi ro)" if floor_lifted else risk_level
    icr_lbl = "ICR Chuẩn hóa (8%)" if bool(target_row.get("is_icr_stressed", False)) else "ICR Chuẩn hóa"
    kpi_data = [
        ["Điểm Forensic (0–100)", "Xếp loại rủi ro", "Cờ cảnh báo (H/M)", "Vay NH / Tiền khả dụng", icr_lbl],
        [
            f"{risk_score:.1f} / 100",
            level_display,
            f"{int(target_row['high_flags'])} HIGH / {int(target_row['medium_flags'])} MED",
            _fmt_num(target_row.get("st_debt_to_cash"), suffix="x", decimals=2),
            _fmt_num(target_row.get("icr_norm"), suffix="x", decimals=2),
        ],
    ]
    kpi_tbl = Table(kpi_data, colWidths=[34 * mm, 44 * mm, 36 * mm, 35 * mm, 33 * mm])
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font_bold),
                ("FONTSIZE", (0, 0), (-1, 0), 8.0),
                ("FONTNAME", (0, 1), (-1, 1), font_bold),
                ("FONTSIZE", (0, 1), (-1, 1), 9.0),
                ("BACKGROUND", (1, 1), (1, 1), level_bg),
                ("TEXTCOLOR", (1, 1), (1, 1), level_fg),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(kpi_tbl)
    if floor_lifted:
        story.append(Spacer(1, 1.5 * mm))
        floor_rsn = _xml_esc(_safe_str(target_row.get("floor_reason", "")))
        story.append(Paragraph(f"<b>Sàn rủi ro kích hoạt:</b> Điểm gốc Layer 1 = {_safe_float(target_row.get('raw_score'), risk_score):.1f} được nâng lên {risk_score:.1f} do {floor_rsn}.", s_body))
    story.append(Spacer(1, 2 * mm))

    # 2. Diễn biến lịch sử (Dải 2 biểu đồ matplotlib 300 DPI — lấy khoảng năm động)
    yr_min = int(company_df["year"].min())
    yr_max = int(company_df["year"].max())
    story.append(Paragraph(f"2. Diễn biến rủi ro & Dòng tiền lịch sử ({yr_min}–{yr_max})", s_h2))
    chart_buf = _build_history_chart_png(company_df, symbol)
    story.append(RLImage(chart_buf, width=182 * mm, height=49 * mm))
    story.append(Spacer(1, 1.5 * mm))

    # 3. Phân rã điểm rủi ro theo 5 nhóm Layer 1
    b_list = target_row.get("score_breakdown") if "score_breakdown" in target_row.index else None
    if isinstance(b_list, list) and b_list:
        story.append(Paragraph(f"3. Phân rã điểm rủi ro theo 5 nhóm tiêu chí (Năm {selected_year})", s_h2))
        bd_rows = [["Nhóm tiêu chí (Layer 1)", "Điểm / Tối đa", "Chỉ số cấu thành chính"]]
        for item in b_list:
            bd_rows.append([Paragraph(_xml_esc(item["group"]), s_body), f"{item['score']:.1f} / {item['max_score']:.0f}", Paragraph(_xml_esc(item.get("metrics", "")), s_body)])
        bd_tbl = Table(bd_rows, colWidths=[50 * mm, 24 * mm, 108 * mm])
        bd_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), font_bold),
                    ("FONTNAME", (0, 1), (-1, -1), font_reg),
                    ("FONTSIZE", (0, 0), (-1, -1), 7.8),
                    ("ALIGN", (1, 0), (1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(bd_tbl)
        story.append(Spacer(1, 2 * mm))

    # 4. Đối chiếu ngang với Trung vị mẫu ngành (n=6) + Ngưỡng an toàn tuyệt đối
    med_col_title = "Trung vị mẫu BĐS (n=6)" if sector == SECTOR_REAL_ESTATE else "Trung vị mẫu XD (n=6)"
    story.append(Paragraph(f"4. Đối chiếu chỉ tiêu đặc thù {sector_label} ({selected_year})", s_h2))
    if sector == SECTOR_REAL_ESTATE:
        peer_spec = [
            ("Vay NH / Tiền khả dụng", "st_debt_to_cash", "x", False, "< 1.2x"),
            ("Nợ vay ròng / Vốn chủ sở hữu", "net_debt_to_equity", "x", False, "< 0.7x"),
            ("ICR Chuẩn hóa (Core EBIT / Lãi vay)", "icr_norm", "x", False, ">= 3.0x"),
            ("CFO / LNST trượt 3 năm", "cfo_to_ni_3y", "x", False, ">= 0.5x"),
            ("CFO 3Y / Tổng TS bình quân (%)", "cfo_3y_to_avg_assets", "", True, "> 0.0%"),
            ("Tồn kho dự án (Mã 140+241) / Tổng TS", "proj_inv_to_assets", "", True, "< 45% (nếu vay cao)"),
            ("Người mua trả trước (Mã 312+332) / Tồn kho DA", "advances_to_inv", "", True, ">= 30%"),
            ("Phải thu khác & Cho vay (Mã 135,136,215,216) / TS", "other_recv_to_assets", "", True, "< 10%"),
            ("Core Operating ROA (Core EBIT / Tổng TS)", "core_roa", "", True, ">= 2.0%"),
        ]
    else:
        peer_spec = [
            ("(Phải thu KH Mã 131 + Tiến độ Mã 134) / VCSH", "op_recv_to_equity", "x", False, "< 0.9x"),
            ("Chênh lệch kỳ thu – trả (DSO - DPO)", "dso_minus_dpo", " ngày", False, "< 50 ngày"),
            ("Tổng Phải thu / Tổng tài sản", "recv_to_assets", "", True, "< 35%"),
            ("Dự phòng phải thu khó đòi (Mã 137+219) / Tổng PT gộp", "prov_to_recv", "", True, "Tương xứng DSO"),
            ("Vay NH / Tiền khả dụng", "st_debt_to_cash", "x", False, "< 1.3x"),
            ("Nợ vay ròng / Vốn chủ sở hữu", "net_debt_to_equity", "x", False, "< 0.8x"),
            ("ICR Chuẩn hóa (Core EBIT / Lãi vay)", "icr_norm", "x", False, ">= 2.5x"),
            ("CFO 3Y / Tổng TS bình quân (%)", "cfo_3y_to_avg_assets", "", True, "> 0.0%"),
            ("Biên lợi nhuận gộp", "gross_margin", "", True, ">= 5.0%"),
        ]

    peer_rows = [["Chỉ tiêu đặc thù ngành", f"{symbol} ({selected_year})", med_col_title, "Ngưỡng an toàn"]]
    for lbl, key, suf, is_pct, safe_rng in peer_spec:
        val_dn = target_row.get(key)
        if key == "cfo_to_ni_3y" and pd.isna(val_dn) and _safe_float(target_row.get("ni_3y_sum"), 0.0) <= 0:
            c3 = _safe_float(target_row.get("cfo_3y_sum"), 0.0)
            dn_str = "Lỗ & CFO âm" if c3 < 0 else "Lỗ, CFO dương"
        elif key == "net_debt_to_equity" and pd.isna(val_dn) and _safe_float(target_row.get("equity"), 0.0) <= 0:
            dn_str = "Âm VCSH"
        else:
            dec = 0 if "ngày" in suf else (1 if is_pct else 2)
            dn_str = _fmt_num(val_dn, suffix=suf, decimals=dec, pct=is_pct)
        med_val = sector_medians.get(key)
        dec_m = 0 if "ngày" in suf else (1 if is_pct else 2)
        med_str = _fmt_num(med_val, suffix=suf, decimals=dec_m, pct=is_pct)
        peer_rows.append([Paragraph(_xml_esc(lbl), s_body), dn_str, med_str, safe_rng])

    peer_tbl = Table(peer_rows, colWidths=[82 * mm, 30 * mm, 38 * mm, 32 * mm])
    peer_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font_bold),
                ("FONTNAME", (0, 1), (-1, -1), font_reg),
                ("FONTSIZE", (0, 0), (-1, -1), 7.8),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
                ("TOPPADDING", (0, 0), (-1, -1), 2.8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
            ]
        )
    )
    story.append(peer_tbl)
    story.append(Spacer(1, 2 * mm))

    # 5. Chi tiết Red Flags năm được chọn
    story.append(Paragraph(f"5. Chi tiết cảnh báo rủi ro (Red Flags) — Năm {selected_year}", s_h2))
    yr_flags = flags_by_year.get(selected_year, [])
    if not yr_flags:
        story.append(Paragraph("Không ghi nhận cờ cảnh báo rủi ro trọng yếu nào trong năm đánh giá.", s_body))
    else:
        flg_rows = [["Mức độ", "Nhóm rủi ro", "Nội dung cảnh báo & Giải trình định lượng"]]
        flg_style = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), font_bold),
            ("FONTNAME", (0, 1), (-1, -1), font_reg),
            ("FONTSIZE", (0, 0), (-1, -1), 7.8),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
            ("TOPPADDING", (0, 0), (-1, -1), 2.8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
        ]
        for idx, f in enumerate(yr_flags, start=1):
            sev = f["severity"]
            flg_rows.append([sev, Paragraph(_xml_esc(f["category"]), s_body), Paragraph(f"<b>{_xml_esc(f['title'])}</b>: {_xml_esc(f['detail'])}", s_body)])
            if sev == "HIGH":
                flg_style.extend([("BACKGROUND", (0, idx), (0, idx), colors.HexColor("#FEE2E2")), ("TEXTCOLOR", (0, idx), (0, idx), colors.HexColor("#991B1B")), ("FONTNAME", (0, idx), (0, idx), font_bold)])
            else:
                flg_style.extend([("BACKGROUND", (0, idx), (0, idx), colors.HexColor("#FEF3C7")), ("TEXTCOLOR", (0, idx), (0, idx), colors.HexColor("#92400E")), ("FONTNAME", (0, idx), (0, idx), font_bold)])
            flg_style.append(("ALIGN", (0, idx), (0, idx), "CENTER"))

        flg_tbl = Table(flg_rows, colWidths=[17 * mm, 37 * mm, 128 * mm])
        flg_tbl.setStyle(TableStyle(flg_style))
        story.append(flg_tbl)
    story.append(Spacer(1, 2 * mm))

    # 6. Kiểm định Thuyết minh (Layer 2 & Audit Checklist)
    story.append(Paragraph(f"6. Kiểm định Thuyết minh ngoài bảng (Layer 2 & Audit Checklist — {selected_year})", s_h2))
    l2_items = [
        ("Trái phiếu đáo hạn 12T / Phải thu bên LQ (BCC)", target_row.get("bonds_due_12m_bn"), target_row.get("related_party_recv_bn")),
        ("Lãi vay vốn hóa / Tiền bị phong tỏa (Ký quỹ)", target_row.get("capitalized_interest_bn"), target_row.get("restricted_cash_bn")),
        ("Tồn kho vướng pháp lý / Ý kiến kiểm toán", target_row.get("stalled_inventory_bn"), target_row.get("audit_qualification")),
    ]
    l2_rows = [["Hạng mục Thuyết minh trọng yếu (data/layer2_notes.csv)", "Trạng thái / Số liệu đã nạp"]]
    for lbl, v1, v2 in l2_items:
        p1 = f"{float(v1):,.1f} tỷ" if (v1 is not None and pd.notna(v1)) else "Chưa nạp"
        if isinstance(v2, str):
            p2 = _xml_esc(v2.strip()) if v2.strip() else "Chưa nạp (Cần đối chiếu BCKT)"
        else:
            p2 = f"{float(v2):,.1f} tỷ" if (v2 is not None and pd.notna(v2)) else "Chưa nạp"
        l2_rows.append([Paragraph(_xml_esc(lbl), s_body), Paragraph(f"{p1} &nbsp;|&nbsp; {p2}", s_body)])
    analyst_note = _safe_str(target_row.get("analyst_note", ""))
    if analyst_note:
        l2_rows.append([Paragraph("Ghi chú Analyst", s_body), Paragraph(_xml_esc(analyst_note), s_body)])

    l2_tbl = Table(l2_rows, colWidths=[76 * mm, 106 * mm])
    l2_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font_bold),
                ("FONTNAME", (0, 1), (-1, -1), font_reg),
                ("FONTSIZE", (0, 0), (-1, -1), 7.8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
                ("TOPPADDING", (0, 0), (-1, -1), 2.8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
            ]
        )
    )
    story.append(l2_tbl)

    story.append(Spacer(1, 2.5 * mm))
    story.append(
        Paragraph(
            "<i>Phương pháp luận: Thang điểm 0–100 thuần Layer 1 chuẩn VAS Thông tư 200 (Core EBIT, kiểm soát khớp nối CĐKT–LCTT, "
            "áp sàn lãi suất 8% khi nghi ngờ hoãn trả lãi). Altman Z'' lưu ở phụ lục Excel (không chấm điểm do bị bóp méo bởi tồn kho BĐS).</i>",
            s_small,
        )
    )

    doc.build(story)
    return buf.getvalue()


def export_ai_audit_pack_md(
    company_df: pd.DataFrame,
    flags_by_year: dict[int, list[dict[str, str]]],
    symbol: str,
    meta: dict[str, str],
    selected_year: int | None = None,
    sector_medians: dict[str, float] | None = None,
    summary_df: pd.DataFrame | None = None,
    df_vas_full: pd.DataFrame | None = None,
) -> bytes:
    """
    Xuất Gói dữ liệu kiểm chứng chéo cho AI bên ngoài (AI_Audit_Pack_Forensic_<SYM>.md):
      - Định dạng Markdown sạch, tự chứa 100% số liệu gốc Thông tư 200, khớp nối CĐKT–LCTT,
        phân rã 5 nhóm điểm Layer 1, toàn bộ Red Flags, 8 biến Beneish M-Score,
        đối chiếu Trung vị mẫu ngành (n=6) + Ngưỡng an toàn tuyệt đối, Layer 2 Thuyết minh
        và bảng tổng quan 12 mã để AI khác (Claude/ChatGPT/Gemini) soi lỗi logic & kiểm chứng chéo.
    """
    if company_df.empty:
        return f"# AI AUDIT PACK — VAS-FORENSIC-RISK ({symbol})\n\nKhông có dữ liệu BCTC.\n".encode("utf-8")

    df_sorted = company_df.sort_values("year").reset_index(drop=True)
    if selected_year is None or selected_year not in df_sorted["year"].values:
        selected_year = int(df_sorted["year"].max())

    target_row = df_sorted[df_sorted["year"] == selected_year].iloc[0]
    sector = meta.get("sector", SECTOR_REAL_ESTATE)
    sector_label = SECTOR_LABELS.get(sector, sector)
    medians = sector_medians or {}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _f(v: Any, suf: str = "", dec: int = 2, pct: bool = False) -> str:
        return _fmt_num(v, suffix=suf, decimals=dec, pct=pct)

    raw_score = float(target_row.get("raw_score", target_row["risk_score"]))
    final_score = float(target_row["risk_score"])
    floor_lifted = bool(target_row.get("floor_lifted", False))
    floor_triggered = bool(target_row.get("floor_triggered", False))
    floor_reason = str(target_row.get("floor_reason", "") or "").strip()

    lines: list[str] = []
    lines.append(f"# AI AUDIT PACK — VAS-FORENSIC-RISK ({symbol} — Năm {selected_year})")
    lines.append(f"- **Doanh nghiệp:** {symbol} — {meta.get('name', symbol)}")
    lines.append(f"- **Ngành áp dụng Profile:** {sector_label} (`{sector}`)")
    lines.append(f"- **Kỳ thẩm định chính:** BCTC Hợp nhất Năm {selected_year} (Chuỗi lịch sử: {int(df_sorted['year'].min())}–{int(df_sorted['year'].max())})")
    lines.append(f"- **Thời điểm xuất gói:** {now_str}")
    lines.append("- **Mục đích:** Gói dữ liệu chuẩn hóa Thông tư 200 để kiểm chứng chéo độc lập công thức kế toán, khớp nối BCTC, Red Flags và phân hạng rủi ro trên mô hình AI khác.")
    lines.append("")

    # 1. Tóm tắt kết luận & Cơ chế Sàn rủi ro
    lines.append("## 1. Tóm tắt Kết luận & Điểm Forensic")
    lines.append(f"- **Xếp loại rủi ro:** `{target_row['risk_level']}`")
    lines.append(f"- **Điểm cuối cùng:** **{final_score:.1f} / 100** (Điểm gốc Layer 1: `{raw_score:.1f} / 100`)")
    lines.append(f"- **Số lượng cờ cảnh báo:** `{int(target_row['high_flags'])} HIGH` / `{int(target_row['medium_flags'])} MEDIUM`")
    if floor_lifted:
        lines.append(f"- **Sàn rủi ro (Risk Floor Override):** **ĐÃ KÍCH HOẠT & ÉP NÂNG ĐIỂM** (`{raw_score:.1f} -> {final_score:.1f}`) — Lý do: {floor_reason}")
    elif floor_triggered:
        lines.append(f"- **Sàn rủi ro (Risk Floor Override):** Đủ điều kiện kích hoạt ({floor_reason}), nhưng điểm gốc đã >= 60 nên giữ nguyên `{final_score:.1f}`.")
    else:
        lines.append("- **Sàn rủi ro (Risk Floor Override):** Không kích hoạt.")
    lines.append(f"- **Áp sàn lãi suất 8% cho ICR Chuẩn hóa:** `{'CÓ' if bool(target_row.get('is_icr_stressed', False)) else 'KHÔNG'}`")
    lines.append(f"- **Bất thường khớp nối Tiền – LCTT / ĐTNH:** Cash Recon=`{bool(target_row.get('cash_recon_anomaly', False))}`, ST Inv Jump=`{bool(target_row.get('st_inv_anomaly', False))}`, Equity Jump ngoài LNST=`{bool(target_row.get('equity_jump_anomaly', False))}`, EBIT > LNG=`{bool(target_row.get('non_core_ebit_anomaly', False))}`")
    lines.append("")

    # 2. Phân rã 5 nhóm điểm Layer 1
    lines.append(f"## 2. Phân rã Điểm rủi ro theo 5 nhóm Layer 1 (Năm {selected_year})")
    b_list = target_row.get("score_breakdown") if "score_breakdown" in target_row.index else None
    if isinstance(b_list, list) and b_list:
        lines.append("| Nhóm tiêu chí | Điểm thực tế | Điểm tối đa | Tỷ lệ (%) | Chỉ số cấu thành chính |")
        lines.append("|---|---:|---:|---:|---|")
        for item in b_list:
            sc = float(item.get("score", 0))
            mx = float(item.get("max_score", 0))
            pct_used = (sc / mx * 100.0) if mx > 0 else 0.0
            lines.append(f"| {item.get('group', '')} | {sc:.1f} | {mx:.0f} | {pct_used:.1f}% | {item.get('metrics', '')} |")
        lines.append(f"| **TỔNG ĐIỂM GỐC LAYER 1** | **{raw_score:.1f}** | **100** | **{raw_score:.1f}%** | **Điểm sau Risk Floor: {final_score:.1f}** |")
    else:
        lines.append("_Không có dữ liệu phân rã nhóm._")
    lines.append("")

    # 3. Chi tiết Red Flags năm đánh giá
    lines.append(f"## 3. Danh sách Red Flags (Năm {selected_year})")
    yr_flags = flags_by_year.get(selected_year, [])
    if not yr_flags:
        lines.append("- ✅ **AN TOÀN:** Không ghi nhận cờ cảnh báo rủi ro trọng yếu nào trong năm đánh giá.")
    else:
        for idx, f in enumerate(yr_flags, start=1):
            lines.append(f"{idx}. **[{f['severity']}] {f['category']} — {f['title']}**: {f['detail']}")
    lines.append("")

    # 4. Đối chiếu ngang với Trung vị mẫu ngành (n=6) & Ngưỡng an toàn tuyệt đối
    med_title = "Trung vị mẫu BĐS (n=6)" if sector == SECTOR_REAL_ESTATE else "Trung vị mẫu XD (n=6)"
    lines.append(f"## 4. Đối chiếu chỉ tiêu đặc thù {sector_label} ({selected_year})")
    if sector == SECTOR_REAL_ESTATE:
        peer_spec = [
            ("Vay NH / Tiền khả dụng", "st_debt_to_cash", "x", False, "< 1.2x"),
            ("Nợ vay ròng / Vốn chủ sở hữu", "net_debt_to_equity", "x", False, "< 0.7x"),
            ("ICR Chuẩn hóa (Core EBIT / Lãi vay)", "icr_norm", "x", False, ">= 3.0x"),
            ("CFO / LNST trượt 3 năm", "cfo_to_ni_3y", "x", False, ">= 0.5x"),
            ("CFO 3Y / Tổng TS bình quân (%)", "cfo_3y_to_avg_assets", "", True, "> 0.0%"),
            ("Tồn kho dự án (Mã 140+241) / Tổng TS", "proj_inv_to_assets", "", True, "< 45% (nếu vay cao)"),
            ("Người mua trả trước (Mã 312+332) / Tồn kho DA", "advances_to_inv", "", True, ">= 30%"),
            ("Phải thu khác & Cho vay (Mã 135,136,215,216) / TS", "other_recv_to_assets", "", True, "< 10%"),
            ("Core Operating ROA (Core EBIT / Tổng TS)", "core_roa", "", True, ">= 2.0%"),
        ]
    else:
        peer_spec = [
            ("(Phải thu KH Mã 131 + Tiến độ Mã 134) / VCSH", "op_recv_to_equity", "x", False, "< 0.9x"),
            ("Chênh lệch kỳ thu – trả (DSO - DPO)", "dso_minus_dpo", " ngày", False, "< 50 ngày"),
            ("Tổng Phải thu / Tổng tài sản", "recv_to_assets", "", True, "< 35%"),
            ("Dự phòng phải thu khó đòi (Mã 137+219) / Tổng PT gộp", "prov_to_recv", "", True, "Tương xứng DSO"),
            ("Vay NH / Tiền khả dụng", "st_debt_to_cash", "x", False, "< 1.3x"),
            ("Nợ vay ròng / Vốn chủ sở hữu", "net_debt_to_equity", "x", False, "< 0.8x"),
            ("ICR Chuẩn hóa (Core EBIT / Lãi vay)", "icr_norm", "x", False, ">= 2.5x"),
            ("CFO 3Y / Tổng TS bình quân (%)", "cfo_3y_to_avg_assets", "", True, "> 0.0%"),
            ("Biên lợi nhuận gộp", "gross_margin", "", True, ">= 5.0%"),
        ]

    lines.append(f"| Chỉ tiêu đặc thù ngành | {symbol} ({selected_year}) | {med_title} | Ngưỡng an toàn tuyệt đối |")
    lines.append("|---|---:|---:|---|")
    for lbl, key, suf, is_pct, safe_rng in peer_spec:
        val_dn = target_row.get(key)
        if key == "cfo_to_ni_3y" and pd.isna(val_dn) and float(target_row.get("ni_3y_sum", 0) or 0) <= 0:
            c3 = float(target_row.get("cfo_3y_sum", 0) or 0)
            dn_str = "N/A (Lỗ & CFO âm)" if c3 < 0 else "N/A (Lỗ, CFO dương)"
        elif key == "net_debt_to_equity" and pd.isna(val_dn) and float(target_row.get("equity", 0) or 0) <= 0:
            dn_str = "N/A (Âm VCSH)"
        else:
            dec = 0 if "ngày" in suf else (1 if is_pct else 2)
            dn_str = _f(val_dn, suf=suf, dec=dec, pct=is_pct)
        med_val = medians.get(key)
        dec_m = 0 if "ngày" in suf else (1 if is_pct else 2)
        med_str = _f(med_val, suf=suf, dec=dec_m, pct=is_pct)
        lines.append(f"| {lbl} | {dn_str} | {med_str} | {safe_rng} |")
    lines.append("")

    # 5. Số liệu BCTC gốc chuẩn VAS Thông tư 200 & Khớp nối Dòng tiền (Đơn vị: Tỷ VND)
    vas_src = df_vas_full.sort_values("year").reset_index(drop=True) if (df_vas_full is not None and not df_vas_full.empty) else df_sorted
    lines.append("## 5. Dữ liệu BCTC gốc chuẩn VAS Thông tư 200 (Tỷ VND)")
    lines.append("| Năm | Tổng TS (270) | Tiền & TĐT (110) | ĐTNH HTM (123) | Vay NH (320) | Tổng Nợ vay (320+338) | VCSH (400) | NCI (429) | Tồn kho DA (140+241) | Trả trước (312+332) | PT KH (131) | PT Tiến độ (134) | PT Khác+CV (135,136,215,216) | Dự phòng PT (137+219) |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in vas_src.iterrows():
        lines.append(
            f"| {int(r['year'])} | {_f(r.get('total_assets'), dec=1)} | {_f(r.get('cash'), dec=1)} | "
            f"{_f(r.get('st_htm_inv'), dec=1)} | {_f(r.get('st_debt'), dec=1)} | {_f(r.get('total_debt'), dec=1)} | "
            f"{_f(r.get('equity'), dec=1)} | {_f(r.get('non_controlling_interest'), dec=1)} | "
            f"{_f(r.get('project_inventory'), dec=1)} | {_f(r.get('customer_advances'), dec=1)} | "
            f"{_f(r.get('trade_receivables'), dec=1)} | {_f(r.get('poc_receivables'), dec=1)} | "
            f"{_f(r.get('other_and_loan_receivables'), dec=1)} | {_f(r.get('total_bad_debt_provision'), dec=1)} |"
        )
    lines.append("")

    lines.append("### Kết quả kinh doanh, Lưu chuyển tiền tệ & Khớp nối Tiền (Tỷ VND)")
    lines.append("| Năm | Doanh thu (10) | LN Gộp (20) | Core EBIT (20-25-26) | EBIT KQKD | CP Lãi vay KQKD (23) | Lãi vay thực trả (LCTT) | LNST (60) | CFO | CFI | CFF | Net CF | Lệch Tiền–LCTT |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in df_sorted.iterrows():
        lines.append(
            f"| {int(r['year'])} | {_f(r.get('revenue'), dec=1)} | {_f(r.get('gross_profit'), dec=1)} | "
            f"{_f(r.get('core_ebit'), dec=1)} | {_f(r.get('ebit'), dec=1)} | {_f(r.get('interest_expense'), dec=1)} | "
            f"{_f(r.get('interest_paid'), dec=1)} | {_f(r.get('net_income'), dec=1)} | "
            f"{_f(r.get('cfo'), dec=1)} | {_f(r.get('cfi'), dec=1)} | {_f(r.get('cff'), dec=1)} | "
            f"{_f(r.get('net_cf'), dec=1)} | {_f(r.get('cash_recon_gap'), dec=1)} |"
        )
    lines.append("")

    # 6. Chuỗi chỉ số Forensic & Điểm rủi ro qua các năm
    lines.append("## 6. Chuỗi chỉ số Forensic & Điểm rủi ro (2019 – mới nhất)")
    lines.append("| Năm | Điểm gốc | Điểm cuối | Xếp loại | H/M Flags | Vay NH / Tiền KD | Nợ ròng / VCSH | ICR Chuẩn hóa | Áp sàn 8% | CFO 3Y (Tỷ) | LNST 3Y (Tỷ) | CFO/LNST 3Y | CFO 3Y/TS BQ | DSO | DPO | Altman Z'' (Ref) |")
    lines.append("|---:|---:|---:|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in df_sorted.iterrows():
        c3 = float(r.get("cfo_3y_sum", 0) or 0)
        n3 = float(r.get("ni_3y_sum", 0) or 0)
        if pd.isna(r.get("cfo_to_ni_3y")) and n3 <= 0:
            c3_str = "Lỗ & CFO âm" if c3 < 0 else "Lỗ, CFO dương"
        else:
            c3_str = _f(r.get("cfo_to_ni_3y"), suf="x", dec=2)
        nd_str = "Âm VCSH" if (pd.isna(r.get("net_debt_to_equity")) and float(r.get("equity", 0) or 0) <= 0) else _f(r.get("net_debt_to_equity"), suf="x", dec=2)
        lines.append(
            f"| {int(r['year'])} | {_f(r.get('raw_score'), dec=1)} | {_f(r.get('risk_score'), dec=1)} | "
            f"{r['risk_level']} | {int(r['high_flags'])}H/{int(r['medium_flags'])}M | "
            f"{_f(r.get('st_debt_to_cash'), suf='x', dec=2)} | {nd_str} | "
            f"{_f(r.get('icr_norm'), suf='x', dec=2)} | {'CÓ' if bool(r.get('is_icr_stressed', False)) else 'KHÔNG'} | "
            f"{_f(c3, dec=1)} | {_f(n3, dec=1)} | {c3_str} | "
            f"{_f(r.get('cfo_3y_to_avg_assets'), dec=1, pct=True)} | "
            f"{_f(r.get('dso_days'), dec=0)} | {_f(r.get('dpo_days'), dec=0)} | {_f(r.get('altman_zpp'), dec=2)} |"
        )
    lines.append("")

    # 7. Chi tiết 8 biến Beneish M-Score
    lines.append("## 7. Chi tiết 8 biến thành phần Beneish M-Score (Ngưỡng cảnh báo: > -1.78)")
    lines.append("| Năm | DSRI | GMI | AQI | SGI | DEPI | SGAI | LVGI | TATA | M-Score | Trạng thái |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for _, r in df_sorted.iterrows():
        m_val = r.get("beneish_m_score")
        m_status = "VƯỢT NGƯỠNG" if (pd.notna(m_val) and float(m_val) > -1.78) else ("Bình thường" if pd.notna(m_val) else "N/A")
        lines.append(
            f"| {int(r['year'])} | {_f(r.get('dsri'), dec=3)} | {_f(r.get('gmi'), dec=3)} | "
            f"{_f(r.get('aqi'), dec=3)} | {_f(r.get('sgi'), dec=3)} | {_f(r.get('depi'), dec=3)} | "
            f"{_f(r.get('sgai'), dec=3)} | {_f(r.get('lvgi'), dec=3)} | {_f(r.get('tata'), dec=4)} | "
            f"{_f(m_val, dec=3)} | {m_status} |"
        )
    lines.append("")

    # 8. Thuyết minh ngoài bảng (Layer 2)
    lines.append(f"## 8. Kiểm định Thuyết minh ngoài bảng (Layer 2 — Năm {selected_year})")
    l2_fields = [
        ("Trái phiếu đáo hạn 12 tháng (Tỷ VND)", target_row.get("bonds_due_12m_bn"), True),
        ("Phải thu bên liên quan / BCC (Tỷ VND)", target_row.get("related_party_recv_bn"), True),
        ("Lãi vay vốn hóa trong kỳ (Tỷ VND)", target_row.get("capitalized_interest_bn"), True),
        ("Tiền bị phong tỏa / ký quỹ (Tỷ VND)", target_row.get("restricted_cash_bn"), True),
        ("Tồn kho dự án vướng pháp lý (Tỷ VND)", target_row.get("stalled_inventory_bn"), True),
        ("Lợi nhuận BCC xác minh (cộng vào Core EBIT BĐS, Tỷ VND)", target_row.get("verified_bcc_profit_bn"), True),
        ("Ý kiến kiểm toán", target_row.get("audit_qualification"), False),
        ("Ghi chú Analyst", target_row.get("analyst_note"), False),
    ]
    for lbl, val, is_num in l2_fields:
        if is_num:
            txt = f"{float(val):,.1f} tỷ" if (val is not None and pd.notna(val)) else "Chưa nạp (Cần đối chiếu PDF Thuyết minh)"
        else:
            txt = str(val).strip() if (val is not None and pd.notna(val) and str(val).strip()) else "Chưa nạp"
        lines.append(f"- **{lbl}:** {txt}")
    lines.append("")

    # 9. Bối cảnh đối chiếu 12 mã mẫu (nếu có)
    if summary_df is not None and not summary_df.empty:
        lines.append("## 9. Bảng đối chiếu nhanh 12 mã mẫu đối xứng (BĐS & Xây dựng)")
        cols_keep = [c for c in ["Mã CP", "Ngành", "Điểm mới nhất", "Mức rủi ro", "Cờ (H/M)"] if c in summary_df.columns]
        if cols_keep:
            lines.append("| " + " | ".join(cols_keep) + " |")
            lines.append("|" + "|".join(["---"] * len(cols_keep)) + "|")
            for _, sr in summary_df.iterrows():
                lines.append("| " + " | ".join(str(sr[c]) for c in cols_keep) + " |")
            lines.append("")

    # 10. Gợi ý câu lệnh kiểm chứng chéo cho AI ngoài
    lines.append("## 10. Hướng dẫn Kiểm chứng chéo (Dành cho AI thẩm định độc lập)")
    lines.append("Hãy đóng vai **Chuyên gia Kiểm toán Forensic & Kế toán Thông tư 200 (VAS)** và kiểm tra chéo gói dữ liệu trên theo 5 câu hỏi:")
    lines.append("1. **Khớp nối BCTC:** Có điểm lệch bất thường nào giữa Tiền & ĐTNH trên CĐKT với Net CF trên LCTT, hoặc biến động VCSH ngoài LNST chưa được giải thích không?")
    lines.append("2. **Công thức kế toán VAS:** Core EBIT, ICR Chuẩn hóa (sàn lãi suất 8%), CFO/LNST 3Y và 8 biến Beneish M-Score có tính đúng bản chất kế toán Việt Nam và không bị sai ngược chiều không?")
    lines.append("3. **Tính hợp lý của điểm số & Red Flags:** Mức điểm tổng hợp, phân rã 5 nhóm và cơ chế Sàn rủi ro (Risk Floor) có phản ánh đúng thực trạng doanh nghiệp so với Trung vị ngành (n=6) và bảng 12 mã không?")
    lines.append("4. **Điểm mù Layer 2:** Với đặc thù của doanh nghiệp này, khoản mục nào trong Thuyết minh BCTC kiểm toán cần ưu tiên đọc và nạp bổ sung nhất?")
    lines.append("5. **Kiến nghị sửa lỗi (nếu có):** Liệt kê cụ thể từng lỗi công thức, thiếu sót dữ liệu hoặc thiên kiến phân loại để cập nhật lại hệ thống.")
    lines.append("")

    return "\n".join(lines).encode("utf-8")
