# VN Financial Suite (VAS-Forensic-Risk & VN-Equity-Valuation)

Kho mã nguồn deploy lên **Streamlit Community Cloud** cho 2 ứng dụng web:

1. **VAS-Forensic-Risk** (Cảnh báo rủi ro BCTC):
   - Main file path: `VAS-Forensic-Risk/app.py`
2. **VN-Equity-Valuation** (Định giá cổ phiếu BĐS & Xây dựng):
   - Main file path: `VN-Equity-Valuation/app.py`

Hai ứng dụng được đặt chung 1 repository để `VN-Equity-Valuation` đọc trực tiếp Data Contract JSON từ `../VAS-Forensic-Risk/exports/`.
