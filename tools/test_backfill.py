# -*- coding: utf-8 -*-
"""补历史（往前回补）自检。

覆盖：
  1. 脏数据闸门 _sane_prices：负价/0.006 残值/high<low 被剔，正常行保留
  2. 噪声历史 _trim_junk_head：开头 30% 日波动段被砍，稳定段保留
  3. 接缝 _pre_segment：接得上就返回前段；接不上返回 None；60% 跳变处截断
  4. 比例对齐 _scaled_pre：重叠区比值恒定才缩放拼接，不恒定拒绝
  5. backfill_head 端到端（离线桩）：首根前移、新增根数、写盘、二次调用节流
  6. 接口 /api/backfill：单只明细、未知任务、scope=all 后台任务与状态

用法：.venv\\Scripts\\python.exe tools\\test_backfill.py（接口部分需要 8765 在跑）
"""
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ashare import datasource as ds  # noqa: E402

OK, FAIL = [], []
BASE = "http://127.0.0.1:8765"


def check(name, cond, extra=""):
    (OK if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra and not cond else ""))


def post(path, payload, timeout=180):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get(path, timeout=60):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def mk(df_rows):
    return pd.DataFrame(df_rows, columns=["date", "open", "high", "low", "close"])


def part_sane():
    print("[1] _sane_prices 脏数据闸门")
    df = mk([
        ["2020-01-02", 10.0, 10.5, 9.8, 10.2],
        ["2020-01-03", -1.0, 10.6, -1.2, -0.5],     # 负价
        ["2020-01-06", 0.004, 0.006, 0.003, 0.006],  # 残值
        ["2020-01-07", 10.1, 9.9, 10.4, 10.0],       # high < low
        ["2020-01-08", 10.2, 10.8, 10.1, 10.5],
    ])
    out, dropped = ds._sane_prices(df)
    check("剔除负价/残值/high<low", dropped == 3, f"dropped={dropped}")
    check("正常行全保留", list(out["date"]) == ["2020-01-02", "2020-01-08"], list(out["date"]))


def part_trim():
    print("[2] _trim_junk_head 噪声历史")
    rng = np.random.default_rng(3)
    junk_n, good_n = 60, 120
    junk_close = 30 * np.cumprod(1 + rng.normal(0, 0.3, junk_n))
    good_close = 30 * np.cumprod(1 + rng.normal(0, 0.012, good_n))
    close = np.concatenate([junk_close, good_close])
    dates = pd.bdate_range("2015-01-05", periods=len(close)).strftime("%Y-%m-%d")
    df = pd.DataFrame({"date": dates, "open": close, "high": close * 1.01,
                       "low": close * 0.99, "close": close})
    out, dropped = ds._trim_junk_head(df)
    check("砍掉开头噪声段", dropped > 0, f"dropped={dropped}")
    check("稳定段起点在噪声之后", dropped >= junk_n - 60, f"dropped={dropped}")
    clean, d2 = ds._trim_junk_head(pd.DataFrame({
        "date": pd.bdate_range("2020-01-02", periods=200).strftime("%Y-%m-%d"),
        "open": np.linspace(10, 12, 200), "high": np.linspace(10.1, 12.1, 200),
        "low": np.linspace(9.9, 11.9, 200), "close": np.linspace(10, 12, 200)}))
    check("干净序列不误砍", d2 == 0, f"dropped={d2}")


def part_seam():
    print("[3] _pre_segment 接缝与跳变")
    old = mk([["2024-01-02", 10, 10.2, 9.9, 10.0]])
    seg = mk([
        ["2023-12-25", 9.0, 9.2, 8.9, 9.0],
        ["2023-12-26", 9.1, 9.3, 9.0, 9.1],
        ["2024-01-02", 10.0, 10.2, 9.9, 10.0],
    ])
    pre = ds._pre_segment(seg, "2024-01-02", 10.0)
    check("接得上 → 返回前段", pre is not None and len(pre) == 2, None if pre is None else len(pre))
    check("前段不含接缝当天", pre is not None and pre["date"].max() < "2024-01-02")
    bad = seg.copy()
    bad.loc[bad["date"] == "2024-01-02", "close"] = 12.0
    check("接缝偏差 20% → 拒绝", ds._pre_segment(bad, "2024-01-02", 10.0) is None)
    jump = mk([
        ["2023-12-01", 1.0, 1.1, 0.9, 1.0],
        ["2023-12-04", 5.0, 5.2, 4.9, 5.0],   # +400% 不可能
        ["2023-12-05", 5.05, 5.2, 5.0, 5.1],
        ["2023-12-06", 5.1, 5.3, 5.05, 5.15],
    ])
    pre = ds._pre_segment(jump, "2023-12-06", 5.15)
    check("跳变处截断（只留跳变之后）", pre is not None and len(pre) == 2,
          None if pre is None else len(pre))


def part_scale():
    print("[4] _scaled_pre 比例对齐")
    # 12 根重叠（真实场景是 240+ 根）：前段按 2.0 的比例正好对上缓存
    hist = pd.bdate_range("2023-12-01", periods=11).strftime("%Y-%m-%d").tolist()
    ovl = pd.bdate_range("2024-01-02", periods=12).strftime("%Y-%m-%d").tolist()
    hc = list(np.linspace(9.0, 9.5, 11)) + [10.0 + i * 0.02 for i in range(12)]
    oc = [h * 2.0 for h in hc[11:]]        # 重叠段（后 12 根）恰好 2 倍
    seg2 = mk([[d, c, c * 1.01, c * 0.99, c] for d, c in zip(hist + ovl, hc)])
    old2 = mk([[d, c, c * 1.01, c * 0.99, c] for d, c in zip(ovl, oc)])
    pre, scale = ds._scaled_pre(seg2, old2, ovl[0])
    check("比值恒定（2.0）→ 对齐成功", pre is not None and abs(scale - 2.0) < 1e-3, f"scale={scale}")
    if pre is not None:
        check("前段根数与历史一致", len(pre) == 11, len(pre))
    seg3 = seg2.copy()
    seg3.loc[seg3["date"] == ovl[5], "close"] = 100.0   # 比值被打破
    pre3, _ = ds._scaled_pre(seg3, old2, ovl[0])
    check("比值不恒定 → 拒绝拼接", pre3 is None)


def part_e2e():
    print("[5] backfill_head 端到端（离线桩）")
    tmp = tempfile.mkdtemp(prefix="bf_")
    old_dir, old_stamp = ds.KLINE_DIR, ds.STAMP_FILE
    ds.KLINE_DIR = tmp
    ds.STAMP_FILE = os.path.join(tmp, "stamp.json")
    ds._stamps = None
    try:
        dates = pd.bdate_range("2024-01-02", "2024-06-28").strftime("%Y-%m-%d").tolist()
        base = np.linspace(10, 12, len(dates))
        pd.DataFrame({"date": dates, "open": base, "high": base * 1.01, "low": base * 0.99,
                      "close": base, "volume": 1e6,
                      "source": "tx"}).to_csv(os.path.join(tmp, "600519_qfq.csv"), index=False)

        hist_dates = pd.bdate_range("2022-01-03", "2024-01-12").strftime("%Y-%m-%d").tolist()
        hbase = np.linspace(7.5, 10.02, len(hist_dates))

        def fake_fetch(code, beg, end, adjust="qfq", kind="stock"):
            return pd.DataFrame({"date": hist_dates, "open": hbase, "high": hbase * 1.01,
                                 "low": hbase * 0.99, "close": hbase, "volume": 1e6,
                                 "source": "tx"})

        orig = ds._fetch_kline_raw
        ds._fetch_kline_raw = fake_fetch
        try:
            r = ds.backfill_head("600519", want_start="2022-01-01", adjust="qfq")
            check("补成功", r.get("ok") is True, r)
            check("首根前移到 2022", r.get("after") == "2022-01-03", r.get("after"))
            check("新增根数 > 0", int(r.get("added") or 0) > 0, r.get("added"))
            df = pd.read_csv(os.path.join(tmp, "600519_qfq.csv"))
            check("文件已落盘且更长", len(df) > len(dates), len(df))
            check("落盘首日正确", str(df["date"].iloc[0]) == "2022-01-03", df["date"].iloc[0])
            r2 = ds.backfill_head("600519", want_start="2022-01-01", adjust="qfq")
            check("二次调用被节流（不再打源）", int(r2.get("added") or 0) == 0 and "补过" in (r2.get("note") or ""),
                  r2.get("note"))
        finally:
            ds._fetch_kline_raw = orig
    finally:
        ds.KLINE_DIR, ds.STAMP_FILE = old_dir, old_stamp
        ds._stamps = None


def part_api():
    print("[6] 接口 /api/backfill")
    try:
        r = post("/api/backfill", {"codes": "002123", "want_start": "2015-01-01"})
    except Exception as e:  # noqa: BLE001
        check("接口可访问（服务未启动则跳过）", False, str(e)[:60])
        return
    it = (r.get("items") or [{}])[0]
    check("返回 items.first_date", bool(it.get("first_date")), it)
    check("返回 before/added 字段", "before" in it and "added" in it, list(it))
    bad = get("/api/backfill/status?id=nope123")
    check("未知任务给 error", bool(bad.get("error")), bad)
    job = post("/api/backfill", {"scope": "all", "limit": 3, "want_start": "2015-01-01"})
    check("scope=all 返回 job_id", bool(job.get("job_id")), job)
    if job.get("job_id"):
        s = get("/api/backfill/status?id=" + job["job_id"])
        check("任务状态字段齐", s.get("state") in ("running", "done") and s.get("total") == 3, s)
    small = post("/api/backfill", {"codes": ",".join(["600519"] * 31)})
    check("超 30 只被拒", bool(small.get("error")), small)


if __name__ == "__main__":
    part_sane()
    part_trim()
    part_seam()
    part_scale()
    part_e2e()
    part_api()
    print(f"\n通过 {len(OK)} / 共 {len(OK) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for f in FAIL:
            print("  -", f)
        sys.exit(1)
