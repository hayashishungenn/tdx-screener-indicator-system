"""v2.5.0-R6 research CLI (Research Only / HOLD; read-only SQLite access).

Usage:
  python -B research_cli.py --db <readonly.db> --asof 20261228 \
      --config <config.json> --out <new-output-dir> \
      [--freeze-manifest <manifest.json>] [--trace-out <trace.json>]

Exit-code contract:
  0  normal completion (all gates produced)
  2  config validation failure (CONFIG_INVALID_*)
  3  database read-only/open failure (DB_READONLY_OPEN_FAILED / DB_MUTATED)
  4  frozen hash mismatch (FROZEN_HASH_MISMATCH; manifest or production formulas)
  5  prefix-truncation trace mismatch (PREFIX_TRUNCATION_MISMATCH; when checked externally)
  6  regression assertion failure (REGRESSION_ASSERTION_FAILED)
  1  other explicit failure (e.g. output directory refusal)

The CLI never writes to the source DB (SQLite URI mode=ro + PRAGMA query_only=ON),
refuses to overwrite a non-empty output directory, and writes aggregate outputs
that contain no stock codes or raw quotes.  Production formulas are read from
the repository root and verified against frozen SHA-256 hashes.
"""
import argparse
import hashlib
import json
import platform
import sqlite3
import sys
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.backtest.config import (FROZEN_FORMULA_HASHES,  # noqa: E402
                                      canonical_sha256, load_config,
                                      portfolio_settings)
from research.backtest.data import connect_ro  # noqa: E402
from research.backtest.diagnostics import (  # noqa: E402
    bootstrap_block_length_sensitivity, experiment_registry,
    multiple_testing_summary, xg3_capital_scenarios,
    xg3_trade_breakdown, delisting_recovery_sensitivity,
    min_commission_rows, real_capital_scenarios)
from research.backtest.metrics import regime_map  # noqa: E402
from research.backtest.portfolio import run_portfolio  # noqa: E402
from research.backtest.rules import build_rule_registry  # noqa: E402
from research.backtest.runner import (  # noqa: E402
    _portfolio_settings, accumulate_filter_funnel, evaluate_all,
    evaluate_walk_forward, evaluate_xg3_fixed, limit_policy_sensitivity,
    load_xg3_sample, scan_all, signal_count_rows, write_csv,
    xg4_subtrigger_diagnostics)
from research.backtest.strategy_matrix import run_strategy_matrix  # noqa: E402
from research.backtest.walkforward import annual_performance  # noqa: E402

EXIT_OK = 0
EXIT_GENERAL = 1
EXIT_CONFIG = 2
EXIT_DB = 3
EXIT_FREEZE = 4
EXIT_TRUNCATION = 5
EXIT_REGRESSION = 6


class CliError(Exception):
    def __init__(self, error_code, exit_code, message, detail=None):
        super().__init__(message)
        self.error_code = error_code
        self.exit_code = int(exit_code)
        self.message = message
        self.detail = detail or {}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="R6 research CLI (Research Only / HOLD)")
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--asof", type=int, default=None)
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--skip-xg3", action="store_true")
    p.add_argument("--freeze-manifest", type=Path, default=None)
    p.add_argument("--trace-out", type=Path, default=None)
    return p.parse_args(argv)


def validate_config(config):
    errors = []
    if not isinstance(config, dict):
        raise CliError("CONFIG_INVALID_ROOT", EXIT_CONFIG, "config root must be an object")
    windows = config.get("windows")
    if not isinstance(windows, dict) or not windows:
        errors.append("windows must be a non-empty mapping")
    else:
        for name, span in windows.items():
            if not str(name).strip():
                errors.append("window name must not be empty")
            if (not isinstance(span, (list, tuple)) or len(span) != 2
                    or any(isinstance(x, bool) or not isinstance(x, int) for x in span)):
                errors.append(f"window {name!r} must be [start_yyyymmdd, end_yyyymmdd] integers")
                continue
            if span[0] <= 0 or span[1] <= 0 or span[0] > span[1]:
                errors.append(f"window {name!r} has invalid range {span}")
    capacities = config.get("capacities")
    if (not isinstance(capacities, list) or not capacities
            or any(isinstance(x, bool) or not isinstance(x, int) or x <= 0 for x in capacities)):
        errors.append("capacities must be a non-empty list of positive integers")
    if isinstance(config.get("default_capacity"), bool) or not isinstance(config.get("default_capacity"), int) \
            or config.get("default_capacity", 0) <= 0:
        errors.append("default_capacity must be a positive integer")
    costs = config.get("cost_scenarios")
    if not isinstance(costs, dict) or not costs:
        errors.append("cost_scenarios must be a non-empty mapping")
    else:
        for cname, c in costs.items():
            if not isinstance(c, dict):
                errors.append(f"cost scenario {cname!r} must be an object")
                continue
            for key in ("buy_fee_pct", "sell_fee_pct", "roundtrip_fee_pct",
                        "buy_commission_pct", "sell_commission_pct", "slippage_one_way_bps"):
                if key in c:
                    try:
                        float(c[key])
                    except (TypeError, ValueError):
                        errors.append(f"cost scenario {cname!r}.{key} must be numeric")
    for key in ("holding_days", "xg3_holding_days", "purge_days", "embargo_days", "max_defer_days"):
        val = config.get(key)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            errors.append(f"{key} must be a non-negative integer")
    if config.get("holding_days", 1) <= 0:
        errors.append("holding_days must be positive")
    rate = config.get("delisting_recovery_rate", 1.0)
    try:
        if not (0.0 <= float(rate) <= 1.0):
            errors.append("delisting_recovery_rate must be within [0,1]")
    except (TypeError, ValueError):
        errors.append("delisting_recovery_rate must be numeric")
    lot = (config.get("portfolio_allocation") or {}).get("lot_size")
    if lot is not None and (isinstance(lot, bool) or not isinstance(lot, int) or lot <= 0):
        errors.append("portfolio_allocation.lot_size must be null or a positive integer")
    boot = config.get("bootstrap") or {}
    if boot:
        bl = boot.get("block_length", "ppw_optimal")
        if isinstance(bl, (int, float)) and not isinstance(bl, bool):
            if int(bl) <= 0:
                errors.append("bootstrap.block_length must be positive")
        elif not isinstance(bl, str):
            errors.append("bootstrap.block_length must be a positive integer or 'ppw_optimal'")
        if int(boot.get("resamples", 1)) <= 0:
            errors.append("bootstrap.resamples must be positive")
    wf = config.get("walk_forward") or {}
    if wf.get("enabled"):
        for key in ("train_days", "valid_days", "test_days", "step_days"):
            val = wf.get(key)
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                errors.append(f"walk_forward.{key} must be a positive integer")
        modes = wf.get("modes") or []
        if not modes or any(m not in ("rolling", "expanding") for m in modes):
            errors.append("walk_forward.modes must be subset of ['rolling','expanding']")
        cap = wf.get("max_folds_per_mode")
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0):
            errors.append("walk_forward.max_folds_per_mode must be null or a positive integer")
    assertions = config.get("assertions") or {}
    if assertions.get("xg4_price_only_zero_fundamentals") is False:
        errors.append("assertions.xg4_price_only_zero_fundamentals must not be false")
    if assertions.get("no_current_st_historical_filter") is False:
        errors.append("assertions.no_current_st_historical_filter must not be false")
    if config.get("start_date", 0) <= 0 or config.get("lookback_start", 0) <= 0:
        errors.append("start_date/lookback_start must be positive YYYYMMDD integers")
    if config.get("asof", 0) <= 0:
        errors.append("asof must be a positive YYYYMMDD integer")
    if errors:
        code = "CONFIG_INVALID_WINDOW" if any(e.startswith("window") or e.startswith("windows") for e in errors) \
            else "CONFIG_INVALID"
        raise CliError(code, EXIT_CONFIG, "configuration validation failed", {"errors": errors})


def verify_frozen_formulas(config):
    expected_map = config.get("frozen_formula_hashes") or FROZEN_FORMULA_HASHES
    if isinstance(expected_map, dict) and "files" in expected_map:
        expected_map = expected_map["files"]
    checked = []
    mismatches = []
    for rel, expected in expected_map.items():
        p = Path(rel)
        if not p.is_absolute():
            p = REPO_ROOT / p
        if not p.exists():
            mismatches.append(dict(path=str(p), expected=expected, actual=None, reason="missing"))
            continue
        actual = sha256_file(p)
        checked.append(dict(path=str(p), expected=expected, actual=actual,
                            ok=actual.lower() == str(expected).lower()))
        if actual.lower() != str(expected).lower():
            mismatches.append(dict(path=str(p), expected=expected, actual=actual,
                                   reason="hash_mismatch"))
    if mismatches:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen production formula hash mismatch", {"mismatches": mismatches})
    return dict(checked=checked, count=len(checked))


def check_freeze_manifest(manifest_path):
    path = Path(manifest_path)
    if not path.exists():
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest not found", {"manifest": str(path)})
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest is not valid JSON", {"error": str(exc)})
    base = manifest.get("base")
    base_path = Path(base) if base else REPO_ROOT
    if not base_path.is_absolute():
        base_path = (REPO_ROOT / base_path).resolve()
    entries = []
    if isinstance(manifest.get("files"), list):
        for item in manifest["files"]:
            if isinstance(item, dict) and item.get("path") and item.get("sha256"):
                entries.append((item["path"], item["sha256"]))
    elif isinstance(manifest.get("files"), dict):
        entries.extend(manifest["files"].items())
    else:
        for k, v in manifest.items():
            if k in ("generated_at", "base", "note", "version") or not isinstance(v, str):
                continue
            if len(v) == 64 and all(c in "0123456789abcdefABCDEF" for c in v):
                entries.append((k, v))
    checked = []
    mismatches = []
    for rel, expected in entries:
        p = Path(rel)
        if not p.is_absolute():
            p = base_path / p
        if not p.exists():
            mismatches.append(dict(path=str(p), expected=expected, actual=None, reason="missing"))
            continue
        actual = sha256_file(p)
        checked.append(dict(path=str(p), expected=expected, actual=actual,
                            ok=actual.lower() == str(expected).lower()))
        if actual.lower() != str(expected).lower():
            mismatches.append(dict(path=str(p), expected=expected, actual=actual,
                                   reason="hash_mismatch"))
    if mismatches:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen file hash mismatch", {"mismatches": mismatches})
    return dict(manifest=str(path), checked=checked, count=len(checked))


def _symbol_hash(symbol):
    return hashlib.sha256(("r6trace:" + str(symbol)).encode("utf-8")).hexdigest()[:16]


def build_trace(scan, config):
    """Anonymised deterministic trace for prefix-truncation comparisons."""
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    cost_scenarios = config["cost_scenarios"]
    base_cost = cost_scenarios.get("baseline", next(iter(cost_scenarios.values())))
    portfolio_cfg = _portfolio_settings(config)
    limit_mode = str(config.get("limit_policy", "optimistic"))
    sig_rows = []
    for r in signals:
        sig_rows.append(dict(
            strategy=r.get("strategy"), scope=r.get("scope"),
            variant_key=r.get("variant_key"), signal_date=int(r["signal_date"]),
            symbol_hash=_symbol_hash(r["symbol"]), priority=int(r.get("priority", 10**9)),
            field_stratum=r.get("field_stratum"),
        ))
    sig_rows.sort(key=lambda x: (x["signal_date"], x["variant_key"], x["symbol_hash"]))
    variants = {}
    for r in signals:
        variants.setdefault(r["variant_key"], []).append(r)
    trades_out = []
    nav_out = {}
    for vkey in sorted(variants):
        for wname, (wstart, wend) in config["windows"].items():
            recs = [r for r in variants[vkey]
                    if int(wstart) <= int(r["signal_date"]) <= int(wend)]
            if not recs:
                continue
            strategy = recs[0].get("strategy")
            holding = int(config["xg3_holding_days"] if strategy == "XG3"
                          else config["holding_days"])
            trades, nav = run_portfolio(
                recs, stock_map, calendar, int(wstart), int(wend), base_cost,
                capacity=int(config["default_capacity"]), holding_days=holding,
                limit_policy_mode=limit_mode, **portfolio_cfg)
            key = f"{vkey}|{wname}|{config.get('default_capacity')}"
            nav_out[key] = [dict(date=int(r["date"]), nav=round(float(r["nav"]), 12),
                                 cash=round(float(r["cash"]), 12),
                                 position_value=round(float(r["position_value"]), 12),
                                 open_positions=int(r["open_positions"])) for r in nav]
            for t in trades:
                tr = dict(t)
                tr["symbol_hash"] = _symbol_hash(tr.pop("symbol", ""))
                tr["variant_key"] = vkey
                tr["window"] = wname
                tr.pop("sd", None)
                for k, v in list(tr.items()):
                    if isinstance(v, float):
                        tr[k] = round(v, 12)
                trades_out.append(tr)
    trades_out.sort(key=lambda t: (t.get("signal_date", 0), t.get("variant_key", ""),
                                   t.get("symbol_hash", "")))
    return dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        signal_records=sig_rows,
        trades=trades_out,
        nav_by_key=nav_out,
    )


def write_trace(path, trace):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json(p, trace)


def main(argv=None):
    args = parse_args(argv)
    out_created = False
    t0 = time.time()
    try:
        if not args.db.exists() or not args.db.is_file():
            raise CliError("DB_READONLY_OPEN_FAILED", EXIT_DB,
                           "database not found or not a file", {"db": str(args.db)})
        db_stat_before = args.db.stat()
        config = load_config(args.config)
        if args.asof is not None:
            config["asof"] = int(args.asof)
        validate_config(config)
        freeze_info = None
        if args.freeze_manifest is not None:
            freeze_info = check_freeze_manifest(args.freeze_manifest)
        formula_check = verify_frozen_formulas(config)
        if args.out.exists():
            if not args.out.is_dir():
                raise CliError("OUTPUT_PATH_NOT_DIRECTORY", EXIT_GENERAL,
                               f"output path exists and is not a directory: {args.out}")
            if any(args.out.iterdir()):
                raise CliError("OUTPUT_DIR_NOT_EMPTY", EXIT_GENERAL,
                               f"refusing to overwrite non-empty output directory: {args.out}")
        try:
            probe = connect_ro(args.db)
            probe.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            probe.close()
        except Exception as exc:
            raise CliError("DB_READONLY_OPEN_FAILED", EXIT_DB,
                           "read-only database open failed", {"db": str(args.db), "error": str(exc)})
        args.out.mkdir(parents=True, exist_ok=True)
        out_created = True
        config_sha = canonical_sha256(config)
        write_json(args.out / "config_snapshot.json", config)
        sample = [] if args.skip_xg3 else load_xg3_sample(config)
        sample_symbols = {r["symbol"] for r in sample}
        scan = scan_all(args.db, config, sample_symbols=sample_symbols)
        rows, capacity_rows, eval_sec = evaluate_all(scan, config)
        xg3_rows, xg3_checks = ([], {"disabled": True})
        if not args.skip_xg3 and config.get("run_xg3_fixed", True):
            xg3_rows, xg3_checks = evaluate_xg3_fixed(scan, config)
        wf_rows, wf_folds = evaluate_walk_forward(scan, config)
        annual_rows = annual_performance(scan, config)
        layer_rows, layer_note = limit_policy_sensitivity(scan, config)
        if config.get("run_indicator_audit", True):
            from research.backtest.indicators import run_indicator_audit
            write_json(args.out / "indicator_matrix.json",
                       run_indicator_audit(args.db, int(config["asof"])))
        write_json(args.out / "strategy_matrix.json", run_strategy_matrix(config))
        write_json(args.out / "rules_registry.json", build_rule_registry())
        write_json(args.out / "experiment_registry.json", experiment_registry(config))
        write_csv(args.out / "signal_counts.csv", signal_count_rows(scan["signals"]))
        for r in rows:
            for key in ("nav_total_return_pct", "nav_maxdd_pct"):
                val = r.get(key)
                if val is not None and float(val) < -100.0001:
                    raise CliError("REGRESSION_ASSERTION_FAILED", EXIT_REGRESSION,
                                   f"invalid NAV metric {key}={val}",
                                   {"variant_key": r.get("variant_key"), "window": r.get("window")})
        write_csv(args.out / "summary_by_strategy_scope_window_cost_regime.csv", rows)
        write_csv(args.out / "capacity_sensitivity.csv", capacity_rows)
        write_csv(args.out / "limit_policy_sensitivity.csv", layer_rows)
        write_csv(args.out / "walk_forward_summary.csv", wf_rows)
        write_csv(args.out / "walk_forward_folds.csv", wf_folds)
        write_csv(args.out / "annual_performance.csv", annual_rows)
        write_json(args.out / "walk_forward_status.json",
                   {"enabled": bool((config.get("walk_forward") or {}).get("enabled")),
                    "folds": len(wf_folds), "rows": len(wf_rows),
                    "annual_rows": len(annual_rows),
                    "max_test_end": max((f["test_end"] for f in wf_folds), default=None),
                    "note": layer_note or ("not_applicable" if not wf_rows else "ok")})
        strata_cols = [k for k in (rows[0].keys() if rows else [])
                       if k.startswith("strata_") or k == "implicit_survivorship_warning"]
        strata_rows = []
        for r in rows:
            if r.get("regime") != "all":
                continue
            item = {k: r.get(k) for k in ("strategy", "scope", "variant_key", "window",
                                          "cost_scenario", "limit_policy")}
            for c in strata_cols:
                item[c] = r.get(c)
            strata_rows.append(item)
        write_csv(args.out / "strata_summary.csv", strata_rows)
        if xg3_rows:
            write_csv(args.out / "xg3_fixed_sample.csv", xg3_rows)
        xg3_capital_rows = xg3_capital_scenarios(scan, config, sample=sample)
        write_csv(args.out / "xg3_capital_scenarios.csv", xg3_capital_rows)
        write_csv(args.out / "min_commission_sensitivity.csv",
                  min_commission_rows(xg3_capital_rows, config))
        real_capital_output = real_capital_scenarios(scan, config, rows)
        write_csv(args.out / "real_capital_scenarios.csv", real_capital_output)
        delisting_recovery_output = delisting_recovery_sensitivity(scan, config)
        write_csv(args.out / "delisting_recovery_sensitivity.csv",
                  delisting_recovery_output)
        funnel_rows = scan.get("funnel_rows")
        if funnel_rows is None:
            funnel_rows, funnel_summary = accumulate_filter_funnel(scan, config)
        else:
            funnel_summary = scan.get("funnel_summary") or {}
        write_csv(args.out / "delisted_filter_funnel.csv", funnel_rows)
        write_json(args.out / "delisted_filter_funnel_summary.json",
                   [funnel_summary[k] for k in sorted(funnel_summary)])
        multiple_testing_output = multiple_testing_summary(rows, config)
        write_csv(args.out / "multiple_testing_summary.csv",
                  multiple_testing_output)
        write_csv(args.out / "bootstrap_block_length_sensitivity.csv",
                  bootstrap_block_length_sensitivity(scan, config))
        xg4_diag = xg4_subtrigger_diagnostics(scan, config, rows)
        write_csv(args.out / "xg4_subtrigger_diagnostics.csv", xg4_diag)
        write_json(args.out / "xg4_subtrigger_diagnostics.json", xg4_diag)
        write_json(args.out / "xg3_checks.json", xg3_checks)
        write_json(args.out / "coverage.json", scan["coverage"])
        xg3_trade_breakdown_rows = xg3_trade_breakdown(scan, config, sample=sample)
        write_csv(args.out / "trade_cost_breakdown_xg3.csv", xg3_trade_breakdown_rows)
        if args.trace_out is not None:
            write_trace(args.trace_out, build_trace(scan, config))
        rss_mb = peak_wset_mb = None
        try:
            import psutil
            proc = psutil.Process()
            mem = proc.memory_info()
            rss_mb = round(getattr(mem, "rss", 0) / (1024 * 1024), 2)
            peak_wset_mb = round(getattr(mem, "peak_wset", getattr(mem, "rss", 0)) / (1024 * 1024), 2)
        except Exception:
            pass
        db_stat_after = args.db.stat()
        if (db_stat_after.st_size != db_stat_before.st_size
                or abs(db_stat_after.st_mtime - db_stat_before.st_mtime) > 1e-6):
            raise CliError("DB_MUTATED", EXIT_DB, "source database changed during run",
                           {"before": [db_stat_before.st_size, db_stat_before.st_mtime],
                            "after": [db_stat_after.st_size, db_stat_after.st_mtime]})
        elapsed = round(time.time() - t0, 2)
        meta = dict(
            command=[sys.executable] + sys.argv,
            python=platform.python_version(),
            platform=platform.platform(),
            repo_root=str(REPO_ROOT),
            db_path=str(args.db),
            db_bytes=db_stat_before.st_size,
            db_mtime_epoch=db_stat_before.st_mtime,
            query_only=True,
            asof=int(config["asof"]),
            research_version=config.get("research_version"),
            allocation_mode=(config.get("portfolio_allocation") or {}).get("mode"),
            lot_size=(config.get("portfolio_allocation") or {}).get("lot_size"),
            min_commission_yuan=(config.get("portfolio_allocation") or {}).get("min_commission_yuan"),
            delisting_recovery_rate=config.get("delisting_recovery_rate"),
            limit_policy=config.get("limit_policy"),
            fee_rule_policy=config.get("fee_rule_policy"),
            config_sha256=config_sha,
            freeze_manifest=freeze_info,
            frozen_formula_check=formula_check,
            elapsed_sec=elapsed,
            scan_sec=scan["coverage"].get("elapsed_scan_sec"),
            eval_sec=eval_sec,
            process_rss_mb=rss_mb,
            process_peak_wset_mb=peak_wset_mb,
            memory_note="process RSS/peak working set sampled at end (tracemalloc disabled to avoid slowing eval)",
            summary_rows=len(rows),
            capacity_rows=len(capacity_rows),
            limit_policy_rows=len(layer_rows),
            walk_forward_fold_rows=len(wf_rows),
            walk_forward_folds=len(wf_folds),
            annual_performance_rows=len(annual_rows),
            delisted_filter_funnel_rows=len(funnel_rows),
            multiple_testing_rows=len(multiple_testing_output),
            real_capital_scenario_rows=len(real_capital_output),
            delisting_recovery_rows=len(delisting_recovery_output),
            strata_rows=len(strata_rows),
            xg3_rows=len(xg3_rows),
            xg3_capital_rows=len(xg3_capital_rows),
            xg4_diagnostic_rows=len(xg4_diag),
            xg3_trade_breakdown_rows=len(xg3_trade_breakdown_rows),
            signal_records=len(scan["signals"]),
            kept_stock_data=len(scan["stock_map"]),
            db_stat_unchanged=True,
        )
        write_json(args.out / "run_meta.json", meta)
        deliverables = []
        for p in sorted(args.out.iterdir()):
            if p.is_file() and p.name != "manifest_sha256.json":
                deliverables.append(dict(rel=p.name, bytes=p.stat().st_size, sha256=sha256_file(p)))
        manifest = dict(
            generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            config_sha256=config_sha,
            db_precheck=dict(path=str(args.db), bytes=db_stat_before.st_size,
                             mtime_epoch=db_stat_before.st_mtime, sha256=None,
                             note="full SHA-256 captured externally by acceptance pre/post check"),
            deliverables=deliverables,
        )
        write_json(args.out / "manifest_sha256.json", manifest)
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return EXIT_OK
    except CliError as exc:
        err = dict(error_code=exc.error_code, exit_code=exc.exit_code,
                   message=exc.message, detail=exc.detail)
        print(json.dumps(err, ensure_ascii=False, default=str), file=sys.stderr, flush=True)
        if out_created and args.out.exists() and args.out.is_dir() and not any(args.out.iterdir()):
            try:
                args.out.rmdir()
            except OSError:
                pass
        return exc.exit_code
    except Exception as exc:
        err = dict(error_code="INTERNAL_ERROR", exit_code=EXIT_GENERAL,
                   message=str(exc), detail={"traceback": traceback.format_exc()[-2000:]})
        print(json.dumps(err, ensure_ascii=False, default=str), file=sys.stderr, flush=True)
        return EXIT_GENERAL


if __name__ == "__main__":
    raise SystemExit(main())
