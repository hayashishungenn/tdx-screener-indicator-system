"""Statistical aggregation, bootstrap confidence intervals and benchmark metrics (R6).

R6 statistical changes:
* Patton-Politis-White (2009) automatic block-length estimation implemented
  in pure NumPy (no third-party dependency); the default stationary bootstrap
  block length is ``max(ppw_stationary, holding_days)`` with explicit
  ``L=5`` / ``L=20`` sensitivity provided by the runner;
* bootstrap CIs now include annualised compound return (CAGR), annualised
  Sharpe and mean daily return, alongside the long-horizon cumulative return;
* conditional-regime holding-day statistics never concatenate non-contiguous
  exposure days into a continuous stationary bootstrap: the full-window
  annualised Sharpe (including cash days) is reported and holding segments
  are resampled with an IID holding-segment bootstrap;
* pure-NumPy Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014) and
  Holm-Bonferroni multiple-testing helpers;
* aligned regime benchmark supports T-1 close state -> T open entry/exit
  (first-day close/open, exit-day open/prev-close) when ``index_bars`` is
  supplied, keeping the previous close-to-close path as a comparison column.
"""
import math
from statistics import NormalDist

import numpy as np
import pandas as pd

COMPLETED_STATUSES = ("到期", "顺延", "止盈", "退市强平")
_NORM = NormalDist()


def max_drawdown_pct(values):
    arr = np.asarray(values, dtype=float)
    if len(arr) == 0:
        return None
    peak = np.maximum.accumulate(arr)
    dd = arr / peak - 1.0
    return float(np.nanmin(dd) * 100.0)


def annualized_sharpe(returns, risk_free=0.0, annualization=252):
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 2:
        return None
    excess = r - float(risk_free) / float(annualization)
    sd = float(np.std(excess, ddof=1))
    if sd <= 0 or not np.isfinite(sd):
        return None
    return float(np.mean(excess) / sd * math.sqrt(float(annualization)))


def cagr_pct(total_multiple, n_periods, annualization=252):
    """Annualised compound return in percent from a total return multiple."""
    if total_multiple is None or not np.isfinite(total_multiple) or total_multiple <= 0:
        return None
    if n_periods <= 0:
        return None
    return float((float(total_multiple) ** (float(annualization) / float(n_periods)) - 1.0) * 100.0)


def optimal_block_length(returns):
    """Patton, Politis & White (2009) automatic block-length estimator.

    Pure NumPy implementation of the flat-top lag-window algorithm described
    in Politis & White (2004) and its correction (Patton, Politis & White,
    2009).  Returns the estimated optimal mean block length for the
    stationary bootstrap and the circular block bootstrap, clamped to
    ``ceil(min(3*sqrt(n), n/3))``.  Deterministic and scale invariant.
    """
    arr = np.asarray(returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = int(len(arr))
    out = dict(n=n, stationary=1.0, circular=1.0, b_max=1, m_max=0,
               m_selected=0, significance_cv=None, insufficient_sample=True)
    if n < 11:
        return out
    eps = arr - float(np.mean(arr))
    scale = float(np.max(np.abs(arr)))
    if not np.isfinite(scale) or scale <= 0:
        return out
    eps = eps / scale  # scale invariance; keeps fourth powers in range
    acv0 = float(np.dot(eps, eps) / n)
    if acv0 <= 0 or not np.isfinite(acv0):
        return out
    b_max = int(math.ceil(min(3.0 * math.sqrt(n), n / 3.0)))
    kn = max(5, int(math.log10(n)))
    m_max = int(math.ceil(math.sqrt(n))) + kn
    m_max = max(kn, min(m_max, n - 2))
    cv = 2.0 * math.sqrt(math.log10(n) / n)
    acv = np.zeros(m_max + 1, dtype=float)
    abs_acorr = np.zeros(m_max + 1, dtype=float)
    for lag in range(m_max + 1):
        if lag == 0:
            cross = float(np.dot(eps, eps))
            left = right = cross
        else:
            cross = float(np.dot(eps[lag:], eps[: n - lag]))
            a = eps[lag:]
            b = eps[: n - lag]
            left = float(np.dot(a, a))
            right = float(np.dot(b, b))
        acv[lag] = cross / n
        denom = math.sqrt(left * right) if left > 0 and right > 0 else 0.0
        abs_acorr[lag] = abs(cross) / denom if denom > 0 else 0.0
    opt_m = None
    for i in range(kn, m_max + 1):
        if bool(np.all(abs_acorr[i - kn:i] < cv)):
            opt_m = i - kn
            break
    if opt_m is not None:
        m = 2 * max(int(opt_m), 1)
    else:
        m = m_max
    m = max(1, min(int(m), m_max))
    g = 0.0
    lr_acv = float(acv[0])
    for lag in range(1, m + 1):
        frac = float(lag) / float(m)
        lam = 1.0 if frac <= 0.5 else 2.0 * (1.0 - frac)
        g += 2.0 * lam * lag * acv[lag]
        lr_acv += 2.0 * lam * acv[lag]
    d_sb = 2.0 * lr_acv * lr_acv
    d_cb = (4.0 / 3.0) * lr_acv * lr_acv

    def _block_len(d):
        if d <= 0 or g == 0.0:
            return 1.0
        return float(((2.0 * g * g) / d) ** (1.0 / 3.0) * (n ** (1.0 / 3.0)))

    b_sb = max(1.0, min(_block_len(d_sb), float(b_max)))
    b_cb = max(1.0, min(_block_len(d_cb), float(b_max)))
    out.update(dict(stationary=b_sb, circular=b_cb, b_max=b_max,
                    m_max=m_max, m_selected=m, significance_cv=float(cv),
                    insufficient_sample=False))
    return out


def _ci_summary(means, sharpes, cums, cagrs=None):
    def ci(x):
        x = x[np.isfinite(x)]
        if len(x) == 0:
            return [None, None]
        return [float(np.quantile(x, 0.025)), float(np.quantile(x, 0.975))]
    out = dict(mean_daily_pct_ci=ci(means), sharpe_ci=ci(sharpes),
               cumulative_pct_ci=ci(cums))
    if cagrs is not None:
        out["cagr_pct_ci"] = ci(cagrs)
    return out


def _cagr_from_sample(sample, annualization):
    n = sample.shape[1]
    prod = np.prod(1.0 + sample, axis=1)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        cagr = np.where(prod > 0,
                        (np.power(prod, float(annualization) / float(n)) - 1.0) * 100.0,
                        -100.0)
    return prod, cagr


def stationary_bootstrap_ci(returns, mean_block_length=5, resamples=1000,
                            seed=20261227, risk_free=0.0, annualization=252,
                            chunk=100):
    """Politis-Romano stationary bootstrap (geometric blocks, circular wrap)."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 3:
        return dict(n=int(len(r)), mean_daily_pct_ci=[None, None],
                    sharpe_ci=[None, None], cumulative_pct_ci=[None, None],
                    cagr_pct_ci=[None, None],
                    method="stationary_bootstrap", resamples=int(resamples),
                    mean_block_length=int(mean_block_length), seed=int(seed))
    n = len(r)
    L = max(1, min(int(mean_block_length), n))
    p = 1.0 / float(L)
    rng = np.random.default_rng(int(seed))
    means = np.empty(resamples, dtype=float)
    sharpes = np.empty(resamples, dtype=float)
    cums = np.empty(resamples, dtype=float)
    cagrs = np.empty(resamples, dtype=float)
    rf_daily = float(risk_free) / float(annualization)
    pos = np.arange(n)
    done = 0
    while done < resamples:
        m = min(int(chunk), resamples - done)
        new_block = rng.random((m, n)) < p
        new_block[:, 0] = True
        starts = rng.integers(0, n, size=(m, n))
        last_new = np.maximum.accumulate(
            np.where(new_block, pos[None, :], -1), axis=1)
        start_vals = np.take_along_axis(starts, last_new, axis=1)
        offsets = pos[None, :] - last_new
        idx = (start_vals + offsets) % n
        sample = r[idx]
        means[done:done + m] = np.mean(sample, axis=1) * 100.0
        sd = np.std(sample, axis=1, ddof=1)
        excess = np.mean(sample, axis=1) - rf_daily
        with np.errstate(divide="ignore", invalid="ignore"):
            sharpes[done:done + m] = np.where(
                sd > 0, excess / sd * math.sqrt(float(annualization)), np.nan)
        prod, cagr = _cagr_from_sample(sample, annualization)
        cums[done:done + m] = (prod - 1.0) * 100.0
        cagrs[done:done + m] = cagr
        done += m
    out = _ci_summary(means, sharpes, cums, cagrs)
    out.update(dict(n=n, method="stationary_bootstrap",
                    resamples=int(resamples), mean_block_length=L, seed=int(seed)))
    return out


def iid_bootstrap_ci(returns, resamples=1000, seed=20261227, risk_free=0.0,
                     annualization=252, chunk=500):
    """IID bootstrap over discrete signal-day observations (non-contiguous)."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 3:
        return dict(n=int(len(r)), mean_daily_pct_ci=[None, None],
                    sharpe_ci=[None, None], cumulative_pct_ci=[None, None],
                    cagr_pct_ci=[None, None],
                    method="iid_signal_day", resamples=int(resamples), seed=int(seed))
    n = len(r)
    rng = np.random.default_rng(int(seed))
    means = np.empty(resamples, dtype=float)
    sharpes = np.empty(resamples, dtype=float)
    cums = np.empty(resamples, dtype=float)
    cagrs = np.empty(resamples, dtype=float)
    rf_daily = float(risk_free) / float(annualization)
    done = 0
    while done < resamples:
        m = min(int(chunk), resamples - done)
        idx = rng.integers(0, n, size=(m, n))
        sample = r[idx]
        means[done:done + m] = np.mean(sample, axis=1) * 100.0
        sd = np.std(sample, axis=1, ddof=1)
        excess = np.mean(sample, axis=1) - rf_daily
        with np.errstate(divide="ignore", invalid="ignore"):
            sharpes[done:done + m] = np.where(
                sd > 0, excess / sd * math.sqrt(float(annualization)), np.nan)
        prod, cagr = _cagr_from_sample(sample, annualization)
        cums[done:done + m] = (prod - 1.0) * 100.0
        cagrs[done:done + m] = cagr
        done += m
    out = _ci_summary(means, sharpes, cums, cagrs)
    out.update(dict(n=n, method="iid_signal_day", resamples=int(resamples),
                    mean_block_length=None, seed=int(seed)))
    return out


def block_bootstrap_ci(returns, block_length=5, resamples=1000, seed=20261227,
                       risk_free=0.0, annualization=252, method="stationary"):
    """Backward-compatible entry point; R3+ defaults to stationary bootstrap."""
    if method == "iid":
        return iid_bootstrap_ci(returns, resamples=resamples, seed=seed,
                                risk_free=risk_free, annualization=annualization)
    return stationary_bootstrap_ci(returns, mean_block_length=block_length,
                                   resamples=resamples, seed=seed,
                                   risk_free=risk_free, annualization=annualization)


def segment_iid_bootstrap_ci(segments, resamples=1000, seed=20261227,
                             annualization=252, chunk=100):
    """IID bootstrap over contiguous holding segments.

    ``segments`` is a list of 1-D daily-return arrays, one per contiguous
    exposure window (``open_positions > 0``), never concatenated across cash
    gaps for a stationary block bootstrap.  Each resample draws as many
    segments as observed, with replacement, concatenates them and reports the
    mean daily return and cumulative return of the resampled exposure.
    """
    segs = [np.asarray(s, dtype=float) for s in segments if len(np.asarray(s))]
    segs = [s[np.isfinite(s)] for s in segs]
    segs = [s for s in segs if len(s)]
    nseg = len(segs)
    empty = dict(n=int(sum(len(s) for s in segs)), segments=nseg,
                 mean_daily_pct_ci=[None, None], cumulative_pct_ci=[None, None],
                 method="iid_holding_segment", resamples=int(resamples),
                 seed=int(seed), annualization=None)
    if nseg < 1:
        return empty
    rng = np.random.default_rng(int(seed))
    means = np.empty(resamples, dtype=float)
    cums = np.empty(resamples, dtype=float)
    for b in range(resamples):
        pick = rng.integers(0, nseg, size=nseg)
        draw = np.concatenate([segs[int(i)] for i in pick])
        means[b] = float(np.mean(draw) * 100.0)
        prod = float(np.prod(1.0 + draw))
        cums[b] = (prod - 1.0) * 100.0
    out = _ci_summary(means, np.array([]), cums)
    out.update(dict(n=int(sum(len(s) for s in segs)), segments=nseg,
                    method="iid_holding_segment", resamples=int(resamples),
                    seed=int(seed), annualization=None))
    return out


def benchmark_window(index_close, cal_window):
    """Benchmark daily returns and NAV normalized to 1 on first window session."""
    vals = [index_close.get(int(d)) for d in cal_window]
    first = next((v for v in vals if v is not None and v > 0), None)
    if first is None:
        return dict(daily_returns={}, nav={}, total_return_pct=None, maxdd_pct=None,
                    rule="full_window_csi300")
    nav = {}
    daily = {}
    prev = first
    for d, v in zip(cal_window, vals):
        if v is None or v <= 0:
            v = prev
        nav[int(d)] = float(v / first)
        if prev > 0:
            daily[int(d)] = float(v / prev - 1.0)
        prev = v
    arr = np.array(list(nav.values()), dtype=float)
    return dict(daily_returns=daily, nav=nav,
                total_return_pct=float((arr[-1] - 1.0) * 100.0),
                maxdd_pct=max_drawdown_pct(arr), rule="full_window_csi300")


def _close_to_close_regime(bench, regime_by_date, regime, cal_window, cost):
    days = [int(d) for d in cal_window]
    base_daily = bench.get("gross_daily_returns", bench.get("daily_returns", {}))
    from .portfolio import _cost_params
    gross_daily = {}
    net_daily = {}
    gross_nav = {}
    net_nav = {}
    cur_gross = cur_net = 1.0
    in_market = False
    holding_days = entries = exits = 0
    for i, d in enumerate(days):
        r_gross = 0.0
        r_net = 0.0
        if i > 0:
            prev_day = days[i - 1]
            desired = regime_by_date.get(prev_day) == regime
            if desired:
                r_gross = float(base_daily.get(d, 0.0))
                holding_days += 1
                if not in_market:
                    if cost is not None:
                        buy_fee, _, slip = _cost_params(cost, d)
                        r_net = (1.0 + r_gross) * (1.0 - buy_fee) * (1.0 - slip) - 1.0
                    else:
                        r_net = r_gross
                    in_market = True
                    entries += 1
                else:
                    r_net = r_gross
            elif in_market:
                if cost is not None:
                    _, sell_fee, slip = _cost_params(cost, d)
                    r_net = (1.0 - sell_fee) * (1.0 - slip) - 1.0
                in_market = False
                exits += 1
        if i == len(days) - 1 and in_market:
            if cost is not None:
                _, sell_fee, slip = _cost_params(cost, d)
                r_net = (1.0 + r_net) * (1.0 - sell_fee) * (1.0 - slip) - 1.0
            in_market = False
            exits += 1
        gross_daily[d] = float(r_gross)
        net_daily[d] = float(r_net)
        cur_gross *= (1.0 + r_gross)
        cur_net *= (1.0 + r_net)
        gross_nav[d] = cur_gross
        net_nav[d] = cur_net
    return gross_daily, net_daily, gross_nav, net_nav, holding_days, entries, exits


def _open_aligned_regime(index_bars, bench, regime_by_date, regime, cal_window, cost):
    """T-1 close state -> T open entry/exit aligned benchmark.

    Entry day gross return is ``close[d]/open[d] - 1``; a regime-flip exit
    day gross return is ``open[d]/close[d-1] - 1``; subsequent held days use
    ``close[d]/close[d-1] - 1``.  Costs/slippage are charged on the entry
    and exit legs.  Window-end liquidation occurs at the final close.
    """
    days = [int(d) for d in cal_window]
    base_daily = bench.get("gross_daily_returns", bench.get("daily_returns", {}))
    from .portfolio import _cost_params
    gross_daily = {}
    net_daily = {}
    gross_nav = {}
    net_nav = {}
    cur_gross = cur_net = 1.0
    in_market = False
    holding_days = entries = exits = 0
    last_close = None
    for i, d in enumerate(days):
        r_gross = 0.0
        r_net = 0.0
        bar = index_bars.get(d) or {}
        close_px = bar.get("close")
        open_px = bar.get("open")
        if i > 0:
            prev_day = days[i - 1]
            prev_bar = index_bars.get(prev_day) or {}
            prev_close = prev_bar.get("close", last_close)
            desired = regime_by_date.get(prev_day) == regime
            if desired:
                holding_days += 1
                if not in_market:
                    if open_px and close_px and open_px > 0:
                        r_gross = float(close_px) / float(open_px) - 1.0
                    else:
                        r_gross = float(base_daily.get(d, 0.0))
                    if cost is not None:
                        buy_fee, _, slip = _cost_params(cost, d)
                        r_net = (1.0 + r_gross) * (1.0 - buy_fee) * (1.0 - slip) - 1.0
                    else:
                        r_net = r_gross
                    in_market = True
                    entries += 1
                else:
                    if close_px and prev_close and prev_close > 0:
                        r_gross = float(close_px) / float(prev_close) - 1.0
                    else:
                        r_gross = float(base_daily.get(d, 0.0))
                    r_net = r_gross
            elif in_market:
                if open_px and prev_close and prev_close > 0:
                    r_gross = float(open_px) / float(prev_close) - 1.0
                else:
                    r_gross = 0.0
                if cost is not None:
                    _, sell_fee, slip = _cost_params(cost, d)
                    r_net = (1.0 + r_gross) * (1.0 - sell_fee) * (1.0 - slip) - 1.0
                else:
                    r_net = r_gross
                in_market = False
                exits += 1
        if i == len(days) - 1 and in_market:
            if cost is not None:
                _, sell_fee, slip = _cost_params(cost, d)
                r_net = (1.0 + r_net) * (1.0 - sell_fee) * (1.0 - slip) - 1.0
            in_market = False
            exits += 1
        gross_daily[d] = float(r_gross)
        net_daily[d] = float(r_net)
        cur_gross *= (1.0 + r_gross)
        cur_net *= (1.0 + r_net)
        gross_nav[d] = cur_gross
        net_nav[d] = cur_net
        if close_px:
            last_close = float(close_px)
    return gross_daily, net_daily, gross_nav, net_nav, holding_days, entries, exits


def aligned_regime_benchmark(bench, regime_by_date, regime, cal_window, cost=None,
                             index_bars=None):
    """Causal T-1 regime benchmark with switch-leg costs and gross comparison.

    With ``index_bars`` (open/close per date) the primary alignment is
    T-1 close state -> T open entry/exit, matching the T+1 open execution of
    the strategy; the former close-to-close path is retained as comparison
    fields (``prev_close_to_close_*``).  Without ``index_bars`` the legacy
    close-to-close T-1 rule is returned for backward compatibility.
    """
    days = [int(d) for d in cal_window]
    empty = dict(daily_returns={}, nav={}, total_return_pct=None, maxdd_pct=None,
                 gross_daily_returns={}, gross_nav={}, gross_total_return_pct=None,
                 gross_maxdd_pct=None, holding_days=0, entries=0, exits=0,
                 cost_applied=False, rule="causal_t_minus_1_regime_close_else_cash")
    if not days:
        return empty
    # previous close-to-close comparison (always available)
    p_gd, p_nd, p_gn, p_nn, p_hold, p_ent, p_exit = _close_to_close_regime(
        bench, regime_by_date, regime, days, cost)
    p_arr = np.array([(p_nn if cost is not None else p_gn)[d] for d in days], dtype=float)
    p_garr = np.array([p_gn[d] for d in days], dtype=float)
    prev_cc = dict(
        prev_close_to_close_daily_returns=(p_nd if cost is not None else p_gd),
        prev_close_to_close_nav=(p_nn if cost is not None else p_gn),
        prev_close_to_close_total_return_pct=float((p_arr[-1] - 1.0) * 100.0),
        prev_close_to_close_gross_total_return_pct=float((p_garr[-1] - 1.0) * 100.0),
        prev_close_to_close_maxdd_pct=max_drawdown_pct(p_arr),
        prev_close_to_close_gross_maxdd_pct=max_drawdown_pct(p_garr),
        prev_close_to_close_holding_days=int(p_hold),
        prev_close_to_close_entries=int(p_ent),
        prev_close_to_close_exits=int(p_exit),
    )
    use_open = bool(index_bars)
    if use_open:
        gd, nd, gn, nn, hold, ent, ex = _open_aligned_regime(
            index_bars, bench, regime_by_date, regime, days, cost)
        mode = "t_minus_1_close_state_to_t_open_execution"
        rule = ("causal_t_minus_1_regime_open_aligned_switch_cost"
                if cost is not None else "causal_t_minus_1_regime_open_aligned_gross")
    else:
        gd, nd, gn, nn, hold, ent, ex = p_gd, p_nd, p_gn, p_nn, p_hold, p_ent, p_exit
        mode = "t_minus_1_close_to_close"
        rule = ("causal_t_minus_1_regime_close_else_cash_switch_cost"
                if cost is not None else "causal_t_minus_1_regime_close_else_cash_gross")
    gross_arr = np.array([gn[d] for d in days], dtype=float)
    net_arr = np.array([nn[d] for d in days], dtype=float)
    primary_daily = nd if cost is not None else gd
    primary_nav = nn if cost is not None else gn
    primary_arr = net_arr if cost is not None else gross_arr
    return dict(
        daily_returns=primary_daily,
        nav=primary_nav,
        total_return_pct=float((primary_arr[-1] - 1.0) * 100.0),
        maxdd_pct=max_drawdown_pct(primary_arr),
        gross_daily_returns=gd,
        gross_nav=gn,
        gross_total_return_pct=float((gross_arr[-1] - 1.0) * 100.0),
        gross_maxdd_pct=max_drawdown_pct(gross_arr),
        holding_days=int(hold),
        entries=int(ent),
        exits=int(ex),
        cost_applied=bool(cost is not None),
        alignment_mode=mode,
        rule=rule,
        **prev_cc,
    )


def regime_map(index_close, calendar, start, end, window=200):
    """CSI300 strong/weak regime: close >= MA200 (history up to each date)."""
    dates = [int(d) for d in calendar if int(d) <= int(end)]
    closes = np.array([index_close.get(d, np.nan) for d in dates], dtype=float)
    s = pd.Series(closes).ffill()
    ma = s.rolling(window, min_periods=window).mean().to_numpy()
    out = {}
    for d, c, m in zip(dates, s.to_numpy(), ma):
        if not np.isfinite(c) or not np.isfinite(m):
            out[d] = "unknown"
        else:
            out[d] = "strong" if c >= m else "weak"
    return out


def _trade_net(t):
    if t.get("status") in COMPLETED_STATUSES and t.get("net_return_pct") is not None:
        return float(t["net_return_pct"])
    if t.get("status") == "待退出" and t.get("pending_mtm_pct") is not None:
        return float(t["pending_mtm_pct"])
    return 0.0


def batch_series(trades):
    """Per-signal-date equal-weight net returns (cash 0 for unfilled)."""
    groups = {}
    for t in trades:
        groups.setdefault(int(t["signal_date"]), []).append(t)
    rows = []
    for day, items in sorted(groups.items()):
        nets = [_trade_net(t) for t in items]
        completed = [float(t["net_return_pct"]) for t in items
                     if t.get("status") in COMPLETED_STATUSES and t.get("net_return_pct") is not None]
        rows.append(dict(
            signal_date=day, signals=len(items), completed=len(completed),
            batch_all_net_pct=float(np.mean(nets)) if nets else None,
            batch_tradable_net_pct=float(np.mean(completed)) if completed else None,
        ))
    return rows


def pnl_attribution(nav_rows, regime=None, regime_by_date=None,
                    initial_capital=1.0):
    """Exact daily-P&L attribution by causal T-1 regime."""
    dates = [int(r["date"]) for r in nav_rows]
    navs = [float(r["nav"]) for r in nav_rows]
    buckets = dict(strong=0.0, weak=0.0, unknown=0.0, cross_state=0.0)
    prev_nav = float(initial_capital)
    prev_date = None
    total = 0.0
    for i, (d, n) in enumerate(zip(dates, navs)):
        pnl = (n - prev_nav) * 100.0
        total += pnl
        state = "unknown"
        if i > 0 and prev_date is not None and regime_by_date is not None:
            state = str(regime_by_date.get(prev_date, "unknown"))
            if state not in ("strong", "weak"):
                state = "unknown"
        if regime in ("strong", "weak") and state in ("strong", "weak") and state != regime:
            buckets["cross_state"] += pnl
        else:
            buckets[state] += pnl
        prev_nav = n
        prev_date = d
    total_calc = sum(buckets.values())
    return dict(
        pnl_attr_total_pct=round(total, 6),
        pnl_attr_strong_pct=round(buckets["strong"], 6),
        pnl_attr_weak_pct=round(buckets["weak"], 6),
        pnl_attr_unknown_pct=round(buckets["unknown"], 6),
        pnl_attr_cross_state_carryover_pct=round(buckets["cross_state"], 6),
        pnl_attr_sum_pct=round(total_calc, 6),
        pnl_attr_residual_pct=round(total_calc - total, 8),
        pnl_attr_rule=("causal T-1 regime per day; conditional-row opposite-state "
                       "P&L is independent cross_state_carryover; sum==total"),
    )


def _exposure_segments(hold_mask):
    """Split a boolean exposure mask into contiguous hold-return segments."""
    segs = []
    start = None
    for i, flag in enumerate(hold_mask):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            segs.append((start, i))
            start = None
    if start is not None:
        segs.append((start, len(hold_mask)))
    return segs


def aggregate_group(trades, nav_rows, bench, capacity, risk_free=0.0,
                    annualization=252, bootstrap_cfg=None, regime=None,
                    regime_by_date=None, enforce_insufficient=False,
                    holding_days=20):
    """Aggregate one strategy/scope/variant/window/cost/regime group."""
    bootstrap_cfg = bootstrap_cfg or {}
    signals = len(trades)
    signal_days = len({int(t["signal_date"]) for t in trades})
    filled = [t for t in trades if t.get("entry_date") is not None and t.get("status") != "未买入"]
    completed = [t for t in trades if t.get("status") in COMPLETED_STATUSES
                 and t.get("net_return_pct") is not None]
    pending = [t for t in trades if t.get("status") == "待退出"]
    unfilled = [t for t in trades if t.get("status") == "未买入"]
    reason_counts = {}
    for t in unfilled:
        reason_counts[t.get("reason", "unknown")] = reason_counts.get(t.get("reason", "unknown"), 0) + 1
    deferred = [t for t in trades if t.get("status") == "顺延"]
    nets = np.array([float(t["net_return_pct"]) for t in completed], dtype=float)
    gross = np.array([float(t["gross_return_pct"]) for t in completed
                      if t.get("gross_return_pct") is not None], dtype=float)
    drags = np.array([float(t["cost_drag_pct"]) for t in completed
                      if t.get("cost_drag_pct") is not None], dtype=float)
    batches = batch_series(trades)
    batch_all = np.array([b["batch_all_net_pct"] for b in batches if b["batch_all_net_pct"] is not None], dtype=float)
    batch_trad = np.array([b["batch_tradable_net_pct"] for b in batches if b["batch_tradable_net_pct"] is not None], dtype=float)
    if len(batch_all):
        bnav = np.cumprod(1.0 + batch_all / 100.0)
        batch_cum = float((bnav[-1] - 1.0) * 100.0)
        batch_dd = max_drawdown_pct(bnav)
    else:
        batch_cum = batch_dd = None

    dates = [int(r["date"]) for r in nav_rows]
    nav = np.array([float(r["nav"]) for r in nav_rows], dtype=float)
    resamples = int(bootstrap_cfg.get("resamples", 1000))
    requested_block = bootstrap_cfg.get("block_length", "ppw_optimal")
    seed = int(bootstrap_cfg.get("seed", 20261227))
    method = str(bootstrap_cfg.get("method", "stationary"))
    batch_method = str(bootstrap_cfg.get("batch_method", "iid_signal_day"))
    ppw = None
    if len(nav) >= 2:
        nav_ret = np.diff(nav) / nav[:-1]
        nav_total = float((nav[-1] / nav[0] - 1.0) * 100.0)
        nav_dd = max_drawdown_pct(nav)
        worst_day = float(np.min(nav_ret) * 100.0)
        sharpe = annualized_sharpe(nav_ret, risk_free, annualization)
        mean_nav_daily = float(np.mean(nav_ret) * 100.0)
        nav_cagr = cagr_pct(float(nav[-1] / nav[0]), len(nav_ret), annualization)
        ret_skew, ret_kurt = _moments(nav_ret)
        if isinstance(requested_block, (int, float)) and not isinstance(requested_block, bool):
            block_length = max(1, int(requested_block))
            block_rule = "explicit_block_length"
        else:
            ppw = optimal_block_length(nav_ret)
            block_length = max(int(math.ceil(ppw["stationary"])), int(holding_days))
            block_length = min(max(1, block_length), max(1, len(nav_ret)))
            block_rule = (f"max(ppw_stationary={ppw['stationary']:.3f}, "
                          f"holding_days={int(holding_days)})")
        boot = block_bootstrap_ci(nav_ret, block_length=block_length,
                                  resamples=resamples, seed=seed,
                                  risk_free=risk_free, annualization=annualization,
                                  method=method)
    else:
        nav_ret = np.array([], dtype=float)
        nav_total = nav_dd = worst_day = sharpe = mean_nav_daily = nav_cagr = None
        ret_skew = ret_kurt = None
        block_length = max(1, int(requested_block)) if isinstance(requested_block, (int, float)) else int(holding_days)
        block_rule = "insufficient_nav_days"
        boot = dict(n=0, mean_daily_pct_ci=[None, None], sharpe_ci=[None, None],
                    cumulative_pct_ci=[None, None], cagr_pct_ci=[None, None],
                    method=method, resamples=resamples,
                    mean_block_length=block_length, seed=seed)
    if len(batch_all) >= 3:
        if batch_method == "iid_signal_day":
            batch_boot = iid_bootstrap_ci(batch_all / 100.0, resamples=resamples,
                                          seed=seed, annualization=annualization)
        else:
            batch_boot = block_bootstrap_ci(batch_all / 100.0, block_length=block_length,
                                            resamples=resamples, seed=seed,
                                            annualization=annualization, method=method)
    else:
        batch_boot = dict(n=len(batch_all), mean_daily_pct_ci=[None, None],
                          sharpe_ci=[None, None], cumulative_pct_ci=[None, None],
                          cagr_pct_ci=[None, None], method=batch_method,
                          resamples=resamples, seed=seed)

    notional = sum(2.0 * float(t.get("slot_budget", 0.0) or 0.0) for t in completed)
    notional += sum(1.0 * float(t.get("slot_budget", 0.0) or 0.0) for t in pending)
    avg_nav = float(np.mean(nav)) if len(nav) else 1.0
    turnover_total = notional / avg_nav if avg_nav > 0 else None
    years = max(1.0 / float(annualization), len(nav) / float(annualization)) if len(nav) else None
    turnover_annual = turnover_total / years if turnover_total is not None and years else None

    bench_total = bench.get("total_return_pct")
    bench_gross_total = bench.get("gross_total_return_pct", bench_total)
    excess = nav_total - bench_total if (nav_total is not None and bench_total is not None) else None
    bench_daily = bench.get("daily_returns", {})
    bret = np.array([bench_daily.get(d, 0.0) for d in dates[1:]], dtype=float) if len(dates) >= 2 else np.array([])
    info_ratio = None
    if len(nav_ret) >= 2 and len(bret) == len(nav_ret):
        active = nav_ret - bret
        sd = float(np.std(active, ddof=1))
        if sd > 0:
            info_ratio = float(np.mean(active) / sd * math.sqrt(float(annualization)))
    low_sample = bool(signal_days < 20 or len(completed) < 30)

    delisted_done = [t for t in completed if t.get("is_active") is False]
    active_done = [t for t in completed if t.get("is_active") is not False]
    delisted_nets = np.array([float(t["net_return_pct"]) for t in delisted_done], dtype=float)
    active_nets = np.array([float(t["net_return_pct"]) for t in active_done], dtype=float)

    cond = dict(
        cond_regime_holding_days=None,
        cond_regime_exposure_ratio=None,
        cond_regime_exposure_segments=None,
        cond_regime_nav_mean_daily_pct=None,
        cond_regime_nav_cum_pct=None,
        cond_regime_nav_sharpe=None,
        cond_regime_full_window_sharpe=None,
        cond_regime_nav_maxdd_pct=None,
        cond_regime_benchmark_t1_gross_cum_pct=(
            round(float(bench_gross_total), 4) if bench_gross_total is not None else None),
        cond_regime_benchmark_t1_cost_cum_pct=(
            round(float(bench_total), 4) if bench_total is not None else None),
        cond_regime_benchmark_t1_holding_days=bench.get("holding_days"),
        cond_regime_benchmark_t1_prev_close_to_close_cum_pct=(
            round(float(bench.get("prev_close_to_close_total_return_pct")), 4)
            if bench.get("prev_close_to_close_total_return_pct") is not None else None),
        cond_regime_excess_vs_t1_bench_cost_cum_pct=None,
        cond_regime_bootstrap_cum_ci_low=None,
        cond_regime_bootstrap_cum_ci_high=None,
        cond_regime_bootstrap_mean_daily_ci_low=None,
        cond_regime_bootstrap_mean_daily_ci_high=None,
        cond_regime_bootstrap_method=None,
        regime_holding_day_rule=(
            "R6: full-window annualized Sharpe includes cash days (no sqrt(252) "
            "annualization on exposure-only days); exposure-day returns are "
            "grouped into contiguous holding segments and resampled with an IID "
            "holding-segment bootstrap (never concatenated across cash gaps); "
            "benchmark uses causal T-1 regime with open-aligned execution when "
            "index bars are available and keeps prev_close_to_close comparison"),
    )
    if regime in ("strong", "weak") and len(nav_ret):
        open_flags = np.array([int(r.get("open_positions", 0) or 0) > 0 for r in nav_rows],
                              dtype=bool)
        hold_mask = open_flags[1:] if len(open_flags) == len(nav_ret) + 1 else np.zeros(len(nav_ret), dtype=bool)
        hold_rets = nav_ret[hold_mask]
        if len(hold_rets):
            seg_bounds = _exposure_segments(hold_mask)
            segments = [nav_ret[a:b] for a, b in seg_bounds]
            pnav = np.cumprod(1.0 + hold_rets)
            cum = float((pnav[-1] - 1.0) * 100.0)
            sboot = segment_iid_bootstrap_ci(segments, resamples=resamples,
                                             seed=seed, annualization=annualization)
            full_sharpe = sharpe  # annualized over all window days incl. cash
            cond.update(dict(
                cond_regime_holding_days=int(len(hold_rets)),
                cond_regime_exposure_ratio=round(float(len(hold_rets)) / float(len(nav_ret)), 6),
                cond_regime_exposure_segments=int(len(segments)),
                cond_regime_nav_mean_daily_pct=round(float(np.mean(hold_rets) * 100.0), 6),
                cond_regime_nav_cum_pct=round(cum, 4),
                cond_regime_nav_sharpe=(round(full_sharpe, 4) if full_sharpe is not None else None),
                cond_regime_full_window_sharpe=(round(full_sharpe, 4) if full_sharpe is not None else None),
                cond_regime_nav_maxdd_pct=round(max_drawdown_pct(pnav), 4),
                cond_regime_excess_vs_t1_bench_cost_cum_pct=(
                    round(cum - float(bench_total), 4) if bench_total is not None else None),
                cond_regime_bootstrap_cum_ci_low=sboot["cumulative_pct_ci"][0],
                cond_regime_bootstrap_cum_ci_high=sboot["cumulative_pct_ci"][1],
                cond_regime_bootstrap_mean_daily_ci_low=sboot["mean_daily_pct_ci"][0],
                cond_regime_bootstrap_mean_daily_ci_high=sboot["mean_daily_pct_ci"][1],
                cond_regime_bootstrap_method=sboot["method"],
            ))
    pure = dict(
        pure_regime_days=cond["cond_regime_holding_days"],
        pure_regime_exposure_ratio=cond["cond_regime_exposure_ratio"],
        pure_regime_exposure_segments=cond["cond_regime_exposure_segments"],
        pure_regime_nav_mean_daily_pct=cond["cond_regime_nav_mean_daily_pct"],
        pure_regime_nav_cum_pct=cond["cond_regime_nav_cum_pct"],
        pure_regime_nav_sharpe=cond["cond_regime_nav_sharpe"],
        pure_regime_full_window_sharpe=cond["cond_regime_full_window_sharpe"],
        pure_regime_nav_maxdd_pct=cond["cond_regime_nav_maxdd_pct"],
        pure_regime_benchmark_cum_pct=cond["cond_regime_benchmark_t1_cost_cum_pct"],
        pure_regime_benchmark_t1_prev_close_to_close_cum_pct=cond["cond_regime_benchmark_t1_prev_close_to_close_cum_pct"],
        pure_regime_excess_cum_pct=cond["cond_regime_excess_vs_t1_bench_cost_cum_pct"],
        pure_regime_bootstrap_cum_ci_low=cond["cond_regime_bootstrap_cum_ci_low"],
        pure_regime_bootstrap_cum_ci_high=cond["cond_regime_bootstrap_cum_ci_high"],
    )

    def crosses(ci):
        lo, hi = ci
        if lo is None or hi is None:
            return None
        return bool(lo <= 0.0 <= hi)

    attribution = pnl_attribution(nav_rows, regime=regime,
                                  regime_by_date=regime_by_date)

    def _sum_field(items, key):
        vals = [float(t.get(key) or 0.0) for t in items if t.get(key) is not None]
        return round(sum(vals), 6) if vals else 0.0

    buy_comm = _sum_field(completed, "buy_commission_yuan")
    buy_trans = _sum_field(completed, "buy_transfer_fee_yuan")
    buy_stamp = _sum_field(completed, "buy_stamp_duty_yuan")
    buy_slip = _sum_field(completed, "buy_slippage_yuan")
    sell_comm = _sum_field(completed, "sell_commission_yuan")
    sell_trans = _sum_field(completed, "sell_transfer_fee_yuan")
    sell_stamp = _sum_field(completed, "sell_stamp_duty_yuan")
    sell_slip = _sum_field(completed, "sell_slippage_yuan")
    rec_residuals = [abs(float(t.get(k)))
                     for t in completed
                     for k in ("reconcile_buy_residual", "reconcile_sell_residual")
                     if t.get(k) is not None]
    cost_breakdown = dict(
        cost_buy_commission_total=round(buy_comm, 6),
        cost_buy_transfer_fee_total=round(buy_trans, 6),
        cost_buy_stamp_duty_total=round(buy_stamp, 6),
        cost_buy_slippage_total=round(buy_slip, 6),
        cost_sell_commission_total=round(sell_comm, 6),
        cost_sell_transfer_fee_total=round(sell_trans, 6),
        cost_sell_stamp_duty_total=round(sell_stamp, 6),
        cost_sell_slippage_total=round(sell_slip, 6),
        cost_total_yuan_sum=round(buy_comm + buy_trans + buy_stamp + buy_slip
                                  + sell_comm + sell_trans + sell_stamp + sell_slip, 6),
        cost_reconcile_residual_max=(round(max(rec_residuals), 12) if rec_residuals else 0.0),
        cost_breakdown_note=("completed trades only; commission/transfer/stamp/slippage listed separately; "
                             "min_commission applies to commission only; residuals reconcile budget and proceeds"),
    )
    out = dict(
        signals=signals,
        signal_days=signal_days,
        filled=len(filled),
        fill_rate=round(len(filled) / signals, 6) if signals else None,
        unfilled=len(unfilled),
        unfilled_reasons=";".join(f"{k}:{v}" for k, v in sorted(reason_counts.items())),
        pending=len(pending),
        deferrals=len(deferred),
        avg_defer_days=round(float(np.mean([t.get("defer_days", 0) for t in deferred])), 3) if deferred else 0.0,
        defer_suspension=sum(int(t.get("defer_suspension", 0) or 0) for t in filled),
        defer_limit_down=sum(int(t.get("defer_limit_down", 0) or 0) for t in filled),
        completed_trades=len(completed),
        delisting_forced_exits=sum(1 for t in completed if t.get("status") == "退市强平"),
        avg_holding_days=round(float(np.mean([t.get("holding_days", 0) for t in completed])), 3) if completed else None,
        gross_mean_pct=round(float(np.mean(gross)), 4) if len(gross) else None,
        gross_median_pct=round(float(np.median(gross)), 4) if len(gross) else None,
        net_mean_pct=round(float(np.mean(nets)), 4) if len(nets) else None,
        net_median_pct=round(float(np.median(nets)), 4) if len(nets) else None,
        net_p05_pct=round(float(np.quantile(nets, 0.05)), 4) if len(nets) else None,
        net_worst_pct=round(float(np.min(nets)), 4) if len(nets) else None,
        net_best_pct=round(float(np.max(nets)), 4) if len(nets) else None,
        cost_drag_mean_pct=round(float(np.mean(drags)), 4) if len(drags) else None,
        delisted_completed=len(delisted_done),
        delisted_completed_share=round(len(delisted_done) / len(completed), 6) if completed else None,
        delisted_net_mean_pct=round(float(np.mean(delisted_nets)), 4) if len(delisted_nets) else None,
        active_completed=len(active_done),
        active_completed_net_mean_pct=round(float(np.mean(active_nets)), 4) if len(active_nets) else None,
        daily_eq_net_mean_pct=round(float(np.mean(batch_all)), 4) if len(batch_all) else None,
        daily_eq_tradable_mean_pct=round(float(np.mean(batch_trad)), 4) if len(batch_trad) else None,
        daily_eq_cum_pct=round(batch_cum, 4) if batch_cum is not None else None,
        daily_eq_maxdd_pct=round(batch_dd, 4) if batch_dd is not None else None,
        batch_count=len(batches),
        nav_days=len(nav),
        nav_total_return_pct=round(nav_total, 4) if nav_total is not None else None,
        nav_cagr_pct=round(nav_cagr, 4) if nav_cagr is not None else None,
        nav_maxdd_pct=round(nav_dd, 4) if nav_dd is not None else None,
        nav_worst_day_pct=round(worst_day, 4) if worst_day is not None else None,
        nav_mean_daily_pct=round(mean_nav_daily, 6) if mean_nav_daily is not None else None,
        nav_return_skewness=(round(float(ret_skew), 6) if ret_skew is not None else None),
        nav_return_kurtosis=(round(float(ret_kurt), 6) if ret_kurt is not None else None),
        sharpe=round(sharpe, 4) if sharpe is not None else None,
        benchmark_total_return_pct=round(bench_total, 4) if bench_total is not None else None,
        benchmark_gross_total_return_pct=(
            round(float(bench_gross_total), 4) if bench_gross_total is not None else None),
        benchmark_prev_close_to_close_total_return_pct=(
            round(float(bench.get("prev_close_to_close_total_return_pct")), 4)
            if bench.get("prev_close_to_close_total_return_pct") is not None else None),
        benchmark_prev_close_to_close_gross_total_return_pct=(
            round(float(bench.get("prev_close_to_close_gross_total_return_pct")), 4)
            if bench.get("prev_close_to_close_gross_total_return_pct") is not None else None),
        benchmark_holding_days=bench.get("holding_days"),
        benchmark_alignment_mode=bench.get("alignment_mode"),
        benchmark_maxdd_pct=round(bench.get("maxdd_pct"), 4) if bench.get("maxdd_pct") is not None else None,
        benchmark_rule=bench.get("rule", "full_window_csi300"),
        excess_return_pct=round(excess, 4) if excess is not None else None,
        information_ratio=round(info_ratio, 4) if info_ratio is not None else None,
        turnover_total=round(turnover_total, 4) if turnover_total is not None else None,
        turnover_annual=round(turnover_annual, 4) if turnover_annual is not None else None,
        bootstrap_method=boot.get("method", method),
        bootstrap_batch_method=batch_boot.get("method", batch_method),
        bootstrap_resamples=resamples,
        bootstrap_mean_block_length=block_length,
        bootstrap_block_length_rule=block_rule,
        ppw_block_length_stationary=(round(ppw["stationary"], 4) if ppw else None),
        ppw_block_length_circular=(round(ppw["circular"], 4) if ppw else None),
        bootstrap_seed=seed,
        bootstrap_nav_mean_daily_ci_low=boot["mean_daily_pct_ci"][0],
        bootstrap_nav_mean_daily_ci_high=boot["mean_daily_pct_ci"][1],
        bootstrap_nav_sharpe_ci_low=boot["sharpe_ci"][0],
        bootstrap_nav_sharpe_ci_high=boot["sharpe_ci"][1],
        bootstrap_nav_cum_ci_low=boot["cumulative_pct_ci"][0],
        bootstrap_nav_cum_ci_high=boot["cumulative_pct_ci"][1],
        bootstrap_nav_cagr_ci_low=boot.get("cagr_pct_ci", [None, None])[0],
        bootstrap_nav_cagr_ci_high=boot.get("cagr_pct_ci", [None, None])[1],
        bootstrap_nav_cum_ci_crosses_zero=crosses(boot["cumulative_pct_ci"]),
        bootstrap_nav_cagr_ci_crosses_zero=crosses(boot.get("cagr_pct_ci", [None, None])),
        bootstrap_nav_sharpe_ci_crosses_zero=crosses(boot["sharpe_ci"]),
        bootstrap_daily_eq_mean_ci_low=batch_boot["mean_daily_pct_ci"][0],
        bootstrap_daily_eq_mean_ci_high=batch_boot["mean_daily_pct_ci"][1],
        bootstrap_daily_eq_cum_ci_low=batch_boot["cumulative_pct_ci"][0],
        bootstrap_daily_eq_cum_ci_high=batch_boot["cumulative_pct_ci"][1],
        bootstrap_daily_eq_mean_ci_crosses_zero=crosses(batch_boot["mean_daily_pct_ci"]),
        bootstrap_cumulative_ci_note=(
            "long-horizon cumulative returns compound ~2600 resampled daily returns; "
            "their CI is exponentially amplified relative to annualised CAGR/Sharpe CIs"),
        low_sample=low_sample,
        statistical_note="样本不足，不作统计结论" if low_sample else "",
        **pure,
        **cond,
        **attribution,
        **cost_breakdown,
    )
    if enforce_insufficient and low_sample:
        for key in list(out.keys()):
            if key.startswith("bootstrap_") and (key.endswith("ci_low") or key.endswith("ci_high")):
                out[key] = None
            if key in ("bootstrap_nav_cum_ci_crosses_zero", "bootstrap_nav_sharpe_ci_crosses_zero",
                       "bootstrap_nav_cagr_ci_crosses_zero",
                       "bootstrap_daily_eq_mean_ci_crosses_zero"):
                out[key] = None
        for key in ("pure_regime_bootstrap_cum_ci_low", "pure_regime_bootstrap_cum_ci_high",
                    "cond_regime_bootstrap_cum_ci_low", "cond_regime_bootstrap_cum_ci_high",
                    "cond_regime_bootstrap_mean_daily_ci_low",
                    "cond_regime_bootstrap_mean_daily_ci_high"):
            out[key] = None
        out["insufficient_sample"] = True
        out["statistical_inference"] = "insufficient_sample"
        out["statistical_note"] = ("样本不足（insufficient_sample）：仅输出描述性事实，"
                                   "不输出置信区间或p值结论")
    else:
        out["insufficient_sample"] = bool(low_sample)
        out["statistical_inference"] = ("low_sample_descriptive_only" if low_sample else "bootstrap_ci")
        if low_sample:
            out["statistical_note"] = "样本不足，不作统计结论"
    return out


def _moments(x):
    arr = np.asarray(x, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 4:
        return None, None
    mean = float(np.mean(arr))
    sd = float(np.std(arr, ddof=0))
    if sd <= 0:
        return None, None
    z = (arr - mean) / sd
    skew = float(np.mean(z ** 3))
    kurt = float(np.mean(z ** 4))  # non-excess kurtosis (normal = 3)
    return skew, kurt


def deflated_sharpe_ratio(sharpe_daily, n_obs, skew, kurt, n_trials, var_sr_across_trials):
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio (pure stdlib).

    ``sharpe_daily`` is the non-annualised per-period Sharpe ratio, ``n_obs``
    the number of return observations, ``skew`` / ``kurt`` the return
    skewness and non-excess kurtosis, ``n_trials`` the number of independent
    pre-registered trials and ``var_sr_across_trials`` their sample variance
    of per-period Sharpe ratios.  Returns ``P(SR > E[max SR | N trials])``.
    """
    if (sharpe_daily is None or n_obs is None or n_obs < 2
            or var_sr_across_trials is None or var_sr_across_trials <= 0
            or n_trials is None or n_trials < 1):
        return None
    gamma = 0.5772156649015329
    n = float(n_trials)
    expected_max = ((1.0 - gamma) * _NORM.inv_cdf(1.0 - 1.0 / n)
                    + gamma * _NORM.inv_cdf(1.0 - 1.0 / (n * math.e)))
    sr0 = math.sqrt(float(var_sr_across_trials)) * expected_max
    sk = 0.0 if skew is None else float(skew)
    ku = 3.0 if kurt is None else float(kurt)
    denom_sq = 1.0 - sk * sharpe_daily + ((ku - 1.0) / 4.0) * sharpe_daily * sharpe_daily
    if denom_sq <= 0 or not np.isfinite(denom_sq):
        return None
    z = (float(sharpe_daily) - sr0) * math.sqrt(float(n_obs) - 1.0) / math.sqrt(denom_sq)
    return float(_NORM.cdf(z))


def holm_bonferroni(p_values):
    """Holm-Bonferroni step-down adjusted p-values (order preserved)."""
    p = [None if (v is None or not np.isfinite(v)) else max(0.0, min(1.0, float(v)))
         for v in p_values]
    idx = sorted([i for i, v in enumerate(p) if v is not None], key=lambda i: p[i])
    m = len(idx)
    adj = [None] * len(p)
    running = 0.0
    for rank, i in enumerate(idx, 1):
        val = min(1.0, p[i] * (m - rank + 1))
        running = max(running, val)
        adj[i] = running
    return adj


def apply_bench_cost(bench, cost):
    """Apply two-sided costs/slippage to a benchmark and recompute NAV/maxdd.

    Buy cost is charged on the first *return* date (dates[1:] when a base row
    exists) and sell cost on the last date, so information ratio actually
    sees benchmark costs; max drawdown is recomputed on the costed NAV.
    """
    daily_in = bench.get("daily_returns", {})
    if not daily_in:
        return dict(bench)
    dates = sorted(int(d) for d in daily_in)
    gross_daily_in = bench.get("gross_daily_returns", daily_in)
    gross_nav_in = bench.get("gross_nav", bench.get("nav", {}))
    gross_total_in = bench.get("gross_total_return_pct", bench.get("total_return_pct"))
    gross_maxdd_in = bench.get("gross_maxdd_pct", bench.get("maxdd_pct"))
    from .portfolio import _cost_params
    buy_fee, _, slip = _cost_params(cost, dates[0])
    _, sell_fee, _ = _cost_params(cost, dates[-1])
    daily = {d: float(daily_in.get(d, 0.0)) for d in dates}
    if len(dates) >= 2:
        d_buy = dates[1]
        d_sell = dates[-1]
        daily[d_buy] = (1.0 + daily[d_buy]) * (1.0 - buy_fee) * (1.0 - slip) - 1.0
        daily[d_sell] = (1.0 + daily[d_sell]) * (1.0 - sell_fee) * (1.0 - slip) - 1.0
    else:
        d = dates[0]
        daily[d] = ((1.0 + daily[d]) * (1.0 - buy_fee) * (1.0 - slip)
                    * (1.0 - sell_fee) * (1.0 - slip) - 1.0)
    nav = {}
    cur = 1.0
    for d in dates:
        cur *= (1.0 + daily[d])
        nav[d] = cur
    arr = np.array([nav[d] for d in dates], dtype=float)
    peak = np.maximum.accumulate(arr)
    out = dict(bench)
    out["daily_returns"] = daily
    out["nav"] = nav
    out["total_return_pct"] = float((arr[-1] - 1.0) * 100.0)
    out["maxdd_pct"] = float(np.min(arr / peak - 1.0) * 100.0)
    out["gross_daily_returns"] = dict(gross_daily_in)
    out["gross_nav"] = dict(gross_nav_in)
    out["gross_total_return_pct"] = gross_total_in
    out["gross_maxdd_pct"] = gross_maxdd_in
    out["cost_applied"] = True
    return out


def stratum_stats(trades):
    """Stratified counts / completed means for missing-field disclosure."""
    out = {}
    for stratum in ("field_complete_verified", "missing_unknown", "price_only_only"):
        items = [t for t in trades if t.get("field_stratum") == stratum]
        completed = [t for t in items
                     if t.get("status") in COMPLETED_STATUSES
                     and t.get("net_return_pct") is not None]
        vals = np.array([float(t["net_return_pct"]) for t in completed], dtype=float)
        out[f"strata_{stratum}_signals"] = len(items)
        out[f"strata_{stratum}_completed"] = len(completed)
        out[f"strata_{stratum}_net_mean_pct"] = round(float(np.mean(vals)), 4) if len(vals) else None
        out[f"strata_{stratum}_net_median_pct"] = round(float(np.median(vals)), 4) if len(vals) else None
        out[f"strata_{stratum}_delisted_completed"] = sum(
            1 for t in completed if t.get("is_active") is False)
    return out


def survivorship_stats(trades):
    """Active vs delisted completed-trade summary (no current-ST filtering)."""
    completed = [t for t in trades if t.get("status") in COMPLETED_STATUSES
                 and t.get("net_return_pct") is not None]
    if not completed:
        return dict(survivorship_gap_pct=None, active_nonst_net_mean_pct=None,
                    active_nonst_completed=0, active_all_net_mean_pct=None,
                    completed_delisted_count=0, completed_delisted_net_mean_pct=None,
                    completed_delisted_share=None)
    all_mean = float(np.mean([t["net_return_pct"] for t in completed]))
    active_all = [t["net_return_pct"] for t in completed if t.get("is_active")]
    delisted = [t["net_return_pct"] for t in completed if t.get("is_active") is False]
    gap = (float(np.mean(active_all)) - all_mean) if active_all else None
    return dict(
        survivorship_gap_pct=round(gap, 4) if gap is not None else None,
        active_nonst_net_mean_pct=None,
        active_nonst_completed=0,
        active_all_net_mean_pct=round(float(np.mean(active_all)), 4) if active_all else None,
        completed_delisted_count=len(delisted),
        completed_delisted_net_mean_pct=round(float(np.mean(delisted)), 4) if delisted else None,
        completed_delisted_share=round(len(delisted) / len(completed), 6) if completed else None,
    )


def multiple_testing_rows(rows, n_trials=25, alpha=0.05):
    """Build DSR / Holm-Bonferroni rows from baseline full-window summary rows.

    One row per pre-registered variant is expected; per-period (daily) Sharpe
    is inferred from the annualised Sharpe and ``nav_days - 1``.  The
    variance of per-period Sharpe across the available trials is used in the
    expected-maximum-Sharpe null.  Rows without sufficient sample or Sharpe
    are emitted with null statistics and flagged.
    """
    items = []
    for r in rows:
        days = r.get("nav_days")
        n_ret = int(days) - 1 if days not in (None, "") else 0
        ann_sr = r.get("sharpe")
        daily_sr = None
        if ann_sr not in (None, "") and n_ret > 1:
            daily_sr = float(ann_sr) / math.sqrt(252.0)
        items.append(dict(row=r, n_ret=n_ret, daily_sr=daily_sr))
    srs = [x["daily_sr"] for x in items if x["daily_sr"] is not None]
    var_sr = float(np.var(srs, ddof=1)) if len(srs) >= 2 else None
    pvals = []
    for x in items:
        r = x["row"]
        sr = x["daily_sr"]
        p_one = None
        t_stat = None
        if sr is not None and x["n_ret"] > 2:
            t_stat = sr * math.sqrt(float(x["n_ret"]))
            p_one = 0.5 * math.erfc(t_stat / math.sqrt(2.0))
        pvals.append(p_one)
        x.update(dict(t_stat=t_stat, p_one=p_one))
    holm = holm_bonferroni(pvals)
    out = []
    for x, p_adj in zip(items, holm):
        r = x["row"]
        sr = x["daily_sr"]
        skew = kurt = None
        dsr = None
        skew = r.get("nav_return_skewness")
        kurt = r.get("nav_return_kurtosis")
        if sr is not None and var_sr is not None and skew is not None and kurt is not None:
            dsr = deflated_sharpe_ratio(sr, x["n_ret"], skew, kurt, n_trials, var_sr)
        out.append(dict(
            variant_key=r.get("variant_key"),
            strategy=r.get("strategy"), scope=r.get("scope"),
            variant=r.get("variant"), window=r.get("window"),
            cost_scenario=r.get("cost_scenario"), regime=r.get("regime"),
            nav_days=r.get("nav_days"), n_return_obs=x["n_ret"],
            nav_total_return_pct=r.get("nav_total_return_pct"),
            nav_cagr_pct=r.get("nav_cagr_pct"),
            sharpe_annualized=r.get("sharpe"),
            sharpe_daily=(round(sr, 6) if sr is not None else None),
            t_stat=(round(x["t_stat"], 4) if x["t_stat"] is not None else None),
            p_value_one_sided=(round(x["p_one"], 8) if x["p_one"] is not None else None),
            holm_adjusted_p=(round(p_adj, 8) if p_adj is not None else None),
            holm_reject_alpha_005=(bool(p_adj is not None and p_adj < alpha)),
            n_trials=int(n_trials),
            variance_daily_sharpe_across_trials=(round(var_sr, 8) if var_sr is not None else None),
            return_skewness=skew, return_kurtosis=kurt,
            dsr_probability=(round(dsr, 6) if dsr is not None else None),
            dsr_exceeds_095=(bool(dsr is not None and dsr >= 0.95)),
            low_sample=r.get("low_sample"),
            statistical_note=(
                "Holm-Bonferroni over pre-registered variants; DSR uses "
                "Bailey & Lopez de Prado (2014) with expected max SR across N "
                "trials and variance of daily SR across trials"),
        ))
    return out
