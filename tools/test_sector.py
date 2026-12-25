# -*- coding: utf-8 -*-
r"""板块资金模块自检：口径校验，不打网络。

用法（在 ashare-lab 目录下）：
    .\.venv\Scripts\python.exe tools\test_sector.py

校验点：
1) filter_rows / summarize 的筛选与汇总口径自洽（用本地快照构造假数据，不打东财）
2) 三口径（等权 / 市值加权 / 成交额加权）聚合结果互不相同，且等权可由成分股直接复算
3) 月度缓存可命中，且 rows 里三口径字段齐全
"""
import os
import sys
import json
import glob

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashare import sector as sec  # noqa: E402

FAIL = []


def check(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  " + extra) if extra else ""))
    if not cond:
        FAIL.append(name)


def test_filter_summarize():
    print("[1] filter_rows / summarize")
    rows = [
        {"code": "A", "name": "甲", "main_net": 5e8, "pct": 1.0, "stocks": 10,
         "up": 6, "down": 4, "main_pct": 3.0},
        {"code": "B", "name": "乙", "main_net": -3e8, "pct": -2.0, "stocks": 20,
         "up": 5, "down": 15, "main_pct": -4.0},
        {"code": "C", "name": "丙", "main_net": 0.0, "pct": 0.0, "stocks": 5,
         "up": 3, "down": 2, "main_pct": 0.0},
    ]
    f = sec.filter_rows(rows, min_stocks=10, q="")
    check("规模筛选只留 stocks>=10", [r["code"] for r in f] == ["A", "B"])
    f2 = sec.filter_rows(rows, min_stocks=0, q="乙")
    check("关键字搜索命中单条", len(f2) == 1 and f2[0]["code"] == "B")
    s = sec.summarize(rows)
    check("净流入合计 = 2 亿", abs(s["net_total"] / 1e8 - 2.0) < 1e-6,
          "got %.4f 亿" % (s["net_total"] / 1e8))
    check("净流入/净流出板块 = 1/1", (s["in_count"], s["out_count"]) == (1, 1),
          "got %s/%s" % (s["in_count"], s["out_count"]))
    check("中位涨跌幅 = 0", abs(s["median_pct"]) < 1e-9)


def test_monthly_cache():
    print("[2] local_monthly 缓存与三口径字段")
    if not os.path.exists(sec.MONTH_CACHE):
        print("  SKIP 没有月度缓存，先点一次「生成」再跑本自检")
        return
    with open(sec.MONTH_CACHE, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    rows = d.get("rows") or []
    check("行业数 > 50", len(rows) > 50, "got %d" % len(rows))
    need = ("months", "months_eq", "months_cap", "cum", "cum_eq", "cum_cap",
            "win", "win_eq", "win_cap")
    miss = [k for r in rows[:5] for k in need if k not in r]
    check("三口径字段齐全", not miss, "missing=%s" % sorted(set(miss)))
    diff = sum(1 for r in rows if r.get("cum") is not None and r.get("cum_eq") is not None
               and abs(r["cum"] - r["cum_eq"]) > 0.01)
    check("加权与等权结果确实不同（防止算成同一列）", diff > len(rows) * 0.5,
          "diff_rows=%d/%d" % (diff, len(rows)))
    neg = [r["name"] for r in rows if r.get("stocks", 0) < d.get("min_stocks", 5)]
    check("成分数都达到 min_stocks", not neg, "violate=%s" % neg[:5])


def test_equal_weight_one_industry():
    print("[3] 抽一个行业复算等权（用本地 CSV 原始数据）")
    if not os.path.exists(sec.MONTH_CACHE):
        print("  SKIP 无缓存")
        return
    with open(sec.MONTH_CACHE, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    target = None
    for r in d["rows"]:
        if r.get("stocks", 0) >= 20 and r.get("months_eq"):
            target = r
            break
    if not target:
        print("  SKIP 找不到 >=20 只成分的行业")
        return
    name = target["name"]
    month = d["months"][-2]  # 倒数第二个月是完整月
    ind = sec.industry_map()
    codes = [c for c, m in ind.items() if m["industry"] == name]
    rets = []
    for c in codes:
        p = os.path.join(sec.KLINE_DIR, "%s_qfq.csv" % c)
        if not os.path.exists(p):
            continue
        mm = sec._monthly_of_file(p, len(d["months"]))
        if month in mm:
            rets.append(mm[month][0])
    if not rets:
        print("  SKIP 该行业当月没有可用本地数据")
        return
    calc = sum(rets) / len(rets)
    got = (target.get("months_eq") or {}).get(month)
    check("等权复算一致：%s %s" % (name, month), got is not None and abs(calc - got) < 1e-6,
          "calc=%.4f file=%.4f n=%d" % (calc, got if got is not None else float("nan"), len(rets)))


def test_stock_boards_offline():
    print("[4] 个股 → 相关板块（离线部分：输入解析 + 风格/指数识别）")
    hit, miss = sec.resolve_tokens("600519, 五粮液 泸州老窖, 000001")
    codes = [h["code"] for h in hit]
    check("解析出 4 只（含带空格的「五 粮 液」）", codes == ["600519", "000858", "000568", "000001"],
          "got %s miss=%s" % (codes, miss))
    check("显示名去掉内部空格", all(" " not in h["name"] for h in hit),
          "got %s" % [h["name"] for h in hit])
    hit2, miss2 = sec.resolve_tokens("不存在的票xyz")
    check("无法识别的词进 unresolved", not hit2 and miss2 == ["不存在的票xyz"], "got %s" % miss2)
    style_hit = ["HS300_", "上证50_", "茅指数", "消费风格", "机构重仓", "股东户数减少", "深成500", "百元股"]
    style_miss = ["白酒", "电商概念", "食品饮料", "央国企改革", "西部大开发", "乡村振兴"]
    bad = [n for n in style_hit if not sec.STYLE_PAT.search(n)]
    bad2 = [n for n in style_miss if sec.STYLE_PAT.search(n)]
    check("指数 / 风格 / 资金类名称被识别", not bad, "漏=%s" % bad)
    check("真行业 / 真概念不被误杀", not bad2, "误杀=%s" % bad2)


if __name__ == "__main__":
    test_filter_summarize()
    test_monthly_cache()
    test_equal_weight_one_industry()
    test_stock_boards_offline()
    print("\n结果：" + ("全部通过" if not FAIL else "失败 %d 项 -> %s" % (len(FAIL), FAIL)))
    sys.exit(0 if not FAIL else 1)
