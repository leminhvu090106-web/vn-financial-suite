# VAS-Forensic-Risk

Hệ thống **Kế toán điều tra (Forensic Accounting) & Cảnh báo Rủi ro BCTC** theo chuẩn **VAS (Thông tư 200)**, kiểm chứng đối xứng trên 12 doanh nghiệp Bất động sản và Xây dựng/Hạ tầng trên HOSE (`2019 – năm kiểm toán mới nhất`).

## 1. Tính năng chính
- **Tách riêng 2 bộ chấm điểm ngành (0 – 100 điểm)**:
  - **Bất động sản** (`VHM, KDH, NLG, NVL, PDR, DIG`): Thanh khoản & nợ ngắn hạn, Lãi vay thực chi (bắt lãi vay vốn hóa), CFO/LNST trượt 3 năm, Tồn kho dự án vs Người mua trả tiền trước, Phải thu khác / BCC.
  - **Xây dựng & Hạ tầng** (`CTD, VCG, HHV, HBC, FCN, CII`): Tỷ trọng phải thu & DSO, Chất lượng dòng tiền, Đòn bẩy & trả lãi thực chi, Biên lợi nhuận gộp.
- **Mô hình định lượng & Layer 2 Thuyết minh**: Beneish M-Score (tham chiếu VAS), Altman Z''-Score (Emerging Markets), và bảng bổ sung Thuyết minh BCTC (`data/notes/notes_override.csv`).
- **Web Dashboard tương tác (`app.py`)**:
  - Bản đồ nhiệt (Heatmap) 12 mã đối xứng theo năm, biểu đồ Plotly chuỗi thời gian, danh sách Red Flags tiếng Việt.
  - **Tra cứu mã cổ phiếu bất kỳ** trên HOSE/HNX/UPCoM (nhập mã + chọn Profile ngành để tự động kéo BCTC từ Vietcap IQ, chấm điểm & xuất báo cáo).
  - **Phân rã điểm rủi ro theo 5 nhóm tiêu chí** (biểu đồ + bảng chỉ số cấu thành) giúp dễ dàng kiểm chứng và tinh chỉnh ngưỡng.
  - Trình chỉnh sửa Thuyết minh Layer 2 trực tiếp trên web.
- **Xuất báo cáo một chạm**:
  - **Excel (`.xlsx`)**: 5 sheet (*Tổng quan 12 mã*, *Chỉ số Forensic*, *Phân rã điểm*, *Red Flags*, *BCTC chuẩn hóa VAS*).
  - **PDF (`.pdf`)**: Phiếu thẩm định rủi ro doanh nghiệp chuẩn A4 (có bảng phân rã điểm & hỗ trợ đầy đủ tiếng Việt có dấu).

## 2. Cách chạy nhanh (Windows PowerShell)

Di chuyển vào thư mục dự án:
```powershell
cd "C:\Users\Le Minh Vu\Desktop\VAS-Forensic-Risk"
```

### Mở Web Dashboard (Streamlit)
```powershell
.\.venv\Scripts\streamlit.exe run app.py
```
Trình duyệt sẽ tự mở tại `http://localhost:8501`.

### Chạy kiểm chứng nhanh trên Terminal (CLI)
```powershell
.\.venv\Scripts\python.exe scripts\run_backtest_12.py
```

### Chạy bộ kiểm thử tự động (Exporter & Dashboard)
```powershell
.\.venv\Scripts\python.exe scripts\verify_app.py
```

## 3. Cài lại môi trường (nếu chuyển máy mới)
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

## 4. Cấu trúc thư mục
```text
VAS-Forensic-Risk/
├── app.py                     # Web Dashboard Streamlit + nút xuất Excel & PDF
├── requirements.txt           # Danh sách thư viện Python
├── README.md                  # Hướng dẫn sử dụng
├── data/
│   ├── raw/                   # Cache BCTC 12 mã từ Vietcap IQ (*_vci.json)
│   └── notes/
│       └── notes_override.csv # Dữ liệu Layer 2 bổ sung từ Thuyết minh BCTC
├── src/
│   ├── config.py              # Cấu hình 12 mã & ngưỡng tham chiếu
│   ├── data_fetcher.py        # Kéo & cache BCTC từ Vietcap IQ
│   ├── vas_mapper.py          # Chuẩn hóa BCTC sang chuẩn VAS (Tỷ VND)
│   ├── forensic_engine.py     # Lõi tính chỉ số, chấm điểm 0-100 & Red Flags
│   └── exporter.py            # Xuất báo cáo Excel (.xlsx) & PDF (.pdf)
└── scripts/
    ├── run_backtest_12.py     # Chạy ma trận kiểm chứng 12 mã ra terminal
    ├── verify_app.py          # Kiểm thử tự động Exporter & Dashboard
    └── dump_vas_fields.py     # Tra cứu ánh xạ mã trường Vietcap IQ
```
