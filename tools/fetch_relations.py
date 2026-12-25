"""批量抓「真实合作关系」并落盘：东财 F10 披露文本 → 抽取点名了其它 A 股的句子。

用法：
    .venv\\Scripts\\python.exe tools\\fetch_relations.py --codes 002123,300750 --dry
    .venv\\Scripts\\python.exe tools\\fetch_relations.py --codes 002123      # 写进 data/cache/relations.json
    .venv\\Scripts\\python.exe tools\\fetch_relations.py --top 200 --sleep 0.6   # 按总市值前 N 只批量补齐

约束：只认「披露文本里点名了另一家 A 股 + 带业务谓词」的边；抓不到就留空，
本质是一个可核查的证据库，不用行业相似度凑数。
"""
from __future__ import annotations

import argparse
import sys
import time

sys.path.insert(0, ".")
from ashare import datasource as ds  # noqa: E402
from ashare import relations as rel  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="", help="逗号分隔的股票代码")
    ap.add_argument("--top", type=int, default=0, help="按总市值取前 N 只（与 --codes 二选一）")
    ap.add_argument("--sleep", type=float, default=0.6)
    ap.add_argument("--dry", action="store_true", help="只打印不落盘")
    ap.add_argument("--show", type=int, default=8, help="每只票打印前几条证据")
    args = ap.parse_args()

    snap = ds.get_snapshot()
    names = {s["code"]: s.get("name", "") for s in snap}
    index = rel.build_name_index(snap)
    print(f"快照 {len(snap)} 只，可匹配简称 {len(index)} 个（≥4 字且唯一）")

    if args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    elif args.top:
        codes = [s["code"] for s in sorted(snap, key=lambda s: -(s.get("mktcap") or 0))[: args.top]]
    else:
        ap.error("需要 --codes 或 --top")

    total = 0
    for i, code in enumerate(codes, 1):
        text, src = rel.fetch_disclosure(code)
        edges = rel.extract_edges(text, code, index, source="+".join(src))
        total += len(edges)
        print(f"[{i}/{len(codes)}] {code} {names.get(code,'')} 文本 {len(text)} 字 "
              f"（{'+'.join(src) or '无来源'}）→ {len(edges)} 条边")
        for e in edges[: args.show]:
            print(f"    {e['kind']:<8} {e['code']} {e['name']}｜{e['evidence'][:90]}")
        if not args.dry:
            rel.put(code, names.get(code, ""), edges, src, len(text))
        time.sleep(args.sleep)
    print(f"\n合计 {total} 条关系" + ("（--dry 未落盘）" if args.dry else f"，已写入 {rel.STORE}"))


if __name__ == "__main__":
    main()
