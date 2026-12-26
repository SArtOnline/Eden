import sys, glob, os, collections
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import tailsync as t
files = sorted(glob.glob(r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline\*_qfq.csv"))
paths = {os.path.basename(f).split("_")[0]: f for f in files}
info = t.scan_local(paths, workers=8)
c = collections.Counter(v[0] for v in info.values())
print("总", len(info))
for d, n in sorted(c.items())[-8:]:
    print(" ", d, n)
# 取 5 只停在 12-23 的做真实测试
cand = {k: paths[k] for k, v in info.items() if v[0] == "2026-12-23"}
print("待补(12-23)", len(cand))
sub = dict(list(cand.items())[:5])
r = t.fill_sina_k(sub, n=25, workers=5)
print("filled=%s rows=%s skipped=%s fb=%s err=%s %.2fs" % (
    r["filled"], r["rows"], r["skipped"], len(r["fallback"]), len(r["errors"]), r["seconds"]))
print("fb", r["fallback"][:3], "err", r["errors"][:2])
for k in list(sub)[:3]:
    print(k, t.tail_info(paths[k]))
