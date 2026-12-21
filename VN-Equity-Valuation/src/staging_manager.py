"""
Quản lý file assumptions_staging.xlsx cho từng doanh nghiệp trong data_room/<SYMBOL>/.
Áp dụng nghiêm ngặt cơ chế Cập nhật chênh lệch không ghi đè (Non-destructive Delta Sync):
  - Mọi tham số đều có cặp cột Locked_Value (Valuation Engine CHỈ tính trên cột này)
    và AI_Proposed_Value (cột nháp để script/AI đề xuất giá trị mới).
  - Tuyệt đối KHÔNG ghi đè Locked_Value khi đồng bộ lại từ API hay tài liệu mới.
  - Nếu phát hiện sai lệch so với Locked_Value -> ghi vào AI_Proposed_Value, cập nhật
    New_Source_Citation và chuyển Status sang UPDATE_AVAILABLE (hoặc DRAFT nếu chưa khóa).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.config import DATA_ROOM_DIR, SECTOR_REAL_ESTATE

ASSUMPTION_COLS = [
    "Param_Key",
    "Param_Label",
    "Category",
    "Data_Tier",
    "Unit",
    "Locked_Value",
    "AI_Proposed_Value",
    "Status",
    "Source_Citation",
    "New_Source_Citation",
    "Last_Updated",
    "Review_Note",
]

PROJECT_COLS = [
    "Project_Name",
    "Location",
    "Accounting_Channel",
    "Book_Cost_Bn",
    "Customer_Advances_Bn",
    "Ownership_Pct",
    "NSA_Sqm",
    "Locked_ASP_Mn",
    "AI_Proposed_ASP_Mn",
    "Net_ASP_Factor",
    "Dev_Cost_Pct",
    "Remaining_Cash_Inflow_Pct",
    "Legal_Discount_Pct",
    "Start_Year",
    "Delivery_Years",
    "Legal_Status",
    "Status",
    "Source_Citation",
    "New_Source_Citation",
    "Last_Updated",
    "Review_Note",
]


def get_staging_path(symbol: str) -> Path:
    d = DATA_ROOM_DIR / symbol.upper().strip()
    return d / "assumptions_staging.xlsx"


def _is_missing(val: Any) -> bool:
    return val is None or (isinstance(val, float) and pd.isna(val)) or (isinstance(val, str) and val.strip() == "")


def _values_differ(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if _is_missing(a) and _is_missing(b):
        return False
    if _is_missing(a) != _is_missing(b):
        return True
    try:
        return abs(float(a) - float(b)) > tol * max(1.0, abs(float(a)))
    except (TypeError, ValueError):
        return str(a).strip() != str(b).strip()


def _style_staging_sheet(ws, status_col_idx: int) -> None:
    hdr_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    hdr_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Arial", size=10, color="1F2937")
    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    st_styles = {
        "LOCKED": (PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid"), Font(name="Arial", size=10, bold=True, color="166534")),
        "DRAFT": (PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid"), Font(name="Arial", size=10, bold=True, color="075985")),
        "UPDATE_AVAILABLE": (PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid"), Font(name="Arial", size=10, bold=True, color="92400E")),
    }

    for c in range(1, ws.max_column + 1):
        cell = ws.cell(1, c)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 26

    for r in range(2, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            cell = ws.cell(r, c)
            cell.font = body_font
            cell.border = border
            val = cell.value
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "#,##0.00" if abs(val) < 10000 else "#,##0.0"
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if c == status_col_idx and isinstance(val, str) and val.upper() in st_styles:
                fill, font = st_styles[val.upper()]
                cell.fill = fill
                cell.font = font
                cell.alignment = Alignment(horizontal="center", vertical="center")

    for c in range(1, ws.max_column + 1):
        max_len = max((len(str(ws.cell(r, c).value or "")) for r in range(1, ws.max_row + 1)), default=10)
        ws.column_dimensions[get_column_letter(c)].width = min(max(max_len + 4, 13), 46)
    ws.freeze_panes = "A2"


def load_staging(symbol: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Đọc 2 sheet (Key_Assumptions, Project_RNAV) từ assumptions_staging.xlsx."""
    path = get_staging_path(symbol)
    if not path.exists():
        return pd.DataFrame(columns=ASSUMPTION_COLS), pd.DataFrame(columns=PROJECT_COLS)

    with pd.ExcelFile(path) as xl:
        sheet_names = xl.sheet_names
        df_a = pd.read_excel(xl, sheet_name="Key_Assumptions") if "Key_Assumptions" in sheet_names else pd.DataFrame(columns=ASSUMPTION_COLS)
        df_p_raw = pd.read_excel(xl, sheet_name="Project_RNAV") if "Project_RNAV" in sheet_names else None
    for col in ASSUMPTION_COLS:
        if col not in df_a.columns:
            df_a[col] = None
    df_a = df_a[ASSUMPTION_COLS].copy()
    for str_col in ("Param_Key", "Param_Label", "Category", "Data_Tier", "Unit", "Status", "Source_Citation", "New_Source_Citation", "Last_Updated", "Review_Note"):
        df_a[str_col] = df_a[str_col].astype("object")
    for num_col in ("Locked_Value", "AI_Proposed_Value"):
        df_a[num_col] = pd.to_numeric(df_a[num_col], errors="coerce")
    df_a["Review_Note"] = df_a["Review_Note"].fillna("")

    if df_p_raw is not None:
        df_p = df_p_raw
        for col in PROJECT_COLS:
            if col not in df_p.columns:
                df_p[col] = None
        df_p = df_p[PROJECT_COLS].copy()
        df_p["Review_Note"] = df_p["Review_Note"].fillna("")
        for str_col in ("Project_Name", "Location", "Accounting_Channel", "Legal_Status", "Status", "Source_Citation", "New_Source_Citation", "Last_Updated", "Review_Note"):
            df_p[str_col] = df_p[str_col].astype("object")
        for num_col in (
            "Book_Cost_Bn",
            "Customer_Advances_Bn",
            "Ownership_Pct",
            "NSA_Sqm",
            "Locked_ASP_Mn",
            "AI_Proposed_ASP_Mn",
            "Net_ASP_Factor",
            "Dev_Cost_Pct",
            "Remaining_Cash_Inflow_Pct",
            "Legal_Discount_Pct",
            "Start_Year",
            "Delivery_Years",
        ):
            df_p[num_col] = pd.to_numeric(df_p[num_col], errors="coerce")
        df_p["Customer_Advances_Bn"] = df_p["Customer_Advances_Bn"].fillna(0.0)
    else:
        df_p = pd.DataFrame(columns=PROJECT_COLS)

    return df_a, df_p


def save_staging(symbol: str, df_assumptions: pd.DataFrame, df_projects: pd.DataFrame | None = None) -> Path:
    """Lưu assumptions_staging.xlsx có định dạng màu trạng thái."""
    path = get_staging_path(symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    df_assumptions = df_assumptions.copy()
    for col in ASSUMPTION_COLS:
        if col not in df_assumptions.columns:
            df_assumptions[col] = "" if col == "Review_Note" else None
    if df_projects is not None:
        df_projects = df_projects.copy()
        for col in PROJECT_COLS:
            if col not in df_projects.columns:
                df_projects[col] = 0.0 if col == "Customer_Advances_Bn" else "" if col in ("Review_Note", "Last_Updated") else None
    wb = Workbook()

    ws_a = wb.active
    ws_a.title = "Key_Assumptions"
    ws_a.append(ASSUMPTION_COLS)
    for _, r in df_assumptions[ASSUMPTION_COLS].iterrows():
        ws_a.append([None if _is_missing(v) else v for v in r.tolist()])
    _style_staging_sheet(ws_a, status_col_idx=ASSUMPTION_COLS.index("Status") + 1)

    if df_projects is not None and not df_projects.empty:
        ws_p = wb.create_sheet(title="Project_RNAV")
        ws_p.append(PROJECT_COLS)
        for _, r in df_projects[PROJECT_COLS].iterrows():
            ws_p.append([None if _is_missing(v) else v for v in r.tolist()])
        _style_staging_sheet(ws_p, status_col_idx=PROJECT_COLS.index("Status") + 1)

    wb.save(path)
    return path


def apply_delta_sync_assumptions(
    df_existing: pd.DataFrame,
    proposals: list[dict[str, Any]],
) -> tuple[pd.DataFrame, dict[str, int]]:
    """
    Cập nhật chênh lệch KHÔNG ghi đè Locked_Value (Non-destructive Delta Sync).
    Trả về (DataFrame mới, thống kê {added, update_available, unchanged}).
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    df = df_existing.copy() if not df_existing.empty else pd.DataFrame(columns=ASSUMPTION_COLS)
    stats = {"added": 0, "update_available": 0, "unchanged": 0}

    key_to_idx = {str(df.at[i, "Param_Key"]): i for i in df.index}

    for prop in proposals:
        key = str(prop["Param_Key"])
        new_val = prop.get("Proposed_Value")
        new_cite = str(prop.get("Source_Citation", "") or "")

        if key not in key_to_idx:
            new_row = {
                "Param_Key": key,
                "Param_Label": prop.get("Param_Label", key),
                "Category": prop.get("Category", "Chung"),
                "Data_Tier": prop.get("Data_Tier", "API_WEB_DRAFT"),
                "Unit": prop.get("Unit", ""),
                "Locked_Value": None,  # TUYỆT ĐỐI KHÔNG TỰ KHÓA
                "AI_Proposed_Value": new_val,
                "Status": "DRAFT",
                "Source_Citation": "",
                "New_Source_Citation": new_cite,
                "Last_Updated": now_str,
            }
            df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
            key_to_idx[key] = len(df) - 1
            stats["added"] += 1
        else:
            idx = key_to_idx[key]
            locked_val = df.at[idx, "Locked_Value"]
            # Cập nhật metadata nhãn/nhóm nếu cần nhưng TUYỆT ĐỐI KHÔNG ĐỤNG Locked_Value
            df.at[idx, "AI_Proposed_Value"] = new_val
            df.at[idx, "New_Source_Citation"] = new_cite
            df.at[idx, "Last_Updated"] = now_str

            if _is_missing(locked_val):
                df.at[idx, "Status"] = "DRAFT"
                stats["update_available"] += 1
            elif _values_differ(locked_val, new_val):
                df.at[idx, "Status"] = "UPDATE_AVAILABLE"
                stats["update_available"] += 1
            else:
                df.at[idx, "Status"] = "LOCKED"
                stats["unchanged"] += 1

    return df, stats


def apply_delta_sync_projects(
    df_existing: pd.DataFrame,
    project_proposals: list[dict[str, Any]],
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Non-destructive Delta Sync cho danh mục dự án BĐS (Project_RNAV)."""
    df = df_existing.copy() if not df_existing.empty else pd.DataFrame(columns=PROJECT_COLS)
    for col in PROJECT_COLS:
        if col not in df.columns:
            df[col] = "" if col in ("Review_Note", "Last_Updated") else None
    df["Customer_Advances_Bn"] = pd.to_numeric(df["Customer_Advances_Bn"], errors="coerce").fillna(0.0)
    stats = {"added": 0, "update_available": 0, "unchanged": 0}
    name_to_idx = {str(df.at[i, "Project_Name"]): i for i in df.index}

    for prop in project_proposals:
        pname = str(prop["Project_Name"])
        new_asp = prop.get("Proposed_ASP_Mn")
        new_cite = str(prop.get("Source_Citation", "") or "")

        if pname not in name_to_idx:
            new_row = {
                "Project_Name": pname,
                "Location": prop.get("Location", ""),
                "Accounting_Channel": prop.get("Accounting_Channel", "INVENTORY_154"),
                "Book_Cost_Bn": prop.get("Book_Cost_Bn", 0.0),
                "Customer_Advances_Bn": prop.get("Customer_Advances_Bn", 0.0) or 0.0,
                "Ownership_Pct": prop.get("Ownership_Pct", 1.0),
                "NSA_Sqm": prop.get("NSA_Sqm", 0.0),
                "Locked_ASP_Mn": None,  # TUYỆT ĐỐI KHÔNG TỰ KHÓA
                "AI_Proposed_ASP_Mn": new_asp,
                "Net_ASP_Factor": prop.get("Net_ASP_Factor", 0.82),
                "Dev_Cost_Pct": prop.get("Dev_Cost_Pct", 0.55),
                "Remaining_Cash_Inflow_Pct": prop.get("Remaining_Cash_Inflow_Pct", 1.0),
                "Legal_Discount_Pct": prop.get("Legal_Discount_Pct", 0.15),
                "Start_Year": prop.get("Start_Year", 2026),
                "Delivery_Years": prop.get("Delivery_Years", 3),
                "Legal_Status": prop.get("Legal_Status", ""),
                "Status": "DRAFT",
                "Source_Citation": "",
                "New_Source_Citation": new_cite,
                "Last_Updated": now_str,
            }
            df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
            name_to_idx[pname] = len(df) - 1
            stats["added"] += 1
        else:
            idx = name_to_idx[pname]
            locked_asp = df.at[idx, "Locked_ASP_Mn"]
            df.at[idx, "AI_Proposed_ASP_Mn"] = new_asp
            df.at[idx, "New_Source_Citation"] = new_cite
            df.at[idx, "Last_Updated"] = now_str
            # Điền giá trị mặc định cho 4 cột mới nếu bảng cũ chưa có
            for col_d, def_v in (
                ("Accounting_Channel", prop.get("Accounting_Channel", "INVENTORY_154")),
                ("Book_Cost_Bn", prop.get("Book_Cost_Bn", 0.0)),
                ("Customer_Advances_Bn", prop.get("Customer_Advances_Bn", 0.0) or 0.0),
                ("Net_ASP_Factor", prop.get("Net_ASP_Factor", 0.82)),
                ("Remaining_Cash_Inflow_Pct", prop.get("Remaining_Cash_Inflow_Pct", 1.0)),
                ("Legal_Discount_Pct", prop.get("Legal_Discount_Pct", 0.15)),
            ):
                if _is_missing(df.at[idx, col_d]):
                    df.at[idx, col_d] = def_v
            if _is_missing(locked_asp):
                df.at[idx, "Status"] = "DRAFT"
                stats["update_available"] += 1
            elif _values_differ(locked_asp, new_asp):
                df.at[idx, "Status"] = "UPDATE_AVAILABLE"
                stats["update_available"] += 1
            else:
                df.at[idx, "Status"] = "LOCKED"
                stats["unchanged"] += 1

    return df, stats


def approve_all_proposals(
    symbol: str,
    skip_keys: set[str] | None = None,
    review_note: str = "",
) -> tuple[int, int]:
    """
    Hành động tường minh của người dùng (Human-in-the-Loop):
    Duyệt chép AI_Proposed_Value -> Locked_Value và đổi Status -> LOCKED.
    """
    df_a, df_p = load_staging(symbol)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    skip_keys = skip_keys or set()
    cnt_a = 0
    for i in df_a.index:
        if df_a.at[i, "Param_Key"] not in skip_keys and df_a.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE") and not _is_missing(df_a.at[i, "AI_Proposed_Value"]):
            df_a.at[i, "Locked_Value"] = df_a.at[i, "AI_Proposed_Value"]
            if not _is_missing(df_a.at[i, "New_Source_Citation"]):
                df_a.at[i, "Source_Citation"] = df_a.at[i, "New_Source_Citation"]
            df_a.at[i, "Status"] = "LOCKED"
            df_a.at[i, "Last_Updated"] = now_str
            if review_note:
                df_a.at[i, "Review_Note"] = review_note
            cnt_a += 1

    cnt_p = 0
    if not df_p.empty:
        for i in df_p.index:
            if df_p.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE") and not _is_missing(df_p.at[i, "AI_Proposed_ASP_Mn"]):
                df_p.at[i, "Locked_ASP_Mn"] = df_p.at[i, "AI_Proposed_ASP_Mn"]
                if not _is_missing(df_p.at[i, "New_Source_Citation"]):
                    df_p.at[i, "Source_Citation"] = df_p.at[i, "New_Source_Citation"]
                df_p.at[i, "Status"] = "LOCKED"
                df_p.at[i, "Last_Updated"] = now_str
                if review_note:
                    df_p.at[i, "Review_Note"] = review_note
                cnt_p += 1

    save_staging(symbol, df_a, df_p)
    return cnt_a, cnt_p


def approve_selected_proposals(
    symbol: str,
    assumption_keys: set[str] | list[str] | None = None,
    project_names: set[str] | list[str] | None = None,
    review_note: str = "",
) -> tuple[int, int]:
    """Approve only selected assumption keys and project names."""
    selected_keys = set(assumption_keys or [])
    selected_projects = set(project_names or [])
    df_a, df_p = load_staging(symbol)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    cnt_a = cnt_p = 0
    for i in df_a.index:
        if (
            str(df_a.at[i, "Param_Key"]) in selected_keys
            and df_a.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE")
            and not _is_missing(df_a.at[i, "AI_Proposed_Value"])
        ):
            df_a.at[i, "Locked_Value"] = df_a.at[i, "AI_Proposed_Value"]
            if not _is_missing(df_a.at[i, "New_Source_Citation"]):
                df_a.at[i, "Source_Citation"] = df_a.at[i, "New_Source_Citation"]
            df_a.at[i, "Status"] = "LOCKED"
            df_a.at[i, "Last_Updated"] = now_str
            if review_note:
                df_a.at[i, "Review_Note"] = review_note
            cnt_a += 1
    for i in df_p.index:
        if (
            str(df_p.at[i, "Project_Name"]) in selected_projects
            and df_p.at[i, "Status"] in ("DRAFT", "UPDATE_AVAILABLE")
            and not _is_missing(df_p.at[i, "AI_Proposed_ASP_Mn"])
        ):
            df_p.at[i, "Locked_ASP_Mn"] = df_p.at[i, "AI_Proposed_ASP_Mn"]
            if not _is_missing(df_p.at[i, "New_Source_Citation"]):
                df_p.at[i, "Source_Citation"] = df_p.at[i, "New_Source_Citation"]
            df_p.at[i, "Status"] = "LOCKED"
            df_p.at[i, "Last_Updated"] = now_str
            if review_note:
                df_p.at[i, "Review_Note"] = review_note
            cnt_p += 1
    save_staging(symbol, df_a, df_p)
    return cnt_a, cnt_p


def get_locked_param_map(df_assumptions: pd.DataFrame) -> dict[str, float]:
    """Chỉ trả về các tham số ĐÃ ĐƯỢC KHÓA (Locked_Value) để Valuation Engine sử dụng."""
    out: dict[str, float] = {}
    for _, r in df_assumptions.iterrows():
        val = r.get("Locked_Value")
        if not _is_missing(val):
            try:
                out[str(r["Param_Key"])] = float(val)
            except (TypeError, ValueError):
                continue
    return out
