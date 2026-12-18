"""
In toàn bộ ánh xạ field -> titleVi của Vietcap IQ (BALANCE_SHEET, INCOME_STATEMENT, CASH_FLOW, NOTE)
và kiểm tra xem section=NOTE có trả về dữ liệu không.
"""
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Origin": "https://iq.vietcap.com.vn",
    "Referer": "https://iq.vietcap.com.vn/",
}


def dump_metrics(symbol: str = "KDH") -> None:
    url = f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{symbol}/financial-statement/metrics"
    data = requests.get(url, headers=HEADERS, timeout=15).json()["data"]

    for sec in ["BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"]:
        print(f"\n================ {sec} ({len(data[sec])}) ================")
        for item in data[sec]:
            print(f"{item['field']:8s} | {item['titleVi']}")

    # Kiểm tra NOTE có trả về số liệu cho năm không
    r_note = requests.get(
        f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{symbol}/financial-statement?section=NOTE",
        headers=HEADERS,
        timeout=15,
    )
    print(f"\n================ NOTE data status={r_note.status_code} ================")
    if r_note.status_code == 200:
        years = r_note.json().get("data", {}).get("years", [])
        print(f"NOTE years: {[y.get('yearReport') for y in years]}")
        # Lọc các mục NOTE liên quan đến trái phiếu, phải thu, tồn kho, lãi vay
        keywords = ["trái phiếu", "tiến độ", "dở dang", "liên quan", "dự phòng", "người mua", "lãi vay", "vay"]
        for item in data["NOTE"]:
            tv = item["titleVi"].lower()
            if any(k in tv for k in keywords):
                print(f"  {item['field']:8s} | {item['titleVi']}")


if __name__ == "__main__":
    dump_metrics("KDH")
