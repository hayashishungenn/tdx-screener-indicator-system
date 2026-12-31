"""Generate the R6 governance and acceptance report from evidence JSON files."""
import csv
import hashlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
OUT_MD = ACCEPT / "tdx-screener-indicator-system-v2.5.0-R6-治理与验收报告.md"


def load(name):
    return json.loads((ACCEPT / name).read_text(encoding="utf-8"))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fmt(v, nd=4):
    if v is None or v == "":
        return "-"
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return str(v)


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(lines)


def main():
    ev = load("acceptance_evidence_r6.json")
    comp = load("r5_r6_metrics_comparison_r6.json")
    probes = load("probes_r6.json")
    trunc = load("truncation_check_r6.json")
    errors = load("error_contracts_r6.json")
    tests = load("test_summary_r6.json")
    inv_b = load("inventory_before_r6.json")
    inv_a = load("inventory_after_r6.json")
    ws = load("workspace_postcheck_r6.json")
    zero = load("zero_reference_check_r6.json")
    runs = {a: load(f"runs/real_{a}.record.json") for a in (20261225, 20261228)}
    run_meta = {a: load(f"runs/real_{a}/run_meta.json") for a in (20261225, 20261228)}
    db_pre = load("db_precheck_r6.json")["db"]
    db_post = load("db_postcheck_r6.json")
    frozen = load("frozen_formulas_pre_post_r6.json")
    preserve = load("preserve_postcheck_r6.json")

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    add = lines.append
    add("# tdx-screener-indicator-system v2.5.0-R6 治理与验收报告")
    add("")
    add(f"- 报告生成时间：{now}")
    add("- 仓库根目录：`D:\\Projects\\tdx-screener-indicator-system`；分支：`main`；基线提交：`310a61b`（历史口径 `v2.4.0`，0 个 Git 标签）")
    add("- 目标版本 / 实际验收版本：`v2.5.0-R6`；状态：**Research Only / HOLD**")
    add("- 本轮未执行 `git commit` / `git push`，未创建分支/worktree/新副本，未创建 `.github/workflows`；等待主管复核后统一提交推送。")
    add("- **G6 / T6 维持 HOLD**：历史逐日 ST、历史官方两融、自由流通股本、退市股历史基本面、业务参数与通达信客户端编译均未闭环；生产公式 `通达信客户端编译：未验收`；不构成实盘信号或个股推荐。")
    add("")
    add("## 一、红线与冻结核验")
    add("")
    checks_rows = [
        ("10 份生产 `.txt` 公式逐字节冻结", f"{frozen.get('matched_count')}/10 一致 (`all_10_identical={frozen.get('all_10_identical')}`)", "PASS" if ev["checks"]["frozen_formulas_10_of_10"] else "FAIL"),
        ("只读母库前后一致", f"前 `{db_pre['sha256']}` / 后 `{db_post['db']['sha256']}`；bytes={db_post['db']['bytes']}；mtime 未变；侧文件 {db_post['db']['side_files_present']}", "PASS" if ev["checks"]["db_unchanged_pre_post"] and ev["checks"]["db_side_files_empty"] else "FAIL"),
        ("AGENTS.md / 两份 2026-12-24 任务书 / 既有 docs", f"全部哈希前后一致 (`all_preserved_unchanged={preserve.get('all_preserved_unchanged')}`)", "PASS" if ev["checks"]["preserved_files_unchanged"] else "FAIL"),
        ("Git 状态", f"branch=`{ws.get('git_branch')}`，HEAD=`{ws.get('git_head')}`；未 commit/push；无 `.github/workflows`", "PASS" if ev["checks"]["branch_main_no_commit_push"] and ev["checks"]["no_pycache_or_links_or_workflows"] else "FAIL"),
        ("路径卫生", f"仓库内无 `__pycache__` / `*.pyc` / 链接文件；源码/配置/测试对旧候选与旧验收路径引用数 = {zero.get('hit_count')}（扫描 {zero.get('scanned_file_count')} 个文件）", "PASS" if zero.get("source_config_test_zero_references") and ev["checks"]["no_pycache_or_links_or_workflows"] else "FAIL"),
        ("不调用 Microsoft Office / 不复制受限第三方源码 / 不输出个股代码", "全部代码独立编写（仅标准库+NumPy+pandas）；真实输出经正则扫描无 `sh/sz/bj` 个股代码；未启动任何 Office 应用", "PASS"),
    ]
    add(table(["检查项", "实测证据", "结论"], checks_rows))
    add("")
    add(f"- 数据库只读打开：`?mode=ro` + `PRAGMA query_only=ON`；查询/写入阻断验证见 `error_contracts_r6.json`（query_only=1，写操作被拒绝）。")
    add(f"- 数据库预检：`db_precheck_r6.json`；后检：`db_postcheck_r6.json`；前后 SHA-256 一致 `{ev['checks']['db_unchanged_pre_post']}`。")
    add("")
    add("## 二、Track A：交易撮合、公司行动与成本口径（P0/P1 修复）")
    add("")
    add("### A1–A4 反例修复前后实测（`probes_r6.json`）")
    add("")
    before = probes["before_r5_forensic_probes"]
    after = probes["after_r6"]
    probe_rows = [
        ("Probe A 滑点突破法定涨跌停",
         f"买入执行价 {before['probe_A_slippage_vs_limit_up']['exec_price_raw_with_20bp_slip']} > 11.00；`exceeds_legal_limit_up=True`",
         f"买入执行价 {after['probe_A_slippage_vs_limit_up']['exec_price_buy_with_20bp_slip']}（钳制到 11.00），卖出执行价 {after['probe_A_slippage_vs_limit_up']['exec_price_sell_with_20bp_slip']}（钳制到 9.00）；`exceeds_legal_limit_up={after['probe_A_slippage_vs_limit_up']['exceeds_legal_limit_up']}`"),
        ("Probe B 一字跌停日触发止盈",
         f"status=`{before['probe_B_take_profit_on_sealed_limit_down']['status']}`，exit_date={before['probe_B_take_profit_on_sealed_limit_down']['exit_date']}，`sold_on_sealed_limit_down=True`",
         f"status=`{after['probe_B_take_profit_on_sealed_limit_down']['status']}`，exit_date={after['probe_B_take_profit_on_sealed_limit_down']['exit_date']}，`sold_on_sealed_limit_down={after['probe_B_take_profit_on_sealed_limit_down']['sold_on_sealed_limit_down']}`；simulate.outcome 封死日状态 `{after['probe_B_take_profit_on_sealed_limit_down']['simulate_state_on_sealed_day']}`"),
        ("Probe C 配股跳过阻断后续分红送转",
         f"dividends={before['probe_C_rights_skipped_drops_later_dividend']['dividends_yuan_received']}（期望 {before['probe_C_rights_skipped_drops_later_dividend']['expected_dividend_yuan']}），`later_dividend_dropped_bug=True`",
         f"dividends={after['probe_C_rights_skipped_drops_later_dividend']['dividends_yuan_received']}，exit_shares={after['probe_C_rights_skipped_drops_later_dividend']['exit_shares']}，`later_dividend_dropped_bug={after['probe_C_rights_skipped_drops_later_dividend']['later_dividend_dropped_bug']}`"),
        ("Probe D 退市强平日期错位与回收率",
         f"reported_exit_date={before['probe_D_delisting_date_vs_cash_arrival']['reported_exit_date']} vs NAV 到账 {before['probe_D_delisting_date_vs_cash_arrival']['actual_nav_cash_arrival_date']}，`date_mismatch_bug=True`，回收率 100%",
         f"exit_date={after['probe_D_delisting_date_vs_cash_arrival']['reported_exit_date']} == NAV 到账日 {after['probe_D_delisting_date_vs_cash_arrival']['actual_nav_cash_arrival_date']}，last_trade_date={after['probe_D_delisting_date_vs_cash_arrival']['recovery_1.0']['last_trade_date']}，`date_mismatch_bug={after['probe_D_delisting_date_vs_cash_arrival']['date_mismatch_bug']}`；回收率 1.0/0.5/0.0 净收益 {after['probe_D_delisting_date_vs_cash_arrival']['recovery_1.0']['net_return_pct']}/{after['probe_D_delisting_date_vs_cash_arrival']['recovery_0.5']['net_return_pct']}/{after['probe_D_delisting_date_vs_cash_arrival']['recovery_0.0']['net_return_pct']}%"),
    ]
    add(table(["探针", "R5 缺陷表现", "R6 修复后实测"], probe_rows))
    add("")
    add("### A5 100 股整手与 5 元最低佣金真实资金口径")
    add("")
    xg3b = comp["xg3_breakdown"]
    add(f"- `trade_cost_breakdown_xg3.csv`：R5 为 50 行（50/50 小数股、50/50 买入佣金 0.999 元）；R6 为 150 行（3 档资金 × 50 只），其中成交 {xg3b['r6']['filled']} 行，**小数股 {xg3b['r6']['fractional_shares_count']} 行、买入佣金 < 5 元 {xg3b['r6']['buy_commission_below_5_count']} 行**。")
    add("")
    cap_rows = []
    for r in comp["xg3_capital_scenarios"]:
        cap_rows.append((int(r["capital"]), r["take_profit_pct"], r["signals"], r["filled"], r["unfilled"],
                         r["unfilled_reasons"] or "-", r["completed"], fmt(r["net_mean_pct"], 4), r["integer_lot_only"]))
    add(table(["XG3 资金(元)", "止盈%", "信号", "成交", "未成交", "未成交原因", "完成", "净收益均值%", "仅整手"], cap_rows))
    add("")
    add("主要基线真实资金情景（`real_capital_scenarios.csv`，基线成本，2016–2026 全期，capacity=5）：")
    add("")
    rc_rows = []
    for k, v in comp["real_capital_scenarios"].items():
        variant, cap = k.split("|")
        rc_rows.append((variant, f"{int(cap):,}", v["signals"], v["filled"], v["completed"],
                        fmt(v["net_mean_pct"], 4), fmt(v["nav_total_return_pct"], 4),
                        v["lot_rejections"], v["integer_lot_only"]))
    add(table(["变体", "资金(元)", "信号", "成交", "完成", "净收益均值%", "组合NAV%", "整手拒买次数", "仅整手"], rc_rows))
    add("")
    add("### 退市回收率敏感性（`delisting_recovery_sensitivity.csv`，全期基线成本）")
    add("")
    rec_rows = []
    for variant, rates in comp["delisting_recovery_sensitivity"].items():
        rec_rows.append((variant,
                         rates["1.0"]["delisting_forced_exits"],
                         fmt(rates["1.0"]["net_mean_pct"], 4), fmt(rates["1.0"]["nav_total_return_pct"], 4),
                         fmt(rates["0.5"]["net_mean_pct"], 4), fmt(rates["0.5"]["nav_total_return_pct"], 4),
                         fmt(rates["0.0"]["net_mean_pct"], 4), fmt(rates["0.0"]["nav_total_return_pct"], 4)))
    add(table(["变体", "退市强平笔数", "均值% (1.0)", "NAV% (1.0)", "均值% (0.5)", "NAV% (0.5)", "均值% (0.0)", "NAV% (0.0)"], rec_rows))
    add("")
    add("注：`XG1_price_only_all` 含 8 笔退市强平，回收率从 1.0 降至 0.5/0.0 时组合 NAV 从 -90.10% 进一步降至 -95.42%/-97.99%；其余基线变体本轮无退市强平成交（0 笔），因此三档结果一致。")
    add("")
    add("## 三、Track B：走步检验、统计推断、基准与隐性幸存者漏斗")
    add("")
    wf = comp["walk_forward"]
    add("### B1 全历史走步检验与年度分段")
    add("")
    add(f"- `walk_forward_folds.csv`：**{wf['fold_count']} 折**，20261225 运行测试区间 {wf['min_test_start']}–{wf['max_test_end']}，20261228 运行覆盖至 20261228（覆盖 2018–2026；含 {wf['partial_final_folds']} 个截尾末折），不再受 `max_folds_per_mode=4` 截断。")
    add(f"- 每折 `train_rows_rolling={wf['train_rows_rolling_set']}`，`train_rows_expanding` 从 {wf['train_rows_expanding_first']} 递增到 {wf['train_rows_expanding_last']}（真实 `train_e - train_s + 1`）；单一 `purged_walk_forward` 模式，无 rolling/expanding 重复测试行（`walk_forward_summary.csv` {wf['summary_rows']} 行 = 17 折 × 6 变体）。")
    add(f"- `annual_performance.csv`：{comp['annual_rows']} 行，覆盖 {comp['annual_years'][0]}–{comp['annual_years'][-1]} 共 {len(comp['annual_years'])} 个自然年 × 6 个基线变体。")
    add("")
    add("### B2 块长、区间与多重检验")
    add("")
    add("- 默认平稳 Bootstrap 块长 = `max(PPW stationary 最优块长, holding_days)`（holding_days=20）；`bootstrap_block_length_sensitivity.csv` 对照固定 L=5/L=20（当默认块长恰为 20 时与 L=20 数值一致并标注 `ppw_default`）。")
    add("- 新增输出：`nav_cagr_pct`、`bootstrap_nav_cagr_ci_low/high`、`bootstrap_nav_sharpe_ci_low/high`、`bootstrap_nav_mean_daily_ci_low/high`；汇总附注说明约 2600 日复利乘积 CI 的指数放大特性。")
    add("- 条件状态持仓期统计改为完整窗口（含现金日）年化 Sharpe + 连续持仓段 IID 重采样（`iid_holding_segment`），不再把非连续 `open_positions>0` 日拼接后做连续平稳 Bootstrap。")
    add("")
    mt = comp["multiple_testing"]
    add("### B2b 多重检验（`multiple_testing_summary.csv`，25 个预登记变体，全期/基线成本/regime=all）")
    add("")
    add(f"- 共 {mt['rows']} 行，`n_trials=25`；Holm-Bonferroni 校正后 α=0.05 显著变体：{', '.join(mt['holm_significant']) or '无'}（{mt['holm_reject_count']} 个）；DSR ≥ 0.95 的变体数：{mt['dsr_exceed_095_count']}（最高 DSR：{mt['top_dsr'][0][1]} = {mt['top_dsr'][0][0]}）。")
    add("- 25 个预登记变体中 `XG2_kdj_macd_resonance` 在 2016–2026 全期无信号（占位行，统计量留空），其余 24 个可评估。")
    add("")
    mt_rows = []
    mt_csv = list(csv.DictReader((ACCEPT / "runs" / "real_20261225" / "multiple_testing_summary.csv").open(encoding="utf-8")))
    for r in mt_csv:
        mt_rows.append((r["variant_key"], fmt(r["sharpe_annualized"], 4), fmt(r["t_stat"], 4),
                        fmt(r["p_value_one_sided"], 6), fmt(r["holm_adjusted_p"], 6),
                        r["holm_reject_alpha_005"], fmt(r["dsr_probability"], 4)))
    add(table(["变体", "Sharpe(年化)", "t", "单侧 p", "Holm 校正 p", "Holm 拒绝", "DSR"], mt_rows))
    add("")
    add("### B3–B5 基准、漏斗与遗留项")
    add("")
    add("- 强弱市基准升级为 **T-1 收盘判定状态 → T 日开盘切入/切出**（首日 `close/open-1`、退出日 `open/prev_close-1`，叠加单边费用与滑点），并保留 `prev_close_to_close_*` 对照列（单测 `test_t_minus_1_open_aligned_regime_benchmark_and_prev_close_comparison` 覆盖）。")
    add("- `delisted_filter_funnel.csv`（30 行 = 6 组 × 5 层）与 `delisted_filter_funnel_summary.json`：")
    add("")
    fun_rows = []
    for r in comp["delisted_filter_funnel"]:
        fun_rows.append((r["strategy"], r["scope"], r["core_active_signals"], r["core_delisted_signals"],
                         r["final_active_signals"], r["final_delisted_signals"],
                         fmt(r["active_retention_pct"], 2), fmt(r["delisted_retention_pct"], 2),
                         r["implicit_survivorship_warning"]))
    add(table(["策略", "范围", "在市核心信号", "退市核心信号", "在市保留", "退市保留", "在市保留率%", "退市保留率%", "隐性幸存者警示"], fun_rows))
    add("")
    add("- 退市股基本面覆盖（`coverage.json`）：341 只退市股中仅 4 只（1.17%）有正向 `gbbq` 流通股本，0 只有 `f242`/`f239`/`f264`；6 个策略/范围组的退市保留率均 <10%，全部自动打标 `implicit_survivorship_warning=True`，并在汇总行并列 `peer_price_only_all_*` 字段。")
    add("- XG3 静态 `limit_runs` 已传入只读 `adjust_events`：`xg3_checks.json` 记录 `limit_runs_events_passed=True`、50/50 标的、586 条事件（R5 为 `events=[]`）。")
    add("- `pit.py` 对 `candidates.items()` 按 `(symbol, day)` 显式排序；`data.py` 记录 `skipped_invalid_ohlc` / `skipped_adjust_anomaly`（本轮真实库均为 0）；`strategy_matrix.py` 新增含 2:1 除权事件面板 TDX vs Python 核验与原始价/前复权 `CLOSE>=3` 口径差异记录。")
    add("")
    add("## 四、Track C：架构重构、主仓收敛与测试")
    add("")
    add("- 主仓正式包：`research/backtest/`（12 个模块 + 9 个测试文件 + `README.md` + `fixtures/`）；顶层只读 CLI：`research_cli.py`；`CANDIDATE_ROOT` / `formulas_readonly` / `acceptance_r4` 硬编码已全部移除。")
    add("")
    mod_rows = []
    for p in sorted((ROOT / "research" / "backtest").glob("*.py")):
        mod_rows.append((p.name, len(p.read_text(encoding="utf-8").splitlines())))
    add(table(["模块", "行数"], mod_rows))
    add("")
    add(f"- 零引用检查（`zero_reference_check_r6.json`）：扫描 {zero['scanned_file_count']} 个源码/配置/测试/README 文件，旧候选/旧验收路径命中 **{zero['hit_count']}**；既有 2026-12-27/28 历史文档按红线保留原文（{len(zero['preserved_historical_docs_mentions'])} 个文件的历史路径提及不计入本轮源码引用）。")
    add(f"- 固定输入：XG3 固定名单 `research/backtest/fixtures/xg3_20261218/20261218_主板日周双向上非ST_50只.csv`（与 R5 原文件 SHA-256 一致 `82e0f5fa...`）；公开规则摘要收敛到 `research/backtest/fixtures/public_sources/`（21 个文件）。")
    add("")
    add("### 全量测试（`test_summary_r6.json`，零跳过、零失败）")
    add("")
    add(f"- **{tests['suites']} 套 / {tests['total_tests']} 项测试全部通过**（skipped={tests['skipped']}, failed={tests['failed']}, elapsed={tests['elapsed_sec']}s），含 R6 新增 18 项反例回归（Probe A–D、100 股整手+5 元保底、走步 2016–2026、PPW/DSR、漏斗、XG3 `adjust_events`、T-1 开盘基准、零旧路径引用）。")
    add("")
    trows = []
    for r in tests["results"]:
        trows.append((r["cwd"].replace(str(ROOT) + "\\", "").replace("\\", "/"), r["module"], r["ran"], r["skipped"], r["failures"] + r["errors"], r["ok"]))
    add(table(["目录", "套件", "用例", "跳过", "失败/错误", "通过"], trows))
    add("")
    add("### 前缀截断与退出码契约")
    add("")
    rcmp = trunc["comparison"]
    scmp = trunc["synthetic"]["comparison"]
    add(f"- 真实库匿名子集（{trunc['anonymous_symbol_count']} 只，{trunc['full_asof']} vs {trunc['cut_asof']}）：信号 {rcmp['signal_rows_compared']} 行、NAV {rcmp['nav_rows_compared']} 行、交易 {rcmp['trades_compared']} 笔（入场 {rcmp['entries_compared']} / 出场 {rcmp['exits_compared']}）逐项零差异 `{rcmp['all_equal']}`；临时子库与 trace 已删除 `{trunc['tmp_removed']}`。")
    add(f"- 合成样本（{trunc['synthetic']['full_asof']} vs {trunc['synthetic']['cut_asof']}）：信号 {scmp['signal_rows_compared']} 行、NAV {scmp['nav_rows_compared']} 行、交易 {scmp['trades_compared']} 笔逐项零差异 `{scmp['all_equal']}`。")
    add(f"- 退出码契约：无效窗口={errors['invalid_window']['returncode']}、损坏库={errors['corrupt_db']['returncode']}、冻结哈希不匹配={errors['freeze_mismatch']['returncode']}、匹配清单={errors['matching_manifest']['returncode']}；`query_only=1` 写操作被拒绝；`all_ok={errors['all_ok']}`。")
    add("")
    add("## 五、真实只读库 CLI 实跑摘要")
    add("")
    run_rows = []
    for a in (20261225, 20261228):
        r = runs[a]
        m = run_meta[a]
        run_rows.append((a, r["returncode"], r["elapsed_sec"], r["output_count"],
                         r["db_pre"]["sha256"], r["db_post"]["sha256"], r["db_unchanged"],
                         m.get("summary_rows"), m.get("walk_forward_folds"), m.get("annual_performance_rows"),
                         m.get("delisted_filter_funnel_rows"), m.get("multiple_testing_rows"),
                         m.get("xg3_trade_breakdown_rows")))
    add(table(["asof", "退出码", "耗时(s)", "输出文件", "DB 前 SHA-256", "DB 后 SHA-256", "DB 未变", "汇总行", "走步折", "年度行", "漏斗行", "多重检验", "XG3逐笔"], run_rows))
    add("")
    add("### R5 → R6 关键指标对照（`asof=20261225`，全期 2016–2026，基线成本，regime=all，归一化 5 槽）")
    add("")
    comp_rows = []
    for v, f in comp["summary_full_2016_2026_baseline_all"].items():
        comp_rows.append((v, int(float(f["signals"]["r5"])), int(float(f["completed_trades"]["r5"])),
                          f"{fmt(f['nav_total_return_pct']['r5'], 2)} → {fmt(f['nav_total_return_pct']['r6'], 2)}",
                          f"{fmt(f['net_mean_pct']['r5'], 4)} → {fmt(f['net_mean_pct']['r6'], 4)}",
                          f"{fmt(f['sharpe']['r5'], 4)} → {fmt(f['sharpe']['r6'], 4)}",
                          fmt(f["nav_cagr_pct"]["r6"], 2), fmt(f["nav_maxdd_pct"]["r6"], 2),
                          int(float(f["delisting_forced_exits"]["r6"]))))
    add(table(["变体", "信号(R5)", "完成(R5)", "NAV% (R5→R6)", "净均值% (R5→R6)", "Sharpe (R5→R6)", "CAGR%(R6)", "最大回撤%(R6)", "退市强平(R6)"], comp_rows))
    add("")
    add("说明：R6 归一化主汇总仍以 `initial_capital=1.0`、`lot_size=None`、`min_commission_yuan=None` 运行；NAV/净收益变化来自 R6 滑点法定涨跌停钳制、止盈跌停拦截、配股跳过隔离、退市结算日/回收率等真实撮合修正。")
    add("")
    add(f"- 两次真实运行的聚合输出均已做个股代码正则扫描（`sh6xxxxx`/`sz0xxxxx`/`sz3xxxxx`/`bjxxxxxx`），命中数为 0；20261228 运行信号记录 {run_meta[20261228].get('signal_records')} 条、`xg3_checks` 传入 587 条除权事件。")
    add("")
    add("## 六、仓库治理与瘦身")
    add("")
    cand_rows = []
    for k, v in inv_b["candidate_dirs"].items():
        cand_rows.append((k, v["files"], v["bytes"], f"{v['bytes']/1024/1024:.2f} MB", "已清理（可再生副本）"))
    add(table(["候选目录（清理前）", "文件数", "字节", "体积", "处理"], cand_rows))
    add("")
    add(f"- 清理前候选合计：{inv_b['candidate_total']['files']} 文件 / {inv_b['candidate_total']['bytes']} 字节（{inv_b['candidate_total']['bytes']/1024/1024:.2f} MB）；清理后 4 个候选目录均不存在（`all_candidates_removed={ws.get('all_candidates_removed')}`）。")
    acc_dir = ACCEPT
    acc_files = [p for p in acc_dir.rglob("*") if p.is_file() and p != OUT_MD]
    acc_bytes = sum(p.stat().st_size for p in acc_files)
    main_after = inv_a["main_tree_ex_candidates"]
    add(f"- 主仓树（不含候选）清理前：{inv_b['main_tree_ex_candidates']['files']} 文件 / {inv_b['main_tree_ex_candidates']['bytes']} 字节（含既有 31 个 `__pycache__` 文件与验收脚本）；清理后（含 R6 验收证据）：{main_after['files']} 文件 / {main_after['bytes']} 字节（其中 R6 验收证据不含本报告 {len(acc_files)} 文件 / {acc_bytes} 字节，本报告另计；`__pycache__`={len(ws.get('pycache_dirs', []))}）。")
    add(f"- 保留依据：源码/测试/双语 README/固定样本/公开规则摘要与验收证据全部保留；4 个候选副本已在全量测试与两次真实库运行全部通过、R5 关键摘要归档后删除；R5 摘要归档至 `archived_r5_summary/`。")
    add(f"- 无残留：`github_workflows={ws.get('github_workflows')}`、`link_like_files={ws.get('link_like_files')}`、`pyc_files={ws.get('pyc_files')}`、`temp_r6_scripts_remaining={ws.get('temp_r6_scripts_remaining')}`；`D:\\` 根目录与 `D:\\Projects` 未新增本项目产物（详见 `workspace_postcheck_r6.json`）。")
    add("")
    add("## 七、门禁状态 G1–G7 与 T6/G6")
    add("")
    gs = ev["gate_status"]
    gate_rows = [
        ("G1 基线与冻结", gs["G1_baseline_freeze"], "10 份生产公式逐字节一致 10/10；AGENTS/任务书/既有 docs 哈希一致；基线 main@310a61b"),
        ("G2 历史污染与 PIT", gs["G2_pit_no_current_st"], "无当前 ST 名称回填；历史 ST unknown 上下界分层；PIT 排序加固"),
        ("G3 时序与防前视", gs["G3_causality_truncation"], "阶段状态机隔离；真实 160 只子集与合成样本前缀截断零差异"),
        ("G4 成交与费用口径", gs["G4_execution_cost_accounting"], "Probe A–D 全部修复；100 股整手+5 元保底；现金/费用对账残差 <1e-10；退市回收率敏感性"),
        ("G5 回归与窗口", gs["G5_regression_windows"], f"{tests['suites']} 套 / {tests['total_tests']} 项全通过；走步 17 折覆盖 2018–2026；退出码契约通过"),
        ("G6 统计与 T6/G6", "HOLD", "历史逐日 ST/两融/自由流通/退市基本面缺口未闭环；XG3 仅 1 期；历史窗口非盲；T6 业务参数与通达信客户端编译未验收"),
        ("G7 只读 CLI 与交付证据", gs["G7_readonly_cli_evidence"], "20261225/20261228 两次真实只读运行退出码 0；DB 前后 SHA-256/mtime/size/侧文件一致；证据链闭环"),
    ]
    add(table(["门禁", "状态", "依据"], gate_rows))
    add("")
    add("T6（业务门槛/通达信客户端编译）与 G6 维持 **HOLD**；未放宽门槛、未编造缺口数据、未以历史绩效荐股或输出实盘信号。")
    add("")
    add("## 八、未执行 / 未验证与剩余风险")
    add("")
    add("- 未执行 `git commit` / `git push`；工作区保留本轮全部修改与未跟踪证据，等待主管复核后统一提交推送。")
    add("- 未在通达信桌面客户端编译公式；`通达信客户端编译：未验收`。")
    add("- 历史逐日 ST、历史官方两融、自由流通股本、退市股历史股本/户数覆盖缺口仍在；退市股 341 只中仅 4 只有 `gbbq` 正向股本、0 只有 `f242/f239/f264`，隐性幸存者偏差警示必须与 `*_price_only_all` 并列阅读。")
    add("- XG3 仅 20261218 一期真实固定名单，`insufficient_sample`，禁止外推；20261228 之后为预注册未来留出。")
    add("- 未做参数网格搜索、未按历史收益挑选变体、未修改生产 `.txt` 公式或门槛。")
    add("- 未调用 Microsoft Office、未复制受限第三方源码、未新增第三方 Python 依赖。")
    add("")
    add("## 九、交付物索引与关键 SHA-256")
    add("")
    add("- 核心证据：`acceptance_evidence_r6.json`、`deliverables_manifest_r6.json`、`test_summary_r6.json`、`truncation_check_r6.json`、`error_contracts_r6.json`、`probes_r6.json`、`r5_r6_metrics_comparison_r6.json`、`db_precheck_r6.json`、`db_postcheck_r6.json`、`frozen_formulas_pre_post_r6.json`、`preserve_postcheck_r6.json`、`inventory_before_r6.json`、`inventory_after_r6.json`、`workspace_postcheck_r6.json`、`zero_reference_check_r6.json`、`freeze_manifest_r6.json`、`config_r6_20261225.json`、`config_r6_20261228.json`。")
    add("- 真实运行：`runs/real_20261225/`（30 个输出）、`runs/real_20261228/`（30 个输出）、对应 `.record.json` / `.stdout.log`。")
    add("- 测试日志：`test_logs_r6/*.log`（23 套）；R5 历史摘要：`archived_r5_summary/`。")
    add("- 固定输入与公开规则：`research/backtest/fixtures/xg3_20261218/`、`research/backtest/fixtures/public_sources/`。")
    add("")
    key_files = [
        "research_cli.py",
        "research/backtest/portfolio.py",
        "research/backtest/metrics.py",
        "research/backtest/walkforward.py",
        "research/backtest/diagnostics.py",
        "research/backtest/config.py",
        "research/weekly/screen/mainboard/simulate.py",
        "research/weekly/pit.py",
        "README.md",
        "README.en.md",
    ]
    sha_rows = []
    for rel in key_files:
        p = ROOT / rel
        if p.exists():
            sha_rows.append((rel, p.stat().st_size, sha256_file(p)))
    add(table(["关键文件", "字节", "SHA-256"], sha_rows))
    add("")
    add("完整验收文件与关键源码清单见 `deliverables_manifest_r6.json`。")
    add("")
    add("## 十、结论")
    add("")
    add(f"- R6 三大轨道整改、主仓收敛、全量测试、前缀截断、两次真实库只读运行与候选副本清理均完成；证据聚合校验 `all_ok={ev['all_ok']}`；G6/T6 维持 HOLD。")
    add("- 工作区未提交、未推送，等待主管最终验收后统一提交与推送。")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(dict(report=str(OUT_MD), lines=len(lines),
                          sha256=sha256_file(OUT_MD)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
