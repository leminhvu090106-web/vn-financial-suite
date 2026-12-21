"""
Cấu hình trung tâm cho dự án VN-Equity-Valuation (Data-driven).
Tự động kết nối tới Data Contract JSON xuất ra từ dự án VAS-Forensic-Risk.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
KNOWLEDGE_BASE_DIR = BASE_DIR / "knowledge_base"
DATA_ROOM_DIR = BASE_DIR / "data_room"

# Đường dẫn mặc định tới thư mục exports của VAS-Forensic-Risk (cùng nằm trên Desktop)
FORENSIC_BRIDGE_DIR = Path(
    os.environ.get("VAS_FORENSIC_BRIDGE_DIR")
    or str(BASE_DIR.parent / "VAS-Forensic-Risk" / "exports")
)
MAX_MARKET_DATA_AGE_DAYS = 7

SECTOR_REAL_ESTATE = "REAL_ESTATE_DEV"
SECTOR_CONSTRUCTION = "CONSTRUCTION"
SECTOR_BOT_INFRA = "BOT_INFRA"

# Các doanh nghiệp hạ tầng thu phí BOT (tài sản nặng, dòng tiền trạm thu phí dài hạn -> dùng SOTP + BOT DCF)
BOT_INFRA_SYMBOLS = {"HHV", "CII"}

SECTOR_LABELS = {
    SECTOR_REAL_ESTATE: "Bất động sản (Developers)",
    SECTOR_CONSTRUCTION: "Xây dựng (Contractors)",
    SECTOR_BOT_INFRA: "Hạ tầng & BOT thu phí (Concessions)",
}

# Tham số thị trường vĩ mô mặc định tại Việt Nam (có thể tùy chỉnh trên assumptions_staging.xlsx)
DEFAULT_RF_RATE = 0.032          # Lợi suất TPCP 10Y VN (~3.2%)
DEFAULT_ERP = 0.075              # Phần bù rủi ro vốn cổ phần VN (~7.5%)
DEFAULT_TAX_RATE = 0.20          # Thuế TNDN chuẩn VN (20%)
DEFAULT_TERMINAL_G = 0.03        # Tăng trưởng dài hạn (3.0%)


def discover_data_room_symbols() -> list[str]:
    """Tự động phát hiện toàn bộ mã đã có thư mục trong data_room/ (Data-driven, không hardcode)."""
    if not DATA_ROOM_DIR.exists():
        return []
    syms = [p.name.upper() for p in DATA_ROOM_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")]
    return sorted(syms)
