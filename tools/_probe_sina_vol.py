import json, urllib.request
H = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
       "?symbol=sz002235&scale=240&ma=no&datalen=5")
raw = urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=8).read().decode()
arr = json.loads(raw.strip().lstrip("(").rstrip(")"))
print(json.dumps(arr[-2:], ensure_ascii=False))
print("对照：12-25 真实 成交量 87358885 股 = 873588.85 手, 成交额 611299798.75")
