# -*- coding: utf-8 -*-
"""探测：本地 K 线尾部日期分布 + 新浪批量报价接口能力（只读，不写数据）"""
import os
import re
import glob
import collections

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KL = os.path.join(BASE, "data", "kline")


def tail_date(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 2048))
            chunk = f.read().decode("utf-8", "ignore")
        for ln in reversed([x for x in chunk.splitlines() if x.strip()]):
            d = ln.split(",")[0].strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                return d
    except Exception:
        pass
    return ""


files = sorted(glob.glob(os.path.join(KL, "*_qfq.csv")))
cnt = collections.Counter()
stocks = [f for f in files if not os.path.basename(f).startswith("idx_")]
print("files=%d stocks=%d" % (len(files), len(stocks)))
for f in stocks:
    cnt[tail_date(f)] += 1
for d, n in sorted(cnt.items(), reverse=True)[:8]:
    print("  %s : %d" % (d or "(空/坏)", n))

# 新浪批量
import requests
codes = ["600519", "002123", "300364", "000001", "688256"][:5]
syms = []
for c in codes:
    if c.startswith(("6", "9")):
        syms.append("sh" + c)
    elif c.startswith(("4", "8")):
        syms.append("bj" + c)
    else:
        syms.append("sz" + c)
url = "https://hq.sinajs.cn/list=" + ",".join(syms)
r = requests.get(url, headers={"Referer": "https://finance.sina.com.cn/",
                               "User-Agent": "Mozilla/5.0"}, timeout=10)
print("sina status=%s bytes=%d" % (r.status_code, len(r.content)))
txt = r.content.decode("gbk", "ignore")
for line in txt.splitlines()[:2]:
    body = line.split('="', 1)[-1].rstrip('";')
    parts = body.split(",")
    print("  n_fields=%d head=%s" % (len(parts), parts[:6]))
    print("   tail=%s" % (parts[-4:],))
