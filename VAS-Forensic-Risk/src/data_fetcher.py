"""
Module kéo dữ liệu BCTC chuẩn VAS (CĐKT, KQKD, LCTT, Thuyết minh) động đến năm mới nhất
từ nguồn công khai Vietcap IQ, kèm cơ chế cache nội bộ trong data/raw/.
"""
from __future__ import annotations

import json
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
    RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
    return RAW_DATA_DIR / f"{symbol.upper()}_vci.json"


def fetch_company_financials(
    symbol: str,
    force_refresh: bool = False,
    timeout: int = 20,
) -> dict[str, Any]:
    """
    Kéo đầy đủ 4 phần (BALANCE_SHEET, INCOME_STATEMENT, CASH_FLOW, NOTE) theo kỳ Năm
    (động đến năm kiểm toán mới nhất có trên hệ thống) cho 1 mã cổ phiếu.
    """
    sym = symbol.upper().strip()
    cache_file = _cache_path(sym)

    if cache_file.exists() and not force_refresh:
        with cache_file.open("r", encoding="utf-8") as f:
            return json.load(f)

    result: dict[str, Any] = {
        "symbol": sym,
        "fetched_at": int(time.time()),
        "sections": {},
    }

    session = requests.Session()
    session.headers.update(HEADERS)

    for sec in SECTIONS:
        url = f"{BASE_URL}/{sym}/financial-statement?section={sec}"
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = session.get(url, timeout=timeout)
                resp.raise_for_status()
                payload = resp.json()
                data = payload.get("data", {}) if isinstance(payload, dict) else {}
                # Lưu cả 'years' (MVP) và 'quarters' (sẵn sàng mở rộng Pha 2 TTM)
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

    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)

    return result
