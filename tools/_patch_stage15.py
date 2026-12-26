# -*- coding: utf-8 -*-
"""在「补全部最新」里插入阶段 1.5：新浪日线补多根。

位置：阶段 1（批量直填）之后、阶段 2（单只补齐）之前。
只有 qfq + stock 走这条路；失败/对不上基准的票原地落回 slow_codes，交给阶段 2。
"""
import ast
import io

P = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\app.py"

ANCHOR = '''            slow_codes = br["fallback"] + slow_codes
            _rf_persist(job)

        # ---------- 阶段 2：单只补齐（并发 + 全局节流，逐只走 refresh_tail） ----------'''

NEW = '''            slow_codes = br["fallback"] + slow_codes
            _rf_persist(job)

        # ---------- 阶段 1.5：新浪日线补多根（东财/腾讯被限流时的主力通道） ----------
        # 批量快照只能给最后一根；本地普遍缺 2 根（12-24、12-25）。新浪 KLineData
        # 一次回 25 根不复权日线，0.2s/只，且在 em/tx 冷却期间照样可用。
        # 校验：本地末根必须能在新浪序列里找到同日，且 |本地收盘/新浪同日收盘-1|<=0.15%，
        # 说明这段没除权，后面几根才能直接追加；否则退回阶段 2 用源原生复权重抓。
        if slow_codes and kind == "stock" and adjust == "qfq" and not job["stopped"]:
            job["stage"] = "sinak"
            job["stage_total"] = len(slow_codes)
            job["stage_done"] = 0
            job["note"] = (f"新浪日线补多根 {len(slow_codes)} 只"
                           "（每只回最近 25 根不复权日线，校验基准后追加）…")
            _rf_persist(job)
            sub = {c: paths[c] for c in slow_codes if c in paths}
            done_pair = {}

            def _sp(code: str, wrote: int) -> None:
                with stats_lock:
                    job["stage_done"] = int(job.get("stage_done") or 0) + 1
                    job["current"] = code
                    if wrote:
                        job["advanced"] += 1
                        job["added"] += wrote
                        job["done"] += 1
                        done_pair[code] = wrote
                        if len(job["samples"]) < 40:
                            job["samples"].append({"code": code, "from": "",
                                                   "to": job.get("target") or "",
                                                   "added": wrote, "updated": 0,
                                                   "source": "sina-kl"})
                    if int(job["stage_done"]) % 40 == 0:
                        job["rate"] = round(float(job["stage_done"]) /
                                            max(0.5, time.time() - kt0[0]), 1)
                        _rf_persist(job)

            kt0 = [time.time()]
            kr = tsy.fill_sina_k(sub, n=25, workers=5, progress=_sp,
                                 stop=lambda: job["stopped"])
            ok_codes = (set(sub) - {x["code"] for x in kr["fallback"]}
                        - {x["code"] for x in kr["errors"]})
            slow_codes = [c for c in slow_codes if c not in ok_codes]
            with stats_lock:
                job["done"] += int(kr["skipped"])
                job["skipped"] += int(kr["skipped"])
                job["sinak"] = {"cand": len(sub), "filled": kr["filled"],
                                "rows": kr["rows"], "skipped": kr["skipped"],
                                "left": len(slow_codes),
                                "seconds": kr["seconds"]}
                if kr["fallback"] and len(job["errors"]) < 40:
                    job["errors"].extend(
                        [f"{x['code']}: {x['msg']}" for x in kr["fallback"][:3]])
            _rf_persist(job)

        # ---------- 阶段 2：单只补齐（并发 + 全局节流，逐只走 refresh_tail） ----------'''

s = io.open(P, encoding="utf-8").read()
assert "阶段 1.5" not in s, "已打过补丁"
assert ANCHOR in s, "锚点不匹配"
s = s.replace(ANCHOR, NEW, 1)
ast.parse(s)
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("app stage1.5 inserted ok")
