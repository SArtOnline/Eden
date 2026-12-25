# -*- coding: utf-8 -*-
"""端到端接口自测：行情页 / 回测 / 指数 / 批量扫描。"""
import json
import time

import requests

B = "http://127.0.0.1:8765"


def show(label, r):
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        print(label, "非 JSON", r.status_code, r.text[:100])
        return None
    return j


print("--- 1) 个股行情 600036 ---")
t = time.time()
j = show("kline", requests.get(B + "/api/kline", params={"code": "600036", "period": "daily"}, timeout=60))
if j and "stats" in j:
    s = j["stats"]
    print("  %s %s bars=%s %s->%s 收=%.2f 区间涨跌=%+.2f%% 年化波动=%.1f%% source=%s note=%r  %.2fs"
          % (s["name"], s["code"], s["bars"], s["start"], s["end"], s["last"], s["change"],
             s["vol"], s["source"], s.get("adjust_note", ""), time.time() - t))
    assert not s.get("adjust_note"), "有前复权源时不应出现降级提示"
else:
    print("  FAIL", str(j)[:200])

print("--- 2) 指数行情 000300 ---")
t = time.time()
j = show("kline", requests.get(B + "/api/kline", params={"code": "000300", "kind": "index", "adjust": "none",
                                                        "period": "daily"}, timeout=60))
if j and "stats" in j:
    s = j["stats"]
    print("  %s bars=%s 收=%.2f source=%s  %.2fs"
          % (s["code"], s["bars"], s["last"], s["source"], time.time() - t))

print("--- 3) 回测 600036 macd ---")
t = time.time()
j = show("bt", requests.post(B + "/api/backtest", json={
    "code": "600036", "strategy": "macd", "start": "2022-01-01",
    "cash": 200000, "adjust": "qfq", "params": {}}, timeout=120))
if j and "metrics" in j:
    m = j["metrics"]
    print("  总收益=%+.2f%% 年化=%+.2f%% 夏普=%.2f 回撤=%.2f%% 交易=%s 胜率=%s source=%s note=%r  %.2fs"
          % (m.get("total_return", 0) * 100 if abs(m.get("total_return", 0)) < 10 else m.get("total_return"),
             m.get("cagr", 0), m.get("sharpe", 0), m.get("max_dd", 0),
             m.get("trades"), m.get("win_rate"), j.get("source"), j.get("adjust_note", ""), time.time() - t))
    print("  指标键:", sorted(m.keys())[:12], "...")
else:
    print("  FAIL", str(j)[:300])

print("--- 4) 批量扫描 30 只 macd ---")
r = requests.post(B + "/api/scan", json={"source": "pool", "n": 30, "strategy": "macd",
                                         "start": "2023-01-01", "cash": 100000}, timeout=60)
j = r.json()
jid = j.get("job_id") or j.get("id")
print("  job=", jid, j.get("total"))
t = time.time()
last = None
while time.time() - t < 600:
    st = requests.get(B + "/api/scan/status", params={"id": jid}, timeout=30).json()
    if st.get("status") != last:
        print("  进度 %s/%s %s" % (st.get("done"), st.get("total"), st.get("status")))
        last = st.get("status")
    if st.get("status") != "running":
        break
    time.sleep(3)
st = requests.get(B + "/api/scan/status", params={"id": jid}, timeout=30).json()
print("  耗时 %.0fs 成功=%d 失败=%d" % (time.time() - t, len(st.get("results") or []), st.get("failed_count", 0)))
for x in (st.get("results") or [])[:5]:
    print("   ", x.get("code"), x.get("name"), "夏普=%.2f 年化=%.2f%%" % (x.get("sharpe", 0), x.get("cagr", 0)))
for f in (st.get("failed") or [])[:5]:
    print("   失败:", f.get("code"), str(f.get("error"))[:110])
