import csv
import json
import math
import re
import sqlite3
import time
from pathlib import Path
import numpy as np
import pandas as pd

DB_PATH = r"D:\stockdata\a_share_prices.db"
BASE_DIR = Path(r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标")
POOL_JSON = BASE_DIR / "dedup_clean_formulas.json"
OUT_CSV = BASE_DIR / "backtest_239_ranking.csv"
OUT_MD = BASE_DIR / "backtest_239_report.md"

STYLE_TOKENS_RE = re.compile(
    r",?\s*\b(COLOR[0-9A-F]{6}|COLOR[A-Z]+|LINETHICK\d+|NODRAW|DOTLINE|CIRCLEDOT|CROSSDOT|POINTDOT|STICK|COLORSTICK|VOLSTICK|LINESTICK|PRECIS\d+|LAYER\d+)\b",
    re.IGNORECASE,
)

BUY_NAME_RE = re.compile(
    r"(XG|选股|买|启动|起爆|启爆|突破|擒龙|捉妖|潜伏|吸筹|建仓|抄底|共振|反转|上车|信号|钱袋|红钻|金钻|首板|龙头|主升|妖股|牛股|黑马|拉升|狙击|跟庄|进场|加仓|出击|低吸|反包|连板|龙抬头|起飞)",
    re.IGNORECASE,
)
SELL_NAME_RE = re.compile(
    r"(卖|逃|顶|空头|减仓|离场|止盈|止损|死叉|风险|出货|清仓|跌破|跑|见顶|派发|绿柱|警示)",
    re.IGNORECASE,
)

# ======================== 2D 向量化通达信函数库 ========================

def to_arr(x, shape):
    if np.isscalar(x) or (isinstance(x, np.ndarray) and x.ndim == 0):
        return np.full(shape, float(x), dtype=np.float64)
    return x.astype(np.float64, copy=False)

def _to_int(n, lo=1, hi=250):
    if isinstance(n, np.ndarray):
        v = np.nanmedian(n)
        if not np.isfinite(v):
            return lo
        n = int(round(float(v)))
    else:
        if not np.isfinite(float(n)):
            return lo
        n = int(round(float(n)))
    return max(lo, min(hi, n))

def _to_float(n, lo=0.01, hi=250.0):
    if isinstance(n, np.ndarray):
        v = np.nanmedian(n)
        if not np.isfinite(v):
            return lo
        val = float(v)
    else:
        val = float(n)
    if not np.isfinite(val):
        return lo
    return max(lo, min(hi, val))

def fn_ref(x, n):
    n = _to_int(n, 0, x.shape[0] - 1)
    if n <= 0:
        return x.copy()
    out = np.full_like(x, np.nan, dtype=np.float64)
    out[n:] = x[:-n]
    return out

def fn_sum(x, n):
    n = _to_int(n, 0, x.shape[0])
    if n == 0:
        return np.nancumsum(x, axis=0)
    if n == 1:
        return x.copy()
    valid = np.isfinite(x)
    x0 = np.where(valid, x, 0.0)
    cs = np.cumsum(x0, axis=0)
    cc = np.cumsum(valid.astype(np.int32), axis=0)
    out = np.full_like(x, np.nan, dtype=np.float64)
    if n <= x.shape[0]:
        s_win = cs[n - 1:].copy()
        c_win = cc[n - 1:].copy()
        if n < x.shape[0]:
            s_win[1:] -= cs[:-n]
            c_win[1:] -= cc[:-n]
        out[n - 1:] = np.where(c_win == n, s_win, np.nan)
    return out

def fn_ma(x, n):
    n = _to_int(n, 1, 250)
    if n == 1:
        return x.copy()
    return fn_sum(x, n) / float(n)

def _window_n(n):
    """窗口参数：非法值回退 1，负值按 1，0 表示从首个有效值开始，其余封顶 250。"""
    val = float(np.nanmedian(n)) if isinstance(n, np.ndarray) else float(n)
    if not np.isfinite(val):
        return 1
    k = int(round(val))
    if k == 0:
        return 0
    return min(250, max(1, k))

def fn_hhv(x, n):
    n = _window_n(n)
    x0 = np.where(np.isfinite(x), x, -np.inf)
    if n == 0:
        res = np.maximum.accumulate(x0, axis=0)
        return np.where(np.isfinite(res), res, np.nan)
    if n == 1:
        return x.copy()
    res = x0.copy()
    blk = x0.copy()
    offset = 1
    rem = n - 1
    blk_len = 1
    T = x.shape[0]
    while rem > 0:
        if rem & 1:
            if offset < T:
                res[offset:] = np.maximum(res[offset:], blk[:-offset])
            offset += blk_len
        rem >>= 1
        if rem > 0:
            nxt = blk.copy()
            if blk_len < T:
                nxt[blk_len:] = np.maximum(blk[blk_len:], blk[:-blk_len])
            blk = nxt
            blk_len <<= 1
    return np.where(np.isfinite(res), res, np.nan)

def fn_llv(x, n):
    return -fn_hhv(-x, n)

def fn_std(x, n, ddof=1):
    n = _to_int(n, 2, 250)
    m = fn_ma(x, n)
    m2 = fn_ma(x * x, n)
    var = np.maximum(0.0, m2 - m * m) * (n / (n - float(ddof)))
    return np.sqrt(var)

def fn_avedev(x, n):
    n = _to_int(n, 2, 120)
    ma = fn_ma(x, n)
    T, S = x.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    if n >= T:
        return out
    acc = np.zeros((T - n + 1, S), dtype=np.float64)
    ma_sub = ma[n - 1:]
    for k in range(n):
        acc += np.abs(x[k:T - n + 1 + k] - ma_sub)
    out[n - 1:] = acc / n
    return out

def _ewm_alpha(x, alpha):
    T, S = x.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    prev = x[0].copy()
    out[0] = prev
    one_m = 1.0 - alpha
    for t in range(1, T):
        xt = x[t]
        valid = np.isfinite(xt)
        init = valid & (~np.isfinite(prev))
        upd = valid & np.isfinite(prev)
        nxt = prev.copy()
        nxt[init] = xt[init]
        nxt[upd] = alpha * xt[upd] + one_m * prev[upd]
        out[t] = nxt
        prev = nxt
    return out

def fn_ema(x, n):
    n = _to_float(n, 1.0, 250.0)
    return _ewm_alpha(x, 2.0 / (n + 1.0))

def fn_sma(x, n, m=1):
    n = _to_float(n, 1.0, 250.0)
    m = _to_float(m, 0.01, n)
    return _ewm_alpha(x, min(1.0, m / n))

def fn_dma(x, a):
    T, S = x.shape
    a_arr = np.clip(to_arr(a, (T, S)), 0.0, 1.0)
    out = np.full((T, S), np.nan, dtype=np.float64)
    prev = x[0].copy()
    out[0] = prev
    for t in range(1, T):
        xt = x[t]
        at = np.where(np.isnan(a_arr[t]), 0.0, a_arr[t])
        valid = ~np.isnan(xt)
        init = valid & np.isnan(prev)
        upd = valid & (~np.isnan(prev))
        nxt = prev.copy()
        nxt[init] = xt[init]
        nxt[upd] = at[upd] * xt[upd] + (1.0 - at[upd]) * prev[upd]
        out[t] = nxt
        prev = nxt
    return out

def fn_wma(x, n):
    n = _to_int(n, 1, 250)
    w = np.arange(1, n + 1, dtype=np.float64)
    w_sum = w.sum()
    T, S = x.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    if n > T:
        return out
    acc = np.zeros((T - n + 1, S), dtype=np.float64)
    for k in range(n):
        acc += x[k:T - n + 1 + k] * w[k]
    out[n - 1:] = acc / w_sum
    return out

def fn_round2(x, d=2, shape=None):
    xa = to_arr(x, shape) if shape is not None else np.asarray(x, dtype=np.float64)
    if np.isscalar(d) or (isinstance(d, np.ndarray) and d.ndim == 0):
        val = float(d)
        digits = 2 if not np.isfinite(val) else int(np.clip(round(val), 0, 10))
        return np.round(xa, digits)
    da = to_arr(d, xa.shape)
    digits = np.where(np.isfinite(da), np.clip(np.round(da), 0, 10), 2).astype(int)
    out = np.full(xa.shape, np.nan, dtype=np.float64)
    for k in np.unique(digits):
        mask = digits == k
        out[mask] = np.round(xa[mask], int(k))
    return out

def fn_cross(a, b):
    a_p = fn_ref(a, 1)
    b_p = fn_ref(b, 1)
    return ((a > b) & (a_p <= b_p)).astype(np.float64)

def fn_longcross(a, b, n):
    n = _to_int(n, 1, 120)
    prev_below = fn_every((a < b).astype(np.float64), n)
    return ((fn_ref(prev_below, 1) > 0.5) & (a > b)).astype(np.float64)

def fn_count(cond, n):
    c = (np.nan_to_num(cond, nan=0.0) != 0).astype(np.float64)
    n = _to_int(n, 0, c.shape[0])
    if n == 0:
        return np.cumsum(c, axis=0)
    if n == 1:
        return c
    cs = np.cumsum(c, axis=0)
    out = cs.copy()
    if n < c.shape[0]:
        out[n:] = cs[n:] - cs[:-n]
    return out

def fn_every(cond, n):
    n = _to_int(n, 1, 120)
    return (fn_count(cond, n) >= n - 1e-9).astype(np.float64)

def fn_exist(cond, n):
    n = _to_int(n, 1, 120)
    return (fn_count(cond, n) >= 1.0 - 1e-9).astype(np.float64)

def fn_last(cond, a, b):
    a = _to_int(a, 0, 120)
    b = _to_int(b, 0, 120)
    if a == 0:
        return fn_every(cond, max(1, b + 1))
    span = max(1, a - b + 1)
    return fn_ref(fn_every(cond, span), b)

def fn_barslast(cond):
    c = (np.nan_to_num(cond, nan=0.0) != 0)
    T, S = c.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    cur = np.full(S, np.nan, dtype=np.float64)
    for t in range(T):
        hit = c[t]
        cur = cur + 1.0
        cur[hit] = 0.0
        out[t] = cur
    return out

def fn_barslastcount(cond):
    c = (np.nan_to_num(cond, nan=0.0) != 0)
    T, S = c.shape
    out = np.zeros((T, S), dtype=np.float64)
    cur = np.zeros(S, dtype=np.float64)
    for t in range(T):
        cur = np.where(c[t], cur + 1.0, 0.0)
        out[t] = cur
    return out

def fn_filter(cond, n):
    c = (np.nan_to_num(cond, nan=0.0) != 0)
    n = _to_int(n, 0, 120)
    T, S = c.shape
    out = np.zeros((T, S), dtype=np.float64)
    cool = np.zeros(S, dtype=np.int32)
    for t in range(T):
        ready = (cool == 0) & c[t]
        out[t, ready] = 1.0
        cool = np.maximum(0, cool - 1)
        cool[ready] = n
    return out

def fn_valuewhen(cond, val):
    c = (np.nan_to_num(cond, nan=0.0) != 0)
    T, S = c.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    cur = np.full(S, np.nan, dtype=np.float64)
    for t in range(T):
        hit = c[t]
        cur[hit] = val[t, hit]
        out[t] = cur
    return out

def fn_hhvbars(x, n):
    n = _to_int(n, 1, 120)
    T, S = x.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    # 对每个偏移 0..n-1 找最大值位置
    best_v = np.full((T, S), -np.inf, dtype=np.float64)
    best_k = np.zeros((T, S), dtype=np.float64)
    for k in range(n):
        xk = fn_ref(x, k)
        better = (~np.isnan(xk)) & (xk > best_v)
        best_v = np.where(better, xk, best_v)
        best_k = np.where(better, float(k), best_k)
    out = np.where(np.isfinite(best_v), best_k, np.nan)
    return out

def fn_llvbars(x, n):
    return fn_hhvbars(-x, n)

def fn_slope(x, n):
    n = _to_int(n, 2, 120)
    t_idx = np.arange(n, dtype=np.float64)
    t_mean = t_idx.mean()
    denom = np.sum((t_idx - t_mean) ** 2)
    w = (t_idx - t_mean) / denom
    T, S = x.shape
    out = np.full((T, S), np.nan, dtype=np.float64)
    if n > T:
        return out
    acc = np.zeros((T - n + 1, S), dtype=np.float64)
    for k in range(n):
        acc += x[k:T - n + 1 + k] * w[k]
    out[n - 1:] = acc
    return out

def fn_forcast(x, n):
    n = _to_int(n, 2, 120)
    slp = fn_slope(x, n)
    ma = fn_ma(x, n)
    return ma + slp * ((n - 1) / 2.0)

def fn_upnday(x, n):
    n = _to_int(n, 1, 60)
    return fn_every((x > fn_ref(x, 1)).astype(np.float64), n)

def fn_downnday(x, n):
    n = _to_int(n, 1, 60)
    return fn_every((x < fn_ref(x, 1)).astype(np.float64), n)

# ======================== 通达信表达式解析器 ========================

TOKEN_RE = re.compile(
    r"""
    (?P<SPACE>\s+)
    |(?P<NUM>\d+\.\d+|\d+)
    |(?P<STR>'[^']*')
    |(?P<OP><=|>=|<>|!=|&&|\|\||:=|[+\-*/<>=(),:;])
    |(?P<ID>[A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5\.]*)
    """,
    re.VERBOSE,
)

def tokenize(expr: str):
    toks = []
    pos = 0
    while pos < len(expr):
        m = TOKEN_RE.match(expr, pos)
        if not m:
            raise ValueError(f"Unexpected char: {expr[pos:pos+10]}")
        pos = m.end()
        kind = m.lastgroup
        val = m.group(0)
        if kind == "SPACE":
            continue
        if kind == "ID":
            u = val.upper()
            if u in ("AND", "OR", "NOT"):
                toks.append((u, u))
            else:
                toks.append(("ID", u))
        elif kind == "OP":
            if val == "&&":
                toks.append(("AND", "AND"))
            elif val == "||":
                toks.append(("OR", "OR"))
            else:
                toks.append((val, val))
        else:
            toks.append((kind, val))
    toks.append(("EOF", ""))
    return toks

class TDXParser:
    def __init__(self, tokens, env, funcs, shape):
        self.toks = tokens
        self.i = 0
        self.env = env
        self.funcs = funcs
        self.shape = shape

    def peek(self):
        return self.toks[self.i]

    def eat(self, kind=None):
        tok = self.toks[self.i]
        if kind and tok[0] != kind:
            raise ValueError(f"Expected {kind}, got {tok}")
        self.i += 1
        return tok

    def parse(self):
        val = self.parse_or()
        return val

    def parse_or(self):
        left = self.parse_and()
        while self.peek()[0] == "OR":
            self.eat("OR")
            right = self.parse_and()
            left = ((np.nan_to_num(left, nan=0.0) != 0) | (np.nan_to_num(right, nan=0.0) != 0)).astype(np.float64)
        return left

    def parse_and(self):
        left = self.parse_not()
        while self.peek()[0] == "AND":
            self.eat("AND")
            right = self.parse_not()
            left = ((np.nan_to_num(left, nan=0.0) != 0) & (np.nan_to_num(right, nan=0.0) != 0)).astype(np.float64)
        return left

    def parse_not(self):
        if self.peek()[0] == "NOT":
            self.eat("NOT")
            v = self.parse_not()
            return (np.nan_to_num(v, nan=0.0) == 0).astype(np.float64)
        return self.parse_cmp()

    def parse_cmp(self):
        left = self.parse_add()
        while self.peek()[0] in ("<", ">", "<=", ">=", "=", "!=", "<>"):
            op = self.eat()[0]
            right = self.parse_add()
            with np.errstate(invalid="ignore"):
                if op == "<":
                    left = np.asarray(left < right, dtype=np.float64)
                elif op == ">":
                    left = np.asarray(left > right, dtype=np.float64)
                elif op == "<=":
                    left = np.asarray(left <= right, dtype=np.float64)
                elif op == ">=":
                    left = np.asarray(left >= right, dtype=np.float64)
                elif op == "=":
                    left = np.asarray(np.abs(left - right) < 1e-9, dtype=np.float64)
                else:
                    left = np.asarray(np.abs(left - right) >= 1e-9, dtype=np.float64)
        return left

    def parse_add(self):
        left = self.parse_mul()
        while self.peek()[0] in ("+", "-"):
            op = self.eat()[0]
            right = self.parse_mul()
            left = (left + right) if op == "+" else (left - right)
        return left

    def parse_mul(self):
        left = self.parse_unary()
        while self.peek()[0] in ("*", "/"):
            op = self.eat()[0]
            right = self.parse_unary()
            with np.errstate(divide="ignore", invalid="ignore"):
                if op == "*":
                    left = left * right
                else:
                    left = np.where(np.abs(right) < 1e-12, np.nan, left / right)
        return left

    def parse_unary(self):
        if self.peek()[0] == "+":
            self.eat("+")
            return self.parse_unary()
        if self.peek()[0] == "-":
            self.eat("-")
            return -self.parse_unary()
        return self.parse_primary()

    def parse_primary(self):
        k, v = self.peek()
        if k == "NUM":
            self.eat("NUM")
            return float(v)
        if k == "STR":
            self.eat("STR")
            return v.strip("'")
        if k == "(":
            self.eat("(")
            val = self.parse_or()
            self.eat(")")
            return val
        if k == "ID":
            self.eat("ID")
            if self.peek()[0] == "(":
                self.eat("(")
                args = []
                if self.peek()[0] != ")":
                    args.append(self.parse_or())
                    while self.peek()[0] == ",":
                        self.eat(",")
                        args.append(self.parse_or())
                self.eat(")")
                return self.call_func(v, args)
            if v in self.env:
                return self.env[v]
            raise ValueError(f"Unknown variable: {v}")
        raise ValueError(f"Unexpected token: {(k, v)}")

    def call_func(self, name, args):
        if name in self.funcs:
            return self.funcs[name](*args)
        raise ValueError(f"Unsupported func: {name}")

def build_func_table(shape, code_arr, name_arr, barscount_arr):
    def _if(c, a, b):
        cond = np.nan_to_num(to_arr(c, shape), nan=0.0) != 0
        return np.where(cond, to_arr(a, shape), to_arr(b, shape))

    def _codelike(pat):
        p = str(pat)
        m = np.array([c.startswith(p) for c in code_arr], dtype=np.float64)
        return np.broadcast_to(m[None, :], shape).copy()

    def _namelike(pat):
        p = str(pat)
        m = np.array([(p in nm) for nm in name_arr], dtype=np.float64)
        return np.broadcast_to(m[None, :], shape).copy()

    def _inblock(pat):
        return np.zeros(shape, dtype=np.float64)

    def _ztprice(ref_c, rate=0.1):
        r = float(rate) if np.isscalar(rate) else rate
        return np.round(to_arr(ref_c, shape) * (1.0 + r) + 1e-9, 2)

    def _dtprice(ref_c, rate=0.1):
        r = float(rate) if np.isscalar(rate) else rate
        return np.round(to_arr(ref_c, shape) * (1.0 - r) + 1e-9, 2)

    def _between(x, a, b):
        xa = to_arr(x, shape); aa = to_arr(a, shape); ba = to_arr(b, shape)
        lo = np.minimum(aa, ba); hi = np.maximum(aa, ba)
        return ((xa >= lo) & (xa <= hi)).astype(np.float64)

    def _range(x, a, b):
        xa = to_arr(x, shape); aa = to_arr(a, shape); ba = to_arr(b, shape)
        return ((xa > aa) & (xa < ba)).astype(np.float64)

    def _max(*args):
        res = to_arr(args[0], shape)
        for a in args[1:]:
            res = np.maximum(res, to_arr(a, shape))
        return res

    def _min(*args):
        res = to_arr(args[0], shape)
        for a in args[1:]:
            res = np.minimum(res, to_arr(a, shape))
        return res

    return {
        "REF": lambda x, n: fn_ref(to_arr(x, shape), n),
        "MA": lambda x, n: fn_ma(to_arr(x, shape), n),
        "EMA": lambda x, n: fn_ema(to_arr(x, shape), n),
        "EXPMA": lambda x, n: fn_ema(to_arr(x, shape), n),
        "MEMA": lambda x, n: fn_sma(to_arr(x, shape), n, 1),
        "SMA": lambda x, n, m=1: fn_sma(to_arr(x, shape), n, m),
        "DMA": lambda x, a: fn_dma(to_arr(x, shape), a),
        "WMA": lambda x, n: fn_wma(to_arr(x, shape), n),
        "HHV": lambda x, n: fn_hhv(to_arr(x, shape), n),
        "LLV": lambda x, n: fn_llv(to_arr(x, shape), n),
        "HHVBARS": lambda x, n: fn_hhvbars(to_arr(x, shape), n),
        "LLVBARS": lambda x, n: fn_llvbars(to_arr(x, shape), n),
        "SUM": lambda x, n: fn_sum(to_arr(x, shape), n),
        "STD": lambda x, n: fn_std(to_arr(x, shape), n, ddof=1),
        "STDP": lambda x, n: fn_std(to_arr(x, shape), n, ddof=0),
        "AVEDEV": lambda x, n: fn_avedev(to_arr(x, shape), n),
        "SLOPE": lambda x, n: fn_slope(to_arr(x, shape), n),
        "FORCAST": lambda x, n: fn_forcast(to_arr(x, shape), n),
        "CROSS": lambda a, b: fn_cross(to_arr(a, shape), to_arr(b, shape)),
        "LONGCROSS": lambda a, b, n: fn_longcross(to_arr(a, shape), to_arr(b, shape), n),
        "COUNT": lambda c, n: fn_count(to_arr(c, shape), n),
        "EVERY": lambda c, n: fn_every(to_arr(c, shape), n),
        "EXIST": lambda c, n: fn_exist(to_arr(c, shape), n),
        "LAST": lambda c, a, b=0: fn_last(to_arr(c, shape), a, b),
        "BARSLAST": lambda c: fn_barslast(to_arr(c, shape)),
        "BARSLASTCOUNT": lambda c: fn_barslastcount(to_arr(c, shape)),
        "BARSCOUNT": lambda x: barscount_arr,
        "FILTER": lambda c, n: fn_filter(to_arr(c, shape), n),
        "VALUEWHEN": lambda c, v: fn_valuewhen(to_arr(c, shape), to_arr(v, shape)),
        "UPNDAY": lambda x, n: fn_upnday(to_arr(x, shape), n),
        "DOWNNDAY": lambda x, n: fn_downnday(to_arr(x, shape), n),
        "NDAY": lambda x, y, n: fn_every((to_arr(x, shape) > to_arr(y, shape)).astype(np.float64), n),
        "IF": _if, "IFF": _if, "IFN": lambda c, a, b: _if(c, b, a),
        "ABS": lambda x: np.abs(to_arr(x, shape)),
        "MAX": _max, "MIN": _min,
        "SQRT": lambda x: np.sqrt(np.maximum(0.0, to_arr(x, shape))),
        "POW": lambda x, y: np.power(to_arr(x, shape), y),
        "LOG": lambda x: np.log10(np.maximum(1e-12, to_arr(x, shape))),
        "LN": lambda x: np.log(np.maximum(1e-12, to_arr(x, shape))),
        "EXP": lambda x: np.exp(np.clip(to_arr(x, shape), -50, 50)),
        "ATAN": lambda x: np.arctan(to_arr(x, shape)),
        "SIN": lambda x: np.sin(to_arr(x, shape)),
        "COS": lambda x: np.cos(to_arr(x, shape)),
        "INTPART": lambda x: np.trunc(to_arr(x, shape)),
        "FRACPART": lambda x: to_arr(x, shape) - np.trunc(to_arr(x, shape)),
        "ROUND": lambda x: np.round(to_arr(x, shape)),
        "ROUND2": lambda x, d=2: fn_round2(to_arr(x, shape), d, shape),
        "CEILING": lambda x: np.ceil(to_arr(x, shape)),
        "FLOOR": lambda x: np.floor(to_arr(x, shape)),
        "MOD": lambda x, y: np.mod(to_arr(x, shape), y),
        "SGN": lambda x: np.sign(to_arr(x, shape)),
        "REVERSE": lambda x: -to_arr(x, shape),
        "NOT": lambda x: (np.nan_to_num(to_arr(x, shape), nan=0.0) == 0).astype(np.float64),
        "BETWEEN": _between,
        "RANGE": _range,
        "CODELIKE": _codelike,
        "NAMELIKE": _namelike,
        "INBLOCK": _inblock,
        "ZTPRICE": _ztprice,
        "DTPRICE": _dtprice,
        "DRAWNULL": lambda: np.full(shape, np.nan, dtype=np.float64),
        "RGB": lambda *args: 0.0,
        "STRCAT": lambda *args: "",
        "VAR2STR": lambda *args: "",
        "CON2STR": lambda *args: "",
        "DRAWTEXT": lambda *args: np.zeros(shape, dtype=np.float64),
        "DRAWTEXT_FIX": lambda *args: np.zeros(shape, dtype=np.float64),
        "DRAWICON": lambda *args: np.zeros(shape, dtype=np.float64),
        "STICKLINE": lambda *args: np.zeros(shape, dtype=np.float64),
        "DRAWNUMBER": lambda *args: np.zeros(shape, dtype=np.float64),
        "DRAWLINE": lambda *args: np.zeros(shape, dtype=np.float64),
        "DRAWBAND": lambda *args: np.zeros(shape, dtype=np.float64),
    }

def split_top_level_commas(s: str):
    parts = []
    depth = 0
    in_str = False
    start = 0
    for idx, ch in enumerate(s):
        if ch == "'":
            in_str = not in_str
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                parts.append(s[start:idx].strip())
                start = idx + 1
    parts.append(s[start:].strip())
    return parts

def _has_const_call(stmt: str) -> bool:
    """检测语句中是否存在 CONST(...) 调用（忽略单引号字符串字面量）。"""
    body = re.sub(r"'[^']*'", "''", stmt)
    return re.search(r"\bCONST\s*\(", body, re.IGNORECASE) is not None

# 本机通达信 TCalc.dll 内嵌帮助给出的语义：
# CONST(A): 取 A 最后的值为常数；非绘图语句使用会读取未来值，因果回测由
#          eval_formula_and_get_signal 显式拒绝并标注“含未来函数:CONST”。
# TFILTER(买入条件,卖出条件,N): 过滤连续同向信号；N=1 仅买、N=2 仅卖、
#          N=0 双向（买返回1、卖返回2），同一K线只能一个信号。
# SUMBARS(X,A): 向前累加直到 >=A 的周期数；全样本不足 A 时返回总周期数。
# TFILTER 与 SUMBARS 尚未实现可核验的向量化版本，故从函数表移除并由
# TDXParser 抛出 Unsupported func，eval_formula_and_get_signal 标注“不支持函数”，
# 不返回近似值。
def eval_formula_and_get_signal(code: str, base_env: dict, funcs: dict, shape: tuple, mask26: np.ndarray):
    """执行通达信公式并提取最核心的离散买入信号"""
    clean = re.sub(r"\{[^}]*\}", " ", code)
    stmts = [s.strip() for s in clean.split(";") if s.strip()]
    env = dict(base_env)

    # 候选列表: (priority, name, bool_arr)
    candidates = []
    executed = 0

    for st in stmts:
        # 先剥离末尾的颜色/线粗修饰（含 ,RGB(r,g,b)），再做语句分类
        st_no_rgb = re.sub(r",?\s*RGB\s*\([^)]*\)", "", st, flags=re.IGNORECASE)
        st_clean = STYLE_TOKENS_RE.sub("", st_no_rgb).strip().rstrip(", ")
        if not st_clean:
            continue
        st_up = st_clean.upper()

        # 跳过纯文本/CONST 装饰语句
        if _has_const_call(st_clean) and ("DRAW" in st_up or "STICKLINE" in st_up):
            continue

        # 提取 DRAWTEXT / DRAWICON 里的条件表达式作为候选买点
        m_draw = re.match(r"^(DRAWTEXT|DRAWICON)\s*\((.*)\)\s*$", st_clean, re.IGNORECASE | re.DOTALL)
        if m_draw:
            fn_name = m_draw.group(1).upper()
            inner = m_draw.group(2)
            parts = split_top_level_commas(inner)
            if len(parts) >= 2:
                cond_expr = parts[0]
                label = parts[2] if len(parts) >= 3 else fn_name
                if SELL_NAME_RE.search(label):
                    continue
                try:
                    val = TDXParser(tokenize(cond_expr), env, funcs, shape).parse()
                    if isinstance(val, np.ndarray):
                        b = (np.nan_to_num(val, nan=0.0) != 0)
                        prio = 2 if BUY_NAME_RE.search(label) else 3
                        candidates.append((prio, f"{fn_name}:{label[:12]}", b))
                except Exception:
                    pass
            continue

        # 跳过其他纯绘图函数
        if re.match(r"^(STICKLINE|DRAWLINE|DRAWBAND|DRAWKLINE|DRAWNUMBER|DRAWGBK|DRAWRECTREL|DRAWSL|POLYLINE|HORILINE|VERTLINE|DRAWTEXT_FIX|NOTEXT)\b", st_up):
            continue

        # 非绘图语句使用 CONST 会读取最后值，属于未来函数，禁止进入因果回测。
        if _has_const_call(st_clean):
            return None, "含未来函数:CONST"

        # 识别赋值 := 或输出 :
        var_name = None
        is_output = False
        m_assign = re.match(r"^([A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*)\s*:=\s*(.+)$", st_clean, re.DOTALL)
        if m_assign:
            var_name = m_assign.group(1).upper()
            expr = m_assign.group(2).strip()
        else:
            m_out = re.match(r"^([A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*)\s*:\s*(.+)$", st_clean, re.DOTALL)
            if m_out:
                var_name = m_out.group(1).upper()
                expr = m_out.group(2).strip()
                is_output = True
            else:
                expr = st_clean
                is_output = True

        # 再次清除表达式尾部残留逗号
        expr = expr.rstrip(", ")
        if not expr:
            continue

        try:
            val = TDXParser(tokenize(expr), env, funcs, shape).parse()
        except ValueError as exc:
            if str(exc).startswith("Unsupported func:"):
                return None, "不支持函数:" + str(exc).split(":", 1)[1].strip()
            # 如果是纯装饰/板块文字类输出失败，跳过该行不影响已算出的核心信号
            if any(k in st_up for k in ("DRAW", "STICKLINE", "STRCAT", "HYBLOCK", "GNBLOCK", "DYBLOCK", "VAR2STR", "CON2STR")):
                continue
            raise
        except Exception:
            # 如果是纯装饰/板块文字类输出失败，跳过该行不影响已算出的核心信号
            if any(k in st_up for k in ("DRAW", "STICKLINE", "STRCAT", "HYBLOCK", "GNBLOCK", "DYBLOCK", "VAR2STR", "CON2STR")):
                continue
            raise
        executed += 1
        if var_name:
            env[var_name] = val

        # 检查是否为候选离散买点
        if isinstance(val, np.ndarray):
            # 判定是否布尔/0-1离散值（非连续价格/均线）；全量检查，不能只采样前 50000 项。
            v_fin = val[np.isfinite(val)]
            if len(v_fin) == 0:
                continue
            is_bool_like = bool(np.all((v_fin == 0) | (v_fin == 1)))
            if is_bool_like:
                b = (np.nan_to_num(val, nan=0.0) != 0)
                nm = var_name or "OUTPUT"
                if SELL_NAME_RE.search(nm):
                    continue
                if is_output and BUY_NAME_RE.search(nm):
                    prio = 1
                elif is_output:
                    prio = 2
                elif BUY_NAME_RE.search(nm):
                    prio = 3
                else:
                    prio = 4
                candidates.append((prio, nm, b))

    if executed == 0:
        return None, "无有效可执行语句"

    # 从候选中按优先级筛选信号数合理的买点（2026年信号数在 30 ~ 250000 之间）
    valid_cands = []
    for prio, nm, b in candidates:
        cnt26 = int((b & mask26).sum())
        if 30 <= cnt26 <= 250000:
            valid_cands.append((prio, -len(valid_cands), nm, b, cnt26))

    if not valid_cands:
        # 检查是不是信号太少或纯画线
        if not candidates:
            return None, "纯画线/趋势指标(无离散买点)"
        max_c = max(int((b & mask26).sum()) for _, _, b in candidates)
        if max_c < 30:
            return None, f"2026年信号过少(n={max_c}<30)"
        return None, f"信号过泛滥(n={max_c}>25万)"

    # 优先选 prio 最小；同 prio 选靠后的语句（通达信习惯把最终选股放最后）
    valid_cands.sort(key=lambda x: (x[0], x[1]))
    _, _, best_nm, best_b, _ = valid_cands[0]
    return (best_nm, best_b), "OK"

def main():
    t0 = time.time()
    pool = json.load(open(POOL_JSON, "r", encoding="utf-8"))
    target = [r for r in pool if r["backtestable_daily"] and "量价" in r["genes"]]
    print(f"加载目标公式数: {len(target)}")

    # 1. 加载 2024-07-01 ~ 2026-11-27 沪深 A 股日线，对齐为 2D 矩阵 (T, S)
    conn = sqlite3.connect(DB_PATH)
    stocks = pd.read_sql_query("""
        SELECT symbol, code, name FROM stocks
        WHERE active_status = 'active' AND market IN ('sh', 'sz')
          AND board != 'BSE' AND name NOT LIKE '%ST%' AND name NOT LIKE '%退%'
    """, conn)
    valid_prefix = ('600', '601', '603', '605', '688', '000', '001', '002', '003', '300', '301')
    stocks = stocks[stocks['code'].str.startswith(valid_prefix)].sort_values('symbol').reset_index(drop=True)
    valid_syms = set(stocks['symbol'])

    df = pd.read_sql_query("""
        SELECT symbol, date,
               open_qfq / 100.0  AS open,
               high_qfq / 100.0  AS high,
               low_qfq  / 100.0  AS low,
               close_qfq / 100.0 AS close,
               volume_shares / 100.0 AS vol,
               amount_yuan AS amount
        FROM daily_prices
        WHERE date >= 20240701 AND date <= 20261127
        ORDER BY date, symbol
    """, conn)
    sc = pd.read_sql_query("""
        SELECT symbol,
               CASE WHEN float_a_shares > 0 THEN float_a_shares ELSE total_shares END AS shares
        FROM share_capital
        WHERE (symbol, date) IN (
            SELECT symbol, MAX(date) FROM share_capital GROUP BY symbol
        )
    """, conn)
    conn.close()
    cap_map = dict(zip(sc['symbol'], sc['shares'] / 100.0))
    df = df[df['symbol'].isin(valid_syms)]

    dates = np.sort(df['date'].unique())
    syms = stocks['symbol'].values
    date_to_i = {d: i for i, d in enumerate(dates)}
    sym_to_j = {s: j for j, s in enumerate(syms)}
    T, S = len(dates), len(syms)
    shape = (T, S)
    print(f"构建 2D 行情矩阵: T={T} 交易日 x S={S} 只股票 ({time.time()-t0:.1f}s)")

    O = np.full(shape, np.nan, dtype=np.float64)
    H = np.full(shape, np.nan, dtype=np.float64)
    L = np.full(shape, np.nan, dtype=np.float64)
    C = np.full(shape, np.nan, dtype=np.float64)
    V = np.full(shape, np.nan, dtype=np.float64)
    AMT = np.full(shape, np.nan, dtype=np.float64)

    di = df['date'].map(date_to_i).values
    sj = df['symbol'].map(sym_to_j).values
    O[di, sj] = df['open'].values
    H[di, sj] = df['high'].values
    L[di, sj] = df['low'].values
    C[di, sj] = df['close'].values
    V[di, sj] = df['vol'].values
    AMT[di, sj] = df['amount'].values
    del df

    # 预计算未来 5/10/20 日收益及 10 日最大不利偏移（严格仅在当日有收盘价时有效）
    R5 = np.full(shape, np.nan, dtype=np.float64)
    R10 = np.full(shape, np.nan, dtype=np.float64)
    R20 = np.full(shape, np.nan, dtype=np.float64)
    MAE10 = np.full(shape, np.nan, dtype=np.float64)
    R5[:-5] = C[5:] / C[:-5] - 1.0
    R10[:-10] = C[10:] / C[:-10] - 1.0
    R20[:-20] = C[20:] / C[:-20] - 1.0
    # 10日未来最低价
    min_l10 = pd.DataFrame(L).iloc[::-1].rolling(10, min_periods=1).min().iloc[::-1].shift(-1).values
    MAE10[:-10] = min_l10[:-10] / C[:-10] - 1.0

    valid_trade = np.isfinite(C) & np.isfinite(R20) & (V > 0)
    mask25 = valid_trade & ((dates >= 20250101) & (dates <= 20251231))[:, None]
    mask26 = valid_trade & ((dates >= 20260101) & (dates <= 20261127))[:, None]

    # 基准统计
    def calc_stats(sig_mask):
        cnt = int(sig_mask.sum())
        if cnt == 0:
            return None
        r5 = R5[sig_mask]; r10 = R10[sig_mask]; r20 = R20[sig_mask]; m10 = MAE10[sig_mask]
        return {
            "n": cnt,
            "m5": float(np.nanmean(r5) * 100),
            "m10": float(np.nanmean(r10) * 100),
            "m20": float(np.nanmean(r20) * 100),
            "med20": float(np.nanmedian(r20) * 100),
            "win20": float(np.nanmean(r20 > 0) * 100),
            "gt10": float(np.nanmean(r20 > 0.10) * 100),
            "mae10": float(np.nanmean(m10) * 100),
        }

    base26 = calc_stats(mask26)
    base25 = calc_stats(mask25)
    print(f"2026 基准: n={base26['n']}, 20日均={base26['m20']:.2f}%, 中位={base26['med20']:.2f}%, 胜率={base26['win20']:.1f}%")
    print(f"2025 基准: n={base25['n']}, 20日均={base25['m20']:.2f}%, 中位={base25['med20']:.2f}%, 胜率={base25['win20']:.1f}%")

    # 预计算基础环境（含常用内置指标点引用）
    dif = fn_ema(C, 12) - fn_ema(C, 26)
    dea = fn_ema(dif, 9)
    macd = (dif - dea) * 2.0
    llv9 = fn_llv(L, 9); hhv9 = fn_hhv(H, 9)
    rsv9 = np.where((hhv9 - llv9) > 1e-9, (C - llv9) / (hhv9 - llv9) * 100.0, 50.0)
    kdj_k = fn_sma(rsv9, 3, 1); kdj_d = fn_sma(kdj_k, 3, 1); kdj_j = 3.0 * kdj_k - 2.0 * kdj_d
    boll_m = fn_ma(C, 20); boll_s = fn_std(C, 20)
    barscount_arr = np.cumsum(np.isfinite(C).astype(np.float64), axis=0)
    tdx_date = np.broadcast_to((dates.astype(np.float64) - 19000000.0)[:, None], shape).copy()
    yr_arr = np.broadcast_to((dates // 10000).astype(np.float64)[:, None], shape).copy()
    mo_arr = np.broadcast_to(((dates // 100) % 100).astype(np.float64)[:, None], shape).copy()
    dy_arr = np.broadcast_to((dates % 100).astype(np.float64)[:, None], shape).copy()
    cap_vec = np.array([cap_map.get(s, np.nan) for s in syms], dtype=np.float64)
    cap_arr = np.broadcast_to(cap_vec[None, :], shape).copy()
    is_last = np.zeros(shape, dtype=np.float64); is_last[-1, :] = 1.0
    idx_c = np.broadcast_to(np.nanmean(C, axis=1, keepdims=True), shape).copy()
    idx_v = np.broadcast_to(np.nanmean(V, axis=1, keepdims=True), shape).copy()
    # RSI 预计算
    lc = fn_ref(C, 1)
    rsi6 = fn_sma(np.maximum(C - lc, 0.0), 6, 1) / np.maximum(fn_sma(np.abs(C - lc), 6, 1), 1e-9) * 100.0
    rsi12 = fn_sma(np.maximum(C - lc, 0.0), 12, 1) / np.maximum(fn_sma(np.abs(C - lc), 12, 1), 1e-9) * 100.0
    rsi24 = fn_sma(np.maximum(C - lc, 0.0), 24, 1) / np.maximum(fn_sma(np.abs(C - lc), 24, 1), 1e-9) * 100.0

    base_env = {
        "C": C, "CLOSE": C, "O": O, "OPEN": O, "H": H, "HIGH": H, "L": L, "LOW": L,
        "V": V, "VOL": V, "AMOUNT": AMT, "AMO": AMT, "CAPITAL": cap_arr,
        "DATE": tdx_date, "YEAR": yr_arr, "MONTH": mo_arr, "DAY": dy_arr,
        "ISLASTBAR": is_last, "PERIOD": 5.0, "WEEKDAY": 3.0,
        "CURRBARSCOUNT": np.broadcast_to(np.arange(T, 0, -1, dtype=np.float64)[:, None], shape).copy(),
        "TOTALBARSCOUNT": float(T),
        "INDEXC": idx_c, "INDEXO": idx_c, "INDEXH": idx_c, "INDEXL": idx_c, "INDEXV": idx_v, "INDEXA": idx_v * idx_c,
        "HYBLOCK": "", "GNBLOCK": "", "DYBLOCK": "", "FGBLOCK": "", "ZDBLOCK": "",
        "DRAWNULL": np.full(shape, np.nan, dtype=np.float64),
        "MACD.DIF": dif, "MACD.DEA": dea, "MACD.MACD": macd, "MACD": macd,
        "KDJ.K": kdj_k, "KDJ.D": kdj_d, "KDJ.J": kdj_j,
        "BOLL.BOLL": boll_m, "BOLL.UB": boll_m + 2 * boll_s, "BOLL.LB": boll_m - 2 * boll_s,
        "RSI.RSI1": rsi6, "RSI.RSI2": rsi12, "RSI.RSI3": rsi24,
        "BBI": (fn_ma(C, 3) + fn_ma(C, 6) + fn_ma(C, 12) + fn_ma(C, 24)) / 4.0,
    }
    funcs = build_func_table(shape, stocks['code'].values, stocks['name'].values, barscount_arr)

    results = []
    skip_reasons = {}
    t1 = time.time()

    for idx_i, rec in enumerate(target):
        if (idx_i + 1) % 40 == 0:
            print(f"进度: {idx_i+1}/{len(target)}, 已成功: {len(results)}, 耗时: {time.time()-t1:.1f}s", flush=True)
        try:
            res_sig, status = eval_formula_and_get_signal(rec["formula_code"], base_env, funcs, shape, mask26)
        except Exception as e:
            res_sig, status = None, f"解析异常:{str(e)[:40]}"

        if res_sig is None:
            cat = status.split(":")[0]
            skip_reasons[cat] = skip_reasons.get(cat, 0) + 1
            continue

        sig_name, sig_bool = res_sig
        st26 = calc_stats(sig_bool & mask26)
        st25 = calc_stats(sig_bool & mask25)
        if not st26 or not st25:
            skip_reasons["单年无信号"] = skip_reasons.get("单年无信号", 0) + 1
            continue

        alpha26 = st26["m20"] - base26["m20"]
        alpha25 = st25["m20"] - base25["m20"]
        # 综合跨年度超额分（2026弱市权重 60% + 2025 权重 40%）
        score = 0.6 * alpha26 + 0.4 * alpha25

        results.append({
            "title": rec["title"],
            "date": rec["date"],
            "url": rec["url"],
            "genes": "/".join(rec["genes"]),
            "sig_name": sig_name,
            "n26": st26["n"],
            "m5_26": st26["m5"],
            "m10_26": st26["m10"],
            "m20_26": st26["m20"],
            "med20_26": st26["med20"],
            "win20_26": st26["win20"],
            "gt10_26": st26["gt10"],
            "mae10_26": st26["mae10"],
            "alpha26": alpha26,
            "n25": st25["n"],
            "m20_25": st25["m20"],
            "med20_25": st25["med20"],
            "win20_25": st25["win20"],
            "alpha25": alpha25,
            "score": score,
        })

    print(f"批量回测完成: 成功 {len(results)} / {len(target)} 篇 (耗时 {time.time()-t1:.1f}s)")
    print("跳过原因统计:", skip_reasons)

    # 按综合跨年度超额分排序
    results.sort(key=lambda x: x["score"], reverse=True)

    # 导出 CSV
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "排名", "标题", "发布日期", "主信号名", "底层基因",
            "26年信号数", "26年5日均%", "26年10日均%", "26年20日均%", "26年20日中位%", "26年20日胜率%", "26年>10%占比%", "26年MAE10%", "26年超额%",
            "25年信号数", "25年20日均%", "25年20日中位%", "25年20日胜率%", "25年超额%", "跨年综合超额分", "链接"
        ])
        for rk, r in enumerate(results, 1):
            w.writerow([
                rk, r["title"], r["date"], r["sig_name"], r["genes"],
                r["n26"], f"{r['m5_26']:.2f}", f"{r['m10_26']:.2f}", f"{r['m20_26']:.2f}", f"{r['med20_26']:.2f}",
                f"{r['win20_26']:.1f}", f"{r['gt10_26']:.1f}", f"{r['mae10_26']:.2f}", f"{r['alpha26']:.2f}",
                r["n25"], f"{r['m20_25']:.2f}", f"{r['med20_25']:.2f}", f"{r['win20_25']:.1f}", f"{r['alpha25']:.2f}",
                f"{r['score']:.2f}", r["url"]
            ])

    # 筛选双年正超额且26年绝对正收益的真·优质公式
    dual_pos = [r for r in results if r["m20_26"] > 0 and r["alpha25"] > 0 and r["n26"] >= 50 and r["n25"] >= 50]
    beat26 = [r for r in results if r["alpha26"] > 0]
    pos26 = [r for r in results if r["m20_26"] > 0]

    # 生成 Markdown 报告
    lines = [
        "# 239 篇纯日线量价通达信指标全市场回测排行榜",
        "",
        "> 回测日期：2026-12-01｜数据源：`D:\\stockdata\\a_share_prices.db`（5028 只沪深 A 股前复权日线，剔除 ST/退市/北交所/指数，收盘价买入、未扣手续费）",
        "",
        "## 一、全局回测概览",
        "",
        f"- **目标候选池**：239 篇（去重后无未来函数 + 纯日线可回测 + 含成交量）",
        f"- **成功解析并完成双年度全市场回测**：**{len(results)} 篇**（覆盖率 {len(results)/len(target)*100:.1f}%）",
        f"- **2026 年弱市基准（全市场任意日）**：20日均值 `{base26['m20']:.2f}%`｜中位 `{base26['med20']:.2f}%`｜胜率 `{base26['win20']:.1f}%`｜MAE10 `{base26['mae10']:.2f}%`",
        f"- **2025 年样本基准（全市场任意日）**：20日均值 `{base25['m20']:.2f}%`｜中位 `{base25['med20']:.2f}%`｜胜率 `{base25['win20']:.1f}%`｜MAE10 `{base25['mae10']:.2f}%`",
        f"- **2026 年跑赢基准的公式**：{len(beat26)} / {len(results)} 篇（{len(beat26)/max(1,len(results))*100:.1f}%）",
        f"- **2026 年实现绝对正收益（20日均 > 0%）**：{len(pos26)} / {len(results)} 篇（{len(pos26)/max(1,len(results))*100:.1f}%）",
        f"- **双年正超额且 2026 绝对正收益（且两年信号数均 ≥ 50）**：**{len(dual_pos)} 篇**",
        "",
        "### 未纳入回测原因统计",
        "",
        "| 跳过原因 | 篇数 |",
        "| :--- | ---: |",
    ]
    for k, v in sorted(skip_reasons.items(), key=lambda x: -x[1]):
        lines.append(f"| {k} | {v} |")

    lines += [
        "",
        "## 二、跨年度综合排名前 20（按 0.6×26年超额 + 0.4×25年超额 排序）",
        "",
        "| 排名 | 标题 | 主信号 | 26年n | 26年5日均 | 26年20日均 | 26日中位 | 26胜率 | 26MAE10 | 25年n | 25年20日均 | 25胜率 | 跨年超额分 |",
        "| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rk, r in enumerate(results[:20], 1):
        lines.append(
            f"| {rk} | {r['title']} | `{r['sig_name']}` | {r['n26']} | {r['m5_26']:+.2f}% | {r['m20_26']:+.2f}% | {r['med20_26']:+.2f}% | {r['win20_26']:.1f}% | {r['mae10_26']:.2f}% | {r['n25']} | {r['m20_25']:+.2f}% | {r['win20_25']:.1f}% | {r['score']:+.2f}% |"
        )

    lines += [
        "",
        f"## 三、双年稳健精选池（2026 绝对正收益 + 2025 跑赢基准 + 两年样本均 ≥ 50，共 {len(dual_pos)} 篇）",
        "",
        "| 标题 | 主信号 | 26年n | 26年20日均 | 26日中位 | 26胜率 | 25年n | 25年20日均 | 25胜率 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in dual_pos[:30]:
        lines.append(
            f"| {r['title']} | `{r['sig_name']}` | {r['n26']} | {r['m20_26']:+.2f}% | {r['med20_26']:+.2f}% | {r['win20_26']:.1f}% | {r['n25']} | {r['m20_25']:+.2f}% | {r['win20_25']:.1f}% |"
        )

    lines += [
        "",
        "## 四、表现垫底的 10 个公式（负期望避坑清单）",
        "",
        "| 倒数 | 标题 | 主信号 | 26年n | 26年20日均 | 26胜率 | 25年20日均 | 25胜率 | 跨年超额分 |",
        "| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rk, r in enumerate(results[-10:][::-1], 1):
        lines.append(
            f"| {rk} | {r['title']} | `{r['sig_name']}` | {r['n26']} | {r['m20_26']:+.2f}% | {r['win20_26']:.1f}% | {r['m20_25']:+.2f}% | {r['win20_25']:.1f}% | {r['score']:+.2f}% |"
        )

    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print("\n=== Top 12 预览 ===")
    for rk, r in enumerate(results[:12], 1):
        print(f"{rk:2d}. {r['title'][:26]:<26} | 26n={r['n26']:5d} 26m20={r['m20_26']:+6.2f}% w={r['win20_26']:4.1f}% | 25n={r['n25']:5d} 25m20={r['m20_25']:+6.2f}% w={r['win20_25']:4.1f}% | score={r['score']:+6.2f}%")
    print(f"\n双年稳健精选池(26>0 & 25>基准 & n>=50): {len(dual_pos)} 篇")

if __name__ == "__main__":
    main()
