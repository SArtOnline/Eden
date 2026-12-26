import sys, os, random, collections, glob
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import tailsync as t
root = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline"
files = sorted(glob.glob(os.path.join(root, "*_qfq.csv")))
paths = {os.path.basename(f).split("_")[0]: f for f in files}
info = t.scan_local(paths, workers=8)
c = collections.Counter(v[0] for v in info.values())
print("尾部日期分布：", dict(sorted(c.items())))
random.seed(7)
for code in random.sample(sorted(paths), 6):
    pth = paths[code]
    d, close, ncol = t.tail_info(pth)
    bars = t.fetch_klines(code, 3)
    wanna = [(b["date"], b["close"]) for b in bars[-2:]]
    print(code, "本地末根", d, round(close, 3), "| 新浪末两根", wanna)
# 检查 12-24/12-25 两根是否都在
miss = []
for code, pth in list(paths.items()):
    import io, csv
    with io.open(pth, "rb") as f:
        f.seek(0, os.SEEK_END); sz = f.tell(); f.seek(max(0, sz-3000))
        tail = f.read().decode("utf-8", "ignore").splitlines()
    ds = [r.split(",")[0] for r in tail[-3:] if r.strip()]
    if "2026-12-24" not in ds or "2026-12-25" not in ds:
        miss.append((code, ds))
print("同时含 12-24 与 12-25 的文件数 =", len(paths)-len(miss), "/", len(paths))
print("缺的样本:", miss[:6])
