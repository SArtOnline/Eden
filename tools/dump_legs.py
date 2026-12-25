"""把「波段腿排行」在市值前 5000 只上跑一遍，落盘 CSV + 打全局汇总（只读本地缓存，不联网）。"""
import csv
import time
from pathlib import Path

from ashare import datasource as ds
from ashare import legs as lg

START, END, X, Y, Z = "2022-01-01", "2026-12-22", 10.0, 8.0, 3.0
kd = Path("data/kline")
pool = ds.market_pool(5000)
t0 = time.time()
rows, fail, zero = [], [], 0
for i, it in enumerate(pool, 1):
    code, name = it["code"], it["name"]
    try:
        fl = kd / f"{code}_qfq.csv"
        import pandas as pd
        raw = pd.read_csv(fl)
        raw = raw[(raw["date"] >= START) & (raw["date"] <= END)]
        if "name" in raw and len(raw):
            nm2 = str(raw["name"].iloc[-1])
            if nm2 and nm2.lower() not in ("nan", "none"):
                name = nm2
        if len(raw) < 30:
            raise ValueError(f"样本 {len(raw)} 天，不足 30")
        r = lg.analyze(raw, x=X, y=Y, z=Z)
        r["code"], r["name"] = code, name
        if int(r["hit_total"]) <= 0:
            zero += 1
            continue
        rows.append(r)
    except Exception as e:  # noqa: BLE001
        fail.append((code, name, str(e)))
    if i % 1000 == 0:
        print(f"  {i}/{len(pool)}  已用 {time.time()-t0:.0f}s", flush=True)

rows.sort(key=lambda r: (-r["hit_total"], -r["range_ret"]))

# 行业 / 产业链三段标签（与页面同一张表：快照 f100，取不到就留空，不猜）
from ashare import chain
imap = {s["code"]: (s.get("industry") or "") for s in ds.get_snapshot()}
for r in rows:
    r["industry"] = imap.get(r["code"], "")
    r["stage"] = chain.stage_of(r["industry"][:0] or r["industry"]) if r["industry"] else ""

cols = ["code", "name", "last", "up_hit", "down_hit", "hit_total", "max_up", "max_down",
        "avg_up", "avg_down", "range_ret", "cur_ret", "legs", "avg_lag"]
out = Path("data/legs_top5000.csv")
with out.open("w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["代码", "名称", "所属行业", "产业链环节", "最新价", "达标涨次数", "达标跌次数", "合计",
                "最大涨段%", "最大跌段%", "涨段均值%", "跌段均值%",
                "区间涨跌%", "当前段%", "总段数", "平均确认滞后"])
    for r in rows:
        w.writerow([r["code"], r["name"], r["industry"], r["stage"], r["last"],
                    r["up_hit"], r["down_hit"], r["hit_total"],
                    r["max_up"], r["max_down"], r["avg_up"], r["avg_down"],
                    r["range_ret"], r["cur"]["ret"], r["legs"], r["avg_lag"]])

n = len(rows)
su = sum(r["up_hit"] for r in rows)
sd = sum(r["down_hit"] for r in rows)
import statistics as st
med = st.median(r["hit_total"] for r in rows)
more_up = sum(1 for r in rows if r["up_hit"] > r["down_hit"])
more_dn = sum(1 for r in rows if r["down_hit"] > r["up_hit"])
eq = n - more_up - more_dn
print(f"\n用时 {time.time()-t0:.0f}s  上榜 {n} 只  无达标段 {zero}  取数失败 {len(fail)}")
print(f"达标涨 {su} 次 / 达标跌 {sd} 次（跌/涨 = {sd/su:.2f}）  合计中位数 {med:g}")
print(f"涨多跌少 {more_up} 只 / 跌多涨少 {more_dn} 只 / 持平 {eq} 只")
print("\n合计 TOP15：")
for r in rows[:15]:
    print(f"  {r['code']} {r['name'][:6]:<7} 涨{r['up_hit']:>3} 跌{r['down_hit']:>3} 合计{r['hit_total']:>4}"
          f"  最大涨{r['max_up']:>7.2f}%  最大跌{r['max_down']:>7.2f}%  区间{r['range_ret']:>9.2f}%  段数{r['legs']}")
print("\n最大跌段 TOP10（跌最狠）：")
for r in sorted(rows, key=lambda x: x["max_down"])[:10]:
    print(f"  {r['code']} {r['name'][:6]:<7} {r['max_down']:>7.2f}%  合计{r['hit_total']:>4}  区间{r['range_ret']:>9.2f}%")
print("\n最大涨段 TOP10：")
for r in sorted(rows, key=lambda x: -x["max_up"])[:10]:
    print(f"  {r['code']} {r['name'][:6]:<7} +{r['max_up']:>7.2f}%  合计{r['hit_total']:>4}  区间{r['range_ret']:>9.2f}%")
print(f"\nCSV -> {out}")

# 行业 / 链位汇总
from collections import defaultdict
agg = defaultdict(lambda: [0, 0, 0])      # 行业 -> [只数, 涨次, 跌次]
stg = defaultdict(lambda: [0, 0, 0])
for r in rows:
    a = agg[r["industry"] or "(未知)"]; a[0] += 1; a[1] += r["up_hit"]; a[2] += r["down_hit"]
    b = stg[r["stage"] or "(未分)"]; b[0] += 1; b[1] += r["up_hit"]; b[2] += r["down_hit"]
print("\n产业链三段：")
for k, v in sorted(stg.items(), key=lambda x: -x[1][0]):
    print(f"  {k:<8} 只数{v[0]:>5}  达标涨{v[1]:>7}  达标跌{v[2]:>7}")
print("\n行业 TOP12（按合计次数）：")
for k, v in sorted(agg.items(), key=lambda x: -(x[1][1] + x[1][2]))[:12]:
    print(f"  {k:<10} 只数{v[0]:>4}  涨{v[1]:>6}  跌{v[2]:>6}  合计{v[1]+v[2]:>7}"
          f"  平均{(v[1]+v[2])/v[0]:>6.1f} 次/只")

