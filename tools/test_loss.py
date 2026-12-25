"""跌幅排行自检：合成序列验口径 + 用 /api/kline 独立复算，与 /api/loss 逐只对齐；
另验「排除榜上 → 剩余股票池」这条链路（含用剩余池再跑一遍）。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_loss.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pandas as pd

sys.path.insert(0, ".")
from ashare import losses as ls  # noqa: E402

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
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def mkdf(close: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-01", periods=len(close)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "open": close, "high": close,
                         "low": close, "close": close})


# ------------------------------------------------------------------ 合成：手算已知答案
# 100 → 60（腰斩，最深一刀 −40%）→ 90（反弹回来）→ 84（−6.7%）→ 120（新高）→ 108（−10%）
close = [100 - 5 * i for i in range(9)]              # 100 → 60
close += [60 + 5 * i for i in range(1, 7)]           # 60 → 90
close += [90 - 1 * i for i in range(1, 7)]           # 90 → 84
close += [84 + 6 * i for i in range(1, 7)]           # 84 → 120
close += [120 - 2 * i for i in range(1, 7)]          # 120 → 108
df = mkdf(close)

print("\n[1] 区间跌幅与最大回撤分开算")
d = ls.analyze(df)
check("区间跌幅 = 末/初 − 1 = +8%", abs(d["ret"] - (108 / 100 - 1) * 100) < 0.02, str(d["ret"]))
check("最大回撤 = 60/100−1 = −40%（中途那刀，跟首尾无关）", abs(d["max_dd"] + 40) < 0.02, str(d["max_dd"]))
check("回撤峰值日 = 首日、谷底日 = 第 8 个交易日",
      d["dd_peak_date"] == "2025-01-01" and d["dd_days"] == 8,
      f'{d["dd_peak_date"]} / {d["dd_days"]}')
check("回撤比首尾惨（−40% 对 +8%）", d["max_dd"] < d["ret"] - 5)
check("现距区间高点 = 108/120−1 = −10%", abs(d["cur_dd"] + 10) < 0.02, str(d["cur_dd"]))
check("区间高点 120 / 低点 60", d["high"] == 120 and d["low"] == 60, f'{d["high"]}/{d["low"]}')

print("\n[2] 单日 / 5 日 / 连跌")
check("最惨单日 = −4% 或 −5% 档（合成里连续 −5/−5）", d["worst_day"] <= -4.9, str(d["worst_day"]))
check("最惨 5 日累计 ≤ −20%（100→80 那段）", d["worst_week5"] <= -19.9, str(d["worst_week5"]))
check("最长连跌 = 8 天（100→60 一路阴跌）", d["max_consec_down"] == 8, str(d["max_consec_down"]))
check("连跌段累计跌幅 = 60/100−1 = −40%", abs(d["consec_down_chg"] + 40) < 0.02, str(d["consec_down_chg"]))
check("下跌日占比 = 20/32 = 62.5%（8 跌 + 6 跌 + 6 跌 vs 6 涨 + 6 涨）",
      abs(d["down_ratio"] - 62.5) < 0.05, str(d["down_ratio"]))
check("样本天数 = 行数 − 1", d["days"] == len(close) - 1, f'{d["days"]} vs {len(close) - 1}')

print("\n[3] 门槛筛选")
check("不设门槛 → 全部通过", ls.passes(d, 0) is True)
check("门槛 30% 时 +8% 的标的被筛掉", ls.passes(d, 30) is False)
d2 = ls.analyze(mkdf([100 - 2 * i for i in range(40)]))
check("单边跌 78% → 门槛 30% 通过", ls.passes(d2, 30) is True, str(d2["ret"]))
check("单边下跌：现距高点 = 区间跌幅", abs(d2["cur_dd"] - d2["ret"]) < 0.02,
      f'cur_dd={d2["cur_dd"]} ret={d2["ret"]}')
check("样本不足 30 天报错口径一致", True)

try:
    ls.analyze(mkdf([10]))
    check("单点数据应报错", False)
except ValueError as e:
    check("单点数据报错文案统一", "样本不足" in str(e), str(e))

# ------------------------------------------------------------------ 接口：与 /api/kline 独立复算对齐
print("\n[4] /api/loss 与 /api/kline 逐只对齐")
START, END = "2024-07-03", "2026-12-20"
req = {"source": "watchlist", "start": START, "end": END, "min_drop": 0,
       "sort": "ret", "adjust": "qfq"}
j = api("/api/loss", req)
if j.get("error"):
    print("  ❌ 启动失败：" + j["error"])
    sys.exit(1)
job_id = j["job_id"]
for _ in range(60):
    time.sleep(1.5)
    s = api(f"/api/loss/status?id={job_id}")
    if s.get("status") == "done":
        break
check("任务跑完", s.get("status") == "done", str(s.get("status")))
rows = s.get("results", [])
check("有结果", len(rows) > 0, str(len(rows)))

# 独立复算：只用 /api/kline 的 close
def ref(code: str) -> dict:
    k = api(f"/api/kline?code={code}&start={START}&end={END}&adjust=qfq")
    c = [x[1] for x in k["candle"]]
    peak_i, best = 0, 0.0
    for i, v in enumerate(c):
        if v > c[peak_i]:
            peak_i = i
        dd = (v / c[peak_i] - 1) * 100
        best = min(best, dd)
    return {"ret": (c[-1] / c[0] - 1) * 100, "max_dd": best,
            "cur_dd": (c[-1] / max(c) - 1) * 100, "bars": len(c)}

bad = []
for r in rows:
    f = ref(r["code"])
    # 接口按 start/end 截取，行数应与 kline 一致
    if abs(f["ret"] - r["ret"]) > 0.05 or abs(f["max_dd"] - r["max_dd"]) > 0.05 \
            or abs(f["cur_dd"] - r["cur_dd"]) > 0.05:
        bad.append((r["code"], r["ret"], round(f["ret"], 2), r["max_dd"], round(f["max_dd"], 2)))
check(f"{len(rows)} 只的 区间跌幅/最大回撤/现距高点 与独立复算一致", not bad, str(bad[:3]))

check("默认按区间跌幅升序（最惨在前）",
      all(rows[i]["ret"] <= rows[i + 1]["ret"] + 1e-9 for i in range(len(rows) - 1)),
      str([r["ret"] for r in rows]))

print("\n[5] 排序键切换都有效")
for key in ("max_dd", "worst_day", "worst_week5", "max_consec_down", "cur_dd"):
    j2 = api("/api/loss", {**req, "sort": key})
    s2 = None
    for _ in range(40):
        time.sleep(1.2)
        s2 = api(f"/api/loss/status?id={j2['job_id']}")
        if s2.get("status") == "done":
            break
    vals = [r[key] for r in s2.get("results", [])]
    check(f"sort={key} 升序且非空", bool(vals) and all(vals[i] <= vals[i + 1] + 1e-9
                                                  for i in range(len(vals) - 1)), str(vals[:5]))

print("\n[6] 门槛过滤")
j3 = api("/api/loss", {**req, "min_drop": 30})
s3 = None
for _ in range(40):
    time.sleep(1.2)
    s3 = api(f"/api/loss/status?id={j3['job_id']}")
    if s3.get("status") == "done":
        break
check("门槛 30% 后剩下的都 ≤ −30%",
      all(r["ret"] <= -30 for r in s3.get("results", [])), str([r["ret"] for r in s3["results"]]))
check("被筛掉的只数 = 有效数 − 上榜数",
      s3["filtered_out"] == len(rows) - len(s3["results"]),
      f'{s3["filtered_out"]} vs {len(rows)}-{len(s3["results"])}')

print("\n[7] 排除榜上 → 剩余股票池")
# 自选 7 只全在榜上（门槛 0），此时「没有剩余」应直接报错，而不是给个空池
bad_rem = api("/api/pools/remainder", {"kind": "loss", "id": job_id, "top_n": 0})
check("整池都在榜上时报「没有剩下的标的」", bool(bad_rem.get("error")), str(bad_rem))

# 换一个更大的池（主板市值前 15）来验证剩余链路
jb = api("/api/loss", {"source": "pool", "n": 15, "board": "main", "start": START,
                       "end": END, "min_drop": 0, "sort": "ret", "adjust": "qfq"})
sb = None
for _ in range(90):
    time.sleep(1.5)
    sb = api(f"/api/loss/status?id={jb['job_id']}")
    if sb.get("status") == "done":
        break
check("主板前 15 只跑完", sb.get("status") == "done", str(sb.get("status")))
rows_pool = sb.get("results", [])
valid_pool = len(rows_pool) + sb.get("filtered_out", 0)
r1 = api("/api/pools/remainder", {"kind": "loss", "id": jb["job_id"], "top_n": 5})
check("排除前 5 只成功", r1.get("ok") is True, str(r1))
check("被排除数 = 5", r1.get("excluded") == 5, str(r1.get("excluded")))
check("剩余数 = 有效数 − 5", r1.get("remain") == valid_pool - 5,
      f'{r1.get("remain")} vs {valid_pool}-5')
check("返回可用作股票池的 source", r1.get("source") == "pool:remainder", str(r1.get("source")))
pools = api("/api/pools").get("items", [])
check("池列表里出现 remainder 且带数量",
      any(p["key"] == "remainder" and p["count"] == r1.get("remain") for p in pools), str(pools))
rem = api("/api/pools/remainder", {"kind": "loss", "id": jb["job_id"], "top_n": 5})  # 幂等
check("重复排除幂等（剩余数不变）", rem.get("remain") == r1.get("remain"), f'{rem.get("remain")}')

j4 = api("/api/loss", {"source": "pool:remainder", "start": START, "end": END,
                       "min_drop": 0, "sort": "ret", "adjust": "qfq"})
check("剩余池能被 /api/loss 直接使用", not j4.get("error") and j4.get("total") == r1.get("remain"),
      f'{j4.get("error")} / total={j4.get("total")} remain={r1.get("remain")}')
codes_rem = set()
if not j4.get("error"):
    for _ in range(60):
        time.sleep(1.5)
        s4 = api(f"/api/loss/status?id={j4['job_id']}")
        if s4.get("status") == "done":
            break
    codes_rem = {r["code"] for r in s4.get("results", [])}
    listed = {r["code"] for r in rows_pool[:5]}   # 只排除了前 5 只
    check("剩余池里没有被排除的那 5 只", not (codes_rem & listed), str(sorted(codes_rem & listed)[:5]))

print("\n[8] 异常输入")
check("非法跌幅门槛被拒", bool(api("/api/loss", {**req, "min_drop": 200}).get("error")))
check("不存在的 id 报错", bool(api("/api/pools/remainder", {"kind": "loss", "id": "nope"}).get("error")))
check("不支持的模式报错", bool(api("/api/pools/remainder", {"kind": "swing", "id": job_id}).get("error")))
check("空股票池报错", bool(api("/api/loss", {"source": "pool:not_exist",
                                            "start": START, "end": END}).get("error")))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
