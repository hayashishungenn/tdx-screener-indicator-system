"""v0.5.1 research CLI (Research Only / HOLD; read-only SQLite access).

Historical implementation identity: v2.5.0-R6; see the v0.5.1 taskbook mapping.

Usage:
  python -B research_cli.py --db <readonly.db> --asof 20261228 \
      --config <config.json> --out <new-output-dir> \
      [--freeze-manifest <manifest.json>] [--trace-out <trace.json>]

Exit-code contract:
  0  calculation and required assertions completed; qualification is independent
  2  config validation failure (CONFIG_INVALID_*)
  3  database read-only/open failure (DB_READONLY_OPEN_FAILED / DB_MUTATED)
  4  frozen hash mismatch (FROZEN_HASH_MISMATCH; manifest or production formulas)
  5  prefix-truncation trace mismatch (PREFIX_TRUNCATION_MISMATCH; when checked externally)
  6  regression assertion failure (REGRESSION_ASSERTION_FAILED)
  7  strict PIT qualification blocked (PIT_QUALIFICATION_INSUFFICIENT)
  1  other explicit failure (e.g. output directory refusal)

The CLI never writes to the source DB (SQLite URI mode=ro + PRAGMA query_only=ON),
refuses to overwrite a non-empty output directory, and writes mainly aggregate
outputs. XG3 per-trade diagnostics and metadata may contain sample identifiers
or local paths. Production formulas are read from
the repository root and verified against frozen SHA-256 hashes.
"""
import argparse
from datetime import datetime
import hashlib
import math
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
EXIT_PIT = 7
PIT_REQUIRED_COVERAGE = ("historical_st_coverage", "historical_margin_coverage",
                         "historical_free_float_coverage")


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


class _ArgumentParser(argparse.ArgumentParser):
    """Report argument failures through the same JSON contract as other inputs."""

    def error(self, message: str) -> None:
        raise CliError("CONFIG_INVALID_ARGUMENTS", EXIT_CONFIG, message)


def parse_args(argv=None):
    p = _ArgumentParser(description="v0.5.1 research CLI (Research Only / HOLD; historical v2.5.0-R6)")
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
    if config.get("qualification_mode", "research_proxy") not in ("research_proxy", "strict_pit"):
        errors.append("qualification_mode must be research_proxy or strict_pit")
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


def _freeze_entries(files: object, base_path: Path) -> list[tuple[Path, str]]:
    """Validate a non-empty mapping/list and resolve unique file identities."""
    if isinstance(files, dict) and files:
        entries = list(files.items())
    elif isinstance(files, list) and files:
        entries = []
        for item in files:
            if not isinstance(item, dict) or "path" not in item or "sha256" not in item:
                raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                               "frozen entry must contain path and sha256")
            entries.append((item["path"], item["sha256"]))
    else:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen files must be a non-empty mapping or list")
    resolved = []
    seen = set()
    for rel, expected in entries:
        if not isinstance(rel, str) or not rel.strip():
            raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                           "frozen entry path must be a non-empty string")
        if (not isinstance(expected, str) or len(expected) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in expected)):
            raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                           "frozen entry sha256 must contain 64 hexadecimal characters",
                           {"path": rel})
        try:
            # Manifests use Windows file identity, accepting either separator.
            p = Path(rel.replace("\\", "/"))
            if not p.is_absolute():
                p = base_path / p
            p = p.resolve()
        except (OSError, ValueError, RuntimeError) as exc:
            raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                           "invalid frozen entry path", {"path": rel, "error": str(exc)})
        key = str(p).casefold()
        if key in seen:
            raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                           "duplicate normalized frozen path", {"path": rel})
        seen.add(key)
        resolved.append((p, expected.lower()))
    return resolved


def _verify_frozen_entries(entries: list[tuple[Path, str]]) -> dict:
    """Check every declared file; unreadable files share the frozen error exit."""
    checked = []
    mismatches = []
    for p, expected in entries:
        try:
            if not p.is_file():
                mismatches.append(dict(path=str(p), expected=expected, actual=None,
                                       reason="missing_or_not_file"))
                continue
            actual = sha256_file(p)
        except OSError as exc:
            mismatches.append(dict(path=str(p), expected=expected, actual=None,
                                   reason="read_failed", error=str(exc)))
            continue
        checked.append(dict(path=str(p), expected=expected, actual=actual,
                            ok=actual == expected))
        if actual != expected:
            mismatches.append(dict(path=str(p), expected=expected, actual=actual,
                                   reason="hash_mismatch"))
    if mismatches:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen file hash mismatch", {"mismatches": mismatches})
    return dict(checked=checked, count=len(checked))


def _require_formula_baseline(entries: list[tuple[Path, str]], *, exact: bool) -> None:
    """Require repository production identities and their controlled hashes."""
    required = {str(p).casefold(): expected for p, expected in
                _freeze_entries(dict(FROZEN_FORMULA_HASHES), REPO_ROOT)}
    supplied = {str(p).casefold(): expected for p, expected in entries}
    if ((exact and supplied.keys() != required.keys())
            or any(supplied.get(p) != expected for p, expected in required.items())):
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen files must cover the controlled production formula baseline",
                       {"required_count": len(required), "declared_count": len(supplied)})


def verify_frozen_formulas(config: dict) -> dict:
    """Verify all ten controlled formulas, never replacing them from config.

    A supplied frozen_formula_hashes mapping (or files wrapper) is an assertion
    of the same complete baseline; empty, partial and substituted values fail.
    """
    entries = _freeze_entries(dict(FROZEN_FORMULA_HASHES), REPO_ROOT)
    if "frozen_formula_hashes" in config:
        declared = config["frozen_formula_hashes"]
        if isinstance(declared, dict) and "files" in declared:
            declared = declared["files"]
        _require_formula_baseline(_freeze_entries(declared, REPO_ROOT), exact=True)
    return _verify_frozen_entries(entries)


def _unique_freeze_object(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate JSON keys before a decoder can silently discard them."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate frozen manifest key: {key}")
        result[key] = value
    return result


def check_freeze_manifest(manifest_path: str | Path) -> dict:
    """Verify a non-empty additional manifest or a complete formula baseline.

    Default scope 'additional' checks only declared files; the CLI separately
    verifies all production formulas.  Scope 'complete_baseline' additionally
    requires all ten repository formulas with controlled hashes, while allowing
    extra declared files.  Mapping, path/sha256 list and flat legacy forms work.
    """
    path = Path(manifest_path)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"),
                              object_pairs_hook=_unique_freeze_object)
    except (OSError, ValueError) as exc:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest cannot be read as valid JSON", {"error": str(exc)})
    if not isinstance(manifest, dict):
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest root must be an object")
    scope = manifest.get("scope", "additional")
    if scope not in ("additional", "complete_baseline"):
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest scope must be additional or complete_baseline")
    base = manifest.get("base", str(REPO_ROOT))
    if not isinstance(base, str) or not base.strip():
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "frozen manifest base must be a non-empty path string")
    try:
        base_path = Path(base.replace("\\", "/"))
        if not base_path.is_absolute():
            base_path = REPO_ROOT / base_path
        base_path = base_path.resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise CliError("FROZEN_HASH_MISMATCH", EXIT_FREEZE,
                       "invalid frozen manifest base", {"error": str(exc)})
    if "files" in manifest:
        files = manifest["files"]
    else:
        metadata = {"generated_at", "base", "note", "version", "scope"}
        files = {key: value for key, value in manifest.items() if key not in metadata}
    entries = _freeze_entries(files, base_path)
    if scope == "complete_baseline":
        _require_formula_baseline(entries, exact=False)
    result = _verify_frozen_entries(entries)
    return dict(manifest=str(path), scope=scope, **result)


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
                limit_policy_mode=limit_mode,
                delisting_recovery_rate=float(config.get("delisting_recovery_rate", 1.0)),
                **portfolio_cfg)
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


def _proof_date(value: object) -> bool:
    """Check a proof boundary is an integer, real YYYYMMDD date."""
    if isinstance(value, bool) or not isinstance(value, int) or len(str(value)) != 8:
        return False
    try:
        datetime.strptime(str(value), "%Y%m%d")
    except ValueError:
        return False
    return True


def assess_pit_qualification(coverage: dict | None, config: dict, *,
                             required: tuple[str, ...] = PIT_REQUIRED_COVERAGE,
                             xg3_enabled: bool | None = None) -> dict:
    """Assess measured scan coverage and per-field evaluation-window proofs.

    Only scan['coverage'] is accepted, never config declarations. The optional
    required argument supports negative unit tests; production uses the fixed
    three-field default. Every pit_coverage_proof[field] must contain a nonblank
    source, real integer window_start/window_end covering every enabled evaluation
    entry point (configured windows, walk-forward start_date and XG3 signal_date,
    all clipped at asof), point_in_time=True, and equal positive
    integer expected_observations/covered_observations. The CLI explicitly passes
    the effective XG3 switch; direct callers default to the configuration switch.
    No current data provider emits these proofs. Synthetic complete proofs are
    used only in code tests.
    """
    windows = [(int(start), min(int(end), int(config["asof"])))
               for start, end in config["windows"].values()
               if int(start) <= min(int(end), int(config["asof"]))]
    if (config.get("walk_forward") or {}).get("enabled"):
        windows.append((int(config["start_date"]), int(config["asof"])))
    if xg3_enabled is None:
        xg3_enabled = bool(config.get("run_xg3_fixed", True))
    if xg3_enabled:
        windows.append((int(config["xg3_fixed_sample"]["signal_date"]), int(config["asof"])))
    windows = [(start, end) for start, end in windows if start <= end]
    failures = []
    if not required:
        failures.append(dict(reason="empty_required_checks"))
    if not windows:
        failures.append(dict(reason="empty_evaluation_window"))
    start = min((span[0] for span in windows), default=None)
    end = max((span[1] for span in windows), default=None)
    measured = coverage if isinstance(coverage, dict) else {}
    proofs = measured.get("pit_coverage_proof")
    proofs = proofs if isinstance(proofs, dict) else {}
    for key in required:
        value = measured.get(key)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or value != 1.0 or not math.isfinite(value)):
            failures.append(dict(field=key, reason="coverage_must_be_finite_one"))
        proof = proofs.get(key)
        if not isinstance(proof, dict):
            failures.append(dict(field=key, reason="missing_source_window_proof"))
            continue
        source = proof.get("source")
        pstart, pend = proof.get("window_start"), proof.get("window_end")
        expected = proof.get("expected_observations")
        covered = proof.get("covered_observations")
        if (not isinstance(source, str) or not source.strip()
                or proof.get("point_in_time") is not True
                or not _proof_date(pstart) or not _proof_date(pend)
                or start is None or end is None or pstart > start or pend < end
                or isinstance(expected, bool) or not isinstance(expected, int) or expected <= 0
                or isinstance(covered, bool) or not isinstance(covered, int) or covered != expected):
            failures.append(dict(field=key, reason="invalid_source_window_proof"))
    return dict(complete=not failures, required=list(required),
                evaluation_window=[start, end], failures=failures)


def _report_failure(error: CliError, args: argparse.Namespace | None,
                    out_created: bool, qualification: str) -> int:
    """Emit JSON status and persist it only in this invocation's output folder."""
    blocked = error.exit_code == EXIT_PIT
    status = dict(
        execution_status="BLOCKED" if blocked else "FAILED",
        validation_status="FAIL" if error.exit_code == EXIT_REGRESSION else "NOT_RUN",
        qualification_status="INSUFFICIENT_EVIDENCE" if blocked else qualification,
        error_code=error.error_code, exit_code=error.exit_code,
        message=error.message, detail=error.detail)
    if out_created and args is not None:
        try:
            write_json(args.out / "run_status.json", status)
            write_json(args.out / "run_meta.json", status)
        except OSError as exc:
            status["status_write_error"] = str(exc)
    print(json.dumps(status, ensure_ascii=False, default=str), file=sys.stderr, flush=True)
    return error.exit_code


def main(argv=None):
    args = None
    out_created = False
    qualification = "NOT_EVALUATED"
    t0 = time.time()
    try:
        args = parse_args(argv)
        if not args.db.exists() or not args.db.is_file():
            raise CliError("DB_READONLY_OPEN_FAILED", EXIT_DB,
                           "database not found or not a file", {"db": str(args.db)})
        db_stat_before = args.db.stat()
        try:
            config = load_config(args.config)
            if args.asof is not None:
                config["asof"] = int(args.asof)
            validate_config(config)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise CliError("CONFIG_INVALID", EXIT_CONFIG, str(exc)) from exc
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
        xg3_enabled = not args.skip_xg3 and config.get("run_xg3_fixed", True)
        try:
            sample = load_xg3_sample(config) if xg3_enabled else []
        except ValueError as exc:
            raise CliError("XG3_INPUT_INVALID", EXIT_CONFIG, str(exc)) from exc
        sample_symbols = {r["symbol"] for r in sample}
        scan = scan_all(args.db, config, sample_symbols=sample_symbols)
        if xg3_enabled and int(config["xg3_fixed_sample"]["signal_date"]) not in scan["calendar"]:
            raise CliError("XG3_INPUT_INVALID", EXIT_CONFIG,
                           "XG3 signal_date is absent from the scan calendar")
        pit_check = assess_pit_qualification(scan.get("coverage"), config,
                                             xg3_enabled=xg3_enabled)
        qualification = "HOLD" if pit_check["complete"] else "INSUFFICIENT_EVIDENCE"
        if config.get("qualification_mode", "research_proxy") == "strict_pit" and not pit_check["complete"]:
            raise CliError("PIT_QUALIFICATION_INSUFFICIENT", EXIT_PIT,
                           "strict PIT qualification lacks measured coverage or source/window proof",
                           pit_check)
        rows, capacity_rows, eval_sec = evaluate_all(scan, config)
        xg3_rows, xg3_checks = ([], {"disabled": True})
        if xg3_enabled:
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
        xg3_capital_rows = []
        if xg3_enabled:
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
        xg3_trade_breakdown_rows = []
        if xg3_enabled:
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
        status = dict(execution_status="COMPLETED", validation_status="PASS",
                      qualification_status=qualification, exit_code=EXIT_OK,
                      qualification_mode=config.get("qualification_mode", "research_proxy"),
                      pit_qualification=pit_check)
        meta = dict(
            **status,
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
        write_json(args.out / "run_status.json", status)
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
        return _report_failure(exc, args, out_created, qualification)
    except AssertionError as exc:
        return _report_failure(CliError("REGRESSION_ASSERTION_FAILED", EXIT_REGRESSION,
                                        str(exc) or "required regression assertion failed"),
                               args, out_created, qualification)
    except Exception as exc:
        return _report_failure(CliError("INTERNAL_ERROR", EXIT_GENERAL, str(exc),
                                        {"traceback": traceback.format_exc()[-2000:]}),
                               args, out_created, qualification)


if __name__ == "__main__":
    raise SystemExit(main())
