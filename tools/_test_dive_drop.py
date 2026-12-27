import sys, os
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import dive as dv
base = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline"
for code in ("600501", "300525", "600036"):
    df = dv.read_close(os.path.join(base, code + "_qfq.csv"))
    a = dv.analyze(df, 3, 3, min_drop=0)
    b = dv.analyze(df, 3, 3, min_drop=5)
    c = dv.analyze(df, 3, 3, min_drop=10)
    print(code,
          "| 不筛 n=%s 中位=%s" % (a.get("n"), a.get("median_hold")),
          "| n>5%% n=%s 中位=%s 筛掉=%s" % (b.get("n"), b.get("median_hold"), b.get("drop_skip")),
          "| n>10%% n=%s 中位=%s 筛掉=%s" % (c.get("n") or c.get("msg"), c.get("median_hold"), c.get("drop_skip")))
# 反查：验证每条信号的跌幅确实超过阈值
df = dv.read_close(os.path.join(base, "600501_qfq.csv"))
import pandas as pd, numpy as np
d = df["date"].to_numpy(); cl = pd.to_numeric(df["close"]).to_numpy()
n = len(cl); ret = cl[1:] / cl[:-1] - 1
neg = ret < 0
cs = np.concatenate(([0], np.cumsum(neg)))
ii = np.arange(3, n); cnt = cs[ii] - cs[ii - 3]
sig = ii[cnt == 3]
sig = sig[sig + 3 <= n - 1]
drop = (cl[sig] / cl[sig - 3] - 1) * 100
print("600501 手工：3连跌信号 %d 条，累计跌幅中位 %.2f%%，其中跌超5%%的 %d 条，跌超10%%的 %d 条"
      % (sig.size, np.median(drop), int((-drop > 5).sum()), int((-drop > 10).sum())))
