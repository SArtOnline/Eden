"""买卖提醒自检：交易日估算 / 窗口计算 / 画像聚合 / 两条通道的判定 + 接口端到端。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_alerts.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import date

sys.path.insert(0, ".")
from ashare import alerts as al  # noqa: E402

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


def api(path: str, body=None, method: str | None = None):
    if body is None and method is None:
        return json.loads(urllib.request.urlopen(BASE + path, timeout=180).read())
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method=method or "POST")
    return json.loads(urllib.request.urlopen(req, timeout=180).read())


TODAY = date(2026, 12, 21)          # 周一

print("\n[1] 交易日只按周末估")
check("2026-12-21 周一算交易日", al.is_trading_day(date(2026, 12, 21)))
check("2026-12-19 周六不算", not al.is_trading_day(date(2026, 12, 19)))
check("元旦前最后一个交易日 = 12-31（01-01 是周五）",
      al.last_trading_day_before(date(2027, 1, 1)) == date(2026, 12, 31),
      str(al.last_trading_day_before(date(2027, 1, 1))))
check("劳动节 2027-05-01 是周六 → 节前最后交易日 04-30",
      al.last_trading_day_before(date(2027, 5, 1)) == date(2027, 4, 30),
      str(al.last_trading_day_before(date(2027, 5, 1))))
check("2027-01-04 周一之前 → 01-01（周五，工作日）",
      al.last_trading_day_before(date(2027, 1, 4)) == date(2027, 1, 1),
      str(al.last_trading_day_before(date(2027, 1, 4))))
check("12-21 到 12-31 还有 8 个交易日", al.trading_days_until(TODAY, date(2026, 12, 31)) == 8,
      str(al.trading_days_until(TODAY, date(2026, 12, 31))))
check("目标就是今天 → 0", al.trading_days_until(TODAY, TODAY) == 0)
check("目标已过 → None（不返回负数）", al.trading_days_until(date(2026, 12, 22), TODAY) is None)

print("\n[2] 未来节日期")
check("2026-12-21 视角下一个元旦是 2027-01-01",
      al.next_occurrence(1, 1, TODAY) == date(2027, 1, 1), str(al.next_occurrence(1, 1, TODAY)))
check("元旦当天不跳到下一年", al.next_occurrence(1, 1, date(2027, 1, 1)) == date(2027, 1, 1))
check("劳动节跨年取 2027-05-01", al.next_occurrence(5, 1, TODAY) == date(2027, 5, 1))

ups = al.upcoming(TODAY)
names = [u["name"] for u in ups]
check("只列日期可算的三节里落在 210 天内的（元旦、劳动节）", names == ["元旦", "劳动节"], str(names))
u0 = ups[0]
check("元旦：休市首日 2027-01-01 / 节前 2026-12-31 / 还剩 8 个交易日 / 11 天后",
      u0["first_closed"] == "2027-01-01" and u0["pre_date"] == "2026-12-31"
      and u0["dte"] == 8 and u0["days"] == 11, str(u0))
check("春节/端午/中秋不在窗口提醒里（不猜农历）", not ({"春节", "端午", "中秋"} & set(names)))
check("fixed_note 说明了这个边界", "农历" in al.FIXED_NOTE)

print("\n[3] 画像：同节名跨年份合并")
per = [{
    "code": "000001", "name": "测试股",
    "holidays": [
        {"label": "2024 元旦", "name": "元旦", "cross_ret": 6.0, "kind": "domestic"},
        {"label": "2025 元旦", "name": "元旦", "cross_ret": -2.0, "kind": "domestic"},
        {"label": "2026 元旦", "name": "元旦", "cross_ret": 4.0, "kind": "domestic"},
        {"label": "2025 春节", "name": "春节", "cross_ret": None, "kind": "domestic"},
    ],
}]
prof = al.build_profile(per)
p = prof["000001"]
check("元旦聚合 3 届", p["元旦"]["n"] == 3, str(p["元旦"]["n"]))
check("元旦均值 = (6−2+4)/3 = 2.67", p["元旦"]["avg"] == 2.67, str(p["元旦"]["avg"]))
check("元旦胜率 2/3 = 66.7%", p["元旦"]["win"] == 66.7, str(p["元旦"]["win"]))
check("元旦最近一届 = 2026 的 +4.0", p["元旦"]["last"] == 4.0, str(p["元旦"]["last"]))
check("cross_ret 为 None 的节被跳过，不留空壳", "春节" not in p, str(list(p)))

print("\n[4] 价格通道")
check("现价 9.9 ≤ 买 10 → 买入", (al.price_signal(9.9, 10, 12) or {}).get("kind") == "buy")
check("现价 10.0 = 买价 → 也算买入（含着）",
      (al.price_signal(10.0, 10, 12) or {}).get("kind") == "buy")
check("现价 12.0 ≥ 卖 12 → 卖出", (al.price_signal(12.0, 10, 12) or {}).get("kind") == "sell")
check("区间中间不给信号", al.price_signal(11.0, 10, 12) is None)
check("没设规则不给信号", al.price_signal(11.0, None, None) is None)
check("价格缺失不给信号（不猜）", al.price_signal(None, 10, 12) is None)
check("空串当没填，不当 0", al.price_signal(11.0, "", "") is None)

print("\n[5] 节假日通道：窗口 + 幅度 + 样本三重门槛")
strong = {"元旦": {"n": 3, "avg": 5.0, "win": 66.7, "last": 4.0, "last_label": "2026 元旦"}}
s = al.holiday_signal(strong, ups, 3.0, 8)
check("进窗口 + 均值 ≥3 + 胜率 ≥50 → 买入", (s or {}).get("kind") == "buy", str(s and s.get("kind")))
check("买入依据里有节名和样本数", s and "元旦" in s["why"] and "3 届" in s["why"], str(s and s["why"]))
s2 = al.holiday_signal(strong, ups, 3.0, 5)
check("窗口 5 日、还剩 8 个交易日 → 不给方向，但带 dte/历史",
      s2 and s2.get("state") == "out_of_window" and s2["dte"] == 8 and s2["avg"] == 5.0, str(s2))
weak = {"元旦": {"n": 3, "avg": 1.0, "win": 66.7, "last": 1.0, "last_label": "2026 元旦"}}
s3 = al.holiday_signal(weak, ups, 3.0, 8)
check("均值没到门槛 → 只解释不给方向", s3 and s3.get("state") == "in_window" and not s3.get("kind")
      and "门槛" in s3["why"], str(s3))
few = {"元旦": {"n": 1, "avg": 9.0, "win": 100.0, "last": 9.0, "last_label": "2026 元旦"}}
s4 = al.holiday_signal(few, ups, 3.0, 8)
check("只有 1 届样本 → no_history（不拿一届当规律）",
      s4 and s4.get("state") == "no_history", str(s4))
bad = {"元旦": {"n": 3, "avg": -4.0, "win": 33.3, "last": -4.0, "last_label": "2026 元旦"}}
s5 = al.holiday_signal(bad, ups, 3.0, 8)
check("均值 ≤−3 且胜率 ≤50 → 卖出（节前减仓）", (s5 or {}).get("kind") == "sell", str(s5 and s5.get("kind")))
check("没有画像 → None", al.holiday_signal({}, ups, 3.0, 8) is None)
check("没有可算的节 → None", al.holiday_signal(strong, [], 3.0, 8) is None)

print("\n[6] evaluate：两条通道合并与排序")
watch = [{"code": "000001", "name": "甲"}, {"code": "000002", "name": "乙"}, {"code": "000003", "name": "丙"}]
quotes = {"000001": {"price": 9.0, "pct": -1.2, "source": "sina_rt"},
          "000002": {"price": 20.0, "pct": 0.4, "source": "sina_rt"},
          "000003": {"price": 5.0, "pct": 0.0, "source": "snapshot"}}
rules = {"000001": {"buy_price": 9.5, "sell_price": 12},
         "000002": {"sell_price": 19.0},
         "000003": {"enabled": False, "buy_price": 10}}
prof2 = {"000003": strong}
ev = al.evaluate(watch, quotes, rules, prof2, TODAY)
kinds = {x["code"]: x["kind"] for x in ev["items"]}
check("000001 现价 9 ≤ 买价 9.5 → buy", kinds["000001"] == "buy", str(kinds))
check("000002 现价 20 ≥ 卖价 19 → sell", kinds["000002"] == "sell", str(kinds))
check("000003 规则被关掉，节假日通道也不触发 → None", kinds["000003"] is None, str(kinds))
check("有信号的排在前面", [x["code"] for x in ev["items"]][-1] == "000003",
      str([x["code"] for x in ev["items"]]))
check("summary 计数 1 买 / 1 卖 / 1 无", ev["summary"] == {"count": 3, "buy": 1, "sell": 1, "none": 1},
      str(ev["summary"]))
check("000003 标出价格来源是本地快照", ev["items"][-1]["price_src"] == "snapshot")
check("返回里有 upcoming 和 fixed_note", bool(ev["upcoming"]) and bool(ev["fixed_note"]))

print("\n[7] 接口：GET / POST / DELETE")
a = api("/api/alerts")
wl = json.loads(open(os.path.join("data", "watchlist.json"), encoding="utf-8").read())
check(f"{len(wl)} 只自选股都在", a["summary"]["count"] == len(wl), str(a["summary"]))
check("返回各自的规则与信号数组", all("rule" in x and "signals" in x for x in a["items"]))
check("返回画像 meta 与 profile 本体", "generated_at" in a.get("profile_meta", {}) and a.get("profile"),
      str(list(a.get("profile", {}))[:3]))
check("fixed_note 透传", "农历" in a.get("fixed_note", ""))

code = a["items"][0]["code"]
price = a["items"][0]["price"]
mk = api("/api/alerts", {"code": code, "buy_price": round((price or 10) * 1.1, 2),
                         "sell_price": round((price or 10) * 1.5, 2), "holiday_thr": 4, "window": 7})
check("保存规则成功", mk.get("msg") == "已保存", str(mk))
check("阈值/窗口被记住", mk["rules"][code]["holiday_thr"] == 4.0 and mk["rules"][code]["window"] == 7,
      str(mk["rules"][code]))
a2 = api("/api/alerts")
it = next(x for x in a2["items"] if x["code"] == code)
check("买价设高 → 立刻给出买入提醒", it["kind"] == "buy", str(it["kind"]))
check("依据写明现价与买价", "限价买入" in (it["price_signal"] or {}).get("why", ""), str(it["price_signal"]))
check("买价 ≥ 卖价会被拒",
      bool(api("/api/alerts", {"code": code, "buy_price": 10, "sell_price": 9}).get("error")))
check("窗口 0 会被拒", bool(api("/api/alerts", {"code": code, "window": 0}).get("error")))
check("阈值 0 会被拒", bool(api("/api/alerts", {"code": code, "holiday_thr": 0}).get("error")))
dl = api("/api/alerts", {"code": code}, method="DELETE")
check("删除规则成功", code not in (dl.get("rules") or {}), str(list((dl.get("rules") or {}).keys())))
a3 = api("/api/alerts")
check("删完不再有价格提醒", not (next(x for x in a3["items"] if x["code"] == code)["price_signal"]))
check("画像是落盘的（7 只票 × 节名）", len(next(iter(a3["profile"].values()))) >= 4,
      str(list(next(iter(a3["profile"].values())).keys())))

print(f"\n结果：{ok} 项通过，{fail} 项失败")
sys.exit(1 if fail else 0)
