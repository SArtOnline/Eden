"""近高点 / 远离底部 自检：纯函数手算 + 与 K 线逐只复算 + 或逻辑 + 异常输入。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_nearhigh.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, ".")
from ashare import nearhigh as nh  # noqa: E402
import pandas as pd  # noqa: E402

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


def mk(closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame({"date": [f"2026-01-{i + 1:02d}" for i in range(len(closes))],
                         "close": closes})


print("\n[1] 纯函数：dd / rise / pos / ret")
# 100 → 200（第 5 天最高）→ 180（末）
r = nh.analyze(mk([100, 120, 150, 180, 200, 190, 180]))
check("区间最高 = 200（第 5 天）", r["high"] == 200.0 and r["high_date"] == "2026-01-05", str(r["high_date"]))
check("区间最低 = 100（首日）", r["low"] == 100.0 and r["low_date"] == "2026-01-01")
check("距高点跌幅 dd = (200−180)/200 = 10%", r["dd"] == 10.0, str(r["dd"]))
check("距低点涨幅 rise = (180−100)/100 = 80%", r["rise"] == 80.0, str(r["rise"]))
check("区间位置 pos = 80/100 = 80%", r["pos"] == 80.0, str(r["pos"]))
check("区间涨跌 ret = 180/100 − 1 = 80%", r["ret"] == 80.0, str(r["ret"]))
check("距高点 2 个交易日、距低点 6 个交易日", r["days_since_high"] == 2 and r["days_since_low"] == 6,
      f'{r["days_since_high"]}/{r["days_since_low"]}')

r2 = nh.analyze(mk([100, 90, 80, 100]))
check("末日即最高：dd = 0、pos = 100%", r2["dd"] == 0.0 and r2["pos"] == 100.0, str(r2))
check("末日即最低：dd = 20%、rise = 0、pos = 0",
      nh.analyze(mk([100, 110, 120, 100]))["rise"] == 0.0
      and nh.analyze(mk([100, 110, 120, 100]))["pos"] == 0.0)
r3 = nh.analyze(mk([50, 50, 50]))
check("全程同价：dd = rise = 0，pos 记 0 不假装 50（高=低不分位置）",
      r3["dd"] == 0.0 and r3["rise"] == 0.0 and r3["pos"] == 0.0, str(r3))

print("\n[2] 「或」筛选：两条各自独立、互不干扰")
rA = {"dd": 3.0, "rise": 10.0}   # 贴新高，离底不远
rB = {"dd": 60.0, "rise": 80.0}  # 离底很远，但仍腰斩着
rC = {"dd": 60.0, "rise": 5.0}   # 两头不靠
check("dd ≤ 5 命中", nh.passes(rA, 0, 5))
check("rise ≥ 50 命中（尽管 dd 60%）", nh.passes(rB, 50, 5))
check("只填 dd 门槛时，rise 不参与", nh.passes(rA, 0, 5) and not nh.passes(rC, 0, 5))
check("只填 rise 门槛时，dd 不参与", nh.passes(rB, 50, 0) and not nh.passes(rA, 50, 0))
check("两条都给 0 = 不过滤", nh.passes(rC, 0, 0))
check("边界含等号：dd 正好 5 算命中", nh.passes({"dd": 5.0, "rise": 0.0}, 0, 5))
check("边界含等号：rise 正好 20 算命中", nh.passes({"dd": 99.0, "rise": 20.0}, 20, 0))

print("\n[3] 排序口径")
rows = [{"dd": 10, "rise": 80, "pos": 80, "ret": 50, "last": 9, "days_since_high": 3},
        {"dd": 2, "rise": 30, "pos": 95, "ret": 20, "last": 12, "days_since_high": 1},
        {"dd": 40, "rise": 120, "pos": 60, "ret": 90, "last": 5, "days_since_high": 9}]
check("rise 降序：120 在前", [r["rise"] for r in nh.sort_rows(rows, "rise")] == [120, 80, 30])
check("dd 升序：2 在前（越贴新高越前）", [r["dd"] for r in nh.sort_rows(rows, "dd")] == [2, 10, 40])
check("days_since_high 升序", [r["days_since_high"] for r in nh.sort_rows(rows, "days_since_high")] == [1, 3, 9])
check("pos 降序", [r["pos"] for r in nh.sort_rows(rows, "pos")] == [95, 80, 60])
check("非法排序名回落 rise",
      [r["rise"] for r in nh.sort_rows(rows, "zzz")] == [r["rise"] for r in nh.sort_rows(rows, "rise")])

print("\n[4] 接口：自选股，与 /api/kline 逐只复算")
wl = json.loads(open(os.path.join("data", "watchlist.json"), encoding="utf-8").read())
START, END = "2025-06-20", "2026-12-21"
j = api("/api/nearhigh", {"source": "watchlist", "start": START, "end": END,
                          "up_pct": 20, "down_pct": 5, "sort": "rise"})
if j.get("error"):
    print("  ❌ 任务启动失败：" + j["error"])
    sys.exit(1)
check("回执带门槛与排序", j.get("up_pct") == 20 and j.get("down_pct") == 5 and j.get("sort") == "rise", str(j))
s = wait(j["job_id"], "/api/nearhigh/status")
check("任务完成", s.get("status") == "done", str(s.get("status")))
check("入选数 ≤ 自选股数", len(s["results"]) <= len(wl), f'{len(s["results"])}/{len(wl)}')
check("入选 + 筛掉 = 有效数", len(s["results"]) + s["filtered_out"] == len(wl),
      f'{len(s["results"])}+{s["filtered_out"]}/{len(wl)}')
check("排序为 rise 降序", [r["rise"] for r in s["results"]]
      == sorted([r["rise"] for r in s["results"]], reverse=True), str([r["rise"] for r in s["results"]]))
check("每只都真的满足「或」条件",
      all(r["dd"] <= 5 or r["rise"] >= 20 for r in s["results"]),
      str([(r["code"], r["dd"], r["rise"]) for r in s["results"] if not (r["dd"] <= 5 or r["rise"] >= 20)]))

bad = []
for item in s["results"][:6]:
    k = api(f"/api/kline?code={item['code']}&period=daily&adjust=qfq&start={START}&end={END}")
    closes = [float(row[1]) for row in (k.get("candle") or [])]  # candle: [open, close, low, high]
    if not closes:
        bad.append((item["code"], "no bars"))
        continue
    hi, lo = max(closes), min(closes)
    last = closes[-1]
    dd = round((hi - last) / hi * 100, 2)
    rise = round((last - lo) / lo * 100, 2)
    pos = round((last - lo) / (hi - lo) * 100, 2) if hi > lo else 0.0
    if (item["dd"], item["rise"], item["pos"]) != (dd, rise, pos):
        bad.append((item["code"], (item["dd"], item["rise"], item["pos"]), (dd, rise, pos)))
check("与 K 线复算的 dd / rise / pos 完全一致", not bad, str(bad[:3]))

print("\n[5] 只看一条门槛 / 不过滤")
j2 = api("/api/nearhigh", {"source": "watchlist", "start": START, "end": END,
                           "up_pct": 0, "down_pct": 5, "sort": "dd"})
s2 = wait(j2["job_id"], "/api/nearhigh/status")
check("只留 dd 门槛时结果全满足 dd ≤ 5", all(r["dd"] <= 5 for r in s2["results"]),
      str([(r["code"], r["dd"]) for r in s2["results"]]))
check("dd 排序为升序（最贴新高的在最前）", [r["dd"] for r in s2["results"]]
      == sorted([r["dd"] for r in s2["results"]]))
j3 = api("/api/nearhigh", {"source": "watchlist", "start": START, "end": END,
                           "up_pct": 0, "down_pct": 0, "sort": "rise"})
s3 = wait(j3["job_id"], "/api/nearhigh/status")
check("两条都给 0 = 全池返回（接口层放行，前端拦）", len(s3["results"]) == len(wl), str(len(s3["results"])))

print("\n[6] 异常输入")
check("x% 超上限被拒", bool(api("/api/nearhigh", {"source": "watchlist", "up_pct": 501}).get("error")))
check("y% 为负被拒", bool(api("/api/nearhigh", {"source": "watchlist", "down_pct": -1}).get("error")))
check("排序名非法被拒", bool(api("/api/nearhigh", {"source": "watchlist", "sort": "xx"}).get("error")))
check("空股票池报错", bool(api("/api/nearhigh", {"source": "pool:not_exist"}).get("error")))
check("任务 id 不存在报错", bool(api("/api/nearhigh/status?id=nope").get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
