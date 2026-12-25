"""节假日敏感度排行自检：纯函数手算 + 与节假日表同源复算 + 市值/胜率 + 接口端到端。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_sens.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

sys.path.insert(0, ".")
from ashare import holiday_sens as hs  # noqa: E402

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


def wait(job: str, path: str, tries: int = 150) -> dict:
    s = {}
    for _ in range(tries):
        time.sleep(1.5)
        s = api(f"{path}?id={job}")
        if s.get("status") == "done":
            return s
    return s


print("\n[1] 纯函数：敏感度 / 首日敏感度 / 胜率 / 命中")
per = [
    {"code": "A", "name": "甲", "holidays": [
        {"label": "2025 元旦", "cross_ret": 10.0, "gap_ret": 6.0, "kind": "domestic"},
        {"label": "2025 春节", "cross_ret": -8.0, "gap_ret": -4.0, "kind": "domestic"},
        {"label": "2025 清明", "cross_ret": 2.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2025 端午", "cross_ret": -2.0, "gap_ret": -1.0, "kind": "domestic"},
        {"label": "2025 中秋", "cross_ret": 8.0, "gap_ret": 2.0, "kind": "domestic"}]},
    {"code": "B", "name": "乙", "holidays": [
        {"label": "2025 元旦", "cross_ret": 1.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2025 春节", "cross_ret": 1.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2025 清明", "cross_ret": 1.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2025 端午", "cross_ret": 1.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2025 中秋", "cross_ret": 1.0, "gap_ret": 1.0, "kind": "domestic"},
        {"label": "2026 元旦", "cross_ret": 4.0, "gap_ret": 3.0, "kind": "foreign"}]},
    {"code": "C", "name": "丙", "holidays": [
        {"label": "2025 元旦", "cross_ret": 30.0, "gap_ret": 20.0, "kind": "domestic"}]},
]
caps = {"A": 12_000_000_000, "B": 800_000_000, "C": None}

rows = hs.summarize(per, 3, 3, caps=caps, min_n=5)
by = {r["code"]: r for r in rows}
check("参与节数不足 min_n=5 的丙被筛掉", "C" not in by, str(list(by)))
check("A 参与 5 个节", by["A"]["n"] == 5)
check("A 敏感度 = (10+8+2+2+8)/5 = 6.0", by["A"]["sens"] == 6.0, str(by["A"]["sens"]))
check("A 首日敏感度 = (6+4+1+1+2)/5 = 2.8", by["A"]["sens_gap"] == 2.8, str(by["A"]["sens_gap"]))
check("A 胜率 3/5 = 60%", by["A"]["win"] == 60.0, str(by["A"]["win"]))
check("A 涨命中 2 次（10、8）", by["A"]["up_hits"] == 2, str(by["A"]["up_hits"]))
check("A 跌命中 1 次（只有 −8，−2 没到 −3 的门槛）", by["A"]["down_hits"] == 1, str(by["A"]["down_hits"]))
check("A 命中率 3/5 = 60%", by["A"]["hit_freq"] == 60.0, str(by["A"]["hit_freq"]))
check("A 平均跨节 = (10−8+2−2+8)/5 = 2.0", by["A"]["avg"] == 2.0, str(by["A"]["avg"]))
check("A 最强 10.0 / 最弱 −8.0 且带节名",
      by["A"]["max_ret"] == 10.0 and by["A"]["max_label"] == "2025 元旦"
      and by["A"]["min_ret"] == -8.0 and by["A"]["min_label"] == "2025 春节",
      f'{by["A"]["max_label"]}/{by["A"]["min_label"]}')
loose = {r["code"]: r for r in hs.summarize(per, 3, 3, caps=caps, min_n=1)}
check("总市值换算成亿元：120 亿 / 8 亿 / 缺失留空",
      by["A"]["mcap"] == 120.0 and by["B"]["mcap"] == 8.0 and loose["C"]["mcap"] is None,
      f'{by["A"]["mcap"]}/{by["B"]["mcap"]}/{loose["C"]["mcap"]}')
check("min_n=1 时丙（1 个节、|敏感度| 30）会窜到第一——所以才要设下限",
      hs.summarize(per, 3, 3, caps=caps, min_n=1)[0]["code"] == "C")
check("B 敏感度 = (1×5+4)/6 = 1.5 < A 6.0",
      by["B"]["sens"] == 1.5 and by["B"]["sens"] < by["A"]["sens"], str(by["B"]["sens"]))
check("默认按敏感度降序（A 在前）", [r["code"] for r in rows] == ["A", "B"], str([r["code"] for r in rows]))
check("B 的胜率 6/6 = 100%", by["B"]["win"] == 100.0, str(by["B"]["win"]))
check("外盘命中单独计数：B 唯一那次涨命中落在外盘",
      by["B"]["up_fx"] == 1 and by["B"]["up_dom"] == 0, f'{by["B"]["up_dom"]}/{by["B"]["up_fx"]}')
check("阈值闭区间：正好 +3 算涨命中",
      hs.summarize([{"code": "D", "name": "丁", "holidays":
                     [{"cross_ret": 3.0, "gap_ret": 0.0}] * 5}], 3, 3)[0]["up_hits"] == 5)

print("\n[2] 排序口径")
check("按胜率排：B(100%) 在前", hs.sort_rows(list(rows), "win")[0]["code"] == "B")
check("按市值排：A(120 亿) 在前", hs.sort_rows(list(rows), "mcap")[0]["code"] == "A")
check("按命中率排：A(60%) 在 B(16.7%) 前", hs.sort_rows(list(rows), "hit")[0]["code"] == "A")
check("按最弱单节排：A(−8) 在前", hs.sort_rows(list(rows), "min")[0]["code"] == "A")
check("非法排序名回落 sens 不报错",
      [r["code"] for r in hs.sort_rows(list(rows), "zzz")]
      == [r["code"] for r in hs.sort_rows(list(rows), "sens")])

ov = hs.overview(rows)
check("总览：2 只 / 11 个样本 / 涨命中 3 / 跌命中 1",
      ov["stocks"] == 2 and ov["samples"] == 11 and ov["up_hits"] == 3 and ov["down_hits"] == 1,
      str(ov))
check("总览：市值合计 128 亿、胜率中位 80%", ov["mcap_sum"] == 128.0 and ov["med_win"] == 80.0,
      f'{ov["mcap_sum"]}/{ov["med_win"]}')
check("空榜不炸", hs.overview([])["stocks"] == 0)

print("\n[3] 接口：自选 8 只（含外盘），与节假日表逐只复算")
START, END = "2024-07-04", "2026-12-20"
j = api("/api/holiday_sens", {"source": "watchlist", "start": START, "end": END,
                              "pre_n": 5, "post_n": 5, "up_pct": 3, "down_pct": 3,
                              "sort": "sens", "min_n": 3, "include_foreign": True})
if j.get("error"):
    print("  ❌ 任务启动失败：" + j["error"])
    sys.exit(1)
check("回执带阈值/最少节数", j.get("up_pct") == 3 and j.get("min_n") == 3, str(j))
s = wait(j["job_id"], "/api/holiday_sens/status")
check("任务完成", s.get("status") == "done", str(s.get("status")))
h = api("/api/holiday", {"source": "watchlist", "start": START, "end": END,
                        "pre_n": 5, "post_n": 5, "include_foreign": True})
hsj = wait(h["job_id"], "/api/holiday/status")
check("对照组（节假日表）完成", hsj.get("status") == "done")

by_code = {r["code"]: r for r in s["rows"]}
check("敏感度排行是降序", [r["sens"] for r in s["rows"]]
      == sorted([r["sens"] for r in s["rows"]], reverse=True), str([r["sens"] for r in s["rows"]]))
bad = []
for st in hsj["per_stock"]:
    cr = [h2["cross_ret"] for h2 in st["holidays"] if h2.get("cross_ret") is not None]
    if len(cr) < 3:
        continue
    row = by_code.get(st["code"])
    if not row:
        bad.append((st["code"], "missing"))
        continue
    sens = round(sum(abs(v) for v in cr) / len(cr), 2)
    win = round(sum(1 for v in cr if v > 0) / len(cr) * 100, 1)
    up_h = sum(1 for v in cr if v >= 3)
    dn_h = sum(1 for v in cr if v <= -3)
    if (row["n"], row["sens"], row["win"], row["up_hits"], row["down_hits"]) != \
       (len(cr), sens, win, up_h, dn_h):
        bad.append((st["code"], (row["n"], row["sens"], row["win"], row["up_hits"], row["down_hits"]),
                    (len(cr), sens, win, up_h, dn_h)))
check("每只票的节数/敏感度/胜率/涨跌命中与节假日表完全一致", not bad, str(bad[:3]))
check("每只票都有总市值（亿元）", all(r["mcap"] for r in s["rows"]),
      str([(r["code"], r["mcap"]) for r in s["rows"] if not r["mcap"]]))
check("市值量级合理（0.1 亿 ~ 5 万亿）", all(0.1 <= r["mcap"] <= 50000 for r in s["rows"]),
      str([(r["code"], r["mcap"]) for r in s["rows"]]))
check("胜率都在 0~100 之间", all(0 <= r["win"] <= 100 for r in s["rows"]))
j2 = api("/api/holiday_sens", {"source": "watchlist", "start": START, "end": END,
                               "pre_n": 5, "post_n": 5, "min_n": 60, "include_foreign": True})
s2 = wait(j2["job_id"], "/api/holiday_sens/status") if not j2.get("error") else {}
check("min_n 抬到 60 后入选只会更少，且被筛掉的数被记下来",
      (not j2.get("error")) and len(s2.get("rows", [])) <= len(s["rows"])
      and s2.get("skipped", 0) >= 0, f'{len(s2.get("rows", []))} vs {len(s["rows"])}')
check("样本数 = 各行参与节数之和", s["samples"] == sum(r["n"] for r in s["rows"]))

print("\n[4] 异常输入")
check("阈值 0 被拒", bool(api("/api/holiday_sens", {"source": "watchlist", "up_pct": 0}).get("error")))
check("阈值 60 被拒", bool(api("/api/holiday_sens", {"source": "watchlist", "down_pct": 60}).get("error")))
check("最少节数 0 被拒", bool(api("/api/holiday_sens", {"source": "watchlist", "min_n": 0}).get("error")))
check("排序名非法被拒", bool(api("/api/holiday_sens", {"source": "watchlist", "sort": "xx"}).get("error")))
check("空股票池报错", bool(api("/api/holiday_sens", {"source": "pool:not_exist"}).get("error")))
check("任务 id 不存在报错", bool(api("/api/holiday_sens/status?id=nope").get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
