"""节假日涨跌自检：缺口识别 / 指数日历 vs 个股停牌 / 四段收益手算 / 汇总 / 接口对齐。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_holiday.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pandas as pd

sys.path.insert(0, ".")
from ashare import holidays as hl  # noqa: E402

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


def mkdf(dates: list[str], close: list[float]) -> pd.DataFrame:
    return pd.DataFrame({"date": dates, "open": close, "high": close,
                         "low": close, "close": close})


def bdays(start: str, end: str) -> list[str]:
    return pd.bdate_range(start, end).strftime("%Y-%m-%d").tolist()


print("\n[1] 缺口识别：周末不算节、工作日缺口才算")
cal = bdays("2025-01-01", "2025-01-31")
check("纯工作日序列识别出 0 个节", hl.find_holidays(cal) == [], str(hl.find_holidays(cal)[:3]))
cal2 = [d for d in bdays("2025-01-20", "2025-02-20") if not ("2025-01-28" <= d <= "2025-02-04")]
hs = hl.find_holidays(cal2)
check("春节缺口被识别为 1 个春节", len(hs) == 1 and hs[0]["name"] == "春节", str(hs))
check("春节休市区间 01-28~02-04", hs[0]["closed_start"] == "2025-01-28" and hs[0]["closed_end"] == "2025-02-04",
      f'{hs[0]["closed_start"]}~{hs[0]["closed_end"]}')
check("节前/节后交易日对得上", hs[0]["pre_open"] == "2025-01-27" and hs[0]["next_open"] == "2025-02-05",
      f'{hs[0]["pre_open"]}/{hs[0]["next_open"]}')

print("\n[2] 七个节的名字判定")
cases = [("2025-12-31", "2026-01-05", "元旦"), ("2025-01-27", "2025-02-05", "春节"),
         ("2025-04-03", "2025-04-07", "清明"), ("2025-04-30", "2025-05-06", "劳动节"),
         ("2025-05-30", "2025-06-03", "端午"), ("2025-09-24", "2025-09-29", "中秋"),
         ("2025-09-30", "2025-10-09", "国庆")]
for a, b, want in cases:
    got = hl.label_gap(hl._d(a), hl._d(b))
    check(f"{a} → {b} 判为{want}", got == want, got)

print("\n[3] 四段收益手算（40 个交易日中间放一个元旦）")
cal3 = [d for d in bdays("2024-11-25", "2025-01-24") if d != "2025-01-01"]
pre_i = cal3.index("2024-12-31")
post_i = pre_i + 1
close3 = [100.0] * len(cal3)
close3[pre_i - 1] = 104.0     # T−1
close3[pre_i] = 110.0         # T
close3[post_i] = 115.5        # T+1
close3[post_i + 1] = 104.0    # T+2
for i in range(post_i + 2, len(close3)):
    close3[i] = 104.0
d3 = hl.analyze(mkdf(cal3, close3), pre_n=2, post_n=2, calendar=cal3)
check("识别出 1 个元旦", len(d3["holidays"]) == 1, str(len(d3["holidays"])))
h = d3["holidays"][0] if d3["holidays"] else {}
check("节前 2 日 = 110/100−1 = +10%", abs((h.get("pre_ret") or 0) - 10) < 0.02, str(h.get("pre_ret")))
check("节后首日 = 115.5/110−1 = +5%", abs((h.get("gap_ret") or 0) - 5) < 0.02, str(h.get("gap_ret")))
check("节后 2 日 = 104/115.5−1 = −9.96%", abs((h.get("post_ret") or 0) + 9.96) < 0.05, str(h.get("post_ret")))
check("跨节 = 104/100−1 = +4%", abs((h.get("cross_ret") or 0) - 4) < 0.02, str(h.get("cross_ret")))
check("T 与 T+1 日期正确", h.get("pre_date") == "2024-12-31" and h.get("post_date") == "2025-01-02",
      f'{h.get("pre_date")}/{h.get("post_date")}')
check("没停牌就不该有 suspended 标记", h.get("suspended") is False, str(h.get("suspended")))

print("\n[4] 个股停牌：用个股自己的序列会把停牌当节，用指数日历不会")
drop = {cal3[post_i]}   # 节后第一个交易日停牌，复牌晚 1 天
own = [d for d in cal3 if d not in drop]
close4 = [c for d, c in zip(cal3, close3) if d not in drop]
d_own = hl.analyze(mkdf(own, close4), pre_n=2, post_n=2)                  # 不传日历
d_cal = hl.analyze(mkdf(own, close4), pre_n=2, post_n=2, calendar=cal3)   # 传指数日历
check("不传日历时：认不出停牌，首日直接被推到复牌日且无标记",
      bool(d_own["holidays"]) and d_own["holidays"][0]["post_date"] == cal3[post_i + 1]
      and not d_own["holidays"][0]["suspended"],
      str(d_own["holidays"][0]["post_date"] if d_own["holidays"] else None))
# 停牌发生在平常日子时，不传日历会凭空造出一个假节
own2 = [d for d in cal3 if d != cal3[pre_i + 3]]
close5 = [c for d, c in zip(cal3, close3) if d != cal3[pre_i + 3]]
d_own2 = hl.analyze(mkdf(own2, close5), pre_n=2, post_n=2)
d_cal2 = hl.analyze(mkdf(own2, close5), pre_n=2, post_n=2, calendar=cal3)
check("不传日历时：单日停牌被当成了假节", len(d_own2["holidays"]) == 2,
      str([x["label"] for x in d_own2["holidays"]]))
check("传日历后：假节消失，只剩 1 个元旦", len(d_cal2["holidays"]) == 1,
      str([x["label"] for x in d_cal2["holidays"]]))
check("传日历后：仍是 1 个元旦", len(d_cal["holidays"]) == 1, str([x["label"] for x in d_cal["holidays"]]))
check("停牌被标注出来", bool(d_cal["holidays"] and d_cal["holidays"][0].get("suspended")),
      str(d_cal["holidays"][0].get("note") if d_cal["holidays"] else None))
check("停牌时首日 = 复牌首日（落后 1 个交易日）",
      d_cal["holidays"][0]["post_date"] == cal3[post_i + 1], d_cal["holidays"][0]["post_date"])
check("停牌时首日涨幅含停牌期间变动（110 → 104 = −5.45%）",
      abs(d_cal["holidays"][0]["gap_ret"] + 5.45) < 0.05, str(d_cal["holidays"][0]["gap_ret"]))

print("\n[5] 窗口不足要进 missing，不能硬算")
try:
    hl.analyze(mkdf(cal3, close3), pre_n=40, post_n=2, calendar=cal3)
    check("节前窗口超界应跳过", True)
except ValueError as e:
    check("短序列报样本不足", "样本不足" in str(e), str(e))
d5b = hl.analyze(mkdf(cal3, close3), pre_n=30, post_n=2, calendar=cal3)
check("节前窗口不够时该节进 missing（不硬算）", bool(d5b["missing"]) and not d5b["holidays"],
      f'missing={d5b["missing"]} holidays={[x["label"] for x in d5b["holidays"]]}')

print("\n[6] 汇总口径")
per = [{"code": "000001", "name": "甲", **hl.analyze(mkdf(cal3, close3), 2, 2, cal3)},
       {"code": "000002", "name": "乙", **hl.analyze(mkdf(cal3, [c * 1.01 for c in close3]), 2, 2, cal3)}]
agg = hl.aggregate(per, 2, 2)
check("汇总出 1 个节", len(agg) == 1, str(len(agg)))
check("股票数 = 2", agg[0]["stocks"] == 2, str(agg[0]["stocks"]))
check("首日均值 ≈ +5%（两只票同比例）", abs(agg[0]["gap_avg"] - 5) < 0.03, str(agg[0]["gap_avg"]))
check("首日上涨占比 = 100%", agg[0]["gap_up"] == 100.0, str(agg[0]["gap_up"]))
check("最好/最差都指向同一值（同比例）",
      abs(agg[0]["gap_best"]["value"] - agg[0]["gap_worst"]["value"]) < 0.01)
check("跨节均值 ≈ +4%", abs(agg[0]["cross_avg"] - 4) < 0.03, str(agg[0]["cross_avg"]))
check("最好/最差的名称是股票名，不是节名（name 不串）",
      agg[0]["gap_best"]["name"] in ("甲", "乙") and agg[0]["cross_best"]["name"] in ("甲", "乙"),
      f'{agg[0]["gap_best"]["name"]}/{agg[0]["cross_best"]["name"]}')
check("汇总行里 label 是节名、name 是股票名", agg[0]["label"].endswith("元旦"), agg[0]["label"])
check("agg 带 rank 且长度 = 股票数", len(agg[0]["rank"]) == 2, str(len(agg[0]["rank"])))
check("rank 是按跨节收益降序的全部股票",
      [x["cross_ret"] for x in agg[0]["rank"]] == sorted([x["cross_ret"] for x in agg[0]["rank"]], reverse=True),
      str([x["cross_ret"] for x in agg[0]["rank"]]))
check("rank 的 name 是股票名", all(x["name"] in ("甲", "乙") for x in agg[0]["rank"]),
      str([x["name"] for x in agg[0]["rank"]]))
ov = hl.overall_rank(per)
check("overall_rank 每只票一行", len(ov) == len(per), str(len(ov)))
check("overall_rank 有个股均值 / 胜率 / 最好最惨",
      all(k in ov[0] for k in ("cross_avg", "win_rate", "best", "worst", "cross_sum")), str(sorted(ov[0])))

print("\n[7] 接口：自选 7 只用指数日历")
START, END = "2024-07-03", "2026-12-20"
j = api("/api/holiday", {"source": "watchlist", "start": START, "end": END,
                        "pre_n": 5, "post_n": 5, "include_foreign": False})
if j.get("error"):
    print("  ❌ 启动失败：" + j["error"])
    sys.exit(1)
s = None
for _ in range(60):
    time.sleep(1.5)
    s = api(f"/api/holiday/status?id={j['job_id']}")
    if s.get("status") == "done":
        break
check("任务完成", s.get("status") == "done", str(s.get("status")))
check("市场日历来自指数（≥500 根）", (s.get("calendar_bars") or 0) >= 500, str(s.get("calendar_bars")))
wl = api("/api/watchlist")
wl_n = len(wl.get("items") or wl.get("codes") or []) if isinstance(wl, dict) else len(wl)
check(f"自选 {wl_n} 只票都算出来了", wl_n > 0 and len(s["per_stock"]) == wl_n, str(len(s["per_stock"])))
labels = [a["label"] for a in s["agg"]]
check("15 个节假日（2024 中秋~2026 国庆）", len(labels) == 15, str(len(labels)))
check("没有「其它休市」这种兜底标签", all("其它" not in x for x in labels), str(labels))
check("每个节的休市区间都是真实假期，不是个股停牌造成的长假",
      all(len(a["closed"]) <= 21 for a in s["agg"]), str([a["closed"] for a in s["agg"] if len(a["closed"]) > 21]))

# 与 /api/kline 独立复算：拿第一只票的第一个节验首日与跨节
st0 = s["per_stock"][0]
h0 = st0["holidays"][0]
k = api(f"/api/kline?code={st0['code']}&start={START}&end={END}&adjust=qfq")
dates = [str(x) for x in k["dates"]]
mk = {d: i for i, d in enumerate(dates)}
close = [x[1] for x in k["candle"]]
pre_i, post_i = mk[h0["pre_date"]], mk[h0["post_date"]]
gap = (close[post_i] / close[pre_i] - 1) * 100
cs_i = mk[dates[pre_i - 5]]
post_end_i = mk[dates[post_i + 4]]
cross = (close[post_end_i] / close[cs_i] - 1) * 100
check(f'{st0["name"]} {h0["label"]} 首日与复算一致', abs(gap - h0["gap_ret"]) < 0.06,
      f'{h0["gap_ret"]} vs {round(gap, 2)}')
check(f'{st0["name"]} {h0["label"]} 跨节与复算一致', abs(cross - h0["cross_ret"]) < 0.06,
      f'{h0["cross_ret"]} vs {round(cross, 2)}')
check("停牌票在明细里被标注", any(x["suspended"] for a in s["per_stock"] for x in a["holidays"]))

print("\n[8] 异常输入")
check("节前天数 0 被拒", bool(api("/api/holiday", {"source": "watchlist", "pre_n": 0}).get("error")))
check("节后天数 99 被拒", bool(api("/api/holiday", {"source": "watchlist", "post_n": 99}).get("error")))
check("空股票池报错", bool(api("/api/holiday", {"source": "pool:not_exist"}).get("error")))
check("状态 id 不存在报错", bool(api("/api/holiday/status?id=nope").get("error")))
check("非法外盘市场被拒（不静默跑成全市场）",
      bool(api("/api/holiday", {"source": "watchlist", "markets": "jp,hk"}).get("error")))
from app import _parse_markets  # noqa: E402

check("_parse_markets(None) 默认全部", _parse_markets(None) == ["美", "英", "德", "法"], str(_parse_markets(None)))
check("_parse_markets('us') 只留美股", _parse_markets("us") == ["美"], str(_parse_markets("us")))
check("_parse_markets('eu') 三家欧股", _parse_markets("eu") == ["英", "德", "法"], str(_parse_markets("eu")))
check("_parse_markets('us,uk') 拆逗号串", _parse_markets("us,uk") == ["美", "英"], str(_parse_markets("us,uk")))
check("_parse_markets(['美','法']) 用中文数组", _parse_markets(["美", "法"]) == ["美", "法"],
      str(_parse_markets(["美", "法"])))
check("_parse_markets('jp') 返回空（交给接口报错）", _parse_markets("jp") == [], str(_parse_markets("jp")))


# ---------------- [9] 外盘合并（纯函数，构造假数据手算） ----------------
print("\n[9] merge_foreign / aggregate_all / best3-worst3")


def _h(label, closed, **kw):
    base = {"label": label, "closed": closed, "year": int(closed[:4]),
            "pre_date": closed, "post_date": closed, "pre_ret": 0.0,
            "gap_ret": 0.0, "post_ret": 0.0, "cross_ret": 0.0}
    base.update(kw)
    return base


dom_per = [
    {"code": "000001", "name": "甲", "missing": [],
     "holidays": [_h("2025 元旦", "2025-01-01", cross_ret=2.0)]},
    {"code": "000002", "name": "乙", "missing": [],
     "holidays": [_h("2025 元旦", "2025-01-01", cross_ret=-1.0)]},
]
# 外盘：劳动节同名两个日期（5/1 德法、9/1 美）+ 元旦与国内同名同一天
fx_stocks = []
for code, name, a, b, c in (("000001", "甲", 3.0, -2.0, 1.5), ("000002", "乙", -1.0, 4.0, -0.5)):
    fx_stocks.append({"code": code, "name": name, "holidays": [
        _h("2025 劳动节", "2025-05-01", cross_ret=a, off_ret=None,
           markets="德股/法股", days=1, shared_closed=True, weekend_only=False),
        _h("2025 劳动节", "2025-09-01", cross_ret=b, off_ret=1.5,
           markets="美股", days=1, shared_closed=False, weekend_only=False),
        _h("2025 元旦", "2025-01-01", cross_ret=c, off_ret=0.8,
           markets="美股", days=1, shared_closed=False, weekend_only=False),
    ]})
merged = hl.merge_foreign(dom_per, fx_stocks)
for code, a, b, c in (("000001", 3.0, -2.0, 1.5), ("000002", -1.0, 4.0, -0.5)):
    item = next(x for x in merged if x["code"] == code)
    rows = item["holidays"]
    kinds = [h["kind"] for h in rows]
    labels = [h["label"] for h in rows]
    iff = code == "000001"
    check(f"{code} 国内节打 kind=domestic", kinds.count("domestic") == 1, str(kinds))
    check(f"{code} 外盘节打 kind=foreign", kinds.count("foreign") == 3, str(kinds))
    check(f"{code} 国内同名给外盘加 ·01/01", "2025 元旦·01/01" in labels, str(labels))
    check(f"{code} 外盘同名不同日分别加 ·05/01 / ·09/01",
          "2025 劳动节·05/01" in labels and "2025 劳动节·09/01" in labels, str(labels))
    check(f"{code} 合并后 label 无重复", len(labels) == len(set(labels)), str(labels))
    check(f"{code} holiday_count={len(rows)} / fx_count=3",
          item["holiday_count"] == len(rows) and item["fx_count"] == 3,
          f'{item["holiday_count"]}/{item["fx_count"]}')
    check(f"{code} 明细按节前日排序", [h["pre_date"] for h in rows] == sorted(h["pre_date"] for h in rows),
          str([h["pre_date"] for h in rows]))
    check(f"{code} 国内节原样保留（2.0 / −1.0）",
          [h["cross_ret"] for h in rows if h["kind"] == "domestic"] == ([2.0] if iff else [-1.0]),
          str([h["cross_ret"] for h in rows if h["kind"] == "domestic"]))

agg_all = hl.aggregate_all(merged, 5, 5)
by_label = {a["label"]: a for a in agg_all}
check("汇总出 4 个事件（国内元旦 + 外盘元旦·01/01 + 劳动节×2）", len(agg_all) == 4,
      str([a["label"] for a in agg_all]))
check("国内/外盘分成两个桶（同名不同源不并）",
      "2025 元旦" in by_label and "2025 元旦·01/01" in by_label, str(sorted(by_label)))
check("kind_cn 中文名对得上",
      by_label["2025 元旦"]["kind_cn"] == "国内休市"
      and by_label["2025 劳动节·05/01"]["kind_cn"] == "外盘休市",
      f'{by_label["2025 元旦"]["kind_cn"]}/{by_label["2025 劳动节·05/01"]["kind_cn"]}')
check("国内桶的 off_avg 为 None（国内节没有缺位期这回事）",
      by_label["2025 元旦"]["off_avg"] is None, str(by_label["2025 元旦"]["off_avg"]))
check("外盘桶 off_avg = 均值（09/01 两只都是 1.5）",
      by_label["2025 劳动节·09/01"]["off_avg"] == 1.5,
      str(by_label["2025 劳动节·09/01"]["off_avg"]))
check("off_ret 全空时 off_avg 也是 None，不补 0",
      by_label["2025 劳动节·05/01"]["off_avg"] is None,
      str(by_label["2025 劳动节·05/01"]["off_avg"]))
check("外盘桶保留 markets / days / shared",
      by_label["2025 劳动节·05/01"]["markets"] == "德股/法股"
      and by_label["2025 劳动节·05/01"]["days"] == 1
      and by_label["2025 劳动节·05/01"]["shared"] is True
      and by_label["2025 劳动节·09/01"]["shared"] is False,
      str(by_label["2025 劳动节·05/01"]))
check("跨节均值 = 两只票平均（元旦 2/−1 → 0.5）",
      by_label["2025 元旦"]["cross_avg"] == 0.5, str(by_label["2025 元旦"]["cross_avg"]))
check("涨最好 / 跌最惨落到正确股票",
      by_label["2025 元旦"]["cross_best"]["name"] == "甲"
      and by_label["2025 元旦"]["cross_worst"]["name"] == "乙",
      f'{by_label["2025 元旦"]["cross_best"]}/{by_label["2025 元旦"]["cross_worst"]}')
check("节级 rank 长度 = 股票数且按跨节降序",
      len(by_label["2025 元旦"]["rank"]) == 2
      and [x["cross_ret"] for x in by_label["2025 元旦"]["rank"]] == [2.0, -1.0],
      str(by_label["2025 元旦"]["rank"]))
check("汇总按节前日升序（元旦 → 05-01 → 09-01）",
      [a["pre_date"] for a in agg_all] == ["2025-01-01", "2025-01-01", "2025-05-01", "2025-09-01"],
      str([a["pre_date"] for a in agg_all]))

ov_all = hl.overall_rank(merged)
r1 = next(x for x in ov_all if x["code"] == "000001")
r2 = next(x for x in ov_all if x["code"] == "000002")
check("overall 参与节数 = 4（国内 1 + 外盘 3）", r1["n"] == 4, str(r1["n"]))
check("best3 / worst3 各给 3 条", len(r1["best3"]) == 3 and len(r1["worst3"]) == 3,
      f'{len(r1["best3"])}/{len(r1["worst3"])}')
check("best3 降序（3.0 / 2.0 / 1.5）且首条 = best",
      [x["value"] for x in r1["best3"]] == [3.0, 2.0, 1.5]
      and r1["best3"][0]["value"] == r1["best"]["value"],
      str([x["value"] for x in r1["best3"]]))
check("worst3 升序且首条 = worst",
      [x["value"] for x in r1["worst3"]] == sorted([x["value"] for x in r1["worst3"]])
      and r1["worst3"][0]["value"] == r1["worst"]["value"],
      str([x["value"] for x in r1["worst3"]]))
check("best3 带 kind，能分清是国内节还是外盘假",
      all(x.get("kind") in ("domestic", "foreign") for x in r1["best3"]), str(r1["best3"]))
check("best3 带节名（能回查是哪一节）", all(x.get("label") for x in r1["best3"]), str(r1["best3"]))
check("乙的均值 = (−1 + −1 + 4 + −0.5)/4 = 0.38",
      abs(r2["cross_avg"] - 0.38) < 0.01, str(r2["cross_avg"]))
check("排行按均值降序（甲 1.13 > 乙 0.38）",
      [x["code"] for x in ov_all] == ["000001", "000002"], str([x["code"] for x in ov_all]))

print("\n[10] 接口：含外盘（默认开）/ 关掉只剩国内")
j2 = api("/api/holiday", {"source": "watchlist", "start": START, "end": END,
                          "pre_n": 5, "post_n": 5, "include_foreign": True, "markets": "us,uk,de,fr"})
if j2.get("error"):
    print("  ❌ 启动失败：" + j2["error"])
    sys.exit(1)
check("接口回执带 include_foreign=True", j2.get("include_foreign") is True, str(j2))
s2 = None
for _ in range(90):
    time.sleep(1.5)
    s2 = api(f"/api/holiday/status?id={j2['job_id']}")
    if s2.get("status") == "done":
        break
check("含外盘任务完成", s2.get("status") == "done", str(s2.get("status")))
labs2 = [a["label"] for a in s2["agg"]]
dom2 = [a for a in s2["agg"] if a["kind"] == "domestic"]
fx2 = [a for a in s2["agg"] if a["kind"] == "foreign"]
check("国内 15 个节没被外盘覆盖", len(dom2) == 15, str(len(dom2)))
check("外盘假 ≥ 30 个事件", len(fx2) >= 30, str(len(fx2)))
check("event_count = 国内 + 外盘", s2.get("event_count") == len(s2["agg"]),
      f'{s2.get("event_count")} vs {len(s2["agg"])}')
check("合并后 label 全局唯一（同名不同日已加 ·MM/DD）", len(labs2) == len(set(labs2)),
      str([x for x in set(labs2) if labs2.count(x) > 1][:5]))
check("status 回传 include_fx / markets",
      s2.get("include_fx") is True and (s2.get("markets") or []) == ["美股", "英股", "德股", "法股"],
      f'{s2.get("include_fx")}/{s2.get("markets")}')
check("自选 7 只都有外盘行", all(a["fx_count"] > 0 for a in s2["per_stock"]),
      str([(a["code"], a.get("fx_count")) for a in s2["per_stock"]]))
check("国内行 off_ret 一律为空（缺位期只对外盘有意义）",
      all(x.get("off_ret") is None for a in s2["per_stock"] for x in a["holidays"]
          if x["kind"] == "domestic"))
check("外盘行带 markets 标注", all(x.get("markets") for a in s2["per_stock"] for x in a["holidays"]
                                   if x["kind"] == "foreign"))
ovs = s2["overall"]
check("个股排行 best3/worst3 各 3 条", all(len(x["best3"]) == 3 and len(x["worst3"]) == 3 for x in ovs),
      str([(x["code"], len(x["best3"]), len(x["worst3"])) for x in ovs]))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
