"""R8 independent gate regression tests (v2.5.0-R8).

Covers missing ST / margin / circulating-share fail-closed, rule effective-date
boundaries, four-state labeling, PBO/DSR refusal, and read-only DB protection.
"""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
for p in (SCRIPTS, ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from r8_common import DB_PATH, EVID, R8_VERSION, read_json, sha256_file
from r8_gates import (EVIDENCE_STATES, TARGET_END, TARGET_START,
                      evaluate_pit_gate, gate_overall, pit_record_visible,
                      validate_evidence_label, validate_state_rows)
from research.backtest import rules as rule_mod


class R8PitFailClosedTests(unittest.TestCase):
    def test_missing_st_fails_closed_and_blocks_backfill(self):
        g = evaluate_pit_gate("historical_st_status", dict(
            available=False, coverage_pct=0.0,
            missing_ranges=[dict(start=TARGET_START, end=TARGET_END)],
            current_snapshot_only=True, note="no historical ST table"))
        self.assertEqual(g["status"], "FAIL_CLOSED")
        self.assertTrue(g["current_backfill_blocked"])
        self.assertTrue(g["default_universe_fallback_blocked"])
        self.assertTrue(g["real_replay_verified_claim_blocked"])
        self.assertEqual(g["affected_strategy_count"], 4)
        self.assertEqual(g["affected_indicator_count"], 2)
        self.assertEqual(g["evidence_state"], "未知")

    def test_missing_margin_fails_closed(self):
        g = evaluate_pit_gate("historical_margin_eligibility", dict(
            available=False, coverage_pct=0.0,
            missing_ranges=[dict(start=TARGET_START, end=TARGET_END)],
            current_snapshot_only=True))
        self.assertEqual(g["status"], "FAIL_CLOSED")
        self.assertTrue(g["real_replay_verified_claim_blocked"])
        self.assertEqual(g["affected_strategy_count"], 4)
        self.assertGreaterEqual(g["affected_indicator_count"], 1)

    def test_missing_or_partial_float_shares_fails_closed(self):
        g = evaluate_pit_gate("historical_circulating_shares", dict(
            available=True, coverage_pct=95.75,
            missing_ranges=[dict(start=20160101, end=20261228)],
            current_snapshot_only=False))
        self.assertEqual(g["status"], "FAIL_CLOSED")
        self.assertTrue(g["real_replay_verified_claim_blocked"])
        self.assertTrue(g["current_backfill_blocked"])
        self.assertEqual(g["affected_strategy_count"], 4)
        # full coverage without missing ranges would pass
        ok = evaluate_pit_gate("historical_circulating_shares", dict(
            available=True, coverage_pct=100.0, missing_ranges=[]))
        self.assertEqual(ok["status"], "PASS")

    def test_actual_r8_stage1_all_three_fail_closed(self):
        audit = read_json(EVID / "pit_qualification_audit.json")
        self.assertEqual(audit["stage1_status"], "FAIL_CLOSED_HOLD")
        self.assertTrue(audit["pit_gate_overall"]["fail_closed_triggered"])
        self.assertEqual(len(audit["pit_gate_overall"]["fail_closed_fields"]), 3)
        self.assertEqual(audit["pit_gate_overall"]["blocked_claim"], "真实可回放已验证")
        self.assertEqual(audit["pit_gate_overall"]["affected_strategies"],
                         ["XG1", "XG2", "XG3", "XG4"])


class R8RuleEffectiveDateTests(unittest.TestCase):
    def test_2026_limit_rule_not_applied_before_effective_date(self):
        pre = rule_mod.limit_policy("SH_MAIN", 20260705, mode="conservative")
        post = rule_mod.limit_policy("SH_MAIN", 20260706, mode="conservative")
        self.assertEqual(pre["rule_id"], "SSE_MAIN_RISK_5PCT")
        self.assertEqual(pre["limit_pct"], 0.05)
        self.assertEqual(post["rule_id"], "SSE_MAIN_RISK_10PCT")
        self.assertEqual(post["limit_pct"], 0.10)
        self.assertFalse(pre["rule_id"].endswith("2026_RISK_10PCT"))
        self.assertLess(pre["limit_pct"], post["limit_pct"])

    def test_szse_and_chinext_segments(self):
        self.assertEqual(rule_mod.limit_policy("SZ_MAIN", 20200312, "optimistic")["rule_status"], "unknown")
        self.assertEqual(rule_mod.limit_policy("SZ_MAIN", 20200313, "conservative")["limit_pct"], 0.05)
        self.assertEqual(rule_mod.limit_policy("CHINEXT", 20200823, "conservative")["limit_pct"], 0.05)
        self.assertEqual(rule_mod.limit_policy("CHINEXT", 20200824, "conservative")["limit_pct"], 0.20)

    def test_no_2026_limit_segment_starts_early(self):
        for board, segs in rule_mod.LIMIT_SEGMENTS.items():
            for seg in segs:
                if "2026" in seg["rule_id"]:
                    self.assertGreaterEqual(int(seg["start"]), 20260706, (board, seg["rule_id"]))

    def test_fee_rule_effective_dates(self):
        self.assertEqual(rule_mod.fee_rule(20230827)["stamp_sell_rate"], 0.001)
        self.assertEqual(rule_mod.fee_rule(20230828)["stamp_sell_rate"], 0.0005)
        self.assertEqual(rule_mod.fee_rule(20220428)["transfer_rate"], 0.00002)
        self.assertEqual(rule_mod.fee_rule(20220429)["transfer_rate"], 0.00001)

    def test_margin_2026_disclosure_not_hardcoded_in_rules_or_config(self):
        for relp in ("research/backtest/rules.py", "research/backtest/config.py"):
            text = (ROOT / relp).read_text(encoding="utf-8")
            self.assertNotIn("20260710", text)
            self.assertNotIn("t20260710", text)

    def test_pit_record_contract_interval(self):
        rec = dict(effective_date=20200101, expiry_date=20201231)
        self.assertTrue(pit_record_visible(rec, 20200101))
        self.assertTrue(pit_record_visible(rec, 20201231))
        self.assertFalse(pit_record_visible(rec, 20191231))
        self.assertFalse(pit_record_visible(rec, 20210101))
        self.assertFalse(pit_record_visible(dict(effective_date=20210101, expiry_date=None), 20201231))


class R8EvidenceAndMultipleTestingTests(unittest.TestCase):
    def test_four_state_labels_strict(self):
        self.assertEqual(EVIDENCE_STATES, ("真实", "合成", "未知", "未测试"))
        self.assertEqual(validate_evidence_label("合成"), "合成")
        with self.assertRaises(ValueError):
            validate_evidence_label("可靠")
        bad = validate_state_rows([{"evidence_state": "真实"}, {"evidence_state": "可靠"}])
        self.assertFalse(bad["all_valid"])
        self.assertEqual(bad["invalid_count"], 1)
        missing = validate_state_rows([{"x": 1}])
        self.assertFalse(missing["all_valid"])
        self.assertEqual(missing["invalid_count"], 1)

    def test_synthetic_cannot_impersonate_real_evidence(self):
        audit = read_json(EVID / "bias_boundary_audit.json")
        la2 = next(x for x in audit["boundaries"] if x["check_id"] == "LA-02")
        self.assertEqual(la2["evidence_state"], "合成")
        self.assertNotEqual(la2["evidence_state"], "真实")
        r8_ind = read_json(EVID / "indicator_walkforward_validation.json")
        self.assertTrue(r8_ind["all_real_index_prefix_windows_ok"])
        # PIT gate blocks claiming real replay verified even when raw data are real
        g = evaluate_pit_gate("historical_st_status", dict(
            available=False, coverage_pct=0.0, missing_ranges=[dict(start=TARGET_START, end=TARGET_END)]))
        overall = gate_overall([g])
        self.assertEqual(overall["blocked_claim"], "真实可回放已验证")
        self.assertTrue(overall["fail_closed_triggered"])

    def test_pbo_dsr_refused_when_prerequisites_insufficient(self):
        mt = read_json(EVID / "multiple_testing_applicability.json")
        self.assertFalse(mt["pbo"]["computed"])
        self.assertFalse(mt["dsr"]["computed"])
        self.assertIn("未计算", mt["pbo"]["decision"])
        self.assertIn("未计算", mt["dsr"]["decision"])
        self.assertTrue(mt["gate_G08"]["forced_numeric_output"] is False)
        self.assertEqual(mt["gate_G08"]["status"], "PASS_DECLINED_INSUFFICIENT")

    def test_r8_outputs_carry_version_and_states(self):
        for name in ("asset_inventory.json", "pit_qualification_audit.json",
                     "indicator_walkforward_validation.json", "walkforward_strategy_validation.json",
                     "bias_boundary_audit.json", "multiple_testing_applicability.json"):
            data = read_json(EVID / name)
            self.assertEqual(data.get("research_version"), R8_VERSION, name)
            self.assertEqual(data.get("status"), "HOLD / Research Only", name)


class R8ReadOnlyDatabaseTests(unittest.TestCase):
    def test_readonly_db_write_blocked_and_stat_unchanged(self):
        self.assertTrue(DB_PATH.exists(), "read-only mother DB missing")
        st0 = DB_PATH.stat()
        side = [str(DB_PATH) + s for s in ("-wal", "-shm", "-journal")]
        con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            con.execute("PRAGMA query_only=ON")
            self.assertEqual(int(con.execute("PRAGMA query_only").fetchone()[0]), 1)
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE r8_unit_probe (x INTEGER)")
        finally:
            con.close()
        st1 = DB_PATH.stat()
        self.assertEqual(st0.st_size, st1.st_size)
        self.assertAlmostEqual(st0.st_mtime, st1.st_mtime, places=6)
        self.assertEqual([s for s in side if Path(s).exists()], [])


if __name__ == "__main__":
    unittest.main()
