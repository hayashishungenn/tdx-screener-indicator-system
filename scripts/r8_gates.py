"""v2.5.0-R8 point-in-time data contract, fail-closed gates and four-state labels."""
R8_VERSION = "v2.5.0-R8"
EVIDENCE_STATES = ("真实", "合成", "未知", "未测试")
TARGET_START = 20160101
TARGET_END = 20261228

# Dependency mapping is evidence-backed by formula tokens and R6/R7 metadata:
# strategies use ST_OK (XG1/XG2/XG4), XG3 non-ST pool rule, FINANCE(46),
# CAPITAL/FINANCE(7), FINVALUE/FINONE(239/242/264) and margin-priority notes.
PIT_FIELD_DEFINITIONS = {
    "historical_st_status": dict(
        label="历史ST/风险警示状态",
        affected_strategies=["XG1", "XG2", "XG3", "XG4"],
        affected_indicators=["I01", "I04"],
        dependency_note=("XG1/XG2/XG4公式含ST_OK=NOT(NAMELIKE('ST')...)；XG3周池规则要求主板非ST；"
                         "I01/I04含NAMELIKE/NAMEINCLUDE或ST语义；禁止用当前194只现名ST快照回填历史。"),
    ),
    "historical_margin_eligibility": dict(
        label="历史融资融券资格",
        affected_strategies=["XG1", "XG2", "XG3", "XG4"],
        affected_indicators=["I04"],
        dependency_note=("XG3观察池选股与I04评分明确非两融优先；XG1/XG2/XG4主板变体配置含非两融优先；"
                         "本地库无历史逐日两融资格，仅20261218单日快照记录，不能以当前名单代替。"),
    ),
    "historical_circulating_shares": dict(
        label="历史流通股本/自由流通股本",
        affected_strategies=["XG1", "XG2", "XG3", "XG4"],
        affected_indicators=["I01", "I04"],
        dependency_note=("XG1/XG2含FINANCE(46)自由流通；XG3/I04用流通市值（FINANCE(7)/CAPITAL）；"
                         "XG4用CAPITAL与f239/f264；share_capital gbbq覆盖不完整且无FINANCE(46)自由流通历史。"),
    ),
}


def validate_evidence_label(state):
    if state not in EVIDENCE_STATES:
        raise ValueError(f"invalid evidence state {state!r}; allowed={EVIDENCE_STATES}")
    return state


def validate_state_rows(rows, key="evidence_state"):
    invalid = []
    for i, row in enumerate(rows):
        state = row.get(key)
        if state not in EVIDENCE_STATES:
            invalid.append(dict(index=i, state=state))
    return dict(total=len(rows), invalid_count=len(invalid), invalid=invalid[:20],
                all_valid=len(invalid) == 0)


def pit_record_visible(record, as_of):
    """Qlib-inspired contract only: record must be effective <= t and not expired at t.

    No Qlib code is copied; this is an independent minimal interval predicate.
    """
    t = int(as_of)
    eff = record.get("effective_date")
    exp = record.get("expiry_date")
    if eff is None or int(eff) > t:
        return False
    if exp is not None and int(exp) < t:
        return False
    return True


def evaluate_pit_gate(field, audit):
    """Return fail-closed gate verdict for one PIT field.

    audit keys: available (bool), coverage_pct (float|None), missing_ranges (list),
    current_snapshot_only (bool), backfill_forbidden (bool), note.
    """
    meta = PIT_FIELD_DEFINITIONS[field]
    missing_ranges = audit.get("missing_ranges") or []
    fail_closed = bool(
        (not audit.get("available"))
        or audit.get("current_snapshot_only")
        or missing_ranges
        or (audit.get("coverage_pct") is not None and audit["coverage_pct"] < 100.0)
    )
    return dict(
        field=field, label=meta["label"], status="FAIL_CLOSED" if fail_closed else "PASS",
        available=bool(audit.get("available")),
        coverage_pct=audit.get("coverage_pct"),
        missing_ranges=missing_ranges,
        current_snapshot_only=bool(audit.get("current_snapshot_only")),
        current_backfill_blocked=True,
        default_universe_fallback_blocked=True,
        real_replay_verified_claim_blocked=fail_closed,
        affected_strategies=meta["affected_strategies"],
        affected_indicators=meta["affected_indicators"],
        affected_strategy_count=len(meta["affected_strategies"]),
        affected_indicator_count=len(meta["affected_indicators"]),
        dependency_note=meta["dependency_note"],
        note=audit.get("note", ""),
        evidence_state="未知" if fail_closed else "真实",
    )


def gate_overall(gate_rows):
    failed = [g for g in gate_rows if g["status"] == "FAIL_CLOSED"]
    return dict(
        fail_closed_triggered=bool(failed),
        fail_closed_fields=[g["field"] for g in failed],
        affected_strategies=sorted({s for g in failed for s in g["affected_strategies"]}),
        affected_indicators=sorted({i for g in failed for i in g["affected_indicators"]}),
        blocked_claim="真实可回放已验证",
        status="FAIL_CLOSED_HOLD" if failed else "PASS",
    )
