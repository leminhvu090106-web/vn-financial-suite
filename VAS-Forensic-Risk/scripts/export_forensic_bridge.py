"""
Xuất toàn bộ Data Contract JSON (exports/forensic_gate_<SYMBOL>.json) cho 12 mã mẫu
để làm đầu vào tự động cho Bước 1 (Pre-Valuation Gate) của dự án VN-Equity-Valuation.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.bridge_exporter import export_forensic_contract
from src.config import UNIVERSE


def main() -> None:
    for sym in UNIVERSE:
        path = export_forensic_contract(sym)
        print(f"[OK] Exported Data Contract: {path.name}")


if __name__ == "__main__":
    main()
