"""产业链三段（原材料 / 生产 / 销售或服务）自检：口径表覆盖 + 关键字兜底 + 涨跌计数 + 接口。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_chain.py
"""
from __future__ import annotations

import json
import sys
import time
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


def api(path: str, body: dict | None = None):
    if body is None:
        return json.loads(urllib.request.urlopen(BASE + path, timeout=120).read())
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=180).read())


print("— 口径表")
n = len(ch.INDUSTRY_STAGE)
parts = {s: sum(1 for v in ch.INDUSTRY_STAGE.values() if v == s) for s in ch.STAGES}
check(f"具名行业 {n} 个全部落进三段（{parts}）", sum(parts.values()) == n and n >= 120, str(parts))
check("没有空值/非法值", set(ch.INDUSTRY_STAGE.values()) <= set(ch.STAGES))
check("三段都非空", all(parts[s] > 10 for s in ch.STAGES), str(parts))

print("— 典型行业归类")
cases = {
    "煤炭开采": "原材料", "普钢": "原材料", "化学原料": "原材料", "水泥": "原材料",
    "种植业": "原材料", "造纸": "原材料",
    "半导体": "生产", "汽车零部件": "生产", "白酒Ⅱ": "生产", "医疗器械": "生产",
    "光伏设备": "生产", "房屋建设Ⅱ": "生产",
    "银行Ⅱ": "销售或服务", "证券Ⅱ": "销售或服务", "软件开发": "销售或服务",
    "游戏Ⅱ": "销售或服务", "物流": "销售或服务", "电力": "销售或服务",
    "油服工程": "销售或服务", "医疗服务": "销售或服务",
}
bad = {k: (ch.stage_of(k), v) for k, v in cases.items() if ch.stage_of(k) != v}
check(f"典型 19 个行业归类正确（错 {len(bad)}）", not bad, str(bad))

print("— 关键字兜底与空值")
check("新行业「某某银行」→ 销售或服务", ch.stage_of("某某银行") == "销售或服务")
check("新行业「超导材料」→ 原材料", ch.stage_of("超导材料") == "原材料")
check("新行业「精密设备」→ 生产", ch.stage_of("精密设备") == "生产")
check("空行业 / 「-」→ 空串（不硬猜）", ch.stage_of("") == "" and ch.stage_of("-") == "")
check("完全看不懂的名字 → 空串", ch.stage_of("ZZZ") == "", ch.stage_of("ZZZ"))

print("— counts() 手算")
rows = [
    {"stage": "原材料", "ret": 12.0}, {"stage": "原材料", "ret": -3.0},
    {"stage": "原材料", "ret": 0.0}, {"stage": "原材料", "ret": None},
    {"stage": "生产", "ret": 5.0}, {"stage": "销售或服务", "ret": -1.0},
    {"stage": "销售或服务"}, {"stage": ""}, {"stage": "火星"},
]
c = ch.counts(rows, "ret")
check("原材料 涨1 跌1 平1 无数据1 共4",
      (c["原材料"]["up"], c["原材料"]["down"], c["原材料"]["flat"], c["原材料"]["na"], c["原材料"]["n"])
      == (1, 1, 1, 1, 4), str(c["原材料"]))
check("生产 涨1", c["生产"]["up"] == 1 and c["生产"]["n"] == 1, str(c["生产"]))
check("销售或服务 跌1、缺字段记 1 无数据", c["销售或服务"]["down"] == 1 and c["销售或服务"]["na"] == 1,
      str(c["销售或服务"]))
check("空 stage 与「火星」都进未分类（2 只）", c["未分类"]["n"] == 2, str(c["未分类"]))

print("— 快照覆盖率（本地缓存）")
snap = json.load(open("data/cache/snapshot.json", encoding="utf-8"))
named = [s for s in snap if (s.get("industry") or "") not in ("", "-")]
miss = sorted({s["industry"] for s in named if not ch.stage_of(s["industry"])})
check(f"快照 {len(named)} 只有行业名的票，行业全被归类（漏 {len(miss)}）", not miss, str(miss[:8]))
blank = len(snap) - len(named)
print(f"     (另有 {blank} 只行业字段为空/「-」，按口径不硬猜、前端不显示标签)")

print("— 接口真的带 stage")
w = api("/api/watchlist").get("items") or []
check(f"自选 {len(w)} 只全部有 stage", bool(w) and all(it.get("stage") in ch.STAGES for it in w),
      str([(it.get("code"), it.get("stage")) for it in w if it.get("stage") not in ch.STAGES]))
by = {it["code"]: it.get("stage") for it in w}
check("招商银行类 → 销售或服务（601212 白银有色应为 原材料）",
      by.get("601212") == "原材料" and by.get("300085") == "销售或服务", str(by))

k = api("/api/kline?code=600036&start=2026-06-01").get("stats") or {}
check("行情 stats.stage = 销售或服务（招商银行，行业 银行Ⅱ）", k.get("stage") == "销售或服务",
      f"{k.get('industry')} → {k.get('stage')}")

job = api("/api/loss", {"source": "watchlist", "start": "2025-01-01", "end": "2026-12-21",
                        "drop": 0, "sort": "ret"})
sid = job.get("id") or job.get("job_id")
s = {}
for _ in range(120):
    time.sleep(1.5)
    s = api(f"/api/loss/status?id={sid}")
    if s.get("status") == "done":
        break
rows = [r for r in (s.get("results") or []) if "error" not in r]
check(f"跌幅排行 {len(rows)} 行都带 stage", bool(rows) and all(r.get("stage") in ch.STAGES for r in rows),
      str([(r.get("code"), r.get("stage")) for r in rows if r.get("stage") not in ch.STAGES]))
agg = ch.counts(rows, "ret")
check("用同一批行算三段涨跌只数 = 行数",
      sum(agg[x]["n"] for x in agg) == len(rows), f"{agg} vs {len(rows)}")
print(f"     本地实测：原材料 {agg['原材料']['up']}涨/{agg['原材料']['down']}跌，"
      f"生产 {agg['生产']['up']}涨/{agg['生产']['down']}跌，"
      f"销售或服务 {agg['销售或服务']['up']}涨/{agg['销售或服务']['down']}跌")

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
