# -*- coding: utf-8 -*-
"""一次性抓全市场「代码 → 名称 / 行业 / 市值」，落盘 data/cache/stock_industry.json。

为什么要它：本地 snapshot.json 只有 100 只票带行业，line 不了「板块月度资金」这种全市场聚合。
东财 clist 的 f100 字段就是该股所属的东财二级行业（如 白酒Ⅱ、通信设备），50 页取全。
"""
from __future__ import annotations

import json
import os
import sys
import time

import requests

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "data", "cache", "stock_industry.json")
CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
FIELDS = "f12,f14,f100,f20"
HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}
PZ = 100


def get(url: str, tries: int = 4) -> dict:
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=HDR, timeout=15)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 + 3 * i)
    raise RuntimeError(str(last))


def main() -> int:
    out: dict[str, dict] = {}
    pn = 1
    total = None
    while True:
        url = (f"{CLIST}?pn={pn}&pz={PZ}&po=1&np=1&fltt=2&invt=2&fid=f12&fs={FS}&fields={FIELDS}")
        j = get(url)
        data = j.get("data") or {}
        rows = data.get("diff") or []
        if total is None:
            total = data.get("total") or 0
            print(f"总股票数 {total}", flush=True)
        if not rows:
            break
        for it in rows:
            code = str(it.get("f12") or "")
            if len(code) != 6:
                continue
            out[code] = {"name": it.get("f14") or "",
                         "industry": (it.get("f100") or "").strip(),
                         "mktcap": it.get("f20") if isinstance(it.get("f20"), (int, float)) else None}
        print(f"  第 {pn} 页 +{len(rows)} → 累计 {len(out)}", flush=True)
        if total and len(out) >= total:
            break
        pn += 1
        if pn > 80:
            break
        time.sleep(0.45)

    if len(out) < 1000:
        print(f"只拿到 {len(out)} 只，判定失败，不落盘", file=sys.stderr)
        return 2
    inds = {v["industry"] for v in out.values() if v["industry"]}
    payload = {"saved": time.strftime("%Y-%m-%d %H:%M"), "n": len(out),
               "industries": len(inds), "rows": out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    print(f"落盘 {OUT}：{len(out)} 只 / {len(inds)} 个行业 / {os.path.getsize(OUT) // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
