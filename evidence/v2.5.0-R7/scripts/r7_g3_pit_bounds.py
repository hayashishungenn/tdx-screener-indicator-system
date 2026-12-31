"""R7 G3: daily PIT eligibility coverage matrix and delisting/missing-data bounds.

All database access is read-only (SQLite URI mode=ro + PRAGMA query_only=ON).
Missing historical fields are reported as insufficient evidence, never backfilled.
"""
import bisect
import csv
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "research" / "weekly"))

from r7_common import DB_PATH, EVID, R6, ROOT, now, read_json, sha256_file, write_json
from pit import known_financial_date, parse_f314_date

START_DATE = 20160101
ASOF = 20261228
YEARS = list(range(2016, 2027))


def fmt_pct(num, den):
    return round(100.0 * float(num) / float(den), 2) if den else None


def load_csv(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def main():
    t_start = time.time()
    st_before = DB_PATH.stat()
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    out = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="Research Only / HOLD",
        database=dict(path=str(DB_PATH), bytes=st_before.st_size,
                      mtime_epoch=st_before.st_mtime,
                      query_only=int(con.execute("PRAGMA query_only").fetchone()[0])),
    )

    # ---------- schema field presence search ----------
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    schema_cols = {}
    for t in tables:
        schema_cols[t] = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
    field_search_terms = ("st_", "is_st", "risk_warn", "risk_warning", "margin",
                          "rzrq", "rongzi", "free_float", "circulat", "delist")
    field_search_hits = []
    for t, cols in schema_cols.items():
        for c in cols:
            low = c.lower()
            if any(term in low for term in field_search_terms):
                field_search_hits.append(dict(table=t, column=c))
    out["schema_field_search"] = dict(
        terms=list(field_search_terms),
        hits=field_search_hits,
        note="搜索仅用于确认历史逐日ST/两融/自由流通/退市状态字段是否存在于库表元数据；未命中不等于一定不存在于其他非结构化字段",
    )

    # ---------- load stock master, calendar, daily aggregates ----------
    t0 = time.time()
    stocks = [dict(
        symbol=str(r[0]), code=str(r[1] or ""), name=str(r[2] or ""),
        board=str(r[3] or ""), active_status=str(r[4] or ""),
        list_date=int(r[5]) if r[5] is not None else None,
        first_date=int(r[6]) if r[6] is not None else None,
        last_date=int(r[7]) if r[7] is not None else None,
        bar_count=int(r[8]) if r[8] is not None else None,
    ) for r in con.execute(
        "SELECT symbol,code,name,board,active_status,list_date,first_date,last_date,bar_count FROM stocks")]
    stock_load_sec = round(time.time() - t0, 3)
    active_status_counts = {}
    board_counts = {}
    for s in stocks:
        active_status_counts[s["active_status"]] = active_status_counts.get(s["active_status"], 0) + 1
        board_counts[s["board"]] = board_counts.get(s["board"], 0) + 1
    current_st_names = [s for s in stocks
                        if s["active_status"] == "active"
                        and ("ST" in s["name"].upper() or "退" in s["name"])]
    observed = [s for s in stocks
                if s["active_status"] != "new_no_bars"
                and s["first_date"] and s["last_date"]
                and s["last_date"] >= START_DATE and s["first_date"] <= ASOF]
    delisted = [s for s in stocks if s["active_status"] == "delisted"]
    delisted_symbols = {s["symbol"] for s in delisted}

    td = [int(r[0]) for r in con.execute(
        "SELECT date FROM trading_calendar WHERE is_trading=1 AND date BETWEEN ? AND ? ORDER BY date",
        (START_DATE, ASOF))]
    t0 = time.time()
    daily_raw = con.execute("""
        SELECT date, COUNT(*) AS rows, COUNT(DISTINCT symbol) AS symbols,
               SUM(CASE WHEN volume_shares>0 THEN 1 ELSE 0 END) AS positive_bars,
               COUNT(DISTINCT CASE WHEN volume_shares>0 THEN symbol END) AS positive_symbols,
               COUNT(DISTINCT CASE WHEN volume_shares<=0 THEN symbol END) AS zero_volume_symbols,
               SUM(CASE WHEN volume_shares<=0 THEN 1 ELSE 0 END) AS zero_volume_bars
        FROM daily_prices WHERE date BETWEEN ? AND ?
        GROUP BY date ORDER BY date
    """, (START_DATE, ASOF)).fetchall()
    daily_agg_sec = round(time.time() - t0, 3)
    daily_map = {int(r[0]): dict(
        rows=int(r[1]), symbols=int(r[2]), positive_bars=int(r[3] or 0),
        positive_symbols=int(r[4] or 0), zero_volume_symbols=int(r[5] or 0),
        zero_volume_bars=int(r[6] or 0)) for r in daily_raw}

    # expected listed symbols per trading day from stock first/last bar span
    n_days = len(td)
    expected_events = [0] * (n_days + 1)
    delisted_events = [0] * (n_days + 1)
    for s in observed:
        i0 = bisect.bisect_left(td, s["first_date"])
        i1 = bisect.bisect_right(td, s["last_date"])
        if i0 < i1:
            expected_events[i0] += 1
            expected_events[i1] -= 1
            if s["active_status"] == "delisted":
                delisted_events[i0] += 1
                delisted_events[i1] -= 1
    expected_by_day, delisted_expected_by_day = {}, {}
    cur = cur_d = 0
    for i, d in enumerate(td):
        cur += expected_events[i]
        cur_d += delisted_events[i]
        expected_by_day[d] = cur
        delisted_expected_by_day[d] = cur_d

    daily_rows = []
    for d in td:
        agg = daily_map.get(d, dict(rows=0, symbols=0, positive_bars=0,
                                    positive_symbols=0, zero_volume_symbols=0,
                                    zero_volume_bars=0))
        exp = expected_by_day[d]
        missing_symbols = max(0, exp - agg["symbols"])
        suspended_est = max(0, exp - agg["positive_symbols"])
        daily_rows.append(dict(
            date=d, expected_listed_symbols=exp,
            delisted_expected_symbols=delisted_expected_by_day[d],
            bar_symbols=agg["symbols"], positive_symbols=agg["positive_symbols"],
            missing_bar_symbols=missing_symbols,
            zero_volume_symbols=agg["zero_volume_symbols"],
            zero_volume_bars=agg["zero_volume_bars"],
            suspended_symbols_est=suspended_est,
            bar_coverage_pct=fmt_pct(agg["symbols"], exp),
            tradable_coverage_pct=fmt_pct(agg["positive_symbols"], exp),
        ))
    with open(EVID / "g3_pit_daily_coverage.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(daily_rows[0].keys()))
        w.writeheader()
        w.writerows(daily_rows)

    # ---------- observed symbol-years ----------
    year_start = {y: int(f"{y}0101") for y in YEARS}
    year_end = {y: (ASOF if y == 2026 else int(f"{y}1231")) for y in YEARS}
    obs_years = {}
    for s in observed:
        ys = set()
        for y in YEARS:
            if s["first_date"] <= year_end[y] and s["last_date"] >= year_start[y]:
                ys.add(y)
        if ys:
            obs_years[s["symbol"]] = ys

    # ---------- financials PIT coverage ----------
    fin_rows = con.execute(
        "SELECT symbol,report_date,avail_date,f314,f242,f239,f264 FROM financials "
        "WHERE avail_date>0 AND report_date<=? ORDER BY symbol,report_date", (ASOF,)).fetchall()
    fin_by_symbol = {}
    for symbol, report_date, avail_date, f314, f242, f239, f264 in fin_rows:
        ann = parse_f314_date(f314, report_date)
        known = known_financial_date(avail_date, ann)
        if known is None:
            continue
        fin_by_symbol.setdefault(str(symbol), []).append(dict(
            report_date=int(report_date), known=int(known),
            f242=float(f242) if f242 is not None else None,
            f239=float(f239) if f239 is not None else None,
            f264=float(f264) if f264 is not None else None,
        ))
    for recs in fin_by_symbol.values():
        recs.sort(key=lambda r: (r["known"], r["report_date"]))
    fin_cov = {y: dict(any_visible=0, f242_pos=0, f239_pos=0, f264_pos=0,
                       f242_missing=0, f239_missing=0, f264_missing=0) for y in YEARS}
    delisted_fin = {y: dict(any_visible=0, f242_pos=0, f239_pos=0, f264_pos=0) for y in YEARS}
    for symbol, ys in obs_years.items():
        recs = fin_by_symbol.get(symbol, [])
        is_del = symbol in delisted_symbols
        for y in ys:
            ye = year_end[y]
            vis = [r for r in recs if r["known"] <= ye]
            if vis:
                latest = max(vis, key=lambda r: (r["report_date"], r["known"]))
                fin_cov[y]["any_visible"] += 1
                ok242 = latest["f242"] is not None and latest["f242"] > 0
                ok239 = latest["f239"] is not None and latest["f239"] > 0
                ok264 = latest["f264"] is not None and latest["f264"] > 0
                fin_cov[y]["f242_pos"] += int(ok242)
                fin_cov[y]["f239_pos"] += int(ok239)
                fin_cov[y]["f264_pos"] += int(ok264)
                fin_cov[y]["f242_missing"] += int(not ok242)
                fin_cov[y]["f239_missing"] += int(not ok239)
                fin_cov[y]["f264_missing"] += int(not ok264)
                if is_del:
                    delisted_fin[y]["any_visible"] += 1
                    delisted_fin[y]["f242_pos"] += int(ok242)
                    delisted_fin[y]["f239_pos"] += int(ok239)
                    delisted_fin[y]["f264_pos"] += int(ok264)
            else:
                fin_cov[y]["f242_missing"] += 1
                fin_cov[y]["f239_missing"] += 1
                fin_cov[y]["f264_missing"] += 1

    # ---------- share capital PIT coverage (gbbq effective date as default PIT) ----------
    sc_rows = con.execute(
        "SELECT symbol,date,float_a_shares,total_shares,source FROM share_capital WHERE date<=?",
        (ASOF,)).fetchall()
    sc_sources = {}
    gbbq_dates = {}
    gpcw_symbols = set()
    for symbol, date, float_shares, total_shares, source in sc_rows:
        src = str(source or "gbbq")
        sc_sources[src] = sc_sources.get(src, 0) + 1
        if src == "gbbq" and float_shares is not None and float(float_shares) > 0:
            gbbq_dates.setdefault(str(symbol), []).append(int(date))
        elif src == "gpcw" and float_shares is not None and float(float_shares) > 0:
            gpcw_symbols.add(str(symbol))
    for k in gbbq_dates:
        gbbq_dates[k].sort()
    sc_cov = {y: dict(gbbq_any=0, gbbq_updated_in_year=0, gbbq_missing=0,
                      gpcw_any=0) for y in YEARS}
    delisted_sc = {y: dict(gbbq_any=0, gbbq_updated_in_year=0, total=0) for y in YEARS}
    for symbol, ys in obs_years.items():
        dates = gbbq_dates.get(symbol, [])
        is_del = symbol in delisted_symbols
        for y in ys:
            ye, ys_ = year_end[y], year_start[y]
            any_prior = bool(dates and dates[0] <= ye)
            updated = any(ys_ <= d <= ye for d in dates)
            sc_cov[y]["gbbq_any"] += int(any_prior)
            sc_cov[y]["gbbq_updated_in_year"] += int(updated)
            sc_cov[y]["gbbq_missing"] += int(not any_prior)
            sc_cov[y]["gpcw_any"] += int(symbol in gpcw_symbols)
            if is_del:
                delisted_sc[y]["total"] += 1
                delisted_sc[y]["gbbq_any"] += int(any_prior)
                delisted_sc[y]["gbbq_updated_in_year"] += int(updated)

    # ---------- per-year summary + coverage matrix ----------
    by_year = {}
    for y in YEARS:
        days = [r for r in daily_rows if str(r["date"]).startswith(str(y))]
        n = len(days)
        obs_n = sum(1 for s, ys in obs_years.items() if y in ys)
        del_obs_n = sum(1 for s in delisted if y in obs_years.get(s["symbol"], set()))
        suspended_days = sum(r["suspended_symbols_est"] for r in days)
        zero_bars = sum(r["zero_volume_bars"] for r in days)
        avg_seq_cov = round(sum(r["bar_coverage_pct"] or 0 for r in days) / n, 2) if n else None
        avg_trd_cov = round(sum(r["tradable_coverage_pct"] or 0 for r in days) / n, 2) if n else None
        fin = fin_cov[y]
        sc = sc_cov[y]
        row = dict(
            year=y, year_start=year_start[y], year_end=year_end[y],
            trading_days=n, observed_symbols=obs_n,
            delisted_observed_symbols=del_obs_n,
            delisted_share_of_observed_pct=fmt_pct(del_obs_n, obs_n),
            st_pit_coverage_pct=0.0, st_status="unknown_missing_field",
            margin_pit_coverage_pct=0.0, margin_status="missing_field",
            free_float_pit_coverage_pct=0.0, free_float_status="missing_field",
            float_a_gbbq_any_pct=fmt_pct(sc["gbbq_any"], obs_n),
            float_a_gbbq_updated_in_year_pct=fmt_pct(sc["gbbq_updated_in_year"], obs_n),
            float_a_gpcw_any_pct=fmt_pct(sc["gpcw_any"], obs_n),
            delisted_float_a_gbbq_any_pct=fmt_pct(delisted_sc[y]["gbbq_any"], delisted_sc[y]["total"]),
            fin_any_visible_pct=fmt_pct(fin["any_visible"], obs_n),
            fin_f242_positive_pct=fmt_pct(fin["f242_pos"], obs_n),
            fin_f239_positive_pct=fmt_pct(fin["f239_pos"], obs_n),
            fin_f264_positive_pct=fmt_pct(fin["f264_pos"], obs_n),
            delisted_fin_any_visible_pct=fmt_pct(
                delisted_fin[y]["any_visible"], del_obs_n),
            delisted_fin_f242_positive_pct=fmt_pct(
                delisted_fin[y]["f242_pos"], del_obs_n),
            bar_coverage_avg_pct=avg_seq_cov,
            tradable_coverage_avg_pct=avg_trd_cov,
            suspended_symbol_days_est=suspended_days,
            zero_volume_bars=zero_bars,
            delisted_status_source="current_snapshot_plus_last_bar_proxy",
        )
        by_year[y] = row
    with open(EVID / "g3_pit_coverage_by_year.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(by_year[YEARS[0]].keys()))
        w.writeheader()
        w.writerows([by_year[y] for y in YEARS])

    # ---------- delisting / missing-data bounds (T07) ----------
    run_pat = R6 / "runs" / "real_20261228_patched"
    rec_rows = load_csv(run_pat / "delisting_recovery_sensitivity.csv")
    summary_rows = load_csv(run_pat / "summary_by_strategy_scope_window_cost_regime.csv")
    funnel_rows = load_csv(run_pat / "delisted_filter_funnel.csv")
    funnel_summary = read_json(run_pat / "delisted_filter_funnel_summary.json")
    coverage_r6 = read_json(run_pat / "coverage.json")

    def summary_lookup(variant):
        for r in summary_rows:
            if (r.get("variant_key") == variant and r.get("window") == "full_2016_2026"
                    and r.get("cost_scenario") == "baseline" and r.get("regime") == "all"
                    and str(r.get("capacity")) == "5" and r.get("limit_policy") == "optimistic"):
                return r
        return None

    rec_pivot = {}
    for r in rec_rows:
        rec_pivot.setdefault(r["variant_key"], {})[r["delisting_recovery_rate"]] = r
    bound_rows = []
    for variant in sorted(rec_pivot):
        piv = rec_pivot[variant]
        up = piv.get("1.0", {})
        mid = piv.get("0.5", {})
        lo = piv.get("0.0", {})
        base = summary_lookup(variant) or {}
        # "excluded" peer where available: *_price_only_active for *_price_only_all
        peer_key = None
        peer = None
        if variant.endswith("_price_only_all"):
            peer_key = variant[:-len("_all")] + "_active"
            peer = summary_lookup(peer_key)
        else:
            peer = summary_lookup(variant)  # baseline variant includes its own filter behavior
        def f(v):
            return float(v) if v not in (None, "") else None
        up_nav, lo_nav = f(up.get("nav_total_return_pct")), f(lo.get("nav_total_return_pct"))
        bound_rows.append(dict(
            variant_key=variant, strategy=up.get("strategy"), scope=up.get("scope"),
            delisting_forced_exits=up.get("delisting_forced_exits"),
            delisted_completed=up.get("delisted_completed"),
            upper_bound_1_0_net_mean_pct=f(up.get("net_mean_pct")),
            upper_bound_1_0_nav_total_pct=up_nav,
            mid_bound_0_5_net_mean_pct=f(mid.get("net_mean_pct")),
            mid_bound_0_5_nav_total_pct=f(mid.get("nav_total_return_pct")),
            lower_bound_0_0_net_mean_pct=f(lo.get("net_mean_pct")),
            lower_bound_0_0_nav_total_pct=lo_nav,
            nav_range_pct=round(up_nav - lo_nav, 4) if up_nav is not None and lo_nav is not None else None,
            net_mean_range_pct=(round(f(up.get("net_mean_pct")) - f(lo.get("net_mean_pct")), 4)
                                if f(up.get("net_mean_pct")) is not None and f(lo.get("net_mean_pct")) is not None else None),
            excluded_peer_variant=peer_key,
            excluded_peer_nav_total_pct=f((peer or {}).get("nav_total_return_pct")),
            excluded_peer_net_mean_pct=f((peer or {}).get("net_mean_pct")),
            excluded_peer_completed=f((peer or {}).get("completed_trades")),
            excluded_peer_signals=f((peer or {}).get("signals")),
            note="上界=回收率1.0按最后可用成交价；下界=回收率0.5/0.0严苛折价或归零；excluded peer 仅作为剔除样本/过滤后对照，不等同无偏估计",
        ))
    with open(EVID / "g3_delisting_bounds.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(bound_rows[0].keys()))
        w.writeheader()
        w.writerows(bound_rows)

    # funnel final retention summary
    funnel_final = []
    for r in funnel_rows:
        if str(r.get("stage_order")) == "4":
            funnel_final.append(dict(
                strategy=r.get("strategy"), scope=r.get("scope"),
                active_retention_pct_of_core=float(r.get("active_retention_pct_of_core") or 0),
                delisted_retention_pct_of_core=float(r.get("delisted_retention_pct_of_core") or 0),
                implicit_survivorship_warning=r.get("implicit_survivorship_warning"),
            ))

    missing_fields = [
        dict(field="historical_daily_ST_status", required_by="T06/G3",
             source_available=False, coverage_pct=0.0, status="insufficient_evidence",
             note="本地库无历史逐日ST/简称变更表；禁止用2026现名倒填历史；当前现名ST仅作快照披露"),
        dict(field="historical_daily_margin_eligibility", required_by="T06/G3",
             source_available=False, coverage_pct=0.0, status="insufficient_evidence",
             note="本地库无历史逐日官方两融资格表；仅XG3固定样本20261218单日快照（R6记录）"),
        dict(field="historical_free_float_shares_FINANCE46", required_by="T06/G3",
             source_available=False, coverage_pct=0.0, status="insufficient_evidence",
             note="FINANCE(46) 自由流通股本历史缺失；share_capital.float_a_shares 为流通A股口径代理，非自由流通"),
        dict(field="delisted_historical_fundamentals", required_by="T06/T07",
             source_available="partial", coverage_pct=None, status="insufficient_evidence",
             note="退市股 gbbq/f242/f239/f264 覆盖极低；见 delisted_* 字段及漏斗告警"),
        dict(field="historical_delisting_announcement_date", required_by="T06/T07",
             source_available="proxy_only", coverage_pct=None, status="insufficient_evidence",
             note="仅有当前 active_status 与最后K线日代理，无逐日历史退市状态时间线"),
    ]

    out.update(
        T06_pit_coverage=dict(
            start_date=START_DATE, asof=ASOF, years=YEARS,
            stocks_total=len(stocks), observed_symbols=len(observed),
            delisted_total=len(delisted),
            active_status_counts=active_status_counts, board_counts=board_counts,
            current_st_name_snapshot_active_symbols=len(current_st_names),
            current_st_name_snapshot_note="仅当前名称快照，禁止用于历史资格判定或回填",
            schema_field_search=out["schema_field_search"],
            share_capital_sources=sc_sources,
            gpcw_positive_symbols=len(gpcw_symbols),
            by_year=by_year,
            daily_rows=len(daily_rows),
            daily_first_date=daily_rows[0]["date"] if daily_rows else None,
            daily_last_date=daily_rows[-1]["date"] if daily_rows else None,
            missing_fields=missing_fields,
            query_timing_sec=dict(stock_load=stock_load_sec, daily_aggregate=daily_agg_sec),
            notes=[
                "逐日资格表按当日及之前已知字段统计；ST/两融/自由流通缺失标记证据不足",
                "float_a_gbbq_any_pct 使用 source='gbbq' 且 float_a_shares>0 且 date<=年末的生效记录作为PIT代理",
                "财务字段按 avail_date/f314 保守可见日 known=max(avail,ann) 并以最新可见报告统计",
                "停牌代理=预期上市标的(首末K线区间)-当日有正成交量标的；缺失K线单独计数；不区分停牌原因",
            ],
        ),
        T07_delisting_bounds=dict(
            source_outputs=[str((run_pat / n).relative_to(ROOT)).replace("\\", "/")
                            for n in ("delisting_recovery_sensitivity.csv",
                                      "delisted_filter_funnel.csv", "delisted_filter_funnel_summary.json",
                                      "coverage.json")],
            bounds=bound_rows,
            funnel_final_stage=funnel_final,
            r6_coverage_delisted=dict(
                delisted_total=coverage_r6.get("delisted_total"),
                gbbq_positive_symbols=coverage_r6.get("delisted_gbbq_positive_symbols"),
                gbbq_positive_coverage=coverage_r6.get("delisted_gbbq_positive_coverage"),
                f242_positive_symbols=coverage_r6.get("delisted_f242_positive_symbols"),
                f242_positive_coverage=coverage_r6.get("delisted_f242_positive_coverage"),
                f239_positive_symbols=coverage_r6.get("delisted_f239_positive_symbols"),
                f264_positive_symbols=coverage_r6.get("delisted_f264_positive_symbols"),
                f239_f264_both_symbols=coverage_r6.get("delisted_f239_f264_both_symbols"),
            ),
            missing_sample_disclosure=dict(
                delisted_total=len(delisted),
                missing_note="退市股基本面与股本缺口严重；任何仅含在市股或经基本面过滤的变体不得作为无偏点估计",
            ),
            status="INSUFFICIENT_EVIDENCE_HOLD",
        ),
    )

    # verify DB unchanged at script end
    st_after = DB_PATH.stat()
    con.close()
    out["database"]["stat_after"] = dict(
        bytes=st_after.st_size, mtime_epoch=st_after.st_mtime,
        unchanged=(st_after.st_size == st_before.st_size
                   and abs(st_after.st_mtime - st_before.st_mtime) < 1e-6))
    out["elapsed_sec"] = round(time.time() - t_start, 2)

    # ---------- gate ----------
    fail_closed = not (
        out["database"].get("query_only") == 1
        and out["database"]["stat_after"]["unchanged"]
        and len(daily_rows) > 1000
        and len(bound_rows) > 0
        and any(v["observed_symbols"] > 0 for v in by_year.values()))
    out["gate"] = dict(
        gate_id="G3",
        status="FAIL_CLOSED" if fail_closed else "INSUFFICIENT_EVIDENCE_HOLD",
        fail_closed_triggered=bool(fail_closed),
        hold_reasons=[
            "历史逐日ST状态缺失（0% PIT覆盖）",
            "历史逐日官方两融资格缺失（0% PIT覆盖）",
            "历史自由流通股本缺失（0% PIT覆盖；仅有流通A股代理）",
            "退市股历史基本面/股本覆盖极低（见 coverage 与漏斗）",
            "退市历史状态无官方时间线，仅当前快照+末K线日代理",
        ],
        note="逐日覆盖率与退市上下界已产出；历史缺口按证据不足如实标注，整体维持HOLD/Research Only，不回填、不隐式剔除",
    )
    write_json(EVID / "g3_pit_coverage.json", out)

    print("G3 written:", EVID / "g3_pit_coverage.json")
    print("G3 status:", out["gate"]["status"])
    print("Stocks:", len(stocks), "observed:", len(observed), "delisted:", len(delisted),
          "current ST snapshot:", len(current_st_names))
    print("Daily rows:", len(daily_rows), "timing sec:", stock_load_sec, daily_agg_sec)
    print("2026 coverage:", {k: by_year[2026][k] for k in (
        "observed_symbols", "float_a_gbbq_any_pct", "fin_any_visible_pct",
        "bar_coverage_avg_pct", "tradable_coverage_avg_pct")})
    print("Bound rows:", len(bound_rows), "funnel final:", len(funnel_final))
    print("DB unchanged:", out["database"]["stat_after"]["unchanged"], "elapsed:", out["elapsed_sec"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
