"""
Cấu hình trung tâm cho hệ thống VAS-Forensic-Risk.
Tập trung 12 mã đối xứng (6 BĐS + 6 Xây dựng/Hạ tầng) trên HOSE,
lấy dữ liệu động từ năm 2019 đến năm kiểm toán mới nhất.
"""
from pathlib import Path

LAYER2_CSV_COLUMNS = [
    "symbol",
    "year",
    "bonds_due_12m_bn",
    "related_party_recv_bn",
    "capitalized_interest_bn",
    "restricted_cash_bn",
    "stalled_inventory_bn",
    "verified_bcc_profit_bn",
    "audit_qualification",
    "analyst_note",
]

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
NOTES_DATA_DIR = DATA_DIR / "notes"

START_YEAR = 2019  # Năm bắt đầu chuỗi kiểm chứng (năm kết thúc lấy động theo BCTC mới nhất)

SECTOR_REAL_ESTATE = "REAL_ESTATE"
SECTOR_CONSTRUCTION = "CONSTRUCTION"

SECTOR_LABELS = {
    SECTOR_REAL_ESTATE: "Bất động sản",
    SECTOR_CONSTRUCTION: "Xây dựng & Hạ tầng",
}

# Bộ 12 mã đối xứng kiểm chứng thực chiến tại thị trường Việt Nam
UNIVERSE = {
    # Nhóm BĐS lành mạnh / quản trị tài chính chặt
    "VHM": {"name": "Vinhomes", "sector": SECTOR_REAL_ESTATE, "cohort": "Benchmark (Lành mạnh)"},
    "KDH": {"name": "Nhà Khang Điền", "sector": SECTOR_REAL_ESTATE, "cohort": "Benchmark (Lành mạnh)"},
    "NLG": {"name": "Đầu tư Nam Long", "sector": SECTOR_REAL_ESTATE, "cohort": "Benchmark (Lành mạnh)"},
    # Nhóm BĐS chịu áp lực thanh khoản / đòn bẩy / chu kỳ
    "NVL": {"name": "Novaland", "sector": SECTOR_REAL_ESTATE, "cohort": "Stress Case (Áp lực)"},
    "PDR": {"name": "Phát Đạt", "sector": SECTOR_REAL_ESTATE, "cohort": "Stress Case (Áp lực)"},
    "DIG": {"name": "DIC Corp", "sector": SECTOR_REAL_ESTATE, "cohort": "Stress Case (Áp lực)"},
    # Nhóm Xây dựng & Hạ tầng đầu ngành / quản trị chặt
    "CTD": {"name": "Coteccons", "sector": SECTOR_CONSTRUCTION, "cohort": "Benchmark (Lành mạnh)"},
    "VCG": {"name": "Vinaconex", "sector": SECTOR_CONSTRUCTION, "cohort": "Benchmark (Lành mạnh)"},
    "HHV": {"name": "Đầu tư Hạ tầng Giao thông Đèo Cả", "sector": SECTOR_CONSTRUCTION, "cohort": "Benchmark (Lành mạnh)"},
    # Nhóm Xây dựng & Hạ tầng có áp lực phải thu / đòn bẩy cao
    "HBC": {"name": "Xây dựng Hòa Bình", "sector": SECTOR_CONSTRUCTION, "cohort": "Stress Case (Áp lực)"},
    "FCN": {"name": "FECON", "sector": SECTOR_CONSTRUCTION, "cohort": "Stress Case (Áp lực)"},
    "CII": {"name": "Đầu tư Hạ tầng Kỹ thuật TP.HCM", "sector": SECTOR_CONSTRUCTION, "cohort": "Stress Case (Áp lực)"},
}

# Ngưỡng tham chiếu định lượng chuẩn
BENEISH_THRESHOLD = -1.78  # > -1.78: nghi vấn thao túng lợi nhuận (tham chiếu có điều chỉnh VAS)
ALTMAN_ZPP_SAFE = 2.60     # > 2.60: Vùng an toàn (Altman Z''-Score cho thị trường mới nổi)
ALTMAN_ZPP_DISTRESS = 1.10 # < 1.10: Vùng rủi ro kiệt quệ tài chính
