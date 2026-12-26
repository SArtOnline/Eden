# -*- coding: utf-8 -*-
"""探测 2：新浪批量字段细节 + 一次 100 只能否成功 + 耗时（只读）"""
import time
import requests

codes = [f"{i:06d}" for i in range(1, 101)]
syms = []
for c in codes:
    if c.startswith(("6", "9")):
        syms.append("sh" + c)
    elif c.startswith(("4", "8")):
        syms.append("bj" + c)
    else:
        syms.append("sz" + c)

url = "https://hq.sinajs.cn/list=" + ",".join(syms)
t0 = time.time()
r = requests.get(url, headers={"Referer": "https://finance.sina.com.cn/",
                               "User-Agent": "Mozilla/5.0"}, timeout=15)
dt = time.time() - t0
txt = r.content.decode("gbk", "ignore")
lines = [x for x in txt.splitlines() if '="' in x]
print("status=%s bytes=%d lines=%d elapsed=%.2fs" % (r.status_code, len(r.content), len(lines), dt))

for line in lines[:3]:
    sym = line.split("hq_str_")[1].split("=")[0]
    body = line.split('="', 1)[-1].rstrip('";')
    p = body.split(",")
    print("%s n=%d" % (sym, len(p)))
    for i, v in enumerate(p):
        if i <= 9 or i >= 29:
            print("   [%02d] %s" % (i, v[:28]))
    break

ok = 0
for line in lines:
    body = line.split('="', 1)[-1].rstrip('";')
    p = body.split(",")
    if len(p) >= 32 and p[3] and float(p[3]) > 0:
        ok += 1
print("valid_rows=%d/%d" % (ok, len(lines)))
