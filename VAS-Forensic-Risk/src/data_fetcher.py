"""
Module kéo dữ liệu BCTC chuẩn VAS (CĐKT, KQKD, LCTT, Thuyết minh) động đến năm mới nhất
từ nguồn công khai Vietcap IQ, kèm cơ chế cache nội bộ an toàn trong data/raw/.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

from src.config import RAW_DATA_DIR

BASE_URL = "https://iq.vietcap.com.vn/api/iq-insight-service/v1/company"
SECTIONS = ["BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW", "NOTE"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Origin": "https://iq.vietcap.com.vn",
    "Referer": "https://iq.vietcap.com.vn/",
}


def _cache_path(symbol: str) -> Path:
    try:
        RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return RAW_DATA_DIR / f"{symbol.upper()}_vci.json"


def _has_valid_financials(payload: dict[str, Any] | None) -> bool:
    """Kiểm tra payload có đủ dữ liệu tối thiểu (BALANCE_SHEET & INCOME_STATEMENT) để cache."""
    if not isinstance(payload, dict):
        return False
    secs = payload.get("sections", {})
    if not isinstance(secs, dict):
        return False
    bs_years = secs.get("BALANCE_SHEET", {}).get("years", [])
    is_years = secs.get("INCOME_STATEMENT", {}).get("years", [])
    return bool(bs_years) and bool(is_years)


def _read_cache_safe(cache_file: Path) -> dict[str, Any] | None:
    if not cache_file.exists():
        return None
    try:
        with cache_file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if _has_valid_financials(data):
            return data
    except (OSError, json.JSONDecodeError, TypeError):
        return None
    return None


def _write_cache_atomic(cache_file: Path, payload: dict[str, Any]) -> None:
    """Ghi cache nguyên tử (atomic write) qua file tạm để không bao giờ tạo file hỏng."""
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{cache_file.stem}_", suffix=".tmp", dir=str(cache_file.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp_name, cache_file)
        except Exception:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
    except OSError:
        # Bỏ qua nếu môi trường container read-only
        pass


def fetch_company_financials(
    symbol: str,
    force_refresh: bool = False,
    timeout: int = 20,
) -> dict[str, Any]:
    """
    Kéo đầy đủ 4 phần (BALANCE_SHEET, INCOME_STATEMENT, CASH_FLOW, NOTE) theo kỳ Năm
    (động đến năm kiểm toán mới nhất có trên hệ thống) cho 1 mã cổ phiếu.
    Chống cache poisoning: không ghi đè cache hợp lệ bằng dữ liệu rỗng khi API lỗi/mã sai.
    """
    sym = symbol.upper().strip()
    cache_file = _cache_path(sym)
    cached_data = _read_cache_safe(cache_file)

    if cached_data is not None and not force_refresh:
        return cached_data

    result: dict[str, Any] = {
        "symbol": sym,
        "fetched_at": int(time.time()),
        "sections": {},
    }

    with requests.Session() as session:
        session.headers.update(HEADERS)

        for sec in SECTIONS:
            url = f"{BASE_URL}/{sym}/financial-statement?section={sec}"
            last_err: Exception | None = None
            for attempt in range(3):
                try:
                    resp = session.get(url, timeout=timeout)
                    # Không retry lãng phí với mã sai / không tồn tại
                    if resp.status_code in (400, 404):
                        last_err = requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
                        break
                    if resp.status_code == 429:
                        retry_after = resp.headers.get("Retry-After")
                        wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else (1.5 * (attempt + 1))
                        time.sleep(min(wait_s, 10.0))
                        last_err = requests.HTTPError("HTTP 429 Too Many Requests", response=resp)
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    data = payload.get("data", {}) if isinstance(payload, dict) else {}
                    result["sections"][sec] = {
                        "years": data.get("years", []),
                        "quarters": data.get("quarters", []),
                    }
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    time.sleep(0.6 * (attempt + 1))

            if last_err is not None:
                result["sections"][sec] = {"years": [], "quarters": [], "error": str(last_err)}

    if _has_valid_financials(result):
        _write_cache_atomic(cache_file, result)
        return result

    # Nếu force_refresh thất bại nhưng trước đó đã có cache tốt -> giữ lại cache tốt
    if cached_data is not None:
        return cached_data

    return result
