# VN-Equity-Valuation

Hệ thống **Định giá Cổ phiếu Chuyên biệt Ngành Bất động sản & Xây dựng tại Việt Nam**, kết nối trực tiếp với cổng lọc rủi ro kế toán **`VAS-Forensic-Risk`** qua chuẩn giao tiếp **Data Contract JSON**.

## 1. Kiến trúc 3 bước chuẩn Institutional
1. **Bước 1 — Pre-Valuation Gate (`VAS-Forensic-Risk/exports/forensic_gate_<SYMBOL>.json`)**:
   - Đọc tự động `forensic_score`, `distressed_flag`, `forensic_risk_premium_bps` (cộng vào WACC/Ke), `asset_haircuts` (khấu trừ bảo thủ Hàng tồn kho & Phải thu) và các biến kế toán động kỳ Quý mới nhất.
2. **Bước 2 — Data Room 2 tầng & Non-destructive Delta Sync (`assumptions_staging.xlsx`)**:
   - `knowledge_base/`: chính sách vĩ mô, bảng giá đất tham chiếu, khung lý thuyết TCDN (từ Google Drive).
   - `data_room/<MÃ_CP>/`: hồ sơ riêng từng doanh nghiệp (`raw_docs/`, `market_live.json`, `assumptions_staging.xlsx`).
   - **Cơ chế không ghi đè (`Locked_Value` vs `AI_Proposed_Value`)**: Script `sync_api_data.py` chỉ ghi vào `AI_Proposed_Value` (`DRAFT` / `UPDATE_AVAILABLE`). Valuation Engine **chỉ tính trên `Locked_Value`** sau khi người dùng duyệt khóa.
3. **Bước 3 — Valuation Engine tách biệt 2 ngành (`0 gọi API`)**:
   - **Bất động sản (`REAL_ESTATE_DEV`)**: **RNAV + Project-level DCF** theo từng dự án + Ma trận độ nhạy (`WACC × ASP`).
   - **Xây dựng (`CONSTRUCTION`)**: **Blended Valuation** (`40% Normalized FCFF + 30% Adjusted P/B sau Haircut + 30% EV/EBITDA`) + **Backlog Coverage** + Ma trận độ nhạy (`WACC × Biên EBITDA`).

## 2. Nguyên tắc vận hành Data Room (Mô hình phễu)
- **Tầng quét rộng (`VAS-Forensic-Risk`)**: Sàng lọc diện rộng 12+ mã cổ phiếu BĐS & Xây dựng để loại bỏ sớm các doanh nghiệp có rủi ro thanh khoản / kế toán (`Distressed`).
- **Tầng làm sâu (`VN-Equity-Valuation`)**: Chỉ tập trung duy trì Data Room sâu cho **2–4 mã đã vượt qua cổng lọc** (hiện tại: **`KDH`**, **`CTD`**; mở rộng tiếp **`NLG`**, **`VCG`**) để tránh quá tải cập nhật thủ công các tài liệu pháp lý, quỹ đất và Backlog.
- Kiến trúc vẫn hoàn toàn Data-driven: khi muốn thêm mã qua cổng lọc (VD: `NLG`), chỉ cần tạo thư mục `data_room/NLG/raw_docs/` và chạy `python src/sync_api_data.py NLG` mà không cần sửa code lõi.

## 3. Lệnh chạy nhanh (Windows PowerShell)
```powershell
cd "C:\Users\Le Minh Vu\Desktop\VN-Equity-Valuation"
# Đồng bộ API_LIVE & Delta Sync cho KDH, CTD
& "..\VAS-Forensic-Risk\.venv\Scripts\python.exe" src\sync_api_data.py KDH CTD

# Mở Web Dashboard Định giá (cổng 8502, không đụng cổng 8501 của VAS-Forensic-Risk)
& "..\VAS-Forensic-Risk\.venv\Scripts\streamlit.exe" run app.py --server.port 8502
```
