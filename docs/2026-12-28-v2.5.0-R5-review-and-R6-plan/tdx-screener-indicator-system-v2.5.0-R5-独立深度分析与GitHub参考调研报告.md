# tdx-screener-indicator-system v2.5.0-R5 独立深度分析与 GitHub 参考调研报告

- 报告日期：2026-12-28
- 仓库根目录：`D:\Projects\tdx-screener-indicator-system`
- 历史版本基线：Git `main` 最新提交 `310a61b`（历史 `v2.4.0` 口径，0 个 Git 标签；不另编 `0.1.0`），已完成阶段性候选目录 `candidate-2026-12-27-v2.5.0-r4`（R5 原位延续，2026-12-28 21:04 完成自检）
- 审稿结论：**R5 有条件通过阶段自检，但尚不能直接收敛定版，须进入 `v2.5.0-R6` 修复 P0/P1 实测缺陷并完成主仓收敛与仓库瘦身；T6/G6 维持 HOLD。**

---

## 一、已完成阶段（R1–R5）真实基线与成果核对

### 1.1 仓库与只读数据库现状

截至 2026-12-28，仓库主分支 `main` 仍停留在 `310a61b`（2026-12-24 整改提交 `292dbf7`、`1f46ab5` 与双语 README 更新），主仓业务代码尚未吸收 R1–R5 的任何改动。工作区保留未跟踪的 `AGENTS.md`（v1.1，SHA-256 前 16 位 `a2a4d39130f380bb`）、两份 2026-12-24 任务书以及 4 个独立候选目录：

| 候选目录 | 文件数 | 体积 | 状态 |
| --- | ---: | ---: | --- |
| `candidate-2026-12-27-310a61b/` | 79 | 1.27 MB | R1 历史副本 |
| `candidate-2026-12-27-v2.5.0-research/` | 222 | 7.86 MB | R2 历史副本 |
| `candidate-2026-12-27-v2.5.0-r3/` | 210 | 12.71 MB | R3 历史副本（独立审查 NO-GO） |
| `candidate-2026-12-27-v2.5.0-r4/` | 196 | 10.86 MB | R4 中断 + R5 原位延续完成 |
| 合计 | 707 | 32.70 MB | 均为未收敛的候选整仓拷贝 |

只读本地历史库 `D:\Projects\stockdata\a_share_prices.db` 已于 2026-12-28 16:05:45 更新至 `asof=20261228`（体积 `3,426,447,360` 字节，`daily_prices` 18,519,055 行，`quick_check=ok`，SHA-256 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`）。R5 实跑按旧口径 `--asof 20261225` 执行，操作前后数据库哈希一致。

10 份生产通达信 `.txt` 公式在主仓与 `candidate-2026-12-27-v2.5.0-r4/src/formulas_readonly/` 之间逐字节一致（10/10 `match=True`）：

- `01_个股与ETF指标/01_个股穿越牛熊主图.txt`（`aba059d1ded75a7e`）
- `01_个股与ETF指标/02_个股深坑超跌副图.txt`（`b78d3e91feea4136`）
- `01_个股与ETF指标/03_个股量价共振副图.txt`（`5cc21f15a933a622`）
- `01_个股与ETF指标/04_个股观察池评分_BYPF.txt`（`a315c09f80c3d48d`）
- `02_指数指标/01_指数波浪缠论主图.txt`（`cd2ce9d11c13684b`）
- `02_指数指标/02_指数自适应深坑副图.txt`（`2492226bd7163ada`）
- `03_选股策略/01_深坑重拳.txt`（`1f8f3ab86a193b0a`）
- `03_选股策略/02_深坑波段底.txt`（`f60c85a5d63a5f0d`）
- `03_选股策略/03_观察池选股.txt`（`84165165854fa8aa`）
- `03_选股策略/04_急跌反包与极端深坑.txt`（`9cdc782a5feafdb1`）

### 1.2 R5 相比 R3 确实解决的实质进展

经逐文件审阅 `candidate-2026-12-27-v2.5.0-r4/src/` 中 20 个改动文件与 37 个新增文件，R5 在以下方面有明确工程收益，应在 R6 中保留并收敛至主仓：

- 移除以 2026 现名 `ST/退` 过滤历史样本的污染路径（彻底清除 R3 的 `*_optimistic_nonst_ref`），改为按 `(exchange, board, date, known_status)` 规则表输出乐观上界与保守下界。
- 实现三阶段日内隔离（`preopen snapshot -> open matching -> close exits & EOD MTM`），开盘撮合不再读取当日收盘价；160 只真实匿名标的 `20261225` 与 `20261130` 前缀截断检查（817 信号 / 14,080 NAV 行 / 817 交易）零差异。
- `signals.py` 新增 `_PriceOnlyView`，从运行时属性层面强制纯价量敏感性路径零基本面字段依赖（修复 R3 中 XG4 纯价量仍混入 `TOP_OK` 的缺陷）。
- `portfolio.py` 拆分佣金、过户费、印花税与滑点四项成本并核对买卖残差；`rules.py` 建立带公开出处的涨跌停、印花税（2023-08-28 减半）与过户费（2015-08-01 / 2022-04-29）版本表。
- `research_cli.py` 建立显式配置校验与非零退出码契约（2/3/4/5/6），修复收窄窗口下 `full_2016_2026` 缺失导致的 `KeyError`。
- 22 套 161 项单元测试全部通过（含 16 项 R5 新增回归）。

---

## 二、R5 独立源码审稿与实测探针发现的 P0 / P1 / P2 缺陷

本次审查未采信 R5 自检 `final_verification_r5.json`（31/31 全绿）作为放行依据，而是直接通读全部核心模块并编写独立探针脚本针对 R5 代码与真实产出复现，检出以下确凿缺陷。

### 2.1 P0 级缺陷（直接影响回测真实性、统计有效性或仓库治理）

#### P0-1：走步验证（Walk-Forward）截断在 2020-11-09，缺失 2021–2026 整整六年且 Rolling/Expanding 完全重复

- 证据位置：`src/research/r1/config.py` L40–50、`src/research/r1/runner.py` L698–742、`runs/real_20261225/walk_forward_folds.csv`、`walk_forward_summary.csv`。
- 实测核验：
  - `max_folds_per_mode=4` 与 `train=500, valid=120, test=120, step=120, horizon=40` 导致 4 个 fold 的最晚测试截止日为 **`20201109`**，2021–2026 年超过 1,400 个交易日（含 2021–2023 熊市、2023-08-28 印花税减半、2024-09 急涨与 2026-07-06 风险警示 10% 规则切换）完全未进入走步检验。
  - 由于生产策略参数全部冻结、不在 `train`/`valid` 拟合，`rolling_0..3` 与 `expanding_0..3` 共享完全相同的 `test_start`/`test_end`，实测 **24/24 对测试结果逐项完全相同**（`identical_test_results=24, different_test_results=0`）。
  - `runner.py` L738 将 `expanding` 模式的 `train_rows` 硬编码为 `train_days`（`500`），导致 `expanding_1`（`20160104..20180718`）至 `expanding_3`（`20160104..20190715`，实际约 860 交易日）全部误报为 `train_rows=500`。

#### P0-2：全量主回测使用小数股（`initial_capital=1.0`、`min_commission_yuan=None`），A 股整手与最小佣金约束在真实产出中未落地

- 证据位置：`src/research/r1/config.py` L159–162、`src/research/r1/portfolio.py` L106–146、`src/research_cli.py` L423–432、`runs/real_20261225/trade_cost_breakdown_xg3.csv`。
- 实测核验：
  - 全量 2,919 行主汇总结果均以 `initial_capital=1.0`、允许任意小数股、`min_commission_yuan=None` 运行。
  - 即便是用于逐笔费用核对的 XG3 10 万元组合（50 槽，单槽 2,000 元），`trade_cost_breakdown_xg3.csv` 中 **50/50 笔成交均为小数股**（例如 `XG3-003` 价格 38.58 元买入 `51.762145` 股，现实中 2,000 元连 A 股最小 1 手 100 股 = 3,858 元都买不起），且 **50/50 笔买入佣金为 `0.999` 元**（未触发 5 元最低佣金，尽管 `min_commission_sensitivity.csv` 单独做了纸面测算）。

#### P0-3：撮合与公司行动存在 4 处独立探针可复现的逻辑漏洞（全部经实测 `True`）

使用独立探针脚本直接调用 R5 `portfolio.py` 实测复现：

1. **滑点突破法定涨跌停价（Probe A：`exceeds_legal_limit_up=True`）**：前收 10.00 元、主板 10% 涨停价 11.00 元；开盘 10.99 元叠加 20bp 滑点后，`_buy_fill` 以 **`11.01198` 元**成交，超过法定涨停价 11.00 元；卖侧 `_sell_fill` 同样未钳制在跌停价之上。
2. **一字跌停日错误触发止盈成交（Probe B：`sold_on_sealed_limit_down=True`）**：买入日 9.00 元开盘并拉至 11.00 元涨停收盘（T+1 锁仓不能卖）；次日一字跌停 `O=H=L=C=9.90`（相对 11.00 元跌 -10%），因 `9.90 >= 9.00 * 1.10`，`portfolio.py` L375–385（以及主仓 `simulate.py` L99–103）未检查一字跌停封死条件，直接以 `status="止盈"` 卖出。
3. **配股现金不足跳过后永久屏蔽后续分红送转（Probe C：`later_dividend_dropped_bug=True`）**：`portfolio.py` L232 写 `if pos.get("rights_skipped"): break`，一旦某日配股因现金不足被跳过，后续交易日的正常现金分红（实测 1,000 元）与送转股全部被静默丢弃（`dividends_yuan_received=0.0`）。
4. **退市强平日期与 NAV 现金到账日错位且默认 100% 末日收盘价回收（Probe D：`date_mismatch_bug=True`）**：标的于 `20240104` 停交易并退市，直到 `target_pos` 日 `20240109` 才触发退市强平并向 NAV 账户入账现金，但交易明细却将 `exit_date` 回写为 `20240104`（与现金入账日相差 5 个交易日），且固定假设 100% 按最后收盘价变现，未提供 50%/0% 退市回收率情景，同时在 `d > sd.dates[-1]` 处读取了 2026 现态 `sd.active_status != "active"`。

#### P0-4：隐性幸存者偏差——基本面字段对退市股近乎 0% 覆盖，导致“过滤即剔除退市股”的假象

- 证据位置：`runs/real_20261225/coverage.json`、`summary_by_strategy_scope_window_cost_regime.csv`、`src/research/r1/signals.py` L266–314。
- 实测数据对比（`full_2016_2026`、基线成本、`regime=all`）：

| 策略变体 | 信号数 | 完成交易 | 含退市完成 | 组合 NAV | 单笔均净收益 | Sharpe | 报告中 `survivorship_gap_pct` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `XG1_price_only_all` | 5,939 | 366 | **117** | **`-94.84%`** | `-2.38%` | `-0.71` | `+3.43%` |
| `XG1_price_only_active` | 5,493 | 317 | 0 | **`+312.10%`** | `+3.09%` | `+0.61` | `0.00%` |
| `XG1_legacy`（含市值/户数） | 4,024 | 296 | 1 | **`+113.52%`** | `+2.22%` | `+0.41` | **`+0.07%`**（极具误导性） |
| `XG2_price_only_all` | 2,512 | 348 | **60** | **`-5.31%`** | `+0.77%` | `+0.13` | `+1.08%` |
| `XG2_price_only_active` | 2,325 | 322 | 0 | **`+297.65%`** | `+3.00%` | `+0.60` | `0.00%` |
| `XG2_legacy` | 1,863 | 297 | 2 | **`+195.08%`** | `+2.53%` | `+0.51` | **`+0.04%`** |
| `XG4_price_only_all` | 1,282 | 247 | **89** | **`-40.14%`** | `-0.14%` | `-0.06` | `+2.11%` |
| `XG4_price_only_active` | 1,088 | 168 | 0 | **`+49.61%`** | `+2.08%` | `+0.28` | `0.00%` |
| `XG4_legacy` | 610 | 128 | 0 | **`+183.06%`** | `+5.35%` | `+0.58` | **`0.00%`** |

- 根因：341 只退市股中仅 4 只（1.17%）有正向 `gbbq` 流通股本，0 只（0.00%）有 `f242` 或 `f239/f264`。三套深坑超跌策略天然高频命中临退市暴跌股，但只要启用市值/户数/十大流通股东过滤，98.8%–100% 的退市股在信号生成前即被静默丢弃；随后 `strata_missing_unknown` 仅统计“通过过滤后缺失可选字段的极少数信号”（如 17 条），导致报告里 `XG1/XG2/XG4_legacy` 呈现 +113%~+195% 收益与 ~0.0% 幸存者差值，严重掩盖了真实数据缺口。

#### P0-5：仓库治理与主仓收敛失衡

- 4 个 `candidate-*` 目录累计 707 文件 / 32.70 MB 滞留仓库根目录，`main` 仍停留在 `310a61b`，违背 `AGENTS.md`（`repository-hygiene-v1`）关于单主目录、验收后收敛差异并清理可再生副本的要求。
- 业务代码分裂为 `research/r1/*`（仍沿用临时轮次名 `r1`，其中 `runner.py` 膨胀至 1,174 行 / 60.85 KB）与 `research/weekly/*` 两套并行引擎，且 `config.py` L169 硬编码 `acceptance_r4/generated_inputs/...`，`research_cli.py` / `indicators.py` / `strategy_matrix.py` 硬编码 `CANDIDATE_ROOT` 与 `formulas_readonly/`，直接合并至 `main` 会立即路径失效。

### 2.2 P1 级缺陷（统计推断、基准对齐与数据边界）

1. **Stationary Bootstrap 块长硬编码 `L=5` 与 11 年复利 CI 爆炸**：持仓期为 20 个交易日，日度 NAV 收益存在显著 20 日重叠自相关，硬编码 `L=5` 低估自相关；同时对约 2,600 日复利乘积做重采样，使 95% 累计收益区间发散至 `[-47.82%, +1663.45%]`（`XG2_legacy`）与 `[-37.72%, +2510.05%]`（`XG2_price_only_active`），缺乏可解释性；且 25 个预登记变体缺少多重检验校正（DSR / Holm-Bonferroni）。
2. **条件状态持仓日统计违背连续性假设**：`metrics.py` L371–389 将非连续的 `open_positions > 0` 交易日拼接为一条数组，直接送入假定连续时间序列的 `stationary_bootstrap_ci`，并用 `sqrt(252)` 年化 Sharpe（相当于假设全年 100% 满仓暴露，与模块自身 L103 注释自相矛盾）。
3. **强弱市基准与策略成交时点错位**：`aligned_regime_benchmark` 使用 `close[d-1] -> close[d]` 日度收益，而策略在 `T+1` 开盘成交（`XG3` 基准已采用 `index_bars` 的 `open -> close`，主回测基准尚未统一）。
4. **XG3 静态 `limit_runs` 检查未传入 `adjust_events`**：`runner.py` L975 显式传入 `events=[]`，导致除权日涨停连板判定失真（R5 自述承认该遗留缺口）。
5. **`pit.py` 依赖字典插入顺序处理 `gpcw` 过期淘汰**：`pit.py` L156 对 `candidates.items()` 直接遍历而非按 `(symbol, day)` 排序；虽在当前单库查询顺序下碰巧有序，但存在确定性隐患。

### 2.3 P2 级缺陷（可维护性与边界披露）

1. `data.py` L306 在单只标的任一历史 bar 出现 `open_raw <= 0` 或 `close_raw <= 0` 时直接返回 `None` 丢弃整只股票，未在 `coverage.json` 记录被丢弃标的数量与原因。
2. `strategy_matrix.py` 的 TDX vs Python 等价测试仅覆盖无除权除息的合成数据，未验证除权除息后的 `CLOSE >= 3`（原始价 vs 前复权价）行为差异。
3. 真实库已更新至 `20261228`，R6 除复核 `20261225` 回归外，应同步验证 `20261228` 只读全量运行能力。

---

## 三、GitHub 成熟开源量化项目参考调研（经本地 `gh` CLI 实证）

本节通过本机 `gh api` 查证 5 个活跃开源量化/统计仓库的 2026 年最新提交、文件行段与许可证，仅吸收工程架构与方法论边界，**严禁复制第三方源码或引入不必要重依赖**。

| 仓库 | 许可证与合规边界 | 查证提交与日期 | 核心参考文件与行段 | 对 R6 的具体借鉴 |
| --- | --- | --- | --- | --- |
| `microsoft/qlib` | **MIT**（宽松许可；概念借鉴，不引入整框依赖） | `8a16503731` (2026-12-07) | `qlib/backtest/exchange.py` L50, L109–113, L338–421, L761, L848–948；`qlib/workflow/task/gen.py` L128–294；`qlib/data/pit.py` L24–72 | 1) A 股 `trade_unit=100` 整手取整与 `min_cost=5.0` 临界金额公式；2) `is_stock_tradable` 统一拦截停牌与涨跌停（覆盖买/卖/止盈全部订单）；3) `RollingGen`（`ROLL_SD`/`ROLL_EX`）全历史步进与 `trunc_days` 防泄露 |
| `ricequant/rqalpha` | **Apache-2.0（仅非商业/个人/科研用途；商业受限）**——**严禁复制任何源码，仅对照 A 股业务机制** | `4384c20ad7` (2026-12-10) | `rqalpha_mod_sys_simulation/slippage.py` L66–78；`rqalpha_mod_sys_transaction_cost/deciders.py` L29, L71–103；`rqalpha_mod_sys_accounts/position_model.py` L58–61, L159–312 | 1) 滑点成交价必须钳制在 `[limit_down, limit_up]` 内（直接对应 Probe A）；2) 2023-08-28 印花税切换与最小佣金单列；3) 分红与拆股事件独立处理，互不阻断（直接对应 Probe C），以及退市现金返还开关（对应 Probe D） |
| `bashtage/arch` | **NCSA / University of Illinois**（宽松开源许可；纯 NumPy 轻量自实现算法，不引入依赖） | `5ab73f66e3` (2026-12-24) | `arch/bootstrap/base.py` L184 (`optimal_block_length`), L2155, L2340 (`StationaryBootstrap`)；`arch/bootstrap/multiple_comparison.py` L243–918 (`MCS`, `StepM`, `SPA`) | 1) 引入 Patton-Politis-White (2009) 自动块长估计（`optimal_block_length`）及 `L=holding_days` 敏感性，替代硬编码 `L=5`；2) 对多变体比较引入多重检验控制（DSR / Holm-Bonferroni / SPA 思想） |
| `stefan-jansen/alphalens-reloaded` | **Apache-2.0**（宽松许可；方法论参考） | `f1468f161d` (2026-12-21) | `src/alphalens/utils.py` L35 (`MaxLossExceededError`), L491–895 (`get_clean_factor_and_forward_returns`)；`src/alphalens/performance.py` L38–226 | 引入显式 **数据丢失预算门禁（`max_loss` 漏斗）**：在信号过滤与样本对齐阶段逐层披露被基本面缺失淘汰的标的比例，尤其单独暴露退市股过滤流失率（直接对应 P0-4） |
| `QuantConnect/Lean` & `vnpy/vnpy` | **Apache-2.0** / **MIT**（架构参考） | Lean `b8e3449b35` (2026-12-24)；vnpy `799f1db7b4` (2026-12-21) | Lean 领域分层架构；`vnpy/trader/constant.py` L1–161 枚举契约 | 将 60.8 KB 单体 `runner.py` 拆分为清晰的 `data / rules / signals / portfolio / metrics / walkforward / diagnostics / reporting` 模块，使用统一常量与明确状态枚举 |

---

## 四、面向 `v2.5.0-R6` 的收敛与整改决策

1. **先修 P0/P1，再收敛主仓，最后核验瘦身**：在 `main` 中直接建立正式包结构 `research/backtest/`（取代临时名 `research/r1/`），吸收并修复 R1–R5 的全部核心能力，并把经过验证的 `research/weekly/`、`scripts/`、测试集与双语 README 同步到位。
2. **绝不触碰冻结红线**：10 份生产 `.txt` 公式逐字节冻结不变；T6/G6 继续明确保持 `HOLD`；不自行编造历史 ST/两融/退市股本数据；不创建 `.github/workflows`；不开新分支/工作树；不在本轮自行 `git commit` 或 `git push`（由主管验收后统一处理）。
3. **本报告证据文件**：
   - `evidence/r5_forensic_probes.json`（由独立探针脚本生成）
   - `evidence/github_refs_r6.json` 与 `evidence/github_details_r6.json`（本地 `gh api` 查证原始快照）
