"""R8 Stage 1: PIT qualification evidence audit, fail-closed gates and rule effective-date checks."""
import csv
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import (DB_PATH, EVID, EVID_R7, R6_ACC, R8_VERSION, ROOT, now,
                       read_json, sha256_file, write_json, rel)
from r8_gates import (PIT_FIELD_DEFINITIONS, TARGET_END, TARGET_START, evaluate_pit_gate,
                      gate_overall, pit_record_visible)

YEARS = list(range(2016, 2027))


def load_csv(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def pct(num, den):
    return round(100.0 * num / den, 2) if den else None


def main():
    out = dict(generated_at=now(), research_version=R8_VERSION,
               status="HOLD / Research Only",
               contract=dict(
                   name="r8_pit_contract_v1",
                   effective_date_required=True,
                   expiry_date_optional=True,
                   rule="任何历史日期t的资格判定仅可读取 effective_date<=t 且 (expiry_date为空或expiry_date>=t) 的记录",
                   rules_effective_date_segmented=True,
                   missing_policy="缺失历史资格即FAIL_CLOSED，阻断'真实可回放已验证'标记；禁止当前名单/静态股本回填与默认全市场放行",
                   evidence_labels=["真实", "合成", "未知", "未测试"],
                   reference_design="仅借鉴Qlib点时数据接口的时间边界契约；未复制Qlib代码",
               ))

    # ---------- independent DB read for share_capital coverage ----------
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    stocks = [dict(symbol=str(r[0]), board=str(r[1] or ""), active_status=str(r[2] or ""),
                   name=str(r[3] or ""),
                   first_date=int(r[4]) if r[4] is not None else None,
                   last_date=int(r[5]) if r[5] is not None else None)
              for r in con.execute(
                  "SELECT symbol,board,active_status,name,first_date,last_date FROM stocks")]
    sc_rows = con.execute(
        "SELECT symbol,date,float_a_shares,total_shares,source FROM share_capital WHERE date<=?",
        (TARGET_END,)).fetchall()
    con.close()

    observed = [s for s in stocks if s["active_status"] != "new_no_bars"
                and s["first_date"] and s["last_date"]
                and s["last_date"] >= TARGET_START and s["first_date"] <= TARGET_END]
    delisted_symbols = {s["symbol"] for s in stocks if s["active_status"] == "delisted"}
    current_st_names = [s for s in stocks if s["active_status"] == "active"
                        and ("ST" in s["name"].upper() or "退" in s["name"])]
    sources = {}
    gbbq_dates = {}
    gpcw_symbols = set()
    for symbol, date, float_shares, total_shares, source in sc_rows:
        src = str(source or "gbbq")
        item = sources.setdefault(src, dict(rows=0, symbols=set(), min_date=None, max_date=None))
        item["rows"] += 1
        item["symbols"].add(str(symbol))
        d = int(date)
        item["min_date"] = d if item["min_date"] is None else min(item["min_date"], d)
        item["max_date"] = d if item["max_date"] is None else max(item["max_date"], d)
        if float_shares is not None and float(float_shares) > 0:
            if src == "gbbq":
                gbbq_dates.setdefault(str(symbol), []).append(d)
            elif src == "gpcw":
                gpcw_symbols.add(str(symbol))
    for k in gbbq_dates:
        gbbq_dates[k].sort()
    sources_out = {k: dict(rows=v["rows"], symbols=len(v["symbols"]),
                           min_date=v["min_date"], max_date=v["max_date"])
                   for k, v in sources.items()}

    year_start = {y: int(f"{y}0101") for y in YEARS}
    year_end = {y: (TARGET_END if y == 2026 else int(f"{y}1231")) for y in YEARS}
    obs_symbols = {y: [] for y in YEARS}
    for s in observed:
        for y in YEARS:
            if s["first_date"] <= year_end[y] and s["last_date"] >= year_start[y]:
                obs_symbols[y].append(s["symbol"])
    yearly = []
    for y in YEARS:
        syms = obs_symbols[y]
        n = len(syms)
        any_n = updated_n = missing_n = gpcw_n = del_n = del_any = 0
        for sym in syms:
            dates = gbbq_dates.get(sym, [])
            any_prior = bool(dates and dates[0] <= year_end[y])
            updated = any(year_start[y] <= d <= year_end[y] for d in dates)
            any_n += int(any_prior)
            updated_n += int(updated)
            missing_n += int(not any_prior)
            gpcw_n += int(sym in gpcw_symbols)
            if sym in delisted_symbols:
                del_n += 1
                del_any += int(any_prior)
        yearly.append(dict(
            year=y, observed_symbols=n,
            gbbq_any=int(any_n), gbbq_any_pct=pct(any_n, n),
            gbbq_updated_in_year=int(updated_n), gbbq_updated_in_year_pct=pct(updated_n, n),
            gbbq_missing=int(missing_n), gbbq_missing_pct=pct(missing_n, n),
            gpcw_any=int(gpcw_n), gpcw_any_pct=pct(gpcw_n, n),
            delisted_observed=del_n,
            delisted_gbbq_any=int(del_any), delisted_gbbq_any_pct=pct(del_any, del_n),
            evidence_state="真实",
        ))
    with open(EVID / "pit_share_capital_coverage_by_year.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(yearly[0].keys()))
        w.writeheader()
        w.writerows(yearly)

    # compare with frozen R7 yearly coverage (real measured cross-check)
    r7_rows = load_csv(EVID_R7 / "g3_pit_coverage_by_year.csv")
    r7_map = {int(r["year"]): r for r in r7_rows}
    compare = []
    for r in yearly:
        r7 = r7_map.get(r["year"], {})
        compare.append(dict(
            year=r["year"],
            r8_gbbq_any_pct=r["gbbq_any_pct"],
            r7_gbbq_any_pct=float(r7["float_a_gbbq_any_pct"]) if r7.get("float_a_gbbq_any_pct") else None,
            match_any=(r7.get("float_a_gbbq_any_pct") is not None
                       and abs(r["gbbq_any_pct"] - float(r7["float_a_gbbq_any_pct"])) < 1e-6),
            r8_updated_pct=r["gbbq_updated_in_year_pct"],
            r7_updated_pct=float(r7["float_a_gbbq_updated_in_year_pct"]) if r7.get("float_a_gbbq_updated_in_year_pct") else None,
            match_updated=(r7.get("float_a_gbbq_updated_in_year_pct") is not None
                           and abs(r["gbbq_updated_in_year_pct"] - float(r7["float_a_gbbq_updated_in_year_pct"])) < 1e-6),
            r8_delisted_gbbq_pct=r["delisted_gbbq_any_pct"],
            r7_delisted_gbbq_pct=float(r7["delisted_float_a_gbbq_any_pct"]) if r7.get("delisted_float_a_gbbq_any_pct") else None,
        ))
    r7_cmp_ok = all(x["match_any"] and x["match_updated"] for x in compare)
    total_obs_sym = len({s for syms in obs_symbols.values() for s in syms})
    gbbq_covered_all = sum(1 for s in observed if gbbq_dates.get(s["symbol"]))
    overall_gbbq_pct = pct(gbbq_covered_all, len(observed))
    missing_years = [r["year"] for r in yearly if r["gbbq_any_pct"] is None or r["gbbq_any_pct"] < 100.0]

    # ---------- field audits + fail-closed gates ----------
    st_audit = dict(
        available=False, coverage_pct=0.0,
        missing_ranges=[dict(start=TARGET_START, end=TARGET_END,
                             reason="本地库无历史逐日ST/简称变更表；stocks.name仅20261228当前快照")],
        current_snapshot_only=True,
        note=f"当前名称快照含ST/退标识活跃股票{len(current_st_names)}只，仅披露，禁止用于历史资格判定",
    )
    margin_audit = dict(
        available=False, coverage_pct=0.0,
        missing_ranges=[dict(start=TARGET_START, end=TARGET_END,
                             reason="本地库无历史逐日官方融资融券资格表；仅20261218单日快照记录，非全区间")],
        current_snapshot_only=True,
        note="深交所2026-07-10资格变动披露仅作结构与生效时点参考，未写入历史规则表，禁止回溯套用",
    )
    float_audit = dict(
        available=True, coverage_pct=overall_gbbq_pct,
        missing_ranges=[dict(start=TARGET_START, end=TARGET_END,
                             reason=(f"gbbq流通A股逐年覆盖不完整(缺失年份={missing_years})；"
                                     "FINANCE(46)自由流通股本历史缺失；静态股本回填禁止"))],
        current_snapshot_only=False,
        note=(f"share_capital gbbq有效日记录覆盖观察池{overall_gbbq_pct}%（缺失{len(observed) - gbbq_covered_all}/"
              f"{len(observed)}）；gpcw仅{len(gpcw_symbols)}只且报告期日非默认PIT；退市股覆盖极低"),
    )
    gate_rows = [
        evaluate_pit_gate("historical_st_status", st_audit),
        evaluate_pit_gate("historical_margin_eligibility", margin_audit),
        evaluate_pit_gate("historical_circulating_shares", float_audit),
    ]
    overall = gate_overall(gate_rows)

    # ---------- rule effective-date audit ----------
    from research.backtest import rules as rule_mod

    def lp(board, day, mode="optimistic", known=None):
        return rule_mod.limit_policy(board, day, mode=mode, known_st_dates=known)

    cases = [
        ("SH_MAIN_pre_20260706_optimistic", 20260705, "SH_MAIN", "optimistic", None,
         dict(limit_pct=0.10, rule_id="SSE_MAIN_RISK_5PCT")),
        ("SH_MAIN_pre_20260706_conservative", 20260705, "SH_MAIN", "conservative", None,
         dict(limit_pct=0.05, rule_id="SSE_MAIN_RISK_5PCT")),
        ("SH_MAIN_post_20260706_optimistic", 20260706, "SH_MAIN", "optimistic", None,
         dict(limit_pct=0.10, rule_id="SSE_MAIN_RISK_10PCT")),
        ("SH_MAIN_post_20260706_conservative", 20260706, "SH_MAIN", "conservative", None,
         dict(limit_pct=0.10, rule_id="SSE_MAIN_RISK_10PCT")),
        ("SH_MAIN_post_20260706_known_st", 20260706, "SH_MAIN", "conservative", [20260706],
         dict(limit_pct=0.10, rule_id="SSE_MAIN_RISK_10PCT")),
        ("SZ_MAIN_pre_20200313_unknown", 20200312, "SZ_MAIN", "optimistic", None,
         dict(limit_pct=0.10, rule_status="unknown", rule_id="SZSE_MAIN_UNKNOWN_PRE2020")),
        ("SZ_MAIN_20200313_segment", 20200313, "SZ_MAIN", "conservative", None,
         dict(limit_pct=0.05, rule_status="known", rule_id="SZSE_MAIN_2020_RISK_5PCT")),
        ("SZ_MAIN_post_20260706", 20260706, "SZ_MAIN", "conservative", None,
         dict(limit_pct=0.10, rule_id="SZSE_MAIN_2026_RISK_10PCT")),
        ("CHINEXT_pre_20200824", 20200823, "CHINEXT", "conservative", None,
         dict(limit_pct=0.05, rule_id="SZSE_CHINEXT_PRE2020_RISK_5PCT")),
        ("CHINEXT_post_20200824", 20200824, "CHINEXT", "conservative", None,
         dict(limit_pct=0.20, rule_id="SZSE_CHINEXT_20PCT")),
    ]
    boundary_results = []
    for name, day, board, mode, known, expected in cases:
        res = lp(board, day, mode, known)
        checks = {k: (res.get(k) == v) for k, v in expected.items()}
        boundary_results.append(dict(
            case=name, date=day, board=board, mode=mode, known_st_dates=known,
            observed=dict(limit_pct=res.get("limit_pct"), rule_id=res.get("rule_id"),
                          rule_status=res.get("rule_status"), st_status=res.get("st_status")),
            expected=expected, checks=checks, all_match=all(checks.values()),
            evidence_state="合成",
        ))
    stamp_pre = rule_mod.fee_rule(20230827)
    stamp_post = rule_mod.fee_rule(20230828)
    transfer_pre = rule_mod.fee_rule(20220428)
    transfer_post = rule_mod.fee_rule(20220429)
    fee_checks = [
        dict(case="stamp_pre_20230828", date=20230827, observed=stamp_pre["stamp_sell_rate"],
             expected=0.001, match=stamp_pre["stamp_sell_rate"] == 0.001,
             rule_id=stamp_pre["stamp_rule_id"], evidence_state="合成"),
        dict(case="stamp_post_20230828", date=20230828, observed=stamp_post["stamp_sell_rate"],
             expected=0.0005, match=stamp_post["stamp_sell_rate"] == 0.0005,
             rule_id=stamp_post["stamp_rule_id"], evidence_state="合成"),
        dict(case="transfer_pre_20220429", date=20220428, observed=transfer_pre["transfer_rate"],
             expected=0.00002, match=transfer_pre["transfer_rate"] == 0.00002,
             rule_id=transfer_pre["transfer_rule_id"], evidence_state="合成"),
        dict(case="transfer_post_20220429", date=20220429, observed=transfer_post["transfer_rate"],
             expected=0.00001, match=transfer_post["transfer_rate"] == 0.00001,
             rule_id=transfer_post["transfer_rule_id"], evidence_state="合成"),
    ]
    # check no 2026 rule segment starts before its effective date
    early_2026 = []
    for board, segs in rule_mod.LIMIT_SEGMENTS.items():
        for seg in segs:
            if "2026" in str(seg.get("rule_id", "")) and int(seg["start"]) < 20260706:
                early_2026.append(dict(board=board, rule_id=seg["rule_id"], start=seg["start"]))
    margin_2026_refs = []
    for p in (ROOT / "research" / "backtest" / "rules.py", ROOT / "research" / "backtest" / "config.py"):
        text = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if "20260710" in line or "t20260710" in line:
                margin_2026_refs.append(dict(path=rel(p), line=lineno, text=line.strip()[:200]))
    rule_audit = dict(
        rules_source_sha256=sha256_file(ROOT / "research/backtest/rules.py"),
        limit_boundary_cases=boundary_results,
        all_limit_boundaries_match=all(x["all_match"] for x in boundary_results),
        fee_boundary_cases=fee_checks,
        all_fee_boundaries_match=all(x["match"] for x in fee_checks),
        rule_2026_effective_date=20260706,
        rule_2026_used_before_effective_date=bool(early_2026),
        early_2026_segments=early_2026,
        margin_2026_disclosure_date=20260710,
        margin_2026_disclosure_hardcoded_in_rules_or_config=margin_2026_refs,
        margin_2026_policy=("仅作披露结构与生效时点语义参考，未写入历史规则或资格表；"
                            "历史两融资格缺失执行G-04失败关闭"),
        rule_segment_effective_date_gate="PASS" if (all(x["all_match"] for x in boundary_results)
                                                     and not early_2026) else "FAIL_CLOSED",
        evidence_state="真实",
    )

    # ---------- write outputs ----------
    out.update(
        share_capital_audit=dict(
            sources=sources_out, total_rows=len(sc_rows),
            gpcw_positive_symbols=len(gpcw_symbols),
            observed_symbols=len(observed), gbbq_covered_symbols=gbbq_covered_all,
            gbbq_covered_pct=overall_gbbq_pct, missing_years=missing_years,
            yearly=yearly,
            r7_crosscheck=dict(all_match=r7_cmp_ok, rows=compare),
            evidence_state="真实",
        ),
        pit_gates=gate_rows,
        pit_gate_overall=overall,
        current_st_name_snapshot=dict(active_symbols=len(current_st_names),
                                      policy="仅当前快照披露，禁止历史回填", evidence_state="真实"),
        rule_effective_date_audit=rule_audit,
        gates=dict(
            G_03_st=gate_rows[0]["status"],
            G_04_margin=gate_rows[1]["status"],
            G_05_float_shares=gate_rows[2]["status"],
            G_06_rule_effective_date=rule_audit["rule_segment_effective_date_gate"],
            G_07_next_stage_contract="四态标签函数已定义，待阶段报告抽检",
        ),
        stage1_status="FAIL_CLOSED_HOLD" if overall["fail_closed_triggered"] else "PASS",
        pit_record_contract_selftest=[
            dict(record=dict(effective_date=20200101, expiry_date=20201231), as_of=20200601,
                 visible=True),
            dict(record=dict(effective_date=20200101, expiry_date=20201231), as_of=20210101,
                 visible=False),
            dict(record=dict(effective_date=20210101, expiry_date=None), as_of=20200601,
                 visible=False),
        ],
    )
    out["pit_record_contract_selftest"] = [
        dict(x, match=pit_record_visible(x["record"], x["as_of"]) == x["visible"],
             evidence_state="合成")
        for x in out["pit_record_contract_selftest"]]
    write_json(EVID / "pit_qualification_audit.json", out)

    # ---------- Markdown ----------
    lines = []
    lines.append("# v2.5.0-R8 点时资格数据证据审计与失败关闭门禁")
    lines.append("")
    lines.append(f"- 生成时间：{now()}；版本：{R8_VERSION}；状态：**{out['stage1_status']}**（整体维持 HOLD / Research Only）")
    lines.append("- 证据状态：真实（数据库只读实测/R7冻结证据交叉核对）、合成（规则生效期边界测试）、未知（缺失点时字段）")
    lines.append("")
    lines.append("## 1. 点时数据契约")
    lines.append("")
    lines.append(f"- 契约：{out['contract']['rule']}")
    lines.append(f"- 缺失处理：{out['contract']['missing_policy']}")
    lines.append("")
    lines.append("## 2. 三项关键点时资格审计")
    lines.append("")
    lines.append("| 字段 | 可用性 | 时点覆盖率 | 缺失区间 | 受影响策略数 | 受影响指标数 | 门禁 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for g in gate_rows:
        mr = g["missing_ranges"][0] if g["missing_ranges"] else None
        lines.append(f"| {g['label']} | {g['available']} | {g['coverage_pct']}% | "
                     f"{mr['start']}–{mr['end']} | {g['affected_strategy_count']} | {g['affected_indicator_count']} | **{g['status']}** |")
    lines.append("")
    lines.append(f"- 受影响策略：{', '.join(overall['affected_strategies'])}；受影响指标：{', '.join(overall['affected_indicators'])}")
    lines.append(f"- 被阻断标记：`{overall['blocked_claim']}`；当前名单回填已阻断：True；默认全市场放行已阻断：True")
    lines.append("")
    lines.append("### 流通股本逐年独立复算（真实）")
    lines.append("")
    lines.append("| 年份 | 观察股票 | gbbq任意覆盖% | gbbq年内更新% | 缺失% | gpcw覆盖% | 退市股gbbq覆盖% |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for r in yearly:
        lines.append(f"| {r['year']} | {r['observed_symbols']} | {r['gbbq_any_pct']} | {r['gbbq_updated_in_year_pct']} | "
                     f"{r['gbbq_missing_pct']} | {r['gpcw_any_pct']} | {r['delisted_gbbq_any_pct']} |")
    lines.append("")
    lines.append(f"- R8独立复算与R7冻结逐年覆盖率一致：{r7_cmp_ok}；share_capital来源：{sources_out}")
    lines.append(f"- 当前名称ST快照：{len(current_st_names)}只活跃标的，仅披露不用于历史资格。")
    lines.append("")
    lines.append("## 3. 规则生效期边界（合成测试 + 真实规则表）")
    lines.append("")
    lines.append("| 测试 | 日期 | 板块 | 模式 | 期望 | 实测limit | 规则ID | 匹配 | 证据状态 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for x in boundary_results:
        lines.append(f"| {x['case']} | {x['date']} | {x['board']} | {x['mode']} | {x['expected'].get('limit_pct')} | "
                     f"{x['observed']['limit_pct']} | {x['observed']['rule_id']} | {x['all_match']} | {x['evidence_state']} |")
    lines.append("")
    lines.append(f"- 2026-07-06前误用2026规则段：{early_2026 or '无'}；G-06={rule_audit['rule_segment_effective_date_gate']}")
    lines.append(f"- 2026-07-10两融披露日期硬编码到历史规则/配置：{margin_2026_refs or '无'}（仅参考，未回溯）")
    lines.append(f"- 印花税/过户费分段边界测试全部匹配：{rule_audit['all_fee_boundaries_match']}")
    lines.append("")
    lines.append("## 4. 门禁结论")
    lines.append("")
    lines.append(f"- G-03 历史ST：**{gate_rows[0]['status']}**")
    lines.append(f"- G-04 历史融资融券：**{gate_rows[1]['status']}**")
    lines.append(f"- G-05 历史流通股本：**{gate_rows[2]['status']}**")
    lines.append(f"- G-06 规则生效期：**{rule_audit['rule_segment_effective_date_gate']}**")
    lines.append(f"- 阶段1整体：**{out['stage1_status']}**；真实回放已验证声明被阻断，维持 HOLD / Research Only")
    lines.append("")
    (EVID / "pit_qualification_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("R8 Stage1 written:", EVID / "pit_qualification_audit.json")
    print("Share capital overall coverage:", overall_gbbq_pct, "R7 crosscheck:", r7_cmp_ok)
    print("PIT gates:", [(g["field"], g["status"], g["affected_strategy_count"], g["affected_indicator_count"]) for g in gate_rows])
    print("Overall:", out["stage1_status"], "| rule boundaries:", rule_audit["all_limit_boundaries_match"], rule_audit["all_fee_boundaries_match"], "G06:", rule_audit["rule_segment_effective_date_gate"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
