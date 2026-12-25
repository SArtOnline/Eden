import pandas as pd, glob
for code in ["300085","002235","001330","idx_000300"]:
    for suf in ["qfq","none"]:
        p = f"data/kline/{code}_{suf}.csv"
        try:
            df = pd.read_csv(p, dtype={"date": str})
        except Exception:
            continue
        d = df[(df["date"] >= "2024-12-25") & (df["date"] <= "2025-01-20")]["date"].tolist()
        print(code, suf, len(df), "| 2024-12-25~2025-01-20:", d)
