# -*- coding: utf-8 -*-
"""抓「新浪行业分类」→ 代码/名称/行业，落盘 data/cache/stock_industry_sina.json。

为什么用它而不是东财 clist：东财 push2 对高频请求会 IP 级 RemoteDisconnected，
而板块资金页本身也要用东财，不能把额度耗在一次性映射上。新浪行业分类接口稳定、
请求量小（行业列表 1 次 + 每行业 1~3 页成分）。

口径：行业名为「新浪行业」分类（如 玻璃行业 / 船舶制造），与东财二级行业（如 白酒Ⅱ）不同。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

import requests

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "data", "cache", "stock_industry_sina.json")
HY_LIST = "http://money.finance.sina.com.cn/q/view/newSinaHy.php"
HY_NODE = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node={node}")
HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "http://finance.sina.com.cn/",
}


def get(url: str, tries: int = 3, gbk: bool = False):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=HDR, timeout=12)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            if gbk:
                r.encoding = "gbk"
                return r.text
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.2 * (i + 1))
    raise RuntimeError(str(last))


def main() -> int:
    txt = get(HY_LIST, gbk=True)
    items = re.findall(r'"(new_[a-z0-9]+)":"([^"]+)"', txt)
    inds: list[tuple[str, str, int]] = []
    for node, val in items:
        parts = val.split(",")
        if len(parts) < 3:
            continue
        try:
            cnt = int(parts[2])
        except ValueError:
            cnt = 0
        inds.append((node, parts[1], cnt))
    print(f"新浪行业 {len(inds)} 个，成分合计 {sum(c for _, _, c in inds)} 家")

    rows: dict[str, dict] = {}
    for i, (node, name, cnt) in enumerate(inds, 1):
        got = 0
        page = 1
        while page <= 20:
            try:
                arr = get(HY_NODE.format(page=page, node=node))
            except Exception as e:  # noqa: BLE001
                print(f"  [{name}] 第 {page} 页失败：{e}")
                break
            if not isinstance(arr, list) or not arr:
                break
            for it in arr:
                code = str(it.get("code") or "")
                if len(code) != 6:
                    continue
                rows[code] = {"name": it.get("name") or "", "industry": name}
                got += 1
            if len(arr) < 100:
                break
            page += 1
            time.sleep(0.15)
        print(f"  {i}/{len(inds)} {name}: {got} 家（接口标注 {cnt}）", flush=True)
        time.sleep(0.15)

    if len(rows) < 2000:
        print(f"只拿到 {len(rows)} 只，判定失败，不落盘", file=sys.stderr)
        return 2
    payload = {"saved": time.strftime("%Y-%m-%d %H:%M"), "n": len(rows),
               "industries": len({v["industry"] for v in rows.values()}), "source": "新浪行业分类",
               "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(payload, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"落盘 {OUT}：{len(rows)} 只 / {payload['industries']} 个行业 / "
          f"{os.path.getsize(OUT) // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
