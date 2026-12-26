# -*- coding: utf-8 -*-
"""A股行情数据层：四源降级 + 本地增量缓存。

源优先级（个股）：东方财富(qfq) -> 腾讯财经(qfq) -> 同花顺(qfq) -> 新浪(仅不复权，最后兜底)
源优先级（指数）：东方财富 -> 腾讯财经 -> 新浪（指数不需要复权，新浪即等价）

为什么多源：
- 东财接口字段全（含量额、换手），但批量并发时容易触发 IP 级限流（连接被直接断开）；
- 腾讯 fqkline 接口直接给前复权价，但单次最多约 640 根 K 线，需要分页；被封时返回 501；
- 同花顺 d.10jqka.com.cn 按年给前复权日线，一次一年，适合作为第三源；
- 新浪 getKLineData 最长可返回 3000 根，只给不复权，仅在没有其他源时使用（界面会标注降级）。

每个源各自有熔断窗口：连续失败后进入冷却，冷却期内直接跳过，不再逐票重试浪费时间。
前复权因子会在除权日整体变化：用尾部重叠区间校验，发现不一致则全量重拉。
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pandas as pd
import requests
from requests.adapters import HTTPAdapter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KLINE_DIR = os.path.join(BASE, "data", "kline")
CACHE_DIR = os.path.join(BASE, "data", "cache")
for _d in (KLINE_DIR, CACHE_DIR):
    os.makedirs(_d, exist_ok=True)

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
    "Referer": "https://quote.eastmoney.com/",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

class SourceError(RuntimeError):
    """**源级**故障：被限流、5xx、连接被断、反爬挑战页。

    只有这一类才该触发熔断——它代表"整个源现在不能用"。
    """


class NoDataError(ValueError):
    """**个股级**失败：源里没有这只票 / 这段区间没有数据 / 源不支持这个板块。

    继承 ValueError，好让调用方原来 `except ValueError` 的判断继续成立。
    关键：这类错误**不能**熔断整个源——否则一只新股的"没数据"会把后面
    4999 只票一起判死，这就是"点补最新时好时坏、跑一半就中止"的元凶。
    """


# 源级错误的文本特征（用来兜住没走 _get_json 的路径，例如 requests 直抛）
_SRC_ERR_MARKS = (
    "501", "502", "503", "504", "429", "407", "403",
    "remotedisconnected", "connection", "connectionreset", "connectionaborted",
    "timed out", "timeout", "max retries", "proxy", "eof occurred",
    "challenge", "反爬", "验证", "too many requests", "访问频繁", "频率",
)


def is_source_error(err) -> bool:
    """判断一个异常是不是源级故障（该熔断）而不是个股没数据（不该熔断）。"""
    if isinstance(err, NoDataError):
        return False
    if isinstance(err, SourceError):
        return True
    s = f"{type(err).__name__} {err}".lower()
    return any(m in s for m in _SRC_ERR_MARKS)


_session_lock = threading.Lock()
_session = None
_sem = threading.Semaphore(4)          # 并发闸门
_pace_lock = threading.Lock()
_last_em_call = 0.0
EM_MIN_GAP = 0.08                      # 东财请求最小间隔（秒）

EM_BLOCK_UNTIL = 0.0
EM_LOCK = threading.Lock()
EM_BLOCK_SECONDS = 120.0     # 东财限流是 IP 级；实测 300s 太久，两分钟就够恢复窗口
EM_FAILS = {"n": 0}


def _get_session() -> requests.Session:
    global _session
    with _session_lock:
        if _session is None:
            s = requests.Session()
            s.headers.update(HEADERS)
            adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            _session = s
        return _session


def _pace_em():
    global _last_em_call
    with _pace_lock:
        wait = EM_MIN_GAP - (time.time() - _last_em_call)
        if wait > 0:
            time.sleep(wait)
        _last_em_call = time.time()


def em_available() -> bool:
    with EM_LOCK:
        return time.time() >= EM_BLOCK_UNTIL


def _em_trip(reason: str = ""):
    global EM_BLOCK_UNTIL
    with EM_LOCK:
        EM_BLOCK_UNTIL = time.time() + EM_BLOCK_SECONDS
        EM_FAILS["n"] += 1
    print(f"[datasource] 东财接口熔断 {EM_BLOCK_SECONDS:.0f}s：{reason}", flush=True)


def _em_ok():
    """东财成功一次就把连败清零。

    旧版只在 _em_trip 里 ++、成功后从不清零，于是「偶发失败」会一路累加，
    跑几千只票时几乎必然撞到熔断 —— 这也是「补全部最新跑一半就集体失败」的来源之一。
    """
    with EM_LOCK:
        EM_FAILS["n"] = 0


def em_status() -> dict:
    with EM_LOCK:
        return {"available": time.time() >= EM_BLOCK_UNTIL,
                "cooldown": max(0.0, EM_BLOCK_UNTIL - time.time()),
                "fail_count": EM_FAILS["n"]}


def _get_json(url: str, params: dict, retry: int = 2, pace: bool = False,
              timeout: float | tuple = 12) -> dict:
    last = None
    for attempt in range(retry):
        try:
            if pace:
                _pace_em()
            with _sem:
                r = _get_session().get(url, params=params, timeout=timeout)
            r.raise_for_status()
            text = r.text.strip()
            if text.startswith("{"):
                return r.json()
            if "(" in text and text.rstrip().endswith(")"):
                return json.loads(text[text.index("(") + 1: text.rindex(")")])
            raise ValueError("payload not json")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.5 * (attempt + 1) + (0.3 if attempt else 0))
    raise SourceError(f"请求失败: {url.split('/')[2]} -> {last}")


def secid(code: str, kind: str = "stock") -> str:
    code = code.strip()
    if kind == "index":
        if code.startswith(("399", "899", "980")):
            return f"0.{code}"
        return f"1.{code}"
    if code.startswith(("60", "68", "90", "11", "50", "51", "52", "56", "58")):
        return f"1.{code}"
    return f"0.{code}"


def tx_symbol(code: str, kind: str = "stock") -> str:
    code = code.strip()
    if kind == "index":
        return ("sh" if code.startswith(("000", "9", "0")) and not code.startswith("399") else "sz") + code
    if code.startswith(("6", "5", "9")):
        return "sh" + code
    if code.startswith(("4", "8", "92")):
        return "bj" + code
    return "sz" + code


def limit_pct(code: str, name: str = "") -> float:
    n = (name or "").upper()
    if "ST" in n:
        return 0.05
    if code.startswith(("300", "301", "302")):
        return 0.20
    if code.startswith(("688", "689")):
        return 0.20
    if code.startswith(("4", "8", "92")):
        return 0.30
    return 0.10


# ---------------------------------------------------------------- 主源：东财
KLINE_FIELDS = "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"


def _fetch_em(code: str, beg: str, end: str, adjust: str, kind: str) -> pd.DataFrame:
    fqt = {"qfq": "1", "hfq": "2", "none": "0"}[adjust]
    payload = _get_json("https://push2his.eastmoney.com/api/qt/stock/kline/get", {
        "secid": secid(code, kind),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": KLINE_FIELDS,
        "klt": "101", "fqt": fqt, "beg": beg, "end": end, "lmt": "100000",
    }, retry=1, pace=True, timeout=(3.05, 8))
    data = payload.get("data") or {}
    klines = data.get("klines") or []
    name = data.get("name") or ""
    if not klines:
        raise NoDataError(f"东财无数据 {code}")
    rows = []
    for line in klines:
        p = line.split(",")
        if len(p) < 7:
            continue
        rows.append({
            "date": p[0], "open": float(p[1]), "close": float(p[2]),
            "high": float(p[3]), "low": float(p[4]), "volume": float(p[5]),
            "amount": float(p[6]),
            "turnover": float(p[10]) if len(p) > 10 and p[10] not in ("", "-") else float("nan"),
        })
    df = pd.DataFrame(rows)
    df["name"] = name
    df["source"] = "em"
    return df


# ---------------------------------------------------------------- 备源：腾讯
def _fetch_tx_chunk(sym: str, start: datetime, end: datetime, adjust: str) -> list[list]:
    fq = {"qfq": "qfq", "hfq": "hfq", "none": ""}[adjust]
    key = {"qfq": "qfqday", "hfq": "hfqday", "none": "day"}[adjust]
    param = f"{sym},day,{start:%Y-%m-%d},{end:%Y-%m-%d},640,{fq}"
    payload = _get_json("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                        {"param": param}, retry=2, timeout=(3.05, 8))
    node = (payload.get("data") or {}).get(sym) or {}
    rows = node.get(key) or node.get("day") or node.get("qfqday") or node.get("hfqday") or []
    return [r for r in rows if isinstance(r, (list, tuple)) and len(r) >= 6]


def _fetch_tx(code: str, beg: str, end: str, adjust: str, kind: str) -> pd.DataFrame:
    """腾讯单次最多约 640 根，按"从终点向前翻页"补齐长历史。

    注意：腾讯的前复权只在近几年可信，翻到很早的年份会算出**负价格**
    （前复权因子累加错误），所以这里限定最多回看 8 年。
    """
    sym = tx_symbol(code, kind)
    if kind == "index":
        adjust = "none"
    start_dt = datetime.strptime(beg, "%Y%m%d")
    stop_dt = datetime.strptime(end, "%Y%m%d")
    start_dt = max(start_dt, stop_dt - timedelta(days=365 * 8))
    frames: list[list] = []
    cur_end = stop_dt
    guard = 0
    while guard < 30 and cur_end >= start_dt:
        guard += 1
        rows = _fetch_tx_chunk(sym, start_dt, cur_end, adjust)
        if not rows:
            break
        frames.extend(rows)
        if len(rows) < 600:
            break  # 已到该股最早一根
        first = datetime.strptime(rows[0][0], "%Y-%m-%d")
        nxt = first - timedelta(days=1)
        if nxt >= cur_end:
            break
        cur_end = nxt
    if not frames:
        raise NoDataError(f"腾讯无数据 {code}")
    seen = {}
    for r in frames:
        seen[r[0]] = r
    rows = [seen[k] for k in sorted(seen)]
    df = pd.DataFrame([{
        "date": r[0], "open": float(r[1]), "close": float(r[2]),
        "high": float(r[3]), "low": float(r[4]), "volume": float(r[5]),
        "amount": float("nan"), "turnover": float("nan"),
    } for r in rows])
    df["name"] = ""
    df["source"] = "tx"
    return df


# ---------------------------------------------------------------- 熔断器（通用）
class Breaker:
    """极简熔断器：连续**源级**失败到阈值后冷却一段时间，期间直接跳过该源。

    两条纪律（旧版没有，是"补最新跑一半就集体失败"的主因）：
    1. 只有源级错误才计数：个股"没这只票"不该让整个源下线；
    2. 冷却到期后自动半开：允许重新试探，成功若干次再把失败计数清零。
    """

    def __init__(self, name: str, threshold: int = 3, cooldown: float = 120.0):
        self.name = name
        self.threshold = threshold
        self.cooldown = cooldown
        self.until = 0.0
        self.fails = 0
        self.trips = 0
        self.last_reason = ""
        self.lock = threading.Lock()

    def available(self) -> bool:
        with self.lock:
            if time.time() >= self.until:
                # 半开：冷却结束后把连败清零，重新给源机会
                if self.fails >= self.threshold:
                    self.fails = 0
                return True
            return False

    def ok(self):
        with self.lock:
            self.fails = 0

    def trip(self, reason: str = "", src: bool = True):
        """src=False 表示个股级失败：只记日志，不计数、不熔断。"""
        with self.lock:
            if not src:
                return
            self.fails += 1
            self.last_reason = reason
            if self.fails >= self.threshold and time.time() >= self.until:
                self.until = time.time() + self.cooldown
                self.trips += 1
                print(f"[datasource] {self.name} 熔断 {self.cooldown:.0f}s：{reason}", flush=True)

    def status(self) -> dict:
        with self.lock:
            return {"name": self.name, "available": time.time() >= self.until,
                    "cooldown": round(max(0.0, self.until - time.time()), 1),
                    "fail_count": self.fails, "trips": self.trips,
                    "last_reason": self.last_reason}


BR_TX = Breaker("腾讯", threshold=5, cooldown=90.0)
BR_THS = Breaker("同花顺", threshold=4, cooldown=200.0)
BR_SINA = Breaker("新浪", threshold=4, cooldown=90.0)


def _get_text(url: str, params: dict | None = None, timeout: float = 12,
              headers: dict | None = None, retry: int = 3) -> str:
    """取纯文本。同花顺 502/504 是**偶发**的，不重试就会把偶发故障当成源挂了——
    旧版这里一次失败就直接熔断，是"补最新时好时坏"的直接原因之一。"""
    hdrs = dict(HEADERS)
    if headers:
        hdrs.update(headers)
    last: Exception | None = None
    for attempt in range(max(1, retry)):
        try:
            with _sem:
                r = _get_session().get(url, params=params, timeout=timeout, headers=hdrs)
            r.raise_for_status()
            return r.text
        except Exception as e:  # noqa: BLE001
            last = e
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (400, 401, 404, 410):
                raise                      # 参数/不存在类错误，重试没意义
            if attempt + 1 < max(1, retry):
                time.sleep(0.6 * (attempt + 1) + random.random() * 0.4)
    assert last is not None
    raise last


# ---------------------------------------------------------------- 第三源：同花顺（前复权）
THS_REFERER = {"Referer": "https://stockpage.10jqka.com.cn/"}
_ths_lock = threading.Lock()
_last_ths_call = 0.0
THS_MIN_GAP = 0.12
NAMES_FILE = os.path.join(CACHE_DIR, "names.json")
_names_lock = threading.Lock()


def _pace_ths():
    global _last_ths_call
    with _ths_lock:
        wait = THS_MIN_GAP - (time.time() - _last_ths_call)
        if wait > 0:
            time.sleep(wait)
        _last_ths_call = time.time()


def _name_cache_load() -> dict:
    try:
        with open(NAMES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def name_cache_put(code: str, name: str) -> None:
    if not name:
        return
    with _names_lock:
        d = _name_cache_load()
        if d.get(code) == name:
            return
        d[code] = name
        try:
            with open(NAMES_FILE, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass


def name_cache_get(code: str) -> str:
    with _names_lock:
        return _name_cache_load().get(code, "")


def _ths_year(sym: str, fq: str, year: int) -> list[list[str]]:
    _pace_ths()
    text = _get_text(f"https://d.10jqka.com.cn/v6/line/{sym}/{fq}/{year}.js", headers=THS_REFERER)
    if "(" not in text or not text.rstrip().endswith(")"):
        raise ValueError("同花顺返回格式异常")
    payload = json.loads(text[text.index("(") + 1: text.rindex(")")])
    data = payload.get("data") or ""
    rows = []
    for seg in data.split(";"):
        p = seg.split(",")
        if len(p) >= 6 and len(p[0]) == 8 and p[0].isdigit():
            rows.append(p)
    return rows


def _fetch_ths(code: str, beg: str, end: str, adjust: str, kind: str) -> pd.DataFrame:
    """同花顺按年接口：01=前复权 02=后复权 00=不复权。个股最多回看 8 年。"""
    if kind == "index":
        raise ValueError("同花顺源不支持指数")
    if code.startswith(("4", "8", "92")):
        raise ValueError("同花顺源不支持北交所")
    fq = {"qfq": "01", "hfq": "02", "none": "00"}.get(adjust, "01")
    sym = f"hs_{code}"
    y0 = int(str(beg)[:4]) if str(beg)[:4].isdigit() else 1990
    y1 = int(str(end)[:4])
    y0 = max(y0, y1 - 8)          # 兜底源最多回看 8 年
    frames: list[list[str]] = []
    err: Exception | None = None
    years = list(range(y0, y1 + 1))

    def grab(y: int):
        try:
            return _ths_year(sym, fq, y), None
        except Exception as e:  # noqa: BLE001
            return [], e

    if len(years) > 1:  # 多年份并行拉取，单票缓存未命中时首屏不至于等太久
        with ThreadPoolExecutor(max_workers=min(4, len(years))) as ex:
            for rows_y, e in ex.map(grab, years):
                frames.extend(rows_y)
                if e is not None:
                    err = e
                    # 只有源级故障（502/403/连接断）才熔断；"这只票这一年没数据"不熔断
                    BR_THS.trip(f"{code} {type(e).__name__} {str(e)[:40]}", src=is_source_error(e))
                else:
                    BR_THS.ok()
    else:
        for y in years:
            rows_y, e = grab(y)
            frames.extend(rows_y)
            if e is not None:
                err = e
                BR_THS.trip(f"{code} {type(e).__name__} {str(e)[:40]}", src=is_source_error(e))
            else:
                BR_THS.ok()
    if not frames:
        # 分清是"这只票没数据"还是"源本身挂了"：后者要冒泡成源级错误，才能触发熔断/冷却
        if err is not None and is_source_error(err):
            raise SourceError(f"同花顺源故障 {code}: {err}")
        raise NoDataError(f"同花顺无数据 {code}: {err}")
    rows = []
    for p in frames:
        d = f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:]}"
        if d < str(beg)[:4] + "-01-01" or d > str(end)[:4] + "-12-31":
            continue
        try:
            rows.append({
                "date": d, "open": float(p[1]), "close": float(p[4]),
                "high": float(p[2]), "low": float(p[3]),
                "volume": float(p[5]) / 100.0,     # 同花顺给股数，统一换成手
                "amount": float(p[6]) if len(p) > 6 and p[6] not in ("", "-") else float("nan"),
                "turnover": float("nan"),
            })
        except (ValueError, IndexError):
            continue
    if not rows:
        raise ValueError(f"同花顺无有效数据 {code}")
    df = pd.DataFrame(rows).drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    nm = name_cache_get(code)
    if not nm:
        try:
            _pace_ths()
            text = _get_text(f"https://d.10jqka.com.cn/v6/line/{sym}/{fq}/last.js", headers=THS_REFERER)
            j = json.loads(text[text.index("(") + 1: text.rindex(")")])
            nm = str(j.get("name") or "")
            if nm:
                name_cache_put(code, nm)
        except Exception:  # noqa: BLE001
            nm = ""
    df["name"] = nm
    df["source"] = "ths"
    return df


# ---------------------------------------------------------------- 第四源：新浪（不复权）
def _fetch_sina(code: str, beg: str, end: str, adjust: str, kind: str) -> pd.DataFrame:
    sym = tx_symbol(code, kind)
    if sym.startswith("bj"):
        raise ValueError("新浪源不支持北交所")
    start_dt = datetime.strptime(str(beg), "%Y%m%d")
    stop_dt = datetime.strptime(str(end), "%Y%m%d")
    days = max(30, (stop_dt - start_dt).days)
    datalen = min(3000, int(days * 0.75) + 20)
    text = _get_text(
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
        params={"symbol": sym, "scale": "240", "ma": "no", "datalen": str(datalen)},
    )
    text = text.strip()
    if not text.startswith("["):
        raise ValueError("新浪返回格式异常")
    if '"day"' not in text:  # 键名未加引号时补齐，兼容两种返回
        text = (text.replace("day:", '"day":').replace("open:", '"open":')
                .replace("high:", '"high":').replace("low:", '"low":')
                .replace("close:", '"close":').replace("volume:", '"volume":'))
    arr = json.loads(text)
    rows = []
    for it in arr:
        try:
            rows.append({
                "date": str(it["day"])[:10], "open": float(it["open"]),
                "close": float(it["close"]), "high": float(it["high"]),
                "low": float(it["low"]), "volume": float(it["volume"]) / 100.0,
                "amount": float("nan"), "turnover": float("nan"),
            })
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        raise ValueError(f"新浪无数据 {code}")
    df = pd.DataFrame(rows).drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    df["name"] = ""
    df["source"] = "sina"
    return df


# ---------------------------------------------------------------- 统一入口
def sources_status() -> dict:
    return {"em": em_status(), "tx": BR_TX.status(),
            "ths": BR_THS.status(), "sina": BR_SINA.status()}


def _fetch_kline_raw(code: str, beg: str, end: str, adjust: str, kind: str) -> pd.DataFrame:
    """按 东财 -> 腾讯 -> 同花顺 -> 新浪 降级取原始日线。

    失败要分清两种，别混成一句"全部数据源不可用"：
    - 个股级（NoDataError）：源能连，但这只票没有这段数据 -> 任务层应记下来跳过、继续跑
    - 源级（SourceError）：源整体被限流/反爬 -> 任务层应冷却等一会儿再试
    """
    errs = []
    src_fails = 0
    code_fails = 0

    def _note(tag: str, e: Exception) -> None:
        nonlocal src_fails, code_fails
        errs.append(f"{tag}:{str(e)[:60]}")
        if is_source_error(e):
            src_fails += 1
        else:
            code_fails += 1

    if em_available():
        try:
            df = _fetch_em(code, beg, end, adjust, kind)
            _em_ok()
            return df
        except Exception as e:  # noqa: BLE001
            _note("em", e)
            if is_source_error(e):
                _em_trip(str(e)[:120])

    if BR_TX.available():
        try:
            df = _fetch_tx(code, beg, end, adjust, kind)
            BR_TX.ok()
            return df
        except Exception as e:  # noqa: BLE001
            _note("tx", e)
            BR_TX.trip(f"{code} {type(e).__name__}", src=is_source_error(e))

    if kind == "stock" and BR_THS.available():
        try:
            df = _fetch_ths(code, beg, end, adjust, kind)
            BR_THS.ok()
            return df
        except Exception as e:  # noqa: BLE001
            _note("ths", e)

    # 新浪这个接口只有**不复权**价：只允许写 none（以及指数的 none/qfq，指数没有除权）。
    # 早先没有这道闸，em/tx/ths 全挂时新浪会把不复权价写进 *_qfq.csv，
    # 结果是「整段重抓触发守卫 / 每次补最新都报漂移」这种时好时坏的症状。
    if adjust == "none" or kind == "index":
        if BR_SINA.available():
            try:
                df = _fetch_sina(code, beg, end, adjust, kind)
                BR_SINA.ok()
                return df
            except Exception as e:  # noqa: BLE001
                _note("sina", e)
                BR_SINA.trip(f"{code} {type(e).__name__}", src=is_source_error(e))
    else:
        errs.append("sina:不复权源，已禁止写入前复权缓存")

    # 全部冷却/失败后，若东财已过熔断则再试一次
    if em_available():
        try:
            df = _fetch_em(code, beg, end, adjust, kind)
            _em_ok()
            return df
        except Exception as e:  # noqa: BLE001
            errs.append(f"em2:{str(e)[:60]}")

    detail = " | ".join(errs)
    if code_fails and not src_fails:
        # 源都连得上，只是这只票（新股/退市/停牌/源不覆盖）没数据：别让任务层以为源挂了
        raise NoDataError("数据源里没有这只票的数据（" + detail + "）")
    raise SourceError("全部数据源不可用（" + detail + "）")


def _atomic_write_csv(df: pd.DataFrame, path: str) -> None:
    """先写 .tmp 再 os.replace：进程中途被杀不会留下半截 CSV（半截文件会让下一次读缓存直接报错）。"""
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.2)
    os.replace(tmp, path)


def _atomic_write_json(obj, path: str) -> None:
    """JSON 也要原子写：快照/名称缓存约 1.3MB，多个请求线程同时 open("w") 原地覆盖会写出
    「前半段是我的、后半段是你的」这种交错文件，JSON 直接解析失败，
    接着每次搜索都被迫去请求在线接口，源一限流就整块搜索报错。"""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.2)
    os.replace(tmp, path)


def _cache_path(code: str, adjust: str, kind: str) -> str:
    prefix = "idx_" if kind == "index" else ""
    return os.path.join(KLINE_DIR, f"{prefix}{code}_{adjust}.csv")


def _sane_prices(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """剔掉明显不可能的 K 线。

    前复权在早期年份会出现负价（高分红股），有些源直接返回 0.006 这种"接近 0 的残值"，
    它们能通过 close>0 却会把收益率算成几十万倍。这里只按"物理上不可能"剔除。
    """
    if df is None or df.empty:
        return df, 0
    d = df.copy()
    for col in ("open", "close", "high", "low"):
        d[col] = pd.to_numeric(d[col], errors="coerce")
    n0 = len(d)
    # 只做"不可能存在"的判定：四价必须同时为正、high 不低于 low。
    # 不用"相对中位数"这类闸门——长历史里低价格是真实存在的（老股价便宜），
    # 相对闸门会把合法的早期行情当成脏数据删掉。
    d = d[d["close"].notna() & (d["close"] > 0.01)]
    for col in ("open", "high", "low"):
        if col in d.columns:
            d = d[d[col].isna() | (d[col] > 0.01)]
    bad_hl = d[["high", "low"]].notna().all(axis=1)
    d = d[~bad_hl | (d["high"] >= d["low"])]
    return d.reset_index(drop=True), int(n0 - len(d))


def _pre_segment(seg: pd.DataFrame, first_date: str, first_close: float,
                 max_jump: float = 0.6) -> pd.DataFrame | None:
    """从抓回来的段落里截出"能与缓存首根接得上"的连续前段。

    前复权在早年会是负价/接近 0 的残值，剔掉这些行后序列会留下巨大跳变；
    这里从锚点往回走，遇到单日 |涨跌| > 60%（A 股不可能发生）就停，
    避免把残值段当成真实历史拼进去。
    """
    if seg is None or seg.empty:
        return None
    s = seg[seg["date"] <= first_date].sort_values("date").reset_index(drop=True)
    if s.empty:
        return None
    closes = [float(x) for x in s["close"].tolist()]
    if first_close <= 0 or abs(closes[-1] / first_close - 1) > 0.005:
        return None
    keep_from = 0
    for i in range(len(closes) - 1, 0, -1):
        if abs(closes[i] / closes[i - 1] - 1) > max_jump:
            keep_from = i
            break
    pre = s.iloc[keep_from:]
    pre = pre[pre["date"] < first_date]
    return pre if not pre.empty else None


def _scaled_pre(seg: pd.DataFrame, old: pd.DataFrame, first: str,
                max_spread: float = 0.003) -> tuple[pd.DataFrame | None, float]:
    """接缝价格对不上时，先看是不是"只差一个常数因子"。

    同一只票不同源的前复权，因子可能差一截（都锚定今天，但除权处理不同）；
    若重叠区 close 比值恒定（离散度 < 0.3%），按该比例把前段等比缩放就能拼，
    收益率序列完全不变。比例不恒定说明两段口径本质不同，就不拼。
    """
    if seg is None or seg.empty:
        return None, 0.0
    ov = seg[seg["date"] >= first][["date", "close"]]
    if ov.empty:
        return None, 0.0
    m = old[["date", "close"]].merge(ov, on="date", suffixes=("_o", "_s"))
    if len(m) < 10:
        return None, 0.0
    ratio = pd.to_numeric(m["close_o"], errors="coerce") / pd.to_numeric(m["close_s"], errors="coerce")
    ratio = ratio.replace([float("inf"), float("-inf")], pd.NA).dropna()
    if len(ratio) < 10:
        return None, 0.0
    scale = float(ratio.median())
    if not (scale > 0) or float((ratio / scale - 1).abs().max()) > max_spread:
        return None, 0.0
    scaled = seg.copy()
    for col in ("open", "close", "high", "low"):
        scaled[col] = pd.to_numeric(scaled[col], errors="coerce") * scale
    pre = _pre_segment(scaled, first, float(pd.to_numeric(old["close"], errors="coerce").iloc[0]))
    return pre, scale


def _rebuild_full(code: str, want_start: str, end: str, adjust: str,
                  kind: str) -> pd.DataFrame | None:
    """整段重抓：从同一个源、同一个复权口径把 want_start~end 重新拉一遍。

    什么时候用：缓存头是"旧口径"（比如几年前的腾讯前复权），新源给的因子跟它不成比例，
    硬拼会在接缝处留一段假跳空。这时候唯一正确的做法是丢掉旧序列、整段重取。
    """
    want_c = want_start.replace("-", "")
    cur_end = end.replace("-", "")
    chunks = []
    for _ in range(4):
        try:
            seg = _fetch_kline_raw(code, want_c, cur_end, adjust, kind)
        except Exception:  # noqa: BLE001
            break
        seg, _ = _sane_prices(seg)
        if seg is None or seg.empty:
            break
        chunks.append(seg)
        earliest = str(seg["date"].iloc[0])
        if earliest <= want_start:
            break
        nxt = (datetime.strptime(earliest, "%Y-%m-%d") - timedelta(days=3)).strftime("%Y%m%d")
        if nxt >= cur_end:
            break
        cur_end = nxt
    if not chunks:
        return None
    df = pd.concat(chunks, ignore_index=True)
    df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    df, _ = _sane_prices(df)
    df, _ = _trim_junk_head(df)
    if df is None or df.empty:
        return None
    r = pd.to_numeric(df["close"], errors="coerce").pct_change().abs()
    if float(r.max() or 0) > 0.6:       # 拼完还有"物理上不可能"的跳变，说明源本身不连续
        return None
    return df


def _trim_junk_head(df: pd.DataFrame, max_std: float = 0.15, win: int = 20,
                    confirm: int = 40) -> tuple[pd.DataFrame, int]:
    """砍掉序列开头的"噪声历史"。

    腾讯/同花顺的前复权在很早年份会返回量级失真的序列：价格看着连续、接缝也接得上，
    但日涨跌 20~40%，跟该股后来的波动率完全不是一个东西。用 20 日滚动波动率找
    "稳定起点"：从第一段连续 `confirm` 根都不超阈值的地方开始保留。
    """
    if df is None or len(df) < win + confirm:
        return df, 0
    d = df.sort_values("date").reset_index(drop=True)
    r = pd.to_numeric(d["close"], errors="coerce").pct_change()
    roll = r.rolling(win).std()
    bad = (roll > max_std).fillna(False).tolist()
    start = 0
    n = len(bad)
    i = 0
    while i < n:
        if bad[i]:
            i += 1
            continue
        j = i
        while j < min(n, i + confirm) and not bad[j]:
            j += 1
        if j - i >= confirm:
            start = i
            break
        i = j
    if start <= 0:
        return d, 0
    keep = d.iloc[start:].reset_index(drop=True)
    return keep, int(len(d) - len(keep))


def _vol_ok(seg: pd.DataFrame, ref_std: float, lo: float = 0.25, hi: float = 4.0) -> bool:
    """前段"波动量级"必须和缓存段同一数量级。

    腾讯的前复权在很老的年份会给出"真实价 ÷10 左右"的噪声序列：价格连续、接缝也接得上，
    但日涨跌动辄 20~40%，显然是错的。用波动率比 + 极端涨跌占比就能把它挡掉。
    """
    if seg is None or len(seg) < 10:
        return True
    r = pd.to_numeric(seg["close"], errors="coerce").pct_change().dropna()
    if r.empty:
        return True
    sd = float(r.std())
    if ref_std > 0 and (sd / ref_std < lo or sd / ref_std > hi):
        return False
    return float((r.abs() > 0.25).mean()) <= 0.02


# ---------------------------------------------------------------- 历史前段补全
HEAD_FLOOR = "2015-01-01"      # 默认补到 2015 年（数据源深度上限由各家自己决定）
HEAD_STAMP_TTL = 86400         # 同一只票的"补历史"一天内不重复打源


def backfill_head(code: str, want_start: str = "1990-01-01", adjust: str = "qfq",
                  kind: str = "stock", end: str | None = None, force: bool = False) -> dict:
    """把缓存**往前**补：本地 K 线常因首次抓取只拿到近千根，起点停在 2024 之类。

    做法：以缓存第一根为锚，向数据源要 `want_start ~ 第一根+12 天` 的前段；
    前段与缓存有重叠区，若重叠区收盘价偏差 >0.5%（前复权因子不同源），
    就退回"整段重抓"而不是硬拼，避免接缝处价格断层。

    返回 {ok, code, before, after, added, first_date, last_date, source, note}
    """
    code = str(code).strip()
    if not code.isdigit() or len(code) != 6:
        raise ValueError("股票代码需为 6 位数字")
    want_start = want_start or "1990-01-01"
    end = end or datetime.now().strftime("%Y-%m-%d")
    path = _cache_path(code, adjust, kind)
    stamp_key = f"head:{kind}:{code}:{adjust}"
    miss_key = f"headmiss:{kind}:{code}:{adjust}"
    out = {"ok": True, "code": code, "before": None, "after": None, "added": 0,
           "first_date": "", "last_date": "", "source": "", "note": ""}

    if not os.path.exists(path):
        return {**out, "ok": False, "note": "本地没有这只票的缓存，先正常加载一次"}

    try:
        old = pd.read_csv(path, dtype={"date": str})
    except Exception as e:  # noqa: BLE001
        return {**out, "ok": False, "note": f"缓存读取失败：{e}"}
    if old.empty:
        return {**out, "ok": False, "note": "缓存为空"}

    old = old.sort_values("date").reset_index(drop=True)
    old, dropped = _sane_prices(old)
    old, junk = _trim_junk_head(old)
    dropped += junk
    if old.empty:
        return {**out, "ok": False, "note": "缓存里没有可用价格（前复权全为负/残值），需要整段重抓"}
    first = str(old["date"].iloc[0])
    out["before"] = first
    out["first_date"] = first
    out["last_date"] = str(old["date"].iloc[-1])

    if dropped:
        # 顺手把缓存里的残值/负价行清掉（不然后面所有收益率都会被它们放大成天文数字）
        old.to_csv(path, index=False)
        out["dropped"] = dropped
        out["note"] = f"已清掉 {dropped} 根异常K线（前复权负价/残值）"

    if not force and want_start >= first:
        out["note"] = (out["note"] + "；" if out["note"] else "") + "缓存已经覆盖到请求区间"
        return out
    if not force and _recently_checked(stamp_key, HEAD_STAMP_TTL):
        out["note"] = (out["note"] + "；" if out["note"] else "") + "今天已经补过历史，先不重复打源"
        return out
    if not force and _recently_checked(miss_key, 1800):
        out["note"] = (out["note"] + "；" if out["note"] else "") + "30 分钟内试过，源没有更早的行情"
        return out

    want_c = want_start.replace("-", "")
    src = ""
    added_total = 0
    transient = False              # 源这次只回了"锚点之后"的片段（多半是被限流降级），不打长期点
    _ref_tail = pd.to_numeric(old["close"], errors="coerce").tail(250)
    ref_std = float(_ref_tail.pct_change().dropna().std() or 0)

    # 备源（腾讯）单次只回看 8 年，所以按"锚点向前推"多轮抓，每轮最多往前 8 年
    for _round in range(5):
        first = str(old["date"].iloc[0])
        first_close = float(pd.to_numeric(old["close"], errors="coerce").iloc[0])
        if first <= want_start:
            break
        anchor = (datetime.strptime(first, "%Y-%m-%d") + timedelta(days=12)).strftime("%Y%m%d")
        try:
            head = _fetch_kline_raw(code, want_c, anchor, adjust, kind)
        except Exception as e:  # noqa: BLE001
            if _round == 0:
                out.update({"ok": False, "note": f"前段抓取失败：{str(e)[:80]}"})
                return out
            break
        head, _ = _sane_prices(head)
        pre = _pre_segment(head, first, first_close)
        scale_used = 0.0
        if pre is None or pre.empty:
            # 接缝对不上：若只是差一个常数因子，就等比对齐后照拼
            pre, scale_used = _scaled_pre(head, old, first)
            if pre is not None and not pre.empty and not _vol_ok(pre, ref_std):
                pre, scale_used = None, 0.0
            if pre is not None and not pre.empty and "source" in pre.columns and scale_used:
                pre = pre.copy()
                pre["source"] = pre["source"].astype(str) + "+比例对齐"
        if pre is None or pre.empty:
            # 源这次只回了"锚点当天及之后"的片段（被限流降到新浪/只剩近段），属于临时状态
            seg_le = 0 if head is None or head.empty else int((head["date"] <= first).sum())
            if seg_le == 0:
                transient = True
            break                      # 往前没有可用历史了（或接缝对不上）
        if not _vol_ok(pre, ref_std):
            break                      # 前复权在这些年份是失真序列，改走下面的后复权换算
        if scale_used:
            note = (f"前段（{pre['date'].iloc[0]}~{pre['date'].iloc[-1]}）与缓存不同源，按重叠段比例×{scale_used:.4f} 对齐："
                    "收益率不变，绝对价格按缓存口径换算")
            out["note"] = (out["note"] + "；" + note) if out["note"] else note
        src = str(head["source"].iloc[-1]) if "source" in head.columns else src
        merged = pd.concat([pre, old], ignore_index=True)
        merged = merged.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
        step = int(len(merged) - len(old))
        added_total += step
        old = merged
        if step < 40:                  # 一轮只退回来不到两个月，再往下打源不划算
            break

    merged = old
    out["added"] = added_total

    # 最后一道：前段跟缓存复权口径不一致（比值不是常数）时，只能整段重抓。
    # 只在"重抓后不丢历史"的前提下才替换，绝不把更深的历史换浅。
    if added_total == 0 and not transient:
        old_first, old_last = str(merged["date"].iloc[0]), str(merged["date"].iloc[-1])
        if old_first > want_start:
            rebuild = _rebuild_full(code, want_start, end, adjust, kind)
            if rebuild is not None and not rebuild.empty:
                new_first, new_last = str(rebuild["date"].iloc[0]), str(rebuild["date"].iloc[-1])
                if new_first < old_first and new_last >= old_last:
                    note = (f"整段重抓：原缓存首根 {old_first} 与新源复权口径不成比例，"
                            f"已按同源重取为 {new_first}~{new_last}（价格按新源前复权口径）")
                    out["note"] = (out["note"] + "；" + note) if out["note"] else note
                    merged = rebuild
                    added_total = int(len(rebuild) - len(old))
                    out["added"] = added_total
                    src = str(rebuild["source"].iloc[-1]) if "source" in rebuild.columns else src

    # 前复权到今天就意味着"越早越便宜"，高分红股（茅台类）早年前复权价会变负，
    # 那些行被剔掉后 qfq 就到不了上市日。用后复权同段等比换算补上：
    # 后复权与前复权只差一个常数因子，收益率完全一致，只是价格不是当年成交价。
    # 只有 qfq 一根都没补到（卡在负价/噪声区）才走这条路，避免每只票都白打 4 次源。
    for _round in range(4 if added_total == 0 else 0):
        first = str(merged["date"].iloc[0])
        first_close = float(pd.to_numeric(merged["close"], errors="coerce").iloc[0])
        if first <= want_start:
            break
        anchor = (datetime.strptime(first, "%Y-%m-%d") + timedelta(days=12)).strftime("%Y%m%d")
        try:
            hfq = _fetch_kline_raw(code, want_c, anchor, "hfq", kind)
        except Exception:  # noqa: BLE001
            break
        hfq, _ = _sane_prices(hfq)
        if hfq is None or hfq.empty:
            break
        ov = hfq[hfq["date"] >= first][["date", "close"]]
        m = merged[["date", "close"]].merge(ov, on="date", suffixes=("_q", "_h"))
        if len(m) < 3:
            break
        ratio = m["close_q"] / m["close_h"]
        scale = float(ratio.median())
        if not (scale > 0) or float((ratio / scale - 1).abs().max()) >= 0.005:
            break                      # 两个复权口径不成比例，宁可不拼
        scaled = hfq.copy()
        for col in ("open", "close", "high", "low"):
            scaled[col] = pd.to_numeric(scaled[col], errors="coerce") * scale
        scaled, _ = _sane_prices(scaled)
        pre = _pre_segment(scaled, first, first_close)
        if pre is None or pre.empty:
            break
        if not _vol_ok(pre, ref_std, lo=0.2, hi=4.0):
            break                      # 后复权换算段也不对劲：宁可不补
        if "source" in pre.columns:
            pre["source"] = pre["source"].astype(str) + "+hfq换算"
        merged = pd.concat([pre, merged], ignore_index=True)
        merged = merged.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
        added_total += int(len(pre))
        note = (f"前段（{pre['date'].iloc[0]}~{pre['date'].iloc[-1]}）由后复权×{scale:.4f} 等比换算："
                "前复权在这些年份已为负价，换算段涨跌幅与后复权一致、价格不是当年成交价")
        out["note"] = (out["note"] + "；" + note) if out["note"] else note

    out["added"] = added_total

    if merged.empty:
        out.update({"ok": False, "note": "合并后为空，未写入"})
        return out
    _atomic_write_csv(merged, path)
    out.update({
        "after": str(merged["date"].iloc[0]),
        "first_date": str(merged["date"].iloc[0]),
        "last_date": str(merged["date"].iloc[-1]),
        "source": src,
        "bars": int(len(merged)),
    })
    if added_total == 0 and not out["note"]:
        out["note"] = "数据源也没有更早的行情（已到它能给的最深处）"
    # 补到了就 1 天内不再打源；什么都没补到只压 6 小时，避免"一次失败锁一天"；
    # 但如果是"源只回了近段"这种临时降级，就完全不打点，下次照样再试
    if added_total > 0:
        _mark_checked(stamp_key)
    elif not transient:
        _mark_checked(miss_key)
    return out



# ---- 尾部校验时间戳：避免每次打开页面都为"当天"补拉一次数据 ----
STAMP_FILE = os.path.join(CACHE_DIR, "fetch_stamp.json")
_stamp_lock = threading.Lock()
_stamps: dict[str, float] | None = None


def _load_stamps() -> dict[str, float]:
    global _stamps
    with _stamp_lock:
        if _stamps is None:
            try:
                with open(STAMP_FILE, "r", encoding="utf-8") as f:
                    _stamps = {k: float(v) for k, v in json.load(f).items()}
            except Exception:  # noqa: BLE001
                _stamps = {}
        return _stamps


def _mark_checked(key: str) -> None:
    st = _load_stamps()
    st[key] = time.time()
    try:
        with open(STAMP_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:  # noqa: BLE001
        pass


def _recently_checked(key: str, ttl: float = 600) -> bool:
    return time.time() - _load_stamps().get(key, 0) < ttl


def get_kline(code: str, start: str = "2015-01-01", end: str | None = None,
              adjust: str = "qfq", kind: str = "stock", refresh: bool = False) -> pd.DataFrame:
    """返回起止区间日线：date open high low close volume amount turnover name"""
    code = str(code).strip()
    if not code.isdigit() or len(code) != 6:
        raise ValueError("股票代码需为 6 位数字")
    end = end or datetime.now().strftime("%Y-%m-%d")
    start = start or "1990-01-01"
    path = _cache_path(code, adjust, kind)
    stamp_key = f"{kind}:{code}:{adjust}"

    df = pd.DataFrame()
    if os.path.exists(path) and not refresh:
        try:
            df = pd.read_csv(path, dtype={"date": str})
        except Exception:  # noqa: BLE001
            df = pd.DataFrame()

    if df.empty:
        df = _fetch_kline_raw(code, "19900101", end.replace("-", ""), adjust, kind)
        if not df.empty:
            df, _ = _sane_prices(df)
            df, _ = _trim_junk_head(df)
            df.to_csv(path, index=False)
            _mark_checked(stamp_key)
    else:
        last = str(df["date"].iloc[-1])
        if last < end and not _recently_checked(stamp_key):
            beg = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=15)).strftime("%Y%m%d")
            try:
                tail = _fetch_kline_raw(code, beg, end.replace("-", ""), adjust, kind)
            except Exception:  # noqa: BLE001
                tail = pd.DataFrame()
            _mark_checked(stamp_key)
            if not tail.empty:
                overlap = tail[tail["date"] <= last]
                need_full = False
                if not overlap.empty:
                    cached_close = float(df.loc[df["date"] == last, "close"].iloc[0])
                    new_close = float(overlap["close"].iloc[-1])
                    if cached_close > 0 and abs(new_close / cached_close - 1) > 0.005:
                        need_full = True
                if need_full:
                    try:
                        full = _fetch_kline_raw(code, "19900101", end.replace("-", ""), adjust, kind)
                        if not full.empty:
                            df = full
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    new_rows = tail[tail["date"] > last]
                    if not new_rows.empty:
                        df = pd.concat([df, new_rows], ignore_index=True)
                    if "name" in tail.columns and tail["name"].iloc[-1]:
                        df["name"] = tail["name"].iloc[-1]
                df.to_csv(path, index=False)

    # 前段缺失（首次抓取常只拿到近千根，起点停在 2024 之类）→ 往前回补历史。
    # 统一在这里做，缓存刚抓的也算：只要请求起点早于缓存首根就补。
    if not df.empty and str(df["date"].iloc[0]) > start:
        try:
            backfill_head(code, want_start=max(str(start), HEAD_FLOOR),
                          adjust=adjust, kind=kind, end=end)
            df = pd.read_csv(path, dtype={"date": str})
        except Exception:  # noqa: BLE001
            pass

    if df.empty:
        return df
    # 兜底源（尤其是腾讯的深历史前复权）可能出现非正价格/残值，直接丢弃脏行
    df, _ = _sane_prices(df)
    if df.empty:
        return df
    df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    out = df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)
    return out


# ---------------------------------------------------------------- 一键补最新
def refresh_tail(code: str, adjust: str = "qfq", kind: str = "stock",
                 end: str | None = None) -> dict:
    """强制向数据源校验并补/覆盖最新一根日线（绕过 600s 尾部节流）。

    与 get_kline 的差别：
    - 不做 _recently_checked 判断，点了就一定去拉；
    - 缓存里已有"当天"的半根 K 线（盘中）时，用最新数据**覆盖**该行，而不是干等到第二天；
    - 返回本次新增/覆盖了几根、最新一根的日期与收盘价，便于界面提示"数据到哪了"。

    返回 {ok, code, added, updated, last_date, last_close, prev_close, chg, pct,
          source, bars, date_is_today}
    """
    code = str(code).strip()
    if not code.isdigit() or len(code) != 6:
        raise ValueError("股票代码需为 6 位数字")
    today = datetime.now().strftime("%Y-%m-%d")
    end = end or today
    path = _cache_path(code, adjust, kind)
    stamp_key = f"{kind}:{code}:{adjust}"

    old = pd.DataFrame()
    if os.path.exists(path):
        try:
            old = pd.read_csv(path, dtype={"date": str})
        except Exception:  # noqa: BLE001
            old = pd.DataFrame()

    def _summary(frame: pd.DataFrame, added: int, updated: int, src: str, mode: str) -> dict:
        frame = frame[pd.to_numeric(frame["close"], errors="coerce") > 0]
        last_row = frame.iloc[-1]
        prev = float(frame["close"].iloc[-2]) if len(frame) > 1 else float(last_row["close"])
        lc = float(last_row["close"])
        return {
            "ok": True, "code": code, "mode": mode,
            "added": int(added), "updated": int(updated),
            "last_date": str(last_row["date"]), "last_close": round(lc, 3),
            "prev_close": round(prev, 3),
            "chg": round(lc - prev, 3),
            "pct": round((lc / prev - 1) * 100, 2) if prev > 0 else 0.0,
            "source": src, "bars": int(len(frame)),
            "date_is_today": str(last_row["date"]) == today,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    # 缓存缺失：整段拉
    if old.empty:
        df = _fetch_kline_raw(code, "19900101", end.replace("-", ""), adjust, kind)
        if df.empty:
            return {"ok": False, "code": code, "msg": "数据源没有返回数据"}
        df = df[pd.to_numeric(df["close"], errors="coerce") > 0]
        _atomic_write_csv(df, path)
        _mark_checked(stamp_key)
        src = str(df["source"].iloc[-1]) if "source" in df.columns else "cache"
        info = _summary(df, len(df), 0, src, "full")
        info["date_is_today"] = info["last_date"] == today
        return info

    last = str(old["date"].iloc[-1])
    beg = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=20)).strftime("%Y%m%d")
    try:
        tail = _fetch_kline_raw(code, beg, end.replace("-", ""), adjust, kind)
    except NoDataError as e:
        # 源能连、但这只票在源里没有对应数据（新股/退市/源不覆盖）：不是限流，别让用户白等
        _mark_checked(stamp_key)
        return {"ok": False, "code": code, "mode": "no-data",
                "msg": "源里没有这只票的数据（%s）；没有写入，缓存保持原样" % str(e)[:160]}
    except RuntimeError as e:
        # 把「哪个源挂了」原样带出去，不要掩盖成一句"没有返回数据"
        return {"ok": False, "code": code, "mode": "no-source",
                "msg": "前复权源全部不可用（%s）；没有写入，缓存保持原样" % str(e)[:200]}
    _mark_checked(stamp_key)
    if tail is None or tail.empty:
        return {"ok": False, "code": code, "msg": "数据源没有返回数据（可能被限流，稍后再点一次）"}
    tail = tail[pd.to_numeric(tail["close"], errors="coerce") > 0]
    if tail.empty:
        return {"ok": False, "code": code, "msg": "数据源返回的价格异常"}

    # 除权检测：只看"已经收盘、盘中不会再变"的旧行（留出最近 3 根）
    need_full = False
    stable = old.iloc[:max(0, len(old) - 4)]
    ov = tail[tail["date"] <= last]
    if not stable.empty and not ov.empty:
        m = stable.merge(ov[["date", "close"]], on="date", suffixes=("_o", "_n"))
        if len(m):
            drift = (m["close_n"] / m["close_o"] - 1).abs().max()
            need_full = bool(drift > 0.005)

    if need_full:
        try:
            full = _fetch_kline_raw(code, "19900101", end.replace("-", ""), adjust, kind)
            if not full.empty:
                full = full[pd.to_numeric(full["close"], errors="coerce") > 0]
                # 守卫：整段重抓只能「更全」——首根不能让历史变浅、末根不能倒退、根数不能变少。
                # 数据源常年只回近 8 年，一旦放开就会把 2015 年前的历史截掉，这种宁可不动。
                f_first = str(full["date"].iloc[0])
                o_first = str(old["date"].iloc[0])
                f_last = str(full["date"].iloc[-1])
                o_last = str(old["date"].iloc[-1])
                if f_first > o_first or f_last < o_last or len(full) < len(old):
                    return {"ok": False, "code": code, "mode": "full-refused",
                            "msg": (f"整段重抓会丢历史（首根 {o_first}→{f_first}，"
                                    f"根数 {len(old)}→{len(full)}），已跳过；"
                                    f"先用「⤒ 补历史」回补再刷新"),
                            "last_date": o_last, "added": 0, "updated": 0}
                _atomic_write_csv(full, path)
                src = str(full["source"].iloc[-1]) if "source" in full.columns else "cache"
                return _summary(full, len(full) - len(old), 0, src, "full")
        except Exception:  # noqa: BLE001
            pass
        # 检测到复权因子漂移，但整段重抓没拿到可用数据：绝不把两种因子拼在一起，直接跳过
        return {"ok": False, "code": code, "mode": "drift",
                "msg": "检测到复权因子漂移但整段重抓失败，已跳过（不混拼口径）",
                "last_date": last, "added": 0, "updated": 0}

    merged = pd.concat([old, tail], ignore_index=True)
    merged = merged.drop_duplicates(subset=["date"], keep="last")
    merged = merged.sort_values("date").reset_index(drop=True)
    added = int((~tail["date"].isin(set(old["date"]))).sum())
    joined = merged.merge(old[["date", "close"]], on="date", suffixes=("_n", "_o"))
    updated = int(((joined["close_n"].astype(float) - joined["close_o"].astype(float)).abs()
                   > 1e-9).sum())
    if "name" in tail.columns and tail["name"].iloc[-1]:
        merged["name"] = tail["name"].iloc[-1]
    _atomic_write_csv(merged, path)
    src = str(tail["source"].iloc[-1]) if "source" in tail.columns else "cache"
    info = _summary(merged, added, updated, src, "tail")
    info["date_is_today"] = info["last_date"] == today
    return info


# ---------------------------------------------------------------- 实时报价（新浪）
SINA_HQ = "https://hq.sinajs.cn/list="
SINA_HQ_HEADERS = {"Referer": "https://finance.sina.com.cn/", "Accept": "*/*"}


def realtime_quotes(codes: list[str], kind: str = "stock") -> dict[str, dict]:
    """新浪实时快照（盘中有效）：code -> {name, price, prev_close, open, high, low,
    volume, amount, date, time, chg, pct, realtime}。

    单次最多 60 只；任何异常都返回已拿到的部分，调用方自行回落到本地全市场快照。
    """
    syms: dict[str, str] = {}
    for c in codes:
        c = str(c).strip()
        if c.isdigit() and len(c) == 6:
            syms[tx_symbol(c, kind)] = c
    if not syms:
        return {}

    out: dict[str, dict] = {}
    keys = list(syms)
    for i in range(0, len(keys), 60):
        batch = keys[i:i + 60]
        try:
            with _sem:
                r = _get_session().get(SINA_HQ + ",".join(batch),
                                       headers={**HEADERS, **SINA_HQ_HEADERS},
                                       timeout=(3.05, 8))
            if r.status_code != 200:
                continue
            text = r.content.decode("gbk", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        for line in text.splitlines():
            if "hq_str_" not in line or '="' not in line:
                continue
            try:
                head, body = line.split("=", 1)
                code = syms.get(head.replace("var hq_str_", "").strip())
                f = body.strip().strip(";").strip('"').split(",")
                if not code or len(f) < 32 or not f[0]:
                    continue
                o, pc, px = float(f[1]), float(f[2]), float(f[3])
                hi, lo = float(f[4]), float(f[5])
                vol, amt = float(f[8] or 0), float(f[9] or 0)
                if px <= 0:                       # 停牌/集合竞价前新浪给 0，用昨收兜底
                    px = pc
                if px <= 0:
                    continue
                out[code] = {
                    "code": code, "name": f[0],
                    "price": round(px, 3), "prev_close": round(pc, 3),
                    "open": round(o, 3) if o > 0 else None,
                    "high": round(hi, 3) if hi > 0 else None,
                    "low": round(lo, 3) if lo > 0 else None,
                    "volume": vol, "amount": amt,
                    "date": f[30], "time": f[31],
                    "chg": round(px - pc, 3),
                    "pct": round((px / pc - 1) * 100, 2) if pc > 0 else 0.0,
                    "realtime": True,
                }
            except Exception:  # noqa: BLE001
                continue
    return out


# ---------------------------------------------------------------- 全市场快照
SNAP_CACHE = os.path.join(CACHE_DIR, "snapshot.json")
_snap_lock = threading.Lock()
_snap_write_lock = threading.Lock()   # 只保护「写 snapshot.json / names.json」这一步


def _load_snap_file() -> list[dict]:
    """读本地快照。解析失败**不再静默返回空**：坏文件挪到 _broken 并打日志，
    否则表现就是「搜索/选股突然全空、还每次去请求已被限流的源」。"""
    if not os.path.exists(SNAP_CACHE):
        return []
    try:
        with open(SNAP_CACHE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return d
        print(f"[datasource] 快照文件结构异常（{type(d).__name__}），忽略", flush=True)
        return []
    except Exception as e:  # noqa: BLE001
        print(f"[datasource] 快照文件损坏（{type(e).__name__}: {str(e)[:80]}），已隔离到 _broken/", flush=True)
        try:
            bd = os.path.join(KLINE_DIR, "_broken")
            os.makedirs(bd, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            os.replace(SNAP_CACHE, os.path.join(bd, f"snapshot.{ts}.corrupt.json"))
        except Exception:  # noqa: BLE001
            pass
        return []


_snap_fail_until = 0.0   # 快照接口刚失败过：60 秒内别再试，否则每次敲搜索键都要等 5 秒重试


def _save_snap(rows: list[dict]) -> None:
    """把快照写盘（含"只抓到一部分"的情况）。

    东财 clist 要翻 70 页，中途常被掐断。以前只有"全部抓完"才写盘，
    于是每次搜索/关系图谱都要重新翻一遍 40 秒，还大概率失败。
    现在抓到多少存多少：东财按**市值降序**分页，所以前几页正好是市值最大的那批，
    取前 50/100 名做选股池是准的；page 上限也保证不会存进错乱顺序。
    """
    with _snap_write_lock:
        try:
            _atomic_write_json(rows, SNAP_CACHE)
        except Exception:  # noqa: BLE001
            pass
        try:
            with _names_lock:
                nm = _name_cache_load()
                nm.update({s["code"]: s["name"] for s in rows if s.get("name")})
                _atomic_write_json(nm, NAMES_FILE)
        except Exception:  # noqa: BLE001
            pass


def get_snapshot(force: bool = False, max_age: int = 600, try_remote: bool = True) -> list[dict]:
    """全市场快照（代码/名称/价格/市值/PE/PB/行业）。接口失败时退回旧缓存。

    try_remote=False：**只读本地快照、绝不联网**。搜索框每次敲键都调它，
    不能让一次输入等 2 秒去撞一个已知被限流的接口。
    """
    global _snap_fail_until
    with _snap_lock:
        if not force and os.path.exists(SNAP_CACHE):
            if time.time() - os.path.getmtime(SNAP_CACHE) < max_age:
                cached = _load_snap_file()
                if cached:
                    return cached

    cached_now = _load_snap_file()
    if not try_remote:
        if cached_now:
            return cached_now
        raise SourceError("本地快照不可用（搜索不主动联网，名称仍可正常搜到）")

    # 东财在冷却期内不必再试，直接用本地快照，避免首屏白等
    if not em_available():
        if cached_now:
            return cached_now

    if not force and time.time() < _snap_fail_until:
        if cached_now:
            return cached_now
        raise SourceError("快照接口上一轮刚失败，%d 秒内不再重试" % int(_snap_fail_until - time.time()))

    url = "https://push2.eastmoney.com/api/qt/clist/get"
    fields = "f2,f3,f5,f6,f9,f12,f14,f20,f21,f23,f100"
    out: list[dict] = []
    total = None
    page = 1
    try:
        while True:
            payload = _get_json(url, {
                "pn": page, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2, "fid": "f20",
                "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
                "fields": fields,
            }, retry=2, pace=True)
            data = payload.get("data") or {}
            if total is None:
                total = data.get("total") or 0
            diff = data.get("diff") or []
            if isinstance(diff, dict):
                diff = list(diff.values())
            if not diff:
                break
            for d in diff:
                code = str(d.get("f12") or "")
                if len(code) != 6 or not code.isdigit():
                    continue

                def num(k):
                    v = d.get(k)
                    if v in ("-", None, ""):
                        return None
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        return None

                out.append({
                    "code": code, "name": str(d.get("f14") or ""),
                    "price": num("f2"), "pct": num("f3"),
                    "volume": num("f5"), "amount": num("f6"),
                    "pe": num("f9"), "pb": num("f23"),
                    "mktcap": num("f20"), "float_cap": num("f21"),
                    "industry": str(d.get("f100") or ""),
                })
            if len(out) >= total or page > 70:
                break
            page += 1
    except Exception as e:  # noqa: BLE001
        print(f"[datasource] 快照接口异常：{e}（已抓 {len(out)} 条，先按已抓部分用）", flush=True)
        _snap_fail_until = time.time() + 60      # 60 秒内别再撞同一面墙
        cached = _load_snap_file()
        if cached and len(cached) >= len(out):
            return cached
        if out:
            _save_snap(out)          # 部分结果也要落盘，否则每个请求都白等 40 秒
            return out
        raise

    if out:
        _save_snap(out)
    return out


def _norm_name(s: str) -> str:
    """名称归一化：全角转半角（Ａ→A）、去掉所有空白、转大写。

    不清洗的话「万  科Ａ」（两个空格 + 全角 A）搜「万科」永远搜不到。
    """
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", "", s)
    return s.upper()


_UNIV = {"ts": 0.0, "rows": []}
_univ_lock = threading.Lock()


def local_universe(force: bool = False) -> list[dict]:
    """本地股票全集（code + name），来源：data/cache/names.json ∪ data/kline 文件名。

    这是搜索/下拉的**主数据源**：本地文件，永不因在线接口限流而失败。
    """
    with _univ_lock:
        if not force and _UNIV["rows"] and time.time() - _UNIV["ts"] < 300:
            return _UNIV["rows"]

    names = {}
    try:
        names = _name_cache_load() or {}
    except Exception:  # noqa: BLE001
        names = {}
    rows: dict[str, str] = {c: n for c, n in names.items() if str(c).isdigit() and n}

    # 缓存文件里出现、但 names.json 里没有的代码，至少能以代码自身被搜到
    try:
        for fn in os.listdir(KLINE_DIR):
            m = re.match(r"^(\d{6})_(?:qfq|hfq|none)\.csv$", fn)
            if m and m.group(1) not in rows:
                rows[m.group(1)] = m.group(1)
    except Exception:  # noqa: BLE001
        pass

    out = [{"code": c, "name": n} for c, n in sorted(rows.items())]
    with _univ_lock:
        _UNIV["ts"] = time.time()
        _UNIV["rows"] = out
    return out


def search_stocks(keyword: str, limit: int = 20) -> dict:
    """搜索：**本地优先**，在线快照只用来补价格和行业，取不到就留空。

    返回 {"items": [...], "universe": N, "note": ""}。
    旧实现整条链路绑在 get_snapshot()（东财 clist）上，那个接口一被限流，
    搜索就直接抛「请求失败: push2.eastmoney.com」，一条结果都不给。
    """
    kw = (keyword or "").strip()
    if not kw:
        return {"items": [], "universe": 0, "note": ""}
    kl = _norm_name(kw)
    univ = local_universe()

    exact, prefix, sub = [], [], []
    for r in univ:
        code, name = r["code"], r["name"]
        if code == kw:
            exact.append(r)
        elif code.startswith(kw):
            prefix.append(r)
        elif kl and kl in _norm_name(name):
            sub.append(r)
    hits = (exact + prefix + sub)[:limit]

    items = [{"code": r["code"], "name": r["name"], "price": None, "pct": None,
              "industry": "", "source": "local"} for r in hits]
    note = ""
    if items:
        # 价格/行业是锦上添花：只读本地快照，拿不到就留空，绝不让搜索失败或变慢
        try:
            snap = {s["code"]: s for s in get_snapshot(try_remote=False)}
        except Exception:  # noqa: BLE001
            snap = {}
            note = "价格列留空：本地快照不可用，名称与代码来自本地库"
        for it in items:
            s = snap.get(it["code"])
            if s:
                it["price"], it["pct"] = s.get("price"), s.get("pct")
                it["industry"] = s.get("industry") or ""
    return {"items": items, "universe": len(univ), "note": note}


def market_pool(n: int = 100, board: str = "all", exclude_st: bool = True,
                exclude_bj: bool = True) -> list[dict]:
    snap = get_snapshot()
    rows = []
    for s in snap:
        if s["mktcap"] is None or s["price"] is None:
            continue
        code = s["code"]
        if exclude_st and ("ST" in s["name"].upper() or "退" in s["name"]):
            continue
        if exclude_bj and code.startswith(("4", "8", "92")):
            continue
        if board == "main" and not code.startswith(("60", "000", "001", "002", "003")):
            continue
        if board == "gem" and not code.startswith(("300", "301")):
            continue
        if board == "star" and not code.startswith(("688", "689")):
            continue
        rows.append(s)
    rows.sort(key=lambda x: x["mktcap"] or 0, reverse=True)
    return rows[:n]


def bulk_download(codes: list[str], start: str, end: str, adjust: str = "qfq",
                  workers: int = 3, progress_cb=None) -> dict:
    result: dict[str, int] = {}
    done = 0
    lock = threading.Lock()

    def work(c):
        nonlocal done
        rows = -1
        try:
            rows = len(get_kline(c, start, end, adjust))
        except Exception:  # noqa: BLE001
            pass
        with lock:
            result[c] = rows
            done += 1
            if progress_cb:
                progress_cb(done, len(codes))
        return rows

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, codes))
    return result


def clear_cache() -> int:
    n = 0
    for f in os.listdir(KLINE_DIR):
        try:
            os.remove(os.path.join(KLINE_DIR, f))
            n += 1
        except OSError:
            pass
    return n

# ---------------------------------------------------------------------------
# 分红送转因子：当前复权源（东财 push2his / 腾讯 / 同花顺）全部不可用时，
# 用「本地不复权序列 + 东财分红送转明细」自己算前复权，避免把不复权价写进 *_qfq.csv。
# 除权除息日 d 的因子 = (前收 - 每股派息) / (1 + 每股送转) / 前收，
# d 之前的所有价格乘该因子（累积），锚定最新交易日（最新日因子恒为 1）。
# ---------------------------------------------------------------------------
BONUS_API = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def bonus_events(code: str, timeout: int = 12) -> list:
    """东财分红送转明细 -> [{ex_date, cash(每股派息), share(每股送转)}]，按除权日升序。"""
    params = {
        "reportName": "RPT_SHAREBONUS_DET", "columns": "ALL", "source": "WEB", "client": "WEB",
        "filter": '(SECURITY_CODE="%s")' % code, "pageSize": "200", "pageNumber": "1",
        "sortColumns": "EX_DIVIDEND_DATE", "sortTypes": "1",
    }
    r = requests.get(BONUS_API, params=params, headers={**HEADERS, "Referer": "https://data.eastmoney.com/"},
                     timeout=timeout)
    rows = ((r.json() or {}).get("result") or {}).get("data") or []
    out = []
    for b in rows:
        ex = str(b.get("EX_DIVIDEND_DATE") or "")[:10]
        if len(ex) != 10:
            continue
        try:
            cash = float(b.get("PRETAX_BONUS_RMB") or 0) / 10.0
            # BONUS_IT_RATIO 已经是「送股+转增」的合计（IT_RATIO 是其中转增分项），
            # 两者相加会把转增算两遍（实测 001212 的 10转3 会被算成 10转6）
            share = float(b.get("BONUS_IT_RATIO") or b.get("BONUS_RATIO") or b.get("IT_RATIO") or 0) / 10.0
        except (TypeError, ValueError):
            continue
        if cash <= 0 and share <= 0:
            continue
        out.append({"ex_date": ex, "cash": cash, "share": share})
    out.sort(key=lambda x: x["ex_date"])
    return out


def apply_adjust_factor(raw: pd.DataFrame, events: list, adjust: str = "qfq") -> pd.DataFrame:
    """把不复权序列按分红送转因子换算成前复权(qfq)/后复权(hfq)。"""
    df = raw.copy()
    df["date"] = df["date"].astype(str).str[:10]
    df = df.sort_values("date").reset_index(drop=True)
    fac = pd.Series(1.0, index=df.index)
    applied = 0
    for ev in events:
        idx = df.index[df["date"] >= ev["ex_date"]]
        if not len(idx):
            continue
        i = int(idx[0])
        if i == 0:
            continue
        p_prev = float(df.loc[i - 1, "close"])
        if p_prev <= 0:
            continue
        f = (p_prev - ev["cash"]) / (1.0 + ev["share"]) / p_prev
        if f <= 0:
            continue
        if adjust == "qfq":
            fac.loc[: i - 1] *= f
        else:  # hfq：除权日及以后反向放大
            fac.loc[i:] /= f
        applied += 1
    for c in ("open", "high", "low", "close"):
        if c in df.columns:
            df[c] = (df[c].astype(float) * fac).round(3)
    df["source"] = "rebuilt"
    return df, applied



def bonus_events_bulk(codes: list, chunk: int = 60, timeout: int = 20) -> dict:
    """一次问多只的分红送转（东财支持 SECURITY_CODE in (...)，比一只一请求快几十倍）。"""
    out = {}
    codes = [str(c).strip() for c in codes if str(c).strip().isdigit()]
    for i in range(0, len(codes), chunk):
        part = codes[i:i + chunk]
        flt = '(SECURITY_CODE in ("%s"))' % '","'.join(part)
        params = {
            "reportName": "RPT_SHAREBONUS_DET",
            "columns": "SECURITY_CODE,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,BONUS_IT_RATIO,BONUS_RATIO,IT_RATIO,ASSIGN_PROGRESS",
            "source": "WEB", "client": "WEB", "filter": flt,
            "pageSize": "5000", "pageNumber": "1",
            "sortColumns": "EX_DIVIDEND_DATE", "sortTypes": "1",
        }
        try:
            r = requests.get(BONUS_API, params=params,
                             headers={**HEADERS, "Referer": "https://data.eastmoney.com/"}, timeout=timeout)
            rows = ((r.json() or {}).get("result") or {}).get("data") or []
        except Exception:  # noqa: BLE001
            rows = []
        for b in rows:
            code = str(b.get("SECURITY_CODE") or "")
            prog = str(b.get("ASSIGN_PROGRESS") or "")
            if prog and "实施" not in prog:   # 只有已实施的方案才真除权，预案不能拿去调价
                continue
            ex = str(b.get("EX_DIVIDEND_DATE") or "")[:10]
            if len(ex) != 10:
                continue
            try:
                cash = float(b.get("PRETAX_BONUS_RMB") or 0) / 10.0
                share = float(b.get("BONUS_IT_RATIO") or b.get("BONUS_RATIO") or b.get("IT_RATIO") or 0) / 10.0
            except (TypeError, ValueError):
                continue
            if cash <= 0 and share <= 0:
                continue
            out.setdefault(code, []).append({"ex_date": ex, "cash": cash, "share": share})
    for k in out:
        seen = set()
        uniq = []
        for e in sorted(out[k], key=lambda x: x["ex_date"]):
            key = (e["ex_date"], round(e["cash"], 4), round(e["share"], 6))
            if key in seen:
                continue
            seen.add(key)
            uniq.append(e)
        out[k] = uniq
    return out


def rebuild_adjust_file(code: str, adjust: str = "qfq", kind: str = "stock",
                        events: list | None = None) -> dict:
    """用本地不复权缓存(+新浪补最新)重建 qfq/hfq 文件。只在复权源全挂时做数据修复用。"""
    path = _cache_path(code, adjust, kind)
    raw_path = _cache_path(code, "none", kind)
    if os.path.exists(raw_path):
        raw = pd.read_csv(raw_path)
    else:
        # 没有单独的不复权底稿时：如果这个 qfq 文件本身就是「整段新浪不复权」，
        # 那它自己就是底稿（这正是要修的那种文件）
        cur = pd.read_csv(path) if os.path.exists(path) else None
        if cur is None or cur.empty or "source" not in cur.columns:
            return {"ok": False, "code": code, "msg": "没有不复权底稿，无法重建"}
        srcs = cur["source"].astype(str)
        # 「整段新浪」或「新浪占绝大多数、尾部只有几行别的源」都算可本地重建：
        # 后者只取新浪那部分当底稿，尾部那几行由 _fetch_sina 补回来。
        is_sina = srcs == "sina"
        if not len(srcs) or srcs.iloc[0] != "sina" or is_sina.mean() < 0.9:
            return {"ok": False, "code": code,
                    "msg": "该文件不是以新浪不复权为主，本地没有可比对的底稿，请用 --refetch 重抓"}
        raw = cur[is_sina]
    if raw is None or raw.empty:
        return {"ok": False, "code": code, "msg": "本地没有不复权底稿，无法重建"}
    raw = raw.copy()
    raw["date"] = raw["date"].astype(str).str[:10]
    # 用新浪（不复权，真实可用）补齐本地底稿的缺口与最新交易日
    try:
        tail = _fetch_sina(code, (raw["date"].max() or "19900101").replace("-", ""),
                           datetime.now().strftime("%Y%m%d"), "none", kind)
        tail["date"] = tail["date"].astype(str).str[:10]
        raw = pd.concat([raw, tail], ignore_index=True).drop_duplicates(subset=["date"], keep="last")
    except Exception:  # noqa: BLE001
        pass
    if events is None:
        events = bonus_events(code)
    df, applied = apply_adjust_factor(raw, events, adjust)
    _atomic_write_csv(df, path)
    return {"ok": True, "code": code, "adjust": adjust, "bars": int(len(df)),
            "first": str(df["date"].iloc[0]), "last": str(df["date"].iloc[-1]),
            "events": applied, "last_close": float(df["close"].iloc[-1])}

def heal_qfq_tail(code: str, kind: str = "stock", dry: bool = False, events: list | None = None) -> dict:
    """把 *_qfq.csv 尾部那段「新浪不复权」行情换算回前复权口径（保留原有历史，不重抓）。

    背景：em/tx/ths 全挂时旧代码用新浪（不复权）续写了 qfq 文件，同一文件里
    前段是前复权、尾段是不复权。这里只做口径纠正：
      · 新浪段：qfq_t = 不复权_t × Π(该日之后发生的除权因子)
      · 旧段  ：整体 × Π(新浪段内发生的全部除权因子)（旧段基准日在新段之前，
                新段期间新发生的除权会让旧段整体偏移，这是"漂移"的根源）
      · 段内没有除权时，两段都不动（无除权的前复权 ≡ 不复权），零误伤。
    """
    path = _cache_path(code, "qfq", kind)
    if not os.path.exists(path):
        return {"ok": False, "code": code, "msg": "没有 qfq 缓存"}
    df = pd.read_csv(path)
    if df.empty or "source" not in df.columns:
        return {"ok": False, "code": code, "msg": "缓存结构不认识"}
    df["date"] = df["date"].astype(str).str[:10]
    srcs = df["source"].astype(str).tolist()
    if srcs[-1] != "sina":
        return {"ok": True, "code": code, "changed": 0, "msg": "尾部不是新浪段，无需纠正"}
    i = len(df) - 1
    while i > 0 and srcs[i - 1] == "sina":
        i -= 1
    if i == 0:
        return {"ok": True, "code": code, "changed": 0, "msg": "整文件都是新浪段，需整段重建"}
    if events is None:
        try:
            events = bonus_events(code)
        except Exception:  # noqa: BLE001
            events = []
    t1 = df.loc[i, "date"]
    inside = [e for e in events if e["ex_date"] > t1]
    if not inside:
        # 段内没有除权 → 价格一根都不用动，但把 source 标成 healed，
        # 表示「这段已经核对过，口径与前复权一致」，下次体检就不会再把它列成待修。
        if not dry:
            df.loc[df.index[i:], "source"] = "healed"
            _atomic_write_csv(df, path)
        return {"ok": True, "code": code, "changed": 0, "seg_start": t1,
                "msg": "新浪段内没有除权，口径本来一致"}

    seg = list(df.index[i:])
    px = ("open", "high", "low", "close")
    applied = 0
    k_old = 1.0
    for ev in inside:
        j = df.index[df["date"] >= ev["ex_date"]]
        if not len(j):
            continue
        j = int(j[0])
        if j <= i:
            continue
        p_prev = float(df.loc[j - 1, "close"])
        if p_prev <= 0:
            continue
        f = (p_prev - ev["cash"]) / (1.0 + ev["share"]) / p_prev
        if f <= 0:
            continue
        k_old *= f
        for c in px:  # 除权日之前的段内行乘 f
            df.loc[[x for x in seg if x < j], c] = (df.loc[[x for x in seg if x < j], c].astype(float) * f).round(3)
        applied += 1
    # 旧段整体缩放
    if abs(k_old - 1) > 1e-9:
        for c in px:
            df.loc[list(df.index[:i]), c] = (df.loc[list(df.index[:i]), c].astype(float) * k_old).round(3)
    df.loc[seg, "source"] = "healed"
    if not dry:
        _atomic_write_csv(df, path)
    return {"ok": True, "code": code, "changed": int(len(seg)), "seg_start": t1,
            "events": applied, "old_seg_factor": round(k_old, 6),
            "last_close": round(float(df.loc[len(df) - 1, "close"]), 3),
            "prev_close": round(float(df.loc[i - 1, "close"]), 3)}
