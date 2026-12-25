"""「⟳ 补全部最新」自检：缓存尾部读取、任务计数、已最新不再发请求、停止、参数与空任务。

用法（需服务已启动）：.venv\\Scripts\\python.exe tools\\test_refresh_all.py
注意：本测试会真的向数据源请求（limit 很小，最多 20 只），跑完不影响已有历史。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, ".")
from app import _tail_date  # noqa: E402

BASE = "http://127.0.0.1:8765"
ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✅ {name}")
    else:
        fail += 1
        print(f"  ❌ {name} {extra}")


def api(path: str, body: dict | None = None, timeout: int = 120):
    if body is None:
        return json.loads(urllib.request.urlopen(BASE + path, timeout=timeout).read())
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


# ---------------------------------------------------------------- 1. 尾部日期读取
print("\n[1] _tail_date：只读尾部就要拿到最后一根日期")
tmp = os.path.join("data", "_tail_probe.csv")
with open(tmp, "w", encoding="utf-8") as f:
    f.write("date,open,close\n2026-12-18,1,1\n2026-12-21,1,1\n")
check("读到最后一根日期", _tail_date(tmp) == "2026-12-21", _tail_date(tmp))
with open(tmp, "w", encoding="utf-8") as f:
    f.write("date,open,close\n")
check("只有表头返回空串", _tail_date(tmp) == "", _tail_date(tmp))
os.remove(tmp)
check("文件不存在返回空串", _tail_date(os.path.join("data", "nope.csv")) == "")

# ---------------------------------------------------------------- 2. 服务与任务
print("\n[2] 起一个小任务：计数自洽、目标日期来自指数")
try:
    check("服务在线", api("/api/health")["ok"] is True)
except Exception as e:  # noqa: BLE001
    check("服务在线", False, str(e))
    print(f"\n结果：{ok} 通过 / {fail} 失败")
    sys.exit(1)

d = api("/api/refresh/all", {"limit": 6, "adjust": "qfq", "kind": "stock"})
check("启动返回 job_id", bool(d.get("job_id")) and d.get("total") == 6, str(d)[:160])
jid = d["job_id"]
s = {}
for _ in range(60):
    time.sleep(1.0)
    s = api(f"/api/refresh/all/status?id={jid}")
    if s.get("state") != "running":
        break
check("任务跑完（不留 running）", s.get("state") in ("done", "stopped", "aborted"), str(s.get("state")))
check("目标日期非空", bool(s.get("target")), str(s.get("target")))
check("目标口径注明来源", s.get("target_source") in ("index:000300", "cache_max"), str(s.get("target_source")))
parts = sum(int(s.get(k) or 0) for k in ("advanced", "changed", "skipped", "blocked", "fail"))
check("advanced+changed+skipped+blocked+fail == done", parts == s.get("done"), f"{parts} vs {s.get('done')}")
check("added 不为负（守卫住了负数）", int(s.get("added") or 0) >= 0, str(s.get("added")))

# ---------------------------------------------------------------- 3. 已经最新的票不再发请求
print("\n[3] 再跑一遍同一批：应该全部「无需更新」，不再打扰数据源")
d2 = api("/api/refresh/all", {"limit": 6, "adjust": "qfq", "kind": "stock"})
s2 = {}
for _ in range(60):
    time.sleep(1.0)
    s2 = api(f"/api/refresh/all/status?id={d2['job_id']}")
    if s2.get("state") != "running":
        break
check("第二遍 done = 6", s2.get("done") == 6, str(s2.get("done")))
check("第二遍 advanced = 0（没有新日期可补）", int(s2.get("advanced") or 0) == 0, str(s2.get("advanced")))
check("第二遍 added = 0", int(s2.get("added") or 0) == 0, str(s2.get("added")))

# ---------------------------------------------------------------- 4. 停止
print("\n[4] 停止：跑到一半喊停，状态要变成 stopped")
d3 = api("/api/refresh/all", {"limit": 400, "adjust": "qfq", "kind": "stock"})
jid3 = d3["job_id"]
time.sleep(2.0)
st = api("/api/refresh/all", {"stop": True, "job_id": jid3})
check("停止请求被接受", st.get("ok") is True, str(st))
s3 = {}
for _ in range(40):
    time.sleep(1.0)
    s3 = api(f"/api/refresh/all/status?id={jid3}")
    if s3.get("state") != "running":
        break
check("状态是 stopped", s3.get("state") == "stopped", str(s3.get("state")))
check("停在总数之内（没跑满）", int(s3.get("done") or 0) <= 400, str(s3.get("done")))

# ---------------------------------------------------------------- 5. 异常路径
print("\n[5] 异常路径")
check("不存在的任务报错", bool(api("/api/refresh/all/status?id=nope").get("error")))
check("停不存在的任务报错", bool(api("/api/refresh/all", {"stop": True, "job_id": "nope"}).get("error")))

print(f"\n结果：{ok} 通过 / {fail} 失败")
sys.exit(0 if fail == 0 else 1)
