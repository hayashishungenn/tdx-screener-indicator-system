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
