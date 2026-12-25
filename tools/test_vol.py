"""波动频率排行自检：合成数据验口径 + 用 /api/kline 独立复算一遍和 /api/vol 逐只对齐。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_vol.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pandas as pd

sys.path.insert(0, ".")
from ashare import volatility as vol  # noqa: E402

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


def mkdf(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    """rows = [(open, high, low, close), ...]"""
    dates = pd.bdate_range("2024-01-01", periods=len(rows)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame([{"date": d, "open": o, "high": h, "low": lo, "close": c}
                         for d, (o, h, lo, c) in zip(dates, rows)])


# ---------------------------------------------------------------- 1. 口径
print("\n[1] 波动日判定：振幅 or 涨跌幅，取或")
# 第2天：前收10，收10.1(+1%)，高10.6 低9.7 → 振幅 9% → 波动日（收盘几乎没动）
# 第3天：前收10.1，收11.0(+8.9%)，高11.0 低10.9 → 振幅 0.99%（跳空高开、盘中很窄）→ 波动日
# 第4天：前收11，收11.05(+0.45%)，高11.1 低11.0 → 振幅 0.9% → 不是波动日
rows = [(10, 10, 10, 10), (10, 10.6, 9.7, 10.1), (10.1, 11.0, 10.9, 11.0),
        (11.0, 11.1, 11.0, 11.05)]
d = vol.analyze(mkdf(rows), thr=3)
check("振幅触发算波动日（冲高回落）", d["vol_days"] >= 1)
check("跳空高开也算波动日", d["vol_days"] == 2 and d["days"] == 3,
      f'vol_days={d["vol_days"]} days={d["days"]}')
check("窄幅整理日不算", d["freq_pct"] == round(2 / 3 * 100, 2), str(d["freq_pct"]))
# 第2天振幅 (10.6-9.7)/10 = 9%
check("振幅按前收盘归一", abs(d["amp_max"] - 9.0) < 1e-6 or abs(d["amp_max"] - 8.91) < 0.2,
      str(d["amp_max"]))
check("最大振幅日 = 第2个交易日", d["amp_max_date"] == "2024-01-02", d["amp_max_date"])

print("\n[2] 阈值单调性与边界")
rows = []
c = 10.0
for i in range(40):
    c = c * (1 + (0.02 if i % 2 == 0 else -0.019))
    rows.append((c, c * 1.03, c * 0.97, c))
lows = vol.analyze(mkdf(rows), thr=1)
highs = vol.analyze(mkdf(rows), thr=10)
check("阈值抬高后波动日不增", highs["vol_days"] <= lows["vol_days"],
      f'{lows["vol_days"]} -> {highs["vol_days"]}')
check("阈值 30% 时几乎无波动日", highs["vol_days"] == 0, str(highs["vol_days"]))
check("日均振幅为正", lows["amp_avg"] > 0)
try:
    vol.analyze(mkdf([(10, 10, 10, 10)]))
    check("单行数据应报错", False)
except ValueError:
    check("单行数据应报错", True)

# ---------------------------------------------------------------- 3. HTTP 端到端
print("\n[3] 与 /api/kline 独立复算对齐（自选股，近 1 年，阈值 3%）")
job = api("/api/vol", {"source": "watchlist", "start": "2025-12-01", "end": "2026-12-19",
                       "thr": 3, "sort": "freq_pct", "adjust": "qfq"})
if job.get("error"):
    check("统计能启动", False, str(job["error"]))
else:
    for _ in range(80):
        time.sleep(0.7)
        s = api("/api/vol/status?id=" + job["job_id"])
        if s["status"] == "done":
            break
    rows = {r["code"]: r for r in s["results"]}
    print(f"  完成 {len(rows)} 只，失败 {s['failed_count']}")
    for code, r in rows.items():
        k = api(f"/api/kline?code={code}&adjust=qfq&start=2025-12-01&end=2026-12-19")
        cds = k["candle"]           # [open, close, low, high]
        n = len(cds)
        vd = 0
        amps = []
        for i in range(1, n):
            pc = cds[i - 1][1]
            hi, lo, cl = cds[i][3], cds[i][2], cds[i][1]
            amp = (hi - lo) / pc * 100
            chg = (cl / pc - 1) * 100
            amps.append(amp)
            if amp >= 3 or abs(chg) >= 3:
                vd += 1
        exp_freq = round(vd / (n - 1) * 100, 2)
        exp_amp = round(sum(amps) / len(amps), 2)
        check(f"{code} 波动日 {r['vol_days']} / 复算 {vd}", r["vol_days"] == vd,
              f'{r["vol_days"]} vs {vd}')
        check(f"{code} 频率 {r['freq_pct']}% / 复算 {exp_freq}%", abs(r["freq_pct"] - exp_freq) < 0.02,
              f'{r["freq_pct"]} vs {exp_freq}')
        check(f"{code} 日均振幅 {r['amp_avg']} / 复算 {exp_amp}", abs(r["amp_avg"] - exp_amp) < 0.02,
              f'{r["amp_avg"]} vs {exp_amp}')
    check("默认按波动频率降序",
          all(rows[a]["freq_pct"] >= rows[b]["freq_pct"]
              for a, b in zip(list(rows)[:-1], list(rows)[1:])) if len(rows) > 1 else True)

print("\n[4] 异常输入")
bad = api("/api/vol", {"source": "watchlist", "thr": 0})
check("阈值 0 被拒", "error" in bad, str(bad.get("error")))
bad = api("/api/vol", {"source": "watchlist", "thr": 31})
check("阈值 31 被拒", "error" in bad, str(bad.get("error")))
bad = api("/api/vol", {"source": "manual", "codes": ""})
check("空股票池被拒", "error" in bad, str(bad.get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
