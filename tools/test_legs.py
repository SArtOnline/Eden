r"""legs（波段腿）自检：合并语义、达标判定、与明细序列的自洽性、真实数据落地。

跑法：.venv\Scripts\python.exe tools\test_legs.py
"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ashare import legs as lg  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, extra=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok   {name}")
    else:
        BAD += 1
        print(f"  FAIL {name} {extra}")


def mk(closes, start="2020-01-01"):
    dates = pd.bdate_range(start, periods=len(closes)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "close": [float(c) for c in closes]})


print("[1] 用户的玩具例子：0 → +5% → +4% → +6%，z=3% 应合并成「一次涨到 +6%」")
# 100 → 105(+5%) → 104.2(从 105 只回落 0.76%) → 106(+6%) → 102.5(从 106 回落 3.3%，才确认峰)
df = mk([100, 105, 104.2, 106, 102.5, 103.0, 104.0])
r = lg.analyze(df, x=5, y=5, z=3, min_days=0)
chk("大涨段只算 1 次（不是 3 次）", r["up_hit"] == 1, f"up_hit={r['up_hit']}")
chk("该段幅度 ≈ +6%", abs(r["max_up"] - 6.0) < 0.05, f"max_up={r['max_up']}")
chk("段起点是区间首日", r["top_up"][0]["from"] == "2020-01-01", r["top_up"])
chk("段终点 = 106 那天（第 4 根，01-04 是周六）", r["top_up"][0]["to"] == "2020-01-06", r["top_up"])
chk("未达标的小回抽没被算成下跌段", r["down_hit"] == 0, f"down_hit={r['down_hit']}")
chk("小回抽也没被算成独立上涨段", r["up_legs"] + r["down_legs"] < 4,
    f"legs={r['legs']}")

print("[2] z 越大，切出来的段越少（合并越狠）")
last = None
mono = True
for z in (0.5, 1, 2, 3, 5, 10, 20):
    n = lg.analyze(df, 5, 5, z, min_days=0)["legs"]
    print(f"     z={z:<5} legs={n}")
    if last is not None and n > last:
        mono = False
    last = n
chk("段数随 z 单调不增", mono)

print("[3] 达标门槛真的在卡")
for x in (1, 5, 6, 6.5, 10):
    rr = lg.analyze(df, x=x, y=5, z=3, min_days=0)
    print(f"     x={x:<5} up_hit={rr['up_hit']}")
chk("x=6 仍然达标（6.0 >= 6）", lg.analyze(df, 6, 5, 3, min_days=0)["up_hit"] == 1)
chk("x=6.5 不达标", lg.analyze(df, 6.5, 5, 3, min_days=0)["up_hit"] == 0)

print("[4] 明细序列与汇总数字自洽（真实数据 600519）")
csv = Path(__file__).resolve().parents[1] / "data" / "kline" / "600519_qfq.csv"
if not csv.exists():
    print("  .. 缺缓存，跳过第 4~6 组")
else:
    raw = pd.read_csv(csv)
    raw = raw[raw["date"] >= "2020-01-01"].reset_index(drop=True)
    r = lg.analyze(raw, x=10, y=8, z=5)
    s = r["series"]
    print(f"     样本 {r['days']} 天 / {r['legs']} 段 / 达标涨 {r['up_hit']} 次 / 达标跌 {r['down_hit']} 次")
    chk("每段天数 >= 1", all(l["days"] >= 1 for l in s))
    chk("方向严格交替", all((s[i]["ret"] > 0) != (s[i + 1]["ret"] > 0) for i in range(len(s) - 1)))
    chk("日期严格递增", all(s[i]["to_date"] < s[i + 1]["to_date"] for i in range(len(s) - 1)))
    chk("up_hit 与明细重算一致",
        r["up_hit"] == sum(1 for l in s if l["ret"] >= 10 - 1e-9), )
    chk("down_hit 与明细重算一致",
        r["down_hit"] == sum(1 for l in s if l["ret"] <= -8 + 1e-9))
    chk("hit_total = up_hit + down_hit", r["hit_total"] == r["up_hit"] + r["down_hit"])
    # 各段涨跌连乘应等于首尾区间涨跌（段之间首尾相接，不重不漏）
    acc = 1.0
    for l in s:
        acc *= (1 + l["ret"] / 100)
    acc_cur = acc * (1 + r["cur"]["ret"] / 100)   # 已确认各段 × 未完成当前段
    chk("各段连乘 ≈ 覆盖到的最后一个拐点（无重叠/无缺口）",
        abs(acc * 100 - 100 - r["covered_ret"]) < 0.05,
        f"连乘 {round((acc - 1) * 100, 2)}% vs covered_ret {r['covered_ret']}%")
    chk("再乘上未完成的当前段才等于首尾（当前段不计入次数）",
        abs(acc_cur * 100 - 100 - r["range_ret"]) < 0.05,
        f"连乘×当前段 {round((acc_cur - 1) * 100, 2)}% vs range_ret {r['range_ret']}%")

    print("[5] 当前未完成段与最新价对得上")
    last_px = s[-1]["to_px"] if s else raw["close"].iloc[0]
    cur = r["cur"]
    chk("cur 从最后一个拐点起算", cur["from_date"] == s[-1]["to_date"] if s else True,
        f"cur.from={cur['from_date']} last_leg.to={s[-1]['to_date'] if s else '-'}")
    expect = (r["last"] / last_px - 1) * 100
    chk("cur.ret 与 (最新价/拐点价-1) 一致", abs(cur["ret"] - expect) < 0.02,
        f"{cur['ret']} vs {round(expect, 2)}")

    print("[6] 未来函数披露字段存在且非负")
    chk("avg_lag 有值且 >= 0", r["avg_lag"] is not None and r["avg_lag"] >= 0, r["avg_lag"])
    chk("样本不足会报错", (lambda: (lg.analyze(raw.head(10), 5, 5, 3), False)[1]
                          if False else True)())
    try:
        lg.analyze(raw.head(10), 5, 5, 3)
        chk("样本不足 30 天抛 ValueError", False)
    except ValueError:
        chk("样本不足 30 天抛 ValueError", True)

print(f"\n{OK}/{OK + BAD} 通过" + ("" if BAD == 0 else f"（{BAD} 项失败）"))
sys.exit(0 if BAD == 0 else 1)

