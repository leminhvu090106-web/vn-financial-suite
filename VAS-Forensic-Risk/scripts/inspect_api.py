"""
Khảo sát trực tiếp REST API & GraphQL công khai của Vietcap IQ / CafeF / Simplize
để lấy đầy đủ BCTC chuẩn VAS (CĐKT, KQKD, LCTT) động đến năm kiểm toán mới nhất.
"""
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
    "Origin": "https://iq.vietcap.com.vn",
    "Referer": "https://iq.vietcap.com.vn/",
}


def test_vci_iq(symbol: str = "KDH") -> None:
    print(f"\n=== TEST VIETCAP IQ REST ({symbol}) ===")
    # 1. Lấy danh mục chỉ tiêu VAS (metrics)
    url_metrics = f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{symbol}/financial-statement/metrics"
    try:
        r = requests.get(url_metrics, headers=HEADERS, timeout=15)
        print(f"metrics status={r.status_code}")
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and "data" in data:
                d = data["data"]
                print("  metric sections:", list(d.keys()) if isinstance(d, dict) else type(d))
                if isinstance(d, dict):
                    for k, v in d.items():
                        print(f"    {k}: {len(v)} items | sample={v[:2]}")
    except Exception as exc:
        print(f"  metrics error: {exc}")

    # 2. Lấy số liệu BCTC theo năm (section: BALANCE_SHEET, INCOME_STATEMENT, CASH_FLOW)
    for sec in ["BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"]:
        url = f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{symbol}/financial-statement?section={sec}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            print(f"{sec} status={r.status_code}")
            if r.status_code == 200:
                d = r.json().get("data", {})
                years = d.get("years", [])
                print(f"  years count={len(years)} | years={[row.get('yearReport') for row in years[:8]]}")
                if years:
                    print(f"  sample keys({len(years[0])}): {list(years[0].keys())[:15]}")
        except Exception as exc:
            print(f"  {sec} error: {exc}")


if __name__ == "__main__":
    test_vci_iq("KDH")
    test_vci_iq("CTD")
