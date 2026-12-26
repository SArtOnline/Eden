# -*- coding: utf-8 -*-
"""批量直填「只缺最后一根」的日线（新浪批量快照，100 只/次）。

## 为什么要有这个模块

`datasource.refresh_tail()` 是**逐只**请求 + **逐只**读写全量 CSV。5000 只票要 1 小时以上，
这期间只要东财/腾讯任一源限流熔断就会半途停下 —— 这是「补全部最新又慢又容易失败」的主因。

实测 5000 只里 99% 的票只差**最后 1 根**。新浪 `hq.sinajs.cn/list=` 一次能拿 100 只的
今开/昨收/现价/最高/最低/成交量/成交额/日期，51 次请求（约 10 秒）就能把这些票全填上，
剩下真正有缺口的票（除权、停牌、缺多根）再走 `refresh_tail` 单只慢路径。

## 为什么可以写进「前复权」文件

前复权序列的**最新一根永远等于真实成交价**（复权只调整历史，不动最新价）。所以只要
「目标日之前没有发生除权」，直接用不复权快照补最后一根，与 qfq 口径完全一致。

除权一旦发生，缓存里的最后一根会用**旧基准**，而快照的「昨收」是**新基准**，两者必然对不上。
本模块就用这个差做校验（阈值 0.15%），对不上就整只交给 `refresh_tail` 去判断是否整段重抓。

## 校验（任何一条不过 → 不写，进 fallback）

1. 快照 `date` == 目标交易日（盘中/停牌/源异常都会被挡掉）
2. 本地表头正好 10 列、最后日期 == 目标日的前一交易日（缺口 >1 根交给慢路径）
3. `|快照昨收 / 本地最后一根收盘 - 1| <= 0.15%`（除权 / 复权基准漂移）
4. 开高低收都 > 0，且 `high >= max(open, close)`、`low <= min(open, close)`
5. 追加前确认文件末字节，缺换行先补换行（绝不覆盖已有行）
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import datasource as ds

COLS = ["date", "open", "close", "high", "low", "volume", "amount", "turnover", "name", "source"]
SINA_URL = "https://hq.sinajs.cn/list="
SINA_HEADERS = {
    "Referer": "https://finance.sina.com.cn/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "*/*",
}
BATCH = 100                 # 每次请求多少只（实测 100 只约 17KB / 0.15s）
MAX_DRIFT = 0.0015          # 昨收 vs 本地收盘，超过 0.15% 视为除权/基准漂移 → 走慢路径
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_local = threading.local()


def _session() -> requests.Session:
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(SINA_HEADERS)
        _local.s = s
    return s


def sina_symbol(code: str) -> str:
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


# ---------------------------------------------------------------- 本地扫描
def tail_info(path: str) -> tuple[str, float, int]:
    """读文件尾部，返回 (最后日期, 最后收盘, 表头列数)。只读 4KB，不加载全量。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size <= 0:
                return "", 0.0, 0
            f.seek(0)
            header = f.readline().decode("utf-8", "ignore").strip()
            ncol = len(header.split(",")) if header else 0
            f.seek(max(0, size - 4096))
            chunk = f.read().decode("utf-8", "ignore")
        rows = [x for x in chunk.splitlines() if x.strip()]
        for ln in reversed(rows):
            parts = ln.split(",")
            if len(parts) >= 3 and DATE_RE.match(parts[0].strip()):
                try:
                    return parts[0].strip(), float(parts[2]), ncol
                except ValueError:
                    continue
        return "", 0.0, ncol
    except Exception:  # noqa: BLE001
        return "", 0.0, 0


def scan_local(paths: dict, workers: int = 8) -> dict:
    """并行扫一批文件的尾部：{code: (date, close, ncol)}"""
    out = {}

    def one(item):
        c, p = item
        out[c] = tail_info(p)

    items = list(paths.items())
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(one, items))
    return out


# ---------------------------------------------------------------- 新浪批量
def _get(url: str, tries: int = 3) -> str:
    last = ""
    for i in range(tries):
        try:
            r = _session().get(url, timeout=(3.05, 10))
            if r.status_code == 200 and r.content:
                return r.content.decode("gbk", "ignore")
            last = "HTTP %s" % r.status_code
        except Exception as e:  # noqa: BLE001
            last = "%s: %s" % (type(e).__name__, str(e)[:80])
        time.sleep(0.5 * (2 ** i))
    raise RuntimeError(last or "新浪批量接口不可用")


def _parse(txt: str) -> dict:
    out = {}
    for line in txt.splitlines():
        if '="' not in line:
            continue
        head, body = line.split('="', 1)
        sym = head.rsplit("hq_str_", 1)[-1].strip()
        if len(sym) < 8:
            continue
        code = sym[2:]
        p = body.rstrip('";').split(",")
        if len(p) < 32:
            continue
        try:
            out[code] = {
                "name": (p[0] or "").strip(),
                "open": float(p[1] or 0), "prev": float(p[2] or 0),
                "close": float(p[3] or 0), "high": float(p[4] or 0),
                "low": float(p[5] or 0), "vol": float(p[8] or 0),
                "amt": float(p[9] or 0), "date": (p[30] or "").strip(),
            }
        except ValueError:
            continue
    return out


def fetch_batch(codes: list) -> dict:
    url = SINA_URL + ",".join(sina_symbol(c) for c in codes)
    return _parse(_get(url))


# ---------------------------------------------------------------- 追加写入
def _fmt(v: float, nd: int = 3) -> str:
    if v is None:
        return ""
    s = ("%%.%df" % nd) % v
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def append_bar(path: str, bar: dict) -> bool:
    """把一根新 K 线追加到 CSV 末尾。

    只用 append 语义：先定位到末尾确认最后一个字节是换行，不是就先补一个换行，
    然后再写整行 —— 这样永远不会碰到已有内容（比 rewrite 全量安全得多）。
    """
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([
        bar["date"], _fmt(bar["open"]), _fmt(bar["close"]), _fmt(bar["high"]),
        _fmt(bar["low"]), _fmt(bar["volume"], 2),
        _fmt(bar["amount"], 2) if bar.get("amount") else "",
        "", bar.get("name", ""), bar.get("source", "sina-bulk"),
    ])
    line = buf.getvalue().encode("utf-8")
    try:
        with open(path, "r+b") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size <= 0:
                return False
            f.seek(size - 1)
            if f.read(1) != b"\n":
                line = b"\n" + line
            f.write(line)
            f.flush()
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 主流程
def fill_bulk(codes: list, paths: dict, target: str, prev: str,
              progress=None, stop=None, workers: int = 2) -> dict:
    """把「本地只缺最后一根」的票用批量快照补齐。

    返回 {filled, fallback[list], errors[list], seconds, requested}
    """
    t0 = time.time()
    filled = 0
    fallback: list[str] = []
    errors: list[str] = []
    batch = max(1, min(BATCH, len(codes) or 1))
    todo = list(codes)
    lock = threading.Lock()

    def one(chunk: list) -> None:
        nonlocal filled
        if stop and stop():
            with lock:
                fallback.extend(chunk)
            return
        try:
            data = fetch_batch(chunk)
        except Exception as e:  # noqa: BLE001
            with lock:
                fallback.extend(chunk)
                if len(errors) < 20:
                    errors.append("批量接口失败：%s" % str(e)[:120])
            if progress:
                progress(len(chunk))
            return
        for c in chunk:
            bar = data.get(c)
            ok = False
            if bar and bar["date"] == target:
                d, close, ncol = tail_info(paths[c])
                # 1) 本地必须正好停在目标日的前一交易日，且表头是 10 列
                if ncol == 10 and d == prev and close > 0:
                    # 2) 昨收校验：除权/复权基准漂移一律交给慢路径
                    drift = abs(bar["prev"] / close - 1.0) if bar["prev"] > 0 else 1.0
                    o, h, l, cl = bar["open"], bar["high"], bar["low"], bar["close"]
                    sane = (o > 0 and h > 0 and l > 0 and cl > 0
                            and h >= max(o, cl) - 1e-6 and l <= min(o, cl) + 1e-6)
                    if drift <= MAX_DRIFT and sane:
                        ok = append_bar(paths[c], {
                            "date": target, "open": o, "close": cl, "high": h, "low": l,
                            "volume": bar["vol"] / 100.0,     # 新浪给「股」，缓存统一「手」
                            "amount": bar["amt"], "name": bar["name"],
                            "source": "sina-bulk",
                        })
            with lock:
                if ok:
                    filled += 1
                else:
                    fallback.append(c)
        if progress:
            progress(len(chunk))

    chunks = [todo[i:i + batch] for i in range(0, len(todo), batch)]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(one, chunks))
    return {"filled": filled, "fallback": fallback, "errors": errors,
            "seconds": round(time.time() - t0, 2), "requested": len(codes),
            "batches": len(chunks)}


def _cli() -> None:
    import argparse
    import glob
    ap = argparse.ArgumentParser(description="批量直填 K 线最后一根（自测用）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--target", default="")
    ap.add_argument("--prev", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(ds.KLINE_DIR, "*_qfq.csv")))
    files = [f for f in files if not os.path.basename(f).startswith("idx_")]
    paths = {os.path.basename(f).split("_")[0]: f for f in files}
    if a.limit:
        paths = dict(list(paths.items())[:a.limit])
    target = a.target or _index_last()
    prev = a.prev
    if not prev:
        prev = _prev_trade_date(target)
    info = scan_local(paths)
    codes = [c for c, (d, cl, n) in info.items() if d == prev and n == 10]
    print("target=%s prev=%s 候选=%d/%d" % (target, prev, len(codes), len(paths)))
    if a.dry:
        for c in codes[:5]:
            print("  %s -> %s" % (c, info[c]))
        return
    r = fill_bulk(codes, paths, target, prev)
    print("filled=%d fallback=%d err=%s %.2fs" % (r["filled"], len(r["fallback"]),
                                                  r["errors"][:2], r["seconds"]))


def _prev_trade_date(target: str) -> str:
    """从沪深300 指数缓存里取目标日的前一个交易日。"""
    days = _index_days()
    before = [d for d in days if d < target]
    return before[-1] if before else ""


def _index_last() -> str:
    """沪深300 指数缓存里的最后一个交易日（= 大盘最新一根）。"""
    days = _index_days()
    return days[-1] if days else ""


def _index_days() -> list:
    p = os.path.join(ds.KLINE_DIR, "idx_000300_none.csv")
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            chunk = f.read().decode("utf-8", "ignore")
        days = [x.split(",")[0].strip() for x in chunk.splitlines()
                if x.strip() and DATE_RE.match(x.split(",")[0].strip())]
        return sorted(set(days))
    except Exception:  # noqa: BLE001
        return []


if __name__ == "__main__":
    _cli()


# ---------------------------------------------------------------- 新浪日线（补多根）
SINA_K_URL = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
              "?symbol={s}&scale=240&ma=no&datalen={n}")


def _tail_name(path: str) -> str:
    """从 CSV 末尾那根读股票名（第 9 列），补写时不丢名字。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            tail = f.read().decode("utf-8", "ignore")
        lines = [x for x in tail.splitlines() if x.strip()]
        if not lines:
            return ""
        parts = next(csv.reader([lines[-1]]))
        return parts[8].strip() if len(parts) > 8 else ""
    except Exception:  # noqa: BLE001
        return ""


def fetch_klines(code: str, n: int = 25, tries: int = 2) -> list:
    """拉最近 n 根不复权日线（volume 股 → 手）。"""
    url = SINA_K_URL.format(s=sina_symbol(code), n=n)
    raw = None
    for i in range(tries):
        try:
            r = _session().get(url, timeout=(3.05, 8))
            if r.status_code == 200 and r.content:
                raw = r.content.decode("utf-8", "replace")
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4 * (2 ** i))
    if raw is None:
        raise RuntimeError("新浪日线接口不可用")
    s = raw.strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    if not s or s == "null":
        return []
    try:
        arr = json.loads(s)
    except ValueError:
        return []
    out = []
    for r in arr or []:
        try:
            d = str(r.get("day") or "")[:10]
            if len(d) != 10:
                continue
            out.append({
                "date": d,
                "open": float(r["open"]), "close": float(r["close"]),
                "high": float(r["high"]), "low": float(r["low"]),
                "volume": float(r.get("volume") or 0) / 100.0,   # 股 → 手
                "amount": 0.0,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fill_sina_k(paths: dict, n: int = 25, workers: int = 6,
                progress=None, stop=None) -> dict:
    """用新浪日线把「本地落后但没除权」的票一次补多根。

    返回 {filled, rows, skipped, fallback[list], errors[list], seconds, requested}
    """
    t0 = time.time()
    stats = {"filled": 0, "rows": 0, "skipped": 0, "fallback": [], "errors": [],
             "seconds": 0.0, "requested": len(paths)}
    lock = threading.Lock()
    done = [0]
    items = sorted(paths.items())

    def one(item):
        code, path = item
        if stop and stop():
            return
        try:
            date, close, _ncol = tail_info(path)
        except Exception as e:  # noqa: BLE001
            with lock:
                stats["errors"].append({"code": code, "msg": "尾部读取失败 %s" % str(e)[:60]})
            return
        try:
            bars = fetch_klines(code, n)
        except Exception as e:  # noqa: BLE001
            with lock:
                stats["fallback"].append({"code": code, "msg": str(e)[:80]})
            return
        if not bars:
            with lock:
                stats["fallback"].append({"code": code, "msg": "无日线"})
            return
        idx = -1
        for i, b in enumerate(bars):
            if b["date"] == date:
                idx = i
                break
        if idx < 0:
            with lock:
                stats["fallback"].append({"code": code, "msg": "本地末根 %s 不在新浪序列" % date})
            return
        if idx == len(bars) - 1:
            with lock:
                stats["skipped"] += 1
            return
        base = bars[idx]["close"]
        if not base or not close or abs(close / base - 1.0) > MAX_DRIFT:
            with lock:
                stats["fallback"].append({"code": code, "msg": "基准漂移 %.2f%%" % (
                    abs(close / base - 1.0) * 100 if base else 0.0)})
            return
        name = _tail_name(path)
        wrote = 0
        for b in bars[idx + 1:]:
            if append_bar(path, {
                "date": b["date"], "open": b["open"], "close": b["close"],
                "high": b["high"], "low": b["low"], "volume": b["volume"],
                "amount": 0.0, "name": name, "source": "sina-kl",
            }):
                wrote += 1
            else:
                break
        with lock:
            if wrote:
                stats["filled"] += 1
                stats["rows"] += wrote
            else:
                stats["errors"].append({"code": code, "msg": "写入失败"})
        if progress:
            with lock:
                done[0] += 1
                try:
                    progress(code, wrote)
                except Exception:  # noqa: BLE001
                    pass

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(one, items))
    stats["seconds"] = round(time.time() - t0, 2)
    return stats
