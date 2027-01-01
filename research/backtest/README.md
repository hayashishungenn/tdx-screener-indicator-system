# research/backtest — v0.5.1 研究回测包

> **状态：v0.5.1 / Research Only / HOLD**。历史身份为 v2.5.0-R6，R7–R9 审计证据保留原名；开发期基线映射为 v0.5.0，无同名历史发布。生产公式**通达信客户端编译：未验收**。历史逐日 ST、官方两融、自由流通、退市基本面和业务规则资格仍有缺口。

## 模块

现有包结构继续沿用，正式 CLI 为仓库根目录 `research_cli.py`。

| 模块 | 职责 |
| --- | --- |
| `config.py` | 默认配置、受控冻结公式 SHA-256、窗口/成本/资金情景 |
| `rules.py` | 历史涨跌停/印花税/过户费/除权参考价规则及公开来源 |
| `data.py` | SQLite 只读、PIT 财务/股本数组、因果乘法复权、跳过原因统计 |
| `signals.py` | 预登记变体、纯价量对照及退市过滤漏斗 |
| `portfolio.py` | 三阶段撮合、涨跌停钳制、配股处理、退市结算、整手与最低佣金 |
| `metrics.py` | Bootstrap、CAGR/Sharpe、T-1 开盘对齐基准、DSR 与 Holm |
| `walkforward.py` | Purged Walk-Forward、逐年表现、模拟输入内容签名 |
| `diagnostics.py` | 固定 XG3 样本预检、子触发、退市/资金/Bootstrap 情景与实验登记 |
| `indicators.py` | 六指标矩阵及因果前缀核验 |
| `strategy_matrix.py` | 冻结公式令牌、TDX/Python 等价及含除权事件面板 |
| `runner.py` | 只读扫描、主评估编排与年度缓存登记 |

固定样本位于 `fixtures/xg3_20261218/`，公开规则摘要位于 `fixtures/public_sources/`。必需的 10 份生产公式及其哈希由受控基线决定，业务配置只能声明相同完整集合。附加 `--freeze-manifest` 默认只检查其非空声明项；`scope=complete_baseline` 另要求覆盖全部 10 份公式。空集合、非法条目、重复标准化路径和错误哈希均返回冻结错误 4。历史 R6 清单的既有差异保持原样，当前源码以 `evidence/v0.5.1/` 新清单追溯。

## 依赖与运行

已测解释器为 CPython 3.12.12，直接核心依赖见根目录 `requirements.txt`：NumPy 2.4.6、pandas 3.0.3。pandas 的 python-dateutil、Windows tzdata 及后续传递依赖由包管理器解析；该文件只固定直接核心包。本阶段复用现有环境，未安装依赖，未验证全新机器安装。

| 可选组件 | 用途及核查范围 |
| --- | --- |
| `psutil` | CLI 末尾内存采样，缺失时留空；当前环境 metadata 为 7.2.2 |
| PyMuPDF | 主板图集读取/渲染；当前环境 metadata 为 1.27.2.3，本阶段未制作图集 |
| Typst CLI | `atlas.py` 调用的外部编译器，本阶段未验证版本 |
| 可信外部 `chan_core.py` | 完整主板复选的 `--core` 动态加载输入；本阶段未验证其版本，固定样本静态检查不加载该入口 |

从仓库根目录执行正式命令，输入真实库保持原位置，输出使用新的本地目录：

```powershell
python -B research_cli.py --help
python -B research_cli.py --db <readonly.db> --asof 20261228 --config <config.json> --out <new-output-dir>
```

数据库连接使用 `?mode=ro` 和 `PRAGMA query_only=ON`，运行前后检查大小与修改时间。输出目录非空时拒绝覆盖。输出以聚合研究结果为主；XG3 逐笔诊断和元数据可能含样本标识、本地路径，发布前需单独审查。

退出码：`0` 计算及断言完成；`2` 配置或必需输入无效；`3` 只读库失败/变更；`4` 冻结校验失败；`5` 前缀截断不一致（外部核验）；`6` 回归断言失败；`7` 严格 PIT 资格不足；`1` 其他显式失败。

## 运行状态与资格

`qualification_mode` 默认 `research_proxy`，另支持显式 `strict_pit`。严格模式读取扫描层实际覆盖信息，逐项要求历史 ST、官方两融、自由流通覆盖率为有限数值 1.0，并有涵盖评价窗口的来源证明，在组合评价前阻断不足项。配置自报覆盖值不作为实测证明。真实数据层目前缺少这三项历史证明。

| 情况 | execution_status | validation_status | qualification_status | 退出码 |
| --- | --- | --- | --- | --- |
| 代理计算及断言完成，历史资格不足 | COMPLETED | PASS | INSUFFICIENT_EVIDENCE | 0 |
| 严格 PIT 资格不足 | BLOCKED | NOT_RUN | INSUFFICIENT_EVIDENCE | 7 |
| 三项 PIT 检查满足，其他研究条件待验 | COMPLETED | PASS | HOLD | 0 |
| 必需断言失败 | FAILED | FAIL | 按实际评价阶段记录 | 6 |
| 配置、冻结或数据库前置失败 | FAILED | NOT_RUN | NOT_EVALUATED | 沿对应错误码 |

严格阻断错误码为 `PIT_QUALIFICATION_INSUFFICIENT`。扫描层的证明结构为 `coverage.pit_coverage_proof[字段名]`，每项含 `source`、`window_start`、`window_end`、`point_in_time=true`、正整数 `expected_observations` 与相同的 `covered_observations`。范围须覆盖配置窗口以及启用的走步、XG3 独立评价窗口；这些证明当前只在合成正例中构造。

`--skip-xg3` 与 `run_xg3_fixed=false` 均禁用全部 XG3 计算并记录 disabled；启用时先校验固定样本，文件缺失、空、非法日期或结构错误返回 2。状态 JSON 和最终元数据以实际执行路径为准，失败时保留诊断。

## 本地验收

完整命令、已批准范围与回退规则见根目录 `docs/通达信选股与指标-v0.5.1-开发任务书.md`。本阶段 runner 仅读取历史套件列表，按各套件 cwd 分进程运行，不执行会覆写旧日志的历史 runner 主函数。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'
python -B evidence/v0.5.1/verify_stage.py local_verification
```

每次使用未存在的证据标签；输出已存在时拒绝覆盖。该命令沿用历史 23 套件，单套超时 100 秒，核对原 181 个测试身份、语法、历史文件与数据库状态；其中 `test_r3_cli` 含既有真实只读库的 27 目标指数审计。数据库缺失须报告受阻，完整验收要求零跳过。当前环境真实解释器绝对路径与 PowerShell 7.7.1 调用见任务书。项目没有独立打包/安装入口，正式功能冒烟由合成数据库的真实 CLI 子进程执行。

## 撮合与资金口径

以下规则继承 R6；历史业绩来源为 `docs/2026-12-28-v2.5.0-R6-acceptance/runs/real_20261228/`，本阶段未重新计算全窗收益。

- 主表与纯价量对照为归一化资金：`initial_capital=1.0`、`lot_size=null`、`min_commission_yuan=null`。另列的真实资金情景为 10 万／50 万／200 万元，`lot_size=100`、`min_commission_yuan=5.0`；买入不足一手记录拒买，卖出零股一次性结清。来源为该目录配置、主表与 `real_capital_scenarios.csv`。
- T 日收盘信号、T+1 开盘执行；滑点成交价受法定涨跌停约束。一字跌停或 `ref_raw<=0` 时阻断止盈并顺延；配股跳过仅影响该事件，分红送转继续处理。
- 退市 `exit_date` 为实际组合结算日，另记末次交易日与价格日。`delisting_recovery_rate=1/0.5/0` 已贯通主评估、分组、容量、走步、年度和 trace；合成 -20%/-60%/-100% 用于参数正确性验证。
- 年度缓存按模拟内容签名复用，含信号、执行行情/事件、日历、窗口/过滤、成本实际内容、槽数、持有期、限价、回收率及分配规则。成本同名而内容改变、原地修改输入或复用 scan 更改配置时重新计算。
- `capacity` 为持仓槽数。XG1/XG2/XG4 主评估采用 20 交易日固定持有期代理，XG3 固定样本持有 3 日；主图全部技术卖点与硬卖出规则未完整回放。
- 历史走步参数固定，无训练拟合，rolling/expanding 测试窗重合，输出一套非冗余折；所有历史窗均已查看并标记 `viewed_non_blind`。R6 的 20261228 后留出为当时预注册约定，本阶段未核验后续数据是否已查看。
- Bootstrap 默认块长 `max(PPW stationary, holding_days)`，另列 L=5/L=20。DSR 与 Holm-Bonferroni、多期统计及退市漏斗沿用原定义。

## 研究缺口

真实库缺历史逐日 ST/简称、官方两融、自由流通。341 只退市股中正向 `gbbq` 流通股本覆盖约 1.17%，`f242/f239/f264` 历史覆盖近 0%；含基本面过滤结果需与 `price_only_all` 对照。来源为上述 R6 `coverage.json` 及退市过滤漏斗。

XG3 仅 20261218 一期固定名单，`insufficient_sample=True`。生产公式中的历史“无幸存者偏差”“严格无未来”注释保留原件；技术价格逻辑、动态财务快照及终端编译分别核验。当前研究资格维持 HOLD，未执行通达信终端编译、历史数据补采、全市场多年重回测或生产部署。
