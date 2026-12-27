import sys
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import probe as pb, luck as lk
base = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline\%s_qfq.csv"
for code in ("600519", "600036", "002123"):
    df = lk.read_close(base % code)
    a = lk.analyze(df, 12, 27, 0, 10, 2026)          # 抽签口径
    b = pb.analyze(df, 10, 12, 27, 2026)
    row = [r for r in b["rows"] if r["key"] == "same_md"][0]
    ok = a.get("ok") and row.get("ok") and a["n"] == row["n"] and abs(a["median_hold"] - row["median"]) < 0.02
    print(code, "一致" if ok else "不一致",
          "| 抽签 n=%s 中位=%s | 体检 n=%s 中位=%s" % (
              a.get("n"), a.get("median_hold"), row.get("n"), row.get("median")))
