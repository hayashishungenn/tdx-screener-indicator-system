"""R8 continuation: official PIT source remediation and 000877.SZ public control case.

Does not fetch network data, buy credits, write the database or change lists.
The control case is used to test the date-specific PIT contract and fail-closed
policy; the supplied public facts are not claimed as locally re-fetched.
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import DB_PATH, R8_VERSION, now, read_json, write_json
from r8_gates import EVIDENCE_STATES, pit_record_visible, validate_state_rows

CONT = Path(__file__).resolve().parents[1] / "evidence" / "v2.5.0-R8-resume-20261229"
CONTROL_SYMBOL_CANDIDATES = ["sz000877", "000877", "000877.SZ"]


def main():
    out = dict(
        generated_at=now(), research_version=R8_VERSION, status="HOLD / Research Only",
        scope="官方点时源补充研究与000877.SZ公开控制案例；不联网抓取、不购买积分、不写库、不生成交易指令",
        network_policy=dict(executor_network_fetch=False, credits_purchased=False,
                            bulk_network_calls=0, note="仅记录主管提供的官方文档编号/公告标识与本地只读库交叉核对"),
        official_source_references=[
            dict(source="Tushare stock_st", doc_id="397", category="历史ST/风险警示状态",
                 intended_pit_semantics="按证券与生效/失效日期查询历史ST状态；未知日期不可用当前名称回填",
                 access_status="not_fetched_no_subscription_no_bulk_network",
                 data_ingested=False, gap_remaining=True, evidence_state="未知"),
            dict(source="Tushare margin_secs", doc_id="326", category="历史融资融券资格变动",
                 intended_pit_semantics="按证券与资格变更生效日期查询历史两融资格；仅生效期及之后可用",
                 access_status="not_fetched_no_subscription_no_bulk_network",
                 data_ingested=False, gap_remaining=True, evidence_state="未知"),
            dict(source="Tushare daily_basic", doc_id="32", category="每日股本/流通股本/自由流通股本",
                 intended_pit_semantics="按交易日获取当日total_share/float_share/free_share等，禁止用当前股本回填历史",
                 access_status="not_fetched_no_subscription_no_bulk_network",
                 data_ingested=False, gap_remaining=True, evidence_state="未知"),
            dict(source="深圳证券交易所风险警示与两融相关公告", id="t20261203_624245",
                 category="公开规则/资格变动案例依据",
                 intended_pit_semantics="仅适用于公告生效日及之后；生效前历史状态不得被本次ST/两融移除回填",
                 access_status="identifier_supplied_by_supervisor_not_fetched",
                 data_ingested=False, evidence_state="真实"),
            dict(source="巨潮资讯公告", id="1225704616",
                 category="公开公司公告案例依据",
                 intended_pit_semantics="公告日/生效日语义按原文；执行者未联网复核公告正文",
                 access_status="identifier_supplied_by_supervisor_not_fetched",
                 data_ingested=False, evidence_state="真实"),
        ],
        control_case_000877=dict(
            symbol="000877.SZ",
            supplied_public_facts=[
                dict(date=20261203, fact="停牌", effective_date=20261203,
                     expiry_date=20261203, source_ids=["t20261203_624245", "1225704616"],
                     evidence_state="真实"),
                dict(date=20261204, fact="被实施ST/风险警示", effective_date=20261204,
                     expiry_date=None, source_ids=["t20261203_624245", "1225704616"],
                     evidence_state="真实"),
                dict(date=20261204, fact="融资融券资格移除", effective_date=20261204,
                     expiry_date=None, source_ids=["t20261203_624245", "1225704616"],
                     evidence_state="真实"),
            ],
            verification_note="公开控制案例事实由主管于本轮提供（深交所t20261203_624245/巨潮1225704616）；执行者未联网抓取原文，也未将其冒充本地已入库数据",
        ),
    )

    # local read-only DB cross-check for bars/current snapshot (not historical ST/margin source)
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    found = None
    for cand in CONTROL_SYMBOL_CANDIDATES:
        row = con.execute("SELECT symbol,name,board,active_status FROM stocks WHERE symbol=?",
                          (cand,)).fetchone()
        if row:
            found = dict(symbol=str(row[0]), name=str(row[1] or ""), board=str(row[2] or ""),
                         active_status=str(row[3] or ""))
            break
    bars = []
    if found:
        bars = [dict(date=int(r[0]), volume_shares=float(r[1] or 0), close_raw=int(r[2] or 0))
                for r in con.execute(
                    "SELECT date,volume_shares,close_raw FROM daily_prices "
                    "WHERE symbol=? AND date BETWEEN 20261125 AND 20261211 ORDER BY date",
                    (found["symbol"],))]
        sc = con.execute(
            "SELECT date,float_a_shares,source FROM share_capital WHERE symbol=? AND date<=20261228 "
            "ORDER BY date DESC LIMIT 3", (found["symbol"],)).fetchall()
        sc_rows = [dict(date=int(r[0]), float_a_shares=float(r[1]) if r[1] is not None else None,
                        source=str(r[2] or "")) for r in sc]
    else:
        sc_rows = []
    con.close()
    bar_map = {b["date"]: b for b in bars}
    obs_1203 = bar_map.get(20261203)
    obs_1204 = bar_map.get(20261204)
    local_crosscheck = dict(
        symbol_found=found, bars_20261125_20261211=bars,
        latest_share_capital=sc_rows,
        observation_20261203=obs_1203,
        observation_20261204=obs_1204,
        suspension_20261203_consistent_with_local_bars=(
            obs_1203 is None or (obs_1203.get("volume_shares") == 0)),
        resumed_20261204_consistent_with_local_bars=(
            obs_1204 is not None and obs_1204.get("volume_shares", 0) > 0),
        current_snapshot_only=dict(name=(found or {}).get("name"),
                                   policy="当前名称/状态仅作快照披露，不能回填历史ST/两融资格"),
        evidence_state="真实",
    )
    out["control_case_000877"]["local_db_crosscheck"] = local_crosscheck

    # PIT contract boundary test on the public control case
    tests = []
    st_rec = dict(effective_date=20261204, expiry_date=None)
    margin_rec = dict(effective_date=20261204, expiry_date=None)
    susp_rec = dict(effective_date=20261203, expiry_date=20261203)
    for name, rec, dates in [
        ("ST_20261204", st_rec, [(20261202, False), (20261203, False), (20261204, True), (20261205, True)]),
        ("margin_removed_20261204", margin_rec,
         [(20261202, False), (20261203, False), (20261204, True), (20261205, True)]),
        ("suspension_20261203", susp_rec,
         [(20261202, False), (20261203, True), (20261204, False)]),
    ]:
        checks = []
        for d, expected in dates:
            got = pit_record_visible(rec, d)
            checks.append(dict(as_of=d, visible=got, expected=expected, match=got == expected))
        tests.append(dict(case=name, record=rec, checks=checks,
                          all_match=all(x["match"] for x in checks),
                          evidence_state="合成"))
    out["pit_contract_control_tests"] = tests
    out["control_case_rule"] = dict(
        rule=("20261203停牌仅当日有效；20261204起ST状态与两融资格移除生效；"
              "不得将20261204后状态回填至20261203及之前，也不得因停牌当日缺失K线而默认放行历史资格"),
        all_contract_tests_match=all(x["all_match"] for x in tests),
        evidence_state="合成",
    )

    # remaining gaps and fail-closed decision
    pit_orig = read_json(Path(__file__).resolve().parents[1] / "evidence/v2.5.0-R8/pit_qualification_audit.json")
    out["remaining_gaps"] = [
        "Tushare 397/326/32 仅记录文档编号与用途，本次未购买积分、未批量联网、未导入任何数据",
        "历史逐日ST、官方两融资格、自由流通股本仍缺全区间PIT记录；控制案例仅验证单日生效期契约，不补齐2016–2026全库",
        "当前快照名称/当前两融/当前股本禁止回填历史；ST/两融/流通股本三项继续FAIL_CLOSED",
        "XG3历史多期仍缺逐周两融/时点ST/历史股本；需取得完整PIT数据后方可能重评",
    ]
    out["pit_gate_after_continuation"] = dict(
        original_fail_closed_fields=pit_orig["pit_gate_overall"]["fail_closed_fields"],
        original_status=pit_orig["stage1_status"],
        remains_fail_closed=True,
        verdict="HOLD / Research Only",
        evidence_state="未知",
    )
    rows_state = (out["official_source_references"] + out["control_case_000877"]["supplied_public_facts"]
                  + tests + [out["control_case_rule"], out["pit_gate_after_continuation"]]
                  + [local_crosscheck])
    out["four_state_audit"] = validate_state_rows(rows_state)
    write_json(CONT / "pit_source_remediation_control_case.json", out)

    lines = [
        "# R8 续验：官方点时源补充研究与 000877.SZ 公开控制案例", "",
        f"- 生成时间：{now()}；版本：{R8_VERSION}；状态：**HOLD / Research Only**",
        "- 约束：未联网抓取、未购买积分、未导入数据、未写库、未生成交易或荐股内容。", "",
        "## 官方源参考（仅登记，未拉取）", "",
        "| 来源 | 文档/公告编号 | 用途 | 访问状态 | 证据状态 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in out["official_source_references"]:
        lines.append(f"| {s['source']} | {s.get('doc_id') or s.get('id')} | {s['category']} | {s['access_status']} | {s['evidence_state']} |")
    lines += ["", "## 000877.SZ 控制案例", "",
              f"- 主管提供公开事实：2026-12-03 停牌；2026-12-04 ST/风险警示与两融资格移除生效（来源标识 t20261203_624245、1225704616）。",
              f"- 本地只读库交叉核对：找到标的={bool(found)}；20261203停牌一致={local_crosscheck['suspension_20261203_consistent_with_local_bars']}；"
              f"20261204恢复交易一致={local_crosscheck['resumed_20261204_consistent_with_local_bars']}；当前名称快照仅披露（真实）。",
              f"- PIT契约测试：ST/两融移除自20261204可见、20261203不可见；停牌仅20261203可见；全部匹配={out['control_case_rule']['all_contract_tests_match']}（合成测试）。",
              f"- 四态抽检：{out['four_state_audit']['total']}行，无效{out['four_state_audit']['invalid_count']}，合规={out['four_state_audit']['all_valid']}。",
              "", "## 结论", "",
              "- 官方源补充仍需完整PIT数据导入与覆盖审计；当前三项资格继续FAIL_CLOSED，维持HOLD / Research Only。", ""]
    (CONT / "pit_source_remediation_control_case.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("R8 continuation PIT control written:", CONT / "pit_source_remediation_control_case.json")
    print("Control symbol found:", bool(found), "| bars:", len(bars),
          "| suspension match:", local_crosscheck["suspension_20261203_consistent_with_local_bars"],
          "| resume match:", local_crosscheck["resumed_20261204_consistent_with_local_bars"])
    print("Contract tests all match:", out["control_case_rule"]["all_contract_tests_match"],
          "| four-state valid:", out["four_state_audit"]["all_valid"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
