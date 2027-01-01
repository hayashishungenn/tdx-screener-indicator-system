"""Synthetic end-to-end CLI, truncation invariance and no-overwrite tests."""
import csv
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

_ROOT = Path(__file__).resolve().parents[2]
CLI = _ROOT / "research_cli.py"
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research.backtest.config import FROZEN_FORMULA_HASHES, load_config  # noqa: E402
from research_cli import (CliError, check_freeze_manifest,  # noqa: E402
                          verify_frozen_formulas)


def _weekdays(end, count):
    days = []
    cur = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(int(cur.strftime("%Y%m%d")))
        cur -= timedelta(days=1)
    return sorted(days)


def build_db(path, asof, signal_day):
    days = _weekdays(asof, 420)
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
        CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
            low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER);
        CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
            m_factor REAL, c_amount REAL);
        CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT,
            active_status TEXT, market TEXT);
        CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
            total_shares INTEGER, source TEXT);
        CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
            f314 REAL, f242 REAL, f239 REAL, f264 REAL);
        CREATE TABLE index_daily(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
            low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_lots INTEGER,
            reserved INTEGER);
    """)
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
    con.executemany("INSERT INTO stocks VALUES(?,?,?,?,?,?)", [
        ("sh600001", "600001", "测试甲", "SH_MAIN", "active", "sh"),
        ("sh600002", "600002", "测试乙", "SH_MAIN", "active", "sh"),
    ])
    for sym in ("sh600001", "sh600002"):
        con.execute("INSERT INTO share_capital VALUES(?,?,?,?,?)",
                    (sym, 20250101, 300_000_000, 320_000_000, "gbbq"))
        con.execute("INSERT INTO financials VALUES(?,?,?,?,?,?,?)",
                    (sym, 20251231, 20260430, 260428.0, 50000.0, 0.0, 0.0))
    sig_idx = days.index(signal_day)
    closes = [12.0] * len(days)
    closes[sig_idx - 2] = 13.5
    closes[sig_idx - 1] = 9.1
    closes[sig_idx] = 9.2
    for j in range(sig_idx + 1, len(days)):
        closes[j] = 9.2 + 0.1 * (j - sig_idx)
    for sym in ("sh600001", "sh600002"):
        for i, d in enumerate(days):
            if sym == "sh600001":
                c = closes[i]
            else:
                c = 12.0
            o = c if i != sig_idx else 9.0
            if i == sig_idx - 1:
                o = 9.1
            if i == sig_idx - 2:
                o = 13.4
            h = max(o, c) * 1.01
            l = min(o, c) * 0.99
            vol = 8_000_000 if (sym == "sh600001" and i == sig_idx) else 5_000_000
            amt = c * vol
            con.execute("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)",
                        (sym, d, int(round(o * 100)), int(round(h * 100)),
                         int(round(l * 100)), int(round(c * 100)), amt, vol))
        con.execute("INSERT INTO index_daily VALUES('sh000300',?,400000,405000,395000,400000,1e8,1,0)", (days[0],))
        for i, d in enumerate(days[1:], 1):
            px = 4000 + i * 2
            con.execute("INSERT INTO index_daily VALUES('sh000300',?,?,?,?,?,?,?,?)",
                        (d, px - 10, px + 20, px - 20, px, 1e8, 1, 0))
    con.commit()
    con.close()
    return days


def make_config(asof):
    return {
        "asof": asof,
        "start_date": 20260101,
        "lookback_start": 20250101,
        "holding_days": 2,
        "purge_days": 2,
        "embargo_days": 2,
        "default_capacity": 2,
        "capacities": [1, 2],
        "run_xg3_fixed": False,
        "run_indicator_audit": False,
        "windows": {
            "full_2016_2026": [20260101, asof],
            "last_1000d": [20260101, asof],
            "last_500d": [20260101, asof],
            "train_2016_2020": [20260101, 20260630],
            "valid_2021_2023": [20260701, 20260930],
            "test_2024_2026": [20261001, asof],
        },
        "cost_scenarios": {
            "gross": {"label": "gross", "roundtrip_fee_pct": 0.0, "buy_fee_pct": 0.0,
                      "sell_fee_pct": 0.0, "slippage_one_way_bps": 0.0},
            "low": {"label": "low", "roundtrip_fee_pct": 0.10, "buy_fee_pct": 0.05,
                    "sell_fee_pct": 0.05, "slippage_one_way_bps": 5.0},
        },
        "bootstrap": {"resamples": 60, "block_length": 2, "seed": 7},
    }


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FrozenInputTests(unittest.TestCase):
    def assert_freeze_error(self, func, *args):
        with self.assertRaises(CliError) as caught:
            func(*args)
        self.assertEqual(caught.exception.exit_code, 4)
        self.assertEqual(caught.exception.error_code, "FROZEN_HASH_MISMATCH")

    def test_default_checks_all_ten_controlled_formulas(self):
        for config in ({}, load_config()):
            result = verify_frozen_formulas(config)
            self.assertEqual(result["count"], 10)
            self.assertEqual(len(result["checked"]), 10)
            self.assertTrue(all(row["ok"] for row in result["checked"]))
            self.assertEqual({Path(row["path"]).relative_to(_ROOT).as_posix()
                              for row in result["checked"]}, set(FROZEN_FORMULA_HASHES))

    def test_config_cannot_empty_shrink_or_replace_required_baseline(self):
        required = dict(FROZEN_FORMULA_HASHES)
        wrong = dict(required)
        wrong[next(iter(wrong))] = "0" * 64
        invalid = dict(required)
        invalid[next(iter(invalid))] = "g" * 64
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "arbitrary.txt"
            target.write_text("not a production formula", encoding="utf-8")
            cases = [{}, {"files": {}}, [], None, "invalid",
                     dict(list(required.items())[:-1]), wrong, invalid,
                     {str(target): sha(target)}]
            for value in cases:
                with self.subTest(value=value):
                    self.assert_freeze_error(verify_frozen_formulas,
                                             {"frozen_formula_hashes": value})

    def test_config_rejects_duplicate_normalized_formula_paths(self):
        required = dict(FROZEN_FORMULA_HASHES)
        first = next(iter(required))
        required["./" + first] = required[first]
        self.assert_freeze_error(verify_frozen_formulas,
                                 {"frozen_formula_hashes": required})

    def test_loaded_override_is_validated_without_repairing_missing_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for value in ({}, {"files": {}}, dict(list(FROZEN_FORMULA_HASHES.items())[:1])):
                with self.subTest(value=value):
                    path.write_text(json.dumps({"frozen_formula_hashes": value}),
                                    encoding="utf-8")
                    self.assert_freeze_error(verify_frozen_formulas, load_config(path))

    def test_config_copy_cannot_change_controlled_baseline(self):
        from research.backtest.config import DEFAULT_CONFIG
        key = next(iter(FROZEN_FORMULA_HASHES))
        original = DEFAULT_CONFIG["frozen_formula_hashes"][key]
        try:
            DEFAULT_CONFIG["frozen_formula_hashes"][key] = "0" * 64
            self.assertEqual(verify_frozen_formulas({})["count"], 10)
            self.assert_freeze_error(verify_frozen_formulas, load_config())
        finally:
            DEFAULT_CONFIG["frozen_formula_hashes"][key] = original

    def test_manifest_rejects_empty_malformed_and_invalid_entries(self):
        cases = [{}, {"files": {}}, {"files": []}, [], None, "invalid",
                 {"files": None}, {"files": "invalid"},
                 {"files": [None]}, {"files": [{}]},
                 {"files": [{"path": "README.md"}]},
                 {"files": [{"path": "README.md", "sha256": "g" * 64}]},
                 {"files": {"README.md": 123}},
                 {"files": {"": "0" * 64}},
                 {"files": {"README.md": "0" * 63}},
                 {"README.md": "not-a-hash"},
                 {"version": "v0.5.1", "note": "metadata only"},
                 {"files": {"README.md": "0" * 64}, "base": []},
                 {"files": {"README.md": "0" * 64}, "scope": "unknown"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            for manifest in cases:
                with self.subTest(manifest=manifest):
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                    self.assert_freeze_error(check_freeze_manifest, path)
            path.write_text('{"files":', encoding="utf-8")
            self.assert_freeze_error(check_freeze_manifest, path)
            self.assert_freeze_error(check_freeze_manifest, Path(tmp) / "missing.json")

    def test_manifest_valid_additional_mapping_list_and_flat_forms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "extra.txt"
            target.write_text("additional frozen evidence", encoding="utf-8")
            digest = sha(target).upper()
            manifests = [
                {"base": str(root), "files": {"extra.txt": digest}},
                {"base": str(root), "scope": "additional", "files": [
                    {"path": "extra.txt", "sha256": digest}]},
                {"base": str(root), "version": "v0.5.1", "extra.txt": digest},
            ]
            path = root / "manifest.json"
            for manifest in manifests:
                with self.subTest(manifest=manifest):
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                    result = check_freeze_manifest(path)
                    self.assertEqual(result["count"], 1)
                    self.assertTrue(result["checked"][0]["ok"])

    def test_manifest_never_silently_drops_bad_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "extra.txt"
            target.write_text("evidence", encoding="utf-8")
            good = {"path": "extra.txt", "sha256": sha(target)}
            path = root / "manifest.json"
            for bad in ({}, None, {"path": "other.txt", "sha256": "bad"}):
                with self.subTest(bad=bad):
                    path.write_text(json.dumps({"base": str(root), "files": [good, bad]}),
                                    encoding="utf-8")
                    self.assert_freeze_error(check_freeze_manifest, path)
            path.write_text(json.dumps({"base": str(root), "extra.txt": sha(target),
                                        "other.txt": "bad"}), encoding="utf-8")
            self.assert_freeze_error(check_freeze_manifest, path)

    def test_manifest_rejects_duplicate_normalized_paths_and_json_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "extra.txt"
            target.write_text("evidence", encoding="utf-8")
            digest = sha(target)
            path = root / "manifest.json"
            for alias in ("./extra.txt", "folder/../extra.txt", "EXTRA.TXT",
                          "folder\\..\\extra.txt", str(target)):
                with self.subTest(alias=alias):
                    path.write_text(json.dumps({"base": str(root), "files": [
                        {"path": "extra.txt", "sha256": digest},
                        {"path": alias, "sha256": digest}]}), encoding="utf-8")
                    self.assert_freeze_error(check_freeze_manifest, path)
            path.write_text('{"base": ' + json.dumps(str(root)) + ', "files": {'
                            + '"extra.txt": "' + digest + '", '
                            + '"extra.txt": "' + digest + '"}}', encoding="utf-8")
            self.assert_freeze_error(check_freeze_manifest, path)

    def test_manifest_rejects_wrong_hash_missing_file_and_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "extra.txt"
            target.write_text("evidence", encoding="utf-8")
            path = root / "manifest.json"
            for rel, digest in (("extra.txt", "0" * 64), ("missing.txt", sha(target)),
                                (".", sha(target))):
                with self.subTest(path=rel):
                    path.write_text(json.dumps({"base": str(root), "files": {rel: digest}}),
                                    encoding="utf-8")
                    self.assert_freeze_error(check_freeze_manifest, path)

    def test_complete_manifest_requires_entire_controlled_formula_baseline(self):
        required = dict(FROZEN_FORMULA_HASHES)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps({"scope": "complete_baseline", "files": required}),
                            encoding="utf-8")
            self.assertEqual(check_freeze_manifest(path)["count"], 10)
            for files in (dict(list(required.items())[:-1]), {"README.md": sha(_ROOT / "README.md")}):
                with self.subTest(files=files):
                    path.write_text(json.dumps({"scope": "complete_baseline", "files": files}),
                                    encoding="utf-8")
                    self.assert_freeze_error(check_freeze_manifest, path)
            # A rebased set of identically named arbitrary files is not the repository baseline.
            fake_root = Path(tmp) / "fake"
            fake_hashes = {}
            for rel in required:
                target = fake_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("replacement", encoding="utf-8")
                fake_hashes[rel] = sha(target)
            path.write_text(json.dumps({"scope": "complete_baseline", "base": str(fake_root),
                                        "files": fake_hashes}), encoding="utf-8")
            self.assert_freeze_error(check_freeze_manifest, path)


class Xg3InputContractTests(unittest.TestCase):
    def test_xg3_loader_rejects_invalid_samples_and_dates(self):
        from research.backtest.diagnostics import load_xg3_sample
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.csv"
            cfg = load_config()
            cfg["xg3_fixed_sample"]["relative_csv"] = str(path)
            with self.assertRaises(ValueError):
                load_xg3_sample(cfg)
            cases = ["", "rank,symbol\n", "symbol\nsh600001\n",
                     "rank,symbol\n1,\n", "rank,symbol\n1,sz300001\n",
                     "rank,symbol\n1,sh000001\n", "rank,symbol\n0,sh600001\n",
                     "rank,symbol\nx,sh600001\n", "rank,symbol\n1.5,sh600001\n",
                     "rank,symbol\n1,sh600001\n2,sh600001\n",
                     "rank,symbol\n1,sh600001\n1,sz000001\n",
                     "rank,symbol\n1,sh600001,extra\n",
                     'rank,symbol\n1,"sh600001\n']
            for text in cases:
                with self.subTest(csv=text):
                    path.write_text(text, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load_xg3_sample(cfg)
            path.write_text("rank,symbol\n1,sh600001\n2,sz000001\n", encoding="utf-8")
            for day in (20260230, 20261301, 20261229, True, "2026-12-18"):
                with self.subTest(signal_date=day):
                    cfg["xg3_fixed_sample"]["signal_date"] = day
                    with self.assertRaises(ValueError):
                        load_xg3_sample(cfg)
            cfg["xg3_fixed_sample"]["signal_date"] = 20261218
            rows = load_xg3_sample(cfg)
            self.assertEqual([r["priority"] for r in rows], [1, 2])
            self.assertEqual([r["board"] for r in rows], ["SH_MAIN", "SZ_MAIN"])
            self.assertEqual(len(load_xg3_sample(load_config())), 50)

    def test_xg3_calendar_absence_fails_before_portfolio(self):
        from unittest.mock import patch
        from research.backtest.diagnostics import evaluate_xg3_fixed
        cfg = load_config()
        scan = dict(stock_map={}, calendar=[20261221, 20261222], index_close={})
        with patch("research.backtest.diagnostics.run_portfolio") as portfolio:
            with self.assertRaisesRegex(ValueError, "calendar"):
                evaluate_xg3_fixed(scan, cfg)
            portfolio.assert_not_called()


class SyntheticCliTests(unittest.TestCase):
    def test_cli_synthetic_end_to_end_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asof = 20261231
            db = root / "synthetic.db"
            build_db(db, asof, 20261229)
            pre = sha(db)
            cfg = root / "config.json"
            cfg.write_text(json.dumps(make_config(asof)), encoding="utf-8")
            out = root / "out1"
            env = dict(__import__("os").environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            r = subprocess.run(
                [sys.executable, "-B", str(CLI), "--db", str(db), "--asof", str(asof),
                 "--config", str(cfg), "--out", str(out), "--skip-xg3"],
                cwd=_ROOT, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(sha(db), pre)
            for name in ("config_snapshot.json", "coverage.json", "signal_counts.csv",
                         "summary_by_strategy_scope_window_cost_regime.csv",
                         "capacity_sensitivity.csv", "run_meta.json",
                         "manifest_sha256.json"):
                self.assertTrue((out / name).exists(), name)
            summary = pd.read_csv(out / "summary_by_strategy_scope_window_cost_regime.csv")
            self.assertGreater(len(summary), 0)
            self.assertTrue((summary.strategy == "XG4").any())
            # no raw stock codes in any output file
            for p in out.iterdir():
                if p.is_file():
                    text = p.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn("sh600001", text, p.name)
                    self.assertNotIn("sh600002", text, p.name)
            manifest = json.loads((out / "manifest_sha256.json").read_text(encoding="utf-8"))
            self.assertGreater(len(manifest["deliverables"]), 0)
            # rerun must refuse to overwrite
            r2 = subprocess.run(
                [sys.executable, "-B", str(CLI), "--db", str(db), "--asof", str(asof),
                 "--config", str(cfg), "--out", str(out), "--skip-xg3"],
                cwd=_ROOT, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertNotEqual(r2.returncode, 0)
            self.assertIn("refusing to overwrite", r2.stderr + r2.stdout)

    def test_cli_truncated_prefix_signal_counts_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_db = root / "full.db"
            days = build_db(full_db, 20261231, 20261229)
            cut_asof = 20261230
            cut_db = root / "cut.db"
            con = sqlite3.connect(cut_db)
            con.executescript("""
                CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
                CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
                    low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER);
                CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
                    m_factor REAL, c_amount REAL);
                CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT,
                    active_status TEXT, market TEXT);
                CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                    total_shares INTEGER, source TEXT);
                CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
                    f314 REAL, f242 REAL, f239 REAL, f264 REAL);
                CREATE TABLE index_daily(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
                    low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_lots INTEGER,
                    reserved INTEGER);
            """)
            src = sqlite3.connect(full_db)
            for table in ("trading_calendar", "daily_prices", "adjust_events", "stocks",
                          "share_capital", "financials", "index_daily"):
                cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                rows = src.execute(
                    f"SELECT * FROM {table} WHERE {'date' in cols and 'date<=?' or '1=1'}",
                    (cut_asof,) if "date" in cols else ()).fetchall()
                con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})", rows)
            src.close()
            con.commit()
            con.close()
            env = dict(__import__("os").environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            counts = {}
            for label, db, asof in (("full", full_db, 20261231), ("cut", cut_db, cut_asof)):
                cfg = root / f"{label}.json"
                cfg.write_text(json.dumps(make_config(asof)), encoding="utf-8")
                out = root / f"out_{label}"
                r = subprocess.run(
                    [sys.executable, "-B", str(CLI), "--db", str(db), "--asof", str(asof),
                     "--config", str(cfg), "--out", str(out), "--skip-xg3"],
                    cwd=_ROOT, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace")
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                counts[label] = (out / "signal_counts.csv").read_text(encoding="utf-8")
            self.assertEqual(counts["full"], counts["cut"])


if __name__ == "__main__":
    unittest.main()
