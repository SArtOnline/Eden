"""策略体检：把批量选股那批策略的口径，统一成「事件 → 后 n 天收益」，用在单只票上。

为什么要这么统一
--------------
批量选股里每个模式都有自己的排名口径（有的数次数、有的看回撤、有的看振幅）。
单看一只票时，真正能回答「未来 n 天大概怎么走」的只有一种问题：

    历史上这只票满足「某个形态」的那些日子，之后 n 天的涨跌幅分布是什么样？

所以这里把各个模式挑出**带方向含义**的那个信号，统一成事件流：

    same_md      同历窗口     每年最接近「今天月-日」的交易日        （自选股抽签 / 好运股）
    dive         连跌反弹     连续 3 天跌且累计跌超 5%               （连跌后反弹）
    surge        连涨回落     连续 3 天涨且累计涨超 5%               （连跌的镜像口径）
    single_drop  单日暴跌     单日跌幅 ≥ 5%                          （涨跌频率排行里的「跌 y%」）
    streak_down  连跌天数     连续 3 天收跌（不设幅度门槛）           （连涨连跌统计）
    new_low_60   创 60 日新低 当日收盘是近 60 个交易日最低            （跌幅排行 / 峰谷的「谷」）
    near_high    贴近 250 日高 收盘 ≥ 近 250 日最高收盘 × 97%        （近高点与远离底部）

另有 swing / extreme / vol / profit / loss / legs / holiday / holiday_hit /
holiday_sens / foreign 这些模式：它们回答的是「筛选、排名、区间统计」，
不产出「后 n 天收益」，强行塞进来只会让口径混乱，所以不列入。

三条统一规则
----------
1. 买入 = 锚点日收盘；卖出 = 之后第 n 个交易日收盘（n ≥ 1）。
2. **不重叠**：一条信号占用 [形成起点, 锚点+n]，其间不再产生新信号（与 dive 同一套规矩）。
   同一次下跌只算一次，不会因为 D、D+1 都满足条件就重复加权。
3. 窗口内相邻 K 线间隔 > 12 天（停牌/缺口）整条作废，与 seasonal / dive 一致。

只读 date / close 两列：单只票全策略跑完约 10ms，不需要后台任务。
"""

import datetime as _dt

import numpy as np
import pandas as pd

GAP_DAYS = 12

# (key, 中文名, 对应批量选股里的哪个模式, 方向含义)
STRATS = [
    ("same_md", "同历窗口（每年今天）", "自选股抽签 / 好运股", "neutral"),
    ("dive", "连跌 3 天跌超 5% 后", "连跌后反弹", "buy"),
    ("surge", "连涨 3 天涨超 5% 后", "连跌后反弹（镜像）", "sell"),
    ("single_drop", "单日暴跌 ≥5% 后", "涨跌频率排行", "buy"),
    ("streak_down", "连跌 3 天后", "连涨连跌统计", "buy"),
    ("new_low_60", "创 60 日新低后", "跌幅排行 / 峰谷极值", "buy"),
    ("near_high", "贴近 250 日高点后", "近高点与远离底部", "buy"),
]


def read_ohlc(path: str):
    """只读 date/close 两列，按日期升序；失败返回 None。"""
    try:
        df = pd.read_csv(path, usecols=["date", "close"], dtype={"date": str})
    except Exception:  # noqa: BLE001
        try:
            df = pd.read_csv(path, dtype={"date": str})
            if "date" not in df.columns or "close" not in df.columns:
                return None
            df = df[["date", "close"]]
        except Exception:  # noqa: BLE001
            return None
    if df is None or df.empty:
        return None
    df["date"] = df["date"].astype(str)
    return df.sort_values("date").reset_index(drop=True)


def _gap_prefix(d: np.ndarray) -> np.ndarray:
    """gap[i] = 前 i 个间隔里「超过 GAP_DAYS 天」的个数，用来 O(1) 判缺口。"""
    try:
        dt = pd.to_datetime(pd.Series(d), errors="coerce").to_numpy()
        step = np.diff(dt).astype("timedelta64[D]").astype(int)
        flag = (step > GAP_DAYS).astype(np.int64)
    except Exception:  # noqa: BLE001
        flag = np.zeros(max(len(d) - 1, 0), dtype=np.int64)
    return np.concatenate(([0], np.cumsum(flag)))


def _candidates(d: np.ndarray, c: np.ndarray, y: int, month: int, day: int,
                this_year: int | None = None) -> dict:
    """各策略的候选事件：(形成起点, 锚点) 二元组列表，均为索引。"""
    n = c.size
    ret = c[1:] / c[:-1] - 1.0           # ret[k] 对应第 k+1 根
    out: dict[str, list[tuple[int, int]]] = {k: [] for k, _, _, _ in STRATS}

    def add(key: str, start: int, anchor: int):
        # start 可以等于 anchor（新低 / 近高点 / 同历窗口 都没有「形成期」）
        if 0 <= start <= anchor < n:
            out[key].append((start, anchor))

    # ---- 连跌 3 天且累计跌超 5% / 镜像连涨 ----
    if n > 3:
        for i in range(3, n):
            if ret[i - 3] < 0 and ret[i - 2] < 0 and ret[i - 1] < 0:
                seg = c[i] / c[i - 3] - 1.0
                if seg <= -0.05:
                    add("dive", i - 3, i)
                add("streak_down", i - 3, i)
            if ret[i - 3] > 0 and ret[i - 2] > 0 and ret[i - 1] > 0:
                if c[i] / c[i - 3] - 1.0 >= 0.05:
                    add("surge", i - 3, i)

    # ---- 单日暴跌 ≥ 5%（锚点=暴跌当天，起点=前一天收盘）----
    for k in range(ret.size):
        if ret[k] <= -0.05:
            add("single_drop", k, k + 1)

    # ---- 创 60 日新低 / 贴近 250 日高点 ----
    for i in range(n):
        lo = max(0, i - 59)
        if c[i] <= c[lo:i + 1].min() + 1e-9:
            add("new_low_60", i, i)
        if i >= 249:
            hi = c[i - 249:i + 1].max()
            if c[i] >= hi * 0.97:
                add("near_high", i, i)

    # ---- 同历窗口：每年取最接近 (month, day) 的交易日，差 > 7 天跳过 ----
    try:
        dt = pd.to_datetime(pd.Series(d), errors="coerce")
        for yr in sorted(set(dt.dt.year.dropna().astype(int))):
            if this_year and yr == int(this_year):   # 今年单列、不计入样本（与签口径一致）
                continue
            gap_rank = []
            for i in np.where(dt.dt.year.to_numpy() == yr)[0]:
                t = dt.iloc[i]
                if pd.isna(t):
                    continue
                try:
                    target = t.replace(month=month, day=day)
                except Exception:  # noqa: BLE001  该年没有这一天（如 2-30）
                    continue
                gap_rank.append((abs((t - target).days), int(i)))
            if gap_rank:
                gap_rank.sort()
                if gap_rank[0][0] <= 7:
                    add("same_md", gap_rank[0][1], gap_rank[0][1])
    except Exception:  # noqa: BLE001
        pass

    return out


def analyze(df, n: int, month: int, day: int, this_year: int | None = None,
            max_report: int = 3) -> dict:
    """一只票跑一遍全策略体检，返回各策略的后 n 天分布 + 最好/最坏走势。"""
    if df is None or df.empty:
        return {"ok": False, "msg": "本地缓存读不出来"}
    d = df["date"].astype(str).to_numpy()
    c = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype="float64")
    ok = np.isfinite(c) & (c > 0)
    if ok.sum() < 40:
        return {"ok": False, "msg": f"有效收盘价不足（只有 {int(ok.sum())} 根）"}
    d, c = d[ok], c[ok]
    total = int(c.size)
    if total <= n + 1:
        return {"ok": False, "msg": f"历史不够（要至少 {n + 2} 个交易日）"}

    gap = _gap_prefix(d)
    cands = _candidates(d, c, n, month, day, this_year)
    rows: list[dict] = []
    pool: list[float] = []
    best = worst = None

    for key, label, mode, bias in STRATS:
        raw = cands[key]
        # 「当前是否触发」看的是原始信号最后出现的那天（不看它是否被采样采用/未来是否走完），
        # 否则不重叠采样会把最后一个锚点顶到 n 天以前，导致永远不触发。
        sig_last = max((an for _st, an in raw), default=-1)
        sig_date = str(d[sig_last]) if sig_last >= 0 else None
        sig_since = int(total - 1 - sig_last) if sig_last >= 0 else None
        if key == "same_md" and month and day:
            # 同历窗口的「今天」本身也要算触发：今年那一天被排除在样本外（窗口没走完），
            # 但只要最新交易日的月-日与目标相差 ≤ 7 天，人就正站在这条信号上。
            ld = _dt.date.fromisoformat(str(d[-1]))
            try:
                tgt = _dt.date(ld.year, month, day)
            except ValueError:
                tgt = _dt.date(ld.year, month, 28)
            if abs((ld - tgt).days) <= 7:
                sig_last, sig_date, sig_since = int(total - 1), str(d[-1]), 0
        picked: list[tuple[int, int]] = []
        last_end = -(10 ** 9)
        skip_gap = skip_overlap = skip_tail = 0
        for st, an in sorted(raw, key=lambda x: x[1]):
            if an + n > total - 1:            # 卖出日还没走完
                skip_tail += 1
                continue
            if gap[an + n] - gap[st] > 0:     # 窗口里有停牌/缺口
                skip_gap += 1
                continue
            if st <= last_end:                # 与上一条重叠
                skip_overlap += 1
                continue
            picked.append((st, an))
            last_end = an + n

        if not picked:
            rows.append({"key": key, "label": label, "mode": mode, "bias": bias,
                         "ok": False, "n": 0, "skip_gap": skip_gap,
                         "skip_overlap": skip_overlap, "skip_tail": skip_tail,
                         "last_sig_date": sig_date, "sig_days_since": sig_since,
                         "triggered": bool(sig_since is not None and sig_since <= max(2, n // 2))})
            continue

        idx = np.asarray([p[1] for p in picked], dtype=np.int64)
        hold = (c[idx + n] / c[idx] - 1.0) * 100.0
        pool.extend(hold.tolist())
        bi, wi = int(hold.argmax()), int(hold.argmin())
        pool_tail = int(total - 1)

        def path_of(k: int) -> list[dict]:
            base = c[idx[k]]
            return [{"date": str(d[idx[k] + j]), "pct": round(float(c[idx[k] + j] / base - 1.0) * 100.0, 2)}
                    for j in range(n + 1)]

        row = {
            "key": key, "label": label, "mode": mode, "bias": bias, "ok": True,
            "n": int(idx.size),
            "median": round(float(np.median(hold)), 2),
            "avg": round(float(hold.mean()), 2),
            "win": round(float((hold > 0).mean() * 100.0), 2),
            "down_rate": round(float((hold < 0).mean() * 100.0), 2),
            "best": round(float(hold[bi]), 2), "best_date": str(d[idx[bi]]),
            "worst": round(float(hold[wi]), 2), "worst_date": str(d[idx[wi]]),
            "last_date": str(d[idx[-1]]),
            "days_since": int(pool_tail - idx[-1]),
            "last_ret": round(float(hold[-1]), 2),
            "last_sig_date": sig_date, "sig_days_since": sig_since,
            "triggered": bool(sig_since is not None and sig_since <= max(2, n // 2)),
            "skip_gap": skip_gap, "skip_overlap": skip_overlap, "skip_tail": skip_tail,
            "best_path": path_of(bi), "worst_path": path_of(wi),
        }
        rows.append(row)

        if best is None or row["best"] > best["pct"]:
            best = {"pct": row["best"], "date": row["best_date"],
                    "strategy": label, "key": key, "path": row["best_path"]}
        if worst is None or row["worst"] < worst["pct"]:
            worst = {"pct": row["worst"], "date": row["worst_date"],
                     "strategy": label, "key": key, "path": row["worst_path"]}

    rows.sort(key=lambda r: (not r.get("ok"), -(r.get("n") or 0)))
    arr = np.asarray(pool, dtype="float64") if pool else np.zeros(0)
    quant = {}
    if arr.size:
        for q, name in ((10, "p10"), (25, "p25"), (50, "p50"), (75, "p75"), (90, "p90")):
            quant[name] = round(float(np.percentile(arr, q)), 2)

    triggered = [{"key": r["key"], "label": r["label"], "bias": r["bias"],
                  "date": r.get("last_sig_date"), "days_since": r.get("sig_days_since"),
                  "median": r.get("median"), "win": r.get("win"), "n": r.get("n") or 0,
                  "ok": bool(r.get("ok"))}
                 for r in rows if r.get("triggered")]

    return {
        "ok": True, "n": n, "bars": total,
        "month": month, "day": day, "this_year": this_year,
        "date_from": str(d[0]), "date_to": str(d[-1]),
        "rows": rows, "total_events": int(arr.size),
        "quant": quant,
        "avg": round(float(arr.mean()), 2) if arr.size else None,
        "win": round(float((arr > 0).mean() * 100.0), 2) if arr.size else None,
        "down_rate": round(float((arr < 0).mean() * 100.0), 2) if arr.size else None,
        "best": best, "worst": worst,
        "triggered": triggered,
        "close_last": round(float(c[-1]), 2),
        "last_date": str(d[-1]),
    }
