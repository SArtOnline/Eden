# -*- coding: utf-8 -*-
"""给 ashare/tailsync.py 追加「新浪日线补多根」通道（sina-kl）。

背景：批量快照（hq.sinajs.cn）只能给最后一根；而本地普遍缺 12-24、12-25 两根。
新浪的 KLineData 日线接口一次能回最近 N 根不复权日线（实测 0.15~0.21s / 12 根），
而且它在东财、腾讯被限流时依然可用，正好拿来补多根。

口径：前复权序列的最新若干根等于真实成交价（复权只调整历史），所以只要本地最后一根
在新浪序列里能对上（|本地收盘 / 新浪同日收盘 - 1| <= 0.15%），说明这段时间没发生除权，
后面几根可以直接追加；对不上就整只交给 refresh_tail 慢路径。
"""
import ast
import io

P = r"C:\Users\Administrator\Doubao\chats\2026-12-19\new-chat-1\ashare-lab\ashare\tailsync.py"

ADD = '''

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
'''

s = io.open(P, encoding="utf-8").read()
assert "def fetch_klines" not in s, "已打过补丁"
if "\nimport json" not in s:
    s = s.replace("\nimport io", "\nimport io\nimport json", 1)
s = s.rstrip("\n") + "\n" + ADD
ast.parse(s)
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("tailsync patched ok, lines=", s.count("\n"))
