"""Causal technical indicators and pre-registered strategy signals."""
import numpy as np
import pandas as pd


def rolling_mean(x, n):
    return pd.Series(np.asarray(x, dtype=float)).rolling(n).mean().to_numpy()


def rolling_std(x, n, ddof=1):
    return pd.Series(np.asarray(x, dtype=float)).rolling(n).std(ddof=ddof).to_numpy()


def rolling_max(x, n):
    return pd.Series(np.asarray(x, dtype=float)).rolling(n).max().to_numpy()


def rolling_min(x, n):
    return pd.Series(np.asarray(x, dtype=float)).rolling(n).min().to_numpy()


def sma_tdx(x, n, m=1):
    return pd.Series(np.asarray(x, dtype=float)).ewm(
        alpha=float(m) / float(n), adjust=False, ignore_na=True).mean().to_numpy()


def ema_tdx(x, n):
    return pd.Series(np.asarray(x, dtype=float)).ewm(
        span=int(n), adjust=False, ignore_na=True).mean().to_numpy()


def shift_nan(x, n=1):
    x = np.asarray(x, dtype=float)
    out = np.full(x.shape, np.nan, dtype=float)
    if n < len(x):
        out[n:] = x[:-n]
    return out


def cross(a, b):
    return (a > b) & (shift_nan(a, 1) <= shift_nan(b, 1))


def filt_tdx(cond, n):
    out = np.zeros(len(cond), dtype=bool)
    cool = 0
    for i, value in enumerate(cond):
        if cool == 0 and value:
            out[i] = True
            cool = n
        elif cool > 0:
            cool -= 1
    return out


def compute_indicators(sd):
    C, O, H, L, V = sd.close_adj, sd.open_adj, sd.high_adj, sd.low_adj, sd.volume
    n = len(C)
    ma = {k: rolling_mean(C, k) for k in (3, 5, 6, 10, 12, 13, 20, 24, 30, 32, 34, 60)}
    m3, m5, m6, m10, m12, m13, m20, m24, m30, m32, m34, m60 = (
        ma[3], ma[5], ma[6], ma[10], ma[12], ma[13], ma[20], ma[24], ma[30], ma[32], ma[34], ma[60])
    mv5 = rolling_mean(V, 5)
    avg20_amt = rolling_mean(sd.amount, 20)
    b6 = (C - m6) / np.where(m6 != 0, m6, np.nan) * 100.0
    b12 = (C - m12) / np.where(m12 != 0, m12, np.nan) * 100.0
    b24 = (C - m24) / np.where(m24 != 0, m24, np.nan) * 100.0
    b32 = (C - m32) / np.where(m32 != 0, m32, np.nan) * 100.0
    bavg = (b6 + b24 + b32) / 3.0
    b13n = ((C - m13) / np.where(m13 != 0, m13, np.nan)) * -100.0
    ll13 = rolling_min(L, 13)
    hh13 = rolling_max(H, 13)
    rsv13 = (C - ll13) / (hh13 - ll13 + 0.0001) * 100.0
    k13 = sma_tdx(sma_tdx(rsv13, 3, 2), 3, 2)
    d13 = sma_tdx(k13, 5, 1)
    rb13 = shift_nan(b13n, 1)
    s_b3 = (rb13 >= 16.0) & (b13n > 0) & ((rb13 / np.where(b13n > 0, b13n, np.nan)) >= 1.23) & cross(k13, d13)
    rc1 = shift_nan(C, 1)
    sharp_drop = (C <= rc1 * 0.905).astype(float)
    no_crs = (bavg >= -32.0) & (pd.Series(sharp_drop).rolling(10, min_periods=1).sum().to_numpy() < 3)
    bdeep = pd.Series((bavg <= -20.0).astype(float)).rolling(10, min_periods=1).max().to_numpy()
    s_b1 = (bdeep > 0) & cross(m3, m5)
    mxo = rolling_mean(O, 10)
    myv = rolling_mean(V, 10)
    mxy = rolling_mean(O * V, 10)
    sdo = rolling_std(O, 10, ddof=1)
    sdv = rolling_std(V, 10, ddof=1)
    a006 = -1.0 * (mxy - mxo * myv) / np.maximum(sdo * sdv, 0.0001)
    s_wq = (a006 > 0.75) & (C < m20 * 0.92) & (C > O)
    recent = pd.Series((s_b3 | s_b1 | s_wq).astype(float)).rolling(3, min_periods=1).sum().to_numpy() > 0
    diff_c = C - rc1
    rsi14 = (sma_tdx(np.maximum(diff_c, 0.0), 14, 1)
             / np.maximum(sma_tdx(np.abs(diff_c), 14, 1), 0.0001) * 100.0)
    s_bias = shift_nan(((b6 < -6) & (b12 < -10) & (b24 < -16)).astype(float), 1) > 0.5
    s_bias = s_bias & (C > O) & (C > rc1)
    blb = m20 - 2.0 * rolling_std(C, 20, ddof=1)
    s_bb = (rsi14 < 28.0) & (C < blb) & (C > O)
    filt_sb = filt_tdx(s_bias | s_bb, 5)
    hh30 = rolling_max(C, 30)
    s_halve = (hh30 - C) / np.maximum(hh30, 0.0001) > 0.5
    rc2 = shift_nan(C, 2)
    s_drop2 = (rc2 - C) / np.maximum(C, 0.0001) > 0.2
    s_gapup = ((rc1 / np.maximum(rc2, 0.0001) < 0.97)
               & (O / np.maximum(rc1, 0.0001) > 1.02) & (C >= O))
    rev_ok = (C > O) & (C > rc1) & (V >= mv5 * 1.1)
    rsv21 = (C - rolling_min(L, 21)) / (rolling_max(H, 21) - rolling_min(L, 21) + 0.0001) * 100.0
    k21 = sma_tdx(sma_tdx(rsv21, 3, 1), 3, 1)
    d21 = sma_tdx(k21, 3, 1)
    kdj_low_cross = cross(k21, d21) & (k21 < 20.0)
    dif = ema_tdx(C, 12) - ema_tdx(C, 26)
    dea = ema_tdx(dif, 9)
    macd_low_cross = cross(dif, dea) & (dif < 0.0)
    hh250 = rolling_max(H, 250)
    h250 = C / np.maximum(hh250, 0.0001) - 1.0
    r20 = C / np.maximum(shift_nan(C, 20), 0.0001) - 1.0
    vr = sd.amount / np.maximum(avg20_amt, 1.0)
    chg1 = C / np.maximum(rc1, 0.0001) - 1.0
    stall = (vr >= 1.5) & (chg1 < 0.03)
    fade = pd.Series((H / np.maximum(C, 0.0001) - 1.0 >= 0.04).astype(float)).rolling(
        20, min_periods=1).sum().to_numpy() >= 2
    return dict(
        n=n, ma=ma, m3=m3, m5=m5, m6=m6, m10=m10, m12=m12, m13=m13, m20=m20,
        m24=m24, m30=m30, m32=m32, m34=m34, m60=m60, mv5=mv5, avg20_amt=avg20_amt,
        b6=b6, b12=b12, b24=b24, b32=b32, bavg=bavg, b13n=b13n, s_b3=s_b3,
        no_crs=no_crs, s_b1=s_b1, s_wq=s_wq, recent=recent, rsi14=rsi14,
        s_bias=s_bias, s_bb=s_bb, filt_sb=filt_sb, s_halve=s_halve,
        s_drop2=s_drop2, s_gapup=s_gapup, rev_ok=rev_ok, k21=k21, d21=d21,
        kdj_low_cross=kdj_low_cross, dif=dif, dea=dea, macd_low_cross=macd_low_cross,
        h250=h250, r20=r20, vr=vr, stall=stall, fade=fade, rc1=rc1,
    )


PRICE_ONLY_FORBIDDEN_ATTRS = (
    "float_shares", "holders", "f239", "f264", "has_holder", "is_st_current",
    "name", "fin_report_date",
)


class _PriceOnlyView:
    """Strict view that exposes only price/volume/liquidity arrays.

    R5 pollution cleanup / P2-3: the XG4 pure price-volume comparison (and
    the other price-only sensitivity bounds) must have zero fundamental-field
    dependency.  Any accidental read of a fundamental field raises at runtime.
    """
    __slots__ = ("symbol", "dates", "open_adj", "high_adj", "low_adj",
                 "close_adj", "close_raw", "volume", "amount", "board",
                 "is_active")

    def __init__(self, sd):
        self.symbol = sd.symbol
        self.dates = sd.dates
        self.open_adj = sd.open_adj
        self.high_adj = sd.high_adj
        self.low_adj = sd.low_adj
        self.close_adj = sd.close_adj
        self.close_raw = sd.close_raw
        self.volume = sd.volume
        self.amount = sd.amount
        self.board = sd.board
        self.is_active = sd.is_active


def _price_only_arrays(pv, ind):
    """Price/volume-only conditions; never reads any fundamental field."""
    C, O, H, L, V = pv.close_adj, pv.open_adj, pv.high_adj, pv.low_adj, pv.volume
    liq30 = (pv.amount >= 3e7) & (V > 0)
    liq50 = (pv.amount >= 5e7) & (V > 0)
    c_lt_m60 = C < ind["m60"]
    c_ge3 = pv.close_raw >= 300
    # XG2 price/volume core (all conditions are price/volume only)
    xg2_core = ((C < ind["m60"]) & (ind["bavg"] <= -18.0) & (~ind["recent"])
                & (ind["rsi14"] < 32.0) & (V > ind["mv5"] * 0.8) & c_ge3
                & ind["filt_sb"] & ind["no_crs"])
    xg4_price_core = (ind["no_crs"] & c_ge3 & (ind["bavg"] <= -15.0) & ind["rev_ok"]
                      & (ind["s_halve"] | ind["s_drop2"] | ind["s_gapup"]))
    price_xg1 = liq30 & ind["no_crs"] & c_lt_m60 & ind["s_b3"]
    price_xg2 = liq50 & xg2_core
    price_xg4 = liq50 & xg4_price_core
    active = bool(pv.is_active)
    return dict(
        XG1_price_only_all=price_xg1,
        XG1_price_only_active=price_xg1 & active,
        XG2_price_only_all=price_xg2,
        XG2_price_only_active=price_xg2 & active,
        XG4_price_only_all=price_xg4,
        XG4_price_only_active=price_xg4 & active,
    )


def strategy_arrays(sd, ind):
    """Return dict variant_name -> boolean signal array (same length as sd).

    R5 pollution cleanup: current-name ST/退 is NEVER used to filter historical
    samples anywhere (the R3 ``*_optimistic_nonst_ref`` reference variants are
    removed).  Baselines are wide bounds with historical ST status ``unknown``.
    Price-only delisted sensitivity bounds read no fundamental fields at all
    (enforced by ``_PriceOnlyView``).
    """
    C, O, H, L, V = sd.close_adj, sd.open_adj, sd.high_adj, sd.low_adj, sd.volume
    raw_close_yuan = sd.close_raw.astype(float) / 100.0
    cap_yi = sd.float_shares * raw_close_yuan / 1e8
    not_bj = sd.board != "BSE"
    liq30 = (sd.amount >= 3e7) & (V > 0)
    liq50 = (sd.amount >= 5e7) & (V > 0)
    cap500 = (cap_yi >= 15.0) & (cap_yi <= 500.0)
    cap300 = (cap_yi > 0.0) & (cap_yi <= 300.0)
    gd15 = np.where(sd.has_holder, sd.holders <= 150000, True)
    gd10 = sd.has_holder & (sd.holders > 0) & (sd.holders <= 100000)
    c_ge3 = sd.close_raw >= 300
    c_lt_m60 = C < ind["m60"]
    top_ok = np.where((sd.f264 > 0) & (sd.f239 > 0),
                      sd.f264 * 100.0 <= sd.f239 * 55.0, True)

    # Main baselines: no current-ST backfill (wide bound).
    xg1_legacy = not_bj & cap500 & gd15 & liq30 & ind["no_crs"] & c_lt_m60 & ind["s_b3"]
    xg1_main = sd.is_main & cap300 & gd10 & liq30 & ind["no_crs"] & c_lt_m60 & ind["s_b3"]
    xg1_no_no_crs = not_bj & cap500 & gd15 & liq30 & c_lt_m60 & ind["s_b3"]
    xg1_no_c_lt_m60 = not_bj & cap500 & gd15 & liq30 & ind["no_crs"] & ind["s_b3"]

    xg2_core = ((C < ind["m60"]) & (ind["bavg"] <= -18.0) & (~ind["recent"])
                & (ind["rsi14"] < 32.0) & (V > ind["mv5"] * 0.8) & c_ge3
                & ind["filt_sb"] & ind["no_crs"])
    xg2_legacy = not_bj & cap500 & gd15 & liq50 & xg2_core
    xg2_main = sd.is_main & cap300 & gd10 & liq50 & xg2_core
    wave_prio = ind["m30"] >= shift_nan(ind["m30"], 5)
    xg2_wave_prio = xg2_legacy & wave_prio
    xg2_weak_rebound = xg2_legacy & (~wave_prio)
    xg2_kdj_filter = xg2_legacy & ind["kdj_low_cross"]
    xg2_macd_filter = xg2_legacy & ind["macd_low_cross"]
    xg2_kdj_macd_resonance = xg2_legacy & ind["kdj_low_cross"] & ind["macd_low_cross"]

    xg4_price_core = (ind["no_crs"] & c_ge3 & (ind["bavg"] <= -15.0) & ind["rev_ok"]
                      & (ind["s_halve"] | ind["s_drop2"] | ind["s_gapup"]))
    xg4_core = xg4_price_core & top_ok
    xg4_legacy = not_bj & cap500 & gd15 & liq50 & xg4_core
    xg4_main = sd.is_main & cap300 & gd10 & liq50 & xg4_core
    xg4_halve = xg4_legacy & ind["s_halve"]
    xg4_drop2 = xg4_legacy & ind["s_drop2"]
    xg4_gapup = xg4_legacy & ind["s_gapup"]

    # R5/P2-3: pure price/volume sensitivity is computed from a strict
    # price-only view (no fundamental attributes exist on the view).
    price_only = _price_only_arrays(_PriceOnlyView(sd), ind)

    bypf_basic = (sd.is_main & (np.arange(len(C)) >= 259) & (V > 0) & (sd.close_raw >= 300)
                  & (cap_yi > 0) & (cap_yi <= 300) & sd.has_holder & (sd.holders <= 120000)
                  & (ind["avg20_amt"] >= 5e7) & (ind["r20"] <= 0.20)
                  & (ind["rsi14"] <= 75.0))
    bypf_gate = bypf_basic & (~(ind["stall"] | ind["fade"])) & (ind["h250"] <= -0.25)

    return dict(
        XG1_legacy=xg1_legacy, XG1_main=xg1_main,
        XG1_no_no_crs=xg1_no_no_crs, XG1_no_c_lt_m60=xg1_no_c_lt_m60,
        XG2_legacy=xg2_legacy, XG2_main=xg2_main,
        XG2_wave_prio=xg2_wave_prio, XG2_weak_rebound=xg2_weak_rebound,
        XG2_kdj_filter=xg2_kdj_filter, XG2_macd_filter=xg2_macd_filter,
        XG2_kdj_macd_resonance=xg2_kdj_macd_resonance,
        XG4_legacy=xg4_legacy, XG4_main=xg4_main,
        XG4_S_HALVE=xg4_halve, XG4_S_DROP2=xg4_drop2, XG4_S_GAPUP=xg4_gapup,
        **price_only,
        BYPF_gate=bypf_gate, BYPF_basic=bypf_basic,
    )


VARIANT_META = {
    "XG1_legacy": ("XG1", "legacy", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG1_main": ("XG1", "mainboard", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG1_no_no_crs": ("XG1", "legacy", "ablation_no_NO_CRS", "single_variable"),
    "XG1_no_c_lt_m60": ("XG1", "legacy", "ablation_no_C_lt_MA60", "single_variable"),
    "XG1_legacy_resonance_ge5": ("XG1", "legacy", "ablation_resonance_ge5", "same_day_mainboard_count"),
    "XG1_legacy_resonance_ge10": ("XG1", "legacy", "ablation_resonance_ge10", "same_day_mainboard_count"),
    "XG1_legacy_isolated_lt5": ("XG1", "legacy", "ablation_isolated_lt5", "same_day_mainboard_count"),
    "XG2_legacy": ("XG2", "legacy", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG2_main": ("XG2", "mainboard", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG2_wave_prio": ("XG2", "legacy", "ablation_WAVE_PRIO", "MA30_5d_slope_up"),
    "XG2_weak_rebound": ("XG2", "legacy", "ablation_weak_rebound", "MA30_5d_slope_down"),
    "XG2_kdj_filter": ("XG2", "legacy", "ablation_KDJ21_low_cross", "single_variable_filter"),
    "XG2_macd_filter": ("XG2", "legacy", "ablation_MACD_underwater_cross", "single_variable_filter"),
    "XG2_kdj_macd_resonance": ("XG2", "legacy", "ablation_KDJ_MACD_resonance", "single_variable_filter"),
    "XG4_legacy": ("XG4", "legacy", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG4_main": ("XG4", "mainboard", "baseline", "frozen_formula_wide_bound_no_st_backfill"),
    "XG4_S_HALVE": ("XG4", "legacy", "ablation_S_HALVE", "sub_trigger"),
    "XG4_S_DROP2": ("XG4", "legacy", "ablation_S_DROP2", "sub_trigger"),
    "XG4_S_GAPUP": ("XG4", "legacy", "ablation_S_GAPUP", "sub_trigger"),
    "XG1_price_only_all": ("XG1", "price_only", "delisted_sensitivity_all", "price_only_delisted_sensitivity_all"),
    "XG1_price_only_active": ("XG1", "price_only", "delisted_sensitivity_active", "price_only_delisted_sensitivity_active"),
    "XG2_price_only_all": ("XG2", "price_only", "delisted_sensitivity_all", "price_only_delisted_sensitivity_all"),
    "XG2_price_only_active": ("XG2", "price_only", "delisted_sensitivity_active", "price_only_delisted_sensitivity_active"),
    "XG4_price_only_all": ("XG4", "price_only", "delisted_sensitivity_all", "price_only_delisted_sensitivity_all"),
    "XG4_price_only_active": ("XG4", "price_only", "delisted_sensitivity_active", "price_only_delisted_sensitivity_active"),
}


def extract_signal_records(sd, ind, start=20160101, end=20261225):
    arrays = strategy_arrays(sd, ind)
    mask_window = (sd.dates >= start) & (sd.dates <= end)
    records = []
    n = len(sd.dates)
    cap_ok = np.isfinite(sd.float_shares) & (sd.float_shares > 0)
    top_ok_arr = (sd.f239 > 0) & (sd.f264 > 0)
    for variant, (strategy, scope, variant_name, kind) in VARIANT_META.items():
        arr = arrays.get(variant)
        if arr is None:
            continue
        idx = np.flatnonzero(arr & mask_window)
        is_price_only = scope == "price_only"
        need_top = strategy == "XG4" and not is_price_only
        for i in idx:
            has_holder = bool(sd.has_holder[i])
            if is_price_only:
                stratum = "price_only_only"
            elif (not cap_ok[i]) or (not has_holder) or (need_top and not top_ok_arr[i]):
                stratum = "missing_unknown"
            else:
                stratum = "field_complete_verified"
            records.append(dict(
                strategy=strategy, scope=scope, variant=variant_name, variant_key=variant,
                kind=kind, signal_date=int(sd.dates[i]), symbol=sd.symbol,
                is_active=bool(sd.is_active), is_st_current=bool(sd.is_st_current),
                has_holder=has_holder, has_cap=bool(cap_ok[i]),
                has_f239_f264=bool(top_ok_arr[i]), field_stratum=stratum,
                board=sd.board,
            ))
    return records, arrays


def filter_funnel_masks(sd, arrays):
    """Cumulative filter masks for the R6 delisted-filter funnel.

    The universe is each strategy's price/volume core (``*_price_only_all``).
    Stages follow the pre-registered legacy/main definitions in order:
    board -> cap_yi -> f242 holders -> f239/f264 top_ok.  XG1/XG2 do not use
    top_ok; their final stage is marked ``top_ok_applied=False``.
    """
    raw_close_yuan = sd.close_raw.astype(float) / 100.0
    cap_yi = sd.float_shares * raw_close_yuan / 1e8
    not_bj = sd.board != "BSE"
    cap500 = (cap_yi >= 15.0) & (cap_yi <= 500.0)
    cap300 = (cap_yi > 0.0) & (cap_yi <= 300.0)
    gd15 = np.where(sd.has_holder, sd.holders <= 150000, True)
    gd10 = sd.has_holder & (sd.holders > 0) & (sd.holders <= 100000)
    top_ok = np.where((sd.f264 > 0) & (sd.f239 > 0),
                      sd.f264 * 100.0 <= sd.f239 * 55.0, True)
    out = {}
    for strategy in ("XG1", "XG2", "XG4"):
        core = np.asarray(arrays.get(f"{strategy}_price_only_all"), dtype=bool)
        for scope in ("legacy", "mainboard"):
            board = not_bj if scope == "legacy" else np.asarray(sd.is_main, dtype=bool)
            cap = cap500 if scope == "legacy" else cap300
            holder = gd15 if scope == "legacy" else gd10
            m0 = core
            m1 = m0 & board
            m2 = m1 & cap
            m3 = m2 & holder
            use_top = strategy == "XG4"
            m4 = (m3 & top_ok) if use_top else m3
            out[(strategy, scope)] = dict(
                stages=[("price_core", m0), ("board", m1), ("cap_yi", m2),
                        ("f242_holders", m3), ("f239_f264_top_ok", m4)],
                top_ok_applied=use_top,
            )
    return out
