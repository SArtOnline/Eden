"""真实披露关系（ashare/relations.py + /api/relations）的自检。

覆盖：
  1. 名称索引：短名/重名过滤
  2. 左边界：英文/数字/汉字复合词里不许误命中（如「英国新能源科技公司」不得命中「国新能源」）
  3. 方向判定：采购→上游、销售→下游、合作→合作、无谓词+PEER 词→合作、纯股权/治理词→丢弃
  4. 数据源句：『根据X数据』不产出边
  5. 去重：同 (code, kind) 只留一条
  6. 自身排除：不产出自环
  7. /api/relations 字段：center/edges/stats/notes/sources/fetched_at
  8. 空态：无点名时应返回 note 而不是 error

用法：.venv\\Scripts\\python.exe tools\\test_relations.py
"""
import sys
import urllib.request
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ashare import relations as rel  # noqa: E402

OK, FAIL = [], []


def check(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra and not cond else ""))


IDX = {
    "贵州茅台": "600519",
    "五粮液": "000858",
    "招商银行": "600036",
    "中国移动": "600941",
    "中国电信": "601728",
    "中国联通": "600050",
    "国新能源": "600617",
    "梦网科技": "002123",
    "宁德时代": "300750",
    "洛阳钼业": "603993",
    "永福股份": "300712",
}


def edges(text, own="002123", **kw):
    return rel.extract_edges(text, own, IDX, **kw)


def kinds(es):
    return sorted((e["code"], e["kind"]) for e in es)


def main():
    print("[1] 名称索引")
    snap = [
        {"code": "600519", "name": "贵州茅台"},
        {"code": "000001", "name": "平安银行"},
        {"code": "000002", "name": "平安银行"},   # 重名
        {"code": "300999", "name": "金龙鱼"},      # 3 字
        {"code": "600000", "name": "浦发银行"},
    ]
    idx = rel.build_name_index(snap)
    check("≥4 字唯一名保留", idx.get("贵州茅台") == "600519")
    check("重名丢弃", "平安银行" not in idx)
    check("3 字名丢弃", "金龙鱼" not in idx)
    check("自身名也进索引（由抽取层排除）", idx.get("浦发银行") == "600000")

    print("[2] 左边界")
    es = edges("公司与英国新能源科技公司签署合作协议，共同开发储能项目。")
    check("复合词内不误命中（英国新能源 ≠ 国新能源）", not es, kinds(es))
    es = edges("公司与中国移动、中国电信深度合作，融入运营商生态。")
    check("顿号列举可命中", {e["code"] for e in es} == {"600941", "601728"}, kinds(es))
    es = edges("报告期内公司向中国联通采购带宽资源。")
    check("『向X采购』可命中", any(e["code"] == "600050" for e in es), kinds(es))

    print("[3] 方向判定")
    es = edges("公司向洛阳钼业采购钴中间品，保障上游原料供应。")
    e = next((x for x in es if x["code"] == "603993"), None)
    check("采购→supplier", e and e["kind"] == "supplier", e and e["kind"])
    check("direction=up", e and e["direction"] == "up", e and e.get("direction"))
    es = edges("公司向洛阳钼业销售储能电池系统，形成稳定订单。")
    e = next((x for x in es if x["code"] == "603993"), None)
    check("销售→client", e and e["kind"] == "client", e and e["kind"])
    es = edges("公司与宁德时代签署 60GWh 钠离子电池战略合作协议。")
    e = next((x for x in es if x["code"] == "300750"), None)
    check("合作→partner", e and e["kind"] == "partner", e and e["kind"])
    check("合作 direction=both/none", e and e["direction"] in ("both", "none", ""), e and e.get("direction"))
    es = edges("公司股东贵州茅台减持 0.5% 股份，控股股东持股比例下降。")
    check("股权类词不产出边", not es, kinds(es))
    es = edges("公司董事由五粮液委派，监事会主席来自招商银行。")
    check("治理类词不产出边", not es, kinds(es))

    print("[4] 数据源句过滤")
    es = edges("根据中国移动统计数据，行业出货量同比增长 12%。")
    check("『根据X数据』不产出边", not es, kinds(es))
    es = edges("参考招商银行研究报告，行业景气度回升。")
    check("『参考X报告』不产出边", not es, kinds(es))

    print("[5] 去重与自环")
    es = edges("公司与中国移动合作。公司与中国移动签署 5G 消息合作协议。")
    check("同 (code,kind) 去重", len([x for x in es if x["code"] == "600941"]) == 1, kinds(es))
    es = edges("公司与中国移动合作。中国移动是公司的重要客户，公司向中国移动销售平台产品。")
    check("同一对手方允许两种关系（合作+下游）",
          {x["kind"] for x in es if x["code"] == "600941"} == {"partner", "client"}, kinds(es))
    es = edges("梦网科技与中国移动合作。", own="002123")
    check("不产出自环", all(x["code"] != "002123" for x in es), kinds(es))

    print("[6] 字段完整性")
    es = edges("公司与中国移动深度合作，共建 5G 消息平台。", source="经营评述", report_date="2026-06-30")
    e = es[0] if es else {}
    for k in ("code", "name", "kind", "direction", "evidence", "source", "report_date"):
        check(f"边含 {k}", k in e and e[k] != "", e)
    check("evidence 是原句", "5G 消息平台" in (e.get("evidence") or ""), e.get("evidence"))
    check("source 透传", e.get("source") == "经营评述", e.get("source"))
    check("kind 合法", e.get("kind") in rel.KIND_CN, e.get("kind"))

    print("[7] 接口")
    def get(url):
        with urllib.request.urlopen(url, timeout=40) as r:
            return json.loads(r.read().decode("utf-8"))

    d = get("http://127.0.0.1:8765/api/relations?code=002123")
    for k in ("center", "edges", "stats", "sources", "fetched_at"):
        check(f"/api/relations 有 {k}", k in d, list(d)[:8])
    check("center 有 code/name/industry", all(d["center"].get(x) for x in ("code", "name", "industry")), d.get("center"))
    check("edges 是 list", isinstance(d["edges"], list))
    if d["edges"]:
        e = d["edges"][0]
        for k in ("code", "name", "kind", "evidence", "source"):
            check(f"接口边含 {k}", k in e)
    st = d.get("stats") or {}
    check("stats 计数等于边数", sum(st.values()) == len(d["edges"]), (st, len(d["edges"])))

    d2 = get("http://127.0.0.1:8765/api/relations?code=600036")
    check("空态不报错", "error" not in d2, d2.get("error"))
    check("空态给 note", bool(d2.get("notes")), d2.get("notes"))
    check("空态 edges 为空 list", d2.get("edges") == [])

    print(f"\n通过 {len(OK)} / {len(OK) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  - " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
