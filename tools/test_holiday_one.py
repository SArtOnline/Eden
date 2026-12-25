"""「单票 × 单节逐年」自检：/api/holiday/one 必须和 /api/holiday 里同一只票的数字完全一致。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_holiday_one.py
强约束：两边走的是同一套 hl.analyze / fh.analyze，所以同区间同参数下，每一年的
pre/gap/post/cross 必须逐位相等——不相等就说明有一条路径偷偷换了口径（例如一边用了
指数日历、一边退回个股自己的序列），这种偏差必须暴露出来。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8765"
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✅ {name}")
    else:
        fail += 1
        print(f"  ❌ {name} {extra}")


def get(path, timeout=90):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=timeout).read())


def post(path, body, timeout=90):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


CODE = "600519"
START = "2019-01-01"
END = "2026-12-22"
PRE, POST = 5, 5


def one(holiday, kind, **kw):
    q = {"code": CODE, "holiday": holiday, "kind": kind, "pre": PRE, "post": POST,
         "start": START, "end": END}
    q.update(kw)
    return get("/api/holiday/one?" + urllib.parse.urlencode(q))


print("\n[1] 国内节：国庆 × 600519")
one_dom = one("国庆", "domestic")
check("接口没有报错", not one_dom.get("error"), str(one_dom.get("error"))[:120])
rows = one_dom.get("rows") or []
check("拿到了多届（≥5 届）", len(rows) >= 5, str(len(rows)))
check("每一届都有跨节收益", all(r.get("cross_ret") is not None for r in rows))
check("年份升序", [r["year"] for r in rows] == sorted(r["year"] for r in rows),
      str([r["year"] for r in rows]))
check("带行业标签", bool(one_dom.get("industry")), str(one_dom.get("industry")))

sm = one_dom.get("summary") or {}
avg = sum(r["cross_ret"] for r in rows) / len(rows)
check("summary.avg_cross 等于各届均值", abs((sm.get("avg_cross") or 0) - avg) < 0.02,
      f"{sm.get('avg_cross')} vs {round(avg, 2)}")
win = sum(1 for r in rows if r["cross_ret"] > 0) / len(rows) * 100
check("summary.win_cross 等于胜率", abs((sm.get("win_cross") or 0) - win) < 0.2,
      f"{sm.get('win_cross')} vs {round(win, 1)}")
best = max(rows, key=lambda r: r["cross_ret"])
check("summary.best 是最强那届", sm["best"]["year"] == best["year"], f"{sm['best']} vs {best['year']}")
check("届数 = 行数", sm.get("n") == len(rows))

print("\n[2] 和整池统计逐位对齐（同区间同参数）")
d = post("/api/holiday", {"source": "manual", "codes": CODE, "start": START, "end": END,
                          "pre_n": PRE, "post_n": POST, "adjust": "qfq",
                          "include_foreign": True, "markets": ["美", "英", "德", "法"]})
check("整池任务启动", bool(d.get("job_id")), str(d)[:120])
s = {}
for _ in range(90):
    time.sleep(1)
    s = get("/api/holiday/status?id=" + d["job_id"])
    if s.get("status") == "done":
        break
check("整池任务跑完", s.get("status") == "done", str(s.get("status")))
per = (s.get("per_stock") or [{}])[0]
pool_rows = {r["year"]: r for r in (per.get("holidays") or [])
             if r.get("name") == "国庆" and r.get("kind") in (None, "domestic")}
check("整池里也有国庆那几届", len(pool_rows) >= 5, str(len(pool_rows)))
diff = []
for r in rows:
    p = pool_rows.get(r["year"])
    if p is None:
        continue
    for k in ("pre_ret", "gap_ret", "post_ret", "cross_ret"):
        if (p.get(k) is None) != (r.get(k) is None) or (
                p.get(k) is not None and abs(p[k] - r[k]) > 0.011):
            diff.append(f"{r['year']}.{k}: one={r.get(k)} pool={p.get(k)}")
check("每一年每一段都对得上（误差 ≤0.01）", not diff, "；".join(diff[:4]))
check("年份集合一致", set(pool_rows) == {r["year"] for r in rows},
      f"仅池={sorted(set(pool_rows) - {r['year'] for r in rows})} 仅单票={sorted({r['year'] for r in rows} - set(pool_rows))}")

print("\n[3] 外盘节：圣诞 × 600519（多出「缺位期」）")
fx = one("圣诞", "foreign")
check("接口没有报错", not fx.get("error"), str(fx.get("error"))[:120])
frows = fx.get("rows") or []
check("拿到了多届", len(frows) >= 5, str(len(frows)))
check("外盘行带缺位期字段", all("off_ret" in r for r in frows))
check("外盘行带市场名", all(r.get("markets") for r in frows))
check("外盘 summary 也算了胜率", fx["summary"].get("win_cross") is not None, str(fx["summary"]))

print("\n[4] 异常路径")
bad = get("/api/holiday/one?" + urllib.parse.urlencode({"code": "abc", "holiday": "国庆"}))
check("非 6 位代码报错", bool(bad.get("error")), str(bad)[:80])
none_hol = one("不存在的节", "domestic")
check("认不出的节给出可读报错", bool(none_hol.get("error")), str(none_hol)[:120])
short = get("/api/holiday/one?" + urllib.parse.urlencode(
    {"code": CODE, "holiday": "国庆", "start": "2026-12-01", "end": "2026-12-10"}))
check("区间太短也有报错而不是空表", bool(short.get("error")), str(short)[:120])

print("\n[5] 节名册接口（行情页下拉的数据源）")
names = get("/api/holiday/names")
dom = names.get("domestic") or []
fx_names = names.get("foreign") or []
check("国内七节齐全", dom == ["元旦", "春节", "清明", "劳动节", "端午", "中秋", "国庆"], str(dom))
check("外盘名册有货（含圣诞/阵亡将士纪念日）",
      "圣诞" in fx_names and "阵亡将士纪念日" in fx_names, str(len(fx_names)))
check("名册无重复", len(set(dom)) == len(dom) and len(set(fx_names)) == len(fx_names),
      f"dom={len(dom)} fx={len(fx_names)}")
# 名册里的每个外盘节都得能真的查出来（名册和算法不能对不上）
bad_names = []
for nm in fx_names:
    q = get("/api/holiday/one?" + urllib.parse.urlencode(
        {"code": CODE, "holiday": nm, "kind": "foreign", "pre": 5, "post": 5,
         "start": "2018-01-01", "end": "2026-12-22"}))
    if q.get("error") or not (q.get("rows") or []):
        bad_names.append(f"{nm}:{(q.get('error') or '空表')[:30]}")
check("名册里每个外盘节都查得出结果", not bad_names, "；".join(bad_names[:3]))

print(f"\n结果：{ok} 通过 / {fail} 失败")
sys.exit(0 if fail == 0 else 1)
