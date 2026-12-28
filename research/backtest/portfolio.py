"""Unified execution and cash + mark-to-market portfolio NAV engine (v2.5.0-R6).

R6 execution / accounting semantics (Research Only / HOLD):
* signal at T close -> earliest T+1 open; A-share T+1 (no same-day sell);
* each trading day is split into three isolated stages:
  1. pre-open snapshot: apply corporate actions effective at this bar
     (share multiplier + cash dividend / rights payment, causally ordered),
     re-mark event stocks to the exchange ex-rights reference, freeze cash,
     position count and pre-open NAV;
  2. open matching: decisions use only the frozen snapshot plus T+1 open /
     reference / limit data for the entry stock.  Same-day close / high / low
     are never read in this stage;
  3. close stage: take-profit/expiry/suspension/limit-down/delisting exits,
     then end-of-day mark-to-market of every open position (including new
     entries) at the raw close;
* actual fills, cash deductions, commissions, stamp duty, transfer fee and
  slippage use unadjusted raw prices (cents / 100 = yuan); adjusted series are
  used only for signal / trigger ratios.  Raw position shares are adjusted for
  corporate actions and dividends/rights cash flows are posted;
* R6-A1: execution price is clamped to the legal daily price limit
  (buy <= limit_up, sell >= limit_down); slippage cost is the absolute
  difference from the raw base price so cash reconciliation stays exact;
* R6-A2: a sealed one-price limit-down session (high == low == close <=
  limit_down) or missing reference price blocks take-profit and defers the
  exit; the take-profit base is clamped inside [low_raw, high_raw];
* R6-A3: a rights issue skipped for lack of cash only skips that event and
  never blocks later cash dividends or share bonuses;
* R6-A4: delisting forced liquidation settles on the portfolio date ``d``
  (``exit_date`` == cash/NAV arrival day) while ``last_trade_date`` records
  the final quoted session; ``delisting_recovery_rate`` scales the recovered
  liquidation proceeds (1.0 optimistic baseline, 0.5 / 0.0 sensitivity);
* R6-A5: optional ``lot_size`` (e.g. 100) rounds buys down to whole lots and
  rejects when one lot is unaffordable (``insufficient_cash_min_lot``); odd
  lots created by corporate actions are sold in one full-lot-agnostic trade.
  ``lot_size=None`` preserves the normalised research baseline;
* commission, transfer fee, stamp duty and slippage are decomposed per trade;
  minimum commission applies to commission only, transfer fee and stamp duty
  are independent, and total sell fees are capped at gross proceeds;
* limit percentages follow ``rules.limit_policy`` (optimistic upper bound or
  conservative lower bound when historical ST status is unknown);
* pending exits stay marked to market; only a non-active stock with no later
  bar is force-liquidated with explicit status ``退市强平``.
"""
import math

import numpy as np

from .rules import fee_rule, limit_policy

COMPLETED_STATUSES = ("到期", "顺延", "止盈", "退市强平")


def limit_price_cents(ref_raw, pct, up=True):
    if ref_raw is None or not np.isfinite(ref_raw) or ref_raw <= 0:
        return None
    factor = 1.0 + float(pct) if up else 1.0 - float(pct)
    return int(math.floor(float(ref_raw) * factor + 0.5))


def _valid_price(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(v) or v <= 0:
        return None
    return v


def _cost_components(cost, day=None):
    """Decomposed fee rates as decimal fractions plus one-way slippage."""
    if "buy_commission_pct" in cost or "sell_stamp_duty_pre_pct" in cost:
        buy_commission = float(cost.get("buy_commission_pct", 0.0)) / 100.0
        sell_commission = float(cost.get("sell_commission_pct", 0.0)) / 100.0
        slip = float(cost.get("slippage_one_way_bps", 0.0)) / 10000.0
        if cost.get("use_fee_rule_table"):
            fr = fee_rule(day)
            return dict(buy_commission=buy_commission,
                        buy_transfer=fr["transfer_rate"],
                        sell_commission=sell_commission,
                        sell_transfer=fr["transfer_rate"],
                        stamp_buy=fr["stamp_buy_rate"],
                        stamp=fr["stamp_sell_rate"],
                        slip=slip,
                        fee_rule=fr)
        buy_transfer = float(cost.get("buy_transfer_fee_pct", 0.0)) / 100.0
        sell_transfer = float(cost.get("sell_transfer_fee_pct", 0.0)) / 100.0
        change = int(cost.get("stamp_duty_change_date", 20230828))
        pre = float(cost.get("sell_stamp_duty_pre_pct", 0.0)) / 100.0
        post = float(cost.get("sell_stamp_duty_post_pct", 0.0)) / 100.0
        stamp = post if day is None or int(day) >= change else pre
        return dict(buy_commission=buy_commission, buy_transfer=buy_transfer,
                    sell_commission=sell_commission, sell_transfer=sell_transfer,
                    stamp_buy=0.0, stamp=stamp, slip=slip,
                    fee_rule=dict(rule_status="explicit_config_scenario",
                                  stamp_rule_id="EXPLICIT_CONFIG",
                                  transfer_rule_id="EXPLICIT_CONFIG"))
    buy_fee = float(cost.get("buy_fee_pct", cost.get("roundtrip_fee_pct", 0.0) / 2.0)) / 100.0
    sell_fee = float(cost.get("sell_fee_pct", cost.get("roundtrip_fee_pct", 0.0) / 2.0)) / 100.0
    slip = float(cost.get("slippage_one_way_bps", 0.0)) / 10000.0
    return dict(buy_commission=buy_fee, buy_transfer=0.0,
                sell_commission=sell_fee, sell_transfer=0.0,
                stamp_buy=0.0, stamp=0.0, slip=slip,
                fee_rule=dict(rule_status="explicit_config_scenario",
                              stamp_rule_id="EXPLICIT_CONFIG",
                              transfer_rule_id="EXPLICIT_CONFIG"))


def _cost_params(cost, day=None):
    """Return (buy_fee, sell_fee, one_way_slippage) for a trade/exit date."""
    comp = _cost_components(cost, day)
    buy_fee = comp["buy_commission"] + comp["buy_transfer"] + comp["stamp_buy"]
    sell_fee = comp["sell_commission"] + comp["sell_transfer"] + comp["stamp"]
    return buy_fee, sell_fee, comp["slip"]


def _buy_fee_yuan(budget, cost, day, min_commission_yuan):
    """Backward-compatible helper: total buy fee in yuan on a cash budget."""
    fill = _buy_fill(budget, 1.0, cost, day, min_commission_yuan, slip_override=0.0)
    return fill["fee_yuan"]


def _sell_fee_yuan(gross_proceeds, cost, day, min_commission_yuan):
    """Backward-compatible helper: total sell fee in yuan on gross proceeds."""
    comp = _cost_components(cost, day)
    if gross_proceeds <= 0:
        return 0.0
    if min_commission_yuan is not None:
        commission = max(gross_proceeds * comp["sell_commission"],
                         float(min_commission_yuan))
    else:
        commission = gross_proceeds * comp["sell_commission"]
    other = gross_proceeds * (comp["sell_transfer"] + comp["stamp"])
    return min(gross_proceeds, commission + other)


def _buy_fill(budget, raw_open_yuan, cost, day, min_commission_yuan,
              slip_override=None, limit_up_yuan=None, lot_size=None):
    """Exact buy-side fill using raw execution price and decomposed fees.

    ``budget`` is the maximum cash outflow (shares*raw_open + slippage +
    commission + transfer + stamp).  Fees are computed on trade amount
    (shares * execution price); the minimum commission floor applies to
    commission only and never absorbs stamp duty / transfer fee.

    R6: ``limit_up_yuan`` clamps the slipped execution price at the legal
    daily limit-up.  With ``lot_size`` (e.g. 100) shares are rounded down to
    whole lots and a sub-one-lot budget returns ``ok=False`` with reason
    ``insufficient_lot``.  The actual cash outflow is returned as
    ``budget_used`` (equal to ``budget`` in the fractional research baseline).
    """
    comp = _cost_components(cost, day)
    slip = comp["slip"] if slip_override is None else float(slip_override)
    base_price = _valid_price(raw_open_yuan)
    fail = dict(shares=0.0, fee_yuan=0.0, commission=0.0, transfer=0.0,
                stamp=0.0, slippage_cost=0.0, trade_amount=0.0,
                exec_price=raw_open_yuan, effective_fee_rate=0.0,
                components=comp, ok=False, budget_used=0.0,
                lot_size=lot_size, lots=0, slippage_clamped_to_limit=False,
                fail_reason=None)
    if budget <= 0 or base_price is None:
        fail["fail_reason"] = "invalid_budget_or_price"
        return fail
    raw_exec = base_price * (1.0 + slip)
    limit_up = _valid_price(limit_up_yuan)
    exec_price = raw_exec
    clamped = False
    if limit_up is not None and base_price <= limit_up and exec_price > limit_up:
        exec_price = limit_up
        clamped = True
    if exec_price <= 0:
        fail["fail_reason"] = "nonpositive_exec_price"
        return fail
    fixed = float(min_commission_yuan) if min_commission_yuan is not None else None
    base_rate = comp["buy_commission"] + comp["buy_transfer"] + comp["stamp_buy"]
    shares = None
    if fixed is not None:
        other_rate = comp["buy_transfer"] + comp["stamp_buy"]
        if budget > fixed:
            cand = (budget - fixed) / (exec_price * (1.0 + other_rate))
            trade_amt = cand * exec_price
            if cand > 0 and trade_amt * comp["buy_commission"] <= fixed + 1e-15:
                shares = cand
    if shares is None:
        shares = budget / (exec_price * (1.0 + base_rate))
    lots = None
    if lot_size is not None:
        lot = int(lot_size)
        if lot <= 0:
            raise ValueError("lot_size must be a positive integer")
        lots = int(math.floor(shares / float(lot) + 1e-9))
        if lots < 1:
            fail["fail_reason"] = "insufficient_lot"
            fail["exec_price"] = float(exec_price)
            return fail
        shares = float(lots * lot)
    trade_amount = shares * exec_price
    commission = trade_amount * comp["buy_commission"]
    if fixed is not None:
        commission = max(commission, fixed)
    transfer = trade_amount * comp["buy_transfer"]
    stamp = trade_amount * comp["stamp_buy"]
    fee = commission + transfer + stamp
    if lot_size is not None:
        # Shrink lots until the actual outflow fits the slot budget.
        while lots > 0 and trade_amount + fee > budget + 1e-9:
            lots -= 1
            shares = float(lots * int(lot_size)) if lots > 0 else 0.0
            trade_amount = shares * exec_price
            commission = trade_amount * comp["buy_commission"]
            if fixed is not None:
                commission = max(commission, fixed)
            transfer = trade_amount * comp["buy_transfer"]
            stamp = trade_amount * comp["stamp_buy"]
            fee = commission + transfer + stamp
        if lots < 1:
            fail["fail_reason"] = "insufficient_lot"
            fail["exec_price"] = float(exec_price)
            return fail
        budget_used = trade_amount + fee
    else:
        budget_used = float(budget)
        if fee > budget:
            # Hard safety cap: scale fees down proportionally, never overdraw cash.
            scale = budget / fee if fee > 0 else 0.0
            commission *= scale
            transfer *= scale
            stamp *= scale
            fee = budget
            shares = 0.0
            trade_amount = 0.0
            budget_used = 0.0
    slippage_cost = shares * abs(exec_price - base_price)
    return dict(shares=float(shares), fee_yuan=float(fee),
                commission=float(commission), transfer=float(transfer),
                stamp=float(stamp), slippage_cost=float(slippage_cost),
                trade_amount=float(trade_amount), exec_price=float(exec_price),
                effective_fee_rate=(float(fee) / float(budget_used) if budget_used > 0 else 0.0),
                components=comp, ok=bool(shares > 0),
                budget_used=float(budget_used), lot_size=lot_size,
                lots=lots, slippage_clamped_to_limit=bool(clamped),
                fail_reason=(None if shares > 0 else "fee_exceeds_budget"))


def _sell_fill(shares, raw_exit_base_yuan, cost, day, min_commission_yuan,
               limit_down_yuan=None):
    """Exact sell-side proceeds with decomposed fees on raw execution price.

    R6-A1: the slipped execution price is clamped at the legal daily
    limit-down (never selling below it) and slippage cost is computed from the
    absolute gap to the raw base price so proceeds reconcile exactly.
    """
    comp = _cost_components(cost, day)
    slip = comp["slip"]
    base_price = _valid_price(raw_exit_base_yuan)
    empty = dict(proceeds=0.0, gross=0.0, fee_yuan=0.0, commission=0.0,
                 transfer=0.0, stamp=0.0, slippage_cost=0.0,
                 exec_price=0.0, effective_fee_rate=0.0, components=comp,
                 slippage_clamped_to_limit=False)
    if shares <= 0 or base_price is None:
        return empty
    raw_exec = base_price * (1.0 - slip)
    limit_down = _valid_price(limit_down_yuan)
    exec_price = raw_exec
    clamped = False
    if limit_down is not None and base_price >= limit_down and exec_price < limit_down:
        exec_price = limit_down
        clamped = True
    gross = float(shares) * exec_price
    commission = gross * comp["sell_commission"]
    if min_commission_yuan is not None:
        commission = max(commission, float(min_commission_yuan))
    transfer = gross * comp["sell_transfer"]
    stamp = gross * comp["stamp"]
    fee = commission + transfer + stamp
    if fee > gross:
        scale = gross / fee if fee > 0 else 0.0
        commission *= scale
        transfer *= scale
        stamp *= scale
        fee = gross
    proceeds = max(0.0, gross - fee)
    slippage_cost = float(shares) * abs(base_price - exec_price)
    return dict(proceeds=float(proceeds), gross=float(gross), fee_yuan=float(fee),
                commission=float(commission), transfer=float(transfer),
                stamp=float(stamp), slippage_cost=float(slippage_cost),
                exec_price=float(exec_price),
                effective_fee_rate=(float(fee) / gross if gross > 0 else 0.0),
                components=comp, slippage_clamped_to_limit=bool(clamped))


def _signal_sort_key(sig):
    return (int(sig["signal_date"]), int(sig.get("priority", 10**9)), str(sig["symbol"]))


def _base_trade(sig, symbol, d, allocation_mode):
    return dict(
        strategy=sig.get("strategy"), scope=sig.get("scope"),
        variant=sig.get("variant"), variant_key=sig.get("variant_key"),
        signal_date=int(sig["signal_date"]), symbol=symbol,
        entry_date=None, attempted_entry_date=d, exit_date=None,
        status="未买入", reason="",
        defer_days=0, holding_days=0, gross_return_pct=None,
        net_return_pct=None, cost_drag_pct=None, pending_mtm_pct=None,
        is_active=sig.get("is_active"), is_st_current=sig.get("is_st_current"),
        field_stratum=sig.get("field_stratum"),
        has_cap=sig.get("has_cap"), has_holder=sig.get("has_holder"),
        has_f239_f264=sig.get("has_f239_f264"),
        allocation_mode=allocation_mode,
    )


def _apply_recovery(sell, recovery_rate):
    """Scale realised delisting liquidation proceeds and fees by recovery."""
    if recovery_rate == 1.0:
        return sell
    out = dict(sell)
    for key in ("proceeds", "gross", "fee_yuan", "commission", "transfer",
                "stamp", "slippage_cost"):
        out[key] = float(out.get(key, 0.0)) * float(recovery_rate)
    out["recovery_rate"] = float(recovery_rate)
    return out


def run_portfolio(signals, stock_map, calendar, start, end, cost, capacity=5,
                  holding_days=20, take_profit_pct=None, initial_capital=1.0,
                  min_commission_yuan=None, allocation_mode="dynamic_free_slots",
                  min_entry_slot_ratio=0.10, limit_policy_mode="optimistic",
                  lot_size=None, delisting_recovery_rate=1.0):
    """Simulate one strategy/scope/variant/window/cost/capacity combination."""
    if allocation_mode not in ("dynamic_free_slots", "fixed_slot"):
        raise ValueError(f"unknown allocation_mode: {allocation_mode}")
    if lot_size is not None and (isinstance(lot_size, bool) or int(lot_size) <= 0):
        raise ValueError("lot_size must be None or a positive integer")
    recovery = float(delisting_recovery_rate)
    if not (0.0 <= recovery <= 1.0):
        raise ValueError("delisting_recovery_rate must be within [0, 1]")
    limit_policy_mode = "conservative" if str(limit_policy_mode).lower().startswith("conserv") else "optimistic"
    cal_window = [int(d) for d in calendar if int(start) <= int(d) <= int(end)]
    if not cal_window:
        return [], []
    cal_pos = {int(d): i for i, d in enumerate(calendar)}
    window_pos = {int(d): i for i, d in enumerate(cal_window)}
    fixed_slot_budget = float(initial_capital) / float(capacity)
    cash = float(initial_capital)
    positions = {}  # symbol -> dict
    trades = []
    nav_rows = []
    by_entry = {}
    for sig in sorted(signals, key=_signal_sort_key):
        sday = int(sig["signal_date"])
        if not (int(start) <= sday <= int(end)):
            continue
        pos = cal_pos.get(sday)
        if pos is None or pos + 1 >= len(calendar):
            entry_day = None
        else:
            entry_day = int(calendar[pos + 1])
        if entry_day is None or entry_day > int(end):
            tr = _base_trade(sig, sig["symbol"], sday, allocation_mode)
            tr.update(entry_date=None, exit_date=None, status="未买入",
                      reason="window_end/no_next_session")
            trades.append(tr)
            continue
        by_entry.setdefault(entry_day, []).append(sig)

    def last_valid_index(sd, d):
        idx = sd.last_index_before_or_on(d)
        return idx if idx >= 0 else None

    def limit_array(sd):
        if limit_policy_mode == "conservative":
            return getattr(sd, "limit_pct_conservative", sd.limit_pct)
        return sd.limit_pct

    def scale_at(sd, idx):
        arr = getattr(sd, "scale", None)
        if arr is None:
            return 1.0
        try:
            val = float(arr[idx])
            return val if np.isfinite(val) and val > 0 else 1.0
        except Exception:
            return 1.0

    def day_limit_down_yuan(sd, idx):
        if idx is None or idx < 0:
            return None
        ref = int(sd.ref_raw[idx])
        lim_arr = limit_array(sd)
        lim_dn = limit_price_cents(ref, float(lim_arr[idx]), up=False)
        return (float(lim_dn) / 100.0) if lim_dn is not None else None

    def day_limits(sd, idx):
        ref = int(sd.ref_raw[idx])
        lim_arr = limit_array(sd)
        lim_dn = limit_price_cents(ref, float(lim_arr[idx]), up=False)
        sealed = bool(ref <= 0)
        if not sealed and lim_dn is not None:
            hi = int(sd.high_raw[idx])
            lo = int(sd.low_raw[idx])
            cl = int(sd.close_raw[idx])
            sealed = (hi == lo == cl and cl <= lim_dn)
        return lim_dn, sealed

    for d in cal_window:
        d = int(d)
        dpos = window_pos[d]

        # ================= Stage 1: pre-open snapshot =================
        # Apply corporate actions effective at this bar to positions opened
        # strictly before today, then freeze cash / positions / pre-open NAV.
        for symbol in list(positions.keys()):
            pos = positions[symbol]
            sd = pos["sd"]
            idx = sd.index(d)
            if idx < 0:
                continue
            events = getattr(sd, "ca_events", None) or {}
            ev_list = events.get(idx)
            if ev_list and pos["entry_idx"] < idx:
                applied_today = False
                for factor, cash_per_share in ev_list:
                    # R6-A3: each event is independent.  A skipped rights
                    # issue never blocks a later dividend or share bonus.
                    applied_today = True
                    old_shares = pos["shares"]
                    if cash_per_share < 0:
                        required = (-float(cash_per_share)) * old_shares
                        if cash < required - 1e-12:
                            pos["rights_skipped"] = True
                            pos["rights_skipped_count"] = pos.get("rights_skipped_count", 0) + 1
                            continue
                        cash -= required
                        pos["rights_paid"] += required
                    elif cash_per_share > 0:
                        dividend = float(cash_per_share) * old_shares
                        cash += dividend
                        pos["dividends"] += dividend
                    new_shares = old_shares * float(factor)
                    if lot_size is not None:
                        new_shares = float(max(0, int(round(new_shares))))
                    pos["shares"] = new_shares
                    pos["corporate_action_events"] = pos.get("corporate_action_events", 0) + 1
                if applied_today:
                    # Exchange ex-rights reference is the pre-open theoretical
                    # price of any stock with a corporate action today.
                    pos["last_raw_price"] = float(sd.ref_raw[idx]) / 100.0
                    pos["last_date"] = d
        preopen_nav = cash + sum(p["shares"] * p["last_raw_price"] for p in positions.values())
        snapshot = dict(
            date=d, cash_before=float(cash), positions_before=len(positions),
            nav_open=float(preopen_nav),
            slot_target=(float(preopen_nav) / float(capacity) if capacity else 0.0),
        )

        # ================= Stage 2: open matching ======================
        # Only snapshot + open/ref/limit/scale of the entry stock are read.
        # close_raw / close_adj / high_* / low_* are NOT touched here.
        for sig in sorted(by_entry.get(d, []), key=_signal_sort_key):
            symbol = sig["symbol"]
            sd = stock_map.get(symbol)
            base = _base_trade(sig, symbol, d, allocation_mode)
            if sd is None:
                base["reason"] = "missing_data"
                trades.append(base)
                continue
            eidx = sd.index(d)
            base["open_limit_policy"] = limit_policy_mode
            if eidx < 0:
                base["reason"] = "suspension/no_bar"
                trades.append(base)
                continue
            open_raw_yuan = float(sd.open_raw[eidx]) / 100.0
            ref = int(sd.ref_raw[eidx])
            if ref <= 0 or open_raw_yuan <= 0:
                base["reason"] = "suspension/no_ref"
                trades.append(base)
                continue
            lp = limit_policy(sd.board, d, limit_policy_mode)
            lim_arr = limit_array(sd)
            lim_up = limit_price_cents(ref, float(lim_arr[eidx]), up=True)
            base["limit_rule_id"] = lp["rule_id"]
            base["limit_rule_status"] = lp["rule_status"]
            base["limit_status"] = lp["st_status"]
            base["limit_pct_applied"] = float(lim_arr[eidx])
            if lim_up is not None and int(sd.open_raw[eidx]) >= lim_up:
                base["reason"] = "limit_up/open"
                trades.append(base)
                continue
            if symbol in positions:
                base["reason"] = "already_held"
                trades.append(base)
                continue
            if len(positions) >= capacity:
                base["reason"] = "capacity_slots_full"
                trades.append(base)
                continue
            free_slots = capacity - len(positions)
            if cash <= 1e-9:
                base["reason"] = "no_cash"
                trades.append(base)
                continue
            slot_target = snapshot["slot_target"]
            if allocation_mode == "dynamic_free_slots":
                budget = cash / float(max(1, free_slots))
            else:
                budget = min(fixed_slot_budget, cash)
            min_lot_target = float(min_entry_slot_ratio) * float(slot_target)
            if lot_size is not None:
                lot_cost = float(lot_size) * open_raw_yuan
                min_entry_required = max(min_lot_target, lot_cost)
            else:
                min_entry_required = min_lot_target
            if (budget < min_entry_required
                    or (min_commission_yuan is not None
                        and budget <= float(min_commission_yuan))):
                base["reason"] = "insufficient_cash_min_lot"
                base["slot_target"] = slot_target
                trades.append(base)
                continue
            open_adj_yuan = float(sd.open_adj[eidx])
            if not np.isfinite(open_adj_yuan) or open_adj_yuan <= 0:
                base["reason"] = "nonpositive_entry"
                trades.append(base)
                continue
            limit_up_yuan = (float(lim_up) / 100.0) if lim_up is not None else None
            fill = _buy_fill(budget, open_raw_yuan, cost, d, min_commission_yuan,
                             limit_up_yuan=limit_up_yuan, lot_size=lot_size)
            if not fill["ok"] or fill["shares"] <= 0:
                base["reason"] = "insufficient_cash_min_lot"
                base["slot_target"] = slot_target
                base["fill_fail_reason"] = fill.get("fail_reason")
                trades.append(base)
                continue
            entry_scale = scale_at(sd, eidx)
            base["limit_rule_id"] = lp["rule_id"]
            base["limit_rule_status"] = lp["rule_status"]
            base["buy_fee_rule_status"] = fill["components"].get(
                "fee_rule", {}).get("rule_status", "unknown")
            base["fee_stamp_rule_id"] = fill["components"].get(
                "fee_rule", {}).get("stamp_rule_id")
            base["fee_transfer_rule_id"] = fill["components"].get(
                "fee_rule", {}).get("transfer_rule_id")
            cash_used = float(fill["budget_used"])
            cash -= cash_used
            target_pos = max(cal_pos[d] + 1, cal_pos[d] + int(holding_days) - 1)
            pos_obj = dict(
                trade=base, sd=sd, entry_idx=eidx, entry_pos=cal_pos[d],
                entry_raw_open=open_raw_yuan, entry_open_adj=open_adj_yuan,
                entry_scale=entry_scale, entry_shares=fill["shares"],
                entry_exec_price=fill["exec_price"],
                shares=fill["shares"], budget=cash_used,
                slot_allocation_target=budget, target_pos=target_pos,
                # R4-FIX-2 / R5 stage isolation: at the open new positions are
                # marked at the raw open fill basis; never at today's close.
                last_raw_price=open_raw_yuan, last_date=d,
                dividends=0.0, rights_paid=0.0, rights_skipped=False,
                rights_skipped_count=0,
                defer_suspension=0, defer_limit_down=0,
                effective_buy_fee=fill["effective_fee_rate"],
                min_commission=min_commission_yuan is not None,
                buy_commission_yuan=fill["commission"],
                buy_transfer_fee_yuan=fill["transfer"],
                buy_stamp_duty_yuan=fill["stamp"],
                buy_slippage_yuan=fill["slippage_cost"],
                buy_fee_yuan=fill["fee_yuan"],
                buy_trade_amount=fill["trade_amount"],
                buy_slippage_clamped=fill["slippage_clamped_to_limit"],
            )
            base["entry_date"] = d
            base["entry_price_adj"] = open_adj_yuan
            base["entry_price_raw"] = open_raw_yuan
            base["entry_exec_price_raw"] = fill["exec_price"]
            base["entry_fee_pct"] = fill["effective_fee_rate"] * 100.0
            base["buy_fee_yuan"] = fill["fee_yuan"]
            base["buy_commission_yuan"] = fill["commission"]
            base["buy_transfer_fee_yuan"] = fill["transfer"]
            base["buy_stamp_duty_yuan"] = fill["stamp"]
            base["buy_slippage_yuan"] = fill["slippage_cost"]
            base["buy_slippage_clamped"] = fill["slippage_clamped_to_limit"]
            base["entry_shares"] = fill["shares"]
            base["entry_lots"] = fill["lots"]
            base["lot_size"] = lot_size
            base["slot_budget"] = cash_used
            base["slot_allocation_target"] = budget
            base["slot_target"] = slot_target
            base["allocation_mode"] = allocation_mode
            base["stage_isolation"] = "preopen_snapshot_then_open_fill"
            positions[symbol] = pos_obj

        # ================= Stage 3: close exits + EOD MTM ===============
        for symbol in list(positions.keys()):
            pos = positions[symbol]
            sd = pos["sd"]
            cur_pos = cal_pos[d]
            if cur_pos <= pos["entry_pos"]:
                continue  # A-share T+1: no same-day sell
            idx = sd.index(d)
            exit_reason = None
            exit_raw_base = None
            exit_calendar_date = d
            exit_scale = 1.0
            lim_dn = None
            sealed_limit_down = False
            tp_blocked_today = False
            last_trade_date = None
            if idx >= 0:
                pos["last_raw_price"] = float(sd.close_raw[idx]) / 100.0
                pos["last_date"] = d
                exit_scale = scale_at(sd, idx)
                lim_dn, sealed_limit_down = day_limits(sd, idx)
            # Take-profit only after entry day and within holding window
            if (take_profit_pct is not None and idx >= 0
                    and pos["entry_pos"] < cur_pos <= pos["entry_pos"] + int(holding_days) - 1):
                trigger_adj = pos["entry_open_adj"] * (1.0 + float(take_profit_pct) / 100.0)
                high_adj = float(sd.high_adj[idx])
                if high_adj >= trigger_adj - 1e-12:
                    if sealed_limit_down:
                        # R6-A2: sealed limit-down session cannot sell.
                        pos["defer_limit_down"] += 1
                        tp_blocked_today = True
                    else:
                        trigger_raw = trigger_adj / exit_scale if exit_scale > 0 else 0.0
                        open_raw_yuan = float(sd.open_raw[idx]) / 100.0
                        low_raw_yuan = float(sd.low_raw[idx]) / 100.0
                        high_raw_yuan = float(sd.high_raw[idx]) / 100.0
                        base_raw = max(open_raw_yuan, trigger_raw)
                        # R6-A2: take-profit base must stay inside the day's range.
                        base_raw = min(max(base_raw, low_raw_yuan), high_raw_yuan)
                        exit_raw_base = base_raw
                        exit_reason = "止盈"
            if exit_reason is None and cur_pos >= pos["target_pos"]:
                if idx < 0:
                    is_delisted_no_future = (d > int(sd.dates[-1])
                                             and sd.active_status != "active")
                    if is_delisted_no_future:
                        last_idx = last_valid_index(sd, d)
                        if last_idx is not None:
                            exit_raw_base = float(sd.close_raw[last_idx]) / 100.0
                            exit_reason = "退市最后价"
                            last_trade_date = int(sd.dates[last_idx])
                            # R6-A4: settlement (cash/NAV) date is ``d``; the
                            # last quoted trade date is recorded separately.
                            exit_calendar_date = d
                            exit_scale = scale_at(sd, last_idx)
                            lim_dn = None
                            pos["exit_calendar_date"] = exit_calendar_date
                            pos["last_trade_date"] = last_trade_date
                    if exit_reason is None:
                        pos["defer_suspension"] += 1
                        continue
                else:
                    if sealed_limit_down:
                        if not tp_blocked_today:
                            pos["defer_limit_down"] += 1
                        continue
                    exit_raw_base = float(sd.close_raw[idx]) / 100.0
                    exit_reason = "到期" if cur_pos == pos["target_pos"] else "顺延"
            if exit_reason is None:
                continue
            settlement_day = int(exit_calendar_date)
            limit_down_yuan = (float(lim_dn) / 100.0) if lim_dn is not None else None
            sell = _sell_fill(pos["shares"], exit_raw_base, cost,
                              settlement_day, min_commission_yuan,
                              limit_down_yuan=limit_down_yuan)
            effective_recovery = recovery if exit_reason == "退市最后价" else 1.0
            sell = _apply_recovery(sell, effective_recovery)
            cash += sell["proceeds"]
            tr = pos["trade"]
            tr["exit_date"] = settlement_day
            tr["exit_price_date"] = (last_trade_date if exit_reason == "退市最后价" else settlement_day)
            if last_trade_date is not None:
                tr["last_trade_date"] = last_trade_date
            if exit_reason == "退市最后价":
                tr["status"] = "退市强平"
                tr["delisting_recovery_rate"] = float(effective_recovery)
            elif exit_reason == "顺延":
                tr["status"] = "顺延"
            elif exit_reason == "止盈":
                tr["status"] = "止盈"
            else:
                tr["status"] = "到期"
            tr["reason"] = exit_reason
            tr["defer_days"] = max(0, cur_pos - pos["target_pos"])
            exit_pos = cal_pos.get(int(tr["exit_date"]), cur_pos)
            tr["holding_days"] = max(1, exit_pos - pos["entry_pos"] + 1)
            dividends = pos["dividends"]
            rights_paid = pos["rights_paid"]
            entry_value = pos["entry_shares"] * pos["entry_raw_open"]
            gross_value = pos["shares"] * exit_raw_base * effective_recovery + dividends - rights_paid
            gross_ret = (gross_value / entry_value - 1.0) * 100.0 if entry_value > 0 else None
            net_value = sell["proceeds"] + dividends - rights_paid
            net_ret = (net_value / pos["budget"] - 1.0) * 100.0 if pos["budget"] > 0 else None
            tr["gross_return_pct"] = gross_ret
            tr["net_return_pct"] = net_ret
            tr["cost_drag_pct"] = (gross_ret - net_ret) if (gross_ret is not None and net_ret is not None) else None
            tr["exit_price_adj"] = exit_raw_base * exit_scale
            tr["exit_price_raw"] = exit_raw_base
            tr["exit_exec_price_raw"] = sell["exec_price"]
            tr["exit_shares"] = pos["shares"]
            tr["sell_fee_yuan"] = sell["fee_yuan"]
            tr["sell_commission_yuan"] = sell["commission"]
            tr["sell_transfer_fee_yuan"] = sell["transfer"]
            tr["sell_stamp_duty_yuan"] = sell["stamp"]
            tr["sell_slippage_yuan"] = sell["slippage_cost"]
            tr["sell_proceeds_yuan"] = sell["proceeds"]
            tr["sell_slippage_clamped"] = sell["slippage_clamped_to_limit"]
            tr["sell_fee_pct"] = sell["effective_fee_rate"] * 100.0
            tr["dividends_yuan"] = dividends
            tr["rights_paid_yuan"] = rights_paid
            tr["rights_skipped"] = bool(pos.get("rights_skipped"))
            tr["rights_skipped_count"] = int(pos.get("rights_skipped_count", 0))
            tr["corporate_action_events"] = int(pos.get("corporate_action_events", 0))
            tr["total_cost_yuan"] = (pos["buy_fee_yuan"] + sell["fee_yuan"]
                                     + pos["buy_slippage_yuan"] + sell["slippage_cost"])
            tr["cost_rule_status"] = (sell["components"].get("fee_rule", {})
                                      .get("rule_status", "unknown"))
            tr["fee_stamp_rule_id"] = sell["components"].get("fee_rule", {}).get("stamp_rule_id", tr.get("fee_stamp_rule_id"))
            tr["fee_transfer_rule_id"] = sell["components"].get("fee_rule", {}).get("transfer_rule_id", tr.get("fee_transfer_rule_id"))
            tr["defer_suspension"] = pos["defer_suspension"]
            tr["defer_limit_down"] = pos["defer_limit_down"]
            tr["limit_policy"] = limit_policy_mode
            tr["reconcile_buy_residual"] = (pos["budget"] - (
                pos["entry_shares"] * pos["entry_raw_open"] + pos["buy_slippage_yuan"]
                + pos["buy_fee_yuan"]))
            tr["reconcile_sell_residual"] = (sell["proceeds"] - (
                sell["gross"] - sell["fee_yuan"]))
            trades.append(tr)
            del positions[symbol]

        # ---- Mark to market at close (all open positions incl. new entries) ----
        pos_value = 0.0
        for pos in positions.values():
            sd = pos["sd"]
            close_idx = sd.index(d)
            if close_idx >= 0:
                pos["last_raw_price"] = float(sd.close_raw[close_idx]) / 100.0
                pos["last_date"] = d
            pos_value += pos["shares"] * pos["last_raw_price"]
        nav = cash + pos_value
        if cash < -1e-9 or nav < -1e-9:
            raise AssertionError(f"invalid NAV accounting cash={cash} nav={nav} date={d}")
        nav_rows.append(dict(date=d, nav=float(nav), cash=float(cash),
                             position_value=float(pos_value),
                             open_positions=len(positions),
                             preopen_nav=snapshot["nav_open"],
                             stage="preopen->open->close"))

    # ---- Pending positions at window end: keep marked, explicit status ----
    end_pos = cal_pos[int(cal_window[-1])]
    for symbol, pos in list(positions.items()):
        tr = pos["trade"]
        last_price = pos["last_raw_price"]
        dividends = pos["dividends"]
        rights_paid = pos["rights_paid"]
        entry_value = pos["entry_shares"] * pos["entry_raw_open"]
        _, _, slip_pending = _cost_params(cost, pos["last_date"])
        gross_pending_exec = pos["shares"] * last_price * (1.0 - slip_pending)
        if min_commission_yuan is not None:
            fee_pending = _sell_fee_yuan(gross_pending_exec, cost,
                                         pos["last_date"], min_commission_yuan)
        else:
            _, sell_fee_pending, _ = _cost_params(cost, pos["last_date"])
            fee_pending = gross_pending_exec * sell_fee_pending
        net_pending = gross_pending_exec - fee_pending
        net_mtm = ((net_pending + dividends - rights_paid) / pos["budget"] - 1.0) * 100.0 \
            if pos["budget"] > 0 else None
        gross_mtm = (((pos["shares"] * last_price + dividends - rights_paid) / entry_value - 1.0) * 100.0
                     if entry_value > 0 else None)
        tr["exit_date"] = None
        tr["status"] = "待退出"
        reasons = []
        if pos["defer_suspension"]:
            reasons.append("suspension")
        if pos["defer_limit_down"]:
            reasons.append("limit_down")
        tr["reason"] = "截止日待退出" + (":" + ",".join(reasons) if reasons else "")
        tr["defer_days"] = max(0, end_pos - pos["target_pos"])
        tr["holding_days"] = end_pos - pos["entry_pos"] + 1
        tr["gross_return_pct"] = gross_mtm
        tr["net_return_pct"] = None
        tr["pending_mtm_pct"] = net_mtm
        tr["cost_drag_pct"] = None
        tr["pending_net_proceeds_yuan"] = net_pending
        tr["dividends_yuan"] = dividends
        tr["rights_paid_yuan"] = rights_paid
        tr["rights_skipped"] = bool(pos.get("rights_skipped"))
        tr["rights_skipped_count"] = int(pos.get("rights_skipped_count", 0))
        tr["corporate_action_events"] = int(pos.get("corporate_action_events", 0))
        tr["sell_fee_pending_yuan"] = fee_pending
        tr["defer_suspension"] = pos["defer_suspension"]
        tr["defer_limit_down"] = pos["defer_limit_down"]
        tr["limit_policy"] = limit_policy_mode
        trades.append(tr)

    return trades, nav_rows
