# 通达信选股策略与指标体系

简体中文 | [English](README.en.md)

面向本地 A 股数据的通达信公式、历史回测与主板周观察池研究库。4 个个股/ETF 指标、2 个指数指标、4 个条件选股公式及 Python 研究工具。只生成研究结果，不连接券商或执行交易。

> **当前开发版本：v0.5.1 / Research Only / HOLD**。历史身份为 v2.5.0（R6–R9）；开发基线映射为 v0.5.0，无同名历史发布。v0.5.1 修复代码正确性并保留历史证据，阶段验收见 [当前证据](evidence/v0.5.1/)。R9 低内存优化仍为 `FAILED_STOPPED_ROLLBACK`，未恢复。真实库缺少历史逐日 ST、历史官方两融资格与历史自由流通股本（历史覆盖率均为 0%），退市股历史基本面覆盖近 0%；生产公式**通达信客户端编译：未验收**。

## 历史 R6 验收数据（2026-12-28，真实只读库，asof=20261228）

以下收益引用 R6 原件，本阶段未重跑全市场多年回测。

- 数据源：`D:/Projects/stockdata/a_share_prices.db`（5922 只股票、3488 只主板、341 只退市；全窗 2016–2026 共 2669 个交易日）。
- 执行口径：T 日收盘出信号 → T+1 开盘成交；5 槽；baseline 成本，滑点钳制在法定涨跌停内，退市按实际结算日。主表为归一化组合：`initial_capital=1.0`、`lot_size=null`、`min_commission_yuan=null`；真实资金情景另用 10 万／50 万／200 万元、100 股整手和 5 元最低佣金。基准为沪深 300 全窗 `+12.02%`、最大回撤 `-45.60%`。
- `main`=主板口径，`legacy`=旧公式口径；净均值/净中位为单笔完成交易收益，NAV/CAGR/最大回撤/Sharpe 为组合层指标。`capacity` 表示持仓槽数，未建立市场成交量容量模型。
- 来源：`docs/2026-12-28-v2.5.0-R6-acceptance/runs/real_20261228/` 的 `config_snapshot.json`、`run_meta.json` 和 `summary_by_strategy_scope_window_cost_regime.csv`；主表及纯价量表均取 `window=full_2016_2026`、`cost_scenario=baseline`、`regime=all`。资金情景见同目录 `real_capital_scenarios.csv`。

| 变体 | 完成笔数 | 净均值/笔 | 净中位/笔 | NAV 累计 | CAGR | 最大回撤 | Sharpe | 超额 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| XG1_legacy | 296 | +2.18% | +1.10% | +109.66% | 7.24% | -45.80% | 0.402 | +97.63% |
| XG1_main | 246 | +2.84% | +2.29% | +186.49% | 10.45% | -36.11% | 0.559 | +174.46% |
| XG2_legacy | 297 | +2.53% | -0.23% | +197.25% | 10.84% | -42.78% | 0.516 | +185.23% |
| XG2_main | 236 | +2.92% | -0.29% | +139.63% | 8.60% | -51.76% | 0.469 | +127.61% |
| XG4_legacy | 128 | +5.35% | +2.14% | +183.06% | 10.33% | -31.20% | 0.582 | +171.03% |
| XG4_main | 65 | +3.58% | +3.36% | +35.49% | 2.91% | -26.71% | 0.283 | +23.47% |

**纯价量对照（price_only，用于观察幸存者偏差）**

| 变体 | 完成笔数 | 净均值/笔 | NAV 累计 | Sharpe | 超额 |
|---|---:|---:|---:|---:|---:|
| XG1_price_only_active | 317 | +3.05% | +317.34% | 0.613 | +305.31% |
| XG2_price_only_active | 322 | +3.01% | +305.63% | 0.611 | +293.60% |
| XG4_price_only_active | 168 | +2.08% | +49.61% | 0.279 | +37.59% |
| XG1_price_only_all | 366 | -1.73% | -89.78% | -0.543 | -101.81% |
| XG2_price_only_all | 348 | +0.78% | -3.31% | 0.133 | -15.33% |
| XG4_price_only_all | 247 | +0.06% | -32.50% | -0.017 | -44.52% |

**退市股过滤漏斗**：XG1_legacy 退市股核心信号 446 条仅保留 12 条（2.69%），XG1_main 保留 4 条（0.90%）；XG2_legacy 187 条保留 3 条（1.60%）。基本面过滤结构性剔除退市股，隐性幸存者偏差警示须与上表对照阅读。

**Purged Walk-Forward（2018-11-16 → 2026-12-28，17 折，purge 40 交易日）**

归档标记 `viewed_non_blind`：全部历史窗口已查看，参数固定，无 train/valid 拟合。rolling 与 expanding 的测试窗相同，合并为一套非冗余折。来源为上述 R6 目录的 `walk_forward_summary.csv`、`walk_forward_folds.csv`。

| 变体 | 测试折完成笔数 | 加权净均值/笔 |
|---|---:|---:|
| XG1_main | 127 | +4.02% |
| XG2_main | 114 | +3.21% |
| XG4_main | 28 | +8.36% |
| XG1_legacy | 148 | +1.55% |
| XG2_legacy | 137 | +0.91% |
| XG4_legacy | 54 | +0.88% |

**多重检验（25 个预登记变体，Holm-Bonferroni）**：仅 2 个变体显著——`XG1_legacy_resonance_ge5`（校正 p=0.046）、`XG4_S_DROP2`（校正 p=0.0048）；DSR > 0.95 为 0/25。

**XG3 固定样本 2026-12-18（50 只，3 日持有，baseline）**：归一化净均值 -0.64%、净中位 -0.68%、实算胜率 40%（20/50）、NAV -0.64%、基准 -1.84%；真实资金 10 万：39/50 成交（11 只因整手资金不足未买入）、净均值 -1.13%、胜率 28.2%（11/39）；50 万 / 200 万：50/50 成交、净均值 -0.65% / -0.64%。输出标记 `insufficient_sample=True`，仅为描述性事实。

来源：上述 R6 目录的 `xg3_fixed_sample.csv`、`xg3_capital_scenarios.csv` 及 `trade_cost_breakdown_xg3.csv`；多重检验见 `multiple_testing_summary.csv`，退市漏斗见 `delisted_filter_funnel.csv`，日期均为 2026-12-28。

## 审计与取证状态（R7–R9）

| 轮次 | 日期 | 结论 | 要点 |
|---|---|---|---|
| R7 独立审计 | 2026-12-29 | HOLD / Research Only | G0 PASS；G1–G4 证据不足；G5 HOLD；T01/T03/T04/T12 PASS，其余部分或未验 |
| R8 研究质量 | 2026-12-29 | HOLD / Research Only | 历史 ST、两融、自由流通三项 PIT 资格 FAIL_CLOSED；走步因资源门禁暂停 |
| R8 续验 | 2026-12-29 | HOLD / Research Only | 34 项回归通过；走步在可用内存 5.109 GiB < 10 GiB 门禁下安全暂停，未执行 |
| R9 低内存优化 | 2026-12-29 | FAILED_STOPPED_ROLLBACK / HOLD | after 采样启动时可用内存 0.668 GiB < 4 GiB 中止；三份源码回退到基线哈希，新增测试删除 |

证据入口：

- `docs/2026-12-28-v2.5.0-R6-acceptance/`：R6 验收证据与真实运行输出
- `evidence/v2.5.0-R7/`：R7 独立审计与门禁报告
- `evidence/v2.5.0-R8/`、`evidence/v2.5.0-R8-resume-20261229/`：R8 与续验证据
- `evidence/v2.5.0-R9-final-report.md`：R9 失败停止与回退报告
- `docs/2026-12-31-仓库结构治理与瘦身报告.md`：2026-12-31 仓库治理记录（23 套件 181 项测试全过）

## 仓库结构

```text
tdx-screener-indicator-system/
├── 01_个股与ETF指标/     # 4 个主副图（BYPF 评分须先建）
├── 02_指数指标/          # 2 个指数量化主副图
├── 03_选股策略/          # XG1/XG2/XG3/XG4 条件选股
├── research/backtest/    # v0.5.1 正式研究回测包（历史身份 R6）
├── research/weekly/      # 周度观察池、主板日周图集与三日模拟
├── research_cli.py       # 只读 CLI 入口
├── scripts/              # 回测引擎、研究脚本、r8/r9 证据脚本与测试
├── docs/                 # 任务书、验收与治理报告
├── evidence/             # R7–R9 审计与取证证据
└── reports/              # 历史研究报告原稿（旧口径，不作当前数据引用）
```

## 当前研究

- [周研究](research/weekly/README.md) · [主板周池、日周图集、三日纸面模拟](research/weekly/screen/mainboard/README.md) · [旧周池历史对照](research/weekly/screen/README.md)
- 当前主板复选（XG3）：沪深主板非 ST、流通市值 ≤300 亿元、股东 ≤10 万户、非两融优先。缺数据停止。
- 口径边界：XG3 与旧公式 XG1/XG2/XG4（非北交、15–500 亿元、股东 ≤15 万户，XG1/XG2 另含自由流通 ≤80 亿元）、BYPF 与旧 weekly（300 亿元 / 12 万户）的边界尚未裁决统一，按适用域分别解读，不得混用。
- 复权与回测边界：本地库 `*_qfq` 为 `affine-qfq-v1`，存在非正值与比值失真；现行 `simulate.py`、`strategy.py`、`weekly_pool.py`、`factors.py` 统一使用“原始价 + `adjust_events`（按 `date, seq`）因果乘法复权”；旧收益表不代表修正后口径的重新验证结果。
- 固定持有期代理：XG1/XG2/XG4 主评估持有 20 交易日，XG3 固定样本持有 3 日；主图技术卖点和全部硬卖出规则尚未纳入完整策略复现。冻结公式中“无幸存者偏差”“严格无未来”等历史注释保留原件，当前资格以数据覆盖及上述限制为准。
- 公式限制：纯价格技术逻辑无未来函数；`FINONE`、`FINANCE(7/46/52)`、`CAPITAL`、`NAMELIKE` 为当前快照字段，历史回放非严格 PIT；尚未在通达信客户端逐一编译，不得宣称“全部 0 语法错误”。

## 当前研究回测包（v0.5.1）

- 正式包：`research/backtest/{config,rules,data,signals,portfolio,metrics,walkforward,diagnostics,indicators,strategy_matrix,runner}.py`；只读 CLI `research_cli.py`。继承 R6 撮合规则，v0.5.1 修复冻结输入、回收率传播、年度缓存与入口状态。
- 在仓库根目录运行，使用 CPython 3.12.12 和 [核心依赖](requirements.txt)（NumPy 2.4.6、pandas 3.0.3）：

  ```powershell
  python -B research_cli.py --db <readonly.db> --asof 20261228 --config <config.json> --out <new-output-dir>
  ```

  入口使用 `?mode=ro` 和 `PRAGMA query_only=ON`；拒绝覆盖非空输出目录。退出码：`0` 计算及断言完成；`2` 配置或必需输入无效；`3` 只读库打开/变更失败；`4` 冻结校验失败；`5` 前缀截断不一致（外部核验）；`6` 回归断言失败；`7` 严格 PIT 资格不足（`PIT_QUALIFICATION_INSUFFICIENT`）；`1` 其他显式失败。
- 运行状态单独记录 `execution_status`、`validation_status`、`qualification_status`。默认 `qualification_mode=research_proxy` 保留代理计算，资格不足时记录 `INSUFFICIENT_EVIDENCE`；显式 `strict_pit` 要求三项历史覆盖率均为 1.0，且有涵盖评价窗的来源证明，在组合评价前阻断不足项。三项满足后，其他研究缺口仍使资格保持 `HOLD`。
- 冻结输入：10 份生产 `.txt` 的完整必需集合和 SHA-256 来自受控基线。可选 `--freeze-manifest` 默认为非空附加文件清单；`scope=complete_baseline` 还必须覆盖受控 10 公式。空清单、非法条目、错误哈希，以及必需基线缺项或替换均失败。历史 R6 清单保留既有差异，当前源码见本阶段新清单。XG3 样本在 `research/backtest/fixtures/xg3_20261218/`；显式禁用与 `--skip-xg3` 均跳过全部 XG3 计算，启用时先验证必需输入。
- 本地验收入口与证据见 [任务书](docs/通达信选股与指标-v0.5.1-开发任务书.md) 和 [验收报告](docs/通达信选股与指标-v0.5.1-开发验收报告.md)。2027-01-01 完整回归：23 套件 210 项通过，零失败、零错误、零跳过；原 181 项身份保留，仅经用户确认同步两处版本预期，其他原测试方法保持。检查点 A 的 200 项与历史 2026-12-31 的 181 项结果保留各自阶段归属。
- 可选工具：`psutil` 用于内存采样；PyMuPDF 与 Typst CLI 用于图集；可信外部 `chan_core.py` 用于完整主板复选。详见 [依赖与本地验收](research/backtest/README.md)，核心依赖文件仅列正式计算必需项。
- 研究资格：历史逐日 ST、官方两融、自由流通、退市基本面、业务参数及客户端编译仍有未验事项，项目维持 `HOLD / Research Only`。

## 快速使用

通达信 Ctrl+F 公式管理器导入 [个股与ETF指标](01_个股与ETF指标/)、[指数指标](02_指数指标/)、[选股策略](03_选股策略/)，先建立 BYPF。正式研究回测使用已测 CPython 3.12.12 及 [requirements.txt](requirements.txt) 中的 NumPy/pandas；主板图集和完整复选的可选依赖、字段及命令见[主板模块](research/weekly/screen/mainboard/README.md)。真实行情库保持既有位置，新增本地研究输出放项目明确子目录，发布前逐项审查。

## 历史研究档案

`reports/` 下 01–31 号旧报告为历史阶段原稿，使用旧复权与旧费用口径，其中收益表与胜率数字不再作为当前数据引用；本 README 上述收益只引用指定的历史 R6 验收原件。
