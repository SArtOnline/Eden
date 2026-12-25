"""节假日窗口回测 + 固定资金（不复利）自检。

覆盖：
  1. 策略注册：holiday_trade 存在、参数齐（before/after/scope）、needs_calendar
  2. 窗口构建：国内/外盘分开，含圣诞；x/y 夹取；事件数与日历对齐
  3. 信号：position_series 产出 0/1、落在买入日之前一根
  4. 引擎固定资金：每笔本金恒等（entry_cost≈初始资金）、权益=已平仓+现金+市值、
     固定 vs 复利在单调上涨序列上必然不同（复利 > 固定）
  5. 接口：/api/backtest fixed 字段、fixed_note、holiday 载荷（events/stats/by_kind）

用法：.venv\\Scripts\\python.exe tools\\test_holiday_bt.py
"""
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ashare import engine as eng          # noqa: E402
from ashare import holiday_trade as ht    # noqa: E402
from ashare import strategies as st       # noqa: E402

OK, FAIL = [], []
BASE = "http://127.0.0.1:8765"


def check(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra and not cond else ""))


def post(path, payload, timeout=120):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def synth(n=400, drift=0.004, seed=7):
    """构造一段确定性日线：缓慢上行 + 小幅波动，保证每笔都能成交。"""
    rng = np.random.default_rng(seed)
    ret = drift + rng.normal(0, 0.006, n)
    close = 50 * np.cumprod(1 + ret)
    dates = pd.bdate_range("2023-01-03", periods=n).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({
        "date": dates,
        "open": close * (1 + rng.normal(0, 0.001, n)),
        "high": close * 1.01, "low": close * 0.99, "close": close,
        "volume": np.full(n, 1e6),
    })


def main():
    print("[1] 策略注册")
    spec = st.STRATEGIES.get("holiday_trade")
    check("holiday_trade 已注册", bool(spec))
    keys = [p["key"] for p in (spec or {}).get("params", [])]
    check("参数 before/after/scope", keys[:3] == ["before", "after", "scope"], keys)
    check("needs_calendar=True", bool((spec or {}).get("needs_calendar")))
    check("说明里写明国内+外盘", "外盘" in (spec or {}).get("desc", ""))
    check("meta() 里有它", any(m["id"] == "holiday_trade" for m in st.meta()))

    print("[2] 窗口构建")
    df = synth()
    cal = df["date"].tolist()
    try:
        from app import market_calendar
        real_cal = market_calendar("2024-01-01", "2026-12-21")
    except Exception:  # noqa: BLE001
        real_cal = []
    check("取到沪深300真实日历", len(real_cal) > 400, len(real_cal))
    w_all = ht.build_windows(real_cal, 2, 2, "all")
    w_dom = ht.build_windows(real_cal, 2, 2, "domestic")
    w_for = ht.build_windows(real_cal, 2, 2, "foreign")
    check("all 非空", len(w_all) > 0, len(w_all))
    check("domestic ⊆ all", {x["label"] for x in w_dom} <= {x["label"] for x in w_all})
    check("foreign ⊆ all", {x["label"] for x in w_for} <= {x["label"] for x in w_all})
    check("all 事件数 = 国内 + 外盘", len(w_all) == len(w_dom) + len(w_for),
          (len(w_all), len(w_dom), len(w_for)))
    check("含圣诞（外盘）", any("圣诞" in x["label"] for x in w_for),
          [x["label"] for x in w_for][:8])
    check("含国庆（国内）", any("国庆" in x["label"] for x in w_dom),
          [x["label"] for x in w_dom][:8])
    ok_rows = [x for x in w_all if x["status"] == "ok"]
    check("有效事件 buy_date < post_date",
          all(x["buy_date"] < x["post_date"] for x in ok_rows), ok_rows[:1])
    # 合成日历里没有休市缺口（bdate 无空档），国内事件应为 0：口径不该靠"猜"
    synth_dom = ht.build_windows(cal, 2, 2, "domestic")
    check("无缺口日历 → 国内事件 0 个", len(synth_dom) == 0, len(synth_dom))
    # x 夹取：x=0 时买入日=节前最后一个交易日
    w0 = ht.build_windows(real_cal, 0, 0, "domestic")
    ok0 = [x for x in w0 if x["status"] == "ok"]
    check("x=0 时 buy_date == pre_date", all(x["buy_date"] == x["pre_date"] for x in ok0), ok0[:1])
    w_big = ht.build_windows(real_cal, 99, 99, "domestic")
    check("x/y 超上限夹到 60（不抛异常）", all(x["x"] == 60 and x["y"] == 60 for x in w_big))

    print("[3] 信号")
    pos = ht.position_series(df, w_all)
    check("信号长度一致", len(pos) == len(df))
    check("信号只有 0/1", set(np.unique(pos.to_numpy())) <= {0.0, 1.0}, set(np.unique(pos.to_numpy())))
    check("信号里有持仓段", float(pos.sum()) > 0, float(pos.sum()))
    sig = st.build_signals(df, "holiday_trade", {"before": 2, "after": 2, "scope": "all", "_calendar": cal})
    check("build_signals 走日历分支且非空", float(sig.sum()) > 0, float(sig.sum()))
    sig_bad = st.build_signals(df, "holiday_trade", {"before": 2, "after": 2, "scope": "all", "_calendar": None})
    check("没传日历时退回个股日期（不抛异常）", float(sig_bad.sum()) >= 0)

    print("[4] 引擎固定资金")
    pos2 = pd.Series([1.0] * 20 + [0.0] * 20 + [1.0] * 20 + [0.0] * (len(df) - 60), index=df.index)
    a = eng.run_backtest(df, pos2, cash=100000, code="600519", name="贵州茅台", fixed_capital=False)
    b = eng.run_backtest(df, pos2, cash=100000, code="600519", name="贵州茅台", fixed_capital=True)
    check("两笔都成交", len(a.trades) == 2 and len(b.trades) == 2, (len(a.trades), len(b.trades)))
    check("固定模式标记", b.metrics.get("fixed_capital") is True and a.metrics.get("fixed_capital") is False)
    # 每笔本金恒等：固定模式下两笔的买入金额（价×股）应当几乎一样
    inv = [t["entry_price"] * t["shares"] for t in b.trades]
    check("固定模式每笔本金几乎相等（差 <1%）",
          bool(inv) and abs(inv[0] - inv[1]) / max(inv) < 0.01, inv)
    check("固定模式每笔本金 ≈ 初始资金",
          bool(inv) and 0.9 * 100000 <= max(inv) <= 100000, inv)
    # 权益恒等式：末值 = 初始 + 已平仓（无持仓时）
    eq = b.equity["equity"].to_numpy()
    check("固定模式期末权益 = 初始 + 已平仓",
          abs(eq[-1] - (100000 + b.metrics["realized_pnl"])) < 1.0, (eq[-1], b.metrics["realized_pnl"]))
    check("固定模式权益不为零且连续", bool(np.all(eq > 0)))
    # 同一段行情，复利与固定必须给出不同结果（否则开关没生效）
    # 用更大涨幅 + 更多笔，避免"整手取整"把差异吃平
    df_hi = synth(seed=11, drift=0.03)
    pos3 = pd.Series(0.0, index=df_hi.index)
    for k in range(4):
        pos3.iloc[k * 40:k * 40 + 15] = 1.0
    hc = eng.run_backtest(df_hi, pos3, cash=100000, code="600519", name="贵州茅台", fixed_capital=False)
    hf = eng.run_backtest(df_hi, pos3, cash=100000, code="600519", name="贵州茅台", fixed_capital=True)
    inv_c = [t["entry_price"] * t["shares"] for t in hc.trades]
    inv_f = [t["entry_price"] * t["shares"] for t in hf.trades]
    check("复利：后一笔本金 > 前一笔（滚进去了）",
          len(inv_c) >= 2 and inv_c[-1] > inv_c[0] * 1.01, inv_c)
    # 整手约束下本金只能是"≤初始资金、且再买一手就超"的关系
    check("固定：每笔本金 ≤ 初始资金", all(x <= 100000 for x in inv_f), inv_f)
    check("固定：每笔都已顶到再买一手就买不起",
          all(100000 - x < t["entry_price"] * 100 for t, x in zip(hf.trades, inv_f)),
          [(t["entry_price"], round(x)) for t, x in zip(hf.trades, inv_f)])
    check("固定 ≠ 复利（收益不同）",
          abs(hc.metrics["total_return"] - hf.metrics["total_return"]) > 1e-3,
          (hc.metrics["total_return"], hf.metrics["total_return"]))
    check("上涨行情复利 ≥ 固定", hc.metrics["total_return"] >= hf.metrics["total_return"] - 1e-6,
          (hc.metrics["total_return"], hf.metrics["total_return"]))
    # 仓位比例 50%：固定模式下本金也应是 5 万左右
    c = eng.run_backtest(df, pos2, cash=100000, code="600519", name="贵州茅台",
                         fixed_capital=True, risk=eng.Risk(position_pct=0.5))
    inv2 = [t["entry_price"] * t["shares"] for t in c.trades]
    check("仓位 50% 时本金约一半", bool(inv2) and 0.4 * 100000 <= max(inv2) <= 0.51 * 100000, inv2)

    print("[5] 接口")
    base = dict(code="600519", strategy="holiday_trade",
                params={"before": 2, "after": 2, "scope": "all"},
                cash=1000000, start="2024-01-01", end="2026-12-21")
    d1 = post("/api/backtest", {**base, "fixed": False})
    d2 = post("/api/backtest", {**base, "fixed": True})
    check("接口无 error", "error" not in d1 and "error" not in d2, d1.get("error") or d2.get("error"))
    check("fixed 字段透传", d1["fixed"] is False and d2["fixed"] is True)
    check("固定时有 fixed_note", bool(d2.get("fixed_note")) and not d1.get("fixed_note"))
    check("metrics.fixed_capital", d2["metrics"].get("fixed_capital") is True)
    check("固定模式有 realized_pnl", isinstance(d2["metrics"].get("realized_pnl"), (int, float)))
    check("固定与复利收益不同", abs(d1["metrics"]["total_return"] - d2["metrics"]["total_return"]) > 1e-6,
          (d1["metrics"]["total_return"], d2["metrics"]["total_return"]))
    h = d2.get("holiday") or {}
    for k in ("events", "stats", "by_kind", "x", "y", "scope_cn", "notes"):
        check(f"holiday 有 {k}", k in h)
    check("holiday.x/y 回显", h.get("x") == 2 and h.get("y") == 2)
    check("holiday.events 非空", len(h.get("events") or []) > 0, len(h.get("events") or []))
    check("by_kind 含国内与外盘",
          {k["kind"] for k in (h.get("by_kind") or [])} == {"domestic", "foreign"},
          h.get("by_kind"))
    ev = (h.get("events") or [])[0]
    for k in ("label", "kind", "buy_date", "sell_date", "ret", "status"):
        check(f"事件含 {k}", k in ev)
    stt = h.get("stats") or {}
    check("stats.valid ≤ events", (stt.get("valid") or 0) <= (stt.get("events") or 0))
    check("stats 有 compound / win_rate", "compound" in stt and "win_rate" in stt)
    # 范围筛选：仅外盘时不含国内事件
    d3 = post("/api/backtest", {**base, "params": {"before": 1, "after": 1, "scope": "foreign"}})
    kinds = {e["kind"] for e in (d3.get("holiday") or {}).get("events") or []}
    check("scope=foreign 只有外盘事件", kinds == {"foreign"}, kinds)

    print(f"\n通过 {len(OK)} / {len(OK) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  - " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
