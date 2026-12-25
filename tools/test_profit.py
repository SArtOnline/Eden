"""波段收益排行自检：合成形态验口径 + 用 /api/kline 独立复算，与 /api/profit 逐只对齐。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_profit.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pandas as pd

sys.path.insert(0, ".")
from ashare import extremes as ext  # noqa: E402
from ashare import swingprofit as sp  # noqa: E402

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
        return json.loads(urllib.request.urlopen(BASE + path, timeout=120).read())
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=180).read())


def mkdf(close: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-01", periods=len(close)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "open": close, "high": close,
                         "low": close, "close": close})


# 一个干净的往返：12→10（造出首个谷）→13（+30%）→11.7（−10%）→15.21（+30%）→14.4（回落5.3%确认峰）
close = [12 - 0.25 * i for i in range(9)]          # 12 → 10
close += [10 + 0.2 * i for i in range(1, 16)]      # 10 → 13
close += [13 - 0.1625 * i for i in range(1, 9)]    # 13 → 11.7
close += [11.7 + 0.234 * i for i in range(1, 16)]  # 11.7 → 15.21
close += [15.21 - 0.2025 * i for i in range(1, 5)] # 15.21 → 14.4
df = mkdf(close)

print("\n[1] 完美波段与可实现的关系")
d = sp.analyze(df, pct=5, cost=0.12)
peaks, troughs = ext.zigzag([float(x) for x in close], 5)
check("切出 3 座峰 / 2 个谷（首个峰只当起点）", len(peaks) == 3 and len(troughs) == 2,
      f'{len(peaks)}/{len(troughs)}')
check("上涨段 = 2", d["legs"] == 2, str(d["legs"]))
check("完美波段复利 ≈ (1+30%)²-1 = 69%", abs(d["ideal_ret"] - 69.0) < 1.5, str(d["ideal_ret"]))
check("可实现 < 完美上界（确认滞后吃掉一块）", d["real_ret"] < d["ideal_ret"],
      f'real={d["real_ret"]} ideal={d["ideal_ret"]}')
check("滞后损耗 = 上界 − 可实现", abs(d["lag_bill"] - (d["ideal_ret"] - d["real_ret"])) < 0.02)
check("完成 2 个完整回合，无未平仓", d["trades"] == 2 and d["open_pos"] is None,
      f'trades={d["trades"]} open={d["open_pos"]}')
check("可实现已扣成本：单笔均净 < 上界单笔均幅",
      d["avg_trade"] is not None and d["avg_trade"] < d["avg_leg"],
      f'avg_trade={d["avg_trade"]} avg_leg={d["avg_leg"]}')
check("买入持有 = 最后/最初 - 1", abs(d["hold_ret"] - (close[-1] / close[0] - 1) * 100) < 0.02,
      f'{d["hold_ret"]} vs {(close[-1] / close[0] - 1) * 100:.2f}')
check("超额 = 可实现 − 持有", abs(d["edge"] - (d["real_ret"] - d["hold_ret"])) < 0.02)

print("\n[2] 单边下跌：没有上涨段，不该凭空赚钱")
downs = [20 - 0.25 * i for i in range(41)]
d2 = sp.analyze(mkdf(downs), pct=5, cost=0.12)
check("单边下跌 上涨段 = 0", d2["legs"] == 0, str(d2["legs"]))
check("单边下跌 完美波段 = 0%", abs(d2["ideal_ret"]) < 1e-6, str(d2["ideal_ret"]))
check("单边下跌 可实现 = 0%（空仓不亏）", abs(d2["real_ret"]) < 1e-6, str(d2["real_ret"]))
check("单边下跌 持有为负", d2["hold_ret"] < 0, str(d2["hold_ret"]))
check("单边下跌 超额为正（空仓跑赢持有）", d2["edge"] > 0, str(d2["edge"]))

print("\n[3] 成本敏感：成本越高可实现越低")
c0 = sp.analyze(df, pct=5, cost=0.0)["real_ret"]
c1 = sp.analyze(df, pct=5, cost=0.5)["real_ret"]
check("成本 0% 时最接近上界", c0 > c1, f'{c0} > {c1}')
check("成本 0% 时仍 < 完美上界（只剩滞后损耗）", c0 < sp.analyze(df, pct=5, cost=0)["ideal_ret"])
try:
    sp.analyze(mkdf([10, 11]), pct=5)
    check("样本不足应报错", False)
except ValueError:
    check("样本不足应报错", True)

# ---------------------------------------------------------------- 4. HTTP 端到端
print("\n[4] 与 /api/kline 独立复算对齐（自选股，近 2 年，p=5%/成本 0.12%）")
job = api("/api/profit", {"source": "watchlist", "start": "2024-12-01", "end": "2026-12-19",
                          "pct": 5, "cost": 0.12, "sort": "real_ret", "adjust": "qfq"})
if job.get("error"):
    check("统计能启动", False, str(job["error"]))
else:
    for _ in range(90):
        time.sleep(0.7)
        s = api("/api/profit/status?id=" + job["job_id"])
        if s["status"] == "done":
            break
    rows = {r["code"]: r for r in s["results"]}
    print(f"  完成 {len(rows)} 只，失败 {s['failed_count']}")
    bad = 0
    for code, r in rows.items():
        k = api(f"/api/kline?code={code}&adjust=qfq&start=2024-12-01&end=2026-12-19")
        c = [float(x[1]) for x in k["candle"]]
        dates = k["dates"]
        pk, tr = ext.zigzag(c, 5)
        # 独立复算完美波段
        seq = sorted(pk + tr, key=lambda x: x["idx"])
        ideal = 1.0
        prev = None
        legs = 0
        for e in seq:
            if prev is not None and e["kind"] == "peak":
                ideal *= e["price"] / prev["price"]
                legs += 1
            prev = e
        exp_ideal = round((ideal - 1) * 100, 2)
        # 独立复算确认交易
        real = 1.0
        entry = None
        trades = 0
        for e in seq:
            if e["kind"] == "trough":
                if entry is None:
                    entry = e
            elif entry is not None:
                real *= (c[e["confirm_idx"]] / c[entry["confirm_idx"]]) * (1 - 0.0012)
                trades += 1
                entry = None
        exp_real = round((real - 1) * 100, 2)
        okrow = (r["legs"] == legs and abs(r["ideal_ret"] - exp_ideal) < 0.05
                 and r["trades"] == trades and abs(r["real_ret"] - exp_real) < 0.05)
        if not okrow:
            bad += 1
        check(f"{code} 段{legs}/上界{exp_ideal}%/交易{trades}笔/可实现{exp_real}% 全对齐", okrow,
              f'接口 {r["legs"]}/{r["ideal_ret"]}/{r["trades"]}/{r["real_ret"]}')
    check("排序：可实现收益降序",
          all(rows[a]["real_ret"] >= rows[b]["real_ret"]
              for a, b in zip(list(rows)[:-1], list(rows)[1:])) if len(rows) > 1 else True)

print("\n[5] 异常输入")
bad2 = api("/api/profit", {"source": "watchlist", "pct": 0.1})
check("p% = 0.1 被拒", "error" in bad2, str(bad2.get("error")))
bad2 = api("/api/profit", {"source": "watchlist", "cost": 5})
check("成本 5% 被拒", "error" in bad2, str(bad2.get("error")))
bad2 = api("/api/profit", {"source": "manual", "codes": ""})
check("空股票池被拒", "error" in bad2, str(bad2.get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
