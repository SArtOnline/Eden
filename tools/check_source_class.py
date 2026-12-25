# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.getcwd())
from ashare import datasource as ds
import requests

cases = [
    ("腾讯 501", ds.SourceError("请求失败: web.ifzq.gtimg.cn -> 501 Server Error: Not Implemented")),
    ("ths 502", requests.HTTPError("502 Server Error: Bad Gateway for url: https://d.10jqka.com.cn/x")),
    ("ths 403", requests.HTTPError("403 Client Error: Forbidden for url: https://d.10jqka.com.cn/x")),
    ("个股无数据", ds.NoDataError("同花顺无数据 688191: None")),
    ("东财无数据", ds.NoDataError("东财无数据 688191")),
    ("不支持", ValueError("同花顺源不支持北交所")),
    ("连接被断", requests.exceptions.ConnectionError("RemoteDisconnected('Remote end closed connection')")),
    ("超时", requests.exceptions.ReadTimeout("Read timed out.")),
]
for name, e in cases:
    print(f"{name:12s} -> source_level={ds.is_source_error(e)}")

b = ds.Breaker("测试", threshold=2, cooldown=5.0)
b.trip("个股无数据", src=False); b.trip("个股无数据", src=False); b.trip("个股无数据", src=False)
print("个股级 3 次失败后 available =", b.available(), "fails =", b.fails, "trips =", b.trips)
b.trip("502"); b.trip("502")
print("源级 2 次后 available =", b.available(), "trips =", b.trips)
import time; time.sleep(5.2)
print("冷却到期后 available =", b.available(), "fails 已重置 =", b.fails)
