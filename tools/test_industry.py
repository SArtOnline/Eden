"""「名称旁标所属行业」自检：装饰函数行为 + 快照行业覆盖 + 四个接口真的把 industry 带出来。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_industry.py
"""
from __future__ import annotations

import json
import sys
import urllib.request

sys.path.insert(0, ".")
import app as A  # noqa: E402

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


IMAP = {"600036": "银行Ⅱ", "000002": "房地产开发", "300085": "软件开发"}

print("— 装饰函数（纯函数，手算）")
one = A._with_industry({"code": "600036", "name": "招商银行"}, IMAP)
check("单个行对象补上行业", one.get("industry") == "银行Ⅱ", str(one))

nested = A._with_industry({"results": [{"code": "600036", "name": "招商银行"},
                                       {"code": "300085", "name": "银之杰"}]}, IMAP)
check("顶层 results 列表逐行补行业",
      [r["industry"] for r in nested["results"]] == ["银行Ⅱ", "软件开发"], str(nested))

deep = A._with_industry([{"per_stock": [{"code": "000002", "name": "万科Ａ",
                                         "holidays": [{"code": "000002", "label": "元旦"}]}]}], IMAP)
check("嵌套两层都补（per_stock 与 holidays 里的行对象）",
      deep[0]["per_stock"][0]["industry"] == "房地产开发"
      and deep[0]["per_stock"][0]["holidays"][0]["industry"] == "房地产开发", str(deep))

keep = A._with_industry({"code": "600036", "industry": "自带值"}, IMAP)
check("已有 industry 不覆盖", keep["industry"] == "自带值", str(keep))

miss = A._with_industry({"code": "999999", "name": "查不到"}, IMAP)
check("映射里没有 → 空串而不是 None/省略", miss.get("industry") == "", str(miss))

odd = A._with_industry({"code": "600036.SH", "name": "带后缀"}, IMAP)
check("非 6 位数字代码不加 industry 键", "industry" not in odd, str(odd))

rule = A._with_industry({"rules": {"600036": {"buy_price": 40}}}, IMAP)
check("rules 这种 code 当键的字典不被误伤", "industry" not in rule["rules"]["600036"], str(rule))

print("— 行业映射（来自全市场快照）")
m = A._industry_map()
check(f"映射条目 > 4000（实测 {len(m)}）", len(m) > 4000)
check(f"条目全部非空（{sum(1 for v in m.values() if v)}/{len(m)}）",
      all(m.values()))
check("600036 → 银行Ⅱ", m.get("600036") == "银行Ⅱ", str(m.get("600036")))
check("000002 有行业（房地产）", bool(m.get("000002")), str(m.get("000002")))

print("— 接口真的带 industry")
w = api("/api/watchlist")
items = w.get("items") or []
check(f"自选 {len(items)} 只全部有 industry",
      bool(items) and all((it.get("industry") or "") for it in items),
      str([(it["code"], it.get("industry")) for it in items]))

k = api("/api/kline?code=600036&start=2026-06-01")
check("行情 stats.industry = 银行Ⅱ", (k.get("stats") or {}).get("industry") == "银行Ⅱ",
      str((k.get("stats") or {}).get("industry")))

job = api("/api/loss", {"source": "watchlist", "start": "2025-01-01", "end": "2026-12-21",
                        "drop": 0, "sort": "ret"})
sid = job.get("id") or job.get("job_id")
s = {}
for _ in range(120):
    import time as _t
    _t.sleep(1.5)
    s = api(f"/api/loss/status?id={sid}")
    if s.get("status") == "done":
        break
rows = [r for r in (s.get("results") or []) if "error" not in r]
check(f"跌幅排行 {len(rows)} 行都带 industry",
      bool(rows) and all((r.get("industry") or "") for r in rows),
      str([(r.get("code"), r.get("industry")) for r in rows if not r.get("industry")]))

al = api("/api/alerts")
aitems = al.get("items") or []
check(f"买卖提醒 {len(aitems)} 行都带 industry",
      bool(aitems) and all((it.get("industry") or "") for it in aitems),
      str([(it.get("code"), it.get("industry")) for it in aitems if not it.get("industry")]))

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
