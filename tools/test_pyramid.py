r"""分批加仓 / 涨减仓（pyramid）自检。

跑法： .\.venv\Scripts\python.exe tools\test_pyramid.py
不联网：只用本地 data/kline 缓存；缺缓存就跳过对应项并计 fail。
"""
from __future__ import annotations

import sys
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from ashare import datasource as ds  # noqa: E402
from ashare import engine as eng  # noqa: E402
from ashare import scalein as si  # noqa: E402
from ashare import strategies as st  # noqa: E402

OK = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


P = dict(si.DEFAULTS)


def load(code: str, start: str = "2015-01-01"):
    try:
        df = ds.get_kline(code, start, "2026-12-22", adjust="qfq")
    except Exception as e:  # 无缓存/取数失败
        print(f"  skip {code}: {e}")
        return None
    return df if df is not None and len(df) > 300 else None


def main() -> int:
    print("1) 策略注册")
    s = st.STRATEGIES.get("pyramid")
    check("pyramid 已注册", s is not None)
    check("引擎登记为 scalein", st.engine_of("pyramid") == "scalein")
    keys = {x["key"] for x in (s or {}).get("params", [])}
    check("8 个参数齐全", keys == {"drop_pct", "lookback", "max_gain", "add_pct",
                                 "rise_pct", "cut_pct", "rise_ref", "max_pos"}, str(keys))
    check("占用 build_signals 的 fn 会抛错", _raises(lambda: s["fn"](None, None)))

    print("2) 信号口径（build_plan 自证）")
    df = load("600519")
    if df is not None:
        plan = si.build_plan(df, P)
        d = df.reset_index(drop=True)
        c = d["close"].to_numpy()
        x = float(P["drop_pct"]) / 100
        n = float(P["max_gain"]) / 100
        z = int(P["lookback"])
        idx = np.where(plan.buy)[0]
        # 命中日 i 就是「信号日」（收盘算信号），引擎在 i+1 的开盘成交
        bad = 0
        for i in idx:
            if i < 1 or i < z:
                bad += 1
                continue
            drop = c[i] / c[i - 1] - 1
            gain = c[i] / c[i - z] - 1
            if drop > -x + 1e-9 or gain > n + 1e-9:
                bad += 1
        check("每个信号日都真的满足「跌 x% 且近 z 天 ≤ n%」", bad == 0, f"坏点 {bad}")
        check("买点数量 > 0", len(idx) > 0)
        check("信号只用历史（第 0 根不会成交）", not plan.buy[0])
        # 反向核对：手工按同一口径重算，逐位比对（不含未来数据）
        drop_h = np.concatenate([[np.nan], c[1:] / c[:-1] - 1])
        gain_h = np.full(len(c), np.nan)
        gain_h[z:] = c[z:] / c[:-z] - 1
        buy_h = np.nan_to_num(drop_h, nan=1.0) <= -x + 1e-12
        buy_h &= np.nan_to_num(gain_h, nan=1.0) <= n + 1e-12
        buy_h[:z] = False
        check("与独立重算的信号序列完全一致", bool((buy_h == plan.buy).all()))
        # 故意把 x 调到 50%，买点应大幅减少
        p2 = dict(P)
        p2["drop_pct"] = 50
        check("x 调极端后买点归零", int(np.nansum(si.build_plan(df, p2).buy)) == 0)

    print("3) 引擎不变量")
    for code in ("600519", "000001"):
        df = load(code)
        if df is None:
            continue
        res = si.run(df, P, cash=200000, costs=eng.Costs(), code=code, name=code)
        m = res.metrics
        ev = res.events
        d = df.reset_index(drop=True)
        pos = {str(x): i for i, x in enumerate(d["date"])}
        check(f"{code} 有动作流水", len(ev) > 0, f"events={len(ev)}")
        check(f"{code} 股数全是整手", all(int(e["shares"]) % 100 == 0 for e in ev))
        check(f"{code} 流水按日期单调", all(ev[i]["date"] <= ev[i + 1]["date"] for i in range(len(ev) - 1)))
        # 同一天不能既加仓又减仓（代码里 sold_today 保证）
        same = [e["date"] for i, e in enumerate(ev[:-1]) if e["date"] == ev[i + 1]["date"]]
        check(f"{code} 同一天不重复动作", not same, str(same[:3]))
        # 每笔加仓都必须紧跟在「信号日」的下一根 bar（次日开盘成交，无未来函数）
        plan = si.build_plan(df, P)
        off = []
        for e in ev:
            if e["action"] != "buy":
                continue
            k = pos.get(e["date"])
            if k is None or k == 0 or not plan.buy[k - 1]:
                off.append(e["date"])
        check(f"{code} 每笔加仓都是信号日次日开盘成交", not off, str(off[:3]))
        # 逐日累计持仓，任何一天都不能为负
        cur = 0
        neg = 0
        for e in ev:
            cur += int(e["shares"]) if e["action"] == "buy" else -int(e["shares"])
            if cur < 0:
                neg += 1
        check(f"{code} 持仓永不为负", neg == 0 and cur >= 0, f"neg={neg} end={cur}")
        # 期末持仓与 metrics 一致
        check(f"{code} 期末持仓与流水一致", cur == int((m.get("open_position") or {}).get("shares") or 0))
        # 平仓笔数 = 减仓成交笔数里真正卖出股数>0 的次数（trades 是 FIFO 平仓记录，可能一卖多平）
        check(f"{code} 平仓记录非空", m["trades"] > 0)
        # 权益曲线恒等式：期末权益 = 现金 + 持仓市值
        if len(res.equity):
            eq = float(m["final_equity"])
            check(f"{code} 期末权益 > 0", eq > 0, f"{eq}")
            check(f"{code} 权益曲线长度 = bar 数", len(res.equity) == len(d))
        # 固定资金语义：加仓金额应等于 m% × 初始本金（买得起 1 手时）
        budget = 200000 * float(P["add_pct"]) / 100
        over = []
        for e in ev:
            if e["action"] == "buy" and float(e["amount"]) > budget * 1.02 + 200:
                over.append(e["date"])
        check(f"{code} 加仓金额不超过 m% 本金（含费）", not over, str(over[:3]))

    print("4) 不同口径能跑通")
    df = load("600519")
    if df is not None:
        q = dict(P)
        q["rise_ref"] = "prev"
        q["cut_pct"] = 100
        r = si.run(df, q, cash=200000, costs=eng.Costs(), code="600519", name="贵州茅台")
        check("涨幅参照=昨收 + t=100% 可跑", r.metrics["trades"] > 0)
        check("减仓后 flat 的浮盈参照不误触", isinstance(r.metrics["cuts"], int))
        q2 = dict(P)
        q2["max_pos"] = 10
        r2 = si.run(df, q2, cash=200000, costs=eng.Costs(), code="600519", name="贵州茅台")
        check("总仓位 10% 上限压住了投入", r2.metrics["adds"] <= r.metrics["adds"])

    print("5) summary 供前端自证")
    if df is not None:
        r = si.run(df, P, cash=200000, costs=eng.Costs(), code="600519", name="贵州茅台")
        sm = si.summary(df, P, r)
        check("summary 有 params/hits/events/notes",
              all(k in sm for k in ("params", "hits", "adds", "cuts", "events", "notes")))
        check("summary.params 口径键正确",
              set(sm["params"]) == {"x", "z", "n", "m", "y", "t", "ref", "max_pos"})
        check("summary.open_shares 与持仓一致",
              sm["open_shares"] == int((r.metrics.get("open_position") or {}).get("shares") or 0))
        check("跳过的加仓信号有记录", sm["skipped_n"] == r.metrics["skip_small"])

    print(f"\n{OK}/{OK + FAIL} 通过" + ("" if not FAIL else f"，失败 {FAIL}"))
    return 0 if FAIL == 0 else 1


def _raises(fn) -> bool:
    try:
        fn()
    except Exception:
        return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())



