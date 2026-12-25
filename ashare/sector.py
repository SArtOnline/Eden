# -*- coding: utf-8 -*-
"""板块资金流向（东方财富）与板块月度涨跌排行（本地 K 线口径）。

两块数据刻意分开，因为它们本来就不是一个东西：

1) 日板块资金流向 —— 东方财富 push2 板块资金流接口。
   主力净额 = 超大单净额 + 大单净额，按成交方向估算（东财口径，不是席位级真实资金）；
   板块涨跌幅来自东财板块指数。接口单页最多 100 条，必须翻页取全（行业 495 个、概念 576 个）。
   该域名会限流（实测连续拉几十次后 RemoteDisconnected），所以取数结果落盘，失败时回落到当天快照并标注时间。

2) 月度板块上涨排名 —— 纯本地计算。
   行业标签取自 data/cache/snapshot.json 的 industry 字段（东财二级行业，如 白酒Ⅱ、通信设备），
   月度涨跌按成分股月涨跌幅以「当月成交额」加权平均（同时给等权口径），不依赖任何在线接口，
   因此断网也能跑、也不会因为限流给出半截结果。
"""
from __future__ import annotations

import csv
import glob
import json
import math
import os
import re as _re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

from ashare import datasource as ds

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(BASE, "data", "cache")
FLOW_CACHE = os.path.join(CACHE_DIR, "sector_flow")
MONTH_CACHE = os.path.join(CACHE_DIR, "sector_local_month.json")
SNAP_FILE = os.path.join(CACHE_DIR, "snapshot.json")
KLINE_DIR = os.path.join(BASE, "data", "kline")

KINDS = {
    "hy": ("m:90+t:2", "行业板块"),
    "gn": ("m:90+t:3", "概念板块"),
    "dy": ("m:90+t:1", "地域板块"),
}
CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
FLOW_FIELDS = "f12,f14,f2,f3,f62,f184,f66,f69,f72,f75,f78,f81,f84,f87,f104,f105,f128,f140,f124"
PAGE_SIZE = 100
SCALE_BUCKETS = (0, 10, 30, 60, 100)
SORTS = {
    "main_net": ("主力净流入", "main_net"),
    "main_pct": ("主力净占比", "main_pct"),
    "pct": ("板块涨跌幅", "pct"),
    "xl_net": ("超大单净额", "xl_net"),
    "big_net": ("大单净额", "big_net"),
    "mid_net": ("中单净额", "mid_net"),
    "sml_net": ("小单净额", "sml_net"),
}

_FLOW_MEM: dict[str, tuple[float, list[dict]]] = {}
_MEM_LOCK = threading.Lock()
_LOCAL = threading.local()


def _session() -> requests.Session:
    s = getattr(_LOCAL, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})
        _LOCAL.s = s
    return s


def _get_json(url: str, timeout: float = 8.0, retries: int = 2) -> dict:
    last = None
    for i in range(retries + 1):
        try:
            r = _session().get(url, timeout=timeout)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.3 * (i + 1))
    raise RuntimeError(str(last))


def kind_label(kind: str) -> str:
    return KINDS.get(kind, KINDS["hy"])[1]


def _num(v, dflt=None):
    try:
        if v is None or v in ("-", ""):
            return dflt
        f = float(v)
        return f if math.isfinite(f) else dflt
    except Exception:  # noqa: BLE001
        return dflt


# ============================================================ 一、当日板块资金流
def flow_rows(kind: str = "hy", ttl: float = 90.0) -> list[dict]:
    """板块资金流快照：内存 90 秒 → 在线翻页取全量 → 落盘；在线失败回落当天磁盘快照。"""
    kind = kind if kind in KINDS else "hy"
    with _MEM_LOCK:
        hit = _FLOW_MEM.get(kind)
        if hit and time.time() - hit[0] < ttl and hit[1]:
            return hit[1]

    fs = KINDS[kind][0]
    rows: list[dict] = []
    total = None
    pn = 1
    while True:
        url = (f"{CLIST}?pn={pn}&pz={PAGE_SIZE}&po=1&np=1&fltt=2&invt=2&fid=f62&fs={fs}"
               f"&fields={FLOW_FIELDS}")
        try:
            data = _get_json(url).get("data") or {}
        except Exception:  # noqa: BLE001
            break
        if total is None:
            total = int(_num(data.get("total"), 0) or 0)
        diff = data.get("diff") or []
        if not diff:
            break
        for x in diff:
            code = str(x.get("f12") or "")
            name = str(x.get("f14") or "")
            if not code or not name:
                continue
            up = int(_num(x.get("f104"), 0) or 0)
            down = int(_num(x.get("f105"), 0) or 0)
            rows.append({
                "code": code, "name": name,
                "index": _num(x.get("f2")), "pct": _num(x.get("f3")),
                "main_net": _num(x.get("f62")), "main_pct": _num(x.get("f184")),
                "xl_net": _num(x.get("f66")), "xl_pct": _num(x.get("f69")),
                "big_net": _num(x.get("f72")), "big_pct": _num(x.get("f75")),
                "mid_net": _num(x.get("f78")), "mid_pct": _num(x.get("f81")),
                "sml_net": _num(x.get("f84")), "sml_pct": _num(x.get("f87")),
                "up": up, "down": down, "stocks": up + down,
                "leader": str(x.get("f128") or "") or str(x.get("f204") or ""),
                "leader_code": str(x.get("f140") or "") or str(x.get("f205") or ""),
                "ts": int(_num(x.get("f124"), 0) or 0),
            })
        if (total and len(rows) >= total) or pn >= 20:
            break
        pn += 1
        time.sleep(0.05)

    if rows:
        with _MEM_LOCK:
            _FLOW_MEM[kind] = (time.time(), rows)
        try:
            os.makedirs(FLOW_CACHE, exist_ok=True)
            with open(os.path.join(FLOW_CACHE, f"{kind}.json"), "w", encoding="utf-8") as f:
                json.dump({"saved": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "rows": rows},
                          f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
        return rows

    try:
        with open(os.path.join(FLOW_CACHE, f"{kind}.json"), "r", encoding="utf-8") as f:
            old = json.load(f)
        saved = old.get("saved", "")
        rows = old.get("rows") or []
        for r in rows:
            r["stale_saved"] = saved
        return rows
    except Exception:  # noqa: BLE001
        return []


def _flow_asof(rows: list[dict]) -> str:
    ts = max((r.get("ts") or 0) for r in rows) if rows else 0
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""


def filter_rows(rows: list[dict], min_stocks: int = 0, q: str = "") -> list[dict]:
    """按「涨家数 + 跌家数」筛规模。东财这个接口不返回板块层级，只能拿成分家数当规模代理。"""
    out = list(rows)
    try:
        lo = int(min_stocks or 0)
    except Exception:  # noqa: BLE001
        lo = 0
    if lo > 0:
        out = [r for r in out if (r.get("stocks") or 0) >= lo]
    q = (q or "").strip()
    if q:
        out = [r for r in out if q in r["name"] or q in r["code"]]
    return out


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {}
    net = sum((r.get("main_net") or 0) for r in rows)
    ins = sum((r.get("main_net") or 0) for r in rows if (r.get("main_net") or 0) > 0)
    outs = sum((r.get("main_net") or 0) for r in rows if (r.get("main_net") or 0) < 0)
    pcts = [(r.get("pct") or 0) for r in rows]
    pcts_sorted = sorted(pcts)
    nets = [r for r in rows if r.get("main_net") is not None]
    top_net = max(nets, key=lambda r: r["main_net"]) if nets else None
    bottom_net = min(nets, key=lambda r: r["main_net"]) if nets else None
    strong = max(rows, key=lambda r: r.get("pct") or -1e18) if rows else None
    weak = min(rows, key=lambda r: r.get("pct") or 1e18) if rows else None
    return {
        "count": len(rows),
        "net_total": net, "net_in_sum": ins, "net_out_sum": outs,
        "in_count": len([r for r in rows if (r.get("main_net") or 0) > 0]),
        "out_count": len([r for r in rows if (r.get("main_net") or 0) < 0]),
        "up_count": len([r for r in rows if (r.get("pct") or 0) > 0]),
        "down_count": len([r for r in rows if (r.get("pct") or 0) < 0]),
        "median_pct": pcts_sorted[len(pcts_sorted) // 2] if pcts_sorted else 0.0,
        "strongest": {"name": strong["name"], "pct": strong.get("pct"),
                      "net": strong.get("main_net")} if strong else None,
        "weakest": {"name": weak["name"], "pct": weak.get("pct"),
                    "net": weak.get("main_net")} if weak else None,
        "top_net": {"name": top_net["name"], "net": top_net["main_net"]} if top_net else None,
        "bottom_net": {"name": bottom_net["name"], "net": bottom_net["main_net"]} if bottom_net else None,
    }


def flow_payload(kind: str = "hy", min_stocks: int = 0, sort: str = "main_net",
                 q: str = "", limit: int = 0) -> dict:
    kind = kind if kind in KINDS else "hy"
    all_rows = flow_rows(kind)
    if not all_rows:
        return {"error": "板块资金流取数失败：东方财富 push2 连续失败（限流或被断连），本地也没有今天的快照。"
                         "资金流是当日实时数据，没有历史缓存就无法补齐，过几分钟再刷新。"}
    if sort not in SORTS:
        sort = "main_net"
    col = SORTS[sort][1]
    rows = filter_rows(all_rows, min_stocks, q)
    rows.sort(key=lambda r: (r.get(col) if r.get(col) is not None else -1e18), reverse=True)
    scale = {"all": len(all_rows)}
    for b in SCALE_BUCKETS[1:]:
        scale[str(b)] = len([r for r in all_rows if (r.get("stocks") or 0) >= b])
    stale = next((r.get("stale_saved") for r in all_rows if r.get("stale_saved")), "")
    if limit and limit > 0:
        rows = rows[:limit]
    return {
        "kind": kind, "kind_label": kind_label(kind),
        "asof": _flow_asof(all_rows), "stale_saved": stale,
        "source": "东方财富 push2 板块资金流（主力＝超大单＋大单，按成交方向估算，非席位级真实资金）",
        "count": len(rows), "total_all": len(all_rows), "scale_counts": scale,
        "sort": sort, "min_stocks": min_stocks,
        "summary": summarize(all_rows),
        "rows": rows,
    }


# ============================================================ 二、月度板块涨跌（本地）
_IND: dict | None = None


def industry_map(force: bool = False) -> dict:
    """code → {name, industry, mktcap}，来自 data/cache/snapshot.json。"""
    global _IND
    if _IND and not force:
        return _IND
    out: dict[str, dict] = {}
    try:
        with open(SNAP_FILE, "r", encoding="utf-8") as f:
            snap = json.load(f)
    except Exception:  # noqa: BLE001
        snap = []
    for r in snap:
        code = str(r.get("code") or "")
        ind = (r.get("industry") or "").strip() or "未分类"
        if not code:
            continue
        out[code] = {"name": r.get("name") or code, "industry": ind,
                     "mktcap": _num(r.get("mktcap"), 0.0) or 0.0}
    _IND = out
    return out


def _monthly_of_file(path: str, months: int) -> dict:
    """单只股票：{月份: (月涨跌%, 当月成交额)}，只保留最近 months 个月。"""
    closes: dict[str, float] = {}
    amounts: dict[str, float] = {}
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            rd = csv.DictReader(f)
            for row in rd:
                d = row.get("date") or ""
                if len(d) < 7:
                    continue
                m = d[:7]
                c = row.get("close")
                if not c:
                    continue
                try:
                    closes[m] = float(c)
                except Exception:  # noqa: BLE001
                    continue
                try:
                    amounts[m] = amounts.get(m, 0.0) + (float(row.get("amount") or 0) or 0.0)
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        return {}
    keys = sorted(closes)
    if len(keys) < 2:
        return {}
    out: dict[str, tuple[float, float]] = {}
    for i in range(1, len(keys)):
        prev, cur = closes[keys[i - 1]], closes[keys[i]]
        if not prev:
            continue
        out[keys[i]] = ((cur / prev - 1.0) * 100.0, amounts.get(keys[i], 0.0))
    keep = sorted(out)[-max(1, int(months)):]
    return {k: out[k] for k in keep}


def local_monthly(months: int = 12, min_stocks: int = 5, adjust: str = "qfq",
                  progress=None, worker: int = 6, use_cache: bool = True) -> dict:
    """板块月度涨跌：本地 K 线 × 行业标签，成交额加权（同时给等权）。"""
    months = max(3, min(36, int(months)))
    ind = industry_map()
    files = glob.glob(os.path.join(KLINE_DIR, f"*_{adjust}.csv"))
    files = [f for f in files if not os.path.basename(f).startswith("idx_")]

    if use_cache and os.path.exists(MONTH_CACHE):
        try:
            with open(MONTH_CACHE, "r", encoding="utf-8") as f:
                old = json.load(f)
            if (old.get("months_n") == months and old.get("adjust") == adjust
                    and old.get("min_stocks") == min_stocks
                    and old.get("saved") == datetime.now().strftime("%Y-%m-%d")):
                old["cached"] = True
                return old
        except Exception:  # noqa: BLE001
            pass

    done = [0]
    total = len(files)
    lock = threading.Lock()

    def work(path):
        code = os.path.basename(path).split("_")[0]
        meta = ind.get(code)
        try:
            if not meta:
                return None
            rets = _monthly_of_file(path, months)
            if not rets:
                return None
            return (code, meta, rets)
        except Exception:  # noqa: BLE001
            return None
        finally:
            with lock:
                done[0] += 1
                if progress and (done[0] % 50 == 0 or done[0] == total):
                    progress(done[0], total)

    with ThreadPoolExecutor(max_workers=worker) as ex:
        items = [x for x in ex.map(work, files) if x]

    mon_set: set[str] = set()
    for _, _, rets in items:
        mon_set.update(rets.keys())
    mon_set = sorted(mon_set)[-months:]
    if not mon_set:
        raise ValueError("本地缓存里没有可用的月线数据，先在行情页补一下历史")

    acc: dict[str, dict] = {}
    mcap: dict[str, float] = {}
    for code, meta, rets in items:
        name = meta["industry"]
        a = acc.setdefault(name, {"name": name, "stocks": 0, "monthly": {}})
        a["stocks"] += 1
        mcap[name] = mcap.get(name, 0.0) + (meta.get("mktcap") or 0.0)
        for m in mon_set:
            if m not in rets:
                continue
            ret, amt = rets[m]
            cap = meta.get("mktcap") or 0.0
            cell = a["monthly"].setdefault(
                m, {"w_sum": 0.0, "amt": 0.0, "eq_sum": 0.0, "n": 0,
                    "cap_sum": 0.0, "cap": 0.0})
            cell["w_sum"] += ret * amt
            cell["amt"] += amt
            cell["eq_sum"] += ret
            cell["cap_sum"] += ret * cap
            cell["cap"] += cap
            cell["n"] += 1

    rows: list[dict] = []
    for name, a in acc.items():
        if a["stocks"] < max(1, int(min_stocks)):
            continue
        wm: dict[str, float] = {}
        em: dict[str, float] = {}
        cm: dict[str, float] = {}
        for m, cell in a["monthly"].items():
            if cell["amt"] > 0:
                wm[m] = cell["w_sum"] / cell["amt"]
            if cell["n"]:
                em[m] = cell["eq_sum"] / cell["n"]
            if cell.get("cap", 0.0) > 0:
                cm[m] = cell["cap_sum"] / cell["cap"]
        have = [wm[m] for m in mon_set if m in wm]
        if len(have) < max(2, min(3, len(mon_set))):
            continue
        cum = 1.0
        for v in have:
            cum *= (1 + v / 100.0)
        have_eq = [em[m] for m in mon_set if m in em]
        cum_eq = 1.0
        for v in have_eq:
            cum_eq *= (1 + v / 100.0)
        have_cap = [cm[m] for m in mon_set if m in cm]
        cum_cap = 1.0
        for v in have_cap:
            cum_cap *= (1 + v / 100.0)
        rows.append({
            "name": name, "stocks": a["stocks"], "mktcap": mcap.get(name, 0.0),
            "months": {m: wm.get(m) for m in mon_set},
            "months_eq": {m: em.get(m) for m in mon_set},
            "months_cap": {m: cm.get(m) for m in mon_set},
            "avg_cap": (sum(have_cap) / len(have_cap)) if have_cap else None,
            "win_cap": (len([v for v in have_cap if v > 0]) / len(have_cap) * 100.0) if have_cap else None,
            "cum_cap": (cum_cap - 1) * 100.0 if have_cap else None,
            "n_months": len(have),
            "avg": sum(have) / len(have),
            "win": len([v for v in have if v > 0]) / len(have) * 100.0,
            "cum": (cum - 1) * 100.0,
            "best": max(have), "worst": min(have),
            "avg_eq": (sum(have_eq) / len(have_eq)) if have_eq else None,
            "win_eq": (len([v for v in have_eq if v > 0]) / len(have_eq) * 100.0) if have_eq else None,
            "cum_eq": (cum_eq - 1) * 100.0 if have_eq else None,
            "best_month": max(((m, wm[m]) for m in mon_set if m in wm), key=lambda t: t[1])[0],
            "worst_month": min(((m, wm[m]) for m in mon_set if m in wm), key=lambda t: t[1])[0],
        })

    # 每月排名写进每条记录，前端不用自己排
    by_month: dict[str, list[dict]] = {}
    for m in mon_set:
        ranked = sorted([r for r in rows if r["months"].get(m) is not None],
                        key=lambda r: r["months"][m], reverse=True)
        for i, r in enumerate(ranked, 1):
            r.setdefault("ranks", {})[m] = i
        by_month[m] = [{"name": r["name"], "pct": r["months"][m], "rank": i} for i, r in enumerate(ranked, 1)]

    payload = {
        "months": mon_set, "rows": rows, "by_month": by_month,
        "months_n": months, "min_stocks": int(min_stocks), "adjust": adjust,
        "saved": datetime.now().strftime("%Y-%m-%d"),
        "stocks_scanned": len(items), "stocks_total": total,
        "source": ("本地口径：行业标签取自快照的东财二级行业；每月行业涨跌给三种算法——"
                   "等权（成分股月涨跌简单平均）、市值加权（按当前总市值静态加权）、"
                   "成交额加权（按当月成交额动态加权，单只大额票可能主导）；"
                   "只用本地 K 线缓存，不依赖在线接口"),
    }
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(MONTH_CACHE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    payload["cached"] = False
    return payload

# ============================================================ 三、个股 → 相关板块
_BOARD_TYPE: tuple | None = None
_BOARD_MEM: dict[str, tuple[float, list]] = {}


def board_type_index(ttl: float = 180.0) -> dict:
    """板块代码 → 类型（行业 / 概念 / 地域）。

    类型来自东财 clist 的三个板块列表（clist 本身不返回层级），
    所以这里靠「代码在哪个列表里」判定；不在任何列表里的（HS300_、融资融券、
    茅指数这类指数 / 风格 / 资金属性板块）统一标成「其他」。
    """
    global _BOARD_TYPE
    now = time.time()
    if _BOARD_TYPE and now - _BOARD_TYPE[0] < ttl:
        return _BOARD_TYPE[1]
    idx: dict[str, str] = {}
    for kind, label in (("hy", "行业"), ("gn", "概念"), ("dy", "地域")):
        try:
            for r in flow_rows(kind, ttl):
                idx[r.get("code") or ""] = label
        except Exception:  # noqa: BLE001
            continue
    idx.pop("", None)
    if idx:
        _BOARD_TYPE = (now, idx)
    return idx


SLIST_FIELDS = ("f12,f13,f14,f3,f62,f184,f66,f72,f78,f84,f104,f105,f128,f140,f124")


def stock_boards(code: str, name: str = "", ttl: float = 120.0) -> dict:
    """单只股票所属板块（东财 slist spt=3），每个板块带当日涨跌幅与主力净额。

    在线失败时不编造：只用本地快照里的行业标签兜底，并标 local=True。
    """
    code = (code or "").strip()
    now = time.time()
    hit = _BOARD_MEM.get(code)
    if hit and now - hit[0] < ttl:
        return hit[1]

    out = {"code": code, "name": name, "boards": [], "local": False, "error": ""}
    url = (f"https://push2.eastmoney.com/api/qt/slist/get?fltt=2&invt=2&np=1&pn=1&pz=200&po=1&spt=3&fid=f3"
           f"&secid={ds.secid(code)}&fields={SLIST_FIELDS}")
    rows: list[dict] = []
    try:
        data = _get_json(url, timeout=8, retries=1).get("data") or {}
        for x in (data.get("diff") or []):
            bcode = str(x.get("f12") or "")
            bname = str(x.get("f14") or "")
            if not bcode or not bname:
                continue
            up = int(_num(x.get("f104"), 0) or 0)
            down = int(_num(x.get("f105"), 0) or 0)
            rows.append({
                "code": bcode, "name": bname,
                "pct": _num(x.get("f3")), "main_net": _num(x.get("f62")),
                "main_pct": _num(x.get("f184")),
                "xl_net": _num(x.get("f66")), "big_net": _num(x.get("f72")),
                "mid_net": _num(x.get("f78")), "sml_net": _num(x.get("f84")),
                "up": up, "down": down, "stocks": up + down,
                "leader": str(x.get("f128") or ""),
                "ts": int(_num(x.get("f124"), 0) or 0),
            })
    except Exception as e:  # noqa: BLE001
        out["error"] = "东财个股板块接口失败：%s" % e

    idx = board_type_index()
    for r in rows:
        r["type"] = idx.get(r["code"], "其他")
        r["style"] = 1 if STYLE_PAT.search(r["name"] or "") else 0

    if rows:
        out["boards"] = rows
    else:
        # 本地兜底：只有行业
        meta = industry_map().get(code) or {}
        ind = (meta.get("industry") or "").strip()
        if ind:
            base = None
            try:
                for r in flow_rows("hy"):
                    if r["name"] == ind:
                        base = dict(r)
                        break
            except Exception:  # noqa: BLE001
                base = None
            board = {"code": (base or {}).get("code", ""), "name": ind, "type": "行业",
                     "pct": (base or {}).get("pct"), "main_net": (base or {}).get("main_net"),
                     "main_pct": (base or {}).get("main_pct"),
                     "up": (base or {}).get("up"), "down": (base or {}).get("down"),
                     "stocks": (base or {}).get("stocks"),
                     "leader": (base or {}).get("leader", ""), "ts": (base or {}).get("ts", 0)}
            out["boards"] = [board]
            out["local"] = True
        else:
            out["error"] = out["error"] or "这只票在快照里没有行业标签"

    if out["boards"]:
        _BOARD_MEM[code] = (now, out)
    return out


_ALLNAMES: dict | None = None


def all_names(force: bool = False) -> dict:
    """code → 名称，专给「输入名称找股票」用（合并两张表）。

    1) `data/cache/names.json` —— 全市场名字表（5939 只，行情页搜索也是它）
    2) `data/cache/snapshot.json` —— 100 只资金快照（`industry_map()` 的来源），同名时以它为准

    旧版 `resolve_tokens` 只查 snapshot，于是 5939 只里只有那 100 只能按名字查到，
    其余（自选股几乎全部）输入名称一律「没识别出」——这就是「板块资金输入名称查询失败」的根因。
    两张表都是本地文件，读一次缓存起来；名字统一去掉内部空格（「五 粮 液」「全 聚 德」）。
    """
    global _ALLNAMES
    if _ALLNAMES is not None and not force:
        return _ALLNAMES
    out: dict[str, str] = {}
    try:
        with open(ds.NAMES_FILE, "r", encoding="utf-8") as f:
            for c, n in (json.load(f) or {}).items():
                c, n = str(c or ""), str(n or "")
                if c and n:
                    out[c] = _re.sub(r"\s+", "", n)
    except Exception:  # noqa: BLE001
        pass
    for c, m in industry_map().items():
        nm = _re.sub(r"\s+", "", (m.get("name") or "").strip())
        if nm and nm != c:
            out[c] = nm
    _ALLNAMES = out
    return out


def resolve_tokens(text: str, limit: int = 20) -> tuple[list[dict], list[str], list[dict]]:
    """把「600519, 茅台 五粮液」这类输入解析成 [{code,name}]，返回 (命中, 未识别, 歧义)。

    名称匹配三级：全等 → 前缀 → 包含（「茅台」靠包含命中「贵州茅台」）。
    一个词命中多只时（「凯撒」→ 凯撒文化 / 凯撒旅业）仍按「名称最短 → 代码升序」取一只，
    但候选一起交回去，界面必须把它写出来——不偷偷挑一只当唯一答案。
    """
    ind = industry_map()
    names = all_names()
    tokens = [t for t in _re.split(r"[\s,，;；、]+", (text or "").strip()) if t]
    hit: list[dict] = []
    miss: list[str] = []
    amb: list[dict] = []
    seen: set[str] = set()
    for t in tokens[:limit]:
        code = ""
        if _re.fullmatch(r"\d{6}", t):
            code = t
        elif _re.fullmatch(r"(sh|sz|bj)?\d{6}", t.lower()):
            code = t[-6:]
        else:
            nt = _re.sub(r"\s+", "", t)
            cand: list[str] = []
            if nt:
                exact = [c for c, n in names.items() if n == nt]
                start = [c for c, n in names.items() if n.startswith(nt)]
                part = [c for c, n in names.items() if nt in n]
                cand = exact or start or part
            if len(cand) > 1:
                ranked = sorted(set(cand), key=lambda c: (len(names.get(c) or c), c))
                amb.append({"token": t, "picked": ranked[0],
                            "candidates": [{"code": c, "name": names.get(c, c)}
                                           for c in ranked[:6]]})
                code = ranked[0]
            elif cand:
                code = cand[0]
        if not code:
            miss.append(t)
            continue
        if code in seen:
            continue
        seen.add(code)
        hit.append({"code": code, "name": names.get(code) or code,
                    "industry": (ind.get(code) or {}).get("industry", "")})
    return hit, miss, amb


BOARD_FILTERS = ("all", "core", "narrow", "行业", "概念", "地域", "其他")

# 东财把不少「指数 / 风格 / 资金属性 / 财报因子」板块也塞进概念列表（HS300_、融资融券、
# 茅指数、消费风格、机构重仓…），它们对「这只票跟哪个行业/题材有关」没有解释力。
# 这里按名称模式标出来（不动它原本的 type，只加 style=1），窄口径据此排除。
STYLE_PAT = _re.compile(
    r"风格|重仓|持股|沪股通|深股通|融资融券|转融通|金股|热股|趋势股|权重股|大盘股|中盘股|小盘股|"
    r"微盘|龙头|指数|上证|深证|深成|中证|沪深|创业板|HS300|MSCI|富时|标准普尔|央视\d|茅指数|股东户数|红利|"
    r"次新股|AB股|B股|破净|高送转|预增|预减|预亏|扭亏|首亏|摘帽|复牌|涨停|跌停|连板|首板|"
    r"打板|龙虎榜|昨日|新高|新低|证金|汇金|成长|增仓|减仓|百元股|低价股|高价股|亏损股|绩优股")


def of_stocks(text: str, board_filter: str = "all") -> dict:
    """多只股票 → 相关板块（去重聚合 + 按股票分组两种视图的数据一起给）。"""
    stocks, miss, amb = resolve_tokens(text)
    if not stocks:
        bad = "、".join(miss[:5]) or (text or "").strip()
        return {"error": (f"没识别出「{bad}」：名称按本地 5939 只名字表（names.json）比对，"
                          f"对不上就直接写 6 位代码，如 600519"),
                "unresolved": miss, "ambiguous": amb}

    detail: list[dict] = []
    union: dict[str, dict] = {}
    online = 0
    for s in stocks:
        d = stock_boards(s["code"], s["name"])
        boards = d.get("boards") or []
        if not d.get("local"):
            online += 1
        if board_filter in ("行业", "概念", "地域", "其他"):
            boards = [b for b in boards if b.get("type") == board_filter]
        elif board_filter == "core":
            boards = [b for b in boards if b.get("type") in ("行业", "概念")]
        elif board_filter == "narrow":
            # 窄口径：行业＋概念，去掉名称属指数 / 风格 / 资金属性 / 财报因子类的板块
            boards = [b for b in boards
                      if b.get("type") in ("行业", "概念") and not b.get("style")]
        disp = _re.sub(r"\s+", "", s["name"] or "")
        detail.append({"code": s["code"], "name": disp, "industry": s.get("industry", ""),
                       "boards": boards, "local": bool(d.get("local")), "error": d.get("error", "")})
        for b in boards:
            u = union.setdefault(b["code"] or b["name"], dict(b))
            u.setdefault("holders", [])
            u["holders"].append({"code": s["code"], "name": disp})

    rows = list(union.values())
    # 多只股票共有的板块排前面，其次按主力净额
    rows.sort(key=lambda r: (len(r.get("holders") or []), r.get("main_net") or -1e18), reverse=True)

    pcts = [r.get("pct") for r in rows if r.get("pct") is not None]
    by_type: dict[str, int] = {}
    for r in rows:
        by_type[r.get("type") or "其他"] = by_type.get(r.get("type") or "其他", 0) + 1
    shared = [{"code": r["code"], "name": r["name"], "type": r.get("type"),
               "holders": [h["name"] for h in r.get("holders") or []],
               "pct": r.get("pct"), "main_net": r.get("main_net")}
              for r in rows if len(r.get("holders") or []) >= 2]
    summary = {
        "stocks": len(stocks), "boards": len(rows), "by_type": by_type,
        "up": len([p for p in pcts if p > 0]), "down": len([p for p in pcts if p < 0]),
        "net": sum((r.get("main_net") or 0) for r in rows),
        "shared": len(shared), "online": online,
    }
    asof = ""
    ts = max((b.get("ts") or 0) for d in detail for b in d["boards"]) if detail else 0
    if ts:
        asof = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    return {
        "query": text, "stocks": detail, "rows": rows, "shared": shared,
        "summary": summary, "unresolved": miss, "ambiguous": amb, "asof": asof,
        "source": ("个股所属板块与板块当日涨跌 / 主力净额取自东方财富 slist（spt=3），"
                   "板块类型按「该板块代码出现在东财行业 / 概念 / 地域列表里的哪一个」判定，"
                   "都不在的（HS300_、融资融券、茅指数这类指数 / 风格 / 资金属性板块）标为「其他」。"
                   "「窄口径」= 行业＋概念 再去掉按名称判定属指数 / 风格 / 资金属性 / 财报因子的板块"
                   "（HS300_、上证50_、融资融券、茅指数、消费风格、机构重仓、股东户数减少这类）。"
                   "主力净额仍是超大单＋大单的估算口径，非席位级；多只股票的同名板块只算一次。"),
    }
