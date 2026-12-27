import sys
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import seasonal as sea, luck as lk
base = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline\%s_qfq.csv"
for code in ("600501", "300525", "600036"):
    df = lk.read_close(base % code)
    a = sea.seasonal_stats(df, 12, 27, 0, 3, this_year=2026)   # 自选股抽签口径
    b = lk.analyze(df, 12, 27, 0, 3, 2026)                     # 批量好运股口径
    same = (a["n"] == b["n"] and a["median_hold"] == b["median_hold"]
            and a["avg_hold"] == b["avg_hold"] and a["win_rate"] == b["win_rate"])
    print(code, "一致" if same else "不一致",
          "| n=%s 中位=%s 均=%s 胜率=%s 签=%s" % (a["n"], a["median_hold"], a["avg_hold"], a["win_rate"], a["sign"]["label"]))
    if not same:
        print("  抽签:", a["n"], a["median_hold"], a["avg_hold"], a["win_rate"])
        print("  好运:", b["n"], b["median_hold"], b["avg_hold"], b["win_rate"])
