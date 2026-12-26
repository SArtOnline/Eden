# -*- coding: utf-8 -*-
"""把 app.py 里「补全部最新」的串行逐只循环，换成「批量直填 + 4 路并发单只补齐」。

只做一次文本替换，锚点是原循环的首尾两行；替换后立刻 ast.parse 校验。
"""
import ast
import os
import sys

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

NEW = '''        remain: list[str] = []   # 本次没补到的票（源不可用），留给下次续跑
        new_nodata: list[str] = []
        stopped_mid = False
        cooldown_round = 0
        stats_lock = threading.Lock()
        last_ok_at = [time.time()]

        def _bump(key: str, n: int = 1) -> None:
            with stats_lock:
                job[key] = int(job.get(key) or 0) + n

        def _apply(c: str, last: str, r: dict) -> None:
            """把单只结果计进 job（多线程安全，统计口径与旧版逐只循环一致）。"""
            mode = str(r.get("mode") or "")
            if r.get("ok") is False:
                msg = str(r.get("msg") or r.get("error") or "")
                if mode == "no-data":
                    _bump("nodata")
                    with stats_lock:
                        new_nodata.append(c)
                        if len(job["errors"]) < 40:
                            job["errors"].append(f"{c}: {msg}")
                elif "会丢历史" in msg or "漂移" in msg:
                    _bump("blocked")
                    with stats_lock:
                        if len(job["errors"]) < 40:
                            job["errors"].append(f"{c}: {msg}")
                else:
                    _bump("fail")
                    with stats_lock:
                        if c not in remain:
                            remain.append(c)
                        if len(job["errors"]) < 40:
                            job["errors"].append(f"{c}: {msg}")
                return
            last_ok_at[0] = time.time()
            new_last = str(r.get("last_date") or "")
            add = max(0, int(r.get("added") or 0))
            upd = int(r.get("updated") or 0)
            if new_last and last and new_last > last:
                _bump("advanced")
                with stats_lock:
                    job["added"] = int(job.get("added") or 0) + add
                    if len(job["samples"]) < 40:
                        job["samples"].append({"code": c, "from": last, "to": new_last,
                                               "added": add, "updated": upd,
                                               "source": r.get("source")})
            elif add or upd:
                _bump("changed")
                with stats_lock:
                    if len(job["tails"]) < 20:
                        job["tails"].append(f"{c}（{new_last or last}）")
            else:
                _bump("skipped")
            with stats_lock:
                nodata_known.pop(c, None)

        # ---------- 阶段 1：批量直填（只处理「只缺最后一根」的票） ----------
        paths = {}
        for c in todo:
            paths[c] = os.path.join(
                ds.KLINE_DIR, f"{('idx_' if kind == 'index' else '')}{c}_{adjust}.csv")
        prev = tsy._prev_trade_date(target) if target else ""
        job["stage"], job["stage_total"], job["stage_done"] = "scan", len(todo), 0
        job["note"] = f"扫 {len(todo)} 只的尾部日期（每只只读 4KB）…"
        _rf_persist(job)
        info = tsy.scan_local(paths, workers=8) if todo else {}
        bulk_codes: list[str] = []
        slow_codes: list[str] = []
        for c in todo:
            d, _close, ncol = info.get(c, ("", 0.0, 0))
            if target and d and d >= target:
                job["skipped"] += 1
                job["done"] += 1
                continue
            if c in nodata_known and (not target or not d or d >= target):
                job["skipped"] += 1
                job["done"] += 1
                continue
            if (kind == "stock" and adjust == "qfq" and target and prev
                    and d == prev and ncol == 10):
                bulk_codes.append(c)
            else:
                slow_codes.append(c)
        job["stage_total"] = len(bulk_codes) + len(slow_codes)

        if bulk_codes and not job["stopped"]:
            job["stage"] = "bulk"
            job["note"] = (f"批量直填 {len(bulk_codes)} 只"
                           "（新浪批量 100 只/次，只补最后 1 根）…")
            _rf_persist(job)

            def _bp(n: int) -> None:
                with stats_lock:
                    job["stage_done"] = int(job.get("stage_done") or 0) + n

            br = tsy.fill_bulk(bulk_codes, paths, target, prev, progress=_bp,
                               stop=lambda: job["stopped"], workers=2)
            with stats_lock:
                job["advanced"] += br["filled"]
                job["added"] += br["filled"]
                job["done"] += br["filled"]
                job["bulk"] = {"cand": len(bulk_codes), "filled": br["filled"],
                               "seconds": br["seconds"], "batches": br["batches"]}
                for c in bulk_codes:
                    if len(job["samples"]) < 40 and c not in br["fallback"]:
                        job["samples"].append({"code": c, "from": prev, "to": target,
                                               "added": 1, "updated": 0,
                                               "source": "sina-bulk"})
                if br["errors"] and len(job["errors"]) < 40:
                    job["errors"].extend(br["errors"][:3])
            slow_codes = br["fallback"] + slow_codes
            _rf_persist(job)

        # ---------- 阶段 2：单只补齐（并发，逐只走 refresh_tail） ----------
        WORKERS = 4
        job["stage"] = "slow"
        job["stage_total"] = len(slow_codes)
        job["stage_done"] = 0
        job["workers"] = WORKERS
        if slow_codes:
            job["note"] = f"单只补齐 {len(slow_codes)} 只（{WORKERS} 路并发，每只最多重试 3 次）…"
        _rf_persist(job)

        q: "queue.Queue[str]" = queue.Queue()
        for c in slow_codes:
            q.put(c)

        def _worker() -> None:
            while not job["stopped"]:
                try:
                    c = q.get_nowait()
                except queue.Empty:
                    return
                if time.time() - last_ok_at[0] > 480 and job["done"] < job["total"]:
                    job["state"] = "paused"
                    job["stopped"] = True
                    job["note"] = ("连续 8 分钟一只都没补到（数据源多半在限流），已暂停；"
                                   f"还剩 {q.qsize()} 只没补，已记盘，稍后再点「补全部最新」会先补它们")
                    return
                job["current"] = c
                path = paths[c]
                last = _tail_date(path)
                job["current_last"] = last
                res = None
                mode = ""
                for attempt in range(3):
                    if job["stopped"]:
                        break
                    try:
                        res = ds.refresh_tail(c, adjust=adjust, kind=kind)
                    except Exception as e:  # noqa: BLE001
                        res = {"ok": False, "code": c, "msg": str(e)[:160]}
                    mode = str(res.get("mode") or "")
                    if res.get("ok") is not False or mode in ("no-data", "full-refused", "drift"):
                        break
                    time.sleep(1.5 * (2 ** attempt) + random.random())
                _apply(c, last, res or {"ok": False, "msg": "未执行"})
                with stats_lock:
                    job["stage_done"] = int(job.get("stage_done") or 0) + 1
                    job["done"] = int(job.get("done") or 0) + 1
                    n_done = job["done"]
                if n_done % 20 == 0:
                    _rf_persist(job)
                if (res is not None and res.get("ok") is False
                        and mode not in ("no-data", "full-refused", "drift")):
                    try:
                        stt = ds.sources_status() or {}
                    except Exception:  # noqa: BLE001
                        stt = {}
                    if not any((stt.get(k) or {}).get("available", True)
                               for k in ("em", "tx", "ths")):
                        job["note"] = "三个源都在冷却，等 20s 再继续（已补到的不会重跑）"
                        time.sleep(20)
                time.sleep(0.08 + random.random() * 0.12)

        if slow_codes and not job["stopped"]:
            works = [threading.Thread(target=_worker, daemon=True)
                     for _ in range(min(WORKERS, len(slow_codes)))]
            for t in works:
                t.start()
            for t in works:
                t.join()
        # 没轮到的票（停止/暂停）也要进续跑队列
        while True:
            try:
                c2 = q.get_nowait()
            except queue.Empty:
                break
            if c2 not in remain:
                remain.append(c2)'''

A = "        gap = 0.6            # 每只之间的间隔，失败会拉大、成功慢慢收回"
B = "            time.sleep(gap * (0.85 + random.random() * 0.4))"

src = open(APP, encoding="utf-8", newline="").read()
nl = "\r\n" if "\r\n" in src else "\n"

if "import queue" not in src:
    src = src.replace("import os" + nl, "import os" + nl + "import queue" + nl, 1)
if "from ashare import tailsync" not in src:
    src = src.replace("from ashare import strategies as st" + nl,
                      "from ashare import strategies as st" + nl
                      + "from ashare import tailsync as tsy" + nl, 1)

i = src.find(A)
j = src.find(B, i if i >= 0 else 0)
if i < 0 or j < 0:
    print("ANCHOR-NOT-FOUND", i, j)
    sys.exit(1)
j += len(B)

new = NEW.replace("\n", nl)
out = src[:i] + new + src[j:]
ast.parse(out)
open(APP, "w", encoding="utf-8", newline="").write(out)
print("PATCHED ok, nl=%r, removed=%d chars, added=%d chars" % (nl, j - i, len(new)))
