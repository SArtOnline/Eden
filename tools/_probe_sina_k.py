# -*- coding: utf-8 -*-
import json, time, urllib.request
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
     "Referer": "https://finance.sina.com.cn/"}
U = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
     "?symbol={s}&scale=240&ma=no&datalen={n}")
for code, sym in (("600519", "sh600519"), ("002235", "sz002235"), ("300044", "sz300044")):
    url = U.format(s=sym, n=12)
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=H)
        raw = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
        el = time.time() - t0
        s = raw.strip()
        if s.startswith("("):
            s = s[1:-1]
        arr = json.loads(s)
        print(code, "ok", round(el, 3), "s rows=", len(arr), "last3=",
              [(r["day"], r["close"]) for r in arr[-3:]])
    except Exception as e:
        print(code, "ERR", type(e).__name__, str(e)[:120])
