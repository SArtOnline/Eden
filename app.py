# -*- coding: utf-8 -*-
"""A股量化终端 —— Flask 服务端。"""
from __future__ import annotations

from collections import Counter

import itertools
import json
import os
import queue
import random
import re
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from flask import Flask, jsonify, request, send_from_directory

from ashare import alerts as al
from ashare import chain
from ashare import chainmap as cm
from ashare import datasource as ds
from ashare import engine as eng
from ashare import extremes as ext
from ashare import foreign_holidays as fh
from ashare import holiday_hits as hh
from ashare import holiday_sens as hs
from ashare import holiday_trade as ht
from ashare import holidays as hl
from ashare import indicators as ind
from ashare import legs as lg
from ashare import losses as ls
from ashare import luck as lk
from ashare import dive as dv
from ashare import probe as pb
from ashare import moneyflow as mf
from ashare import nearhigh as nh
from ashare import relations as rel
from ashare import scalein as si
from ashare import seasonal as sea
from ashare import sector as sec
from ashare import strategies as st
from ashare import tailsync as tsy
from ashare import streaks as stk
from ashare import swingprofit as sp
from ashare import volatility as vol

BASE = os.path.dirname(os.path.abspath(__file__))
WATCH_FILE = os.path.join(BASE, "data", "watchlist.json")
POOLS_FILE = os.path.join(BASE, "data", "scan_pools.json")
ALERT_FILE = os.path.join(BASE, "data", "alerts.json")
PROFILE_FILE = os.path.join(BASE, "data", "alert_profile.json")
SCAN_JOBS: dict[str, dict] = {}
SWING_JOBS: dict[str, dict] = {}
EXTREME_JOBS: dict[str, dict] = {}
STREAK_JOBS: dict[str, dict] = {}
VOL_JOBS: dict[str, dict] = {}
PROFIT_JOBS: dict[str, dict] = {}
LOSS_JOBS: dict[str, dict] = {}
HOLIDAY_JOBS: dict[str, dict] = {}
FOREIGN_JOBS: dict[str, dict] = {}
HIT_JOBS: dict[str, dict] = {}
SENS_JOBS: dict[str, dict] = {}
NEAR_JOBS: dict[str, dict] = {}
LEGS_JOBS: dict[str, dict] = {}
LUCK_JOBS: dict[str, dict] = {}
DIVE_JOBS: dict[str, dict] = {}
SECTOR_JOBS: dict[str, dict] = {}
JOB_LOCK = threading.Lock()

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.ensure_ascii = False
app.config["JSON_SORT_KEYS"] = False


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def default_start(days: int = 1500) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")


def load_watch() -> list[dict]:
    if os.path.exists(WATCH_FILE):
        try:
            with open(WATCH_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return []
    return []


def save_watch(rows: list[dict]) -> None:
    with open(WATCH_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ 命名股票池
# 用于「排除某一轮榜单后，剩下的股票」这类场景：把剩余清单落盘，任何模式都能选它当股票池。
def load_pools() -> dict:
    if os.path.exists(POOLS_FILE):
        try:
            with open(POOLS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return {}
    return {}


def save_pools(pools: dict) -> None:
    os.makedirs(os.path.dirname(POOLS_FILE), exist_ok=True)
    with open(POOLS_FILE, "w", encoding="utf-8") as f:
        json.dump(pools, f, ensure_ascii=False, indent=1)


def get_pool(key: str) -> list[dict]:
    p = load_pools().get(key) or {}
    return [{"code": x["code"], "name": x.get("name", "")} for x in p.get("items", [])]


def bench_daily(start: str, end: str) -> pd.DataFrame:
    try:
        return ds.get_kline("000300", start, end, adjust="none", kind="index")
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


_NAME_CACHE: dict[str, str] = {}
_NAME_PREFIX = ("XD", "XR", "DR", "N", "C")


def clean_name(name: str) -> str:
    """去掉除权除息 / 新股标记前缀与内部空格，例如 XD贵州茅 -> 贵州茅，五 粮 液 -> 五粮液"""
    s = (name or "").strip().replace(" ", "").replace("\u3000", "")
    for _ in range(2):
        if len(s) > 2 and s[:2] in _NAME_PREFIX:
            s = s[2:]
    return s


def name_of(code: str) -> str:
    """优先取实时快照里的名称"""
    if code in _NAME_CACHE:
        return _NAME_CACHE[code]
    try:
        for s in ds.search_stocks(code, 5)["items"]:
            if s["code"] == code:
                _NAME_CACHE[code] = s["name"]
                return s["name"]
    except Exception:  # noqa: BLE001
        pass
    return ""


def resolve_name(df: pd.DataFrame, code: str) -> str:
    """名称取多来源里最长的一个：东财快照/同花顺名称都可能是截断的（XD贵州茅）"""
    cands = []
    nm = name_of(code)
    if nm:
        cands.append(clean_name(nm))
    try:
        tn = ds.name_cache_get(code)
        if tn:
            cands.append(clean_name(tn))
    except Exception:  # noqa: BLE001
        pass
    if "name" in df.columns and len(df):
        v = df["name"].iloc[0]
        if v is not None and not (isinstance(v, float) and pd.isna(v)):
            s = str(v).strip()
            if s.lower() not in ("nan", "none", "null", ""):
                cands.append(clean_name(s))
    cands = [c for c in cands if c]
    if not cands:
        return code
    cands.sort(key=len)
    return cands[-1]


def market_calendar(start: str, end: str) -> list[str]:
    """A 股交易日历：一律取沪深300，个股停牌不会伪造节假日缺口。取不到返回空列表。"""
    try:
        idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
        if idx is not None and len(idx) > 20:
            return [str(x) for x in idx["date"].tolist()]
    except Exception:  # noqa: BLE001
        pass
    return []


def build_costs(payload: dict) -> eng.Costs:    return eng.Costs(
        commission=float(payload.get("commission", 0.00025)),
        min_commission=float(payload.get("min_commission", 5)),
        stamp=float(payload.get("stamp", 0.0005)),
        transfer=float(payload.get("transfer", 0.00001)),
        slippage=float(payload.get("slippage", 0.001)),
    )


def build_risk(payload: dict, strategy: str = "", params: dict | None = None) -> eng.Risk:
    risk = eng.Risk(
        stop_loss=float(payload.get("stop_loss", 0) or 0),
        take_profit=float(payload.get("take_profit", 0) or 0),
        trail=float(payload.get("trail", 0) or 0),
        max_hold=int(payload.get("max_hold", 0) or 0),
        position_pct=float(payload.get("position_pct", 1) or 1),
        respect_limit=bool(payload.get("respect_limit", True)),
    )
    # 策略自带的出场规则（如限价买入策略里的"止盈 5%"）：界面显式填写优先
    for k, v in st.risk_hints(strategy, params).items():
        if not getattr(risk, k, 0):
            setattr(risk, k, v)
    return risk


def run_strategy(df, strategy: str, params: dict, *, cash: float, costs: eng.Costs,
                 risk: eng.Risk, code: str, name: str,
                 light: bool = False, fixed: bool = False):
    """按策略所属执行器分发：多数策略是「目标仓位序列」，分批加减仓走 scalein 专用引擎。"""
    if st.engine_of(strategy) == "scalein":
        return si.run(df, params, cash=cash, costs=costs, code=code, name=name,
                      light=light, stop_loss=risk.stop_loss, trail=risk.trail,
                      respect_limit=risk.respect_limit)
    pos = st.build_signals(df, strategy, params)
    return eng.run_backtest(df, pos, cash=cash, costs=costs, risk=risk,
                            code=code, name=name, light=light, fixed_capital=fixed)


# ------------------------------------------------------------------ 页面
@app.route("/")
def index():
    return send_from_directory(os.path.join(BASE, "static"), "index.html")


@app.route("/favicon.ico")
def favicon():
    return ("", 204)


# ------------------------------------------------------------------ 元数据
@app.route("/api/strategies")
def api_strategies():
    return jsonify({"strategies": st.meta(),
                    "defaults": {"cash": 200000, "commission": 0.00025,
                                 "stamp": 0.0005, "slippage": 0.001,
                                 "min_commission": 5}})


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "")
    try:
        r = ds.search_stocks(q, int(request.args.get("limit", 15)))
        items = r.get("items") or []
        for it in items:
            it["name"] = clean_name(it["name"])
        # note / universe 用来在界面上说明「结果来自本地库」，不是静默降级
        return jsonify(_with_industry({"items": items,
                                       "universe": r.get("universe") or 0,
                                       "note": r.get("note") or ""}))
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": str(e), "items": [], "universe": 0, "note": ""}), 200


@app.route("/api/pool")
def api_pool():
    n = int(request.args.get("n", 50))
    board = request.args.get("board", "all")
    try:
        rows = ds.market_pool(n=n, board=board)
        return jsonify({"total": len(rows),
                        "items": [{"code": r["code"], "name": clean_name(r["name"]),
                                   "price": r["price"], "pct": r["pct"],
                                   "mktcap": r["mktcap"], "pe": r["pe"],
                                   "pb": r["pb"], "industry": r["industry"]} for r in rows]})
    except Exception as e:  # noqa: BLE001
        # 选股池要按市值排序，只能吃在线快照；它挂了就明说，别给排序错乱的假结果
        return jsonify({"total": 0, "items": [],
                        "error": "在线快照（东财 clist）当前不可用：%s。选股池依赖它按市值排序；"
                                 "本地搜索、行情、回测、补最新不受影响。" % str(e)[:120]}), 200


@app.route("/api/quote")
def api_quote():
    codes = [c.strip() for c in request.args.get("codes", "").split(",") if c.strip()]
    if not codes:
        return jsonify({"items": [], "realtime": 0})
    try:
        snap = {s["code"]: s for s in ds.get_snapshot()}
    except Exception:  # noqa: BLE001
        snap = {}
    # 先试实时（新浪），失败就用本地快照兜底，保证表格永远有数
    try:
        rt = ds.realtime_quotes(codes)
    except Exception:  # noqa: BLE001
        rt = {}
    items = []
    for c in codes:
        base = dict(snap.get(c) or {"code": c, "name": ""})
        if c in rt:
            base.update({k: v for k, v in rt[c].items() if v is not None})
            base["source"] = "sina_rt"
        base["name"] = clean_name(base.get("name") or "") or (base.get("name") or "")
        items.append(base)
    return jsonify(_with_industry({"items": items, "realtime": len(rt)}))


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    """一键补最新：强制访问数据源，把缓存补到最新交易日（盘中会覆盖当天那根）。"""
    p = request.get_json(silent=True) or {}
    raw = str(p.get("codes") or p.get("code") or "")
    codes = [c.strip() for c in raw.replace("，", ",").split(",") if c.strip()]
    adjust_ = p.get("adjust", "qfq")
    kind = p.get("kind", "stock")
    if not codes:
        return jsonify({"error": "缺少代码", "items": [], "failed": []}), 200
    if len(codes) > 30:
        return jsonify({"error": "一次最多补 30 只，请分批", "items": [], "failed": []}), 200

    from concurrent.futures import ThreadPoolExecutor

    def work(c: str) -> dict:
        try:
            return ds.refresh_tail(c, adjust=adjust_, kind=kind)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "code": c, "error": str(e)}

    items, failed = [], []
    with ThreadPoolExecutor(max_workers=1 if len(codes) == 1 else 3) as ex:
        for r in ex.map(work, codes):
            (items if r.get("ok") else failed).append(r)

    # 顺手把实时价带回来，界面可以直接显示"最新价 vs 收盘价"
    try:
        rt = ds.realtime_quotes([r["code"] for r in items], kind=kind)
    except Exception:  # noqa: BLE001
        rt = {}
    for r in items:
        q = rt.get(r["code"])
        if q:
            r["rt_price"] = q["price"]
            r["rt_pct"] = q["pct"]
            r["rt_time"] = f"{q['date']} {q['time']}"
            r["rt_stale"] = q["date"] < r["last_date"]
    return jsonify({"items": items, "failed": failed, "checked": len(codes),
                    "ts": now_str()})


@app.route("/api/backfill", methods=["POST"])
def api_backfill():
    """补历史：把本地缓存**往前**补到数据源能给的最深处（默认目标 2015-01-01）。

    body: {codes|code, scope: watch|all, want_start, adjust, kind, limit}
    - 给 codes（≤30 只）或 scope=watch（自选）：同步返回明细
    - scope=all：起后台任务，返回 job_id，用 /api/backfill/status 看进度
    """
    p = request.get_json(silent=True) or {}
    raw = str(p.get("codes") or p.get("code") or "")
    codes = [c.strip() for c in raw.replace("，", ",").split(",") if c.strip()]
    scope = str(p.get("scope") or "").strip().lower()
    adjust_ = p.get("adjust", "qfq")
    kind = p.get("kind", "stock")
    want_start = str(p.get("want_start") or "2015-01-01")

    if not codes and scope == "watch":
        codes = [str(r.get("code")) for r in load_watch() if r.get("code")]
    if not codes and scope != "all":
        return jsonify({"error": "缺少代码，或给 scope=watch/all", "items": [], "failed": []}), 200

    if scope == "all" or len(codes) > 30:
        if scope != "all":
            return jsonify({"error": "一次最多补 30 只；要全量请传 scope=all", "items": [], "failed": []}), 200
        job = _start_backfill_job(adjust=adjust_, kind=kind, want_start=want_start,
                                 limit=int(p.get("limit") or 0))
        return jsonify(job), 200

    items, failed = [], []
    for c in codes:
        try:
            items.append(ds.backfill_head(c, want_start=want_start, adjust=adjust_, kind=kind))
        except Exception as e:  # noqa: BLE001
            failed.append({"ok": False, "code": c, "error": str(e)[:120]})
    firsts = [i["first_date"] for i in items if i.get("first_date")]
    return jsonify({
        "items": items, "failed": failed, "checked": len(codes),
        "added": int(sum(i.get("added") or 0 for i in items)),
        "earliest": min(firsts) if firsts else "",
        "ts": now_str(),
    })


BACKFILL_JOBS: dict[str, dict] = {}
_BF_LOCK = threading.Lock()


def _kline_cache_codes(adjust: str, kind: str) -> list[str]:
    prefix = "idx_" if kind == "index" else ""
    suffix = f"_{adjust}.csv"
    out = []
    try:
        for fn in os.listdir(ds.KLINE_DIR):
            if not fn.endswith(suffix):
                continue
            code = fn[: -len(suffix)]
            if prefix and not code.startswith(prefix):
                continue
            code = code.replace(prefix, "") if prefix else code
            if code.isdigit() and len(code) == 6:
                out.append(code)
    except Exception:  # noqa: BLE001
        pass
    return sorted(set(out))


def _start_backfill_job(adjust: str, kind: str, want_start: str, limit: int = 0) -> dict:
    codes = _kline_cache_codes(adjust, kind)
    if limit > 0:
        codes = codes[:limit]
    job_id = uuid.uuid4().hex[:12]
    job = {"job_id": job_id, "state": "running", "total": len(codes), "done": 0,
           "added": 0, "ok": 0, "skipped": 0, "fail": 0, "earliest": "",
           "current": "", "started_at": now_str(), "finished_at": "",
           "adjust": adjust, "kind": kind, "want_start": want_start,
           "samples": [], "errors": []}
    with _BF_LOCK:
        BACKFILL_JOBS[job_id] = job
        # 只保留最近 5 个任务，避免内存里堆一堆
        if len(BACKFILL_JOBS) > 5:
            for k in list(BACKFILL_JOBS)[: len(BACKFILL_JOBS) - 5]:
                BACKFILL_JOBS.pop(k, None)

    def run() -> None:
        for c in codes:
            job["current"] = c
            try:
                r = ds.backfill_head(c, want_start=want_start, adjust=adjust, kind=kind)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "code": c, "error": str(e)[:100]}
            # 源被打爆（熔断/HTTPError）时停一会儿重试一次，别把整只票记成失败
            if r.get("ok") is False:
                msg = str(r.get("note") or r.get("error") or "")
                if "熔断" in msg or "HTTPError" in msg or "Timeout" in msg:
                    time.sleep(30)
                    try:
                        r = ds.backfill_head(c, want_start=want_start, adjust=adjust, kind=kind)
                    except Exception as e:  # noqa: BLE001
                        r = {"ok": False, "code": c, "error": str(e)[:100]}
            job["done"] += 1
            if job["done"] % 20 == 0:
                _rf_persist(job)
            if r.get("ok") is False:
                job["fail"] += 1
                if len(job["errors"]) < 40:
                    job["errors"].append(f"{c}: {r.get('note') or r.get('error')}")
            else:
                job["ok"] += 1
                add = int(r.get("added") or 0)
                if add == 0:
                    job["skipped"] += 1
                job["added"] += add
                first = r.get("first_date") or ""
                if first and (not job["earliest"] or first < job["earliest"]):
                    job["earliest"] = first
                if add > 0 and len(job["samples"]) < 40:
                    job["samples"].append({"code": c, "first_date": first, "added": add})
            # 源有限流（腾讯 501 / 同花顺 120s 熔断），间隔 1 秒更稳，跑完 5000 只约 2~3 小时
            time.sleep(1.0)
        job["state"] = "done"
        job["current"] = ""
        job["finished_at"] = now_str()

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id, "state": "running", "total": len(codes),
            "adjust": adjust, "kind": kind, "want_start": want_start}


@app.route("/api/backfill/status")
def api_backfill_status():
    jid = str(request.args.get("id") or "").strip()
    with _BF_LOCK:
        job = BACKFILL_JOBS.get(jid)
        if not job:
            return jsonify({"error": "没有这个补历史任务", "jobs": list(BACKFILL_JOBS)}), 200
        return jsonify(dict(job))


# ------------------------------------------------- 一键补最新（全部缓存，不是补历史）
REFRESH_JOBS: dict[str, dict] = {}
_RF_LOCK = threading.Lock()
# 任务状态落盘：服务重启/被系统杀掉后，前端还能查到「上次跑到哪、被中断了」，
# 而不是拿到一句"没有这个补最新任务"然后按钮卡死。
RFOBS_FILE = os.path.join(ds.CACHE_DIR, "refresh_job.json")
# 没补完的票落盘：下次点「补全部最新」先把它们补掉（断点续跑），而不是从头再赌一遍源
RFPEND_FILE = os.path.join(ds.CACHE_DIR, "refresh_pending.json")
# 源里确实没有这只票（新股/退市/源不覆盖）：记下来，7 天内别每轮都白问一次
RFNODATA_FILE = os.path.join(ds.CACHE_DIR, "refresh_nodata.json")


def _rf_json_load(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _rf_json_save(path: str, obj) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def _rf_pending_load(adjust: str, kind: str) -> list[str]:
    d = _rf_json_load(RFPEND_FILE, {}) or {}
    if d.get("adjust") != adjust or d.get("kind") != kind:
        return []
    return [str(c) for c in (d.get("remaining") or []) if str(c).isdigit()]


def _rf_pending_save(adjust: str, kind: str, remaining: list[str], note: str = "") -> None:
    if not remaining:
        try:
            if os.path.exists(RFPEND_FILE):
                os.remove(RFPEND_FILE)
        except Exception:  # noqa: BLE001
            pass
        return
    _rf_json_save(RFPEND_FILE, {"adjust": adjust, "kind": kind, "saved_at": now_str(),
                                "remaining": remaining[:6000], "note": note})


def _rf_nodata_load() -> dict:
    d = _rf_json_load(RFNODATA_FILE, {}) or {}
    today = datetime.now()
    out = {}
    for k, v in d.items():
        try:
            if (today - datetime.strptime(str(v), "%Y-%m-%d")).days <= 7:
                out[k] = v
        except Exception:  # noqa: BLE001
            continue
    return out


def _rf_nodata_put(codes: list[str]) -> None:
    d = _rf_nodata_load()
    today = datetime.now().strftime("%Y-%m-%d")
    for c in codes:
        d[c] = today
    _rf_json_save(RFNODATA_FILE, d)


def _rf_persist(job: dict) -> None:
    try:
        os.makedirs(os.path.dirname(RFOBS_FILE), exist_ok=True)
        tmp = RFOBS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in job.items() if k != "lock"}, f, ensure_ascii=False)
        os.replace(tmp, RFOBS_FILE)
    except Exception:  # noqa: BLE001
        pass


def _rf_load() -> None:
    try:
        with open(RFOBS_FILE, encoding="utf-8") as f:
            job = json.load(f)
    except Exception:  # noqa: BLE001
        return
    if not job.get("job_id"):
        return
    if job.get("state") == "running":
        job["state"] = "interrupted"
        job["note"] = "服务重启，上次的补最新被打断；再点一次会跳过已经最新的票"
    REFRESH_JOBS[job["job_id"]] = job
    try:
        _rf_persist(job)
    except Exception:  # noqa: BLE001
        pass


def _tail_date(path: str) -> str:
    """只读缓存文件尾部，拿到最后一根的日期（整表 read_csv ×5000 太慢）。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            chunk = f.read().decode("utf-8", "ignore")
        lines = [ln for ln in chunk.replace("\r\n", "\n").split("\n") if ln.strip()]
        if len(lines) < 2:
            return ""
        # 从后往前找第一行「日期列真的是日期」的，别把半行/脏行当成最后一根
        for ln in reversed(lines):
            d = ln.split(",")[0].strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                return d
        return ""
    except Exception:  # noqa: BLE001
        return ""


def _market_last_date(adjust: str) -> tuple[str, str]:
    """市场最新交易日：先刷新沪深300（指数日历最可靠），取不到就退到缓存里的最大日期。

    返回 (date, 口径说明)。
    """
    try:
        r = ds.refresh_tail("000300", adjust="none", kind="index")
        if r.get("ok") and r.get("last_date"):
            return str(r["last_date"]), "index:000300"
    except Exception:  # noqa: BLE001
        pass
    newest = ""
    for c in _kline_cache_codes(adjust, "stock"):
        d = _tail_date(os.path.join(ds.KLINE_DIR, f"{c}_{adjust}.csv"))
        if d > newest:
            newest = d
    return newest, "cache_max"


def _effective_target(target: str) -> tuple[str, str]:
    """盘中的目标日要退一天。

    _market_last_date 拿的是指数（有盘中实时行），15:00 前会返回"今天"；
    而个股日线源当天收盘前根本不返回今天的 K 线，于是 5000 只票每只都白发一次
    请求（全部"没新增"）——既慢又容易被源限流，这是"补最新时好时坏"的主因之一。
    这里把目标降到"上一个已完成交易日"，已经到昨天的票直接跳过。
    """
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if target != today or now.hour * 60 + now.minute >= 15 * 60 + 5:
        return target, ""
    prev = ""
    p = os.path.join(ds.KLINE_DIR, "idx_000300_none.csv")
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            chunk = f.read().decode("utf-8", "ignore")
        for ln in reversed([x for x in chunk.splitlines() if x.strip()]):
            d = ln.split(",")[0].strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d < today:
                prev = d
                break
    except Exception:  # noqa: BLE001
        pass
    if not prev:
        return target, ""
    return prev, f"盘中（15:00 前）个股日线还没收盘，目标取上一交易日 {prev}"


def _start_refresh_all_job(adjust: str, kind: str, limit: int = 0) -> dict:
    # 单飞：同一口径已有任务在跑就直接把那个任务还回去，避免双击叠出两个任务抢写缓存
    with _RF_LOCK:
        for j in REFRESH_JOBS.values():
            if j.get("state") == "running" and j.get("adjust") == adjust and j.get("kind") == kind:
                return {"job_id": j["job_id"], "state": "running", "total": j.get("total", 0),
                        "adjust": adjust, "kind": kind, "reused": True, "done": j.get("done", 0)}
    codes = _kline_cache_codes(adjust, kind)
    if limit > 0:
        codes = codes[:limit]
    job_id = uuid.uuid4().hex[:12]
    job = {"job_id": job_id, "state": "running", "total": len(codes), "done": 0,
           "advanced": 0, "added": 0, "changed": 0, "skipped": 0, "fail": 0, "blocked": 0,
           "nodata": 0, "resumed": 0, "cooldowns": 0,
           "target": "", "target_source": "", "current": "", "current_last": "",
           "started_at": now_str(), "finished_at": "", "adjust": adjust, "kind": kind,
           "samples": [], "tails": [], "errors": [], "stopped": False, "note": ""}
    with _RF_LOCK:
        REFRESH_JOBS[job_id] = job
        # 只裁历史任务，正在跑的一律留着（旧代码按插入顺序砍最前面 5 个，会把运行中的任务删掉）
        stale = [k for k, v in REFRESH_JOBS.items() if v.get("state") != "running"]
        for k in stale[: max(0, len(stale) - 20)]:
            REFRESH_JOBS.pop(k, None)
    _rf_persist(job)

    def run() -> None:
        target, tsrc = _market_last_date(adjust)
        target, tnote = _effective_target(target)
        job["target"], job["target_source"] = target, tsrc
        if tnote:
            job["note"] = tnote

        # 断点续跑：上次没补完的票排到最前面，先补它们
        pend = _rf_pending_load(adjust, kind)
        todo = list(codes)
        if pend:
            pset = set(pend)
            todo = [c for c in todo if c in pset] + [c for c in todo if c not in pset]
            job["resumed"] = len([c for c in codes if c in pset])
        nodata_known = _rf_nodata_load()      # 7 天内已确认源里没这票的，别再白问
        job["total"] = len(todo)

        remain: list[str] = []   # 本次没补到的票（源不可用），留给下次续跑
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

        # ---------- 阶段 2：单只补齐（并发 + 全局节流，逐只走 refresh_tail） ----------
        # 实测：4 路无节流能跑到 ~17 只/秒，但腾讯约 1300 只后就开始拒连、同花顺直接 403，
        # 三个源一起进冷却，任务就卡住。所以这里用「全局令牌桶 + 自适应降速」：
        # 不管开几个 worker，整体 QPS 由令牌桶统一控制，失败多了自动降速，稳定后再慢慢回升。
        WORKERS = 3
        pace = {"rate": 3.5, "next": time.time(), "lock": threading.Lock(),
                "ok_streak": 0, "bad_streak": 0}
        wait_evt = {"until": 0.0, "lock": threading.Lock()}

        def _acquire() -> None:
            with pace["lock"]:
                now = time.time()
                if pace["next"] < now:
                    pace["next"] = now
                pace["next"] += 1.0 / max(0.5, pace["rate"])
                wait = pace["next"] - now
            if wait > 0:
                time.sleep(wait)

        def _note_rate(ok: bool) -> None:
            with pace["lock"]:
                if ok:
                    pace["bad_streak"] = 0
                    pace["ok_streak"] += 1
                    if pace["ok_streak"] >= 80 and pace["rate"] < 6.0:
                        pace["rate"] = min(6.0, pace["rate"] + 0.3)
                        pace["ok_streak"] = 0
                else:
                    pace["ok_streak"] = 0
                    pace["bad_streak"] += 1
                    if pace["bad_streak"] >= 3:
                        pace["rate"] = max(1.5, pace["rate"] * 0.6)
                        pace["bad_streak"] = 0

        def _sources_alive() -> bool:
            try:
                stt = ds.sources_status() or {}
            except Exception:  # noqa: BLE001
                return True
            # 同花顺本机已 403，不再当"救命源"，否则会假活着反复撞墙
            return any((stt.get(k) or {}).get("available", True) for k in ("em", "tx"))

        def _maybe_cool() -> None:
            """三个源全在冷却时，所有 worker 一起等，任一源恢复就立刻继续（不各等各的）。"""
            if _sources_alive():
                return
            with wait_evt["lock"]:
                if time.time() >= wait_evt["until"]:
                    wait_evt["until"] = time.time() + 20
                    job["note"] = "东财/腾讯/同花顺都在冷却，全体等 20s（已补到的不重跑）"
            while time.time() < wait_evt["until"] and not job["stopped"]:
                time.sleep(1.0)
                if _sources_alive():
                    with wait_evt["lock"]:
                        wait_evt["until"] = 0.0
                    return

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
                for attempt in range(2):
                    if job["stopped"]:
                        break
                    _acquire()
                    try:
                        res = ds.refresh_tail(c, adjust=adjust, kind=kind)
                    except Exception as e:  # noqa: BLE001
                        res = {"ok": False, "code": c, "msg": str(e)[:160]}
                    mode = str(res.get("mode") or "")
                    if res.get("ok") is not False or mode in ("no-data", "full-refused", "drift"):
                        break
                    _note_rate(False)
                    _maybe_cool()
                    time.sleep(0.8 + random.random())
                _note_rate(res is not None and res.get("ok") is not False)
                _apply(c, last, res or {"ok": False, "msg": "未执行"})
                with stats_lock:
                    job["stage_done"] = int(job.get("stage_done") or 0) + 1
                    job["done"] = int(job.get("done") or 0) + 1
                    n_done = job["done"]
                    job["rate"] = round(float(pace["rate"]), 1)
                if n_done % 20 == 0:
                    _rf_persist(job)
                time.sleep(0.02 + random.random() * 0.05)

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
                remain.append(c2)

        if job["state"] == "running":
            job["state"] = "stopped" if job["stopped"] else "done"
        job["current"] = ""
        job["finished_at"] = now_str()
        job["cooldowns"] = cooldown_round
        if new_nodata:
            _rf_nodata_put(new_nodata)
        # 没跑完的票落盘，供下次续跑（done 状态下没有剩余就清掉）
        if job["state"] in ("paused", "stopped"):
            _rf_pending_save(adjust, kind, remain, job.get("note", ""))
        elif remain:
            # 跑完了但仍有失败票：也留着，下次优先补
            _rf_pending_save(adjust, kind, remain, "上一轮失败未补到")
        else:
            _rf_pending_save(adjust, kind, [])
        if job["state"] == "done":
            n_fail = int(job.get("fail") or 0)
            n_nodata = int(job.get("nodata") or 0)
            head = (f"跑完：目标 {target}，补到新日期 {job['advanced']} 只（新增 {job['added']} 根），"
                    f"无需更新 {job['skipped']} 只")
            if n_nodata:
                head += f"，源里没这只票 {n_nodata} 只"
            if remain:
                head += (f"；还有 {len(remain)} 只没补到（源限流/反爬，失败 {n_fail} 只），已记盘，"
                         "再点「补全部最新」会先补这些")
            else:
                head += "，全部补齐"
            job["note"] = head
        elif job["state"] == "paused" and not job.get("note"):
            job["note"] = f"已暂停，还剩 {len(remain)} 只没补，已记盘"
        _rf_persist(job)

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id, "state": "running", "total": len(codes),
            "adjust": adjust, "kind": kind}


@app.route("/api/refresh/all", methods=["POST"])
def api_refresh_all():
    """给**所有**本地缓存的股票补最新一根（不是补历史）。

    body: {adjust, kind, limit}；带 {"stop": true, "job_id": ...} 则请求停止。
    只对「缓存最后日期 < 市场最新交易日」的票发请求，已经最新的直接跳过。
    """
    p = request.get_json(silent=True) or {}
    if p.get("stop"):
        jid = str(p.get("job_id") or "")
        with _RF_LOCK:
            job = REFRESH_JOBS.get(jid)
        if not job:
            return jsonify({"error": "没有这个补最新任务"}), 200
        job["stopped"] = True
        return jsonify({"ok": True, "job_id": jid, "state": job["state"]}), 200
    try:
        info = _start_refresh_all_job(adjust=p.get("adjust", "qfq"),
                                      kind=p.get("kind", "stock"),
                                      limit=int(p.get("limit") or 0))
        return jsonify(info), 200
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"启动补最新失败：{e}"}), 200


@app.route("/api/refresh/all/status")
def api_refresh_all_status():
    """查补最新任务。带 id 查指定任务；不带 id 时回「正在跑的」或「最近一次」的任务。

    旧版本查不到就直接 {"error": "没有这个补最新任务"}，前端收到后按钮不复位，
    于是整个页面卡在"运行中"，再点就变成发"停止"——这是用户说的"点不动/报错"。
    """
    jid = str(request.args.get("id") or "").strip()
    with _RF_LOCK:
        job = REFRESH_JOBS.get(jid) if jid else None
        if job is None:
            running = [v for v in REFRESH_JOBS.values() if v.get("state") == "running"]
            if running:
                job = running[-1]
                return jsonify({**job, "reattached": True}), 200
            if not REFRESH_JOBS:
                return jsonify({"state": "idle", "job_id": "", "total": 0, "done": 0,
                                "jobs": []}), 200
            last = list(REFRESH_JOBS.values())[-1]
            return jsonify({**last, "idle": True, "jobs": list(REFRESH_JOBS)}), 200
        return jsonify(dict(job))


@app.route("/api/watchlist", methods=["GET", "POST", "DELETE"])
def api_watchlist():
    rows = load_watch()
    if request.method == "GET":
        return jsonify(_with_industry({"items": rows}))
    data = request.get_json(silent=True) or {}
    code = str(data.get("code", "")).strip()
    if not code:
        return jsonify({"error": "缺少代码"}), 400
    if request.method == "POST":
        if any(r["code"] == code for r in rows):
            return jsonify({"items": rows, "msg": "已在自选"})
        name = data.get("name") or ""
        if not name:
            hits = ds.search_stocks(code, 1)["items"]
            name = hits[0]["name"] if hits else ""
        rows.append({"code": code, "name": name})
        save_watch(rows)
        return jsonify(_with_industry({"items": rows}))
    rows = [r for r in rows if r["code"] != code]
    save_watch(rows)
    return jsonify({"items": rows})


def _local_df(code: str, adjust: str = "qfq") -> pd.DataFrame | None:
    """只读本地 CSV，不走任何联网补齐（季节性统计不该因为源被限流就变慢或失败）。"""
    path = ds._cache_path(code, adjust, "stock")
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_csv(path, dtype={"date": str})
    except Exception:  # noqa: BLE001
        return None
    if df is None or df.empty or "date" not in df.columns or "close" not in df.columns:
        return None
    return df.sort_values("date").reset_index(drop=True)


@app.route("/api/seasonal/auto")
def api_seasonal_auto():
    """自动抽：未来 days 天内，每个候选买入日 × 1..ymax 个持有天数，全程按抽签口径扫一遍，
    每只票给出历史签最好的组合，另给一张跨股票的总榜。

    参数：codes（空＝全部自选）、days（默认 30，5~60）、ymax（默认 15，1~20）。
    """
    codes = [c.strip() for c in (request.args.get("codes") or "").split(",") if c.strip()]
    if not codes:
        codes = [r["code"] for r in load_watch()]
    if not codes:
        return jsonify({"items": [], "error": "自选股是空的，先在行情页「＋ 加入自选」几只"}), 200
    try:
        days = max(5, min(int(request.args.get("days") or 30), 60))
    except ValueError:
        days = 30
    try:
        ymax = max(1, min(int(request.args.get("ymax") or 15), 20))
    except ValueError:
        ymax = 15

    today = datetime.now()
    start = today.date()
    items, pool = [], []
    for c in codes[:40]:
        nm = clean_name(name_of(c) or c)
        df = _local_df(c)
        if df is None:
            items.append({"code": c, "name": nm, "ok": False,
                          "msg": "本地没有这只票的缓存，先去行情页补一次数据"})
            continue
        try:
            r = sea.scan_best_windows(df, start, days=days, y_max=ymax, this_year=today.year)
        except Exception as e:  # noqa: BLE001
            items.append({"code": c, "name": nm, "ok": False, "msg": f"扫不了：{str(e)[:100]}"})
            continue
        r["code"], r["name"] = c, nm
        items.append(r)
        if r.get("ok") and r.get("best"):
            b = dict(r["best"])
            b["code"], b["name"] = c, nm
            pool.append(b)

    # 排序口径两种：
    #   median（默认）＝ 中位数 → 样本是否够 5 年 → 胜率 → 均值。
    #     不按签档位、也不按均值——签档位是均值+胜率算出来的，会让"中位数高但被单年暴跌拉成负均值"的组合沉底。
    #   date ＝ 买入日先后（日子早的在前）→ 同一天再按中位数 → 样本是否够 5 年 → 胜率。
    #     样本不足 5 年只在本日内沉后，不会打乱日期顺序（否则「按日期排」就不成立）。
    sort = (request.args.get("sort") or "median").strip().lower()
    if sort not in ("median", "date"):
        sort = "median"

    def _k_median(b, ok=True):
        if not ok or not b:
            return (1, "9999-99-99", 1, 999.0, 0.0, 999.0)
        return (0, "", b.get("n", 0) < 5, -b.get("median_hold", -999),
                -b.get("win_rate", -999), -b.get("avg_hold", -999))

    def _k_date(b, ok=True):
        if not ok or not b:
            return (1, "9999-99-99", 1, 999.0, 0.0, 999.0)
        return (0, b.get("date") or "9999-99-99", b.get("n", 0) < 5,
                -b.get("median_hold", -999), -b.get("win_rate", -999), 0.0)

    key = _k_date if sort == "date" else _k_median
    items.sort(key=lambda r: key(r.get("best"), bool(r.get("ok")) and bool(r.get("best"))))
    pool.sort(key=lambda b: key(b))

    okn = sum(1 for r in items if r.get("ok"))
    combos = sum((r.get("scanned") or {}).get("combos", 0) for r in items if r.get("ok"))
    order = ("排序＝中位数 → 样本是否够 5 年 → 胜率 → 均值"
             "（不按均值、也不让签档位压过中位数）" if sort == "median" else
             "排序＝买入日先后（日子早的在前），同一天再按中位数 → 样本是否够 5 年 → 胜率"
             "（样本不足 5 年只在本日内沉后，不打乱日期顺序）")
    return jsonify({
        "items": items, "pool": pool, "pool_total": len(pool), "sort": sort,
        "days": days, "ymax": ymax,
        "today": today.strftime("%Y-%m-%d"), "clock": today.strftime("%H:%M"),
        "ok_count": okn, "combos": combos,
        "note": (f"{len(items)} 只票，每只扫未来 {days} 天内的工作日 × 1~{ymax} 个持有天数，"
                 f"合计 {combos} 个组合；{order}。"
                 "候选日只跳过了周末，没扣法定节假日；都是历史频率，不是预测。"),
    }), 200


@app.route("/api/seasonal")
def api_seasonal():
    """自选股抽签：前 x 天买入、后 y 天卖出（x=0 就是该天买入）。

    参数：codes（逗号分隔，空＝全部自选股）、x（买入，默认 0）、y（卖出，默认 3）、md（覆盖月日）。
    """
    codes = [c.strip() for c in (request.args.get("codes") or "").split(",") if c.strip()]
    if not codes:
        codes = [r["code"] for r in load_watch()]
    if not codes:
        return jsonify({"items": [], "error": "自选股是空的，先在行情页「＋ 加入自选」几只"}), 200
    try:
        x = max(0, min(int(request.args.get("x") or 0), 20))
    except ValueError:
        x = 0
    try:
        y = max(0, min(int(request.args.get("y") or 3), 20))
    except ValueError:
        y = 3
    if x + y < 1:
        return jsonify({"items": [], "x": x, "y": y,
                        "error": "x 和 y 不能同时为 0（同一天买同一天卖，收益恒等于 0）"}), 200
    today = datetime.now()
    month, day = today.month, today.day
    md = (request.args.get("md") or "").strip()
    if md:
        try:
            mm, dd = md.split("-")[:2]
            month, day = int(mm), int(dd)
            if not (1 <= month <= 12 and 1 <= day <= 31):
                month, day = today.month, today.day
        except Exception:  # noqa: BLE001
            pass

    items = []
    last_dates = []
    for c in codes[:40]:
        nm = clean_name(name_of(c) or c)
        df = _local_df(c)
        if df is None:
            items.append({"code": c, "name": nm, "ok": False,
                          "msg": "本地没有这只票的缓存，先去行情页补一次数据"})
            continue
        try:
            r = sea.seasonal_stats(df, month, day, x, y, this_year=today.year)
        except Exception as e:  # noqa: BLE001
            items.append({"code": c, "name": nm, "ok": False, "msg": f"算不了：{str(e)[:100]}"})
            continue
        r["code"], r["name"] = c, nm
        try:
            last_dates.append(str(df["date"].astype(str).iloc[-1])[:10])
        except Exception:  # noqa: BLE001
            pass
        items.append(r)

    # 有结论的按「持有段历史均值」降序，样本不足/失败的沉底
    items.sort(key=lambda r: (not r.get("ok"), -(r.get("avg_hold") or -999)))

    okn = sum(1 for r in items if r.get("ok"))
    # 本地 K 线最新到哪天：盘中没补数据时 x=0 的"当天"会落在上一交易日，必须让用户看见
    data_last = Counter(last_dates).most_common(1)[0][0] if last_dates else None
    return jsonify({"items": items, "x": x, "y": y, "md": f"{month:02d}-{day:02d}",
                    "year": today.year, "ok_count": okn,
                    "data_last": data_last,
                    "today": today.strftime("%Y-%m-%d"), "clock": today.strftime("%H:%M"),
                    "note": f"{len(items)} 只里 {okn} 只有完整的历史样本；"
                            f"统计口径＝每年取最接近该月日的交易日，前 {x} 天买入、后 {y} 天卖出。"}), 200


# ---------------------------------------------------------------- 抽签准确率（留一验证）
@app.route("/api/seasonal/accuracy")
def api_seasonal_accuracy():
    """按年 / 按月统计抽签准确率，留一验证，默认按准确率排序。

    参数：codes、x、y、md、group=year|month、min_n（留一后至少几年才判，默认 3）。
    """
    codes = [c.strip() for c in (request.args.get("codes") or "").split(",") if c.strip()]
    if not codes:
        codes = [r["code"] for r in load_watch()]
    if not codes:
        return jsonify({"ok": False, "buckets": [], "error": "自选股是空的，先在行情页「＋ 加入自选」几只"}), 200
    try:
        x = max(0, min(int(request.args.get("x") or 0), 20))
        y = max(0, min(int(request.args.get("y") or 3), 20))
    except ValueError:
        x, y = 0, 3
    if x + y < 1:
        return jsonify({"ok": False, "buckets": [], "error": "x 和 y 不能同时为 0"}), 200
    g = (request.args.get("group") or "").lower()
    if g in ("stock_year", "stock_month"):
        group = g
    elif g.startswith("m"):
        group = "month"
    else:
        group = "year"
    try:
        min_n = max(3, min(int(request.args.get("min_n") or 3), 10))
    except ValueError:
        min_n = 3
    today = datetime.now()
    month, day = today.month, today.day
    md = (request.args.get("md") or "").strip()
    if md:
        try:
            mm, dd = md.split("-")[:2]
            month, day = int(mm), int(dd)
            if not (1 <= month <= 12 and 1 <= day <= 31):
                month, day = today.month, today.day
        except Exception:  # noqa: BLE001
            pass

    frames, last_dates = {}, []
    for c in codes[:40]:
        df = _local_df(c)
        if df is None:
            continue
        frames[c] = df
        try:
            last_dates.append(str(df["date"].astype(str).iloc[-1])[:10])
        except Exception:  # noqa: BLE001
            pass
    if not frames:
        return jsonify({"ok": False, "buckets": [], "error": "本地没有这些票的缓存，先去行情页补一次数据"}), 200

    months = list(range(1, 13)) if group == "month" else [month]
    try:
        r = sea.accuracy_scan(frames, x, y, day, months, group, min_n=min_n)
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "buckets": [], "error": f"算不了：{str(e)[:120]}"}), 200
    # 矩阵模式（按股票 × 年 / 月）要带上票名，前端只渲染不查表
    if r.get("rows"):
        for it in r["rows"]:
            it["name"] = clean_name(name_of(it["code"]) or it["code"])
    r.update({"md": f"{month:02d}-{day:02d}", "codes": len(frames),
              "data_last": Counter(last_dates).most_common(1)[0][0] if last_dates else None,
              "today": today.strftime("%Y-%m-%d"), "clock": today.strftime("%H:%M")})
    return jsonify(r), 200


# ---------------------------------------------------------------- 关系链图谱（自选股）
_CM_CACHE: dict = {}


def _cm_series(codes: list[str], start: str, end: str, budget: float = 22.0) -> dict:
    """取每个代码的收盘序列（走本地缓存，没有才联网）；超时预算内取到多少算多少。"""
    t0 = time.time()
    out: dict = {}
    for c in codes:
        if time.time() - t0 > budget and out:
            break
        try:
            df = ds.get_kline(c, start, end, adjust="qfq")
            if df is None or len(df) < 8:
                continue
            s = df.set_index("date")["close"].astype(float)
            out[c] = s
        except Exception:  # noqa: BLE001
            continue
    return out


def _cm_build(code: str, n: int, days: int) -> dict:
    end = datetime.now().strftime("%Y-%m-%d")
    start = (datetime.now() - timedelta(days=int(days * 1.9))).strftime("%Y-%m-%d")
    snap = ds.get_snapshot()
    by = {s["code"]: s for s in snap}
    c0 = by.get(code)
    if not c0:
        return {"error": f"快照里找不到 {code}（不在 A 股或已退市）"}
    ind = (c0.get("industry") or "").strip()
    stage0 = chain.stage_of(ind)
    rel, chains = cm.related(ind)

    def top_of(industry: str, k: int, skip: str = "") -> list[dict]:
        pool = [s for s in snap if (s.get("industry") or "") == industry and s["code"] != skip]
        pool.sort(key=lambda s: -(s.get("mktcap") or 0))
        return pool[:k]

    groups = []
    picked: list[dict] = []
    for st in chain.STAGES:
        items = []
        for industry, via in rel.get(st, [])[:6]:
            for s in top_of(industry, n):
                items.append({"code": s["code"], "name": s.get("name", ""),
                              "industry": industry, "stage": st, "via": via,
                              "mktcap": round((s.get("mktcap") or 0) / 1e8, 1),
                              "price": s.get("price"), "pct": s.get("pct")})
        groups.append({"stage": st, "stocks": items})
        picked.extend(items)
    peers = [{"code": s["code"], "name": s.get("name", ""), "industry": ind,
              "stage": stage0, "via": "同业", "mktcap": round((s.get("mktcap") or 0) / 1e8, 1),
              "price": s.get("price"), "pct": s.get("pct")}
             for s in top_of(ind, n, skip=code)]
    picked.extend(peers)

    ser = _cm_series([code] + [p["code"] for p in picked], start, end)
    c0s = ser.get(code)
    base = None
    if c0s is not None and len(c0s) > 2:
        base = c0s.pct_change().dropna()
    for p in picked:
        s = ser.get(p["code"])
        p["corr"] = None
        p["ret"] = None
        if s is None or len(s) < 8:
            continue
        p["ret"] = round(float(s.iloc[-1] / s.iloc[0] - 1) * 100, 2)
        if base is not None and len(base) > 5:
            r = s.pct_change().dropna()
            j = base.index.intersection(r.index)
            if len(j) >= 20:
                v = base.loc[j].corr(r.loc[j])
                p["corr"] = None if pd.isna(v) else round(float(v), 2)

    for g in groups:
        g["stocks"].sort(key=lambda x: (-abs(x["corr"] or 0), -(x["mktcap"] or 0)))
    peers.sort(key=lambda x: (-abs(x["corr"] or 0), -(x["mktcap"] or 0)))

    center_ret = None
    if c0s is not None and len(c0s) > 2:
        center_ret = round(float(c0s.iloc[-1] / c0s.iloc[0] - 1) * 100, 2)
    notes = []
    if not chains:
        notes.append(f"行业「{ind}」暂不在链路表里，只给同行业对比")
    if len(ser) < len(picked) + 1:
        notes.append(f"{len(picked) + 1 - len(ser)} 只标的的 K 线没取到（无缓存且接口被限流），相关性留空")
    return {
        "center": {"code": code, "name": c0.get("name", ""), "industry": ind, "stage": stage0,
                   "mktcap": round((c0.get("mktcap") or 0) / 1e8, 1),
                   "price": c0.get("price"), "pct": c0.get("pct"), "ret": center_ret,
                   "chains": chains},
        "groups": groups,
        "peers": {"industry": ind, "stocks": peers},
        "params": {"n": n, "days": days, "start": start, "end": end},
        "notes": notes,
    }


@app.route("/api/chainmap")
def api_chainmap():
    code = (request.args.get("code") or "").strip()
    if not code:
        return jsonify({"error": "缺少代码"}), 200
    try:
        n = min(max(int(request.args.get("n", 3)), 1), 6)
        days = min(max(int(request.args.get("days", 120)), 30), 400)
    except ValueError:
        return jsonify({"error": "参数需为整数"}), 200
    key = (code, n, days, datetime.now().strftime("%Y-%m-%d"))
    hit = _CM_CACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        return jsonify(hit[1])
    try:
        out = _cm_build(code, n, days)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"生成失败：{e}"}), 200
    if "error" not in out:
        _CM_CACHE[key] = (time.time(), out)
    return jsonify(out)


# ---------------------------------------------------------------- 真实合作关系（披露级）
MANUAL_REL_FILE = os.path.join(BASE, "data", "relations_manual.json")
REL_TTL_DAYS = 30


def _manual_edges(code: str) -> list[dict]:
    """手工维护的真实关系（data/relations_manual.json：{"600519": [{code,name,kind,evidence,source}]}）。"""
    try:
        if not os.path.exists(MANUAL_REL_FILE):
            return []
        data = json.loads(open(MANUAL_REL_FILE, encoding="utf-8").read())
    except Exception:  # noqa: BLE001
        return []
    rows = data.get(code) or []
    out = []
    for r in rows:
        if not r.get("code"):
            continue
        out.append({"code": r["code"], "name": r.get("name", ""), "kind": r.get("kind", "partner"),
                    "direction": r.get("direction", "none"), "evidence": r.get("evidence", ""),
                    "source": r.get("source", "人工录入"), "report_date": r.get("date", "")})
    return out


def _rel_fill(edges: list[dict], snap_by: dict) -> list[dict]:
    """给每条关系补上对端的行业 / 段位 / 市值 / 当日涨跌，口径与批量选股一致。"""
    out = []
    for e in edges:
        s = snap_by.get(e["code"]) or {}
        ind_name = (s.get("industry") or "").strip()
        out.append({**e,
                    "name": e.get("name") or s.get("name", ""),
                    "industry": ind_name,
                    "stage": chain.stage_of(ind_name),
                    "mktcap": round((s.get("mktcap") or 0) / 1e8, 1) if s else None,
                    "price": s.get("price"), "pct": s.get("pct")})
    return out


@app.route("/api/relations")
def api_relations():
    """真实合作关系：东财 F10 披露文本里点名了其它 A 股的句子（带原文证据）。

    参数：code（必填）、refresh=1（忽略缓存重抓）。
    口径：只认公司自己披露的文本，抓不到就返回空 edges + note，绝不用行业相似度补。
    """
    code = (request.args.get("code") or "").strip()
    if not code:
        return jsonify({"error": "缺少代码"}), 200
    try:
        snap = ds.get_snapshot()
    except Exception:  # noqa: BLE001
        snap = []
    if not snap:
        # 在线快照挂了不该让图谱整页 500：名称→代码匹配用本地库就够了（只是少了实时价/市值）
        snap = [{"code": r["code"], "name": r["name"], "price": None, "pct": None,
                 "industry": "", "mktcap": None} for r in ds.local_universe()]
    by = {s["code"]: s for s in snap}
    c0 = by.get(code)
    if not c0:
        return jsonify({"error": f"本地代码库里找不到 {code}（不在 A 股或已退市）"}), 200

    refresh = request.args.get("refresh") == "1"
    deep = request.args.get("deep") == "1"
    entry = None if refresh else rel.edges_of(code)
    if entry:
        try:
            age = (datetime.now() - datetime.strptime(entry.get("fetched_at", "2000-01-01 00:00"),
                                                     "%Y-%m-%d %H:%M")).days
        except Exception:  # noqa: BLE001
            age = 999
        if age > REL_TTL_DAYS:
            entry = None
        if entry and deep and not entry.get("notice_at"):
            entry = None          # 已抓过 F10 但没深挖过公告，重抓一次带公告

    fetched = False
    if entry is None:
        text, src = rel.fetch_disclosure(code)
        if not text:
            return jsonify({"error": "披露文本没取到（东财 F10 接口不通），请稍后重试"}), 200
        index = rel.build_name_index(snap)
        edges = rel.extract_edges(text, code, index, source="+".join(src))
        used: list[dict] = []
        notice_stop = ""
        if deep:
            n_edges, n_used, notice_stop = rel.extract_from_notices(code, index)
            used = n_used
            have = {(e["code"], e["kind"]) for e in edges}
            for e in n_edges:            # 公告证据更硬，同 (code,kind) 时用公告覆盖 F10
                if (e["code"], e["kind"]) in have:
                    edges = [x for x in edges if not (x["code"] == e["code"] and x["kind"] == e["kind"])]
                edges.append(e)
            src = src + (["公告正文"] if n_used else [])
        entry = rel.put(code, c0.get("name", ""), edges, src, len(text))
        if deep:
            entry["notice_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            entry["notices"] = used
            entry["notice_stop"] = notice_stop
            data = rel.load()
            data[code] = entry
            rel.save(data)
        fetched = True

    auto_edges = entry.get("edges", [])
    manual = _manual_edges(code)
    edges = _rel_fill(auto_edges + manual, by)
    stats = {"supplier": 0, "client": 0, "partner": 0, "none": 0}
    for e in edges:
        stats[e["kind"]] = stats.get(e["kind"], 0) + 1
    notes = []
    if not edges:
        notes.append("东财 F10 的经营评述/经营范围/核心题材里没有点名其它 A 股上市公司，"
                     "这条路径拿不到披露级关系（不是没抓，是确实没写）")
    if entry.get("text_len", 0) < 1500:
        notes.append(f"披露文本只有 {entry.get('text_len', 0)} 字（该票 F10 内容偏薄），证据可能不全")
    ind_name = (c0.get("industry") or "").strip()
    return jsonify({
        "center": {"code": code, "name": c0.get("name", ""), "industry": ind_name,
                   "stage": chain.stage_of(ind_name),
                   "mktcap": round((c0.get("mktcap") or 0) / 1e8, 1),
                   "price": c0.get("price"), "pct": c0.get("pct")},
        "edges": edges,
        "stats": stats,
        "manual": len(manual),
        "sources": entry.get("sources", []),
        "text_len": entry.get("text_len", 0),
        "fetched_at": entry.get("fetched_at", ""),
        "notice_at": entry.get("notice_at", ""),
        "notices": entry.get("notices", []),
        "notice_stop": entry.get("notice_stop", ""),
        "fetched": fetched,
        "notes": notes,
    })


# ------------------------------------------------------------------ 行情
@app.route("/api/kline")
def api_kline():
    code = request.args.get("code", "").strip()
    period = request.args.get("period", "daily")
    adjust = request.args.get("adjust", "qfq")
    kind = request.args.get("kind", "stock")
    start = request.args.get("start") or default_start(1500)
    end = request.args.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        df = ds.get_kline(code, start, end, adjust=adjust, kind=kind)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"取数失败：{e}"}), 200
    if df is None or df.empty:
        return jsonify({"error": "未取到数据，请检查代码或区间"}), 200
    name = resolve_name(df, code)
    srcs: list[str] = []
    if "source" in df.columns:
        srcs = list(dict.fromkeys(str(x) for x in df["source"].dropna().tolist()))
    # source 取"最新一根"的来源：补最新后尾段通常来自新源，历史段可能还是旧源
    source = srcs[-1] if srcs else "cache"
    source_hist = srcs[0] if len(srcs) > 1 else ""
    # 新浪源只有不复权数据：个股做技术分析时会在除权日留下价格缺口，必须显式标注
    adj_note = ""
    if "sina" in srcs and kind == "stock" and adjust != "none":
        adj_note = "降级数据：主源限流，当前为不复权价（分红除权日会有价格跳空）"
    if period != "daily":
        df = ind.resample(df, period)
    df = ind.add_all(df).reset_index(drop=True)

    dates = df["date"].tolist()
    candle = [[round(float(r.open), 3), round(float(r.close), 3),
               round(float(r.low), 3), round(float(r.high), 3)] for r in df.itertuples()]
    vol = [[i, round(float(row.volume), 0), 1 if row.close >= row.open else -1]
           for i, row in enumerate(df.itertuples())]

    def series(col):
        return [None if pd.isna(x) else round(float(x), 3) for x in df[col]]

    closes = df["close"].to_numpy(dtype=float)
    ret = pd.Series(closes).pct_change().dropna()
    peak = np.maximum.accumulate(closes)
    amount_series = df["amount"].dropna() if "amount" in df.columns else pd.Series(dtype=float)
    _ind_name = _industry_map().get(code, "")
    stats = {
        "name": name, "code": code, "bars": len(df),
        "industry": _ind_name,
        "stage": chain.stage_of(_ind_name),
        "last": round(float(closes[-1]), 3),
        "change": round(float(closes[-1] / closes[0] - 1) * 100, 2),
        "high": round(float(df["high"].max()), 3),
        "low": round(float(df["low"].min()), 3),
        "vol": round(float(ret.std(ddof=1) * np.sqrt(252) * 100), 2) if len(ret) > 2 else 0,
        "max_dd": round(float((closes / peak - 1).min()) * 100, 2),
        "amount_avg": round(float(amount_series.mean()) / 1e8, 2) if len(amount_series) else None,
        "start": dates[0], "end": dates[-1],
        "last_date": dates[-1],
        "prev_close": round(float(closes[-2]), 3) if len(closes) > 1 else round(float(closes[-1]), 3),
        "day_chg": (round(float(closes[-1] / closes[-2] - 1) * 100, 2)
                    if len(closes) > 1 and period == "daily" else None),
        "source": source,
        "source_hist": source_hist,
        "adjust": adjust,
        "adjust_note": adj_note,
    }
    # 峰谷标记：仅当显式传 ?extreme=p 时计算，避免每次看 K 线都多算一遍
    extremes_block = None
    ep = request.args.get("extreme")
    if ep not in (None, "", "0"):
        try:
            pct = float(ep)
            res = ext.analyze(df, pct)
            pos = {d: i for i, d in enumerate(dates)}

            def _pts(kind):
                return [{"i": pos.get(x["date"]), "date": x["date"], "price": x["price"],
                         "confirm_date": x["confirm_date"], "lag": x["lag"], "amp": x["amp"]}
                        for x in res["series"] if x["kind"] == kind and not x.get("open")]

            extremes_block = {
                "pct": pct,
                "peaks": _pts("peak"),
                "troughs": _pts("trough"),
                "stats": {k: res[k] for k in (
                    "days", "peaks", "troughs", "total", "freq_pct", "per_year",
                    "avg_up_amp", "avg_down_amp", "avg_up_leg", "avg_down_leg",
                    "avg_lag", "open_extreme")},
            }
        except Exception:  # noqa: BLE001
            extremes_block = None

    return jsonify({
        "stats": stats,
        "dates": dates,
        "candle": candle,
        "volume": vol,
        "ma": {f"ma{n}": series(f"ma{n}") for n in (5, 10, 20, 60, 120) if f"ma{n}" in df},
        "boll": {"up": series("boll_up"), "mid": series("boll_mid"), "low": series("boll_low")},
        "macd": {"dif": series("dif"), "dea": series("dea"), "hist": series("macd")},
        "kdj": {"k": series("k"), "d": series("d"), "j": series("j")},
        "rsi": {"rsi6": series("rsi6"), "rsi14": series("rsi14")},
        "extremes": extremes_block,
    })


# ------------------------------------------------------------------ 回测
@app.route("/api/backtest", methods=["POST"])
def api_backtest():
    p = request.get_json(silent=True) or {}
    code = str(p.get("code", "")).strip()
    strategy = p.get("strategy", "ma_cross")
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    adjust = p.get("adjust", "qfq")
    try:
        df = ds.get_kline(code, start, end, adjust=adjust)
        if df is None or df.empty or len(df) < 40:
            return jsonify({"error": "样本不足（少于 40 个交易日）"}), 200
        name = resolve_name(df, code)
        cal = market_calendar(start, end)
        pp = st.resolve_params(df, strategy, {**(p.get("params") or {}), "_calendar": cal})
        res = run_strategy(df, strategy, pp, cash=float(p.get("cash", 200000)),
                           costs=build_costs(p),
                           risk=build_risk(p, strategy, pp),
                           code=code, name=name, fixed=bool(p.get("fixed")))
        bench = bench_daily(str(df["date"].iloc[0]), str(df["date"].iloc[-1]))
        payload = eng.equity_payload(res, bench)
        payload["name"] = name
        src = str(df["source"].iloc[0]) if "source" in df.columns else "cache"
        payload["source"] = src
        payload["adjust"] = adjust
        payload["adjust_note"] = ("降级数据：主源限流，当前为不复权价，除权日存在跳空，长周期收益会失真"
                                  if src == "sina" and adjust != "none" else "")
        payload["strategy_name"] = st.STRATEGIES[strategy]["name"]
        payload["params"] = p.get("params") or {}
        payload["fixed"] = bool(p.get("fixed")) and st.engine_of(strategy) != "scalein"
        payload["fixed_note"] = (
            f"固定资金：每笔都用 {float(p.get('cash', 200000)):,.0f} 元本金开仓，赚到的钱不滚进下一笔、亏了也不补，"
            f"权益曲线＝已平仓盈亏累计 {res.metrics.get('realized_pnl')} 元 + 当前持仓。"
            if p.get("fixed") and st.engine_of(strategy) != "scalein" else "")
        if st.engine_of(strategy) == "scalein":
            payload["scale"] = si.summary(df, pp, res)
            if p.get("fixed"):
                payload["scale"]["notes"].append(
                    "「固定资金买入」开关对本策略无影响：加仓金额本来就按初始本金百分比算，不复利。")
        payload["kline"] = {
            "dates": df["date"].tolist(),
            "candle": [[round(float(r.open), 3), round(float(r.close), 3),
                        round(float(r.low), 3), round(float(r.high), 3)]
                       for r in df.itertuples()],
        }
        payload["markers"] = [
            {"date": t["entry_date"], "price": t["entry_price"], "type": "buy"} for t in res.trades
        ] + [
            {"date": t["exit_date"], "price": t["exit_price"], "type": "sell",
             "ret": t["ret"], "reason": t["reason"]} for t in res.trades
        ]
        payload["generated"] = now_str()
        # 节假日窗口策略：把每个节假日那笔的买卖日、价格、收益摊开给前端
        if strategy == "holiday_trade":
            try:
                wins = ht.build_windows(cal or [str(x) for x in df["date"].tolist()],
                                        pp.get("before", 2), pp.get("after", 2),
                                        pp.get("scope", "all"))
                rows = ht.event_rows(df, wins)
                payload["holiday"] = {
                    "x": int(pp.get("before", 2)), "y": int(pp.get("after", 2)),
                    "scope": pp.get("scope", "all"),
                    "scope_cn": ht.SCOPES.get(pp.get("scope", "all"), ""),
                    "calendar_bars": len(cal),
                    "calendar_note": "" if cal else "未取到沪深300日历，已退回该股自身日期（停牌股可能误判缺口）",
                    "events": rows,
                    "stats": ht.stats(rows),
                    "by_kind": ht.by_kind(rows),
                    "notes": [
                        "逐事件收益＝买入日开盘价 → 卖出日开盘价，不含费用；引擎回测那侧照常扣费，数值会略低",
                        "国内节假日＝A 股休市缺口；外盘节假日＝美股/英股/德股/法股休市，A 股当日照常交易",
                    ],
                }
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                payload["holiday"] = {"error": str(e)}
        # 限价买入：0 笔时把区间价格区间摆出来，避免"是不是坏了"的误解
        if strategy == "limit_buy" and res.metrics.get("trades", 0) == 0:
            try:
                x_price = float(pp.get("buy_price", 0) or 0)
            except (TypeError, ValueError):
                x_price = 0.0
            if x_price > 0:
                payload["warn"] = (
                    f"X={x_price:g} 在本区间没有成交：区间最低 {float(df['low'].min()):.2f}"
                    f" / 最高 {float(df['high'].max()):.2f}。限价买入是常驻挂单，价格盘中扫到 X 才成交。")
        return jsonify(payload)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"回测失败：{e}"}), 200


# ------------------------------------------------------------------ 参数寻优
@app.route("/api/optimize", methods=["POST"])
def api_optimize():
    p = request.get_json(silent=True) or {}
    code = str(p.get("code", "")).strip()
    strategy = p.get("strategy", "ma_cross")
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    grid = p.get("grid") or {}
    metric = p.get("metric", "sharpe")
    try:
        spec = {x["key"]: x for x in st.STRATEGIES[strategy]["params"]}
        keys, values = [], []
        for k, arr in grid.items():
            if k not in spec or not arr:
                continue
            vals = []
            for v in arr:
                try:
                    vals.append(int(float(v)) if spec[k]["type"] == "int" else float(v))
                except (TypeError, ValueError):
                    pass
            if vals:
                keys.append(k)
                values.append(sorted(set(vals)))
        combos = list(itertools.product(*values)) if keys else [()]
        if len(combos) > 144:
            return jsonify({"error": f"组合数 {len(combos)} 过多，请缩小范围（上限 144）"}), 200

        df = ds.get_kline(code, start, end, adjust=p.get("adjust", "qfq"))
        if df is None or df.empty or len(df) < 60:
            return jsonify({"error": "样本不足"}), 200
        name = resolve_name(df, code)
        costs = build_costs(p)
        cash = float(p.get("cash", 200000))

        rows = []
        best = None
        for combo in combos:
            params = dict(zip(keys, combo))
            try:
                rp = st.resolve_params(df, strategy, {**(p.get("params") or {}), **params})
                # 出场参数可能也在网格里，逐组重建 Risk
                risk = build_risk(p, strategy, rp)
                r = run_strategy(df, strategy, rp, cash=cash, costs=costs, risk=risk,
                                 code=code, name=name, light=True,
                                 fixed=bool(p.get("fixed")))
                m = r.metrics
                if "error" in m:
                    continue
                raw = m.get(metric, m.get("sharpe", 0))
                row = {**{k: params[k] for k in keys},
                       "total_return": m["total_return"], "cagr": m["cagr"],
                       "sharpe": m["sharpe"], "max_dd": m["max_dd"],
                       "calmar": m["calmar"], "win_rate": m["win_rate"],
                       "trades": m["trades"], "score": raw}
                rows.append(row)
                if best is None or (raw is not None and raw > best["score"]):
                    best = row
            except Exception:  # noqa: BLE001
                continue
        rows.sort(key=lambda x: (x["score"] is not None, x["score"]), reverse=True)
        return jsonify({"rows": rows[:120], "keys": keys, "best": best,
                        "metric": metric, "combos": len(rows), "name": name,
                        "strategy_name": st.STRATEGIES[strategy]["name"]})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"寻优失败：{e}"}), 200


# ------------------------------------------------------------------ 批量扫描
def _scan_worker(job_id: str, codes: list[dict], strategy: str, params: dict,
                 start: str, end: str, cash: float, costs: eng.Costs,
                 risk: eng.Risk, adjust: str) -> None:
    job = SCAN_JOBS[job_id]
    rows = []
    total = len(codes)
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)  # 错峰，降低被限流概率
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 60:
                raise ValueError("样本不足")
            nm = resolve_name(df, code) or name
            rp = st.resolve_params(df, strategy, params)
            # 限价买入的挂单价 X=0 时按每只自己的首日收盘价定，风控要逐只重建
            risk_i = risk
            if "limit_price" in (st.STRATEGIES[strategy].get("risk") or {}):
                risk_i = eng.Risk(**{**risk.__dict__,
                                     "limit_price": float(rp.get("buy_price", 0) or 0)})
            r = run_strategy(df, strategy, rp, cash=cash, costs=costs, risk=risk_i,
                             code=code, name=nm, light=True)
            m = r.metrics
            if "error" in m:
                raise ValueError(m["error"])
            m.update({"code": code, "name": nm,
                      "last": round(float(df["close"].iloc[-1]), 2)})
            return m
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for res in ex.map(work, codes):
            rows.append(res)

    ok = [r for r in rows if "error" not in r]
    ok.sort(key=lambda x: x.get("sharpe", -99), reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/scan", methods=["POST"])
def api_scan():
    p = request.get_json(silent=True) or {}
    strategy = p.get("strategy", "ma_cross")
    source = p.get("source", "pool")
    n = int(p.get("n", 50))
    board = p.get("board", "all")
    start = p.get("start") or default_start(900)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        SCAN_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "strategy": st.STRATEGIES[strategy]["name"], "params": p.get("params") or {},
        }
        t = threading.Thread(target=_scan_worker, daemon=True, args=(
            job_id, items, strategy, p.get("params") or {}, start, end,
            float(p.get("cash", 200000)), build_costs(p),
            build_risk(p, strategy, p.get("params")),
            p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"扫描启动失败：{e}"}), 200


@app.route("/api/scan/status")
def api_scan_status():
    job_id = request.args.get("id", "")
    job = SCAN_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "strategy", "params")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ---------------------------------------------------------------- 所属行业（名称旁标行业）
_IND_CACHE: dict = {"ts": 0.0, "map": {}}


def _industry_map() -> dict:
    """{code: 行业}，来自全市场快照的 f100（东财行业）；快照取不到就返回空表，不猜。"""
    now = time.time()
    if _IND_CACHE["map"] and now - _IND_CACHE["ts"] < 120:
        return _IND_CACHE["map"]
    try:
        m = {s["code"]: (s.get("industry") or "") for s in ds.get_snapshot()}
    except Exception:  # noqa: BLE001
        m = {}
    m = {c: i for c, i in m.items() if i}
    # 东财 clist 被限流时快照只剩第一页（100 只），行业标签会全空；
    # 本地还有一份新浪行业表（约 3000 只），先拿它把缺的补上，别让列表裸着。
    if len(m) < 1000:
        try:
            for c, ind in mf.industry_map().items():
                if ind:
                    m.setdefault(c, ind)
        except Exception:  # noqa: BLE001
            pass
    if m:
        _IND_CACHE["ts"] = now
        _IND_CACHE["map"] = m
    return m


def _with_industry(obj, imap=None):
    """递归给响应里每个 {code, name} 行补 industry（所属行业）与 stage（产业链三段）。

    industry 已有值不覆盖；stage 由 industry 现算（原材料 / 生产 / 销售或服务）。
    """
    if imap is None:
        imap = _industry_map()
    if isinstance(obj, dict):
        c = obj.get("code")
        if isinstance(c, str) and len(c) == 6 and c.isdigit():
            ind = obj.get("industry")
            if ind is None:
                ind = imap.get(c, "")
                obj["industry"] = ind
            if "stage" not in obj:
                obj["stage"] = chain.stage_of(ind)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _with_industry(v, imap)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                _with_industry(v, imap)
    return obj


# ------------------------------------------------------------------ 涨跌频率排行
def _local_kline_pool(adjust: str = "qfq") -> list[dict]:
    """本地缓存里的全部标的（完全不联网）：只有本地真有 K 线缓存的票才进池。

    名称直接从 CSV 尾部那根取（补数据时会写 name 列），取不到的留空、前端只显示代码。
    为什么需要它：东财快照单独挂掉时「按市值取前 N」只能拿到第一页 100 只，
    而批量类策略真正能跑的票本来就要求「本地有缓存」——直接按缓存清单出池更准也更稳。
    """
    suffix = f"_{adjust}.csv"
    out: list[dict] = []
    try:
        names = os.listdir(ds.KLINE_DIR)
    except Exception:  # noqa: BLE001
        return out
    for fn in sorted(names):
        if not fn.endswith(suffix) or fn.startswith(("idx_", "_")):
            continue
        code = fn[: -len(suffix)]
        if not (len(code) == 6 and code.isdigit()):
            continue
        nm = ""
        try:
            nm = ds.name_cache_get(code)          # 本地名册优先（6000 条，不走网络）
        except Exception:  # noqa: BLE001
            nm = ""
        if not nm:
            try:
                nm = tsy._tail_name(os.path.join(ds.KLINE_DIR, fn))
            except Exception:  # noqa: BLE001
                nm = ""
        out.append({"code": code, "name": nm})
    return out


def _pick_items(p: dict) -> list[dict]:
    """按前端选择的来源（市值前 N / 自选 / 手输 / 命名股票池）取标的清单。"""
    source = p.get("source", "pool")
    if source == "watchlist":
        return load_watch()
    if source.startswith("pool:"):
        return get_pool(source.split(":", 1)[1])
    if source == "manual":
        raw = [c.strip() for c in str(p.get("codes", "")).replace("，", ",").split(",") if c.strip()]
        snap = {s["code"]: s["name"] for s in ds.get_snapshot()}
        return [{"code": c, "name": snap.get(c, "")} for c in raw]
    rows = ds.market_pool(n=int(p.get("n", 50)), board=p.get("board", "all"))
    return [{"code": r["code"], "name": r["name"]} for r in rows]


def _swing_worker(job_id: str, codes: list[dict], start: str, end: str,
                  up_pct: float, down_pct: float, adjust: str) -> None:
    job = SWING_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            close = df["close"].astype(float)
            pct = close.pct_change().dropna() * 100.0
            days = int(len(pct))
            up = int((pct >= up_pct - 1e-9).sum())
            dn = int((pct <= -down_pct + 1e-9).sum())
            return {
                "code": code, "name": nm, "last": round(float(close.iloc[-1]), 2),
                "days": days, "up": up, "down": dn, "total": up + dn,
                "up_freq": round(up / days * 100, 2) if days else 0.0,
                "down_freq": round(dn / days * 100, 2) if days else 0.0,
                "total_freq": round((up + dn) / days * 100, 2) if days else 0.0,
                "range_ret": round((float(close.iloc[-1]) / float(close.iloc[0]) - 1) * 100, 2),
                "start": str(df["date"].iloc[0]), "end": str(df["date"].iloc[-1]),
            }
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    key = job.get("sort") if job.get("sort") in ("up", "down") else "total"
    ok.sort(key=lambda x: (x[key], x["total_freq"]), reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/swing", methods=["POST"])
def api_swing():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(250)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        def _num(v, dflt=3.0):
            return float(dflt if v is None or v == "" else v)

        up_pct = _num(p.get("up_pct"))
        down_pct = _num(p.get("down_pct"))
        if not (0.1 <= up_pct <= 100 and 0.1 <= down_pct <= 100):
            return jsonify({"error": "涨跌幅阈值需在 0.1%~100% 之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        SWING_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "up_pct": up_pct, "down_pct": down_pct,
            "sort": p.get("sort", "total"), "start_date": start, "end_date": end,
            "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_swing_worker, daemon=True, args=(
            job_id, items, start, end, up_pct, down_pct, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"扫描启动失败：{e}"}), 200


@app.route("/api/swing/status")
def api_swing_status():
    job_id = request.args.get("id", "")
    job = SWING_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "up_pct", "down_pct", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 峰谷极值频率
def _extreme_worker(job_id: str, codes: list[dict], start: str, end: str,
                    swing_pct: float, adjust: str) -> None:
    job = EXTREME_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = ext.analyze(df, swing_pct)
            return {
                "code": code, "name": nm, "last": r["last"], "days": r["days"],
                "peaks": r["peaks"], "troughs": r["troughs"], "total": r["total"],
                "freq_pct": r["freq_pct"], "per_year": r["per_year"],
                "avg_up_amp": r["avg_up_amp"], "avg_down_amp": r["avg_down_amp"],
                "avg_up_leg": r["avg_up_leg"], "avg_down_leg": r["avg_down_leg"],
                "avg_lag": r["avg_lag"], "range_ret": r["range_ret"],
                "start": r["start"], "end": r["end"],
            }
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    key = job.get("sort")
    if key not in ("peaks", "troughs", "per_year", "amp"):
        key = "total"
    if key == "amp":
        # 按平均振幅排：取上下两段振幅的均值，缺失的当 0
        def _ampavg(x):
            v = [a for a in (x["avg_up_amp"], x["avg_down_amp"]) if a is not None]
            return sum(v) / len(v) if v else 0.0
        ok.sort(key=lambda x: (_ampavg(x), x["total"]), reverse=True)
    else:
        ok.sort(key=lambda x: (x[key] or 0, x["total"]), reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/extremes", methods=["POST"])
def api_extremes():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw = p.get("swing_pct", 5)
        swing_pct = float(5 if raw is None or raw == "" else raw)
        if not (0.5 <= swing_pct <= 50):
            return jsonify({"error": "反转幅度 p% 需在 0.5%~50% 之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        EXTREME_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "swing_pct": swing_pct, "sort": p.get("sort", "total"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_extreme_worker, daemon=True, args=(
            job_id, items, start, end, swing_pct, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/extremes/status")
def api_extremes_status():
    job_id = request.args.get("id", "")
    job = EXTREME_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "swing_pct", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 连涨连跌统计
def _streak_worker(job_id: str, codes: list[dict], start: str, end: str,
                   recent_n: int, adjust: str) -> None:
    job = STREAK_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = stk.analyze(df, recent_n)
            out = {k: v for k, v in r.items() if k != "series"}
            out.update({"code": code, "name": nm})
            return out
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    key = job.get("sort") or "runs"
    if key not in ("runs", "avg_up_len", "avg_down_len", "max_up_len",
                   "max_down_len", "recent_runs", "cur_days", "up_share", "range_ret"):
        key = "runs"
    if key == "recent_runs":
        ok.sort(key=lambda x: (x["recent_up_runs"] + x["recent_down_runs"], x["runs"]),
                reverse=True)
    else:
        ok.sort(key=lambda x: (x.get(key) or 0, x["runs"]), reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/streak", methods=["POST"])
def api_streak():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw = p.get("recent_n", 60)
        recent_n = int(60 if raw is None or raw == "" else raw)
        if not (5 <= recent_n <= 500):
            return jsonify({"error": "近期窗口需在 5~500 个交易日之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        STREAK_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "recent_n": recent_n, "sort": p.get("sort", "runs"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_streak_worker, daemon=True, args=(
            job_id, items, start, end, recent_n, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/streak/status")
def api_streak_status():
    job_id = request.args.get("id", "")
    job = STREAK_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "recent_n", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 波动频率排行
def _vol_worker(job_id: str, codes: list[dict], start: str, end: str,
                thr: float, adjust: str) -> None:
    job = VOL_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = vol.analyze(df, thr)
            r.update({"code": code, "name": nm})
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    key = job.get("sort") or "freq_pct"
    if key not in ("freq_pct", "amp_avg", "atr_pct", "ann_vol", "vol_days"):
        key = "freq_pct"
    ok.sort(key=lambda x: (x.get(key) or 0, x["freq_pct"]), reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/vol", methods=["POST"])
def api_vol():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(250)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw = p.get("thr", 3)
        thr = float(3 if raw is None or raw == "" else raw)
        if not (0.1 <= thr <= 30):
            return jsonify({"error": "波动阈值需在 0.1%~30% 之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        VOL_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "thr": thr, "sort": p.get("sort", "freq_pct"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_vol_worker, daemon=True, args=(
            job_id, items, start, end, thr, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/vol/status")
def api_vol_status():
    job_id = request.args.get("id", "")
    job = VOL_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "thr", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 波段收益排行
def _profit_worker(job_id: str, codes: list[dict], start: str, end: str,
                   pct: float, cost: float, adjust: str) -> None:
    job = PROFIT_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = sp.analyze(df, pct, cost)
            out = {k: v for k, v in r.items() if k != "series"}
            out.update({"code": code, "name": nm})
            return out
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    key = job.get("sort") or "real_ret"
    if key not in ("real_ret", "ideal_ret", "edge", "avg_trade", "hold_ret", "trades"):
        key = "real_ret"
    ok.sort(key=lambda x: (x.get(key) if x.get(key) is not None else -1e9, x["real_ret"]),
            reverse=True)
    job["results"] = ok
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/profit", methods=["POST"])
def api_profit():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw = p.get("pct", 5)
        pct = float(5 if raw is None or raw == "" else raw)
        if not (0.5 <= pct <= 50):
            return jsonify({"error": "反转幅度 p% 需在 0.5%~50% 之间"}), 200
        raw = p.get("cost", 0.12)
        cost = float(0.12 if raw is None or raw == "" else raw)
        if not (0 <= cost <= 3):
            return jsonify({"error": "双边成本需在 0%~3% 之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        PROFIT_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "pct": pct, "cost": cost, "sort": p.get("sort", "real_ret"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_profit_worker, daemon=True, args=(
            job_id, items, start, end, pct, cost, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/profit/status")
def api_profit_status():
    job_id = request.args.get("id", "")
    job = PROFIT_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "pct", "cost", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 跌幅排行
def _loss_worker(job_id: str, codes: list[dict], start: str, end: str,
                 min_drop: float, adjust: str) -> None:
    job = LOSS_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = ls.analyze(df, min_drop)
            r.update({"code": code, "name": nm})
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    kept = [r for r in ok if ls.passes(r, min_drop)]
    key = job.get("sort") or "ret"
    if key not in ("ret", "max_dd", "worst_day", "worst_week5",
                   "max_consec_down", "down_ratio", "cur_dd"):
        key = "ret"
    # 这些指标都是「越负越惨」，最惨排最前 → 升序
    kept.sort(key=lambda x: (x.get(key) if x.get(key) is not None else 0, x["ret"]))
    job["results"] = kept
    job["all"] = [{"code": r["code"], "name": r["name"]} for r in ok]  # 供「排除后剩余」用
    job["filtered_out"] = len(ok) - len(kept)
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/loss", methods=["POST"])
def api_loss():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(250)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw = p.get("min_drop", 0)
        min_drop = float(0 if raw is None or raw == "" else raw)
        if not (0 <= min_drop <= 95):
            return jsonify({"error": "跌幅门槛需在 0%~95% 之间"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        LOSS_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [], "filtered_out": 0,
            "min_drop": min_drop, "sort": p.get("sort", "ret"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_loss_worker, daemon=True, args=(
            job_id, items, start, end, min_drop, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/loss/status")
def api_loss_status():
    job_id = request.args.get("id", "")
    job = LOSS_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "min_drop", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["filtered_out"] = job.get("filtered_out", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 波段腿（涨够 x% / 跌够 y%）
def _legs_worker(job_id: str, codes: list[dict], start: str, end: str,
                 x: float, y: float, z: float, min_hits: int, adjust: str) -> None:
    job = LEGS_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            r = lg.analyze(df, x=x, y=y, z=z)
            r.update({"code": code, "name": resolve_name(df, code) or name})
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    kept = [r for r in ok if lg.passes(r, min_hits)]
    key = job.get("sort") or "hit_total"
    if key not in lg.SORTS:
        key = "hit_total"
    asc = key in ("max_down", "avg_hit_down")   # 跌幅类指标越小（跌越狠）越靠前
    kept.sort(key=lambda r: (r.get("hit_total") or 0, r.get("range_ret") or 0), reverse=True)
    kept.sort(key=lambda r: (r.get(key) if r.get(key) is not None else (1e9 if asc else -1e9)),
              reverse=not asc)
    job["results"] = kept
    job["all"] = [{"code": r["code"], "name": r["name"]} for r in ok]
    job["filtered_out"] = len(ok) - len(kept)
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/legs", methods=["POST"])
def api_legs():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        def _num(v, dflt):
            return float(dflt if v is None or v == "" else v)

        x = _num(p.get("x"), 5.0)
        y = _num(p.get("y"), 5.0)
        z = _num(p.get("z"), 3.0)
        if not (0.1 <= x <= 500):
            return jsonify({"error": "达标涨幅 x% 需在 0.1%~500% 之间"}), 200
        if not (0.1 <= y <= 500):
            return jsonify({"error": "达标跌幅 y% 需在 0.1%~500% 之间"}), 200
        if not (0.1 <= z <= 90):
            return jsonify({"error": "合并阈值 z% 需在 0.1%~90% 之间（太小会把每天都切一段）"}), 200
        min_hits = int(_num(p.get("min_hits"), 0))
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        LEGS_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [], "filtered_out": 0,
            "x": x, "y": y, "z": z, "min_hits": min_hits,
            "sort": p.get("sort", "hit_total"),
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_legs_worker, daemon=True, args=(
            job_id, items, start, end, x, y, z, min_hits, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items)})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


# ------------------------------------------------------------------ 批量好运股（抽签同口径）
def _luck_worker(job_id: str, items: list[dict], month: int, day: int, x: int, y: int,
                 min_years: int, this_year: int, adjust: str) -> None:
    """全池逐只跑抽签：前 x 天买入、后 y 天卖出，按历史同历窗口统计。

    只读本地缓存里的 date/close 两列（抽签本身也只用这两列），
    所以不吃网络、不与「补最新」抢数据源；本地没缓存的票直接记失败、不联网。
    """
    job = LUCK_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            path = os.path.join(ds.KLINE_DIR, f"{code}_{adjust}.csv")
            if not os.path.exists(path):
                return {"code": code, "name": name, "ok": False,
                        "msg": "本地没有这只票的缓存，先去行情页补一次数据"}
            df = lk.read_close(path)
            if df is None:
                return {"code": code, "name": name, "ok": False, "msg": "本地缓存读不出来"}
            r = lk.analyze(df, month, day, x, y, this_year)
            r.update({"code": code, "name": name})
            if r.get("ok"):
                r["good"] = lk.is_good(r, min_years=min_years)
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "ok": False, "msg": str(e)[:120]}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(work, items):
            rows.append(r)

    ok = [r for r in rows if r.get("ok")]
    job["all_rows"] = lk.rank(ok, job.get("sort") or "median", min_years)
    job["goods"] = [r for r in job["all_rows"] if r.get("good")]
    job["results"] = job["goods"] if job.get("only_good") else job["all_rows"]
    job["failed"] = [r for r in rows if not r.get("ok")]
    job["ok_count"] = len(ok)
    job["good_count"] = len(job["goods"])
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/luck", methods=["POST"])
def api_luck():
    """批量「好运股」：把抽签（前 x 天买入、后 y 天卖出）跑遍整池，按历史中位数排行。

    参数：x（默认 0）、y（默认 3）、md（覆盖月日，默认今天）、min_years（默认 5）、
          only_good（默认 true，只回好运股）、sort（median/avg/win/best/worst/n/sign）、
          source / n / board / codes（股票池）、adjust（默认 qfq）。
    """
    p = request.get_json(silent=True) or {}
    try:
        x = max(0, min(int(float(p.get("x", 0) or 0)), 20))
        y = max(0, min(int(float(p.get("y", 3) or 3)), 20))
    except (TypeError, ValueError):
        return jsonify({"error": "x / y 只能是整数天数"}), 200
    if x + y < 1:
        return jsonify({"error": "x 和 y 不能同时为 0（同一天买同一天卖，收益恒等于 0）"}), 200
    try:
        min_years = max(1, min(int(float(p.get("min_years", 5) or 5)), 30))
    except (TypeError, ValueError):
        min_years = 5

    today = datetime.now()
    month, day = today.month, today.day
    md = str(p.get("md") or "").strip()
    if md:
        try:
            mm, dd = md.split("-")[:2]
            month, day = int(mm), int(dd)
            if not (1 <= month <= 12 and 1 <= day <= 31):
                month, day = today.month, today.day
        except Exception:  # noqa: BLE001
            pass

    try:
        src = str(p.get("source") or "")
        # 默认扫「本地缓存全池」：这个策略本来就只吃本地 CSV，不依赖行情快照；
        # 明确要自选股 / 手输 / 命名池时才按那些来源取。
        if src in ("watchlist", "manual") or src.startswith("pool:"):
            items = _pick_items(p)
        else:
            items = _local_kline_pool(p.get("adjust", "qfq"))
        if not items:
            return jsonify({"error": "本地一只票的缓存都没有，先去行情页补一次数据"}), 200
        job_id = uuid.uuid4().hex[:12]
        LUCK_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "all_rows": [], "goods": [], "failed": [],
            "ok_count": 0, "good_count": 0,
            "x": x, "y": y, "md": f"{month:02d}-{day:02d}", "min_years": min_years,
            "only_good": bool(p.get("only_good", True)),
            "sort": str(p.get("sort") or "median"),
            "adjust": p.get("adjust", "qfq"), "year": today.year,
        }
        t = threading.Thread(target=_luck_worker, daemon=True, args=(
            job_id, items, month, day, x, y, min_years, today.year, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items), "x": x, "y": y,
                        "md": f"{month:02d}-{day:02d}"})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/luck/status")
def api_luck_status():
    job_id = request.args.get("id", "")
    job = LUCK_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "x", "y", "md", "min_years", "only_good", "sort",
                               "year", "ok_count", "good_count")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["goods"] = job["goods"][:50]
        out["goods_count"] = job.get("good_count", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("msg", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 连跌后反弹（x 连跌 → 后 y 天）
def _dive_worker(job_id: str, items: list[dict], x: int, y: int, min_hits: int,
                 start: str, end: str, adjust: str, min_drop: float = 0.0,
                 no_overlap: bool = True) -> None:
    """全池逐只找「连续 x 天下跌且累计跌超 min_drop%」，统计紧接 y 天的涨跌幅。

    只读本地缓存 date/close 两列，不联网；本地没缓存的票记失败、不去补。
    顺带汇总全池所有信号的收益分布（基准），用来判断单只票是不是真的比平均强。
    """
    import numpy as np

    job = DIVE_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]
    all_holds: list[float] = []

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            path = os.path.join(ds.KLINE_DIR, f"{code}_{adjust}.csv")
            if not os.path.exists(path):
                return {"code": code, "name": name, "ok": False,
                        "msg": "本地没有这只票的缓存，先去行情页补一次数据"}
            df = dv.read_close(path)
            if df is None:
                return {"code": code, "name": name, "ok": False, "msg": "本地缓存读不出来"}
            r = dv.analyze(df, x, y, start or None, end or None, min_drop=min_drop,
                           no_overlap=no_overlap)
            r.update({"code": code, "name": name})
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "ok": False, "msg": str(e)[:120]}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(work, items):
            h = r.pop("_holds", None)
            if h:
                all_holds.extend(h)
            rows.append(r)

    ok = [r for r in rows if r.get("ok")]
    job["results"] = dv.rank(ok, job.get("sort") or "median", min_hits)
    job["failed"] = [r for r in rows if not r.get("ok")]
    job["ok_count"] = len(ok)
    job["sig_total"] = sum(r.get("n", 0) for r in ok)
    job["drop_skip_total"] = sum(r.get("drop_skip", 0) or 0 for r in ok)
    job["overlap_skip_total"] = sum(r.get("overlap_skip", 0) or 0 for r in ok)
    if all_holds:
        arr = np.asarray(all_holds, dtype="float64")
        job["base_median"] = round(float(np.median(arr)), 2)
        job["base_avg"] = round(float(arr.mean()), 2)
        job["base_win"] = round(float((arr > 0).mean() * 100.0), 2)
        job["base_down_rate"] = round(float((arr < 0).mean() * 100.0), 2)
        job["base_deep_down_rate"] = round(float((arr <= -3.0).mean() * 100.0), 2)
    else:
        job["base_median"] = job["base_avg"] = job["base_win"] = None
        job["base_down_rate"] = job["base_deep_down_rate"] = None
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/dive", methods=["POST"])
def api_dive():
    """连跌后反弹：扫全池找「连续 x 天下跌且累计跌超 min_drop%」的信号，统计紧接 y 天的涨跌幅。

    参数：x（连跌天数，默认 3）、y（持有天数，默认 3）、min_drop（累计跌幅门槛 n%，默认 5，0＝不筛）、
          min_hits（信号次数下限，默认 20）、
          sort（median/avg/win/best/worst/n/drop）、start / end（只看信号日，可留空=全历史）、
          source / n / board / codes（股票池，默认扫本地缓存全池）、adjust（默认 qfq）。
    """
    p = request.get_json(silent=True) or {}
    try:
        x = max(1, min(int(float(p.get("x", 3) or 3)), 20))
        y = max(1, min(int(float(p.get("y", 3) or 3)), 60))
    except (TypeError, ValueError):
        return jsonify({"error": "x / y 只能是整数天数"}), 200
    try:
        min_drop = max(0.0, min(float(p.get("min_drop", 5) or 0), 50.0))
    except (TypeError, ValueError):
        return jsonify({"error": "累计跌幅 n% 只能是数字（0~50）"}), 200
    try:
        min_hits = max(1, min(int(float(p.get("min_hits", 20) or 20)), 1000))
    except (TypeError, ValueError):
        min_hits = 20
    start = str(p.get("start") or "").strip()
    end = str(p.get("end") or "").strip()
    # 不重叠默认开：同一段下跌只算一次，避免重叠样本把胜率摊成「总在反弹」
    no_overlap = bool(p.get("no_overlap", True))

    try:
        src = str(p.get("source") or "")
        if src in ("watchlist", "manual") or src.startswith("pool:"):
            items = _pick_items(p)
        else:
            items = _local_kline_pool(p.get("adjust", "qfq"))
        if not items:
            return jsonify({"error": "本地一只票的缓存都没有，先去行情页补一次数据"}), 200
        job_id = uuid.uuid4().hex[:12]
        DIVE_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [],
            "ok_count": 0, "sig_total": 0, "drop_skip_total": 0, "overlap_skip_total": 0,
            "base_median": None, "base_avg": None, "base_win": None,
            "base_down_rate": None, "base_deep_down_rate": None,
            "x": x, "y": y, "min_drop": min_drop, "min_hits": min_hits,
            "no_overlap": no_overlap,
            "start_date": start, "end_date": end,
            "sort": str(p.get("sort") or "median"),
            "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_dive_worker, daemon=True, args=(
            job_id, items, x, y, min_hits, start, end, p.get("adjust", "qfq"), min_drop,
            no_overlap))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items), "x": x, "y": y,
                        "min_drop": min_drop, "no_overlap": no_overlap,
                        "start": start, "end": end})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/dive/status")
def api_dive_status():
    job_id = request.args.get("id", "")
    job = DIVE_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started", "x", "y",
                               "min_drop", "min_hits", "sort", "start_date", "end_date",
                               "no_overlap", "ok_count", "sig_total", "drop_skip_total",
                               "overlap_skip_total", "base_median", "base_avg", "base_win",
                               "base_down_rate", "base_deep_down_rate")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("msg", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


@app.route("/api/probe")
def api_probe():
    """单票「策略体检」：把批量选股那批策略统一成「事件 → 后 n 天收益」，给历史分布与最好/最坏走势。

    参数：code（必填，6 位代码或本地库里的股票名）、n（未来交易日数，默认 10，1~60）、
          md（覆盖月日，默认今天，只影响「同历窗口」那一行）、adjust（默认 qfq）。

    只读本地 date/close 两列，不联网、不需要后台任务（单票约 40ms）。
    """
    code = (request.args.get("code") or "").strip()
    if not code:
        return jsonify({"error": "缺少代码"}), 200
    try:
        n = max(1, min(int(float(request.args.get("n", 10) or 10)), 60))
    except (TypeError, ValueError):
        n = 10
    adjust = request.args.get("adjust", "qfq")

    today = datetime.now()
    month, day = today.month, today.day
    md = str(request.args.get("md") or "").strip()
    if md:
        try:
            mm, dd = md.split("-")[:2]
            month, day = int(mm), int(dd)
            if not (1 <= month <= 12 and 1 <= day <= 31):
                month, day = today.month, today.day
        except Exception:  # noqa: BLE001
            pass

    # 只认 6 位数字；不是就按名称在本地股票库里找（自选股传的都是代码，这只是兜底）
    if not (len(code) == 6 and code.isdigit()):
        hit = ""
        try:
            for r in ds.local_universe():
                if r.get("name") == code:
                    hit = r["code"]
                    break
        except Exception:  # noqa: BLE001
            hit = ""
        if not hit:
            return jsonify({"error": f"认不出「{code}」：请输入 6 位代码，或本地库里的股票名"}), 200
        code = hit

    path = os.path.join(ds.KLINE_DIR, f"{code}_{adjust}.csv")
    if not os.path.exists(path):
        return jsonify({"error": f"{code} 本地没有 K 线缓存，先去行情页补一次数据"}), 200
    try:
        df = pb.read_ohlc(path)
        if df is None:
            return jsonify({"error": f"{code} 的本地缓存读不出来"}), 200
        res = pb.analyze(df, n, month, day, today.year)
        if not res.get("ok"):
            return jsonify({"error": res.get("msg") or "算不了"}), 200
        name = ""
        try:
            name = ds.name_cache_get(code)
        except Exception:  # noqa: BLE001
            name = ""
        res.update({"code": code, "name": name, "adjust": adjust})
        return jsonify(_with_industry(res))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"体检失败：{e}"}), 200


@app.route("/api/legs/status")
def api_legs_status():
    job_id = request.args.get("id", "")
    job = LEGS_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "x", "y", "z", "min_hits", "sort",
                               "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["filtered_out"] = job.get("filtered_out", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 板块资金流向 / 板块月度排行
@app.route("/api/sector/flow")
def api_sector_flow():
    kind = (request.args.get("kind") or "hy").lower()
    try:
        min_stocks = int(float(request.args.get("min_stocks") or 0))
    except Exception:  # noqa: BLE001
        min_stocks = 0
    sort = request.args.get("sort") or "main_net"
    q = (request.args.get("q") or "").strip()
    try:
        limit = int(request.args.get("limit") or 0)
    except Exception:  # noqa: BLE001
        limit = 0
    try:
        return jsonify(sec.flow_payload(kind=kind, min_stocks=min_stocks, sort=sort, q=q, limit=limit))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"板块资金流读取失败：{e}"}), 200


@app.route("/api/sector/of-stocks")
def api_sector_of_stocks():
    q = (request.args.get("q") or "").strip()
    bf = (request.args.get("filter") or "all").strip()
    if bf not in sec.BOARD_FILTERS:
        bf = "all"
    if not q:
        return jsonify({"error": "请输入股票代码或名称，多只用逗号 / 空格分隔"})
    try:
        return jsonify(sec.of_stocks(q, bf))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"个股板块读取失败：{e}"}), 200


def _sector_monthly_worker(job_id: str, months: int, min_stocks: int, adjust: str) -> None:
    job = SECTOR_JOBS[job_id]

    def progress(done, total):
        job["done"] = done
        job["total"] = total

    try:
        res = sec.local_monthly(months=months, min_stocks=min_stocks,
                                adjust=adjust, progress=progress)
        job["months"] = res["months"]
        job["rows"] = res["rows"]
        job["by_month"] = res["by_month"]
        job["cached"] = res.get("cached", False)
        job["stocks_scanned"] = res.get("stocks_scanned")
        job["source"] = res.get("source")
        job["status"] = "done"
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        job["status"] = "error"
        job["error"] = str(e)
    finally:
        job["finished"] = now_str()


@app.route("/api/sector/monthly", methods=["POST"])
def api_sector_monthly():
    p = request.get_json(silent=True) or {}
    try:
        min_stocks = int(float(p.get("min_stocks") or 5))
    except Exception:  # noqa: BLE001
        min_stocks = 5
    try:
        months = int(float(p.get("months") or 12))
    except Exception:  # noqa: BLE001
        months = 12
    months = max(3, min(36, months))
    adjust = str(p.get("adjust") or "qfq")
    if adjust not in ("qfq", "hfq", "none"):
        adjust = "qfq"
    job_id = uuid.uuid4().hex[:12]
    SECTOR_JOBS[job_id] = {
        "id": job_id, "status": "running", "done": 0, "total": 0,
        "started": now_str(), "min_stocks": min_stocks, "months_n": months, "adjust": adjust,
        "rows": [], "by_month": {}, "months": [],
    }
    threading.Thread(target=_sector_monthly_worker, daemon=True,
                     args=(job_id, months, min_stocks, adjust)).start()
    return jsonify({"job_id": job_id, "months": months, "min_stocks": min_stocks, "adjust": adjust})


@app.route("/api/sector/monthly/status")
def api_sector_monthly_status():
    job = SECTOR_JOBS.get(request.args.get("id", ""))
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job.get(k) for k in ("id", "status", "done", "total", "started",
                                   "min_stocks", "months_n", "adjust", "finished",
                                   "error", "cached", "stocks_scanned", "source")}
    if job["status"] == "done":
        rows = job["rows"]
        months = job["months"]
        out["months"] = months
        out["rows"] = rows
        out["by_month"] = job["by_month"]
        out["last_month"] = months[-1] if months else ""
        out["last_month_partial"] = bool(months) and months[-1] == datetime.now().strftime("%Y-%m")
        out["summaries"] = {}
        for wkey, mkey in (("w", "months"), ("eq", "months_eq"), ("cap", "months_cap")):
            cum_key = "cum" if wkey == "w" else f"cum_{wkey}"
            win_key = "win" if wkey == "w" else f"win_{wkey}"
            avg_key = "avg" if wkey == "w" else f"avg_{wkey}"
            have = [r for r in rows if r.get(cum_key) is not None]
            if not have:
                out["summaries"][wkey] = None
                continue
            best = max(have, key=lambda r: r[cum_key])
            worst = min(have, key=lambda r: r[cum_key])
            stab_pool = [r for r in rows if (r.get(win_key) is not None
                                             and r.get("n_months", 0) >= min(6, len(months)))]
            stable = max(stab_pool, key=lambda r: (r[win_key], r.get(avg_key) or -1e9), default=None)
            last = months[-1] if months else ""
            last_ranked = sorted([r for r in rows if (r.get(mkey) or {}).get(last) is not None],
                                 key=lambda r: r[mkey][last], reverse=True)
            vals = [(r.get(mkey) or {}).get(last) for r in rows]
            out["summaries"][wkey] = {
                "count": len(rows),
                "months": len(months),
                "best": {"name": best["name"], "cum": best[cum_key], "win": best.get(win_key)},
                "worst": {"name": worst["name"], "cum": worst[cum_key], "win": worst.get(win_key)},
                "stable": ({"name": stable["name"], "win": stable[win_key], "avg": stable.get(avg_key)}
                           if stable else None),
                "last": ({"name": last_ranked[0]["name"], "pct": last_ranked[0][mkey][last],
                          "up": len([v for v in vals if v is not None and v > 0]),
                          "down": len([v for v in vals if v is not None and v < 0])}
                         if last_ranked else None),
            }
        out["summary"] = out["summaries"].get("w")
    return jsonify(out)


# ------------------------------------------------------------------ 板块历史年度 / 月度资金流
@app.route("/api/sector/mf/meta")
def api_sector_mf_meta():
    """是否已有构建结果 + 行业映射覆盖度 + 当前构建状态。"""
    info = mf.industry_source()
    meta = mf.load()
    if not meta:
        return jsonify({"ready": False, "industry": info, "job": mf.status()})
    out = mf.summary(meta)
    out.update({"ready": True, "industry": info, "job": mf.status()})
    return jsonify(out)


@app.route("/api/sector/mf/build", methods=["POST"])
def api_sector_mf_build():
    return jsonify(mf.start_build())


@app.route("/api/sector/mf/status")
def api_sector_mf_status():
    st = mf.status()
    meta = mf.load()
    if meta:
        st["summary"] = mf.summary(meta)
    return jsonify(st)


@app.route("/api/sector/mf/series")
def api_sector_mf_series():
    meta = mf.load()
    if not meta:
        return jsonify({"error": "尚未构建，请先点「构建 / 更新」"})
    name = (request.args.get("name") or "").strip()
    view = (request.args.get("view") or "year").strip()
    if view not in ("year", "month", "cal"):
        view = "year"
    out = mf.series(meta, name, view)
    if request.args.get("matrix") in ("1", "true"):
        out["matrix"] = mf.month_matrix(meta, name)
    return jsonify(out)


@app.route("/api/sector/mf/rank")
def api_sector_mf_rank():
    meta = mf.load()
    if not meta:
        return jsonify({"error": "尚未构建，请先点「构建 / 更新」"})
    month = request.args.get("month")
    year = (request.args.get("year") or "").strip() or None
    by = (request.args.get("by") or "dir").strip()
    order = (request.args.get("order") or "desc").strip()
    try:
        top = max(5, min(120, int(float(request.args.get("top") or 30))))
    except Exception:  # noqa: BLE001
        top = 30
    try:
        mth = None if month in (None, "", "all") else max(1, min(12, int(float(month))))
    except Exception:  # noqa: BLE001
        mth = None
    return jsonify(mf.rank(meta, month=mth, year=year, by=by, top=top, order=order))


# ------------------------------------------------------------------ 近高点 / 远离底部
def _near_worker(job_id: str, codes: list[dict], start: str, end: str,
                 up_pct: float, down_pct: float, adjust: str) -> None:
    job = NEAR_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = nh.analyze(df)
            r.update({"code": code, "name": nm})
            return r
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    kept = [r for r in ok if nh.passes(r, up_pct, down_pct)]
    job["results"] = nh.sort_rows(kept, job.get("sort") or "rise")
    job["all"] = [{"code": r["code"], "name": r["name"]} for r in ok]
    job["filtered_out"] = len(ok) - len(kept)
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/nearhigh", methods=["POST"])
def api_nearhigh():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(250)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw_up = p.get("up_pct", 0)
        raw_dn = p.get("down_pct", 0)
        up_pct = float(0 if raw_up is None or raw_up == "" else raw_up)
        down_pct = float(0 if raw_dn is None or raw_dn == "" else raw_dn)
        if not (0 <= up_pct <= 500):
            return jsonify({"error": "距低点涨幅 x% 需在 0~500 之间"}), 200
        if not (0 <= down_pct <= 95):
            return jsonify({"error": "距高点跌幅 y% 需在 0~95 之间"}), 200
        sort = p.get("sort", "rise")
        if sort not in nh.SORT_KEYS:
            return jsonify({"error": "排序项不合法"}), 200
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200

        job_id = uuid.uuid4().hex[:12]
        NEAR_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "results": [], "failed": [], "filtered_out": 0,
            "up_pct": up_pct, "down_pct": down_pct, "sort": sort,
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_near_worker, daemon=True, args=(
            job_id, items, start, end, up_pct, down_pct, p.get("adjust", "qfq")))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items),
                        "up_pct": up_pct, "down_pct": down_pct, "sort": sort})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/nearhigh/status")
def api_nearhigh_status():
    job_id = request.args.get("id", "")
    job = NEAR_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "up_pct", "down_pct", "sort", "start_date", "end_date")}
    if job["status"] == "done":
        out["results"] = job["results"]
        out["filtered_out"] = job.get("filtered_out", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f.get("error", "")} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 节假日涨跌
def _holiday_worker(job_id: str, codes: list[dict], start: str, end: str,
                    pre_n: int, post_n: int, adjust: str,
                    include_fx: bool = True, markets: list[str] | None = None) -> None:
    job = HOLIDAY_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]
    markets = markets or list(fh.MARKETS)

    # 市场日历必须来自指数：个股停牌会在自己的序列里造出假缺口，用它找节会认错
    cal: list[str] = []
    try:
        idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
        if idx is not None and len(idx) > 30:
            cal = [str(x) for x in idx["date"].tolist()]
    except Exception:  # noqa: BLE001
        cal = []
    job["calendar_bars"] = len(cal)

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = hl.analyze(df, pre_n, post_n, calendar=cal or None)
            out = {"code": code, "name": nm, **r}
            if include_fx:
                # 同一个 df 顺手算出外盘假日那套（A 股照常开门 → 多一段「缺位期」）
                try:
                    out["fx"] = fh.analyze(df, pre_n, post_n, markets)
                except Exception as e:  # noqa: BLE001
                    out["fx"] = {"holidays": [], "missing": [f"外盘：{e}"]}
            return out
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    if include_fx:
        dom, fx = [], []
        for r in ok:
            fr = r.pop("fx", {"holidays": [], "missing": []})
            dom.append(r)
            fx.append({"code": r["code"], "name": r["name"], **fr})
            for m in fr.get("missing", []):
                r.setdefault("missing", []).append(m)
        ok = hl.merge_foreign(dom, fx)
    for r in ok:
        r["holiday_count"] = len(r["holidays"])
    job["per_stock"] = ok
    job["agg"] = hl.aggregate_all(ok, pre_n, post_n)
    job["overall"] = hl.overall_rank(ok)
    job["include_fx"] = include_fx
    job["markets"] = markets
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/holiday", methods=["POST"])
def api_holiday():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw_pre, raw_post = p.get("pre_n", 5), p.get("post_n", 5)
        pre_n = int(5 if raw_pre in (None, "") else raw_pre)
        post_n = int(5 if raw_post in (None, "") else raw_post)
    except (TypeError, ValueError):
        return jsonify({"error": "节前/节后天数需为整数"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    # 默认就把外盘假日并进来（同一个模式、同一份结果，不新增入口）
    raw_fx = p.get("include_foreign", True)
    include_fx = raw_fx not in (False, 0, "0", "false", "False", None)
    markets = _parse_markets(p.get("markets"))
    if not markets:
        return jsonify({"error": "外盘市场参数无法识别（可选 美股/英股/德股/法股 或 all/us/eu）"}), 200
    try:
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200
        job_id = uuid.uuid4().hex[:12]
        HOLIDAY_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "per_stock": [], "agg": [], "failed": [],
            "pre_n": pre_n, "post_n": post_n, "include_fx": include_fx, "markets": markets,
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
            "calendar_bars": 0,
        }
        t = threading.Thread(target=_holiday_worker, daemon=True, args=(
            job_id, items, start, end, pre_n, post_n, p.get("adjust", "qfq"),
            include_fx, markets))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items), "include_foreign": include_fx})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/holiday/status")
def api_holiday_status():
    job_id = request.args.get("id", "")
    job = HOLIDAY_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "pre_n", "post_n", "start_date", "end_date", "calendar_bars",
                               "include_fx", "markets")}
    if job["status"] == "done":
        out["per_stock"] = job["per_stock"]
        out["agg"] = job["agg"]
        out["overall"] = job.get("overall", [])
        out["event_count"] = len(job["agg"])
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f["error"]} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    out["markets"] = [fh.MARKET_NAMES[m] for m in (job.get("markets") or [])]
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 外盘节假日（美股/英股/德股/法股休市）
def _parse_markets(raw) -> list[str]:
    """markets 参数：all / us / eu / uk / de / fr（也接受 "us,uk" 逗号串）或 ["美","英"]。

    默认全部；**拼错的市场名返回空列表**，由调用方按"非法市场"报错——
    静默跑成全市场会让人以为筛选生效了，这种错必须显式暴露。
    """
    alias = {"us": ["美"], "usa": ["美"], "美股": ["美"],
             "uk": ["英"], "gb": ["英"], "英股": ["英"],
             "de": ["德"], "德股": ["德"], "fr": ["法"], "法股": ["法"],
             "eu": ["英", "德", "法"], "euu": ["英", "德", "法"],
             "欧洲": ["英", "德", "法"], "欧股": ["英", "德", "法"],
             "all": list(fh.MARKETS)}
    if isinstance(raw, list) and raw:
        return [m for m in fh.MARKETS if m in raw or fh.MARKET_NAMES[m] in raw]
    if isinstance(raw, str) and raw:
        parts = [p.strip().lower() for p in raw.replace("，", ",").split(",") if p.strip()]
        if len(parts) > 1:                      # "us,uk,de,fr" 这种串
            hit: list[str] = []
            for p in parts:
                for m in alias.get(p, []):
                    if m not in hit:
                        hit.append(m)
            return [m for m in fh.MARKETS if m in hit]
        low = parts[0] if parts else ""
        if low in alias:
            return alias[low]
        return [m for m in fh.MARKETS if m == raw or fh.MARKET_NAMES[m] == raw]
    return list(fh.MARKETS)


def _foreign_worker(job_id: str, codes: list[dict], start: str, end: str,
                    pre_n: int, post_n: int, adjust: str, markets: list[str]) -> None:
    job = FOREIGN_JOBS[job_id]
    rows: list[dict] = []
    lock = threading.Lock()
    done = [0]

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            r = fh.analyze(df, pre_n, post_n, markets)
            return {"code": code, "name": nm, **r}
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    for r in ok:
        r["holiday_count"] = len(r["holidays"])
    job["per_stock"] = ok
    job["agg"] = fh.aggregate(ok, pre_n, post_n)
    job["overall"] = fh.overall_rank(ok)
    job["failed"] = [r for r in rows if "error" in r]
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/foreign", methods=["POST"])
def api_foreign():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        raw_pre, raw_post = p.get("pre_n", 5), p.get("post_n", 5)
        pre_n = int(5 if raw_pre in (None, "") else raw_pre)
        post_n = int(5 if raw_post in (None, "") else raw_post)
    except (TypeError, ValueError):
        return jsonify({"error": "节前/节后天数需为整数"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    markets = _parse_markets(p.get("markets"))
    if not markets:
        return jsonify({"error": "市场参数不合法（all / us / eu 或 美英德法）"}), 200
    try:
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200
        job_id = uuid.uuid4().hex[:12]
        FOREIGN_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "per_stock": [], "agg": [], "failed": [],
            "pre_n": pre_n, "post_n": post_n, "markets": markets,
            "start_date": start, "end_date": end, "adjust": p.get("adjust", "qfq"),
        }
        t = threading.Thread(target=_foreign_worker, daemon=True, args=(
            job_id, items, start, end, pre_n, post_n, p.get("adjust", "qfq"), markets))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items),
                        "markets": [fh.MARKET_NAMES[m] for m in markets]})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/foreign/status")
def api_foreign_status():
    job_id = request.args.get("id", "")
    job = FOREIGN_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started",
                               "pre_n", "post_n", "start_date", "end_date")}
    out["markets"] = [fh.MARKET_NAMES[m] for m in job["markets"]]
    if job["status"] == "done":
        out["per_stock"] = job["per_stock"]
        out["agg"] = job["agg"]
        out["overall"] = job.get("overall", [])
        out["event_count"] = len(job["agg"])
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f["error"]} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 节假日 ±x% 命中排行
def _hit_worker(job_id: str, codes: list[dict], start: str, end: str,
                pre_n: int, post_n: int, adjust: str, up_pct: float, down_pct: float,
                sort: str, include_fx: bool, markets: list[str] | None = None) -> None:
    """和节假日涨跌共用一套 analyze：先把每只票在每个节上的 cross_ret 算出来，
    再按「跨节涨跌是否超过 ±x%」数命中次数。不另算一套价格，避免两个口径打架。"""
    job = HIT_JOBS[job_id]
    rows: list[dict] = []
    done = [0]
    lock = threading.Lock()
    markets = markets or list(fh.MARKETS)

    cal: list[str] = []
    try:
        idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
        if idx is not None and len(idx) > 30:
            cal = [str(x) for x in idx["date"].tolist()]
    except Exception:  # noqa: BLE001
        cal = []
    job["calendar_bars"] = len(cal)

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            dom = {"code": code, "name": nm, **hl.analyze(df, pre_n, post_n, calendar=cal or None)}
            if include_fx:
                try:
                    fx = fh.analyze(df, pre_n, post_n, markets)
                    hl.merge_foreign([dom], [{"code": code, "name": nm, **fx}])
                except Exception:  # noqa: BLE001
                    pass          # 外盘算不出来就只用国内节，不影响国内那部分命中数
            return dom
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    hits = hh.summarize(ok, up_pct, down_pct, sort=sort)
    job["rows"] = hits
    job["overview"] = hh.overview(hits, up_pct, down_pct)
    job["up_pct"], job["down_pct"], job["sort"] = up_pct, down_pct, sort
    job["include_fx"] = include_fx
    job["markets"] = markets
    job["failed"] = [r for r in rows if "error" in r]
    job["event_events"] = len({(h.get("label") or "", h.get("kind") or "")
                               for r in ok for h in r.get("holidays", [])})
    job["samples"] = sum(r["n"] for r in hits)
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/holiday_hits", methods=["POST"])
def api_holiday_hits():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        pre_n = int(5 if p.get("pre_n") in (None, "") else p.get("pre_n"))
        post_n = int(5 if p.get("post_n") in (None, "") else p.get("post_n"))
        up_pct = float(3 if p.get("up_pct") in (None, "") else p.get("up_pct"))
        down_pct = float(3 if p.get("down_pct") in (None, "") else p.get("down_pct"))
    except (TypeError, ValueError):
        return jsonify({"error": "节前/节后天数、涨跌幅阈值需为数字"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    if not (0.1 <= up_pct <= 50) or not (0.1 <= down_pct <= 50):
        return jsonify({"error": "涨跌幅阈值需在 0.1~50 之间"}), 200
    sort = p.get("sort") or "up"
    if sort not in hh.SORT_KEYS:
        return jsonify({"error": f"排序方式不支持：{sort}"}), 200
    raw_fx = p.get("include_foreign", False)
    include_fx = raw_fx not in (False, 0, "0", "false", "False", None)
    markets = _parse_markets(p.get("markets"))
    if not markets:
        return jsonify({"error": "外盘市场参数无法识别（可选 美股/英股/德股/法股 或 all/us/eu）"}), 200
    try:
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200
        job_id = uuid.uuid4().hex[:12]
        HIT_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "rows": [], "failed": [], "calendar_bars": 0,
            "pre_n": pre_n, "post_n": post_n, "up_pct": up_pct, "down_pct": down_pct,
            "sort": sort, "include_fx": include_fx, "markets": markets,
            "start_date": start, "end_date": end,
        }
        t = threading.Thread(target=_hit_worker, daemon=True, args=(
            job_id, items, start, end, pre_n, post_n, p.get("adjust", "qfq"),
            up_pct, down_pct, sort, include_fx, markets))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items),
                        "up_pct": up_pct, "down_pct": down_pct, "include_foreign": include_fx})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/holiday_hits/status")
def api_holiday_hits_status():
    job_id = request.args.get("id", "")
    job = HIT_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started", "pre_n", "post_n",
                               "up_pct", "down_pct", "sort", "include_fx",
                               "start_date", "end_date", "calendar_bars")}
    if job["status"] == "done":
        out["rows"] = job["rows"]
        out["overview"] = job.get("overview", {})
        out["event_count"] = job.get("event_events", 0)
        out["samples"] = job.get("samples", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f["error"]} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    out["markets"] = [fh.MARKET_NAMES[m] for m in (job.get("markets") or [])]
    return jsonify(_with_industry(out))


# ------------------------------------------------------------------ 节假日敏感度排行
def _caps_map() -> dict:
    """{code: 总市值(元)}，来自全市场快照；快照挂了就返回空表（榜单里市值列留空，不猜）。"""
    try:
        return {s["code"]: s.get("mktcap") for s in ds.get_snapshot() if s.get("mktcap")}
    except Exception:  # noqa: BLE001
        return {}


def _sens_worker(job_id: str, codes: list[dict], start: str, end: str,
                 pre_n: int, post_n: int, adjust: str, up_pct: float, down_pct: float,
                 sort: str, min_n: int, include_fx: bool,
                 markets: list[str] | None = None) -> None:
    """同一套节假日样本，按「平均 |跨节|」排敏感度；总市值另外从快照补。"""
    job = SENS_JOBS[job_id]
    rows: list[dict] = []
    done = [0]
    lock = threading.Lock()
    markets = markets or list(fh.MARKETS)

    cal: list[str] = []
    try:
        idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
        if idx is not None and len(idx) > 30:
            cal = [str(x) for x in idx["date"].tolist()]
    except Exception:  # noqa: BLE001
        cal = []
    job["calendar_bars"] = len(cal)

    from concurrent.futures import ThreadPoolExecutor

    def work(item):
        code, name = item["code"], item.get("name", "")
        try:
            time.sleep(0.05 + (hash(code) % 7) * 0.03)
            df = ds.get_kline(code, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, code) or name
            dom = {"code": code, "name": nm, **hl.analyze(df, pre_n, post_n, calendar=cal or None)}
            if include_fx:
                try:
                    fx = fh.analyze(df, pre_n, post_n, markets)
                    hl.merge_foreign([dom], [{"code": code, "name": nm, **fx}])
                except Exception:  # noqa: BLE001
                    pass
            return dom
        except Exception as e:  # noqa: BLE001
            return {"code": code, "name": name, "error": str(e)}
        finally:
            with lock:
                done[0] += 1
                job["done"] = done[0]

    with ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(work, codes):
            rows.append(r)

    ok = [r for r in rows if "error" not in r]
    caps = _caps_map()
    sens_rows = hs.summarize(ok, up_pct, down_pct, sort=sort, caps=caps, min_n=min_n)
    job["rows"] = sens_rows
    job["overview"] = hs.overview(sens_rows)
    job["up_pct"], job["down_pct"], job["sort"] = up_pct, down_pct, sort
    job["min_n"] = min_n
    job["include_fx"] = include_fx
    job["markets"] = markets
    job["failed"] = [r for r in rows if "error" in r]
    job["skipped"] = max(0, len(ok) - len(sens_rows))     # 参与节数不够 min_n 的
    job["event_events"] = len({(h.get("label") or "", h.get("kind") or "")
                               for r in ok for h in r.get("holidays", [])})
    job["samples"] = sum(r["n"] for r in sens_rows)
    job["status"] = "done"
    job["finished"] = now_str()


@app.route("/api/holiday_sens", methods=["POST"])
def api_holiday_sens():
    p = request.get_json(silent=True) or {}
    start = p.get("start") or default_start(1500)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        pre_n = int(5 if p.get("pre_n") in (None, "") else p.get("pre_n"))
        post_n = int(5 if p.get("post_n") in (None, "") else p.get("post_n"))
        up_pct = float(3 if p.get("up_pct") in (None, "") else p.get("up_pct"))
        down_pct = float(3 if p.get("down_pct") in (None, "") else p.get("down_pct"))
        min_n = int(5 if p.get("min_n") in (None, "") else p.get("min_n"))
    except (TypeError, ValueError):
        return jsonify({"error": "天数、阈值、最少节数需为数字"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    if not (0.1 <= up_pct <= 50) or not (0.1 <= down_pct <= 50):
        return jsonify({"error": "涨跌幅阈值需在 0.1~50 之间"}), 200
    if not (1 <= min_n <= 60):
        return jsonify({"error": "最少参与节数需在 1~60 之间"}), 200
    sort = p.get("sort") or "sens"
    if sort not in hs.SORT_KEYS:
        return jsonify({"error": f"排序方式不支持：{sort}"}), 200
    raw_fx = p.get("include_foreign", False)
    include_fx = raw_fx not in (False, 0, "0", "false", "False", None)
    markets = _parse_markets(p.get("markets"))
    if not markets:
        return jsonify({"error": "外盘市场参数无法识别（可选 美股/英股/德股/法股 或 all/us/eu）"}), 200
    try:
        items = _pick_items(p)
        if not items:
            return jsonify({"error": "股票池为空"}), 200
        job_id = uuid.uuid4().hex[:12]
        SENS_JOBS[job_id] = {
            "id": job_id, "status": "running", "done": 0, "total": len(items),
            "started": now_str(), "rows": [], "failed": [], "calendar_bars": 0,
            "pre_n": pre_n, "post_n": post_n, "up_pct": up_pct, "down_pct": down_pct,
            "sort": sort, "min_n": min_n, "include_fx": include_fx, "markets": markets,
            "start_date": start, "end_date": end,
        }
        t = threading.Thread(target=_sens_worker, daemon=True, args=(
            job_id, items, start, end, pre_n, post_n, p.get("adjust", "qfq"),
            up_pct, down_pct, sort, min_n, include_fx, markets))
        t.start()
        return jsonify({"job_id": job_id, "total": len(items), "up_pct": up_pct,
                        "down_pct": down_pct, "min_n": min_n, "include_foreign": include_fx})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"统计启动失败：{e}"}), 200


@app.route("/api/holiday_sens/status")
def api_holiday_sens_status():
    job_id = request.args.get("id", "")
    job = SENS_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "任务不存在"}), 200
    out = {k: job[k] for k in ("id", "status", "done", "total", "started", "pre_n", "post_n",
                               "up_pct", "down_pct", "sort", "min_n", "include_fx",
                               "start_date", "end_date", "calendar_bars")}
    if job["status"] == "done":
        out["rows"] = job["rows"]
        out["overview"] = job.get("overview", {})
        out["event_count"] = job.get("event_events", 0)
        out["samples"] = job.get("samples", 0)
        out["skipped"] = job.get("skipped", 0)
        out["failed_count"] = len(job["failed"])
        out["failed"] = [{"code": f["code"], "name": f.get("name", ""),
                          "error": f["error"]} for f in job["failed"][:30]]
        out["finished"] = job.get("finished")
    out["markets"] = [fh.MARKET_NAMES[m] for m in (job.get("markets") or [])]
    return jsonify(_with_industry(out))


# ------------------------------------------------- 单票 × 单节逐年（只算一只票的一个节）
def _holiday_one_rows(code: str, hol: str, kind: str, pre_n: int, post_n: int,
                      start: str, end: str, adjust: str,
                      markets: list[str]) -> dict:
    """把「某只票 × 某个节假日」每一届的涨跌算出来。口径与 /api/holiday 完全同一套函数，
    只是先用 name 把其它节筛掉，所以数字和汇总表、排行表对得上。"""
    df = ds.get_kline(code, start, end, adjust=adjust)
    if df is None or len(df) < 30:
        raise ValueError("样本不足 30 个交易日（先补历史 / 补最新）")
    nm = resolve_name(df, code) or code
    if kind == "domestic":
        cal: list[str] = []
        try:
            idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
            if idx is not None and len(idx) > 30:
                cal = [str(x) for x in idx["date"].tolist()]
        except Exception:  # noqa: BLE001
            cal = []
        r = hl.analyze(df, pre_n, post_n, calendar=cal or None)
    else:
        r = fh.analyze(df, pre_n, post_n, markets)

    rows = [h for h in r.get("holidays", []) if str(h.get("name")) == hol]
    rows.sort(key=lambda h: (h.get("year") or 0, str(h.get("closed") or "")))

    def vals(k: str) -> list[float]:
        return [x[k] for x in rows if x.get(k) is not None]

    cross = vals("cross_ret")
    gap = vals("gap_ret")
    avg = lambda v: round(sum(v) / len(v), 2) if v else None  # noqa: E731
    picks = [x for x in rows if x.get("cross_ret") is not None]
    best = max(picks, key=lambda x: x["cross_ret"]) if picks else None
    worst = min(picks, key=lambda x: x["cross_ret"]) if picks else None
    summary = {
        "n": len(rows),
        "avg_gap": avg(gap),
        "avg_cross": avg(cross),
        "win_gap": round(sum(1 for x in gap if x > 0) / len(gap) * 100, 1) if gap else None,
        "win_cross": round(sum(1 for x in cross if x > 0) / len(cross) * 100, 1) if cross else None,
        "best": {"year": best.get("year"), "label": best.get("label"), "value": best["cross_ret"]} if best else None,
        "worst": {"year": worst.get("year"), "label": worst.get("label"), "value": worst["cross_ret"]} if worst else None,
        "suspended": sum(1 for x in rows if x.get("suspended")),
    }
    return {"code": code, "name": nm, "holiday": hol, "kind": kind,
            "pre_n": pre_n, "post_n": post_n,
            "rows": rows, "summary": summary,
            "missing": r.get("missing", [])[:30],
            "bars": r.get("bars"), "start": r.get("start"), "end": r.get("end"),
            "markets": r.get("markets") or [fh.MARKET_NAMES[m] for m in markets]}


@app.route("/api/holiday/one")
def api_holiday_one():
    """单票 × 单节逐年。参数：code、holiday（节名，如 国庆 / 圣诞）、kind(domestic|foreign，
    可省略——按节名自动判)、pre、post、start、end、adjust、markets。

    和 /api/holiday 的区别只有一个：那个要跑整个股票池，这个只跑一只票的一个节，
    所以能点一下就出结果、也能查不在本次股票池里的票。"""
    code = str(request.args.get("code") or "").strip()
    hol = str(request.args.get("holiday") or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return jsonify({"error": "代码需为 6 位数字"}), 200
    if not hol:
        return jsonify({"error": "缺少节假日名"}), 200
    start = request.args.get("start") or default_start(1500)
    end = request.args.get("end") or datetime.now().strftime("%Y-%m-%d")
    adjust = request.args.get("adjust") or "qfq"
    try:
        pre_n = int(request.args.get("pre") or 5)
        post_n = int(request.args.get("post") or 5)
    except (TypeError, ValueError):
        return jsonify({"error": "节前/节后天数需为整数"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    kind = str(request.args.get("kind") or "").strip()
    if kind not in ("domestic", "foreign"):
        kind = "domestic" if hol in hl.HOLIDAY_NAMES else "foreign"
    markets = _parse_markets(request.args.get("markets"))
    if not markets:
        return jsonify({"error": "外盘市场参数无法识别（可选 美股/英股/德股/法股 或 all/us/eu）"}), 200
    try:
        r = _holiday_one_rows(code, hol, kind, pre_n, post_n, start, end, adjust, markets)
        if not r["rows"]:
            miss = r.get("missing") or []
            return jsonify({"error": f"{start}~{end} 内没识别到「{hol}」这一届可算的窗口"
                                     + (f"（{miss[0]}）" if miss else "（换节名或把区间放长）"),
                            "code": code, "holiday": hol, "kind": kind}), 200
        return jsonify(_with_industry(r)), 200
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return jsonify({"error": f"单票单节统计失败：{e}", "code": code, "holiday": hol}), 200


@app.route("/api/holiday/names")
def api_holiday_names():
    """给「单票 × 单节逐年」下拉用的节名表：国内七节 + 外盘全部节日族。

    外盘的名册直接从 foreign_holidays.build_events 跑一遍取 name（那才是真正在用的事件族名），
    不在这里另抄一份——抄一份就会有一天名册和算法对不上。
    """
    seen: list[str] = []
    try:
        for ev in fh.build_events(2000, datetime.now().year + 1):
            nm = ev.get("name")
            if nm and nm not in seen:
                seen.append(nm)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    return jsonify({"domestic": list(hl.HOLIDAY_NAMES), "foreign": seen}), 200


# ------------------------------------------------------------------ 买卖提醒（自选股 × 节假日画像）
def load_alerts() -> dict:
    try:
        with open(ALERT_FILE, encoding="utf-8") as f:
            data = json.load(f)
        rules = data.get("rules") or {}
        return rules if isinstance(rules, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_alerts(rules: dict) -> None:
    os.makedirs(os.path.dirname(ALERT_FILE), exist_ok=True)
    with open(ALERT_FILE, "w", encoding="utf-8") as f:
        json.dump({"updated": now_str(), "rules": rules}, f, ensure_ascii=False, indent=2)


def load_profile() -> dict:
    try:
        with open(PROFILE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _quotes_for(codes: list[str]) -> dict:
    """实时价优先，失败回落本地快照——和 /api/quote 同一套降级，提醒不能因为一次超时就哑掉。"""
    if not codes:
        return {}
    try:
        snap = {s["code"]: s for s in ds.get_snapshot()}
    except Exception:  # noqa: BLE001
        snap = {}
    try:
        rt = ds.realtime_quotes(codes)
    except Exception:  # noqa: BLE001
        rt = {}
    out = {}
    for c in codes:
        base = dict(snap.get(c) or {"code": c})
        if c in rt:
            base.update({k: v for k, v in rt[c].items() if v is not None})
            base["source"] = "sina_rt"
        elif base.get("price") is not None:
            base["source"] = "snapshot"
        base["name"] = clean_name(base.get("name") or "") or (base.get("name") or "")
        out[c] = base
    return out


@app.route("/api/alerts", methods=["GET", "POST", "DELETE"])
def api_alerts():
    rules = load_alerts()
    if request.method == "GET":
        watch = load_watch()
        prof = load_profile()
        quotes = _quotes_for([w["code"] for w in watch])
        res = al.evaluate(watch, quotes, rules, prof.get("profile") or {},
                          datetime.now().date())
        res["profile_meta"] = {k: prof.get(k) for k in ("generated_at", "params", "stocks")}
        res["profile_codes"] = sorted((prof.get("profile") or {}).keys())
        res["profile"] = prof.get("profile") or {}
        res["rules"] = rules
        return jsonify(_with_industry(res))

    data = request.get_json(silent=True) or {}
    code = str(data.get("code", "") or request.args.get("code", "")).strip()
    if not code:
        return jsonify({"error": "缺少代码"}), 200
    if request.method == "DELETE":
        rules.pop(code, None)
        save_alerts(rules)
        return jsonify({"rules": rules, "msg": "已删除提醒"})

    def pick_num(key, lo, hi, default=None):
        v = data.get(key, None)
        if v is None or v == "":
            return default
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{key} 需为数字")
        if not (lo <= f <= hi):
            raise ValueError(f"{key} 需在 {lo}~{hi} 之间")
        return f

    try:
        buy_price = pick_num("buy_price", 0.01, 100000)
        sell_price = pick_num("sell_price", 0.01, 100000)
        if buy_price and sell_price and buy_price >= sell_price:
            raise ValueError("限价买入价必须低于目标卖出价")
        holiday_thr = pick_num("holiday_thr", 0.1, 30, 3.0)
        window = pick_num("window", 1, 30, 5)
    except ValueError as e:
        return jsonify({"error": str(e)}), 200
    rules[code] = {
        "buy_price": buy_price, "sell_price": sell_price,
        "holiday_thr": holiday_thr, "window": int(window),
        "enabled": bool(data.get("enabled", True)),
        "updated": now_str(),
    }
    save_alerts(rules)
    return jsonify({"rules": rules, "msg": "已保存"})


@app.route("/api/alerts/profile", methods=["POST"])
def api_alerts_profile():
    """给自选股（或指定代码）生成节假日画像：同节名跨年份的跨节均值 / 胜率 / 次数。

    同步跑（自选股通常几只，走本地缓存几秒钟）；结果落盘，提醒随时可读。
    """
    p = request.get_json(silent=True) or {}
    raw = str(p.get("codes") or "").replace("，", ",").strip()
    codes = [c.strip() for c in raw.split(",") if c.strip()]
    watch = load_watch()
    if not codes:
        codes = [w["code"] for w in watch]
    if not codes:
        return jsonify({"error": "自选股为空，先加几只再生成画像"}), 200
    if len(codes) > 60:
        return jsonify({"error": "一次最多 60 只"}), 200
    start = p.get("start") or default_start(1200)
    end = p.get("end") or datetime.now().strftime("%Y-%m-%d")
    try:
        pre_n = int(5 if p.get("pre_n") in (None, "") else p.get("pre_n"))
        post_n = int(5 if p.get("post_n") in (None, "") else p.get("post_n"))
    except (TypeError, ValueError):
        return jsonify({"error": "节前/节后天数需为整数"}), 200
    if not (1 <= pre_n <= 30) or not (1 <= post_n <= 30):
        return jsonify({"error": "节前/节后天数需在 1~30 之间"}), 200
    adjust = p.get("adjust", "qfq")

    cal: list[str] = []
    try:
        idx = ds.get_kline("000300", start, end, adjust="none", kind="index")
        if idx is not None and len(idx) > 30:
            cal = [str(x) for x in idx["date"].tolist()]
    except Exception:  # noqa: BLE001
        cal = []

    names = {w["code"]: w.get("name", "") for w in watch}
    per, failed = [], []
    for c in codes:
        try:
            df = ds.get_kline(c, start, end, adjust=adjust)
            if df is None or len(df) < 30:
                raise ValueError("样本不足 30 个交易日")
            nm = resolve_name(df, c) or names.get(c, "")
            names[c] = nm
            per.append({"code": c, "name": nm, **hl.analyze(df, pre_n, post_n, calendar=cal or None)})
        except Exception as e:  # noqa: BLE001
            failed.append({"code": c, "name": names.get(c, ""), "error": str(e)})
    profile = al.build_profile(per)
    data = {
        "generated_at": now_str(),
        "params": {"start": start, "end": end, "pre_n": pre_n, "post_n": post_n,
                   "adjust": adjust, "calendar_bars": len(cal)},
        "stocks": len(profile), "names": names, "profile": profile,
        "failed": failed,
    }
    os.makedirs(os.path.dirname(PROFILE_FILE), exist_ok=True)
    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return jsonify({"ok": True, "generated_at": data["generated_at"], "stocks": len(profile),
                    "params": data["params"], "failed": failed,
                    "sample": {k: v for k, v in list(profile.items())[:1]}})


# ------------------------------------------------------------------ 排除后剩余（命名股票池）
@app.route("/api/pools")
def api_pools():
    out = []
    for k, v in load_pools().items():
        out.append({"key": k, "name": v.get("name", k),
                    "count": len(v.get("items", [])),
                    "created": v.get("created", ""),
                    "note": v.get("note", "")})
    out.sort(key=lambda x: (x["key"] != "remainder", x["key"]))
    return jsonify({"items": out})


@app.route("/api/pools/remainder", methods=["POST"])
def api_pool_remainder():
    """把某轮榜单「排除掉」，剩下的股票存成命名池 remainder，供任意模式继续用。

    kinds: loss（跌幅排行，前者）—— 其余统计模式暂未提供。
    排除谁：top_n > 0 时排除榜单前 top_n 只（按当前排序，最惨的在前）；
             top_n = 0 时排除榜单全部（即已按跌幅门槛筛出来的那批）。
    剩余 = 本轮成功取到数的全部标的 − 被排除的那批。
    """
    p = request.get_json(silent=True) or {}
    kind = p.get("kind", "loss")
    job_id = p.get("id", "")
    try:
        top_n = int(p.get("top_n") or 0)
    except (TypeError, ValueError):
        top_n = 0
    if top_n < 0:
        return jsonify({"error": "排除只数不能为负"}), 200
    jobs = {"loss": LOSS_JOBS}.get(kind)
    if jobs is None:
        return jsonify({"error": f"暂不支持从「{kind}」排除"}), 200
    job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        return jsonify({"error": "任务不存在或还没跑完"}), 200
    all_items = job.get("all") or []
    results = job.get("results", [])
    excluded_rows = results[:top_n] if top_n > 0 else results
    listed = {r["code"] for r in excluded_rows}
    remain = [x for x in all_items if x["code"] not in listed]
    if not remain:
        return jsonify({"error": "排除后没有剩下的标的"}), 200
    pools = load_pools()
    pools["remainder"] = {
        "name": "排除后剩余",
        "created": now_str(),
        "note": f"排除「{kind}」榜上 {len(listed)} 只"
                f"{'（前 %d 只）' % top_n if top_n else '（门槛筛出的全部）'}，"
                f"剩余 {len(remain)} 只；区间 {job.get('start_date', '')} ~ {job.get('end_date', '')}",
        "items": remain,
    }
    save_pools(pools)
    return jsonify({"ok": True, "key": "remainder", "excluded": len(listed),
                    "remain": len(remain), "top_n": top_n, "source": "pool:remainder"})


# ------------------------------------------------------------------ 维护
@app.route("/api/cache/clear", methods=["POST"])
def api_clear_cache():
    n = ds.clear_cache()
    return jsonify({"removed": n, "msg": f"已清理 {n} 个本地行情缓存文件"})


@app.route("/api/health")
def api_health():
    return jsonify({"ok": True, "time": now_str(),
                    "cached_files": len(os.listdir(ds.KLINE_DIR)),
                    "source": ds.em_status(),
                    "sources": ds.sources_status()})


if __name__ == "__main__":
    _rf_load()  # 上一次跑一半被重启掉的任务，恢复成 interrupted 让前端能看见
    port = int(os.environ.get("ASHARE_PORT", 8765))
    print("=" * 58)
    print("  A股量化终端 已启动")
    print(f"  浏览器访问：http://127.0.0.1:{port}")
    print("  关闭本窗口即停止服务")
    print("=" * 58)
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)


