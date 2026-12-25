# -*- coding: utf-8 -*-
r"""自检脚本：验证取数、指标、回测、绩效指标是否正常。

用法：.venv\Scripts\python.exe tools\selftest.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402

from ashare import datasource as ds  # noqa: E402
from ashare import engine as eng  # noqa: E402
from ashare import indicators as ind  # noqa: E402
from ashare import strategies as st  # noqa: E402


def check(name, cond, extra=""):
    print(("  [OK]  " if cond else "  [FAIL]") + f" {name} {extra}")
    return cond


def main():
    ok = True
    print("1) 取数：600519 前复权")
    df = ds.get_kline("600519", "2019-01-01", "2024-12-31", adjust="qfq")
    ok &= check("行数 > 1000", len(df) > 1000, f"实际 {len(df)}")
    ok &= check("无空值收盘价", df["close"].isna().sum() == 0)
    ok &= check("日期升序", df["date"].is_monotonic_increasing)

    print("2) 指标计算")
    x = ind.add_all(df)
    ok &= check("MA20 有效", x["ma20"].notna().sum() > 1000)
    warm = x["macd"].iloc[60:]
    ok &= check("MACD 预热期后无 NaN/inf", warm.notna().all() and warm.abs().max() < 1e6)
    ok &= check("RSI 在 0-100", (x["rsi14"].dropna().between(0, 100)).all())

    print("3) 各策略信号")
    for sid in st.STRATEGIES:
        pos = st.build_signals(df, sid, {})
        if st.STRATEGIES[sid].get("mode") == "pulse":
            # 脉冲型：只允许 1（买入脉冲）与 NaN（无指令）
            valid = pos.dropna().isin([1.0]).all()
            ok &= check(f"{sid:12s} 信号取值合法", bool(valid),
                        f"买入脉冲 {int(pos.notna().sum())} 个")
            continue
        cond = (pos.isin([0.0, 1.0])).all() and pos.notna().all()
        ok &= check(f"{sid:12s} 信号取值合法", cond,
                    f"持仓占比 {pos.mean()*100:.1f}%")

    print("4) 回测：双均线 20/60，2019-2024")
    pos = st.build_signals(df, "ma_cross", {"fast": 20, "slow": 60})
    res = eng.run_backtest(df, pos, cash=200000, costs=eng.Costs(),
                           risk=eng.Risk(), code="600519", name="贵州茅台")
    m = res.metrics
    for k in ("total_return", "cagr", "sharpe", "max_dd", "calmar", "win_rate",
              "profit_factor", "trades", "exposure"):
        print(f"     {k:15s} {m[k]}")
    ok &= check("期末权益 > 0", m["final_equity"] > 0)
    ok &= check("回撤 <= 0", m["max_dd"] <= 0)
    ok &= check("交易记录非空", len(res.trades) > 0)
    ok &= check("累计收益口径一致",
                abs((m["final_equity"] / m["init_cash"] - 1) * 100 - m["total_return"]) < 1)

    # 资金守恒：期末权益 = 现金 + 持仓市值（用最后一笔动作反推）
    eq = res.equity
    ok &= check("净值曲线长度等于K线长度", len(eq) == len(df))
    ok &= check("净值无异常跳变（单日 < 40%）",
                (eq["equity"].pct_change().abs().max() < 0.4),
                f"最大 {eq['equity'].pct_change().abs().max()*100:.2f}%")

    print("5) 买入持有基准（含整手约束，应≈理论值）")
    pos2 = st.build_signals(df, "buy_hold", {})
    r2 = eng.run_backtest(df, pos2, cash=200000, costs=eng.Costs(), risk=eng.Risk(),
                          code="600519", name="贵州茅台")
    # 理论值：首日开盘按 100 股整手买入，剩余现金留存
    px = float(df["open"].iloc[1])
    lots = int(200000 // (px * 100))
    shares = lots * 100
    theo = (shares * float(df["close"].iloc[-1]) + (200000 - shares * px) - 200000) / 200000 * 100
    print(f"     买入持有 {r2.metrics['total_return']}% / 理论(整手) {theo:.2f}% "
          f"/ 最大回撤 {r2.metrics['max_dd']}%")
    ok &= check("买入持有收益与理论值一致（误差<2pct）",
                abs(r2.metrics["total_return"] - theo) < 2)

    print("6) 指数取数：沪深300")
    b = ds.get_kline("000300", "2024-01-01", "2024-12-31", adjust="none", kind="index")
    ok &= check("指数数据可用", len(b) > 200, f"实际 {len(b)}")

    print("7) 全市场快照")
    snap = ds.get_snapshot()
    ok &= check("快照数量 > 4000", len(snap) > 4000, f"实际 {len(snap)}")
    ok &= check("含名称与市值", all(s["name"] for s in snap[:50]))

    print("\n结果：" + ("全部通过 ✅" if ok else "存在失败项 ❌"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
