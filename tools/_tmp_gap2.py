import sys
sys.path.insert(0, ".")
from ashare import datasource as ds
df = ds.get_kline("300085", "2024-07-03", "2026-12-20", adjust="qfq")
dates = [str(x) for x in df["date"].tolist()]
w = [d for d in dates if "2024-12-20" <= d <= "2025-01-20"]
print(len(df), w)
import collections
# 找出所有相邻间隔 > 1 的日历缺口
from datetime import date
def dd(s): return date(int(s[:4]), int(s[5:7]), int(s[8:10]))
gaps = [(dates[i-1], dates[i]) for i in range(1, len(dates)) if (dd(dates[i]) - dd(dates[i-1])).days > 3]
print("gaps>3天:", gaps[:20])
