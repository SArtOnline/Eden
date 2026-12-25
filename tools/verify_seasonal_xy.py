# -*- coding: utf-8 -*-
"""独立复核：ashare/seasonal.py 的「前 x 天买入 → 后 y 天卖出」口径。

刻意不复用 seasonal.py 的任何函数——用 pandas DatetimeIndex + 布尔索引另写一套，
逐条对拍：样本年数 n、买→锚均值、锚→卖均值、持有均值、胜率、中位数、
每年买入日/卖出日/持有收益、因停牌被排除的年份。

用法：.venv/Scripts/python.exe tools/verify_seasonal_xy.py
"""
import os
import sys
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from ashare import seasonal as sea          # noqa: E402

MAXGAP = 12


def ref(df: pd.DataFrame, month: int, day: int, x: int, y: int, this_year: int, tol: int = 7):
    d = df.copy()
    d["dt"] = pd.to_datetime(d["date"])
    d = d.sort_values("dt").reset_index(drop=True)
    idx = d.set_index("dt")

    # 锚点：用 pandas 把整段日期搬到参考年，再取绝对差最小
    md = pd.Timestamp(year=2001, month=month, day=day)
    diffs = []
    for i, ts in enumerate(d["dt"]):
        try:
            probe = pd.Timestamp(year=2001, month=ts.month, day=ts.day)
        except ValueError:
            continue
        gap = abs((probe - md).days)
        if gap <= tol:
            diffs.append((gap, i, ts.year))
    anchors = {}
    for gap, i, yr in diffs:
        if yr not in anchors or gap < anchors[yr][0]:
            anchors[yr] = (gap, i)
    anchors = {yr: i for yr, (gap, i) in anchors.items()}

    rows, gap_skip, short_skip, live = [], [], [], None
    n = len(d)
    for yr in sorted(anchors):
        i = anchors[yr]
        b, s = i - x, i + y
        if yr == this_year:
            if b < 0:
                continue
            last = n - 1
            live = dict(year=yr, buy_date=d.loc[b, "date"], anchor=d.loc[i, "date"],
                        sell_date=(d.loc[s, "date"] if s < n else None),
                        buy_close=float(d.loc[b, "close"]),
                        so_far=round((d.loc[last, "close"] / d.loc[b, "close"] - 1) * 100, 2),
                        bars_done=last - b, bars_need=x + y)
            continue
        if b < 0 or s >= n:
            short_skip.append(yr)
            continue
        win = d.loc[b:s, "dt"].tolist()
        maxgap = max((win[k + 1] - win[k]).days for k in range(len(win) - 1))
        if maxgap > MAXGAP:
            gap_skip.append(yr)
            continue
        c0, c1, c2 = (float(d.loc[b, "close"]), float(d.loc[i, "close"]), float(d.loc[s, "close"]))
        if not (c0 and c1 and c2):
            gap_skip.append(yr)
            continue
        rows.append(dict(year=yr, anchor=d.loc[i, "date"], buy_date=d.loc[b, "date"],
                         sell_date=d.loc[s, "date"],
                         seg1=round((c1 / c0 - 1) * 100, 2),
                         seg2=round((c2 / c1 - 1) * 100, 2),
                         hold=round((c2 / c0 - 1) * 100, 2)))
    if not rows:
        return dict(ok=False, gap_skip=gap_skip, live=live, rows=[])
    holds = [r["hold"] for r in rows]
    srt = sorted(holds)
    nn = len(holds)
    med = srt[nn // 2] if nn % 2 else (srt[nn // 2 - 1] + srt[nn // 2]) / 2
    return dict(ok=True, n=nn,
                avg_seg1=round(sum(r["seg1"] for r in rows) / nn, 2),
                avg_seg2=round(sum(r["seg2"] for r in rows) / nn, 2),
                avg_hold=round(sum(holds) / nn, 2),
                win_rate=round(sum(1 for v in holds if v > 0) / nn * 100, 1),
                median=round(med, 2), rows=rows, gap_skip=gap_skip, live=live)


def load(code: str) -> pd.DataFrame:
    p = os.path.join(ROOT, "data", "kline", f"{code}_qfq.csv")
    return pd.read_csv(p)


def main():
    cases = [
        ("600519", 12, 25, 0, 3), ("600519", 12, 25, 3, 0), ("600519", 10, 1, 2, 5),
        ("002123", 12, 25, 0, 3), ("002123", 12, 25, 3, 0), ("002123", 12, 25, 2, 5),
        ("002123", 12, 25, 5, 10), ("002123", 12, 25, 10, 2),
        ("300315", 12, 25, 1, 1), ("300315", 12, 25, 0, 5),
        ("603533", 12, 25, 0, 4), ("002291", 6, 1, 3, 3),
        ("300085", 12, 25, 0, 10), ("002425", 12, 25, 4, 4),
        ("601212", 12, 25, 2, 5), ("300058", 12, 25, 0, 1),
    ]
    bad = 0
    print(f"{'code':<7}{'md':<7}{'x':>3}{'y':>3}{'n':>4}  {'持有均值':>9}{'胜率':>8}  结果")
    for code, m, dd, x, y in cases:
        df = load(code)
        ty = int(str(df["date"].iloc[-1])[:4])
        a = sea.seasonal_stats(df, m, dd, x, y, this_year=ty)
        b = ref(df, m, dd, x, y, ty)
        tag = "一致"
        if a.get("ok") != b.get("ok"):
            tag = f"!! ok 不一致 a={a.get('ok')} b={b.get('ok')}"
        elif a.get("ok"):
            keys = [("n", "n"), ("avg_seg1", "avg_seg1"), ("avg_seg2", "avg_seg2"),
                    ("avg_hold", "avg_hold"), ("win_rate", "win_rate"), ("median_hold", "median")]
            for ka, kb in keys:
                if abs(float(a[ka]) - float(b[kb])) > 0.011:
                    tag = f"!! {ka} {a[ka]} vs {b[kb]}"
                    break
            if tag == "一致":
                if [r["year"] for r in a["rows"]] != [r["year"] for r in b["rows"]]:
                    tag = "!! 年份集合不一致"
                elif a["gap_skip"] != b["gap_skip"]:
                    tag = f"!! gap_skip {a['gap_skip']} vs {b['gap_skip']}"
                else:
                    for ra, rb in zip(a["rows"], b["rows"]):
                        if (abs(ra["hold"] - rb["hold"]) > 0.011 or ra["buy_date"] != rb["buy_date"]
                                or ra["sell_date"] != rb["sell_date"]):
                            tag = f"!! {ra['year']} 行不一致 {ra} vs {rb}"
                            break
                if tag == "一致" and a.get("live") and b.get("live"):
                    if a["live"]["buy_date"] != b["live"]["buy_date"]:
                        tag = f"!! live 买入日 {a['live']['buy_date']} vs {b['live']['buy_date']}"
        if tag != "一致":
            bad += 1
        hold = f"{a.get('avg_hold'):+.2f}%" if a.get("ok") else "—"
        wr = f"{a.get('win_rate')}%" if a.get("ok") else "—"
        nn = a.get("n", 0) if a.get("ok") else 0
        print(f"{code:<7}{m:02d}-{dd:02d} {x:>3}{y:>3}{nn:>4}  {hold:>9}{wr:>8}  {tag}")
    print("\n全部一致" if bad == 0 else f"\n有 {bad} 组不一致")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
