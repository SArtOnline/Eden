# -*- coding: utf-8 -*-
"""用户自定义策略：往 data/custom_strategies/ 里放 .py 文件即可，保存后热加载。

一个策略文件的最小结构：

    META = {"name": "我的策略", "desc": "一句话说明这个策略在赌什么"}

    PARAMS = [   # 可选：声明参数后，回测/寻优/选股面板会自动生成输入框
        {"key": "fast", "label": "快线", "type": "int", "default": 5,
         "min": 2, "max": 60, "step": 1},
    ]

    def signals(df, p):
        fast = int(p.get("fast", 5))
        ...
        return pos          # 与 df 等长的 0/1 序列

约定（与内置策略完全一致）：
- df 列为 date/open/high/low/close/volume/amount/turnover/name/source，
  按日期升序，index 是 0..n-1，**不含未来数据**
- signals 只允许使用当日及以前的信息；回测引擎会自行把信号滞后一根 K 线成交
- 返回值可以是 Series / ndarray / list，会被 fillna(0) 并裁剪到 [0, 1]

保存前会自动做三项体检：语法与接口、输出对齐、未来函数（用截断数据重跑比对前缀）。
"""
from __future__ import annotations

import importlib
import os
import re
import sys
import types
from typing import Any

import numpy as np
import pandas as pd

from . import indicators as ind  # noqa: F401  （给自定义策略文件 from ashare import indicators 用）
from . import strategies as st

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUSTOM_DIR = os.path.join(BASE, "data", "custom_strategies")
os.makedirs(CUSTOM_DIR, exist_ok=True)

ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,31}$")
REQUIRED_PARAM = ("key", "label", "type", "default")

_LOADED: dict[str, dict] = {}


# ---------------------------------------------------------------- 样例数据
def _sample_df(n: int = 420) -> pd.DataFrame:
    """体检用的确定性样例 K 线：带趋势与波段的随机游走，字段与真实数据一致"""
    rng = np.random.default_rng(20240101)
    ret = rng.normal(0.0006, 0.019, n)
    close = 40.0 * np.exp(np.cumsum(ret))
    open_ = np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.008, n)))
    vol = rng.integers(2_000_000, 40_000_000, n).astype(float)
    dates = pd.bdate_range("2020-01-02", periods=n).strftime("%Y-%m-%d")
    return pd.DataFrame({
        "date": dates, "open": open_, "high": high, "low": low, "close": close,
        "volume": vol, "amount": vol * close, "turnover": rng.uniform(0.3, 3.0, n),
        "name": "样例", "source": "sample",
    })


def _exec_code(code: str, filename: str = "<custom>") -> types.ModuleType:
    mod = types.ModuleType("ashare_custom_tmp")
    mod.__dict__["__file__"] = filename
    exec(compile(code, filename, "exec"), mod.__dict__)  # noqa: S102 用户自己的本地代码
    return mod


# ---------------------------------------------------------------- 校验
def _norm_params(raw: Any) -> list[dict]:
    out = []
    for p in raw or []:
        if not isinstance(p, dict):
            raise ValueError("PARAMS 里每一项必须是 dict")
        for k in REQUIRED_PARAM:
            if k not in p:
                raise ValueError(f"PARAMS 缺少字段 {k}：{p}")
        if p["type"] not in ("int", "float"):
            raise ValueError(f'PARAMS.type 只能是 "int" 或 "float"：{p}')
        out.append({
            "key": str(p["key"]), "label": str(p["label"]), "type": p["type"],
            "default": p["default"],
            "min": p.get("min"), "max": p.get("max"), "step": p.get("step", 1),
        })
    return out


def _check_lookahead(fn, params: dict, df: pd.DataFrame, cut: int = 60) -> str:
    """用截断后的数据重跑，前缀应完全一致；不一致说明用了未来数据"""
    full = _call(fn, df, params)
    part_df = df.iloc[:-cut].reset_index(drop=True)
    part = _call(fn, part_df, params)
    n = len(part)
    if n != len(full) - cut:
        return "返回值长度与输入不一致"
    a = np.asarray(full[:n], dtype=float)
    b = np.asarray(part, dtype=float)
    diff = np.abs(a - b) > 1e-9
    if diff.any():
        i = int(np.argmax(diff))
        return f"疑似使用未来数据：截断后第 {i} 根（{df['date'].iloc[i]}）信号不一致"
    return ""


def _call(fn, df: pd.DataFrame, params: dict) -> pd.Series:
    raw = fn(df.copy(), dict(params))
    s = pd.Series(np.asarray(raw, dtype=float).ravel(), index=df.index)
    if len(s) != len(df):
        raise ValueError(f"signals 返回长度 {len(s)}，与输入 {len(df)} 不一致")
    return s.fillna(0.0).clip(0.0, 1.0)


def validate(code: str, filename: str = "<custom>") -> dict:
    """不落盘，只做体检：语法/接口/对齐/未来函数/信号活跃度"""
    report: dict[str, Any] = {"ok": False, "errors": [], "warnings": [], "params": [], "meta": {}}
    try:
        mod = _exec_code(code, filename)
    except SyntaxError as e:
        report["errors"].append(f"语法错误：第 {e.lineno} 行 {e.msg}")
        return report
    except Exception as e:  # noqa: BLE001
        report["errors"].append(f"模块导入失败：{type(e).__name__}: {e}")
        return report

    meta = getattr(mod, "META", None)
    fn = getattr(mod, "signals", None)
    if not callable(fn):
        report["errors"].append("缺少函数 signals(df, p)")
    if not isinstance(meta, dict) or not meta.get("name"):
        report["errors"].append('缺少 META = {"name": ..., "desc": ...}')
        meta = {"name": "", "desc": ""}
    report["meta"] = {"name": meta.get("name", ""), "desc": meta.get("desc", "")}
    try:
        report["params"] = _norm_params(getattr(mod, "PARAMS", []))
    except Exception as e:  # noqa: BLE001
        report["errors"].append(str(e))
    if report["errors"]:
        return report

    defaults = {p["key"]: p["default"] for p in report["params"]}
    df = _sample_df()
    try:
        s = _call(fn, df, defaults)
    except Exception as e:  # noqa: BLE001
        report["errors"].append(f"signals 运行报错：{type(e).__name__}: {e}")
        return report

    ratio = float((s > 0).mean())
    report["active_ratio"] = round(ratio, 4)
    if ratio == 0:
        report["warnings"].append("样例数据上从未出现持仓信号，先在回测里用真实标的试一下")
    elif ratio > 0.95:
        report["warnings"].append("样例数据上几乎全程持仓，可能缺少离场条件")
    warn = _check_lookahead(fn, defaults, df)
    if warn:
        report["warnings"].append(warn)
    report["ok"] = True
    return report


# ---------------------------------------------------------------- 注册/加载
def _register(sid: str, path: str, mod: types.ModuleType, params: list[dict]) -> dict:
    meta = getattr(mod, "META", {}) or {}
    fn = mod.signals

    def wrapper(df, p, _fn=fn):
        return _fn(df, p)

    spec = {
        "name": f'{meta.get("name") or sid}',
        "desc": meta.get("desc", ""),
        "fn": wrapper,
        "params": params,
        "custom": True,
        "file": path,
    }
    st.STRATEGIES[sid] = spec
    _LOADED[sid] = spec
    return spec


def _unregister(sid: str) -> None:
    if _LOADED.pop(sid, None) is not None:
        st.STRATEGIES.pop(sid, None)


def load_file(sid: str) -> dict:
    path = os.path.join(CUSTOM_DIR, f"{sid}.py")
    with open(path, "r", encoding="utf-8") as f:
        code = f.read()
    mod = _exec_code(code, path)
    params = _norm_params(getattr(mod, "PARAMS", []))
    if not callable(getattr(mod, "signals", None)):
        raise ValueError("缺少 signals(df, p)")
    return _register(sid, path, mod, params)


def reload_all() -> dict:
    """扫描目录并热加载；返回 {loaded: [...], failed: [{id, error}]}"""
    for sid in list(_LOADED.keys()):
        _unregister(sid)
    loaded, failed = [], []
    for fn in sorted(os.listdir(CUSTOM_DIR)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        sid = fn[:-3]
        if not ID_RE.match(sid) or sid in BUILTIN_IDS:
            failed.append({"id": sid, "error": "文件名不合法或与内置策略重名"})
            continue
        try:
            spec = load_file(sid)
            loaded.append({"id": sid, "name": spec["name"]})
        except Exception as e:  # noqa: BLE001
            failed.append({"id": sid, "error": f"{type(e).__name__}: {e}"})
    return {"loaded": loaded, "failed": failed}


def save_strategy(sid: str, code: str) -> dict:
    if not ID_RE.match(sid or ""):
        raise ValueError("策略 ID 只能由字母开头的字母/数字/下划线组成，2~32 位")
    if sid in BUILTIN_IDS:
        raise ValueError(f"{sid} 是内置策略 ID，请换一个名字")
    report = validate(code, os.path.join(CUSTOM_DIR, f"{sid}.py"))
    if not report["ok"]:
        return {"ok": False, "report": report}
    path = os.path.join(CUSTOM_DIR, f"{sid}.py")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(code if code.endswith("\n") else code + "\n")
    os.replace(tmp, path)
    _unregister(sid)
    load_file(sid)
    return {"ok": True, "report": report}


def delete_strategy(sid: str) -> bool:
    if not ID_RE.match(sid or ""):
        return False
    _unregister(sid)
    path = os.path.join(CUSTOM_DIR, f"{sid}.py")
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def read_code(sid: str) -> str:
    path = os.path.join(CUSTOM_DIR, f"{sid}.py")
    if not os.path.exists(path):
        raise FileNotFoundError(f"不存在策略 {sid}")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


BUILTIN_IDS = set(st.STRATEGIES.keys())


def items() -> list[dict]:
    out = []
    for sid, spec in _LOADED.items():
        out.append({"id": sid, "name": spec["name"], "desc": spec["desc"],
                    "params": spec["params"], "file": os.path.basename(spec["file"])})
    out.sort(key=lambda x: x["id"])
    return out


def ensure_importable() -> None:
    """让自定义文件里能直接 from ashare import indicators 而不依赖工作目录"""
    if BASE not in sys.path:
        sys.path.insert(0, BASE)
    importlib.invalidate_caches()
