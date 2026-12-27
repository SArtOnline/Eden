import sys, os, glob, time, random
sys.path.insert(0, r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab")
from ashare import luck as lk
from concurrent.futures import ThreadPoolExecutor
root = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\data\kline"
files = sorted(glob.glob(os.path.join(root, "*_qfq.csv")))
paths = {os.path.basename(f).split("_")[0]: f for f in files}
random.seed(3)
pick = random.sample(sorted(paths), 300)

def one(code):
    df = lk.read_close(paths[code])
    if df is None: return {"code": code, "ok": False, "msg": "读不出"}
    r = lk.analyze(df, 12, 27, 0, 3, 2026)
    r["code"] = code
    if r.get("ok"): r["good"] = lk.is_good(r, 5)
    return r

t0 = time.time()
with ThreadPoolExecutor(max_workers=8) as ex:
    rows = list(ex.map(one, pick))
el = time.time() - t0
ok = [r for r in rows if r.get("ok")]
print("300 只耗时 %.2fs → 5000 只约 %.0fs；成功 %d，失败 %d" % (el, el/300*5000, len(ok), len(rows)-len(ok)))
ranked = lk.rank(ok, "median", 5)
goods = [r for r in ranked if r.get("good")]
print("好运股 %d/%d" % (len(goods), len(ok)))
for r in ranked[:5]:
    print("  %s %s | n=%s 中位=%s 均=%s 胜率=%s 签=%s 最好%s(%s) 最差%s(%s)" % (
        r["code"], r.get("name",""), r["n"], r["median_hold"], r["avg_hold"], r["win_rate"],
        r["sign_label"], r["best_hold"], r["best_year"], r["worst_hold"], r["worst_year"]))
# 单只耗时
t1 = time.time(); df = lk.read_close(paths[pick[0]]); t2 = time.time()
print("单只读盘 %.1fms，行数 %d" % ((t2-t1)*1000, len(df)))
