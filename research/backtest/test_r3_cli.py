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
from research.backtest.indicators import run_indicator_audit  # noqa: E402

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
