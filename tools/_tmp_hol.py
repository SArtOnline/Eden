import sys, pandas as pd
sys.path.insert(0, ".")
from ashare import holidays as hl
df = pd.read_csv("data/kline/600519_qfq.csv")
df["date"] = df["date"].astype(str)
df = df[(df["date"] >= "2023-01-01") & (df["date"] <= "2026-12-31")].reset_index(drop=True)
for h in hl.find_holidays(df["date"].tolist()):
    print(h["label"], "| 休市", h["closed_start"], "~", h["closed_end"])
print("--- 分析 ---")
d = hl.analyze(df, 5, 5)
for r in d["holidays"]:
    print(f'{r["label"]:<12} 前5日 {r["pre_ret"]:>7} 首日 {r["gap_ret"]:>7} 后5日 {r["post_ret"]:>7} 跨节 {r["cross_ret"]:>7}  ({r["pre_date"]}->{r["post_date"]})')
print("missing:", d["missing"])
