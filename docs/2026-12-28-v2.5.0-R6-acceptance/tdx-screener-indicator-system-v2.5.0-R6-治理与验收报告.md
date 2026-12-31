# tdx-screener-indicator-system v2.5.0-R6 治理与验收报告

- 报告生成时间：2026-12-28 23:18:52
- 仓库根目录：`D:\Projects\tdx-screener-indicator-system`；分支：`main`；基线提交：`310a61b`（历史口径 `v2.4.0`，0 个 Git 标签）
- 目标版本 / 实际验收版本：`v2.5.0-R6`；状态：**Research Only / HOLD**
- 本轮未执行 `git commit` / `git push`，未创建分支/worktree/新副本，未创建 `.github/workflows`；等待主管复核后统一提交推送。
- **G6 / T6 维持 HOLD**：历史逐日 ST、历史官方两融、自由流通股本、退市股历史基本面、业务参数与通达信客户端编译均未闭环；生产公式 `通达信客户端编译：未验收`；不构成实盘信号或个股推荐。

## 一、红线与冻结核验

| 检查项 | 实测证据 | 结论 |
| --- | --- | --- |
| 10 份生产 `.txt` 公式逐字节冻结 | 10/10 一致 (`all_10_identical=True`) | PASS |
| 只读母库前后一致 | 前 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47` / 后 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`；bytes=3426447360；mtime 未变；侧文件 [] | PASS |
| AGENTS.md / 两份 2026-12-24 任务书 / 既有 docs | 全部哈希前后一致 (`all_preserved_unchanged=True`) | PASS |
| Git 状态 | branch=`main`，HEAD=`310a61bce515a9f5e29ac9cb403e670ceb107d68`；未 commit/push；无 `.github/workflows` | PASS |
| 路径卫生 | 仓库内无 `__pycache__` / `*.pyc` / 链接文件；源码/配置/测试对旧候选与旧验收路径引用数 = 0（扫描 83 个文件） | PASS |
| 不调用 Microsoft Office / 不复制受限第三方源码 / 不输出个股代码 | 全部代码独立编写（仅标准库+NumPy+pandas）；真实输出经正则扫描无 `sh/sz/bj` 个股代码；未启动任何 Office 应用 | PASS |

- 数据库只读打开：`?mode=ro` + `PRAGMA query_only=ON`；查询/写入阻断验证见 `error_contracts_r6.json`（query_only=1，写操作被拒绝）。
- 数据库预检：`db_precheck_r6.json`；后检：`db_postcheck_r6.json`；前后 SHA-256 一致 `True`。

## 二、Track A：交易撮合、公司行动与成本口径（P0/P1 修复）

### A1–A4 反例修复前后实测（`probes_r6.json`）

| 探针 | R5 缺陷表现 | R6 修复后实测 |
| --- | --- | --- |
| Probe A 滑点突破法定涨跌停 | 买入执行价 11.01198 > 11.00；`exceeds_legal_limit_up=True` | 买入执行价 11.0（钳制到 11.00），卖出执行价 9.0（钳制到 9.00）；`exceeds_legal_limit_up=False` |
| Probe B 一字跌停日触发止盈 | status=`止盈`，exit_date=20240104，`sold_on_sealed_limit_down=True` | status=`顺延`，exit_date=20260104，`sold_on_sealed_limit_down=False`；simulate.outcome 封死日状态 `待退出` |
| Probe C 配股跳过阻断后续分红送转 | dividends=0.0（期望 1000.0），`later_dividend_dropped_bug=True` | dividends=1200.0，exit_shares=200.0，`later_dividend_dropped_bug=False` |
| Probe D 退市强平日期错位与回收率 | reported_exit_date=20240104 vs NAV 到账 20240109，`date_mismatch_bug=True`，回收率 100% | exit_date=20240105 == NAV 到账日 20240105，last_trade_date=20240104，`date_mismatch_bug=False`；回收率 1.0/0.5/0.0 净收益 -20.0/-60.0/-100.0% |

### A5 100 股整手与 5 元最低佣金真实资金口径

- `trade_cost_breakdown_xg3.csv`：R5 为 50 行（50/50 小数股、50/50 买入佣金 0.999 元）；R6 为 150 行（3 档资金 × 50 只），其中成交 139 行，**小数股 0 行、买入佣金 < 5 元 0 行**。

| XG3 资金(元) | 止盈% | 信号 | 成交 | 未成交 | 未成交原因 | 完成 | 净收益均值% | 仅整手 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100000 | 0.0 | 50 | 39 | 11 | insufficient_cash_min_lot:11 | 39 | -1.1256 | True |
| 500000 | 0.0 | 50 | 50 | 0 | - | 50 | -0.6452 | True |
| 2000000 | 0.0 | 50 | 50 | 0 | - | 50 | -0.6401 | True |
| 100000 | 10.0 | 50 | 39 | 11 | insufficient_cash_min_lot:11 | 39 | -1.1256 | True |
| 500000 | 10.0 | 50 | 50 | 0 | - | 50 | -0.6452 | True |
| 2000000 | 10.0 | 50 | 50 | 0 | - | 50 | -0.6401 | True |

主要基线真实资金情景（`real_capital_scenarios.csv`，基线成本，2016–2026 全期，capacity=5）：

| 变体 | 资金(元) | 信号 | 成交 | 完成 | 净收益均值% | 组合NAV% | 整手拒买次数 | 仅整手 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | 100,000 | 4024 | 297 | 296 | 2.2789 | 118.9207 | 1.0 | True |
| XG1_legacy | 500,000 | 4024 | 297 | 296 | 2.1795 | 111.1063 | 0.0 | True |
| XG1_legacy | 2,000,000 | 4024 | 297 | 296 | 2.1795 | 109.5263 | 0.0 | True |
| XG2_legacy | 100,000 | 1863 | 296 | 295 | 2.5463 | 218.7809 | 2.0 | True |
| XG2_legacy | 500,000 | 1863 | 298 | 297 | 2.5270 | 196.8262 | 0.0 | True |
| XG2_legacy | 2,000,000 | 1863 | 298 | 297 | 2.5271 | 195.3183 | 0.0 | True |
| XG4_legacy | 100,000 | 610 | 127 | 127 | 5.3858 | 179.6990 | 2.0 | True |
| XG4_legacy | 500,000 | 610 | 128 | 128 | 5.3539 | 181.9239 | 0.0 | True |
| XG4_legacy | 2,000,000 | 610 | 128 | 128 | 5.3539 | 182.6157 | 0.0 | True |
| XG1_main | 100,000 | 2255 | 246 | 246 | 2.8427 | 199.2722 | 0.0 | True |
| XG1_main | 500,000 | 2255 | 246 | 246 | 2.8427 | 188.5836 | 0.0 | True |
| XG1_main | 2,000,000 | 2255 | 246 | 246 | 2.8427 | 186.9421 | 0.0 | True |
| XG2_main | 100,000 | 1153 | 236 | 236 | 2.9194 | 146.2605 | 0.0 | True |
| XG2_main | 500,000 | 1153 | 236 | 236 | 2.9194 | 141.7162 | 0.0 | True |
| XG2_main | 2,000,000 | 1153 | 236 | 236 | 2.9194 | 140.2644 | 0.0 | True |
| XG4_main | 100,000 | 138 | 65 | 65 | 3.5847 | 41.2347 | 0.0 | True |
| XG4_main | 500,000 | 138 | 65 | 65 | 3.5847 | 36.6117 | 0.0 | True |
| XG4_main | 2,000,000 | 138 | 65 | 65 | 3.5847 | 35.7487 | 0.0 | True |

### 退市回收率敏感性（`delisting_recovery_sensitivity.csv`，全期基线成本）

| 变体 | 退市强平笔数 | 均值% (1.0) | NAV% (1.0) | 均值% (0.5) | NAV% (0.5) | 均值% (0.0) | NAV% (0.0) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_price_only_all | 8 | -1.7302 | -90.1002 | -2.4489 | -95.4232 | -3.2975 | -97.9942 |
| XG2_price_only_all | 0 | 0.7836 | -4.2324 | 0.7836 | -4.2324 | 0.7836 | -4.2324 |
| XG4_price_only_all | 0 | 0.0641 | -32.4980 | 0.0641 | -32.4980 | 0.0641 | -32.4980 |
| XG1_legacy | 0 | 2.1795 | 109.6562 | 2.1795 | 109.6562 | 2.1795 | 109.6562 |
| XG2_legacy | 0 | 2.5271 | 195.0760 | 2.5271 | 195.0760 | 2.5271 | 195.0760 |
| XG4_legacy | 0 | 5.3539 | 183.0585 | 5.3539 | 183.0585 | 5.3539 | 183.0585 |

注：`XG1_price_only_all` 含 8 笔退市强平，回收率从 1.0 降至 0.5/0.0 时组合 NAV 从 -90.10% 进一步降至 -95.42%/-97.99%；其余基线变体本轮无退市强平成交（0 笔），因此三档结果一致。

## 三、Track B：走步检验、统计推断、基准与隐性幸存者漏斗

### B1 全历史走步检验与年度分段

- `walk_forward_folds.csv`：**17 折**，20261225 运行测试区间 20181116–20261225，20261228 运行覆盖至 20261228（覆盖 2018–2026；含 1 个截尾末折），不再受 `max_folds_per_mode=4` 截断。
- 每折 `train_rows_rolling=['500']`，`train_rows_expanding` 从 500 递增到 2420（真实 `train_e - train_s + 1`）；单一 `purged_walk_forward` 模式，无 rolling/expanding 重复测试行（`walk_forward_summary.csv` 102 行 = 17 折 × 6 变体）。
- `annual_performance.csv`：66 行，覆盖 2016–2026 共 11 个自然年 × 6 个基线变体。

### B2 块长、区间与多重检验

- 默认平稳 Bootstrap 块长 = `max(PPW stationary 最优块长, holding_days)`（holding_days=20）；`bootstrap_block_length_sensitivity.csv` 对照固定 L=5/L=20（当默认块长恰为 20 时与 L=20 数值一致并标注 `ppw_default`）。
- 新增输出：`nav_cagr_pct`、`bootstrap_nav_cagr_ci_low/high`、`bootstrap_nav_sharpe_ci_low/high`、`bootstrap_nav_mean_daily_ci_low/high`；汇总附注说明约 2600 日复利乘积 CI 的指数放大特性。
- 条件状态持仓期统计改为完整窗口（含现金日）年化 Sharpe + 连续持仓段 IID 重采样（`iid_holding_segment`），不再把非连续 `open_positions>0` 日拼接后做连续平稳 Bootstrap。

### B2b 多重检验（`multiple_testing_summary.csv`，25 个预登记变体，全期/基线成本/regime=all）

- 共 25 行，`n_trials=25`；Holm-Bonferroni 校正后 α=0.05 显著变体：XG1_legacy_resonance_ge5, XG4_S_DROP2（2 个）；DSR ≥ 0.95 的变体数：0（最高 DSR：XG4_S_DROP2 = 0.9098）。
- 25 个预登记变体中 `XG2_kdj_macd_resonance` 在 2016–2026 全期无信号（占位行，统计量留空），其余 24 个可评估。

| 变体 | Sharpe(年化) | t | 单侧 p | Holm 校正 p | Holm 拒绝 | DSR |
| --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | 0.4016 | 1.3065 | 0.095694 | 0.956936 | False | 0.1582 |
| XG1_legacy_isolated_lt5 | 0.4710 | 1.5323 | 0.062729 | 0.752751 | False | 0.2185 |
| XG1_legacy_resonance_ge10 | 0.8580 | 2.7912 | 0.002625 | 0.055130 | False | 0.6890 |
| XG1_legacy_resonance_ge5 | 0.8844 | 2.8771 | 0.002007 | 0.046150 | True | 0.7241 |
| XG1_main | 0.5589 | 1.8182 | 0.034516 | 0.517734 | False | 0.3122 |
| XG1_no_c_lt_m60 | 0.3511 | 1.1422 | 0.126686 | 1.000000 | False | 0.1218 |
| XG1_no_no_crs | 0.2855 | 0.9288 | 0.176499 | 1.000000 | False | 0.0837 |
| XG1_price_only_active | 0.6030 | 1.9617 | 0.024900 | 0.430421 | False | 0.3634 |
| XG1_price_only_all | -0.5529 | -1.7987 | 0.963967 | 1.000000 | False | 0.0000 |
| XG2_kdj_filter | 0.7441 | 2.4207 | 0.007745 | 0.147158 | False | 0.5507 |
| XG2_kdj_macd_resonance | - | - | - | - | False | - |
| XG2_legacy | 0.5131 | 1.6692 | 0.047537 | 0.665518 | False | 0.2604 |
| XG2_macd_filter | 0.0678 | 0.2206 | 0.412715 | 1.000000 | False | 0.0176 |
| XG2_main | 0.4687 | 1.5248 | 0.063657 | 0.752751 | False | 0.2176 |
| XG2_price_only_active | 0.6083 | 1.9789 | 0.023912 | 0.430421 | False | 0.3706 |
| XG2_price_only_all | 0.1303 | 0.4239 | 0.335822 | 1.000000 | False | 0.0297 |
| XG2_wave_prio | 0.7893 | 2.5678 | 0.005118 | 0.102360 | False | 0.6089 |
| XG2_weak_rebound | 0.5080 | 1.6526 | 0.049203 | 0.665518 | False | 0.2551 |
| XG4_S_DROP2 | 1.0875 | 3.5379 | 0.000202 | 0.004841 | True | 0.9098 |
| XG4_S_GAPUP | 0.8674 | 2.8218 | 0.002388 | 0.052526 | False | 0.7011 |
| XG4_S_HALVE | 0.1129 | 0.3673 | 0.356703 | 1.000000 | False | 0.0246 |
| XG4_legacy | 0.5824 | 1.8947 | 0.029068 | 0.465094 | False | 0.3358 |
| XG4_main | 0.2833 | 0.9216 | 0.178360 | 1.000000 | False | 0.0823 |
| XG4_price_only_active | 0.2787 | 0.9067 | 0.182291 | 1.000000 | False | 0.0776 |
| XG4_price_only_all | -0.0167 | -0.0543 | 0.521663 | 1.000000 | False | 0.0091 |

### B3–B5 基准、漏斗与遗留项

- 强弱市基准升级为 **T-1 收盘判定状态 → T 日开盘切入/切出**（首日 `close/open-1`、退出日 `open/prev_close-1`，叠加单边费用与滑点），并保留 `prev_close_to_close_*` 对照列（单测 `test_t_minus_1_open_aligned_regime_benchmark_and_prev_close_comparison` 覆盖）。
- `delisted_filter_funnel.csv`（30 行 = 6 组 × 5 层）与 `delisted_filter_funnel_summary.json`：

| 策略 | 范围 | 在市核心信号 | 退市核心信号 | 在市保留 | 退市保留 | 在市保留率% | 退市保留率% | 隐性幸存者警示 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1 | legacy | 5493 | 446 | 4012 | 12 | 73.04 | 2.69 | True |
| XG1 | mainboard | 5493 | 446 | 2251 | 4 | 40.98 | 0.90 | True |
| XG2 | legacy | 2325 | 187 | 1860 | 3 | 80.00 | 1.60 | True |
| XG2 | mainboard | 2325 | 187 | 1153 | 0 | 49.59 | 0.00 | True |
| XG4 | legacy | 1088 | 194 | 609 | 1 | 55.97 | 0.52 | True |
| XG4 | mainboard | 1088 | 194 | 138 | 0 | 12.68 | 0.00 | True |

- 退市股基本面覆盖（`coverage.json`）：341 只退市股中仅 4 只（1.17%）有正向 `gbbq` 流通股本，0 只有 `f242`/`f239`/`f264`；6 个策略/范围组的退市保留率均 <10%，全部自动打标 `implicit_survivorship_warning=True`，并在汇总行并列 `peer_price_only_all_*` 字段。
- XG3 静态 `limit_runs` 已传入只读 `adjust_events`：`xg3_checks.json` 记录 `limit_runs_events_passed=True`、50/50 标的、586 条事件（R5 为 `events=[]`）。
- `pit.py` 对 `candidates.items()` 按 `(symbol, day)` 显式排序；`data.py` 记录 `skipped_invalid_ohlc` / `skipped_adjust_anomaly`（本轮真实库均为 0）；`strategy_matrix.py` 新增含 2:1 除权事件面板 TDX vs Python 核验与原始价/前复权 `CLOSE>=3` 口径差异记录。

## 四、Track C：架构重构、主仓收敛与测试

- 主仓正式包：`research/backtest/`（12 个模块 + 9 个测试文件 + `README.md` + `fixtures/`）；顶层只读 CLI：`research_cli.py`；`CANDIDATE_ROOT` / `formulas_readonly` / `acceptance_r4` 硬编码已全部移除。

| 模块 | 行数 |
| --- | --- |
| __init__.py | 8 |
| config.py | 276 |
| data.py | 509 |
| diagnostics.py | 867 |
| indicators.py | 553 |
| metrics.py | 1170 |
| portfolio.py | 799 |
| rules.py | 337 |
| runner.py | 544 |
| signals.py | 362 |
| strategy_matrix.py | 398 |
| test_r1_causal_truncation.py | 116 |
| test_r1_cli.py | 225 |
| test_r1_indicators.py | 35 |
| test_r1_portfolio.py | 262 |
| test_r3_cli.py | 108 |
| test_r3_fixes.py | 685 |
| test_r5_fixes.py | 788 |
| test_r6_fixes.py | 670 |
| walkforward.py | 396 |

- 零引用检查（`zero_reference_check_r6.json`）：扫描 83 个源码/配置/测试/README 文件，旧候选/旧验收路径命中 **0**；既有 2026-12-27/28 历史文档按红线保留原文（2 个文件的历史路径提及不计入本轮源码引用）。
- 固定输入：XG3 固定名单 `research/backtest/fixtures/xg3_20261218/20261218_主板日周双向上非ST_50只.csv`（与 R5 原文件 SHA-256 一致 `82e0f5fa...`）；公开规则摘要收敛到 `research/backtest/fixtures/public_sources/`（21 个文件）。

### 全量测试（`test_summary_r6.json`，零跳过、零失败）

- **23 套 / 179 项测试全部通过**（skipped=0, failed=0, elapsed=55.91s），含 R6 新增 18 项反例回归（Probe A–D、100 股整手+5 元保底、走步 2016–2026、PPW/DSR、漏斗、XG3 `adjust_events`、T-1 开盘基准、零旧路径引用）。

| 目录 | 套件 | 用例 | 跳过 | 失败/错误 | 通过 |
| --- | --- | --- | --- | --- | --- |
| scripts | test_tdx_engine | 14 | 0 | 0 | True |
| scripts | test_backtest_external_entries | 3 | 0 | 0 | True |
| scripts | test_backtest_v22 | 3 | 0 | 0 | True |
| scripts | test_backtest_v23 | 6 | 0 | 0 | True |
| scripts | test_backtest_watch_pool | 4 | 0 | 0 | True |
| scripts | test_backtest_q4_limit_streaks | 1 | 0 | 0 | True |
| scripts | test_r1_tdx_engine | 5 | 0 | 0 | True |
| research/weekly | test_factors | 4 | 0 | 0 | True |
| research/weekly | test_risk | 4 | 0 | 0 | True |
| research/weekly | test_r1_factors_pit | 2 | 0 | 0 | True |
| research/weekly/screen | test_weekly_pool | 14 | 0 | 0 | True |
| research/weekly/screen | test_r1_fixes | 3 | 0 | 0 | True |
| research/weekly/screen/mainboard | test_strategy | 28 | 0 | 0 | True |
| research/weekly/screen/mainboard | test_backtest_truthfulness | 7 | 0 | 0 | True |
| research/weekly/screen/mainboard | test_r1_fixes | 5 | 0 | 0 | True |
| research/backtest | test_r1_portfolio | 13 | 0 | 0 | True |
| research/backtest | test_r1_causal_truncation | 4 | 0 | 0 | True |
| research/backtest | test_r1_indicators | 1 | 0 | 0 | True |
| research/backtest | test_r1_cli | 2 | 0 | 0 | True |
| research/backtest | test_r3_fixes | 20 | 0 | 0 | True |
| research/backtest | test_r3_cli | 2 | 0 | 0 | True |
| research/backtest | test_r5_fixes | 16 | 0 | 0 | True |
| research/backtest | test_r6_fixes | 18 | 0 | 0 | True |

### 前缀截断与退出码契约

- 真实库匿名子集（160 只，20261228 vs 20261130）：信号 775 行、NAV 14080 行、交易 775 笔（入场 179 / 出场 179）逐项零差异 `True`；临时子库与 trace 已删除 `True`。
- 合成样本（20261231 vs 20261230）：信号 10 行、NAV 8450 行、交易 40 笔逐项零差异 `True`。
- 退出码契约：无效窗口=2、损坏库=3、冻结哈希不匹配=4、匹配清单=0；`query_only=1` 写操作被拒绝；`all_ok=True`。

## 五、真实只读库 CLI 实跑摘要

| asof | 退出码 | 耗时(s) | 输出文件 | DB 前 SHA-256 | DB 后 SHA-256 | DB 未变 | 汇总行 | 走步折 | 年度行 | 漏斗行 | 多重检验 | XG3逐笔 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261225 | 0 | 525.85 | 30 | 4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47 | 4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47 | True | 2919 | 17 | 66 | 30 | 25 | 150 |
| 20261228 | 0 | 500.97 | 30 | 4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47 | 4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47 | True | 2919 | 17 | 66 | 30 | 25 | 150 |

### R5 → R6 关键指标对照（`asof=20261225`，全期 2016–2026，基线成本，regime=all，归一化 5 槽）

| 变体 | 信号(R5) | 完成(R5) | NAV% (R5→R6) | 净均值% (R5→R6) | Sharpe (R5→R6) | CAGR%(R6) | 最大回撤%(R6) | 退市强平(R6) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | 4024 | 296 | 113.52 → 109.66 | 2.2200 → 2.1795 | 0.4083 → 0.4016 | 7.25 | -45.80 | 0 |
| XG1_main | 2255 | 246 | 190.64 → 186.49 | 2.8843 → 2.8427 | 0.5649 → 0.5589 | 10.46 | -36.11 | 0 |
| XG1_price_only_all | 5939 | 366 | -94.84 → -90.10 | -2.3834 → -1.7302 | -0.7146 → -0.5529 | -19.63 | -91.62 | 8 |
| XG1_price_only_active | 5493 | 317 | 312.10 → 304.29 | 3.0863 → 3.0484 | 0.6093 → 0.6030 | 14.11 | -42.21 | 0 |
| XG2_legacy | 1863 | 297 | 195.08 → 195.08 | 2.5271 → 2.5271 | 0.5131 → 0.5131 | 10.77 | -42.78 | 0 |
| XG2_main | 1153 | 236 | 137.26 → 139.63 | 2.9035 → 2.9194 | 0.4646 → 0.4687 | 8.61 | -51.76 | 0 |
| XG2_price_only_all | 2512 | 348 | -5.31 → -4.23 | 0.7714 → 0.7836 | 0.1266 → 0.1303 | -0.41 | -62.39 | 0 |
| XG2_price_only_active | 2325 | 322 | 297.65 → 301.76 | 2.9951 → 3.0081 | 0.6048 → 0.6083 | 14.04 | -49.75 | 0 |
| XG4_legacy | 610 | 128 | 183.06 → 183.06 | 5.3539 → 5.3539 | 0.5824 → 0.5824 | 10.33 | -31.20 | 0 |
| XG4_main | 138 | 65 | 35.49 → 35.49 | 3.5847 → 3.5847 | 0.2833 → 0.2833 | 2.91 | -26.71 | 0 |
| XG4_price_only_all | 1282 | 247 | -40.14 → -32.50 | -0.1392 → 0.0641 | -0.0563 → -0.0167 | -3.65 | -55.42 | 0 |
| XG4_price_only_active | 1088 | 168 | 49.61 → 49.61 | 2.0818 → 2.0818 | 0.2787 → 0.2787 | 3.88 | -41.78 | 0 |

说明：R6 归一化主汇总仍以 `initial_capital=1.0`、`lot_size=None`、`min_commission_yuan=None` 运行；NAV/净收益变化来自 R6 滑点法定涨跌停钳制、止盈跌停拦截、配股跳过隔离、退市结算日/回收率等真实撮合修正。

- 两次真实运行的聚合输出均已做个股代码正则扫描（`sh6xxxxx`/`sz0xxxxx`/`sz3xxxxx`/`bjxxxxxx`），命中数为 0；20261228 运行信号记录 46965 条、`xg3_checks` 传入 587 条除权事件。

## 六、仓库治理与瘦身

| 候选目录（清理前） | 文件数 | 字节 | 体积 | 处理 |
| --- | --- | --- | --- | --- |
| candidate-2026-12-27-310a61b | 79 | 1328480 | 1.27 MB | 已清理（可再生副本） |
| candidate-2026-12-27-v2.5.0-research | 222 | 8245400 | 7.86 MB | 已清理（可再生副本） |
| candidate-2026-12-27-v2.5.0-r3 | 210 | 13332497 | 12.71 MB | 已清理（可再生副本） |
| candidate-2026-12-27-v2.5.0-r4 | 202 | 11495138 | 10.96 MB | 已清理（可再生副本） |

- 清理前候选合计：713 文件 / 34401515 字节（32.81 MB）；清理后 4 个候选目录均不存在（`all_candidates_removed=True`）。
- 主仓树（不含候选）清理前：184 文件 / 2736741 字节（含既有 31 个 `__pycache__` 文件与验收脚本）；清理后（含 R6 验收证据）：320 文件 / 26873012 字节（其中 R6 验收证据不含本报告 121 文件 / 23329731 字节，本报告另计；`__pycache__`=0）。
- 保留依据：源码/测试/双语 README/固定样本/公开规则摘要与验收证据全部保留；4 个候选副本已在全量测试与两次真实库运行全部通过、R5 关键摘要归档后删除；R5 摘要归档至 `archived_r5_summary/`。
- 无残留：`github_workflows=[]`、`link_like_files=[]`、`pyc_files=[]`、`temp_r6_scripts_remaining=[]`；`D:\` 根目录与 `D:\Projects` 未新增本项目产物（详见 `workspace_postcheck_r6.json`）。

## 七、门禁状态 G1–G7 与 T6/G6

| 门禁 | 状态 | 依据 |
| --- | --- | --- |
| G1 基线与冻结 | PASS | 10 份生产公式逐字节一致 10/10；AGENTS/任务书/既有 docs 哈希一致；基线 main@310a61b |
| G2 历史污染与 PIT | PASS | 无当前 ST 名称回填；历史 ST unknown 上下界分层；PIT 排序加固 |
| G3 时序与防前视 | PASS | 阶段状态机隔离；真实 160 只子集与合成样本前缀截断零差异 |
| G4 成交与费用口径 | PASS | Probe A–D 全部修复；100 股整手+5 元保底；现金/费用对账残差 <1e-10；退市回收率敏感性 |
| G5 回归与窗口 | PASS | 23 套 / 179 项全通过；走步 17 折覆盖 2018–2026；退出码契约通过 |
| G6 统计与 T6/G6 | HOLD | 历史逐日 ST/两融/自由流通/退市基本面缺口未闭环；XG3 仅 1 期；历史窗口非盲；T6 业务参数与通达信客户端编译未验收 |
| G7 只读 CLI 与交付证据 | PASS | 20261225/20261228 两次真实只读运行退出码 0；DB 前后 SHA-256/mtime/size/侧文件一致；证据链闭环 |

T6（业务门槛/通达信客户端编译）与 G6 维持 **HOLD**；未放宽门槛、未编造缺口数据、未以历史绩效荐股或输出实盘信号。

## 八、未执行 / 未验证与剩余风险

- 未执行 `git commit` / `git push`；工作区保留本轮全部修改与未跟踪证据，等待主管复核后统一提交推送。
- 未在通达信桌面客户端编译公式；`通达信客户端编译：未验收`。
- 历史逐日 ST、历史官方两融、自由流通股本、退市股历史股本/户数覆盖缺口仍在；退市股 341 只中仅 4 只有 `gbbq` 正向股本、0 只有 `f242/f239/f264`，隐性幸存者偏差警示必须与 `*_price_only_all` 并列阅读。
- XG3 仅 20261218 一期真实固定名单，`insufficient_sample`，禁止外推；20261228 之后为预注册未来留出。
- 未做参数网格搜索、未按历史收益挑选变体、未修改生产 `.txt` 公式或门槛。
- 未调用 Microsoft Office、未复制受限第三方源码、未新增第三方 Python 依赖。

## 九、交付物索引与关键 SHA-256

- 核心证据：`acceptance_evidence_r6.json`、`deliverables_manifest_r6.json`、`test_summary_r6.json`、`truncation_check_r6.json`、`error_contracts_r6.json`、`probes_r6.json`、`r5_r6_metrics_comparison_r6.json`、`db_precheck_r6.json`、`db_postcheck_r6.json`、`frozen_formulas_pre_post_r6.json`、`preserve_postcheck_r6.json`、`inventory_before_r6.json`、`inventory_after_r6.json`、`workspace_postcheck_r6.json`、`zero_reference_check_r6.json`、`freeze_manifest_r6.json`、`config_r6_20261225.json`、`config_r6_20261228.json`。
- 真实运行：`runs/real_20261225/`（30 个输出）、`runs/real_20261228/`（30 个输出）、对应 `.record.json` / `.stdout.log`。
- 测试日志：`test_logs_r6/*.log`（23 套）；R5 历史摘要：`archived_r5_summary/`。
- 固定输入与公开规则：`research/backtest/fixtures/xg3_20261218/`、`research/backtest/fixtures/public_sources/`。

| 关键文件 | 字节 | SHA-256 |
| --- | --- | --- |
| research_cli.py | 27276 | 2c35a664c5c2dae4975d333a746ac9d124282b009ca0dffc5e0528a95a0c5ee2 |
| research/backtest/portfolio.py | 40126 | 8f8f3c5c1e32b350a29a09837bc8c35ed5db879b7b4d91e1e81489b0b8f69573 |
| research/backtest/metrics.py | 57275 | 324dd9070f241be9848deb2425f76d6e7ee3ce90cbeb18d2159b531aeded7075 |
| research/backtest/walkforward.py | 19136 | 7d6faeb94d97aa3f6d1d87e11e24c98616ce6e8629e30c1116a64061cf721ba6 |
| research/backtest/diagnostics.py | 44961 | 4b7dc312c4be1512edd0e1ad173de37678a8bb8bd5cd6bbef53a93cfa8be793e |
| research/backtest/config.py | 13128 | bf4f645afe82266ced68a656e4b20128552dc87672c143b3871461e0ae66d722 |
| research/weekly/screen/mainboard/simulate.py | 13618 | 23b6b81f0f9cb4666ffe0a507c688c0431447a5a8fdd6bacd66a74b8f37eb801 |
| research/weekly/pit.py | 10814 | 245a6fa922f511bbeca86982468343f0815c6a4b81836e391c717bd261213b76 |
| README.md | 14058 | 1ed619086f0652ddc94e46a2dfcb03aa1e9fd5a55b8bff65b9ba0d981fcd9292 |
| README.en.md | 7663 | b9b6b5c801dbc7cbe00dbf882ad039c538cdbac4da3306ec40d3511b488e1691 |

完整验收文件与关键源码清单见 `deliverables_manifest_r6.json`。

## 十、结论

- R6 三大轨道整改、主仓收敛、全量测试、前缀截断、两次真实库只读运行与候选副本清理均完成；证据聚合校验 `all_ok=True`；G6/T6 维持 HOLD。
- 工作区未提交、未推送，等待主管最终验收后统一提交与推送。
