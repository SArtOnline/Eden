import sys, glob, os
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import tailsync as t
root = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline"
files = sorted(glob.glob(os.path.join(root, "*_qfq.csv")))[:20]
paths = {os.path.basename(f).split("_")[0]: f for f in files}
r = t.fill_sina_k(paths, n=25, workers=6)
print("filled=%s rows=%s skipped=%s fallback=%s errors=%s seconds=%s" % (
    r["filled"], r["rows"], r["skipped"], len(r["fallback"]), len(r["errors"]), r["seconds"]))
print("fallback样本:", r["fallback"][:4])
print("errors样本:", r["errors"][:3])

