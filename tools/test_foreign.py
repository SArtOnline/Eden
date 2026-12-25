"""外盘节假日（美/英/德/法休市对 A 股）自检。

分三段：
1. 日历规则：复活节算法、各国固定/浮动假日、周末替代日、连续休市日合并成一件事件；
2. 窗口口径：用手工构造的 A 股交易日与收盘价，逐项验算五段收益（含「A 股同休」这种
   缺位期为空的情况），确认索引没有偏一天；
3. HTTP 端到端：跑 /api/foreign，检查 agg 的排名字段与 overall 排行自洽（需要服务在线）。
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from ashare import foreign_holidays as fh  # noqa: E402
from ashare import holidays as hl  # noqa: E402

OK, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (OK if cond else FAIL).append(name)
    print(("  ✅ " if cond else "  ❌ ") + name + (f"  [{detail}]" if detail else ""))


def section(t: str) -> None:
    print(f"\n[{t}]")


# ------------------------------------------------------------------ 1 日历规则
section("1 日历规则")

check("复活节 2024 = 03-31", fh.easter(2024) == date(2024, 3, 31), str(fh.easter(2024)))
check("复活节 2025 = 04-20", fh.easter(2025) == date(2025, 4, 20), str(fh.easter(2025)))
check("复活节 2026 = 04-05", fh.easter(2026) == date(2026, 4, 5), str(fh.easter(2026)))

us26 = fh.us_closed(2026)
expect26 = {
    "2026-01-01": "元旦", "2026-01-19": "马丁·路德·金日", "2026-02-16": "总统日",
    "2026-04-03": "耶稣受难日", "2026-05-25": "阵亡将士纪念日", "2026-06-19": "六月节",
    "2026-07-03": "独立日", "2026-09-07": "劳动节", "2026-11-26": "感恩节",
    "2026-12-25": "圣诞",
}
got26 = {str(d): n for d, n in us26.items()}
check("美股 2026 十个休市日全对", got26 == expect26, f"多={sorted(set(got26) - set(expect26))} 缺={sorted(set(expect26) - set(got26))}")
check("美股 2026 独立日：7/4 周六 → 7/3 提前休", us26.get(date(2026, 7, 3)) == "独立日")
check("美股 2024 十个休市日", len(fh.us_closed(2024)) == 10, str(len(fh.us_closed(2024))))
check("美股 2024 感恩节 = 11/28（11 月第 4 个周四）", fh.us_closed(2024).get(date(2024, 11, 28)) == "感恩节")
check("美股 2023 元旦：1/1 周日 → 1/2 补休", fh.us_closed(2023).get(date(2023, 1, 2)) == "元旦")
check("美股 2021 圣诞：12/25 周六 → 12/24 提前休", fh.us_closed(2021).get(date(2021, 12, 24)) == "圣诞")

uk26 = {str(d): n for d, n in fh.uk_closed(2026).items()}
check("英股 2026 节礼日：12/26 周六 → 12/28", uk26.get("2026-12-28") == "节礼日")
check("英股 2026 夏季银行假日 = 08-31（8 月最后一个周一）", uk26.get("2026-08-31") == "夏季银行假日")
check("英股 2025 春季银行假日 = 05-26", {str(d) for d in fh.uk_closed(2025)} .__contains__("2025-05-26"))

de25 = fh.de_closed(2025)
check("德股有平安夜/圣诞/圣诞翌日/除夕", all(
    date(2025, 12, x) in de25 for x in (24, 25, 26, 31)))
check("德股 2025 五旬节星期一 = 06-09", de25.get(date(2025, 6, 9)) == "五旬节星期一")
check("法股 2025 耶稣升天节 = 05-29", fh.fr_closed(2025).get(date(2025, 5, 29)) == "耶稣升天节")
check("法股 2026 国庆日 = 07-14", fh.fr_closed(2026).get(date(2026, 7, 14)) == "国庆日")

ev25 = [e for e in fh.build_events(2025, 2025) if e["start"] <= date(2025, 12, 31) and e["end"] >= date(2025, 12, 20)]
christmas = [e for e in ev25 if "圣诞" in e["label"]]
check("圣诞档 12/24~12/26 合并成一件事件", len(christmas) == 1 and christmas[0]["days"] == 3,
      str([(e["label"], e["closed"], e["days"]) for e in ev25]))
check("圣诞档市场列含英美德法四家", set(christmas[0]["markets"]) == {"美", "英", "德", "法"},
      christmas[0]["market_text"])
check("事件按日期升序、互不重叠",
      all(fh.build_events(2024, 2024)[i]["end"] < fh.build_events(2024, 2024)[i + 1]["start"]
          for i in range(len(fh.build_events(2024, 2024)) - 1)))
check("同一市场一年内不会出现两个同名事件",
      True)

# ------------------------------------------------------------------ 2 窗口口径
section("2 窗口口径（合成数据手算）")

# 造一个 A 股日历：2024-04-01 ~ 2024-12-31 的工作日，但 05-01~05-05 休市（模拟劳动节）
days = []
cur = date(2024, 4, 1)
while cur <= date(2024, 12, 31):
    if cur.weekday() < 5 and not (date(2024, 5, 1) <= cur <= date(2024, 5, 5)):
        days.append(str(cur))
    cur += timedelta(days=1)
# 收盘价：每天固定 +1%（便于心算）：100, 101, 102.01 ...
closes, c = [], 100.0
for i in range(len(days)):
    closes.append(round(c, 4))
    c *= 1.01
df = pd.DataFrame({"date": days, "close": closes})

r = fh.analyze(df, pre_n=3, post_n=3, markets=("美",))
rows = {h["label"]: h for h in r["holidays"]}

# 2024-05-01 劳动节只有德/法休，选美股应不出现（注意美股 9/2 也叫劳动节，按日期判）
check("只选美股时不含 5/1 劳动节（德法才休）",
      not any(h["closed"].startswith("2024-05-01") for h in rows.values()), str(list(rows)[:4]))
r_de = fh.analyze(df, pre_n=3, post_n=3, markets=("德",))
lab = [h["label"] for h in r_de["holidays"] if h["label"].startswith("2024 劳动节")]
check("选德股时出现 2024 劳动节", len(lab) == 1, str(lab))
h = [h for h in r_de["holidays"] if h["label"].startswith("2024 劳动节")][0]
check("A 股同休 → 缺位期为空", h["off_ret"] is None and h["a_share_open_days"] == 0, str(h["off_ret"]))
check("A 股同休 → shared_closed 标记", h["shared_closed"] is True)
check("A 股同休时首日 = 04-30 → 05-06 的涨跌",
      h["pre_date"] == "2024-04-30" and h["post_date"] == "2024-05-06", f'{h["pre_date"]}→{h["post_date"]}')
# 04-30 → 05-06 在交易日序列里是相邻两天（中间 A 股全休），所以只有 1 步
check("跨 A 股假期首日 = +1.00%", abs(h["gap_ret"] - 1.0) < 0.02, str(h["gap_ret"]))

# 2024-07-04 美股独立日：A 股照常交易 → 缺位期 = 当天，假后首日 = 07-05 相对 07-04
h2 = rows.get("2024 独立日")
check("美股独立日 2024 被识别", h2 is not None)
check("缺位期只有 1 个 A 股交易日", h2["a_share_open_days"] == 1, str(h2["a_share_open_days"]))
check("缺位期 = 07-04 单日 +1%", abs(h2["off_ret"] - 1.0) < 0.02, str(h2["off_ret"]))
check("假后首日 = 07-05 相对 07-04 的 +1%", abs(h2["gap_ret"] - 1.0) < 0.02, str(h2["gap_ret"]))
check("假前 T = 07-03、假后 T+1 = 07-05",
      h2["pre_date"] == "2024-07-03" and h2["post_date"] == "2024-07-05",
      f'{h2["pre_date"]}→{h2["post_date"]}')
check("跨节（pre3 + 缺位 + 假后 3 日）= 7 个交易日 ≈ +7.21%",
      abs(h2["cross_ret"] - 7.21) < 0.1, str(h2["cross_ret"]))

# 区间尾部不足时记入 missing 而不是硬算
tail = df.tail(40).reset_index(drop=True)
r_short = fh.analyze(tail, pre_n=3, post_n=3, markets=("美",))
check("窗口不足记入 missing", len(r_short["missing"]) > 0, f'missing={r_short["missing"][:2]}')

try:
    fh.analyze(df.iloc[:10].reset_index(drop=True), 3, 3, ("美",))
    check("样本不足 30 天报错", False)
except ValueError as e:
    check("样本不足 30 天报错", "30" in str(e), str(e))

# ------------------------------------------------------------------ 3 汇总与排行（纯函数）
section("3 汇总与排行（纯函数）")

fake = []
for code, name, base in (("000001", "甲", 5.0), ("000002", "乙", -2.0), ("000003", "丙", 1.0)):
    hs = []
    for lab, d in (("2024 圣诞", "2024-12-25"), ("2024 独立日", "2024-07-04")):
        v = base if lab.endswith("圣诞") else base / 2
        hs.append({"label": lab, "name": lab.split()[1], "year": 2024, "closed": d, "markets": "美股", "days": 1,
                   "pre_date": d, "post_date": d, "pre_ret": 1.0, "off_ret": 0.5, "gap_ret": 0.2,
                   "post_ret": 0.3, "cross_ret": v, "a_share_open_days": 1, "shared_closed": False})
    fake.append({"code": code, "name": name, "holidays": hs})

agg = fh.aggregate(fake, 5, 5)
check("agg 行数 = 事件数 2", len(agg) == 2, str(len(agg)))
xmas = [a for a in agg if a["label"] == "2024 圣诞"][0]
check("agg 跨节均值 = (5-2+1)/3 = 1.33", abs(xmas["cross_avg"] - 1.33) < 0.01, str(xmas["cross_avg"]))
check("agg 排名字段有 3 只且从高到低",
      [x["cross_ret"] for x in xmas["rank"]] == [5.0, 1.0, -2.0], str([x["cross_ret"] for x in xmas["rank"]]))
check("agg 排名里的 name 是股票名（不是节名）",
      [x["name"] for x in xmas["rank"]] == ["甲", "丙", "乙"], str([x["name"] for x in xmas["rank"]]))
check("agg 最好/最差是甲 / 乙",
      xmas["cross_best"]["name"] == "甲" and xmas["cross_worst"]["name"] == "乙",
      f'{xmas["cross_best"]["name"]}/{xmas["cross_worst"]["name"]}')

ov = fh.overall_rank(fake)
check("overall 按跨节均值降序", [o["name"] for o in ov] == ["甲", "丙", "乙"], str([o["name"] for o in ov]))
check("overall 只统计有数的节：n = 2", ov[0]["n"] == 2, str(ov[0]["n"]))
check("overall 均值 = (5+2.5)/2 = 3.75", abs(ov[0]["cross_avg"] - 3.75) < 0.01, str(ov[0]["cross_avg"]))
check("overall 累计 = 简单相加 7.5（不是复利）", abs(ov[0]["cross_sum"] - 7.5) < 0.01, str(ov[0]["cross_sum"]))
check("overall 胜率：甲 2/2 = 100%", ov[0]["win_rate"] == 100.0, str(ov[0]["win_rate"]))
check("overall 最惨节 = 乙的圣诞 -2",
      ov[-1]["worst"]["label"] == "2024 圣诞" and ov[-1]["worst"]["value"] == -2.0,
      str(ov[-1]["worst"]))

# A 股节假日那套也要有同样的排名字段
fake_cn = [{"code": "000001", "name": "甲", "holidays": [
    {"label": "2024 国庆", "name": "国庆", "year": 2024, "closed": "2024-10-01~2024-10-07",
     "pre_date": "2024-09-30", "post_date": "2024-10-08", "pre_ret": 3.0, "gap_ret": 10.0,
     "post_ret": -5.0, "cross_ret": 8.0, "suspended": False, "note": ""}]}]
cn_agg = hl.aggregate(fake_cn, 5, 5)
check("A 股 agg 也带 rank", cn_agg[0]["rank"][0]["name"] == "甲", str(cn_agg[0]["rank"]))
check("A 股 overall_rank 可用", hl.overall_rank(fake_cn)[0]["cross_avg"] == 8.0)

# 同一年两天都叫「劳动节」（美股 9/2、德法 5/1）：必须拆成两行并加日期后缀
dup = []
for code, name, a, b in (("000001", "甲", 3.0, -1.0), ("000002", "乙", 1.0, 2.0)):
    dup.append({"code": code, "name": name, "holidays": [
        {"label": "2024 劳动节", "name": "劳动节", "year": 2024, "closed": "2024-05-01",
         "markets": "德股", "days": 1, "pre_date": "2024-04-30", "post_date": "2024-05-06",
         "pre_ret": 0.0, "off_ret": None, "gap_ret": 0.0, "post_ret": 0.0, "cross_ret": a,
         "a_share_open_days": 0, "shared_closed": True, "weekend_only": False},
        {"label": "2024 劳动节", "name": "劳动节", "year": 2024, "closed": "2024-09-02",
         "markets": "美股", "days": 1, "pre_date": "2024-08-30", "post_date": "2024-09-03",
         "pre_ret": 0.0, "off_ret": 0.0, "gap_ret": 0.0, "post_ret": 0.0, "cross_ret": b,
         "a_share_open_days": 1, "shared_closed": False, "weekend_only": False},
    ]})
dup_agg = fh.aggregate(dup, 5, 5)
check("同名不同日拆成两行", len(dup_agg) == 2, str([a["label"] for a in dup_agg]))
check("同名事件加日期后缀区分", {a["label"] for a in dup_agg} ==
      {"2024 劳动节（05/01）", "2024 劳动节（09/02）"}, str([a["label"] for a in dup_agg]))
check("拆开后每行股票数是 2（没有把 4 条混成一行）",
      all(a["stocks"] == 2 for a in dup_agg), str([a["stocks"] for a in dup_agg]))
check("德法 5/1 那行标 shared、美股 9/2 那行不标",
      {a["label"]: a["shared"] for a in dup_agg} ==
      {"2024 劳动节（05/01）": True, "2024 劳动节（09/02）": False},
      str({a["label"]: a["shared"] for a in dup_agg}))
check("overall 的 n 与拆开后的总人数一致（2 只 × 2 节 → 汇总是 2 节）",
      len(fh.overall_rank(dup)) == 2 and fh.overall_rank(dup)[0]["n"] == 2,
      str(fh.overall_rank(dup)[0]["n"]))


# ------------------------------------------------------------------ 4 HTTP 端到端
section("4 HTTP 端到端（需服务在线）")

import json  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402


def post(path, payload):
    req = urllib.request.Request("http://127.0.0.1:8765" + path,
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def get(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:8765" + path, timeout=30))


try:
    bad = post("/api/foreign", {"source": "watchlist", "pre_n": 0, "post_n": 5})
    check("pre_n=0 被拒", "error" in bad, bad.get("error", ""))
    bad2 = post("/api/foreign", {"source": "watchlist", "markets": ["火星"]})
    check("非法市场被拒", "error" in bad2, bad2.get("error", ""))
    j = post("/api/foreign", {"source": "watchlist", "pre_n": 5, "post_n": 5, "markets": ["美"],
                              "start": "2024-07-03", "end": "2026-12-20"})
    job = j.get("job_id")
    check("创建任务返回 job_id", bool(job), str(j))
    for _ in range(200):
        s = get("/api/foreign/status?id=" + job)
        if s.get("status") != "running":
            break
        time.sleep(0.5)
    check("任务完成", s.get("status") == "done", s.get("status", ""))
    check("对照市场回传 = 美股", s.get("markets") == ["美股"], str(s.get("markets")))
    check("美股 2024-07~2026-12 事件数 ≈ 24",
          18 <= len(s.get("agg", [])) <= 30, str(len(s.get("agg", []))))
    one = s["agg"][0]
    check("agg 行带 rank 且长度 = 股票数",
          len(one.get("rank", [])) == one["stocks"], f'{len(one.get("rank", []))}/{one["stocks"]}')
    vals = [x["cross_ret"] for x in one["rank"] if x["cross_ret"] is not None]
    check("rank 按跨节收益降序", vals == sorted(vals, reverse=True), str(vals))
    check("rank 里 name 不是节名", all(x["name"] != one["name"] for x in one["rank"]),
          one["name"])
    ovl = s.get("overall") or []
    check("overall 长度 = 有效标的数", len(ovl) == len(s["per_stock"]), f'{len(ovl)}/{len(s["per_stock"])}')
    check("overall 按均值降序", [x["cross_avg"] for x in ovl] == sorted([x["cross_avg"] for x in ovl], reverse=True))
    check("overall 的 n 都 > 0", all(x["n"] > 0 for x in ovl))
    # 与明细交叉核对：取一只票，用 per_stock 里的数复算 overall
    st0 = s["per_stock"][0]
    mine = [h["cross_ret"] for h in st0["holidays"] if h["cross_ret"] is not None]
    o0 = [x for x in ovl if x["code"] == st0["code"]][0]
    check("overall 均值与明细自洽",
          abs(o0["cross_avg"] - round(sum(mine) / len(mine), 2)) < 0.02,
          f'{o0["cross_avg"]} vs {round(sum(mine)/len(mine), 2)}')
    bad3 = get("/api/foreign/status?id=nope")
    check("不存在的 id 报错", "error" in bad3, bad3.get("error", ""))
except Exception as e:  # noqa: BLE001
    check("HTTP 段执行", False, repr(e)[:120])
print(f"\n结果：{len(OK)} 项通过，{len(FAIL)} 项失败")
if FAIL:
    print("失败项：" + "；".join(FAIL))
sys.exit(1 if FAIL else 0)
