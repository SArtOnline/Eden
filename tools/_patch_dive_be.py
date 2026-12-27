"""一次性补丁：给 app.py 加「连跌后反弹」的 worker / 接口（跑完可删）。"""
import ast
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

with io.open(P, "r", encoding="utf-8", newline="") as f:
    src = f.read()

NL = "\r\n" if "\r\n" in src else "\n"


def block(lines):
    return NL.join(lines) + NL


# 1) import
old = "from ashare import luck as lk"
assert src.count(old) == 1, "import 锚点不唯一"
src = src.replace(old, block(["from ashare import luck as lk", "from ashare import dive as dv"])[:-len(NL)])

# 2) jobs dict
old = "LUCK_JOBS: dict[str, dict] = {}"
assert src.count(old) == 1, "LUCK_JOBS 锚点不唯一"
src = src.replace(old, block(["LUCK_JOBS: dict[str, dict] = {}", "DIVE_JOBS: dict[str, dict] = {}"])[:-len(NL)])

NEW = [
    '# ------------------------------------------------------------------ 连跌后反弹（x 连跌 → 后 y 天）',
    'def _dive_worker(job_id: str, items: list[dict], x: int, y: int, min_hits: int,',
    '                 start: str, end: str, adjust: str) -> None:',
    '    """全池逐只找「连续 x 天下跌」，统计紧接 y 天的涨跌幅。',
    '',
    '    只读本地缓存 date/close 两列，不联网；本地没缓存的票记失败、不去补。',
    '    顺带汇总全池所有信号的收益分布（基准），用来判断单只票是不是真的比平均强。',
    '    """',
    '    import numpy as np',
    '',
    '    job = DIVE_JOBS[job_id]',
    '    rows: list[dict] = []',
    '    lock = threading.Lock()',
    '    done = [0]',
    '    all_holds: list[float] = []',
    '',
    '    from concurrent.futures import ThreadPoolExecutor',
    '',
    '    def work(item):',
    '        code, name = item["code"], item.get("name", "")',
    '        try:',
    '            path = os.path.join(ds.KLINE_DIR, f"{code}_{adjust}.csv")',
    '            if not os.path.exists(path):',
    '                return {"code": code, "name": name, "ok": False,',
    '                        "msg": "本地没有这只票的缓存，先去行情页补一次数据"}',
    '            df = dv.read_close(path)',
    '            if df is None:',
    '                return {"code": code, "name": name, "ok": False, "msg": "本地缓存读不出来"}',
    '            r = dv.analyze(df, x, y, start or None, end or None)',
    '            r.update({"code": code, "name": name})',
    '            return r',
    '        except Exception as e:  # noqa: BLE001',
    '            return {"code": code, "name": name, "ok": False, "msg": str(e)[:120]}',
    '        finally:',
    '            with lock:',
    '                done[0] += 1',
    '                job["done"] = done[0]',
    '',
    '    with ThreadPoolExecutor(max_workers=8) as ex:',
    '        for r in ex.map(work, items):',
    '            h = r.pop("_holds", None)',
    '            if h:',
    '                all_holds.extend(h)',
    '            rows.append(r)',
    '',
    '    ok = [r for r in rows if r.get("ok")]',
    '    job["results"] = dv.rank(ok, job.get("sort") or "median", min_hits)',
    '    job["failed"] = [r for r in rows if not r.get("ok")]',
    '    job["ok_count"] = len(ok)',
    '    job["sig_total"] = sum(r.get("n", 0) for r in ok)',
    '    if all_holds:',
    '        arr = np.asarray(all_holds, dtype="float64")',
    '        job["base_median"] = round(float(np.median(arr)), 2)',
    '        job["base_avg"] = round(float(arr.mean()), 2)',
    '        job["base_win"] = round(float((arr > 0).mean() * 100.0), 2)',
    '    else:',
    '        job["base_median"] = job["base_avg"] = job["base_win"] = None',
    '    job["status"] = "done"',
    '    job["finished"] = now_str()',
    '',
    '',
    '@app.route("/api/dive", methods=["POST"])',
    'def api_dive():',
    '    """连跌后反弹：扫全池找「连续 x 天下跌」的信号，统计紧接 y 天的涨跌幅。',
    '',
    '    参数：x（连跌天数，默认 3）、y（持有天数，默认 3）、min_hits（信号次数下限，默认 20）、',
    '          sort（median/avg/win/best/worst/n/drop）、start / end（只看信号日，可留空=全历史）、',
    '          source / n / board / codes（股票池，默认扫本地缓存全池）、adjust（默认 qfq）。',
    '    """',
    '    p = request.get_json(silent=True) or {}',
    '    try:',
    '        x = max(1, min(int(float(p.get("x", 3) or 3)), 20))',
    '        y = max(1, min(int(float(p.get("y", 3) or 3)), 60))',
    '    except (TypeError, ValueError):',
    '        return jsonify({"error": "x / y 只能是整数天数"}), 200',
    '    try:',
    '        min_hits = max(1, min(int(float(p.get("min_hits", 20) or 20)), 1000))',
    '    except (TypeError, ValueError):',
    '        min_hits = 20',
    '    start = str(p.get("start") or "").strip()',
    '    end = str(p.get("end") or "").strip()',
    '',
    '    try:',
    '        src = str(p.get("source") or "")',
    '        if src in ("watchlist", "manual") or src.startswith("pool:"):',
    '            items = _pick_items(p)',
    '        else:',
    '            items = _local_kline_pool(p.get("adjust", "qfq"))',
    '        if not items:',
    '            return jsonify({"error": "本地一只票的缓存都没有，先去行情页补一次数据"}), 200',
    '        job_id = uuid.uuid4().hex[:12]',
    '        DIVE_JOBS[job_id] = {',
    '            "id": job_id, "status": "running", "done": 0, "total": len(items),',
    '            "started": now_str(), "results": [], "failed": [],',
    '            "ok_count": 0, "sig_total": 0,',
    '            "base_median": None, "base_avg": None, "base_win": None,',
    '            "x": x, "y": y, "min_hits": min_hits,',
    '            "start_date": start, "end_date": end,',
    '            "sort": str(p.get("sort") or "median"),',
    '            "adjust": p.get("adjust", "qfq"),',
    '        }',
    '        t = threading.Thread(target=_dive_worker, daemon=True, args=(',
    '            job_id, items, x, y, min_hits, start, end, p.get("adjust", "qfq")))',
    '        t.start()',
    '        return jsonify({"job_id": job_id, "total": len(items), "x": x, "y": y,',
    '                        "start": start, "end": end})',
    '    except Exception as e:  # noqa: BLE001',
    '        traceback.print_exc()',
    '        return jsonify({"error": f"统计启动失败：{e}"}), 200',
    '',
    '',
    '@app.route("/api/dive/status")',
    'def api_dive_status():',
    '    job_id = request.args.get("id", "")',
    '    job = DIVE_JOBS.get(job_id)',
    '    if not job:',
    '        return jsonify({"error": "任务不存在"}), 200',
    '    out = {k: job[k] for k in ("id", "status", "done", "total", "started", "x", "y",',
    '                               "min_hits", "sort", "start_date", "end_date",',
    '                               "ok_count", "sig_total", "base_median", "base_avg", "base_win")}',
    '    if job["status"] == "done":',
    '        out["results"] = job["results"]',
    '        out["failed_count"] = len(job["failed"])',
    '        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),',
    '                          "error": f.get("msg", "")} for f in job["failed"][:30]]',
    '        out["finished"] = job.get("finished")',
    '    return jsonify(_with_industry(out))',
    '',
    '',
]

anchor = '@app.route("/api/legs/status")'
assert src.count(anchor) == 1, "legs/status 锚点不唯一"
src = src.replace(anchor, block(NEW) + anchor)

ast.parse(src)
with io.open(P, "w", encoding="utf-8", newline="") as f:
    f.write(src)
print("app.py dive patch ok")
