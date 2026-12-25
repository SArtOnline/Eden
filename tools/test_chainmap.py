"""产业链关联图谱自检：/api/chainmap 的参数边界、段位分组、去重、相关性口径、缓存一致性。

用法（需服务已启动）：
    .venv\\Scripts\\python.exe tools\\test_chainmap.py
"""
from __future__ import annotations

import json
import sys
import urllib.request

sys.path.insert(0, ".")
from ashare import chain as ch  # noqa: E402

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


def api(path: str):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=180).read())


# ---------------------------------------------------------------- 参数边界
print("— 参数边界")
d = api("/api/chainmap")
check("缺 code 返回 error", bool(d.get("error")), str(d)[:120])

d = api("/api/chainmap?code=600519&n=99&days=60")
check("n=99 被夹到 6", d.get("params", {}).get("n") == 6, str(d.get("params")))

d = api("/api/chainmap?code=600519&n=0&days=60")
check("n=0 被夹到 1", d.get("params", {}).get("n") == 1, str(d.get("params")))

d = api("/api/chainmap?code=600519&n=2&days=1")
check("days=1 被夹到 30", d.get("params", {}).get("days") == 30, str(d.get("params")))

d = api("/api/chainmap?code=600519&n=2&days=9999")
check("days=9999 被夹到 400", d.get("params", {}).get("days") == 400, str(d.get("params")))

d = api("/api/chainmap?code=600519&n=abc")
check("n 非整数返回 error", bool(d.get("error")), str(d)[:120])

# ---------------------------------------------------------------- 正常返回
print("— 正常返回（600519 / n=3 / 120 日）")
d = api("/api/chainmap?code=600519&n=3&days=120")
if d.get("error"):
    check("接口可用", False, d["error"])
else:
    c = d["center"]
    check("中心=贵州茅台（白酒Ⅱ/生产）",
          c["code"] == "600519" and "茅台" in c["name"] and c["industry"] == "白酒Ⅱ"
          and c["stage"] == "生产", str(c)[:120])
    check("中心带产业链说明（食品饮料）",
          any(x.get("name") == "食品饮料" for x in (c.get("chains") or [])), str(c.get("chains")))

    stages = [g["stage"] for g in d["groups"]]
    check("groups 三段齐全且顺序为 原材料→生产→销售或服务",
          stages == ["原材料", "生产", "销售或服务"], str(stages))

    all_peers = [s for g in d["groups"] for s in g["stocks"]]
    check("三段共取到关联票", len(all_peers) >= 9, str(len(all_peers)))

    # 每段每行业的只数不超过 n
    per = {}
    for g in d["groups"]:
        for s in g["stocks"]:
            per[(g["stage"], s["industry"])] = per.get((g["stage"], s["industry"]), 0) + 1
    check(f"每个（段位,行业）只数 ≤ n={d['params']['n']}",
          all(v <= d["params"]["n"] for v in per.values()), str(per))

    # 段位标签与 chain 口径表一致
    bad = [(s["code"], s["industry"], g["stage"], ch.stage_of(s["industry"]))
           for g in d["groups"] for s in g["stocks"]
           if ch.stage_of(s["industry"]) != g["stage"]]
    check("段位分组与 ashare.chain.stage_of 口径一致", not bad, str(bad[:4]))

    # 中心票不出现在关联里
    check("中心票未混入关联列表", all(s["code"] != "600519" for s in all_peers))

    # 全量去重（三段 + 同业）
    codes = [s["code"] for s in all_peers] + [s["code"] for s in (d["peers"] or {}).get("stocks", [])]
    check(f"全量 code 唯一（{len(codes)} 条）", len(codes) == len(set(codes)),
          str([x for x in codes if codes.count(x) > 1][:5]))

    # 同业 = 与中心同行业
    peers = (d["peers"] or {}).get("stocks", [])
    check(f"同业 {len(peers)} 只行业均为白酒Ⅱ",
          bool(peers) and all(s["industry"] == "白酒Ⅱ" for s in peers),
          str([(s["code"], s["industry"]) for s in peers]))

    # 相关性 / 区间涨跌口径
    bad_corr = [(s["code"], s["corr"]) for s in all_peers
                if s["corr"] is not None and not (-1.0001 <= s["corr"] <= 1.0001)]
    check("相关性要么为空要么落在 [-1,1]", not bad_corr, str(bad_corr[:4]))
    check("相关性有实际数值（不是全空）", any(s["corr"] is not None for s in all_peers))
    check("区间涨跌为数值", all(isinstance(s["ret"], (int, float)) for s in all_peers),
          str([(s["code"], s["ret"]) for s in all_peers if not isinstance(s["ret"], (int, float))][:4]))

    # 段内排序：按 |相关性| 降序，空值当 0，次键市值降序
    desc_bad = []
    for g in d["groups"]:
        keys = [(-abs(s["corr"] or 0), -(s["mktcap"] or 0)) for s in g["stocks"]]
        if keys != sorted(keys):
            desc_bad.append((g["stage"], keys[:4]))
    check("段内按 |相关性| 降序、空值当 0、次键市值降序", not desc_bad, str(desc_bad[:3]))

    # 选票口径核验：每（段位,行业）块内入选票的市值，不低于同行业未入选票的最高市值
    from ashare import datasource as ds  # noqa: E402  延迟导入，避免影响纯口径用例

    snap = ds.get_snapshot()
    picked_codes = {s["code"] for s in all_peers} | {s["code"] for s in peers} | {"600519"}
    cap_of = {s["code"]: (s.get("mktcap") or 0) / 1e8 for s in snap}
    miss = []
    blocks = {}
    for g in d["groups"]:
        for s in g["stocks"]:
            blocks.setdefault((g["stage"], s["industry"]), []).append(s["code"])
    for (st, ind), codes in blocks.items():
        if len(codes) < d["params"]["n"]:
            continue  # 该行业总共不够 n 只
        lowest_in = min(cap_of.get(c, 0) for c in codes)
        rest = [cap_of[s["code"]] for s in snap
                if (s.get("industry") or "") == ind and s["code"] not in picked_codes]
        if rest and max(rest) > lowest_in + 0.05:
            miss.append((st, ind, round(lowest_in, 1), round(max(rest), 1)))
    check("每块入选票均为该行业市值前 n（无漏选更高市值票）", not miss, str(miss[:3]))

    p = d["params"]
    check(f"窗口 {p['start']}~{p['end']} 与 days 一致", p["start"] < p["end"] and p["days"] == 120, str(p))

# ---------------------------------------------------------------- 换标的 / 缓存
print("— 换标的与缓存")
d2 = api("/api/chainmap?code=600036&n=3&days=120")
c2 = d2.get("center") or {}
check("600036 中心=招商银行/银行Ⅱ", c2.get("code") == "600036" and c2.get("industry") == "银行Ⅱ",
      str(c2)[:100])
check("银行Ⅱ 落在销售或服务段", c2.get("stage") == ch.stage_of("银行Ⅱ"), str(c2.get("stage")))

d3 = api("/api/chainmap?code=600036&n=3&days=120")
check("同参数重复请求结果完全一致（进程内缓存 600s）",
      json.dumps(d3, sort_keys=True, ensure_ascii=False) == json.dumps(d2, sort_keys=True, ensure_ascii=False))

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
