"""
Lõi trích xuất Thuyết minh BCTC (Layer 2) dùng chung cho cả Web (app.py) và Batch Local.
- Sử dụng Google Gemini Files API + Structured Output (Pydantic).
- Luôn dọn file đã upload trên Gemini trong khối `finally`.
- Giữ nguyên 100% schema 8 cột của `data/layer2_notes.csv` và đơn vị chuẩn Tỷ VND.
"""
from __future__ import annotations

import base64
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# Model mặc định (có thể đổi bằng biến môi trường GEMINI_MODEL hoặc chọn trực tiếp trên giao diện web)
DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
FALLBACK_GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.5-flash-lite",
]

# Danh sách giá trị chuẩn khớp 100% với app.py và src/forensic_engine.py
AUDIT_QUALIFICATION_VALUES = (
    "",
    "Chấp nhận toàn phần",
    "Nhấn mạnh - Hoạt động liên tục",
    "Ngoại trừ",
    "Trái ngược",
    "Từ chối",
)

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

NUMERIC_FIELD_SPECS: list[tuple[str, str]] = [
    ("bonds_due_12m_bn", "Trái phiếu đáo hạn 12T (Tỷ VND)"),
    ("related_party_recv_bn", "Phải thu bên LQ / BCC (Tỷ VND)"),
    ("capitalized_interest_bn", "Lãi vay vốn hóa trong kỳ (Tỷ VND)"),
    ("restricted_cash_bn", "Tiền bị phong tỏa / ký quỹ (Tỷ VND)"),
    ("stalled_inventory_bn", "Tồn kho vướng pháp lý (Tỷ VND)"),
    ("verified_bcc_profit_bn", "Lợi nhuận BCC xác minh (Tỷ VND)"),
]

ConfidenceLevel = Literal["HIGH", "MEDIUM", "LOW"]
AuditQualificationEnum = Literal[
    "Chấp nhận toàn phần",
    "Nhấn mạnh - Hoạt động liên tục",
    "Ngoại trừ",
    "Trái ngược",
    "Từ chối",
    "Chưa xác định",
]

# Danh bạ trang Quan hệ cổ đông (IR) chính thức của 12 doanh nghiệp mẫu
IR_LINKS: dict[str, dict[str, str]] = {
    "NVL": {"name": "Novaland", "url": "https://www.novaland.com.vn/quan-he-dau-tu"},
    "HBC": {"name": "Xây dựng Hòa Bình", "url": "https://hbcg.vn/quan-he-co-dong"},
    "VHM": {"name": "Vinhomes", "url": "https://vinhomes.vn/vi/nha-dau-tu"},
    "KDH": {"name": "Nhà Khang Điền", "url": "https://www.khangdien.com.vn/quan-he-co-dong"},
    "CTD": {"name": "Coteccons", "url": "https://www.coteccons.vn/quan-he-co-dong/"},
    "NLG": {"name": "Đầu tư Nam Long", "url": "https://www.namlongvn.com/quan-he-nha-dau-tu/"},
    "PDR": {"name": "Phát Đạt", "url": "https://www.phatdat.com.vn/quan-he-co-dong/"},
    "DIG": {"name": "DIC Corp", "url": "https://www.dic.vn/quan-he-co-dong"},
    "VCG": {"name": "Vinaconex", "url": "https://vinaconex.com.vn/quan-he-co-dong"},
    "HHV": {"name": "Đèo Cả (HHV)", "url": "https://hhv.com.vn/quan-he-co-dong/"},
    "FCN": {"name": "FECON", "url": "https://fecon.com.vn/quan-he-co-dong/"},
    "CII": {"name": "CII", "url": "https://cii.com.vn/quan-he-co-dong/"},
}


class PdfDownloadError(RuntimeError):
    """Lỗi khi tải hoặc kiểm tra định dạng file PDF từ URL."""


class MetricExtraction(BaseModel):
    """Cấu trúc chuẩn cho từng chỉ tiêu số liệu Layer 2."""

    raw_value: Optional[float] = Field(
        default=None,
        description=(
            "Giá trị gốc đọc được từ bảng/đoạn Thuyết minh. "
            "Nếu Thuyết minh xác nhận DN không phát sinh thì trả 0.0; "
            "CHỈ trả null khi không tìm thấy thông tin trong tài liệu."
        ),
    )
    raw_unit: Optional[str] = Field(
        default=None,
        description="Đơn vị tính gốc ngay tại bảng/đoạn đó (VND, nghìn VND, triệu VND, tỷ VND).",
    )
    normalized_value: Optional[float] = Field(
        default=None,
        description="Giá trị đã quy đổi chuẩn sang Tỷ VND (số dương, làm tròn 2 chữ số thập phân).",
    )
    note_ref: Optional[str] = Field(
        default=None,
        description="Mục Thuyết minh chính xác (VD: 'Thuyết minh V.20 - Vay và nợ thuê tài chính').",
    )
    page_number: Optional[int] = Field(
        default=None,
        description="Số trang trong file PDF chứa số liệu.",
    )
    evidence_quote: Optional[str] = Field(
        default=None,
        description="Trích dẫn nguyên văn 1-2 dòng ngắn chứa số liệu để đối chiếu.",
    )
    confidence: ConfidenceLevel = Field(
        default="LOW",
        description="Mức độ tin cậy: HIGH, MEDIUM, hoặc LOW.",
    )


class Layer2ExtractionResult(BaseModel):
    """Kết quả bóc tách Structured Output đầy đủ cho 8 trường Layer 2."""

    bonds_due_12m_bn: MetricExtraction
    related_party_recv_bn: MetricExtraction
    capitalized_interest_bn: MetricExtraction
    restricted_cash_bn: MetricExtraction
    stalled_inventory_bn: MetricExtraction
    verified_bcc_profit_bn: MetricExtraction

    audit_qualification: AuditQualificationEnum = Field(
        default="Chưa xác định",
        description=(
            "Chọn ĐÚNG 1 trong các giá trị: 'Chấp nhận toàn phần', "
            "'Nhấn mạnh - Hoạt động liên tục', 'Ngoại trừ', 'Trái ngược', 'Từ chối', hoặc 'Chưa xác định'."
        ),
    )
    audit_note_ref: Optional[str] = Field(
        default=None,
        description="Tên công ty kiểm toán & mục Báo cáo kiểm toán độc lập.",
    )
    audit_page_number: Optional[int] = Field(
        default=None,
        description="Số trang Báo cáo kiểm toán độc lập trong file PDF.",
    )
    audit_evidence_quote: Optional[str] = Field(
        default=None,
        description="Trích dẫn ngắn 1-2 dòng nguyên văn ý kiến kiểm toán.",
    )
    audit_confidence: ConfidenceLevel = Field(
        default="LOW",
        description="Mức độ tin cậy của ý kiến kiểm toán.",
    )
    analyst_note: str = Field(
        default="",
        description="Tóm tắt 2-3 dòng tiếng Việt về các điểm trọng yếu: kiểm toán, dòng tiền, nợ/trái phiếu, dự án.",
    )


VAS_SYSTEM_PROMPT = """Bạn là chuyên gia kiểm toán pháp chứng (Forensic Accounting) chuyên sâu về Chuẩn mực Kế toán Việt Nam (VAS - Thông tư 200/2014/TT-BTC) cho ngành Bất động sản và Xây dựng/Hạ tầng.

NHIỆM VỤ: Đọc kỹ file PDF Báo cáo tài chính đính kèm và trích xuất CHÍNH XÁC 8 chỉ tiêu Layer 2 theo đúng cấu trúc JSON yêu cầu.

NGUYÊN TẮC BẮT BUỘC:
- Ưu tiên tuyệt đối số liệu trên **BCTC HỢP NHẤT đã KIỂM TOÁN** (Mẫu B01-DN/HN). Nếu file PDF thực chất là BCTC Riêng (Mẫu B01-DN), phải ghi rõ `[BCTC RIÊNG]` ở đầu `analyst_note`.
- Luôn lấy cột **Số cuối năm** (cho số dư CĐKT/Thuyết minh số dư) và **Năm nay / Phát sinh trong kỳ** (cho chi phí/thu nhập trong kỳ).
- Lưu ý định dạng số Việt Nam: BCTC Thông tư 200 thường dùng **dấu chấm (`.`) phân cách hàng nghìn** (VD: `1.234.567.890` = 1,234,567,890) và dấu phẩy (`,`) cho phần thập phân, trong khi báo cáo song ngữ Big4 dùng dấu phẩy (`,`) phân cách hàng nghìn. Số trong ngoặc đơn `(...)` là số âm.
- LUÔN kiểm tra **đơn vị tính gốc** ngay tại tiêu đề bảng/đoạn thuyết minh đó (`VND`, `1.000 VND` / `nghìn VND`, `1.000.000 VND` / `triệu VND`, `tỷ VND`) trước khi quy đổi sang **Tỷ VND**:
  + VND -> chia 1,000,000,000
  + nghìn VND / 1.000 VND -> chia 1,000,000
  + triệu VND / 1.000.000 VND -> chia 1,000
  + tỷ VND -> giữ nguyên
- Nếu Thuyết minh xác nhận doanh nghiệp KHÔNG phát sinh / số dư bằng 0 -> trả `raw_value = 0.0`, `normalized_value = 0.0`.
- CHỈ trả `raw_value = null`, `normalized_value = null` khi thực sự không tìm thấy thông tin trong tài liệu. Không bao giờ bịa đặt số liệu.
- Mọi chỉ tiêu phải có `note_ref`, `page_number`, và `evidence_quote` (trích dẫn nguyên văn 1-2 dòng ngắn) để người dùng đối chiếu trực tiếp.

QUY TẮC KẾ TOÁN VAS CHI TIẾT CHO TỪNG CHỈ TIÊU:
1. `bonds_due_12m_bn` (Trái phiếu đáo hạn 12 tháng):
   - Tổng dư nợ: Trái phiếu ngắn hạn + Trái phiếu dài hạn đến hạn trả trong 12 tháng + Trái phiếu quá hạn chưa thanh toán (trong Thuyết minh Vay và nợ thuê tài chính ngắn hạn).
   - TUYỆT ĐỐI KHÔNG cộng vay ngân hàng ngắn hạn vào đây. Không có dư nợ trái phiếu nào đến hạn trong 12 tháng -> ghi `0.0`.

2. `related_party_recv_bn` (Phải thu bên liên quan / BCC):
   - CHỈ lấy từ bảng **SỐ DƯ CUỐI KỲ** với các bên liên quan (TUYỆT ĐỐI KHÔNG lấy bảng Doanh số giao dịch phát sinh trong kỳ!).
   - Tổng phải thu từ các bên liên quan (gồm cả ngắn hạn và dài hạn: phải thu khách hàng, trả trước cho người bán, phải thu về cho vay, phải thu khác từ bên liên quan) CỘNG phải thu hợp tác đầu tư (BCC) trong Thuyết minh Phải thu khác.
   - BẮT BUỘC loại trừ trùng lặp nếu đối tác BCC đã nằm trong bảng số dư với các bên liên quan.

3. `capitalized_interest_bn` (Chi phí lãi vay vốn hóa trong kỳ):
   - CHỈ lấy chi phí lãi vay được vốn hóa **PHÁT SINH TRONG NĂM TÀI CHÍNH** (xem Thuyết minh Hàng tồn kho, Chi phí XDCB dở dang, hoặc Thuyết minh Chi phí tài chính).
   - TUYỆT ĐỐI KHÔNG lấy số dư lãi vay vốn hóa lũy kế nhiều năm.

4. `restricted_cash_bn` (Tiền bị phong tỏa / ký quỹ ngắn hạn):
   - CHỈ lấy tiền bị phong tỏa, hạn chế sử dụng, hoặc tiền gửi cầm cố/ký quỹ đang nằm TRONG **Tiền & tương đương tiền (Mã 110)** và **Đầu tư tài chính ngắn hạn (Mã 123)**.
   - TUYỆT ĐỐI KHÔNG cộng ký quỹ/ký cược dài hạn ở Tài sản dài hạn để tránh trừ kép vào Tiền khả dụng.

5. `stalled_inventory_bn` (Tồn kho dự án vướng pháp lý / chậm tiến độ):
   - CHỈ cộng giá trị Hàng tồn kho / Chi phí XDCB dở dang của các dự án được Thuyết minh hoặc Báo cáo kiểm toán nêu rõ là tạm dừng triển khai, chậm tiến độ kéo dài, vướng pháp lý / chưa hoàn thành tiền sử dụng đất, hoặc bị kiểm toán nhấn mạnh / ngoại trừ.
   - TUYỆT ĐỐI KHÔNG lấy toàn bộ Chi phí SXKD dở dang dài hạn của các dự án triển khai bình thường.
   - Chỉ tiêu này BẮT BUỘC gán `confidence` tối đa là `"MEDIUM"` (không được gán `"HIGH"`).

6. `verified_bcc_profit_bn` (Lợi nhuận BCC đã xác minh):
   - CHỈ lấy phần **LÃI** được chia từ hợp đồng hợp tác kinh doanh (BCC) nêu rõ trong Thuyết minh **Doanh thu hoạt động tài chính (Mã 21)**.
   - TUYỆT ĐỐI KHÔNG lấy doanh thu BCC đã hạch toán trong Doanh thu thuần (Mã 10) để tránh cộng kép vào Core EBIT; KHÔNG gộp lãi tiền gửi ngân hàng hay lãi thanh lý/chuyển nhượng công ty con (one-off). Nếu BCC bị lỗ hoặc không phát sinh -> ghi `0.0`.

7. `audit_qualification` (Ý kiến kiểm toán):
   - BẮT BUỘC chọn ĐÚNG 1 trong 6 giá trị chuỗi sau (chọn `"Chưa xác định"` nếu PDF không có trang Báo cáo kiểm toán):
     + `"Chấp nhận toàn phần"` (nếu kiểm toán chấp nhận toàn phần và KHÔNG nhấn mạnh vấn đề hoạt động liên tục — kể cả khi có đoạn nhấn mạnh thông thường như hồi tố, kiện tụng, chưa quyết toán thuế thì vẫn chọn giá trị này và ghi chi tiết vào `analyst_note`)
     + `"Nhấn mạnh - Hoạt động liên tục"` (CHỈ chọn khi kiểm toán có đoạn nhấn mạnh nghi ngờ đáng kể về khả năng hoạt động liên tục / going concern)
     + `"Ngoại trừ"` (ý kiến kiểm toán ngoại trừ)
     + `"Trái ngược"` (ý kiến kiểm toán trái ngược)
     + `"Từ chối"` (từ chối đưa ra ý kiến)

8. `analyst_note`:
   - Tóm tắt súc tích 2-3 dòng bằng tiếng Việt gồm: tên đơn vị kiểm toán, ý kiến kiểm toán, điểm trọng yếu về dòng tiền, nợ trái phiếu và dự án/tài sản nổi bật.
"""


def _base_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def get_gemini_api_key(explicit_key: str | None = None) -> str | None:
    """Đọc GEMINI_API_KEY theo thứ tự: tham số -> st.secrets (Cloud) -> .env / env (Local)."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()

    # 1. Thử đọc từ Streamlit secrets nếu đang chạy trong Streamlit
    try:
        import streamlit as st

        if "GEMINI_API_KEY" in st.secrets:
            val = str(st.secrets["GEMINI_API_KEY"]).strip()
            if val:
                return val
    except Exception:
        pass

    # 2. Đọc từ file .env ở thư mục gốc dự án hoặc biến môi trường hệ thống
    load_dotenv(_base_dir() / ".env", override=False)
    env_val = os.getenv("GEMINI_API_KEY", "").strip()
    return env_val or None


def list_available_gemini_models(api_key: str | None = None) -> list[str]:
    """Tự động lấy danh sách model Gemini hỗ trợ generateContent khả dụng trên API Key hiện tại."""
    key = get_gemini_api_key(api_key)
    if not key:
        return list(FALLBACK_GEMINI_MODELS)
    try:
        from google import genai

        client = genai.Client(api_key=key)
        found: list[str] = []
        for m in client.models.list():
            name = str(getattr(m, "name", "") or "").replace("models/", "").strip()
            actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            if not name.startswith("gemini-"):
                continue
            # Loại bỏ các model chuyên biệt (embedding, imagen, audio-only, tts, robotics...)
            low = name.lower()
            if any(skip in low for skip in ("embedding", "imagen", "tts", "audio", "live", "veo", "aqa", "robotics", "computer-use")):
                continue
            if actions and not any("generatecontent" in str(a).lower() for a in actions):
                continue
            if name not in found:
                found.append(name)

        if not found:
            return list(FALLBACK_GEMINI_MODELS)

        # Sắp xếp ưu tiên các model mới nhất (phiên bản cao lên trước), giữ default ở đầu nếu có
        found.sort(reverse=True)
        if DEFAULT_GEMINI_MODEL in found:
            found.remove(DEFAULT_GEMINI_MODEL)
            found.insert(0, DEFAULT_GEMINI_MODEL)
        return found
    except Exception:
        return list(FALLBACK_GEMINI_MODELS)


def is_valid_pdf_bytes(data: bytes) -> bool:
    """Kiểm tra 4 byte đầu có đúng định dạng %PDF không."""
    return bool(data) and len(data) >= 4 and data[:4] == b"%PDF"


MAX_PDF_DOWNLOAD_BYTES = 50 * 1024 * 1024  # 50 MB (khớp giới hạn Gemini Files API & chống OOM trên Cloud)


def download_pdf_from_url(url: str, timeout: int = 30, max_bytes: int = MAX_PDF_DOWNLOAD_BYTES) -> bytes:
    """
    Tải trực tiếp file PDF từ URL bằng stream có giới hạn dung lượng (50 MB),
    kiểm tra 4 byte đầu %PDF. Phát hiện rõ lỗi 403/Cloudflare hoặc file nén .zip/.rar.
    """
    clean_url = (url or "").strip()
    if not clean_url or not clean_url.lower().startswith(("http://", "https://")):
        raise PdfDownloadError("Link PDF không hợp lệ. Vui lòng dán link bắt đầu bằng http:// hoặc https://.")

    lower_url = clean_url.lower().split("?")[0]
    if lower_url.endswith((".zip", ".rar", ".7z")):
        raise PdfDownloadError(
            "Link trỏ tới file nén (.zip/.rar/.7z), không phải file PDF trực tiếp. "
            "Vui lòng tải về giải nén rồi dùng mục 'Upload file PDF thủ công'."
        )

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,application/octet-stream,*/*;q=0.8",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    try:
        with requests.get(clean_url, headers=headers, timeout=timeout, allow_redirects=True, stream=True) as resp:
            if resp.status_code in (401, 403, 429, 503):
                raise PdfDownloadError(
                    f"Trang web chặn tải tự động (HTTP {resp.status_code} — có thể do tường lửa/Cloudflare). "
                    "Vui lòng mở link bằng trình duyệt tải file PDF về máy rồi dùng mục 'Upload file PDF thủ công'."
                )
            if resp.status_code >= 400:
                raise PdfDownloadError(
                    f"Tải file thất bại (HTTP {resp.status_code}). Vui lòng kiểm tra lại link hoặc upload file PDF thủ công."
                )

            c_len = resp.headers.get("Content-Length")
            if c_len and c_len.isdigit() and int(c_len) > max_bytes:
                raise PdfDownloadError(
                    f"File PDF quá lớn ({int(c_len) / (1024*1024):.1f} MB > giới hạn {max_bytes // (1024*1024)} MB). "
                    "Vui lòng nén nhẹ hoặc cắt riêng phần BCTC + Thuyết minh rồi upload thủ công."
                )

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise PdfDownloadError(
                        f"File tải về vượt quá giới hạn {max_bytes // (1024*1024)} MB. "
                        "Vui lòng tải file về máy, cắt/nén nhẹ rồi upload thủ công."
                    )
                chunks.append(chunk)
            content = b"".join(chunks)
            ctype = resp.headers.get("Content-Type", "không rõ")
    except PdfDownloadError:
        raise
    except requests.Timeout as exc:
        raise PdfDownloadError(
            f"Quá thời gian tải ({timeout}s) từ đường link này. "
            "Vui lòng tải file PDF về máy rồi dùng mục 'Upload file PDF thủ công'."
        ) from exc
    except requests.RequestException as exc:
        raise PdfDownloadError(
            f"Không thể kết nối tới đường link PDF ({exc}). "
            "Vui lòng tải file PDF về máy rồi dùng mục 'Upload file PDF thủ công'."
        ) from exc

    if content[:4] == b"PK\x03\x04" or content[:4] == b"Rar!":
        raise PdfDownloadError(
            "Dữ liệu tải về là file nén (.zip/.rar), không phải PDF. "
            "Vui lòng tải về giải nén rồi dùng mục 'Upload file PDF thủ công'."
        )

    if not is_valid_pdf_bytes(content):
        raise PdfDownloadError(
            f"Đường link không trả về file PDF chuẩn (4 byte đầu không phải %PDF, Content-Type: {ctype} — "
            "có thể trang web yêu cầu xác nhận trình duyệt/Cloudflare hoặc là trang HTML). "
            "Vui lòng tải file PDF về máy rồi dùng mục 'Upload file PDF thủ công'."
        )

    return content


def _normalize_from_unit(raw_value: Optional[float], raw_unit: Optional[str]) -> Optional[float]:
    """Quy đổi chuẩn sang Tỷ VND theo đơn vị gốc (nhận diện cả '1.000 VND' và '1.000.000 VND')."""
    if raw_value is None:
        return None
    u = (raw_unit or "").strip().lower()
    if not u:
        return None
    if "tỷ" in u or "ty" in u or "billion" in u or u in ("bn", "b"):
        return round(float(raw_value), 2)
    if "1.000.000" in u or "1,000,000" in u or "triệu" in u or "trieu" in u or "million" in u or u in ("mn", "m"):
        return round(float(raw_value) / 1e3, 2)
    if "1.000" in u or "1,000" in u or "nghìn" in u or "nghin" in u or "ngàn" in u or "ngan" in u or "thousand" in u or u in ("k",):
        return round(float(raw_value) / 1e6, 2)
    if "vnd" in u or "đồng" in u or "dong" in u or u in ("đ", "d"):
        return round(float(raw_value) / 1e9, 2)
    return None


def _post_process_result(result: Layer2ExtractionResult) -> Layer2ExtractionResult:
    """Hậu xử lý chuẩn hóa, đối chiếu chéo đơn vị tính và thực thi các quy tắc cứng."""
    for field_name, _ in NUMERIC_FIELD_SPECS:
        metric: MetricExtraction = getattr(result, field_name)
        py_norm = _normalize_from_unit(metric.raw_value, metric.raw_unit)

        if py_norm is not None:
            if metric.normalized_value is None:
                metric.normalized_value = py_norm
            else:
                llm_val = float(metric.normalized_value)
                denom = max(abs(py_norm), 0.1)
                rel_diff = abs(llm_val - py_norm) / denom
                if rel_diff > 0.05:
                    metric.normalized_value = py_norm
                    if rel_diff > 0.50:
                        metric.confidence = "LOW"
                    elif metric.confidence == "HIGH":
                        metric.confidence = "MEDIUM"

        if metric.normalized_value is not None:
            val = float(metric.normalized_value)
            if field_name == "verified_bcc_profit_bn":
                metric.normalized_value = round(max(0.0, val), 2)
            else:
                metric.normalized_value = round(abs(val), 2)

    # Quy tắc cứng: stalled_inventory_bn tối đa confidence = MEDIUM
    if result.stalled_inventory_bn.confidence == "HIGH":
        result.stalled_inventory_bn.confidence = "MEDIUM"

    # Đảm bảo audit_qualification nằm trong tập giá trị chuẩn của app.py (quy đổi 'Chưa xác định' -> '')
    if result.audit_qualification == "Chưa xác định" or result.audit_qualification not in AUDIT_QUALIFICATION_VALUES:
        result.audit_qualification = ""

    return result


def extract_layer2_from_pdf(
    pdf_source: Path | str | bytes,
    symbol: str,
    year: int,
    api_key: str | None = None,
    model_name: str = DEFAULT_GEMINI_MODEL,
    status_callback: Callable[[str], None] | None = None,
) -> Layer2ExtractionResult:
    """
    Trích xuất 8 chỉ tiêu Layer 2 từ file PDF BCTC bằng Gemini Files API + Structured Output.
    Hỗ trợ cả đường dẫn file (Path/str) lẫn nội dung bytes.
    """
    def _notify(msg: str) -> None:
        if status_callback:
            status_callback(msg)

    key = get_gemini_api_key(api_key)
    if not key:
        raise ValueError(
            "Chưa tìm thấy GEMINI_API_KEY. Hãy cấu hình GEMINI_API_KEY trong Streamlit Secrets (khi chạy Cloud) "
            "hoặc file .env / biến môi trường hệ thống (khi chạy Local)."
        )

    from google import genai
    from google.genai import types

    temp_path: Path | None = None
    try:
        if isinstance(pdf_source, (bytes, bytearray)):
            raw_bytes = bytes(pdf_source)
            if not is_valid_pdf_bytes(raw_bytes):
                raise PdfDownloadError("File tải lên không đúng định dạng PDF chuẩn (4 byte đầu không phải %PDF).")
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(raw_bytes)
                temp_path = Path(tmp.name)
            upload_path = temp_path
        else:
            upload_path = Path(pdf_source)
            if not upload_path.exists():
                raise FileNotFoundError(f"Không tìm thấy file PDF: {upload_path}")
            with upload_path.open("rb") as f:
                header = f.read(4)
            if not is_valid_pdf_bytes(header):
                raise PdfDownloadError(f"File '{upload_path.name}' không đúng định dạng PDF chuẩn (%PDF).")

        client = genai.Client(api_key=key)
        uploaded_file = None

        try:
            _notify(f"Đang tải file PDF lên Gemini Files API ({upload_path.stat().st_size / (1024*1024):.1f} MB)...")
            uploaded_file = client.files.upload(
                file=str(upload_path),
                config={"mime_type": "application/pdf"},
            )

            # Chờ file ở trạng thái ACTIVE (đặc biệt với PDF BCTC nhiều trang)
            wait_sec = 0
            while getattr(uploaded_file, "state", None) and str(uploaded_file.state).endswith("PROCESSING"):
                if wait_sec >= 120:
                    raise TimeoutError("Gemini Files API xử lý file PDF quá lâu (>120s).")
                time.sleep(2)
                wait_sec += 2
                uploaded_file = client.files.get(name=uploaded_file.name)

            if getattr(uploaded_file, "state", None) and str(uploaded_file.state).endswith("FAILED"):
                raise RuntimeError("Gemini Files API báo lỗi khi đọc file PDF này.")

            _notify(f"Đang đọc Thuyết minh BCTC & phân tích chuẩn VAS ({model_name}) cho {symbol.upper()} năm {year}...")
            user_prompt = (
                f"Hãy phân tích file PDF Báo cáo tài chính của doanh nghiệp mã **{symbol.upper()}** "
                f"cho năm tài chính **{year}**.\n"
                "Trích xuất đầy đủ 8 chỉ tiêu Layer 2 theo đúng quy tắc kế toán VAS đã hướng dẫn, "
                "kèm số trang, mục Thuyết minh và trích dẫn nguyên văn ngắn gọn cho từng con số."
            )

            response = None
            last_gen_err: Exception | None = None
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=[uploaded_file, user_prompt],
                        config=types.GenerateContentConfig(
                            system_instruction=VAS_SYSTEM_PROMPT,
                            response_mime_type="application/json",
                            response_schema=Layer2ExtractionResult,
                            temperature=0.0,
                        ),
                    )
                    last_gen_err = None
                    break
                except Exception as exc:
                    last_gen_err = exc
                    err_str = str(exc)
                    if any(code in err_str for code in ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE")) and attempt < 2:
                        wait_s = 3 * (attempt + 1)
                        _notify(f"Gemini tạm bận/quá tải ({attempt + 1}/2), tự thử lại sau {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                    raise

            if last_gen_err is not None or response is None:
                raise RuntimeError(f"Không nhận được phản hồi từ Gemini: {last_gen_err}")

            if getattr(response, "parsed", None) is not None and isinstance(response.parsed, Layer2ExtractionResult):
                parsed = response.parsed
            elif getattr(response, "text", None):
                parsed = Layer2ExtractionResult.model_validate_json(response.text)
            else:
                raise RuntimeError("Gemini trả về phản hồi rỗng (có thể bị giới hạn an toàn hoặc lỗi đọc PDF).")

            return _post_process_result(parsed)
        finally:
            if uploaded_file is not None:
                _notify("Đang dọn dẹp file PDF tạm trên Gemini Files API...")
                try:
                    client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass
    finally:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass


def extraction_to_csv_row(result: Layer2ExtractionResult, symbol: str, year: int) -> dict[str, Any]:
    """Chuyển kết quả trích xuất thành đúng 1 dòng 10 cột chuẩn của layer2_notes.csv."""
    return {
        "symbol": symbol.upper().strip(),
        "year": int(year),
        "bonds_due_12m_bn": result.bonds_due_12m_bn.normalized_value,
        "related_party_recv_bn": result.related_party_recv_bn.normalized_value,
        "capitalized_interest_bn": result.capitalized_interest_bn.normalized_value,
        "restricted_cash_bn": result.restricted_cash_bn.normalized_value,
        "stalled_inventory_bn": result.stalled_inventory_bn.normalized_value,
        "verified_bcc_profit_bn": result.verified_bcc_profit_bn.normalized_value,
        "audit_qualification": result.audit_qualification,
        "analyst_note": result.analyst_note.strip(),
    }


def extraction_to_staging_row(
    result: Layer2ExtractionResult,
    symbol: str,
    year: int,
    source_file: str = "",
) -> dict[str, Any]:
    """Chuyển kết quả thành dòng phẳng đầy đủ cột đối chiếu cho layer2_staging.csv."""
    row: dict[str, Any] = {
        "symbol": symbol.upper().strip(),
        "year": int(year),
        "source_file": source_file,
    }
    for field_name, _ in NUMERIC_FIELD_SPECS:
        m: MetricExtraction = getattr(result, field_name)
        row[field_name] = m.normalized_value
        row[f"{field_name}__raw_value"] = m.raw_value
        row[f"{field_name}__raw_unit"] = m.raw_unit or ""
        row[f"{field_name}__note_ref"] = m.note_ref or ""
        row[f"{field_name}__page"] = m.page_number
        row[f"{field_name}__confidence"] = m.confidence
        row[f"{field_name}__evidence"] = m.evidence_quote or ""

    row["audit_qualification"] = result.audit_qualification
    row["audit__note_ref"] = result.audit_note_ref or ""
    row["audit__page"] = result.audit_page_number
    row["audit__confidence"] = result.audit_confidence
    row["audit__evidence"] = result.audit_evidence_quote or ""
    row["analyst_note"] = result.analyst_note.strip()
    return row


def get_github_sync_config() -> dict[str, str] | None:
    """Đọc cấu hình GITHUB_TOKEN & GITHUB_REPO từ st.secrets (nếu có)."""
    token = ""
    repo = ""
    branch = "main"
    file_path = "VAS-Forensic-Risk/data/layer2_notes.csv"
    try:
        import streamlit as st

        if "GITHUB_TOKEN" in st.secrets and "GITHUB_REPO" in st.secrets:
            token = str(st.secrets["GITHUB_TOKEN"]).strip()
            repo = str(st.secrets["GITHUB_REPO"]).strip()
            branch = str(st.secrets.get("GITHUB_BRANCH", "main")).strip() or "main"
            file_path = str(st.secrets.get("GITHUB_LAYER2_PATH", file_path)).strip() or file_path
    except Exception:
        pass

    if not token or not repo:
        return None
    return {"token": token, "repo": repo, "branch": branch, "file_path": file_path}


def commit_csv_to_github(
    csv_text: str,
    commit_message: str,
    config: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Commit trực tiếp nội dung layer2_notes.csv lên GitHub qua Contents API."""
    cfg = config or get_github_sync_config()
    if not cfg:
        return False, "Chưa cấu hình GITHUB_TOKEN và GITHUB_REPO trong Streamlit Secrets."

    api_url = f"https://api.github.com/repos/{cfg['repo']}/contents/{cfg['file_path']}"
    headers = {
        "Authorization": f"Bearer {cfg['token']}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    clean_csv = (csv_text or "").lstrip("\ufeff")
    encoded_b64 = base64.b64encode(clean_csv.encode("utf-8-sig")).decode("ascii")

    try:
        for attempt in range(2):
            sha: str | None = None
            r_get = requests.get(api_url, headers=headers, params={"ref": cfg["branch"]}, timeout=15)
            if r_get.status_code == 200:
                sha = r_get.json().get("sha")
            elif r_get.status_code != 404:
                return False, f"Lỗi đọc file trên GitHub (HTTP {r_get.status_code}): {r_get.text[:200]}"

            payload: dict[str, Any] = {
                "message": commit_message,
                "content": encoded_b64,
                "branch": cfg["branch"],
            }
            if sha:
                payload["sha"] = sha

            r_put = requests.put(api_url, headers=headers, json=payload, timeout=20)
            if r_put.status_code in (200, 201):
                return True, f"Đã tự động commit cập nhật `{cfg['file_path']}` lên GitHub (`{cfg['repo']}`)."
            if r_put.status_code == 409 and attempt == 0:
                time.sleep(0.5)
                continue
            return False, f"Lỗi commit lên GitHub (HTTP {r_put.status_code}): {r_put.text[:200]}"
        return False, "Lỗi xung đột phiên bản (HTTP 409) khi commit lên GitHub."
    except requests.RequestException as exc:
        return False, f"Lỗi kết nối GitHub API: {exc}"
