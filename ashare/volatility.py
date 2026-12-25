"""波动频率排行：区间内「波动最频繁」的标的。

口径（前复权日线，全部按当日数据算，无未来函数）：
1. 单日振幅 = (最高 - 最低) / 前一日收盘 × 100，衡量这一天盘中真正晃了多少；
   单日涨跌幅 = 收盘 / 前一日收盘 - 1。
2. 波动日（核心计数）：当日 **振幅 ≥ x%** 或 **|涨跌幅| ≥ x%**，两者取或，一天只算一次。
   - 取「或」是因为两种形态都算波动：冲高回落（振幅大、收盘没动）和跳空高开（涨跌幅大、盘中振幅小）。
   - 只用涨跌幅会漏掉放量长上影的洗盘日；只用振幅会漏掉跳空高开。
3. 波动频率% = 波动日数 ÷ 交易日 × 100，这是默认排序键，直接对应「多久晃一次」。
4. 附带三个量级指标，避免只看次数被"小碎步"骗过去：
   - 日均振幅%：平均每天晃多少；
   - ATR%（平均真实波幅，含跳空）/ 前收：比振幅更接近实盘的止损宽度；
   - 年化波动率%：日对数收益标准差 × √244。
5. 阈值 x 对所有标的相同，区间跨度也相同，所以频率横向可比；换了区间或阈值，榜单会整体变。
"""
from __future__ import annotations

import math

TRADING_DAYS_PER_YEAR = 244


def analyze(df, thr: float = 3.0) -> dict:
    """df 需含 date / open / high / low / close。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    high = [float(x) for x in df["high"].tolist()]
    low = [float(x) for x in df["low"].tolist()]
    n = len(close)
    if n < 2:
        raise ValueError("样本不足 30 个交易日")

    amps: list[float] = []
    chgs: list[float] = []
    trs: list[float] = []
    vol_idx: list[int] = []
    for i in range(1, n):
        pc = close[i - 1]
        if pc <= 0:
            continue
        amp = (high[i] - low[i]) / pc * 100
        chg = (close[i] / pc - 1) * 100
        tr = max(high[i] - low[i], abs(high[i] - pc), abs(low[i] - pc)) / pc * 100
        amps.append(amp)
        chgs.append(chg)
        trs.append(tr)
        if amp >= thr or abs(chg) >= thr:
            vol_idx.append(i)

    if not amps:
        raise ValueError("样本不足 30 个交易日")

    d = len(amps)
    logs = [math.log(close[i] / close[i - 1]) for i in range(1, n) if close[i - 1] > 0 and close[i] > 0]
    mean_log = sum(logs) / len(logs) if logs else 0.0
    sd = math.sqrt(sum((x - mean_log) ** 2 for x in logs) / (len(logs) - 1)) if len(logs) > 1 else 0.0

    # 波动最猛的那一天：按振幅挑，同时给出当天涨跌幅
    j = max(range(d), key=lambda k: amps[k])
    big_up = max(chgs)
    big_dn = min(chgs)

    return {
        "days": d,
        "vol_days": len(vol_idx),
        "freq_pct": round(len(vol_idx) / d * 100, 2),
        "amp_avg": round(sum(amps) / d, 2),
        "amp_max": round(amps[j], 2),
        "amp_max_date": dates[j + 1],
        "atr_pct": round(sum(trs) / d, 2),
        "ann_vol": round(sd * math.sqrt(TRADING_DAYS_PER_YEAR) * 100, 2),
        "chg_abs_avg": round(sum(abs(x) for x in chgs) / d, 2),
        "big_up": round(big_up, 2),
        "big_down": round(big_dn, 2),
        "range_ret": round((close[-1] / close[0] - 1) * 100, 2),
        "last": round(close[-1], 2),
        "start": dates[0], "end": dates[-1], "thr": thr,
    }
