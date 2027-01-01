"""R3 end-to-end CLI, config narrowing and real-index audit regressions."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
_CLI = _ROOT / "research_cli.py"
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly",
           _ROOT / "research" / "weekly" / "screen" / "mainboard", _ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from test_r1_cli import build_db, make_config  # noqa: E402
from research.backtest.config import FROZEN_FORMULA_HASHES, load_config  # noqa: E402
from research.backtest.indicators import run_indicator_audit  # noqa: E402
from test_r1_cli import sha  # noqa: E402

DB = (Path(os.environ["TDX_READONLY_DB"]) if os.environ.get("TDX_READONLY_DB")
      else (_ROOT.parent / "stockdata" / "a_share_prices.db"))


class R3CliNarrowingTests(unittest.TestCase):
    def test_r3_config_narrowing_is_exact_and_xg4_diag_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asof = 20261231
            db = root / "synthetic.db"
            build_db(db, asof, 20261229)
            cfg_dict = make_config(asof)
            cfg_dict["windows"] = {"full_2016_2026": [20260101, asof]}
            cfg_dict["cost_scenarios"] = {
                "baseline": {"label": "baseline", "roundtrip_fee_pct": 0.20,
                             "buy_commission_pct": 0.05, "buy_transfer_fee_pct": 0.001,
                             "sell_commission_pct": 0.05, "sell_transfer_fee_pct": 0.001,
                             "sell_stamp_duty_pre_pct": 0.10,
                             "sell_stamp_duty_post_pct": 0.05,
                             "stamp_duty_change_date": 20230828,
                             "slippage_one_way_bps": 10.0},
            }
            cfg_dict["capacities"] = [1]
            cfg_path = root / "cfg.json"
            cfg_path.write_text(json.dumps(cfg_dict), encoding="utf-8")
            out = root / "out"
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            r = subprocess.run(
                [sys.executable, "-B", str(_CLI), "--db", str(db), "--asof", str(asof),
                 "--config", str(cfg_path), "--out", str(out), "--skip-xg3"],
                cwd=str(_ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            snap = json.loads((out / "config_snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual(list(snap["windows"].keys()), ["full_2016_2026"])
            self.assertEqual(list(snap["cost_scenarios"].keys()), ["baseline"])
            self.assertEqual(snap["capacities"], [1])
            with (out / "summary_by_strategy_scope_window_cost_regime.csv").open(
                    encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertGreater(len(rows), 0)
            self.assertEqual({row["window"] for row in rows}, {"full_2016_2026"})
            self.assertEqual({row["cost_scenario"] for row in rows}, {"baseline"})
            cap_rows = (out / "capacity_sensitivity.csv").read_text(encoding="utf-8")
            self.assertIn(",1,", cap_rows)
            for name in ("xg4_subtrigger_diagnostics.csv",
                         "xg4_subtrigger_diagnostics.json", "manifest_sha256.json",
                         "coverage.json"):
                self.assertTrue((out / name).exists(), name)
            # no raw stock codes in any output
            for p in out.iterdir():
                if p.is_file():
                    text = p.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn("sh600001", text, p.name)
                    self.assertNotIn("sh600002", text, p.name)


class R3FreezeContractTests(unittest.TestCase):
    def test_invalid_freeze_inputs_exit_four_before_opening_or_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "not_opened.db"
            db.write_text("freeze validation must precede database open", encoding="utf-8")
            before = sha(db)
            cfg = root / "config.json"
            manifest = root / "manifest.json"
            partial = dict(list(FROZEN_FORMULA_HASHES.items())[:-1])
            wrong = dict(FROZEN_FORMULA_HASHES)
            wrong[next(iter(wrong))] = "0" * 64
            cases = [
                ("config_empty", {}, None),
                ("config_nested_empty", {"files": {}}, None),
                ("config_partial", partial, None),
                ("config_wrong_hash", wrong, None),
                ("config_malformed", [], None),
                ("manifest_empty", None, {}),
                ("manifest_empty_files", None, {"files": {}}),
                ("manifest_malformed", None, {"files": [None]}),
                ("manifest_invalid_hash", None, {"files": {"README.md": "g" * 64}}),
                ("manifest_wrong_hash", None, {"files": {"README.md": "0" * 64}}),
                ("manifest_duplicate", None, {"files": [
                    {"path": "README.md", "sha256": sha(_ROOT / "README.md")},
                    {"path": "./README.md", "sha256": sha(_ROOT / "README.md")}]}),
                ("manifest_incomplete", None, {"scope": "complete_baseline", "files": partial}),
            ]
            for label, formula_override, manifest_obj in cases:
                with self.subTest(case=label):
                    config = make_config(20261231)
                    if manifest_obj is None:
                        config["frozen_formula_hashes"] = formula_override
                    cfg.write_text(json.dumps(config), encoding="utf-8")
                    out = root / label
                    command = [sys.executable, "-B", str(_CLI), "--db", str(db),
                               "--config", str(cfg), "--out", str(out), "--skip-xg3"]
                    if manifest_obj is not None:
                        manifest.write_text(json.dumps(manifest_obj), encoding="utf-8")
                        command.extend(["--freeze-manifest", str(manifest)])
                    result = subprocess.run(command, cwd=_ROOT, env=dict(os.environ),
                                            capture_output=True, text=True, encoding="utf-8",
                                            errors="replace", timeout=20)
                    self.assertEqual(result.returncode, 4, result.stderr + result.stdout)
                    error = json.loads(result.stderr.strip().splitlines()[-1])
                    self.assertEqual(error["error_code"], "FROZEN_HASH_MISMATCH")
                    self.assertEqual(error["exit_code"], 4)
                    self.assertFalse(out.exists())
                    self.assertEqual(sha(db), before)

    def test_valid_additional_manifest_and_required_formulas_both_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synthetic.db"
            build_db(db, 20261231, 20261229)
            before = sha(db)
            cfg = root / "config.json"
            cfg.write_text(json.dumps(make_config(20261231)), encoding="utf-8")
            extra = root / "extra.txt"
            extra.write_text("additional evidence", encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"base": str(root), "scope": "additional",
                                            "files": {"extra.txt": sha(extra)}}), encoding="utf-8")
            out = root / "out"
            result = subprocess.run(
                [sys.executable, "-B", str(_CLI), "--db", str(db), "--config", str(cfg),
                 "--out", str(out), "--skip-xg3", "--freeze-manifest", str(manifest)],
                cwd=_ROOT, env=dict(os.environ), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["freeze_manifest"]["count"], 1)
            self.assertEqual(meta["frozen_formula_check"]["count"], 10)
            self.assertTrue(all(row["ok"] for row in meta["freeze_manifest"]["checked"]))
            self.assertTrue(all(row["ok"] for row in meta["frozen_formula_check"]["checked"]))
            self.assertEqual(sha(db), before)


class T04Xg3CliTests(unittest.TestCase):
    def test_invalid_xg3_precedes_scan_in_real_process(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "bad_schema.db"
            sqlite3.connect(db).close()
            sample = root / "sample.csv"
            cfg = make_config(20261231)
            cfg["run_xg3_fixed"] = True
            cfg["xg3_fixed_sample"] = dict(relative_csv=str(sample), signal_date=20261218)
            config_path = root / "config.json"
            for label, content, day in (("missing", None, 20261218),
                                        ("empty", "rank,symbol\n", 20261218),
                                        ("malformed", "rank,symbol\n1,sz300001\n", 20261218),
                                        ("date", "rank,symbol\n1,sh600001\n", 20260230),
                                        ("before_lookback", "rank,symbol\n1,sh600001\n", 20261218)):
                with self.subTest(case=label):
                    if content is not None:
                        sample.write_text(content, encoding="utf-8")
                    cfg["lookback_start"] = 20261221 if label == "before_lookback" else 20240101
                    cfg["xg3_fixed_sample"]["signal_date"] = day
                    config_path.write_text(json.dumps(cfg), encoding="utf-8")
                    out = root / label
                    result = subprocess.run(
                        [sys.executable, "-B", str(_CLI), "--db", str(db), "--config",
                         str(config_path), "--out", str(out)], cwd=_ROOT,
                        capture_output=True, text=True, encoding="utf-8", timeout=20)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    error = json.loads(result.stderr.strip().splitlines()[-1])
                    self.assertEqual(error["error_code"], "XG3_INPUT_INVALID")
                    self.assertEqual(error["execution_status"], "FAILED")
                    self.assertEqual(error["validation_status"], "NOT_RUN")
                    self.assertEqual(error["qualification_status"], "NOT_EVALUATED")
                    self.assertNotIn("no such table", result.stderr)
                    self.assertFalse((out / "summary_by_strategy_scope_window_cost_regime.csv").exists())

    def test_disabled_config_and_flag_never_call_xg3_paths(self):
        import contextlib
        import io
        from unittest.mock import patch
        import research_cli as cli
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synthetic.db"
            build_db(db, 20261231, 20261229)
            outputs = []
            for flag in (False, True):
                cfg = make_config(20261231)
                cfg["run_xg3_fixed"] = flag
                cfg["xg3_fixed_sample"] = dict(relative_csv="missing.csv", signal_date=20260230)
                config_path = root / "config.json"
                config_path.write_text(json.dumps(cfg), encoding="utf-8")
                out = root / str(flag)
                args = ["--db", str(db), "--config", str(config_path), "--out", str(out)]
                if flag:
                    args.append("--skip-xg3")
                with contextlib.ExitStack() as stack:
                    mocks = [stack.enter_context(patch.object(cli, name, side_effect=AssertionError(name)))
                             for name in ("load_xg3_sample", "evaluate_xg3_fixed",
                                          "xg3_capital_scenarios", "min_commission_rows",
                                          "xg3_trade_breakdown")]
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                    self.assertEqual(cli.main(args), 0)
                    for mocked in mocks:
                        mocked.assert_not_called()
                self.assertEqual(json.loads((out / "xg3_checks.json").read_text(encoding="utf-8")),
                                 {"disabled": True})
                for name in ("xg3_fixed_sample.csv", "xg3_capital_scenarios.csv",
                             "min_commission_sensitivity.csv", "trade_cost_breakdown_xg3.csv"):
                    self.assertFalse((out / name).exists(), name)
                outputs.append({p.name for p in out.iterdir()})
            self.assertEqual(outputs[0], outputs[1])


class BootstrapRecoveryPropagationTests(unittest.TestCase):
    def test_bootstrap_sensitivity_passes_configured_and_default_recovery(self):
        from unittest.mock import patch
        from research.backtest.config import load_config
        from research.backtest.diagnostics import bootstrap_block_length_sensitivity
        config = load_config()
        config["walk_forward"]["variants"] = ["XG1_legacy"]
        config["windows"] = {"full_2016_2026": [20260101, 20261231]}
        scan = dict(calendar=[20261218, 20261221], index_close={}, stock_map={},
                    signals=[dict(variant_key="XG1_legacy", signal_date=20261218)])
        for rate in (None, 0.0, 0.5, 1.0):
            with self.subTest(rate=rate):
                if rate is None:
                    config.pop("delisting_recovery_rate", None)
                else:
                    config["delisting_recovery_rate"] = rate
                with patch("research.backtest.diagnostics.filter_window_signals",
                           return_value=(scan["signals"], {})), patch(
                               "research.backtest.walkforward.simulate_with_boundary_purge",
                               return_value={"nav": []}) as simulate:
                    bootstrap_block_length_sensitivity(scan, config)
                self.assertGreater(simulate.call_count, 0)
                for call in simulate.call_args_list:
                    self.assertEqual(call.kwargs["delisting_recovery_rate"],
                                     1.0 if rate is None else rate)


class T05RunStatusTests(unittest.TestCase):
    KEYS = ("historical_st_coverage", "historical_margin_coverage",
            "historical_free_float_coverage")

    @classmethod
    def complete_coverage(cls):
        return {**dict.fromkeys(cls.KEYS, 1.0), "pit_coverage_proof": {
            key: dict(source="synthetic:test-only", window_start=20260101,
                      window_end=20261231, point_in_time=True,
                      expected_observations=10, covered_observations=10)
            for key in cls.KEYS}}

    def assert_status(self, obj, execution, validation, qualification):
        self.assertEqual({key: obj[key] for key in (
            "execution_status", "validation_status", "qualification_status")}, dict(
                execution_status=execution, validation_status=validation,
                qualification_status=qualification))

    def test_pit_requires_measured_finite_full_coverage_and_window_proof(self):
        import copy
        import research_cli as cli
        config = make_config(20261231)
        good = self.complete_coverage()
        self.assertTrue(cli.assess_pit_qualification(good, config)["complete"])
        for key in self.KEYS:
            for value in (None, True, False, float("nan"), float("inf"),
                          -0.1, 1.1, 0.99, "1.0"):
                with self.subTest(key=key, value=value):
                    coverage = copy.deepcopy(good)
                    coverage[key] = value
                    self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
            coverage = copy.deepcopy(good)
            del coverage[key]
            self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
            for field, value in (("source", ""), ("window_start", 20260102),
                                 ("window_end", 20261230), ("point_in_time", False),
                                 ("expected_observations", 0), ("covered_observations", 9),
                                 ("window_start", 20260230), ("window_end", True)):
                with self.subTest(key=key, field=field):
                    coverage = copy.deepcopy(good)
                    coverage["pit_coverage_proof"][key][field] = value
                    self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
            coverage = copy.deepcopy(good)
            del coverage["pit_coverage_proof"][key]
            self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
        self.assertFalse(cli.assess_pit_qualification(good, config, required=())["complete"])
        self.assertFalse(cli.assess_pit_qualification(dict.fromkeys(self.KEYS, 1.0), config)["complete"])
        for mode in (None, True, 0, "", {}, [], "production"):
            with self.subTest(mode=mode):
                invalid_config = {**load_config(), "qualification_mode": mode}
                with self.assertRaises(cli.CliError) as caught:
                    cli.validate_config(invalid_config)
                self.assertEqual(caught.exception.exit_code, 2)

    def test_pit_proof_covers_walkforward_and_effectively_enabled_xg3(self):
        import research_cli as cli
        config = make_config(20261231)
        config["windows"] = {"narrow": [20261201, 20261231]}
        config["walk_forward"] = {"enabled": False}
        config["xg3_fixed_sample"] = {"signal_date": 20251218}
        coverage = self.complete_coverage()
        for proof in coverage["pit_coverage_proof"].values():
            proof["window_start"] = 20261201
        self.assertTrue(cli.assess_pit_qualification(coverage, config)["complete"])
        config["walk_forward"]["enabled"] = True
        self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
        config["walk_forward"]["enabled"] = False
        config["run_xg3_fixed"] = True
        self.assertFalse(cli.assess_pit_qualification(coverage, config)["complete"])
        self.assertTrue(cli.assess_pit_qualification(coverage, config, xg3_enabled=False)["complete"])
        config["run_xg3_fixed"] = False
        self.assertTrue(cli.assess_pit_qualification(coverage, config)["complete"])
        config["run_xg3_fixed"] = True
        config["walk_forward"]["enabled"] = True
        for proof in coverage["pit_coverage_proof"].values():
            proof["window_start"] = 20251218
        result = cli.assess_pit_qualification(coverage, config)
        self.assertTrue(result["complete"])
        self.assertEqual(result["evaluation_window"], [20251218, 20261231])

    def test_real_process_statuses_and_output_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synthetic.db"
            build_db(db, 20261231, 20261229)
            corrupt = root / "corrupt.db"
            corrupt.write_text("invalid SQLite", encoding="utf-8")
            before = sha(db)
            config_path = root / "config.json"
            cases = [("proxy", {}, db, 0, ("COMPLETED", "PASS", "INSUFFICIENT_EVIDENCE")),
                     ("strict", {"qualification_mode": "strict_pit",
                                 "coverage": self.complete_coverage(),
                                 "pit_coverage_proof": self.complete_coverage()["pit_coverage_proof"]},
                      db, 7, ("BLOCKED", "NOT_RUN", "INSUFFICIENT_EVIDENCE")),
                     ("mode", {"qualification_mode": "unknown"}, db, 2,
                      ("FAILED", "NOT_RUN", "NOT_EVALUATED")),
                     ("input", {"run_xg3_fixed": True, "xg3_fixed_sample": {
                         "relative_csv": str(root / "missing.csv"), "signal_date": 20261218}},
                      db, 2, ("FAILED", "NOT_RUN", "NOT_EVALUATED")),
                     ("db", {}, corrupt, 3, ("FAILED", "NOT_RUN", "NOT_EVALUATED")),
                     ("missing_db", {}, root / "missing.db", 3,
                      ("FAILED", "NOT_RUN", "NOT_EVALUATED")),
                     ("freeze", {"frozen_formula_hashes": {}}, db, 4,
                      ("FAILED", "NOT_RUN", "NOT_EVALUATED"))]
            for label, override, database, code, states in cases:
                with self.subTest(case=label):
                    config = make_config(20261231)
                    config.update(override)
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    out = root / label
                    command = [sys.executable, "-B", str(_CLI), "--db", str(database),
                               "--config", str(config_path), "--out", str(out)]
                    result = subprocess.run(command, cwd=_ROOT, capture_output=True,
                                            text=True, encoding="utf-8", timeout=30)
                    self.assertEqual(result.returncode, code, result.stderr)
                    output = result.stdout if code == 0 else result.stderr.strip().splitlines()[-1]
                    payload = json.loads(output[output.rfind("\n{") + 1:])
                    self.assert_status(payload, *states)
                    if out.exists():
                        for name in ("run_meta.json", "run_status.json"):
                            self.assert_status(json.loads((out / name).read_text(encoding="utf-8")), *states)
                    if label == "strict":
                        self.assertEqual(payload["error_code"], "PIT_QUALIFICATION_INSUFFICIENT")
                        self.assertFalse((out / "summary_by_strategy_scope_window_cost_regime.csv").exists())
                    if label == "proxy":
                        manifest = json.loads((out / "manifest_sha256.json").read_text(encoding="utf-8"))
                        entries = {item["rel"]: item for item in manifest["deliverables"]}
                        self.assertIn("run_status.json", entries)
                        self.assertEqual(entries["run_status.json"]["sha256"], sha(out / "run_status.json"))
                        saved = {p.name: p.read_bytes() for p in out.iterdir()}
                        refused = subprocess.run(command, cwd=_ROOT, capture_output=True,
                                                 text=True, encoding="utf-8", timeout=30)
                        self.assertEqual(refused.returncode, 1)
                        self.assert_status(json.loads(refused.stderr), "FAILED", "NOT_RUN", "NOT_EVALUATED")
                        self.assertEqual(saved, {p.name: p.read_bytes() for p in out.iterdir()})
            self.assertEqual(sha(db), before)
            config_path.write_text("{invalid", encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(_CLI), "--db", str(db),
                                     "--config", str(config_path), "--out", str(root / "json")],
                                    cwd=_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assert_status(json.loads(result.stderr), "FAILED", "NOT_RUN", "NOT_EVALUATED")

    def test_strict_gate_assertion_failure_and_full_coverage_hold(self):
        import contextlib
        import io
        from unittest.mock import patch
        import research_cli as cli
        from research.backtest.config import load_config
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synthetic.db"
            build_db(db, 20261231, 20261229)
            path = root / "config.json"
            config = make_config(20261231)
            config["qualification_mode"] = "strict_pit"
            config["windows"] = {"narrow": [20261201, 20261231]}
            path.write_text(json.dumps(config), encoding="utf-8")
            real_config = load_config(path)
            scan = cli.scan_all(db, real_config, sample_symbols=set())
            for label in ("blocked", "hold", "assertion", "internal"):
                out = root / label
                stderr, stdout = io.StringIO(), io.StringIO()
                measured = dict(scan)
                if label != "blocked":
                    measured["coverage"] = {**scan["coverage"], **self.complete_coverage()}
                with contextlib.ExitStack() as stack:
                    stack.enter_context(contextlib.redirect_stderr(stderr))
                    stack.enter_context(contextlib.redirect_stdout(stdout))
                    stack.enter_context(patch.object(cli, "scan_all", return_value=measured))
                    if label == "blocked":
                        evaluate = stack.enter_context(patch.object(cli, "evaluate_all",
                                                                    side_effect=AssertionError("must not evaluate")))
                    elif label == "assertion":
                        stack.enter_context(patch.object(cli, "evaluate_all",
                                                         side_effect=AssertionError("injected required assertion")))
                    elif label == "internal":
                        stack.enter_context(patch.object(cli, "evaluate_all",
                                                         side_effect=RuntimeError("injected actual cause")))
                    code = cli.main(["--db", str(db), "--config", str(path), "--out", str(out)])
                expected = {"blocked": (7, "BLOCKED", "NOT_RUN", "INSUFFICIENT_EVIDENCE"),
                            "hold": (0, "COMPLETED", "PASS", "HOLD"),
                            "assertion": (6, "FAILED", "FAIL", "HOLD"),
                            "internal": (1, "FAILED", "NOT_RUN", "HOLD")}[label]
                self.assertEqual(code, expected[0], stderr.getvalue())
                if label == "blocked":
                    evaluate.assert_not_called()
                output = stdout.getvalue() if code == 0 else stderr.getvalue()
                payload = json.loads(output[output.rfind("\n{") + 1:])
                self.assert_status(payload, *expected[1:])
                for name in ("run_meta.json", "run_status.json"):
                    self.assert_status(json.loads((out / name).read_text(encoding="utf-8")), *expected[1:])
                if label == "assertion":
                    self.assertEqual(payload["error_code"], "REGRESSION_ASSERTION_FAILED")
                    self.assertIn("injected required assertion", payload["message"])
                if label == "internal":
                    self.assertIn("injected actual cause", payload["message"])


@unittest.skipUnless(DB.exists(), "read-only mother DB not available")
class R3RealIndexAuditTests(unittest.TestCase):
    def test_r3_real_sh000300_27_targets_and_core_proxy_prefix(self):
        res = run_indicator_audit(str(DB), 20261225)
        real = res["real_index_audit"]
        self.assertFalse(real.get("skipped"))
        self.assertEqual(real["target_count"], 27)
        self.assertTrue(real["all_targets_prefix_equal"])
        for key in ("I02", "I03", "I05", "I06"):
            info = real["indicators"][key]
            self.assertTrue(info["all_targets_prefix_equal"], key)
            sig = info.get("default_signal")
            if sig:
                self.assertNotIn("风控", sig)
                self.assertNotIn("高抛", sig)
                self.assertNotIn("破防守", sig)
        self.assertEqual(real["indicators"]["I02"]["default_signal"] is None
                         or "风控" not in real["indicators"]["I02"]["default_signal"], True)
        for key in ("I01", "I04"):
            info = real["indicators"][key]
            self.assertTrue(info["all_prefix_ok"], key)
        # I04 PIT-proxy 110-point scoring varies on the real index; I01 core
        # prefix is invariant on the broad index (BAVG<=-20 rarely/never fires).
        self.assertTrue(real["indicators"]["I04"]["any_nonzero"])
        self.assertTrue(real["indicators"]["I04"]["all_changing"])


if __name__ == "__main__":
    unittest.main()
