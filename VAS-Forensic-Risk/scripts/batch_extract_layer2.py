"""
Script Batch Local (Cách 2) — Quét hàng loạt PDF BCTC trong data/bctc_pdf/
để trích xuất Layer 2 ra data/layer2_staging.csv và merge an toàn vào data/layer2_notes.csv.

Quy ước đặt tên file PDF: <TICKER>_<YEAR>.pdf (VD: NVL_2025.pdf, NLG_2025.pdf)

Cách dùng:
  1. Quét toàn bộ PDF -> xuất staging để rà soát:
     python scripts/batch_extract_layer2.py
  2. Chỉ quét một vài mã cụ thể:
     python scripts/batch_extract_layer2.py --symbols NVL NLG
  3. Sau khi rà soát data/layer2_staging.csv, merge sang data/layer2_notes.csv (BẢO TOÀN analyst_note cũ):
     python scripts/batch_extract_layer2.py --merge-only
  4. Merge và cho phép ghi đè cả analyst_note cũ:
     python scripts/batch_extract_layer2.py --merge-only --overwrite-notes
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.layer2_extractor import (
    DEFAULT_GEMINI_MODEL,
    LAYER2_CSV_COLUMNS,
    NUMERIC_FIELD_SPECS,
    extract_layer2_from_pdf,
    extraction_to_staging_row,
)
from src.vas_mapper import DEFAULT_NOTES_CSV, ensure_notes_template

PDF_INPUT_DIR = ROOT_DIR / "data" / "bctc_pdf"
STAGING_CSV_PATH = ROOT_DIR / "data" / "layer2_staging.csv"
FILENAME_PATTERN = re.compile(r"^([A-Za-z0-9]+)_(\d{4})\.pdf$", re.IGNORECASE)


def parse_pdf_filename(pdf_path: Path) -> tuple[str, int] | None:
    """Phân tích tên file chuẩn <TICKER>_<YEAR>.pdf -> (TICKER, YEAR)."""
    m = FILENAME_PATTERN.match(pdf_path.name)
    if not m:
        return None
    return m.group(1).upper(), int(m.group(2))


def _clean_symbol_year_df(df: pd.DataFrame) -> pd.DataFrame:
    """Lọc sạch dòng rỗng / rác ('NAN', 'NONE') TRƯỚC khi ép chuỗi để không tạo mã giả."""
    if df is None or df.empty:
        return pd.DataFrame(columns=df.columns if df is not None else LAYER2_CSV_COLUMNS)
    out = df.copy()
    out = out.dropna(subset=["symbol", "year"])
    out["symbol"] = out["symbol"].astype(str).str.upper().str.strip()
    out["year"] = pd.to_numeric(out["year"], errors="coerce")
    out = out.dropna(subset=["year"])
    out = out[~out["symbol"].isin(["", "NAN", "NONE", "NULL"])]
    out["year"] = out["year"].astype("Int64")
    return out.reset_index(drop=True)


def _safe_parse_num(val) -> float | None:
    if val is None or pd.isna(val):
        return None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "")
        if not cleaned or cleaned.upper() in ("N/A", "NA", "NONE", "NULL", "-"):
            return None
        val = cleaned
    num = pd.to_numeric(val, errors="coerce")
    return None if pd.isna(num) else float(num)


def _save_staging_checkpoint(existing_staging: pd.DataFrame, new_rows: list[dict], staging_path: Path) -> pd.DataFrame:
    new_df = pd.DataFrame(new_rows)
    if not existing_staging.empty:
        base_df = _clean_symbol_year_df(existing_staging)
        new_keys = set(zip(new_df["symbol"], new_df["year"]))
        keep_mask = [
            (str(r["symbol"]).upper().strip(), int(r["year"])) not in new_keys
            for _, r in base_df.iterrows()
        ]
        combined = pd.concat([base_df[keep_mask], new_df], ignore_index=True)
    else:
        combined = new_df
    combined = combined.sort_values(["symbol", "year"]).reset_index(drop=True)
    staging_path.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(staging_path, index=False, encoding="utf-8-sig")
    return combined


def run_batch_extract(
    pdf_dir: Path = PDF_INPUT_DIR,
    staging_path: Path = STAGING_CSV_PATH,
    model_name: str = DEFAULT_GEMINI_MODEL,
    filter_symbols: set[str] | None = None,
) -> pd.DataFrame:
    """Quét toàn bộ file PDF hợp lệ trong pdf_dir và lưu checkpoint staging CSV sau mỗi file."""
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_files = sorted(pdf_dir.glob("*.pdf"))
    if not pdf_files:
        print(f"[INFO] Không tìm thấy file PDF nào trong: {pdf_dir}")
        print("       Hãy đặt file PDF BCTC kiểm toán theo chuẩn <TICKER>_<YEAR>.pdf (VD: NVL_2025.pdf).")
        return pd.DataFrame()

    existing_staging = pd.read_csv(staging_path, encoding="utf-8-sig") if staging_path.exists() else pd.DataFrame()
    processed_count = 0

    for pdf_path in pdf_files:
        parsed = parse_pdf_filename(pdf_path)
        if not parsed:
            print(f"[SKIP] Bỏ qua '{pdf_path.name}' (không đúng chuẩn <TICKER>_<YEAR>.pdf).")
            continue

        symbol, year = parsed
        if filter_symbols and symbol not in filter_symbols:
            continue

        print(f"\n=== [{symbol} - {year}] Đang xử lý: {pdf_path.name} ===")
        try:
            result = extract_layer2_from_pdf(
                pdf_source=pdf_path,
                symbol=symbol,
                year=year,
                model_name=model_name,
                status_callback=lambda msg: print(f"  -> {msg}"),
            )
            row = extraction_to_staging_row(result, symbol=symbol, year=year, source_file=pdf_path.name)
            # Lưu checkpoint ngay sau mỗi file thành công để không mất kết quả nếu file sau gặp lỗi
            existing_staging = _save_staging_checkpoint(existing_staging, [row], staging_path)
            processed_count += 1
            print(f"  [OK] Hoàn tất & đã checkpoint {symbol} ({year}) | Audit: '{result.audit_qualification or 'Trống'}'")
        except Exception as exc:
            print(f"  [ERROR] Lỗi khi trích xuất {pdf_path.name}: {exc}")

    if processed_count == 0:
        print("\n[INFO] Không có bản ghi mới nào được trích xuất.")
        return existing_staging

    print(f"\n[DONE] Đã lưu {processed_count} bản ghi mới vào: {staging_path}")
    print("       Hãy mở file staging kiểm tra các cột __confidence, __note_ref, __page, __evidence trước khi chạy --merge-only.")
    return existing_staging


def merge_staging_to_notes(
    staging_path: Path = STAGING_CSV_PATH,
    notes_path: Path = DEFAULT_NOTES_CSV,
    overwrite_notes: bool = False,
    strict_unique: bool = False,
) -> pd.DataFrame:
    """
    Merge dữ liệu từ layer2_staging.csv sang layer2_notes.csv với cơ chế BẢO TOÀN DỮ LIỆU CŨ:
    - Không tự ý ghi đè mất `analyst_note` đã có sẵn trừ khi `overwrite_notes=True`.
    - Không ghi đè NaN/rỗng lên giá trị đã có sẵn.
    """
    if not staging_path.exists():
        raise FileNotFoundError(f"Chưa có file staging tại {staging_path}. Hãy chạy trích xuất trước.")

    ensure_notes_template(notes_path)
    notes_df = pd.read_csv(notes_path, encoding="utf-8-sig")
    staging_df = pd.read_csv(staging_path, encoding="utf-8-sig")

    if staging_df.empty:
        print("[INFO] File staging đang trống, không có gì để merge.")
        return notes_df

    notes_df = _clean_symbol_year_df(notes_df)
    staging_df = _clean_symbol_year_df(staging_df)

    duplicate_keys: dict[str, list[tuple[str, int]]] = {}
    for label, frame in (("notes_df", notes_df), ("staging_df", staging_df)):
        duplicates = frame.loc[frame.duplicated(["symbol", "year"], keep=False), ["symbol", "year"]]
        keys = sorted({(str(r.symbol), int(r.year)) for r in duplicates.itertuples(index=False)})
        if keys:
            duplicate_keys[label] = keys
    if duplicate_keys:
        details = "; ".join(f"{name}: {keys}" for name, keys in duplicate_keys.items())
        message = f"Trùng key (symbol, year) trước merge — {details}"
        if strict_unique:
            raise ValueError(message)
        print(f"[WARNING] {message}. Merge hiện tại sẽ giữ dòng cuối theo thứ tự file.")

    if staging_df.empty:
        print("[INFO] File staging không có dòng hợp lệ nào để merge.")
        return notes_df

    for col in LAYER2_CSV_COLUMNS:
        if col not in notes_df.columns:
            notes_df[col] = pd.NA if col.endswith("_bn") else ""

    numeric_cols = [c for c, _ in NUMERIC_FIELD_SPECS]
    merged_rows: dict[tuple[str, int], dict] = {}

    # Nạp toàn bộ dữ liệu cũ vào dict trước để bảo toàn
    for _, r in notes_df.iterrows():
        key = (str(r["symbol"]).upper().strip(), int(r["year"]))
        merged_rows[key] = {col: r.get(col) for col in LAYER2_CSV_COLUMNS}

    updated_count = 0
    added_count = 0

    for _, s in staging_df.iterrows():
        key = (str(s["symbol"]).upper().strip(), int(s["year"]))

        if key not in merged_rows:
            entry = {"symbol": key[0], "year": key[1]}
            for col in numeric_cols:
                parsed_num = _safe_parse_num(s.get(col))
                entry[col] = parsed_num if parsed_num is not None else pd.NA
            entry["audit_qualification"] = str(s.get("audit_qualification")).strip() if pd.notna(s.get("audit_qualification")) else ""
            entry["analyst_note"] = str(s.get("analyst_note")).strip() if pd.notna(s.get("analyst_note")) else ""
            merged_rows[key] = entry
            added_count += 1
        else:
            cur = merged_rows[key]
            for col in numeric_cols:
                parsed_num = _safe_parse_num(s.get(col))
                if parsed_num is not None:
                    cur[col] = parsed_num

            new_audit = str(s.get("audit_qualification")).strip() if pd.notna(s.get("audit_qualification")) else ""
            if new_audit:
                cur["audit_qualification"] = new_audit

            old_note = str(cur.get("analyst_note")).strip() if pd.notna(cur.get("analyst_note")) else ""
            new_note = str(s.get("analyst_note")).strip() if pd.notna(s.get("analyst_note")) else ""
            if new_note and (overwrite_notes or not old_note):
                cur["analyst_note"] = new_note

            merged_rows[key] = cur
            updated_count += 1

    if not merged_rows:
        out_df = pd.DataFrame(columns=LAYER2_CSV_COLUMNS)
    else:
        out_df = pd.DataFrame(list(merged_rows.values()))[LAYER2_CSV_COLUMNS]
        out_df["year"] = pd.to_numeric(out_df["year"], errors="coerce").astype("Int64")
        out_df = out_df.sort_values(["symbol", "year"]).reset_index(drop=True)
    out_df.to_csv(notes_path, index=False, encoding="utf-8-sig")

    print(
        f"[MERGE OK] Đã merge vào {notes_path}: thêm mới {added_count} dòng, cập nhật {updated_count} dòng "
        f"(overwrite_notes={overwrite_notes})."
    )
    return out_df


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch trích xuất Layer 2 từ PDF BCTC vào staging và merge an toàn.")
    parser.add_argument("--pdf-dir", type=Path, default=PDF_INPUT_DIR, help="Thư mục chứa file PDF (<TICKER>_<YEAR>.pdf)")
    parser.add_argument("--staging", type=Path, default=STAGING_CSV_PATH, help="Đường dẫn file layer2_staging.csv")
    parser.add_argument("--notes", type=Path, default=DEFAULT_NOTES_CSV, help="Đường dẫn file layer2_notes.csv")
    parser.add_argument("--model", type=str, default=DEFAULT_GEMINI_MODEL, help="Tên model Gemini (mặc định gemini-2.5-flash)")
    parser.add_argument("--symbols", nargs="*", default=None, help="Chỉ chạy trích xuất cho các mã chỉ định (VD: --symbols NVL NLG)")
    parser.add_argument("--merge", action="store_true", help="Chạy trích xuất xong rồi tự động merge sang layer2_notes.csv")
    parser.add_argument("--merge-only", action="store_true", help="Không gọi Gemini, chỉ merge từ layer2_staging.csv sang layer2_notes.csv")
    parser.add_argument("--strict-unique", action="store_true", help="Raise ValueError nếu notes hoặc staging có key (symbol, year) trùng")
    parser.add_argument(
        "--overwrite-notes",
        action="store_true",
        help="Cho phép ghi đè analyst_note đã có sẵn trong layer2_notes.csv (mặc định KHÔNG ghi đè).",
    )
    args = parser.parse_args()

    if not args.merge_only:
        filter_syms = {s.upper().strip() for s in args.symbols} if args.symbols else None
        run_batch_extract(
            pdf_dir=args.pdf_dir,
            staging_path=args.staging,
            model_name=args.model,
            filter_symbols=filter_syms,
        )

    if args.merge or args.merge_only:
        merge_staging_to_notes(
            staging_path=args.staging,
            notes_path=args.notes,
            overwrite_notes=args.overwrite_notes,
            strict_unique=args.strict_unique,
        )


if __name__ == "__main__":
    main()
