"""
Module đọc Data Contract JSON từ dự án VAS-Forensic-Risk (Bước 1 — Pre-Valuation Gate).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.config import BOT_INFRA_SYMBOLS, FORENSIC_BRIDGE_DIR, SECTOR_BOT_INFRA


def get_bridge_path(symbol: str, bridge_dir: Path = FORENSIC_BRIDGE_DIR) -> Path:
    return bridge_dir / f"forensic_gate_{symbol.upper().strip()}.json"


def load_forensic_contract(symbol: str, bridge_dir: Path = FORENSIC_BRIDGE_DIR) -> dict[str, Any]:
    """Đọc file JSON Data Contract chuẩn từ VAS-Forensic-Risk."""
    path = get_bridge_path(symbol, bridge_dir=bridge_dir)
    if not path.exists():
        raise FileNotFoundError(
            f"Chưa tìm thấy Data Contract tại {path}. "
            f"Hãy chạy scripts/export_forensic_bridge.py trong dự án VAS-Forensic-Risk trước."
        )
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    sym = symbol.upper().strip()
    data["forensic_sector"] = data.get("sector")
    if sym in BOT_INFRA_SYMBOLS:
        data["sector"] = SECTOR_BOT_INFRA
    return data


def list_available_bridge_symbols(bridge_dir: Path = FORENSIC_BRIDGE_DIR) -> list[str]:
    if not bridge_dir.exists():
        return []
    syms = []
    for p in bridge_dir.glob("forensic_gate_*.json"):
        sym = p.stem.replace("forensic_gate_", "").upper()
        if sym:
            syms.append(sym)
    return sorted(syms)
