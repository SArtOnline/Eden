import sys, time
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import probe as pb
path = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline\600519_qfq.csv"
t0 = time.time()
df = pb.read_ohlc(path)
r = pb.analyze(df, 10, 12, 27, 2026)
print("耗时 %.3fs ok=%s bars=%s 事件=%s" % (time.time()-t0, r["ok"], r["bars"], r.get("total_events")))
print("分位:", r["quant"], "均=%.2f 胜率=%.1f 仍跌=%.1f" % (r["avg"], r["win"], r["down_rate"]))
print("最好: %+0.2f%%  %s  [%s]" % (r["best"]["pct"], r["best"]["date"], r["best"]["strategy"]))
print("最坏: %+0.2f%%  %s  [%s]" % (r["worst"]["pct"], r["worst"]["date"], r["worst"]["strategy"]))
print("当前触发:", [(x["label"], x["date"], x["days_since"]) for x in r["triggered"]])
print("%-30s %5s %6s %6s %6s %7s %7s %s" % ("策略","样本","中位","均","胜率","最好","最差","最近"))
for row in r["rows"]:
    if not row.get("ok"):
        print("%-30s 无样本 (缺口%d 重叠%d 未完%d)" % (row["label"], row["skip_gap"], row["skip_overlap"], row["skip_tail"]))
        continue
    print("%-30s %5d %6.2f %6.2f %6.1f %7.2f %7.2f %s(%d日前)" % (
        row["label"], row["n"], row["median"], row["avg"], row["win"],
        row["best"], row["worst"], row["last_date"], row["days_since"]))
