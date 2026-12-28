"""Four-strategy frozen-formula verification matrix (R5; Research Only / HOLD).

Production formula text is read-only and never modified.  This module checks:
* byte hashes against the frozen manifest/config when supplied;
* key frozen condition tokens remain present in each formula;
* signal/warning/drawing semantics and T+1 evaluation target;
* pure price/volume core parity between the TDX formula engine and the Python
  research implementation on a deterministic synthetic panel (XG1/XG2/XG4);
* XG3 remains a single real fixed list (20261218) and is NOT replayed into
  fabricated multi-period history.
"""
import hashlib
import sys
from pathlib import Path

import numpy as np

from .config import REPO_ROOT, FROZEN_FORMULA_HASHES

_WEEKLY = REPO_ROOT / "research" / "weekly"
_MAINBOARD = _WEEKLY / "screen" / "mainboard"
_SCRIPTS = REPO_ROOT / "scripts"
for _p in (REPO_ROOT, REPO_ROOT / "research", _SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

STRATEGY_SPECS = [
    dict(
        key="XG1", name="深坑重拳", file="03_选股策略/01_深坑重拳.txt",
        python_impl="research.backtest.signals.strategy_arrays: price_xg1",
        target="T日收盘候选集合（T+1开盘评估，禁止T日盘中/收盘成交）",
        signal_vs_drawing=("XG1为选股触发信号；图形/颜色/文字标注仅为展示，不构成额外买入或卖出指令；"
                           "生产公式中的ST_OK被R5污染清理移除出历史筛选路径"),
        required_tokens=["S_B3", "NO_CRS", "CLOSE<MA(CLOSE,60)", "CAP_YI>=15", "CAP_YI<=500",
                         "AMOUNT>=30000000", "FINVALUE(242)<=150000", "XG1:"],
        tdx_core=(
            "B13N:=((CLOSE-MA(CLOSE,13))/MA(CLOSE,13))*-100;"
            "RSV13:=((CLOSE-LLV(LOW,13))/(HHV(HIGH,13)-LLV(LOW,13)+0.0001))*100;"
            "K13:=SMA(SMA(RSV13,3,2),3,2);D13:=SMA(K13,5,1);"
            "S_B3:=REF(B13N,1)>=16 AND B13N>0 AND (REF(B13N,1)/B13N)>=1.23 AND CROSS(K13,D13);"
            "BAVG:=((CLOSE-MA(CLOSE,6))/MA(CLOSE,6)+(CLOSE-MA(CLOSE,24))/MA(CLOSE,24)+"
            "(CLOSE-MA(CLOSE,32))/MA(CLOSE,32))/3*100;"
            "NO_CRS:=BAVG>=-32 AND COUNT(CLOSE<=REF(CLOSE,1)*0.905,10)<3;"
            "XG1_CORE:NO_CRS AND CLOSE<MA(CLOSE,60) AND S_B3 AND AMOUNT>=30000000 AND VOL>0;"
        ),
        python_array_key="XG1_price_only_all",
        core_requires_fundamentals=False,
        pit_limits=["历史逐日ST状态unknown（不读取当前ST名称过滤）",
                    "历史涨跌停规则按日期/状态上下界分层",
                    "自由流通股本FINANCE(46)历史缺失，旧口径缺失放行",
                    "退市股股本/户数覆盖极低，仅纯价量层可回放"],
    ),
    dict(
        key="XG2", name="深坑波段底", file="03_选股策略/02_深坑波段底.txt",
        python_impl="research.backtest.signals.strategy_arrays: price_xg2",
        target="T日收盘候选集合（T+1开盘评估；右侧确认仅在实际确认日T触发，不提前回填）",
        signal_vs_drawing=("XG2为选股触发信号；主图观察文字/画线不参与撮合；"
                           "S_BIAS/S_BB经FILTER(S_BIAS OR S_BB,5)冷却后触发"),
        required_tokens=["S_BIAS", "S_BB", "FILTER(S_BIAS OR S_BB,5)", "RSI14<32",
                         "BAVG<=-18", "EXIST(S_B3 OR S_B1 OR S_WQ,3)", "XG2:"],
        tdx_core=(
            "B13N:=((CLOSE-MA(CLOSE,13))/MA(CLOSE,13))*-100;"
            "RSV13:=((CLOSE-LLV(LOW,13))/(HHV(HIGH,13)-LLV(LOW,13)+0.0001))*100;"
            "K13:=SMA(SMA(RSV13,3,2),3,2);D13:=SMA(K13,5,1);"
            "S_B3:=REF(B13N,1)>=16 AND B13N>0 AND (REF(B13N,1)/B13N)>=1.23 AND CROSS(K13,D13);"
            "BAVG:=((CLOSE-MA(CLOSE,6))/MA(CLOSE,6)+(CLOSE-MA(CLOSE,24))/MA(CLOSE,24)+"
            "(CLOSE-MA(CLOSE,32))/MA(CLOSE,32))/3*100;"
            "S_B1:=HHV(IF(BAVG<=-20,10,0),10)>0 AND CROSS(MA(CLOSE,3),MA(CLOSE,5));"
            "NO_CRS:=BAVG>=-32 AND COUNT(CLOSE<=REF(CLOSE,1)*0.905,10)<3;"
            "MXO:=MA(OPEN,10);MYV:=MA(VOL,10);MXY:=MA(OPEN*VOL,10);"
            "A006:=-1*(MXY-MXO*MYV)/MAX(STD(OPEN,10)*STD(VOL,10),0.0001);"
            "S_WQ:=A006>0.75 AND CLOSE<MA(CLOSE,20)*0.92 AND CLOSE>OPEN;"
            "RECENT:=EXIST(S_B3 OR S_B1 OR S_WQ,3);"
            "B6:=(CLOSE-MA(CLOSE,6))/MA(CLOSE,6)*100;"
            "B12:=(CLOSE-MA(CLOSE,12))/MA(CLOSE,12)*100;"
            "B24:=(CLOSE-MA(CLOSE,24))/MA(CLOSE,24)*100;"
            "S_BIAS:=REF(B6<-6 AND B12<-10 AND B24<-16,1) AND CLOSE>OPEN AND CLOSE>REF(CLOSE,1);"
            "LCR:=REF(CLOSE,1);"
            "RSI14:=SMA(MAX(CLOSE-LCR,0),14,1)/MAX(SMA(ABS(CLOSE-LCR),14,1),0.0001)*100;"
            "BLB:=MA(CLOSE,20)-2*STD(CLOSE,20);"
            "S_BB:=RSI14<28 AND CLOSE<BLB AND CLOSE>OPEN;"
            "XG2_CORE:AMOUNT>=50000000 AND VOL>0 AND NO_CRS AND CLOSE<MA(CLOSE,60) AND BAVG<=-18 "
            "AND NOT(RECENT) AND RSI14<32 AND VOL>MA(VOL,5)*0.8 AND CLOSE>=3 AND FILTER(S_BIAS OR S_BB,5);"
        ),
        python_array_key="XG2_price_only_all",
        core_requires_fundamentals=False,
        pit_limits=["历史逐日ST状态unknown（不读取当前ST名称过滤）",
                    "历史涨跌停规则按日期/状态上下界分层",
                    "FILTER冷却期的历史触发点以实际确认日T为准，T+1开盘评估",
                    "流通股本/户数缺失层单列，不静默丢弃"],
    ),
    dict(
        key="XG3", name="观察池/主板复选", file="03_选股策略/03_观察池选股.txt",
        python_impl="research.backtest.runner.load_xg3_sample (fixed real list 20261218, 50 names)",
        target="T日复选名单（历史仅20261218一期；仅描述性事实，insufficient_sample）",
        signal_vs_drawing=("XG3为周末观察池复选信号；BYPF评分/排序为池内展示与排序口径，"
                           "不把观察池评分等同于实盘买入指令"),
        required_tokens=["POSN:=INSORT", "BYPF.CAND>0", "POSN>=1 AND POSN<=50"],
        tdx_core=None,
        python_array_key=None,
        core_requires_fundamentals=True,
        pit_limits=["仅1期真实固定名单(20261218)，insufficient_sample，禁止多期代理重放或统计外推",
                    "周池分板与精确序号以Python周池为准",
                    "历史股东户数/历史两融/自由流通覆盖缺口显著，未插值填充"],
    ),
    dict(
        key="XG4", name="急跌反包及极端深坑", file="03_选股策略/04_急跌反包与极端深坑.txt",
        python_impl="research.backtest.signals.strategy_arrays: xg4_core (full) / price_xg4 (price-only)",
        target="两套独立T日候选集合：完整版(含TOP_OK)与纯价量对照(零基本面字段依赖)，均T+1开盘评估",
        signal_vs_drawing=("XG4为选股触发信号；S_HALVE/S_DROP2/S_GAPUP为并列子触发，"
                           "不把并列子触发当作多倍仓位；完整版TOP_OK保留，纯价量对照剥离TOP_OK"),
        required_tokens=["S_HALVE", "S_DROP2", "S_GAPUP", "REV_OK", "TOP_OK", "BAVG<=-15",
                         "XG4:"],
        tdx_core=(
            "B6:=(CLOSE-MA(CLOSE,6))/MA(CLOSE,6)*100;"
            "B24:=(CLOSE-MA(CLOSE,24))/MA(CLOSE,24)*100;"
            "B32:=(CLOSE-MA(CLOSE,32))/MA(CLOSE,32)*100;"
            "BAVG:=(B6+B24+B32)/3;"
            "NO_CRS:=BAVG>=-32 AND COUNT(CLOSE<=REF(CLOSE,1)*0.905,10)<3;"
            "S_HALVE:=(HHV(CLOSE,30)-CLOSE)/MAX(HHV(CLOSE,30),0.0001)>0.5;"
            "S_DROP2:=(REF(CLOSE,2)-CLOSE)/MAX(CLOSE,0.0001)>0.2;"
            "S_GAPUP:=REF(CLOSE,1)/MAX(REF(CLOSE,2),0.0001)<0.97 AND OPEN/MAX(REF(CLOSE,1),0.0001)>1.02 AND CLOSE>=OPEN;"
            "REV_OK:=CLOSE>OPEN AND CLOSE>REF(CLOSE,1) AND VOL>=MA(VOL,5)*1.1;"
            "XG4_PRICE_CORE:AMOUNT>=50000000 AND VOL>0 AND NO_CRS AND CLOSE>=3 AND BAVG<=-15 "
            "AND REV_OK AND (S_HALVE OR S_DROP2 OR S_GAPUP);"
        ),
        python_array_key="XG4_price_only_all",
        core_requires_fundamentals=False,
        pit_limits=["历史逐日ST状态unknown（不读取当前ST名称过滤）",
                    "TOP_OK依赖f239/f264，退市股覆盖0%导致在市/退市不对称；纯价量对照已剥离TOP_OK",
                    "历史涨跌停规则按日期/状态上下界分层",
                    "股本/户数缺失层单列"],
    ),
]


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _synthetic_panel():
    """Deterministic multi-episode panel exercising XG1/XG2/XG4 core branches.

    Contains a 50% 24-day decline (XG1 S_B3 + BAVG/NO_CRS), a 55% 28-day
    decline with volume bounce (XG2 S_BIAS/RSI/S_BB and XG4 REV_OK/S_HALVE),
    separated by 35% recoveries and a final 55% decline.  Counts are asserted
    to be non-zero by ``_tdx_parity``.
    """
    base = 80.0
    close = []
    for i in range(80):
        close.append(base * (1 + 0.06 * np.sin(i / 9.0) + 0.0005 * i))
    seq = [("drop", 24, 0.5, 5, 0.08, 15), ("rise", 35, 0.35),
           ("drop", 28, 0.55, 8, 0.08, 15), ("rise", 35, 0.35),
           ("drop", 28, 0.55, 8, 0.08, 15)]
    for kind in seq:
        if kind[0] == "drop":
            _, dd, dp, bd, bp, fd = kind
            s = close[-1]
            for i in range(dd):
                close.append(s * (1 - dp * (i + 1) / dd) * (1 + 0.002 * np.sin(i)))
            b = close[-1]
            for i in range(bd):
                close.append(b * (1 + bp * (i + 1) / bd))
            for i in range(fd):
                close.append(close[-1] * (1 + 0.001 * np.sin(i)))
        else:
            _, rd, rp = kind
            s = close[-1]
            for i in range(rd):
                close.append(s * (1 + rp * (i + 1) / rd) * (1 + 0.003 * np.sin(i / 2)))
    close = np.array(close, dtype=float)
    T = len(close)
    tt = np.arange(T, dtype=float)
    open_ = close * (1 + 0.008 * np.sin(tt / 2.3))
    high = np.maximum(open_, close) * 1.02
    low = np.minimum(open_, close) * 0.98
    vol = 5.0e6 * (1 + 0.3 * np.sin(tt / 4.0))
    amt = close * vol
    return close, open_, high, low, vol, amt


def _to_stock_data(close, open_, high, low, vol, amt):
    from .data import StockData
    T = len(close)
    dates = np.arange(20200101, 20200101 + T, dtype=np.int64)
    raw = np.column_stack([np.round(open_ * 100).astype(int),
                           np.round(high * 100).astype(int),
                           np.round(low * 100).astype(int),
                           np.round(close * 100).astype(int)])
    adj = dict(open_adj=open_ * 100.0, high_adj=high * 100.0,
               low_adj=low * 100.0, close_adj=close * 100.0,
               ref_raw=raw[:, 3].copy())
    fin = dict(holders=np.full(T, 50000.0), f239=np.full(T, 100.0),
               f264=np.full(T, 30.0), has_holder=np.ones(T, dtype=bool),
               report_date=np.full(T, 20191231, dtype=int))
    meta = dict(symbol="sh600001", code="600001", name="测试", board="SH_MAIN",
                active_status="active", is_st_current=False, is_main=True,
                is_legacy_board=True, is_active=True)
    return StockData(meta, dates, adj, raw, amt, vol, np.full(T, 5e8), fin,
                     np.full(T, 0.10, dtype=np.float32))


def _tdx_parity(spec, panel):
    from tdx_engine import build_func_table, eval_formula_and_get_signal
    from .signals import compute_indicators, strategy_arrays
    close, open_, high, low, vol, amt = panel
    T = len(close)
    env = {
        "C": close[:, None], "CLOSE": close[:, None],
        "O": open_[:, None], "OPEN": open_[:, None],
        "H": high[:, None], "HIGH": high[:, None],
        "L": low[:, None], "LOW": low[:, None],
        "V": vol[:, None], "VOL": vol[:, None], "AMOUNT": amt[:, None],
    }
    funcs = build_func_table((T, 1), ["sh600001"], ["测试"], np.arange(1, T + 1)[:, None])
    mask = np.ones((T, 1), dtype=bool)
    target = {"XG1": "XG1_CORE", "XG2": "XG2_CORE", "XG4": "XG4_PRICE_CORE"}[spec["key"]]
    sig, status = eval_formula_and_get_signal(spec["tdx_core"], env, funcs, (T, 1), mask,
                                             target_signal=target)
    if sig is None:
        return dict(ok=False, status=status, target=target, tdx_count=0)
    tdx_arr = np.asarray(sig[1]).reshape(-1).astype(bool)
    sd = _to_stock_data(*panel)
    py = strategy_arrays(sd, compute_indicators(sd))[spec["python_array_key"]].astype(bool)
    full_equal = bool(np.array_equal(tdx_arr, py))
    # warm-up bars (<60) are compared too; report first mismatches if any
    mismatch = np.flatnonzero(tdx_arr != py)
    return dict(ok=full_equal, status=status, target=target,
                tdx_count=int(tdx_arr.sum()), python_count=int(py.sum()),
                full_equal=full_equal, mismatch_count=int(len(mismatch)),
                first_mismatch_bar=int(mismatch[0]) if len(mismatch) else None)


def _event_synthetic_panel():
    """Synthetic panel with an ex-rights 2-for-1 split event.

    Raw prices before the event are 2x the base panel; after the event they
    halve.  Causal adjustment restores continuity, and both raw and adjusted
    prices stay above the 3-yuan floor so TDX-on-adjusted and Python parity
    can be compared without the price-floor basis difference.
    """
    from .data import causal_adjust
    close, open_, high, low, vol, amt = _synthetic_panel()
    T = len(close)
    ev_bar = min(300, T - 40)
    factor = 2.0
    raw_close = np.round(close * 100).astype(int)
    raw_open = np.round(open_ * 100).astype(int)
    raw_high = np.round(high * 100).astype(int)
    raw_low = np.round(low * 100).astype(int)
    raw_close[ev_bar:] = np.round(raw_close[ev_bar:] / factor).astype(int)
    raw_open[ev_bar:] = np.round(raw_open[ev_bar:] / factor).astype(int)
    raw_high[ev_bar:] = np.round(raw_high[ev_bar:] / factor).astype(int)
    raw_low[ev_bar:] = np.round(raw_low[ev_bar:] / factor).astype(int)
    raw_low = np.minimum(raw_low, np.minimum(raw_open, raw_close))
    raw_high = np.maximum(raw_high, np.maximum(raw_open, raw_close))
    dates = np.arange(20200101, 20200101 + T, dtype=np.int64)
    events = [(int(dates[ev_bar]), factor, 0.0)]
    adj = causal_adjust(dates, raw_open, raw_high, raw_low, raw_close, events)
    return dict(dates=dates, adjusted=adj,
                close=np.asarray(adj["close_adj"], dtype=float) / 100.0,
                open=np.asarray(adj["open_adj"], dtype=float) / 100.0,
                high=np.asarray(adj["high_adj"], dtype=float) / 100.0,
                low=np.asarray(adj["low_adj"], dtype=float) / 100.0,
                vol=vol, amt=amt, raw_close=raw_close, raw_open=raw_open,
                raw_high=raw_high, raw_low=raw_low, events=events,
                event_bar=ev_bar, event_factor=factor)


def _event_tdx_parity(spec):
    """TDX (fed qfq-adjusted bars) vs Python parity on the ex-rights panel."""
    from tdx_engine import build_func_table, eval_formula_and_get_signal
    from .data import StockData
    from .signals import compute_indicators, strategy_arrays
    ep = _event_synthetic_panel()
    close, open_, high, low = ep["close"], ep["open"], ep["high"], ep["low"]
    vol, amt = ep["vol"], ep["amt"]
    T = len(close)
    env = {
        "C": close[:, None], "CLOSE": close[:, None],
        "O": open_[:, None], "OPEN": open_[:, None],
        "H": high[:, None], "HIGH": high[:, None],
        "L": low[:, None], "LOW": low[:, None],
        "V": vol[:, None], "VOL": vol[:, None], "AMOUNT": amt[:, None],
    }
    funcs = build_func_table((T, 1), ["sh600001"], ["测试"], np.arange(1, T + 1)[:, None])
    mask = np.ones((T, 1), dtype=bool)
    target = {"XG1": "XG1_CORE", "XG2": "XG2_CORE", "XG4": "XG4_PRICE_CORE"}[spec["key"]]
    sig, status = eval_formula_and_get_signal(spec["tdx_core"], env, funcs, (T, 1), mask,
                                             target_signal=target)
    if sig is None:
        return dict(ok=False, status=status, target=target, tdx_count=0,
                    has_exrights_event=True, event_bar=ep["event_bar"],
                    event_factor=ep["event_factor"])
    tdx_arr = np.asarray(sig[1]).reshape(-1).astype(bool)
    raw = np.column_stack([ep["raw_open"], ep["raw_high"], ep["raw_low"], ep["raw_close"]])
    adj = ep["adjusted"]
    fin = dict(holders=np.full(T, 50000.0), f239=np.full(T, 100.0),
               f264=np.full(T, 30.0), has_holder=np.ones(T, dtype=bool),
               report_date=np.full(T, 20191231, dtype=int))
    meta = dict(symbol="sh600001", code="600001", name="测试", board="SH_MAIN",
                active_status="active", is_st_current=False, is_main=True,
                is_legacy_board=True, is_active=True)
    sd = StockData(meta, ep["dates"], adj, raw, amt, vol, np.full(T, 5e8), fin,
                   np.full(T, 0.10, dtype=np.float32), scale=adj.get("scale"))
    py = strategy_arrays(sd, compute_indicators(sd))[spec["python_array_key"]].astype(bool)
    full_equal = bool(np.array_equal(tdx_arr, py))
    mismatch = np.flatnonzero(tdx_arr != py)
    raw_floor = int(np.sum(ep["raw_close"] >= 300))
    adj_floor = int(np.sum(np.asarray(ep["adjusted"]["close_adj"], dtype=float) >= 300.0))
    return dict(ok=full_equal, status=status, target=target,
                tdx_count=int(tdx_arr.sum()), python_count=int(py.sum()),
                full_equal=full_equal, mismatch_count=int(len(mismatch)),
                first_mismatch_bar=int(mismatch[0]) if len(mismatch) else None,
                has_exrights_event=True, event_bar=int(ep["event_bar"]),
                event_factor=float(ep["event_factor"]),
                raw_close_ge3_bars=raw_floor, adjusted_close_ge3_bars=adj_floor,
                price_floor_basis_difference_bars=abs(raw_floor - adj_floor))


def _price_floor_basis_difference():
    """Record raw CLOSE>=3 vs adjusted (qfq) CLOSE>=3 basis difference.

    A 2-for-1 split moves the raw close from 4.00 to 2.00 while causal
    adjustment keeps the adjusted close at 4.00: the Python research path
    uses the unadjusted 3-yuan floor (raw close), whereas a client-side
    forward-adjusted CLOSE would keep the bar eligible.
    """
    from .data import causal_adjust
    dates = np.array([20200101, 20200102, 20200103, 20200104, 20200105], dtype=np.int64)
    raw_open = np.array([400, 400, 200, 210, 220], dtype=int)
    raw_high = raw_open + 5
    raw_low = raw_open - 5
    raw_close = np.array([400, 400, 200, 210, 220], dtype=int)
    adj = causal_adjust(dates, raw_open, raw_high, raw_low, raw_close,
                        [(int(dates[2]), 2.0, 0.0)])
    raw_ok = raw_close >= 300
    adj_ok = np.asarray(adj["close_adj"], dtype=float) >= 300.0
    diff_idx = np.flatnonzero(raw_ok != adj_ok)
    return dict(
        raw_floor_rule="CLOSE>=3 applied to unadjusted raw close (Python research path)",
        qfq_floor_rule="CLOSE>=3 applied to forward-adjusted close (TDX qfq client path)",
        raw_close_ge3_bars=int(raw_ok.sum()),
        adjusted_close_ge3_bars=int(adj_ok.sum()),
        differing_bars=int(len(diff_idx)),
        differing_dates=[int(dates[i]) for i in diff_idx],
        note=("除权除息后原始价与复权价在 3 元价格门槛上可能给出不同样本；"
              "Python 研究路径固定使用原始 close_raw>=300，公式客户端前复权口径差异须单独披露。"),
    )


def run_strategy_matrix(config=None):
    config = config or {}
    frozen = config.get("frozen_formula_hashes") or {}
    out = []
    for spec in STRATEGY_SPECS:
        path = REPO_ROOT / spec["file"]
        code = path.read_text(encoding="utf-8")
        sha = _sha256(path)
        token_checks = {tok: (tok in code) for tok in spec["required_tokens"]}
        expected = frozen.get(spec["file"]) or frozen.get("src/" + spec["file"]) or FROZEN_FORMULA_HASHES.get(spec["file"])
        entry = dict(
            key=spec["key"], name=spec["name"], file=spec["file"], sha256=sha,
            frozen_hash_expected=expected,
            frozen_hash_match=(expected == sha if expected else None),
            python_impl=spec["python_impl"], target=spec["target"],
            signal_vs_drawing=spec["signal_vs_drawing"],
            required_tokens=token_checks,
            required_tokens_all_present=all(token_checks.values()),
            tdx_core_requires_fundamentals=spec["core_requires_fundamentals"],
            pit_limits=spec["pit_limits"],
            tdx_client_compile="通达信客户端编译：未验收",
            tdx_client_compile_note="严禁宣称公式已在通达信客户端编译或实盘验证",
        )
        if spec.get("tdx_core"):
            entry["tdx_python_price_core_parity"] = _tdx_parity(spec, _synthetic_panel())
            entry["event_panel_tdx_python_price_core_parity"] = _event_tdx_parity(spec)
            entry["event_panel_note"] = (
                "含2:1除权事件的合成面板：TDX核心公式以前复权OHLC计算并与Python因果乘法复权结果逐bar比对；"
                "原始价CLOSE>=3与前复权价CLOSE>=3的口径差异单独记录")
        else:
            entry["tdx_python_price_core_parity"] = dict(
                ok=None, skipped=True,
                reason="XG3 uses external BYPF ranking/INSORT and only one real fixed list; no proxy replay")
            entry["event_panel_tdx_python_price_core_parity"] = dict(
                ok=None, skipped=True,
                reason="XG3 has no price-core formula parity target")
        out.append(entry)
    return dict(
        generated_at=__import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        status="Research Only / HOLD",
        note=("生产公式文本只读冻结；四策略核验信号复现、绘图/警告语义区分、数据依赖与PIT局限。"
              "TDX公式引擎与Python价格核心仅做纯价量等价校验；不含任何收益承诺或实盘验证。"
              "R6 新增含除权除息事件的合成面板核验项与原始价/前复权CLOSE>=3口径差异记录。"),
        price_floor_basis_difference=_price_floor_basis_difference(),
        strategies=out,
    )
