"""R8 Stage 2: 500/1000-day rolling causal-prefix validation for six indicators.

Real index sh000300 data only; uses existing R7 formula engine read-only.
I01/I04 full formulas depend on non-PIT snapshot fields and are marked 未知;
their PIT-proxy core subformulas and I02/I03/I05/I06 real index targets are
validated on rolling windows.  No strategy or formula code is copied.
"""
import csv
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import DB_PATH, EVID, R8_VERSION, now, write_json
from research.backtest.indicators import (INDICATORS, _check_core, _prefix_check,
                                          make_env)

WINDOWS = {
    500: [(0, 500, False), (500, 1000, False), (1000, 1500, False),
          (1500, 2000, False), (2000, 2500, False), (2170, 2670, True)],
    1000: [(0, 1000, False), (1000, 2000, False), (1670, 2670, True)],
}
FULL_FORMULA_NON_PIT = {"I01", "I04"}


def load_index_rows():
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    rows = con.execute(
        "SELECT date,open_raw,high_raw,low_raw,close_raw,volume_lots FROM index_daily "
        "WHERE symbol='sh000300' AND date BETWEEN 20160101 AND 20261228 ORDER BY date").fetchall()
    con.close()
    return rows


def make_arrays(rows):
    arr = np.asarray(rows, dtype=float)
    o, h, l, c = arr[:, 1] / 100, arr[:, 2] / 100, arr[:, 3] / 100, arr[:, 4] / 100
    vol = np.maximum(arr[:, 5], 1.0)
    amt = c * vol
    return (c, o, h, l, vol, amt), [int(x[0]) for x in rows]


def main():
    rows = load_index_rows()
    arrays, dates = make_arrays(rows)
    out = dict(
        generated_at=now(), research_version=R8_VERSION, status="HOLD / Research Only",
        input=dict(source="D:\\Projects\\stockdata\\a_share_prices.db index_daily sh000300",
                   rows=len(rows), first_date=dates[0] if dates else None,
                   last_date=dates[-1] if dates else None,
                   query_only=True, evidence_state="真实"),
        design=dict(
            window_lengths=[500, 1000],
            cut_rule="每个窗口保留最后100个交易日作为前缀截断检验区；比较完整窗口与截断至cut的公式输出在[:cut]逐位一致",
            overlap_declaration=("每长度前段窗口非重叠；尾部窗口与前一个窗口重叠330个交易日以覆盖最后区间，"
                                 "已逐窗标注overlaps_previous；不做收益统计或独立样本计数"),
            no_lookahead_rule="仅使用窗口内截至各bar的可见价格序列；纯价量指标验证结果标真实；I01/I04完整公式依赖非PIT快照字段标未知",
            tdx_client_compile="通达信客户端编译：未验证/未测试",
        ),
        windows=[],
        indicators={},
    )
    per_indicator_ok = {}
    summary_rows = []
    for L, defs in WINDOWS.items():
        for start, end, overlaps in defs:
            sub = tuple(x[start:end] for x in arrays)
            sub_dates = dates[start:end]
            env, funcs, shape, mask = make_env(sub)
            cut = max(1, len(sub_dates) - 100)
            win_entry = dict(window_length=L, start=start, end_index=end,
                             start_date=sub_dates[0], end_date=sub_dates[-1],
                             effective_rows=len(sub_dates), cut=cut,
                             cut_date=sub_dates[min(cut, len(sub_dates) - 1)],
                             overlaps_previous=overlaps,
                             evidence_state="真实")
            out["windows"].append(win_entry)
            for item in INDICATORS:
                key = item["key"]
                code = (Path(__file__).resolve().parents[1] / item["file"]).read_text(encoding="utf-8")
                ind = out["indicators"].setdefault(key, dict(
                    key=key, file=item["file"],
                    full_formula_state=("未知" if key in FULL_FORMULA_NON_PIT else "真实"),
                    full_formula_note=("CAPITAL/FINVALUE/FINONE/NAMELIKE等当前快照非PIT，完整公式历史回放状态未知"
                                       if key in FULL_FORMULA_NON_PIT else "纯价量/指数价格公式，历史真实指数可复核"),
                    windows=[], targets={}, all_prefix_ok=True,
                ))
                if key in FULL_FORMULA_NON_PIT:
                    core = _check_core(item, env, funcs, shape, mask, cut, sub)
                    ok = bool(core["all_prefix_ok"])
                    ind["windows"].append(dict(
                        window_length=L, start_date=sub_dates[0], end_date=sub_dates[-1],
                        effective_rows=len(sub_dates), cut=cut,
                        mode="pit_proxy_core_subformula", ok=ok,
                        any_nonzero=core["any_nonzero"], all_changing=core["all_changing"],
                        targets=core["targets"], evidence_state="真实",
                        proxy_note="PIT proxy core subformula only; full formula unknown",
                    ))
                    summary_rows.append(dict(
                        indicator=key, window_length=L, start_date=sub_dates[0],
                        end_date=sub_dates[-1], effective_rows=len(sub_dates), cut=cut,
                        mode="pit_proxy_core_subformula", ok=ok,
                        full_formula_state="未知",
                        evidence_state="真实"))
                    per_indicator_ok.setdefault(key, []).append(ok)
                    ind["all_prefix_ok"] = ind["all_prefix_ok"] and ok
                else:
                    target_results = {}
                    ok_all = True
                    for tgt in item["target_tests"]:
                        res = _prefix_check(code, env, funcs, shape, mask, tgt, cut)
                        target_results[tgt] = res
                        ok_all = ok_all and bool(res.get("ok"))
                        per_indicator_ok.setdefault(key, []).append(bool(res.get("ok")))
                    ind["windows"].append(dict(
                        window_length=L, start_date=sub_dates[0], end_date=sub_dates[-1],
                        effective_rows=len(sub_dates), cut=cut, mode="full_formula",
                        ok=ok_all, targets=target_results, evidence_state="真实",
                    ))
                    ind["targets"].update(target_results)
                    ind["all_prefix_ok"] = ind["all_prefix_ok"] and ok_all
                    summary_rows.append(dict(
                        indicator=key, window_length=L, start_date=sub_dates[0],
                        end_date=sub_dates[-1], effective_rows=len(sub_dates), cut=cut,
                        mode="full_formula", ok=ok_all, full_formula_state="真实",
                        evidence_state="真实"))
    out["all_real_index_prefix_windows_ok"] = all(
        x["ok"] for rows_ in [summary_rows] for x in rows_)
    out["indicator_summary"] = {
        "I01": dict(full_formula_state="未知", evidence_state="真实",
                    note="完整公式非PIT快照字段，历史回放状态未知；仅PIT代理核心子公式真实指数滚动窗口前缀核验"),
        "I02": dict(full_formula_state="真实", evidence_state="真实"),
        "I03": dict(full_formula_state="真实", evidence_state="真实"),
        "I04": dict(full_formula_state="未知", evidence_state="真实",
                    note="完整公式FINANCE/FINONE/NAMELIKE非PIT，历史回放状态未知；仅PIT代理核心子公式真实指数滚动窗口前缀核验"),
        "I05": dict(full_formula_state="真实", evidence_state="真实"),
        "I06": dict(full_formula_state="真实", evidence_state="真实"),
    }
    write_json(EVID / "indicator_walkforward_validation.json", out)
    with open(EVID / "indicator_walkforward_summary.csv", "w", encoding="utf-8", newline="") as fh:
        fields = ["indicator", "window_length", "start_date", "end_date",
                  "effective_rows", "cut", "mode", "ok", "full_formula_state",
                  "evidence_state"]
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(summary_rows)
    print("Indicator walk-forward written:", EVID / "indicator_walkforward_validation.json")
    print("Windows:", len(out["windows"]), "summary rows:", len(summary_rows),
          "all_ok:", out["all_real_index_prefix_windows_ok"])
    print("Per indicator all ok:", {k: all(v) for k, v in per_indicator_ok.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
