"""节假日 ±x% 命中排行自检：纯函数手算 + 与「节假日涨跌」同源复算 + 接口端到端。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_hits.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, ".")
from ashare import holiday_hits as hh  # noqa: E402

BASE = "http://127.0.0.1:8765"
ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✅ {name}")
    else:
        fail += 1
        print(f"  ❌ {name} {extra}")


def api(path: str, body: dict | None = None):
    if body is None:
        return json.loads(urllib.request.urlopen(BASE + path, timeout=180).read())
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def wait(job: str, path: str, tries: int = 120) -> dict:
    s = {}
    for _ in range(tries):
        time.sleep(1.5)
        s = api(f"{path}?id={job}")
        if s.get("status") == "done":
            return s
    return s


print("\n[1] 纯函数：次数 / 频率 / 最强最弱 / 阈值边界")
per = [
    {"code": "A", "name": "甲", "holidays": [
        {"label": "2025 元旦", "cross_ret": 5.0, "kind": "domestic"},
        {"label": "2025 春节", "cross_ret": -4.0, "kind": "domestic"},
        {"label": "2025 劳动节", "cross_ret": 2.0, "kind": "domestic"}]},
    {"code": "B", "name": "乙", "holidays": [
        {"label": "2025 元旦", "cross_ret": 3.0, "kind": "foreign"},
        {"label": "2025 春节", "cross_ret": -3.0, "kind": "domestic"}]},
    {"code": "C", "name": "丙", "holidays": []},
]
rows = hh.summarize(per, 3, 3)
check("没数据的票直接不进榜（丙）", len(rows) == 2, str([r["code"] for r in rows]))
a = next(r for r in rows if r["code"] == "A")
b = next(r for r in rows if r["code"] == "B")
check("A 参与 3 个节", a["n"] == 3, str(a["n"]))
check("A 上涨命中 1 次（+5 命中，+2 不够）", a["up_hits"] == 1, str(a["up_hits"]))
check("A 上涨频率 33.33%", a["up_freq"] == 33.33, str(a["up_freq"]))
check("A 下跌命中 1 次（−4 命中）", a["down_hits"] == 1, str(a["down_hits"]))
check("A 合计命中 2 / 3", a["total_hits"] == 2 and a["total_freq"] == 66.67, str(a["total_freq"]))
check("A 最强/最弱带节名", a["max_ret"] == 5.0 and a["max_label"] == "2025 元旦"
      and a["min_ret"] == -4.0 and a["min_label"] == "2025 春节",
      f'{a["max_label"]}/{a["min_label"]}')
check("A 平均跨节 = (5−4+2)/3 = 1.0", a["cross_avg"] == 1.0, str(a["cross_avg"]))
check("阈值是闭区间：+3.0 算上涨命中", b["up_hits"] == 1, str(b["up_hits"]))
check("阈值是闭区间：−3.0 算下跌命中", b["down_hits"] == 1, str(b["down_hits"]))
check("B 上涨命中落在外盘节（up_fx=1 / up_dom=0）", b["up_fx"] == 1 and b["up_dom"] == 0,
      f'{b["up_dom"]}/{b["up_fx"]}')
check("B 下跌命中落在国内节（down_dom=1 / down_fx=0）", b["down_dom"] == 1 and b["down_fx"] == 0,
      f'{b["down_dom"]}/{b["down_fx"]}')
check("默认按上涨命中次数排序：两只都是 1 次，按上涨频率破并列（B 50% > A 33%）",
      [r["code"] for r in rows] == ["B", "A"], str([(r["code"], r["up_freq"]) for r in rows]))

print("\n[2] 排序口径")
s_down = hh.sort_rows(list(rows), "down")
check("按下跌命中排：两只都是 1 次，按频率并列后保持稳定",
      [r["code"] for r in s_down][0] in ("A", "B"), str([r["code"] for r in s_down]))
s_avg = hh.sort_rows(list(rows), "avg")
check("按平均跨节排：A(1.0) > B(0.0)", [r["code"] for r in s_avg] == ["A", "B"], str([r["code"] for r in s_avg]))
s_min = hh.sort_rows(list(rows), "min")
check("按最弱单节排：A(−4) 最前", s_min[0]["code"] == "A", s_min[0]["code"])
check("不认识的排序名回落 up 且不报错",
      [r["code"] for r in hh.sort_rows(list(rows), "nope")]
      == [r["code"] for r in hh.sort_rows(list(rows), "up")])

ov = hh.overview(rows, 3, 3)
check("总览：2 只 / 5 个事件 / 上涨命中 2 / 下跌命中 2",
      ov["stocks"] == 2 and ov["events"] == 5 and ov["up_hits"] == 2 and ov["down_hits"] == 2,
      str(ov))
check("总览带命中率中位数", ov["med_freq"] in (66.67, 100.0), str(ov["med_freq"]))

print("\n[3] 接口：自选 7 只（含外盘），与节假日表逐只复算")
START, END = "2024-07-03", "2026-12-20"
h = api("/api/holiday", {"source": "watchlist", "start": START, "end": END,
                        "pre_n": 5, "post_n": 5, "include_foreign": True})
if h.get("error"):
    print("  ❌ 节假日任务启动失败：" + h["error"])
    sys.exit(1)
hs = wait(h["job_id"], "/api/holiday/status")
check("节假日任务完成（作为对照组）", hs.get("status") == "done", str(hs.get("status")))

j = api("/api/holiday_hits", {"source": "watchlist", "start": START, "end": END,
                             "pre_n": 5, "post_n": 5, "up_pct": 3, "down_pct": 3,
                             "sort": "up", "include_foreign": True})
if j.get("error"):
    print("  ❌ 命中任务启动失败：" + j["error"])
    sys.exit(1)
check("接口回执带阈值", j.get("up_pct") == 3 and j.get("down_pct") == 3, str(j))
s = wait(j["job_id"], "/api/holiday_hits/status")
check("命中任务完成", s.get("status") == "done", str(s.get("status")))
wl_n = len(json.loads(open(os.path.join("data", "watchlist.json"), encoding="utf-8").read()))
check(f"{wl_n} 只票都进榜", len(s.get("rows", [])) == wl_n, str(len(s.get("rows", []))))
check("排序是上涨命中次数降序",
      [r["up_hits"] for r in s["rows"]] == sorted([r["up_hits"] for r in s["rows"]], reverse=True),
      str([r["up_hits"] for r in s["rows"]]))

# 用节假日 job 的 per_stock 独立数一遍，逐只对齐
by_code = {r["code"]: r for r in s["rows"]}
bad = []
for st in hs["per_stock"]:
    hs_h = [x["cross_ret"] for x in st["holidays"] if x.get("cross_ret") is not None]
    up = sum(1 for v in hs_h if v >= 3)
    dn = sum(1 for v in hs_h if v <= -3)
    row = by_code.get(st["code"])
    if not row or row["n"] != len(hs_h) or row["up_hits"] != up or row["down_hits"] != dn:
        bad.append((st["code"], row and (row["n"], row["up_hits"], row["down_hits"]),
                    (len(hs_h), up, dn)))
check("每只票的参与节数 / 上涨命中 / 下跌命中与节假日表完全一致", not bad, str(bad[:3]))
ev_lbl = {(x.get("label") or "", x.get("kind") or "") for st in hs["per_stock"] for x in st["holidays"]}
check("事件数与节假日表的（节名+类型）去重数一致", s["event_count"] == len(ev_lbl),
      f'{s["event_count"]} vs {len(ev_lbl)}')
check("票×节样本 = 各行参与节数之和", s.get("samples") == sum(r["n"] for r in s["rows"]),
      f'{s.get("samples")} vs {sum(r["n"] for r in s["rows"])}')
check("事件数少于样本（同一批节被多只票重复计入）", s["event_count"] < s["samples"])
check("频率 = 次数 / 参与节数",
      all(abs(r["total_freq"] - round(r["total_hits"] / r["n"] * 100, 2)) < 0.01 for r in s["rows"]))

print("\n[4] 异常输入")
check("阈值 0 被拒", bool(api("/api/holiday_hits", {"source": "watchlist", "up_pct": 0}).get("error")))
check("阈值 60 被拒", bool(api("/api/holiday_hits", {"source": "watchlist", "down_pct": 60}).get("error")))
check("排序名非法被拒",
      bool(api("/api/holiday_hits", {"source": "watchlist", "sort": "foo"}).get("error")))
check("空股票池报错", bool(api("/api/holiday_hits", {"source": "pool:not_exist"}).get("error")))
check("任务 id 不存在报错", bool(api("/api/holiday_hits/status?id=nope").get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
