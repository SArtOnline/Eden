"""真实合作关系的抽取与存储。

**口径**：只认「公司自己披露的、点名了另一家 A 股」的关系——来源是东方财富 F10 的
「经营范围 / 主营构成 / 经营评述 / 核心题材」（对应年报、半年报原文），每条关系都带
原文句子做证据，可回溯。抓不到就留空，**不用行业相似度凑数**。

与 `ashare/chainmap.py` 的分工：
- `chainmap`：行业级链路（食品饮料 → 农产品加工是上游），是「结构推演」，不是真实订单。
- `relations`：披露级关系（「公司向 XX 采购基板」「XX 为公司客户」），是真实合作关系。

方向只看谓词，不猜：
- 句子里出现「采购 / 供应商 / 由…供应」→ X 是上游（`up`，画在原材料列）
- 出现「客户 / 销售 / 供货 / 订单 / 中标」→ X 是下游（`down`，画在销售或服务列）
- 只有「合作 / 签署 / 联合 / 共建 / 合资」→ 记为 `peer`（合作，画在中间列）
- 谓词冲突（同一句里两个方向都出现）→ 方向留空 `none`，界面上不猜上下游

排除：保荐、承销、审计、开户、托管、授信、质押、担保、律师/会计师事务所、股东/董事、
股权激励、回购、质押——这些是金融与治理关系，不是业务合作，出现即丢弃该句。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable

DATA = Path(__file__).resolve().parent.parent / "data" / "cache"
STORE = DATA / "relations.json"
F10_DIR = DATA / "f10"

SUFFIXES = ("股份有限公司", "有限公司", "集团股份", "控股集团", "股份", "集团", "控股", "科技")

# 出现即视为「不是业务关系」的句子直接丢掉
BAD_WORDS = (
    "保荐", "承销", "审计", "开户", "托管", "授信", "质押", "担保", "律师事务所",
    "会计师事务所", "股权激励", "回购", "股东", "持股", "增持", "减持", "收购",
    "控股权", "权益变动", "要约收购", "并购", "董事", "监事", "高级管理人员",
    "评级", "研报", "募集资金",
)

# 「根据上海钢联数据」「据 Wind 统计」这类只是引用数据源，不是合作关系
SOURCE_ONLY = re.compile(r"(根据|据|引用|来源)[^，。;；]{0,14}(数据|统计|报告|显示|研报|公告)")

UP_WORDS = ("采购", "供应商", "供应", "购入", "购买", "原材料由", "配套供应")
DOWN_WORDS = ("客户", "销售", "供货", "订单", "中标", "采购方", "下游", "配套给", "供应给")
PEER_WORDS = ("合作", "签署", "协议", "联合", "共建", "合资", "参股", "战略")

SPLIT = re.compile(r"[。！？；\n]")


def norm_name(x: str) -> str:
    """公司简称归一：全角字母转半角、去空格、去常见后缀（保留 ≥3 字的骨架）。"""
    s = (x or "").replace("Ａ", "A").replace("Ｂ", "B").replace(" ", "").replace("\u3000", "")
    s = s.replace("（", "(").replace("）", ")")
    for suf in SUFFIXES:
        if s.endswith(suf) and len(s) - len(suf) >= 3:
            s = s[: -len(suf)]
            break
    return s


def build_name_index(snapshot: Iterable[dict]) -> dict[str, str]:
    """归一简称 → 代码。同一简称对应多个代码时丢弃（宁缺毋滥，避免张冠李戴）。"""
    bucket: dict[str, list[str]] = {}
    for s in snapshot:
        k = norm_name(s.get("name", ""))
        if len(k) < 4:          # 3 字及以下太容易误撞（如「东方」「中国」）
            continue
        bucket.setdefault(k, []).append(s["code"])
    return {k: v[0] for k, v in bucket.items() if len(v) == 1}


def _is_word_char(ch: str) -> bool:
    """汉字 / 字母 / 数字都算「词内」。"""
    if not ch:
        return False
    return ("\u4e00" <= ch <= "\u9fff") or ch.isalnum()


# 简称前面出现这些字，说明简称是独立的（「公司与X」「向X采购」「、X、」），不是更长名字的一部分
CONNECTORS = set("与和及或为向从在对给由的等是也将就均都并而但又再则因以于至到被让令使同跟比按据经还已所把")


def _left_boundary_ok(sent: str, pos: int) -> bool:
    """只看左边界：前一字是「实义汉字」时多半是更长名字的一部分（「英国新能源科技公司」里的「国新能源」）。"""
    if pos <= 0:
        return True
    before = sent[pos - 1]
    if not _is_word_char(before):
        return True
    return before in CONNECTORS


def _classify(window: str) -> tuple[str, str] | None:
    """按窗口内的谓词判定关系类型与方向：返回 (kind, direction) 或 None（不算关系）。"""
    up = any(w in window for w in UP_WORDS)
    down = any(w in window for w in DOWN_WORDS)
    peer = any(w in window for w in PEER_WORDS)
    if up and down:
        return ("supplier" if peer else "none"), "none"      # 上下游同现，方向不猜
    if up:
        return "supplier", "up"
    if down:
        return "client", "down"
    if peer:
        return "partner", "none"
    return None


def extract_edges(text: str, own_code: str, index: dict[str, str],
                  source: str = "", report_date: str = "") -> list[dict]:
    """从一段披露文本里抽出「点名了其它 A 股」的关系边。

    每个边：{code, name, kind, direction, evidence, source, report_date}
    kind: client（下游客户）/ supplier（上游供应商）/ partner（合作）/ none（方向不明）
    """
    if not text:
        return []
    out: dict[tuple[str, str], dict] = {}
    for sent in SPLIT.split(text):
        sent = sent.strip()
        if len(sent) < 8:
            continue
        if any(w in sent for w in BAD_WORDS) or SOURCE_ONLY.search(sent):
            continue
        for k, code in index.items():
            if code == own_code or k not in sent:
                continue
            # 词边界：简称不能是更长名字的子串（「英国新能源科技公司」里的「国新能源」不算）
            ok_pos = None
            start = 0
            while True:
                pos = sent.find(k, start)
                if pos < 0:
                    break
                if _left_boundary_ok(sent, pos):
                    ok_pos = pos
                    break
                start = pos + 1
            if ok_pos is None:
                continue
            pos = ok_pos
            win = sent[max(0, pos - 16): pos + len(k) + 16]
            got = _classify(win)
            if not got:                        # 没有任何业务谓词，只是顺带提到，不算关系
                continue
            kind, d = got
            clean = re.sub(r"[\s\u3000]+", " ", sent).strip()
            ev = clean if len(clean) <= 160 else clean[:157] + "…"
            key = (code, kind)
            if key in out:                     # 同一对同一类型只留第一条证据
                continue
            out[key] = {"code": code, "name": k, "kind": kind, "direction": d,
                        "evidence": ev, "source": source, "report_date": report_date}
    return sorted(out.values(), key=lambda x: (x["kind"], x["code"]))


# ------------------------------------------------------------------ 抓取（东财 F10）
import requests  # noqa: E402

EM_BASE = "https://emweb.securities.eastmoney.com/PC_HSF10/{}/PageAjax?code={}"
EM_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
              "Referer": "https://emweb.securities.eastmoney.com/"}


def em_code(code: str) -> str:
    if code[0] == "6":
        return "SH" + code
    if code[0] in "48":
        return "BJ" + code
    return "SZ" + code


def fetch_disclosure(code: str, timeout: float = 20.0) -> tuple[str, list[str]]:
    """取该公司的披露文本：经营评述（年报/半年报原文）+ 经营范围 + 主营构成 + 核心题材。

    返回（拼接文本, 来源列表）。任何一块失败都不影响其它块——少一块就少一块证据，
    不编造、不用行业相似度补。
    """
    parts: list[str] = []
    src: list[str] = []
    try:
        b = requests.get(EM_BASE.format("BusinessAnalysis", em_code(code)),
                         headers=EM_HEADERS, timeout=timeout).json()
        if b.get("jyps"):
            parts.append(b["jyps"][0].get("BUSINESS_REVIEW") or "")
            src.append("经营评述")
        if b.get("zyfw"):
            parts.append(b["zyfw"][0].get("BUSINESS_SCOPE") or "")
            src.append("经营范围")
        items = [x.get("ITEM_NAME") for x in (b.get("zygcfx") or [])
                 if x.get("MAINOP_TYPE") == "2" and x.get("ITEM_NAME")]
        if items:
            parts.append("主营构成：" + "、".join(dict.fromkeys(items[:20])))
            src.append("主营构成")
    except Exception:  # noqa: BLE001
        pass
    try:
        h = requests.get(EM_BASE.format("CoreConception", em_code(code)),
                         headers=EM_HEADERS, timeout=timeout).json()
        rows = h.get("hxtc") or []
        for row in rows:
            txt = row.get("MAINPOINT_CONTENT") or ""
            if txt:
                parts.append(f"【{row.get('KEYWORD') or ''}】{txt}")
        if rows:
            src.append("核心题材")
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(p for p in parts if p), src


# ------------------------------------------------------------------ 抓取（公告正文，深挖用）
NOTICE_LIST = "https://np-anotice-stock.eastmoney.com/api/security/ann"
NOTICE_BODY = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
NOTICE_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                  "Referer": "https://data.eastmoney.com/"}
# 只挑可能点到交易对手的公告标题
NOTICE_KW = ("合作", "合同", "中标", "协议", "订单", "供货", "采购", "供应商", "客户", "签订",
             "关联交易", "日常关联", "增资", "合资")


def fetch_notices(code: str, pages: int = 10, timeout: float = 20.0) -> list[dict]:
    """拉该票最近若干页公告列表，返回标题命中 NOTICE_KW 的那些（含 art_code / 日期 / 标题）。"""
    out: list[dict] = []
    for p in range(1, pages + 1):
        try:
            j = requests.get(NOTICE_LIST, params={
                "sr": -1, "page_size": 50, "page_index": p, "ann_type": "A",
                "client_source": "web", "stock_list": code}, headers=NOTICE_HEADERS, timeout=timeout).json()
        except Exception:  # noqa: BLE001
            break
        lst = (j.get("data") or {}).get("list") or []
        if not lst:
            break
        for x in lst:
            title = x.get("title") or ""
            if any(w in title for w in NOTICE_KW):
                out.append({"art_code": x.get("art_code"), "title": title,
                            "date": (x.get("notice_date") or "")[:10]})
    # 优先「日常关联交易 / 关联交易」（正文一般带关联方名称与交易内容表格），其次合同/中标/合作
    def _w(n: dict) -> tuple[int, str]:
        t = n["title"]
        if "日常关联交易" in t:
            k = 0
        elif "关联交易" in t:
            k = 1
        elif any(w in t for w in ("合同", "中标", "合作", "协议")):
            k = 2
        else:
            k = 3
        return (k, n["date"])
    return sorted(out, key=_w, reverse=False)


def fetch_notice_body(art_code: str, max_pages: int = 2, timeout: float = 20.0,
                      retry: int = 1) -> str:
    """取一条公告的正文纯文本（接口按页返回，正文长的取前 max_pages 页）。

    该域名有明显频率限制（连打会被 RemoteDisconnected），所以失败只重试一次，
    再把异常抛给上层，由上层决定是否停手，避免把整轮深挖拖死。
    """
    parts = []
    for i in range(1, max_pages + 1):
        j = None
        for attempt in range(retry + 1):
            try:
                j = requests.get(NOTICE_BODY, params={"art_code": art_code, "client_source": "web",
                                                      "page_index": i},
                                 headers=NOTICE_HEADERS, timeout=timeout).json()
                break
            except Exception:  # noqa: BLE001
                if attempt < retry:
                    time.sleep(1.5)
        if not j:
            raise RuntimeError("notice body unavailable")
        d = j.get("data") or {}
        txt = d.get("notice_content") or ""
        if not txt:
            break
        parts.append(txt)
        if int(d.get("page_size") or 1) <= i:
            break
    return "\n".join(parts)


def extract_from_notices(code: str, index: dict[str, str], max_notices: int = 6,
                         pages: int = 10, budget: float = 26.0, sleep: float = 1.2
                         ) -> tuple[list[dict], list[str], str]:
    """深挖公告：标题相关的公告 → 取正文 → 抽「点名了其它 A 股」的句子。

    返回（关系边, 用到的公告标题, 停止原因）。接口限流时提前收手并说明原因，
    已抽到的边照常返回，不重试到底。
    """
    t0 = time.time()
    notices = fetch_notices(code, pages=pages)
    edges: dict[tuple[str, str], dict] = {}
    used: list[str] = []
    stop = ""
    fails = 0
    for n in notices[:max_notices]:
        if time.time() - t0 > budget:
            stop = "超时预算，剩下的公告没抓"
            break
        try:
            body = fetch_notice_body(n["art_code"] or "")
        except Exception:  # noqa: BLE001
            fails += 1
            if fails >= 2:
                stop = "公告正文接口被限流（连续失败），先返回已抓到的部分"
                break
            time.sleep(sleep * 2)
            continue
        fails = 0
        time.sleep(sleep)
        if not body:
            continue
        got = extract_edges(body, code, index, source=f"公告《{n['title']}》({n['date']})",
                            report_date=n["date"])
        if got:
            used.append(f"{n['date']} {n['title']}")
        for e in got:
            key = (e["code"], e["kind"])
            if key not in edges:            # 公告证据优先保留（比 F10 更硬）
                edges[key] = e
    return list(edges.values()), used, stop


# ------------------------------------------------------------------ 存储
def load() -> dict:
    if STORE.exists():
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def save(data: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def edges_of(code: str) -> dict | None:
    return load().get(code)


def put(code: str, name: str, edges: list[dict], sources: list[str], raw_len: int = 0) -> dict:
    data = load()
    data[code] = {"code": code, "name": name, "edges": edges,
                  "sources": sources, "text_len": raw_len,
                  "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    save(data)
    return data[code]


KIND_CN = {"client": "下游客户", "supplier": "上游供应商", "partner": "合作", "none": "方向不明"}
