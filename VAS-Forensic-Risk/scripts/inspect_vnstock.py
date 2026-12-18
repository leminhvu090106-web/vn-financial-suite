"""
Script khảo sát cấu trúc cột BCTC VAS thực tế trả về từ vnstock (nguồn VCI / TCBS)
cho mã đại diện BĐS (KDH) và Xây dựng (CTD).
"""
import sys
from vnstock import Finance


def inspect_symbol(symbol: str, source: str = "VCI") -> None:
    print(f"\n================ {symbol} (source={source}) ================")
    fin = Finance(symbol=symbol, source=source)

    for name, fn in [
        ("balance_sheet", fin.balance_sheet),
        ("income_statement", fin.income_statement),
        ("cash_flow", fin.cash_flow),
    ]:
        try:
            df = fn(period="year", lang="vi", dropna=False)
            print(f"\n--- {name} | shape={df.shape} ---")
            if "Năm" in df.columns:
                print("Years:", df["Năm"].tolist()[:10])
            elif "yearReport" in df.columns:
                print("Years:", df["yearReport"].tolist()[:10])
            print("Columns:")
            for idx, col in enumerate(df.columns):
                print(f"  [{idx:02d}] {col}")
        except Exception as exc:
            print(f"ERROR {name} ({source}): {exc}")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "VCI"
    inspect_symbol("KDH", src)
    inspect_symbol("CTD", src)
