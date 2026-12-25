"""连涨连跌统计自检：先验纯函数，再用 /api/kline 的收盘价独立复算一遍，与 /api/streak 逐只对齐。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_streak.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pandas as pd

sys.path.insert(0, ".")
from ashare import streaks as stk  # noqa: E402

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


def mkdf(close: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-01", periods=len(close)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "close": close})


def api(path: str, body: dict | None = None):
    url = BASE + path
    if body is None:
        return json.loads(urllib.request.urlopen(url, timeout=120).read())
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=180).read())


# ---------------------------------------------------------------- 1. 纯函数
print("\n[1] runs_of 切段")
close = [10, 11, 12, 13, 12, 11, 14]
runs = stk.runs_of(close)
check("段数 = 3（涨3/跌2/涨1）", len(runs) == 3, str(runs))
check("第1段 涨3天", runs[0]["dir"] == 1 and runs[0]["days"] == 3, str(runs[0]))
check("第1段涨幅 = (13/10-1)*100 = 30%", abs(runs[0]["gain"] - 30.0) < 1e-6, str(runs[0]["gain"]))
check("第2段 跌2天 且跌幅 = (11/13-1)*100",
      runs[1]["dir"] == -1 and runs[1]["days"] == 2 and abs(runs[1]["gain"] + 15.3846) < 1e-3,
      str(runs[1]))
check("第3段 end_idx = 6（进行中）", runs[2]["end_idx"] == 6, str(runs[2]))

print("\n[2] 平盘与边界")
runs = stk.runs_of([10, 11, 11, 12])
check("平盘日打断：切成两段各1天", [(r["dir"], r["days"]) for r in runs] == [(1, 1), (1, 1)], str(runs))
check("空/单点序列不报错", stk.runs_of([]) == [] and stk.runs_of([10]) == [])
runs = stk.runs_of([10, 10, 10])
check("全平盘无段", runs == [], str(runs))

print("\n[3] analyze 聚合")
d = stk.analyze(mkdf(close))
check("up_runs=2 / down_runs=1", d["up_runs"] == 2 and d["down_runs"] == 1, str(d["up_runs"]))
check("上涨日 4 天 / 下跌日 2 天", d["up_days"] == 4 and d["down_days"] == 2,
      f"{d['up_days']}/{d['down_days']}")
check("上涨日占比 = 66.67%", abs(d["up_share"] - 66.67) < 0.01, str(d["up_share"]))
check("占比三项合计 100", abs(d["up_share"] + d["down_share"] + d["flat_days"] / d["chg_days"] * 100 - 100) < 0.02)
check("最长连涨 = 3、最长连跌 = 2", d["max_up_len"] == 3 and d["max_down_len"] == 2)
check("当前连击 = +1（末段进行中）", d["cur_days"] == 1 and d["cur"]["dir"] == 1, str(d["cur"]))
check("当前累计涨幅 = (14/11-1)*100", abs(d["cur_gain"] - 27.27) < 0.01, str(d["cur_gain"]))
check("连涨分布合计 = 连涨段数",
      sum(x["count"] for x in d["dist_up"]) == d["up_runs"]
      and sum(x["count"] for x in d["dist_down"]) == d["down_runs"])

# 全涨序列：只有一段，没有进行中之外的段
d2 = stk.analyze(mkdf([10 + i for i in range(40)]))
check("单调上涨：1 段、长 39 天、无连跌", d2["up_runs"] == 1 and d2["max_up_len"] == 39
      and d2["down_runs"] == 0, str(d2["up_runs"]))

# 近期窗口：把末段之外全放到窗口外
d3 = stk.analyze(mkdf([10, 11, 12, 11, 10, 11, 12, 13, 14, 15]), recent_n=5)
check("近期窗口按「窗口内出现过的段」计数（跨起点的段也算）", d3["recent_up_runs"] == 1 and d3["recent_down_runs"] == 0,
      f'{d3["recent_up_runs"]}/{d3["recent_down_runs"]}')
check("跨窗口起点的段只按窗口内天数计长", d3["recent_max_up_len"] == 5,
      str(d3["recent_max_up_len"]))
check("全区间段数仍为 3", d3["runs"] == 3, str(d3["runs"]))

# ---------------------------------------------------------------- 4. HTTP 端到端
print("\n[4] 与 /api/kline 独立复算对齐（自选股，近 2 年）")
codes = [x["code"] for x in api("/api/watchlist")["items"]] or ["600036"]
job = api("/api/streak", {"source": "watchlist", "codes": ",".join(codes),
                          "start": "2024-12-01", "end": "2026-12-19",
                          "recent_n": 60, "sort": "runs", "adjust": "qfq"})
if job.get("error"):
    print("  ❌ 启动失败：", job["error"])
    fail += 1
else:
    for _ in range(80):
        time.sleep(0.7)
        s = api("/api/streak/status?id=" + job["job_id"])
        if s["status"] == "done":
            break
    rows = {r["code"]: r for r in s["results"]}
    print(f"  完成 {len(rows)} 只，失败 {s['failed_count']}")
    for code in codes:
        k = api(f"/api/kline?code={code}&adjust=qfq&start=2024-12-01&end=2026-12-19")
        c = [float(x[1]) for x in k["candle"]]          # candle = [open, close, low, high]
        n = len(c)
        # 独立复算：手工切段
        ups = dns = 0
        maxu = maxd = 0
        i = 1
        while i < n:
            sg = 1 if c[i] > c[i - 1] else (-1 if c[i] < c[i - 1] else 0)
            if sg == 0:
                i += 1
                continue
            j = i
            while j + 1 < n and ((c[j + 1] > c[j]) if sg == 1 else (c[j + 1] < c[j])):
                j += 1
            ln = j - (i - 1)
            if sg == 1:
                ups += 1
                maxu = max(maxu, ln)
            else:
                dns += 1
                maxd = max(maxd, ln)
            i = j + 1
        cur = 0
        if n > 1:
            sg = 1 if c[-1] > c[-2] else (-1 if c[-1] < c[-2] else 0)
            if sg:
                cur = 1
                t = n - 1
                while t - 1 >= 1 and ((c[t - 1] > c[t - 2]) if sg == 1 else (c[t - 1] < c[t - 2])):
                    cur += 1
                    t -= 1
                cur *= sg
        r = rows.get(code)
        if not r:
            check(f"{code} 出现在结果里", False)
            continue
        check(f"{code} 段数 {r['up_runs']}/{r['down_runs']} 与独立复算一致",
              r["up_runs"] == ups and r["down_runs"] == dns,
              f"接口 {r['up_runs']}/{r['down_runs']} vs 复算 {ups}/{dns}")
        check(f"{code} 最长连涨/连跌 {r['max_up_len']}/{r['max_down_len']} 一致",
              r["max_up_len"] == maxu and r["max_down_len"] == maxd,
              f"接口 {r['max_up_len']}/{r['max_down_len']} vs 复算 {maxu}/{maxd}")
        check(f"{code} 当前连续 {r['cur_days']} = 复算 {cur}", r["cur_days"] == cur,
              f"{r['cur_days']} vs {cur}")

print("\n[5] 排序与异常输入")
check("默认按连击总段数降序",
      all(rows[a]["runs"] >= rows[b]["runs"] for a, b in zip(list(rows)[:-1], list(rows)[1:]))
      if len(rows) > 1 else True)
bad = api("/api/streak", {"source": "watchlist", "recent_n": 2})
check("近期窗口 2 被拒", "error" in bad, str(bad.get("error")))
bad = api("/api/streak", {"source": "manual", "codes": ""})
check("空股票池被拒", "error" in bad, str(bad.get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
