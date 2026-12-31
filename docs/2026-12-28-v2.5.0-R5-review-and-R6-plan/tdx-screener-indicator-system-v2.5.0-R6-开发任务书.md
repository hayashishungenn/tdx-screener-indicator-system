# tdx-screener-indicator-system-v2.5.0-R6-开发任务书

- 任务书版本：`v2.5.0-R6`（顺延自基线 `main@310a61b` / 历史 `v2.4.0` 与候选阶段 `v2.5.0-R5`；不重新起号 `0.1.0`）
- 制定日期：2026-12-28
- 派发关系：主控（Gemini Neon High 独立深度审查后制定）-> 执行者（Claude Code，Paseo `claude/default` / `bypassPermissions` / `high`）
- 审稿依据：[tdx-screener-indicator-system-v2.5.0-R5-独立深度分析与GitHub参考调研报告.md](file:///D:/Projects/tdx-screener-indicator-system/docs/2026-12-28-v2.5.0-R5-review-and-R6-plan/tdx-screener-indicator-system-v2.5.0-R5-独立深度分析与GitHub参考调研报告.md)
- 最终门禁预期：**代码、回测真实性与仓库治理达到 R6 验收标准；G6 / T6（历史逐日 ST、历史官方两融、自由流通股本、退市股历史基本面、业务参数与通达信桌面客户端编译）维持 `HOLD`，严禁宣称实盘可用或放宽门槛。**

---

## 一、开工前必读材料与硬约束

开工前必须先通读以下本地文件，发现与本任务书矛盾或缺项先报告，不自行假设：

1. [AGENTS.md](file:///D:/Projects/tdx-screener-indicator-system/AGENTS.md)
2. [tdx-screener-indicator-system-v2.5.0-R5-独立深度分析与GitHub参考调研报告.md](file:///D:/Projects/tdx-screener-indicator-system/docs/2026-12-28-v2.5.0-R5-review-and-R6-plan/tdx-screener-indicator-system-v2.5.0-R5-独立深度分析与GitHub参考调研报告.md)
3. `candidate-2026-12-27-v2.5.0-r4/src/` 内已验证的 R5 源码与 `candidate-2026-12-27-v2.5.0-r4/acceptance_r5/final_verification_r5.json`

### 硬性执行红线（违反任一条即判本轮失败）

1. **单主仓串行开发**：仅在 `D:\Projects\tdx-screener-indicator-system` 的现有 `main` 工作区开发，**禁止**新建 Git 分支、Git worktree、任何新的 `candidate-*` 副本目录或项目外文件/快捷方式/符号链接。
2. **禁止 Git 提交与推送**：本轮完成后由主管复核并统一决定提交与推送；执行者**不得**执行 `git commit`、`git push`、`git reset`、`git checkout` 或创建 `.github/workflows` 任何云端 CI/CD 配置。
3. **10 份生产 `.txt` 公式绝对只读冻结**：`01_个股与ETF指标/*.txt`（4 份）、`02_指数指标/*.txt`（2 份）、`03_选股策略/*.txt`（4 份）开工前与完工后逐字节 SHA-256 必须 100% 一致，禁止修改任何阈值或公式内容。
4. **保留全部既有个人/历史未跟踪文件**：严禁修改、移动或删除根目录 `AGENTS.md`、`docs/` 下既有 2026-12-27 与 2026-12-28 报告/任务书，以及 `research/weekly/` 下两份 `2026-12-24-*.md` 任务书。
5. **SQLite 严格只读**：访问 `D:\Projects\stockdata\a_share_prices.db` 必须使用 URI `?mode=ro` + `PRAGMA query_only=ON`；实跑前后必须核对并落盘数据库完整 SHA-256、字节数、mtime 及无 `-wal/-shm/-journal` 侧文件证据。
6. **不输出个股推荐或实盘信号**：聚合报告与 CSV 禁止导出真实个股代码或原始行情明细；不联网补采行情、不调用 Microsoft Office 桌面应用。
7. **不复制第三方受限源码**：参考 RQAlpha（非商业限制）、Qlib（MIT）、arch（NCSA）、Alphalens-reloaded（Apache-2.0）仅借鉴设计原理与校验口径，所有代码独立编写，不新增重型第三方 Python 依赖（保持纯标准库 + NumPy + pandas）。
8. **Shell 规范**：Windows 命令一律通过 `pwsh.exe -NoProfile -Command` 或 `-File` 执行；Python 使用本机已验证解释器 `C:\Users\Hayas\AppData\Roaming\uv\python\cpython-3.12.12-windows-x86_64-none\python.exe` 加 `-B`（不产生 `__pycache__` 污染），所有新建文件使用 UTF-8 without BOM。

---

## 二、允许修改的范围与非目标

### 允许修改与新建范围

- 主仓 Python 源码与测试：
  - 正式研究回测包 `research/backtest/`（从 R5 `research/r1/` 收敛重构并模块化，正式落位主仓）及顶层入口 `research_cli.py`。
  - 主仓既有研究与脚本模块（吸收 R1–R5 已验证修复并补齐 R6 缺陷）：
    - `research/weekly/{adjustment.py,market_calendar.py,pit.py,factors.py,risk_filter.py,test_risk.py,test_r1_factors_pit.py,README.md}`
    - `research/weekly/screen/{weekly_pool.py,weekly_labels.py,test_weekly_pool.py,test_r1_fixes.py,README.md}`
    - `research/weekly/screen/mainboard/{strategy.py,simulate.py,backtest_truthfulness.py,test_strategy.py,test_backtest_truthfulness.py,test_r1_fixes.py,README.md}`
    - `scripts/{tdx_engine.py,test_tdx_engine.py,test_r1_tdx_engine.py,backtest_q4_limit_streaks.py,test_backtest_q4_limit_streaks.py,README.md}`
  - 主仓文档与忽略配置：`README.md`、`README.en.md`、`.gitignore`。
  - 固定公开样本文本/只读输入：将 XG3 单期固定真实名单（`20261218_主板日周双向上非ST_50只.csv`）及 R5 已抓取的公开规则摘要收敛到主仓明确路径（如 `research/backtest/fixtures/xg3_20261218/` 与 `docs/2026-12-28-v2.5.0-R6-acceptance/`），彻底解除对 `acceptance_r4/` 的依赖。
  - 本轮验收证据目录：`docs/2026-12-28-v2.5.0-R6-acceptance/`（集中存放 R6 验收报告、治理报告、测试日志摘要、只读实跑聚合产出、前后 SHA 台账及已归档的 R5 关键摘要）。
  - 核验通过后的可再生副本清理：仅在主仓全量回归与真实库只读 CLI 验收**全部通过**且关键 R5 摘要归档完成后，按 Track C3 清理 4 个过时的可再生候选副本目录（`candidate-2026-12-27-310a61b/`、`candidate-2026-12-27-v2.5.0-research/`、`candidate-2026-12-27-v2.5.0-r3/`、`candidate-2026-12-27-v2.5.0-r4/`）。

### 非目标（本轮明确不做）

- 不修改任何生产 `.txt` 公式、策略参数或选股门槛。
- 不做参数网格搜索、不按历史收益挑选“最优”变体或切换默认参数。
- 不连接通达信桌面客户端编译公式，不宣称客户端编译通过。
- 不新增外部数据源抓取或修改本地 SQLite 数据库结构/内容。
- 不做 `git commit`、`git push` 或任何安装包发布。

---

## 三、核心开发与整改任务（三大轨道）

### Track A：交易撮合、公司行动与成本口径 P0/P1 修复

#### A1. 滑点成交价法定涨跌停钳制（修复 Probe A）
- 在 `research/backtest/portfolio.py` 的 `_buy_fill` 与 `_sell_fill` 中传入当日法定涨跌停价（由 `rules.limit_policy` 与 `ref_raw` 计算的 `limit_up_yuan` / `limit_down_yuan`）：
  - 买入执行价 `exec_price = min(raw_open * (1 + slip), limit_up_yuan)`（若 `limit_up_yuan` 有效）；
  - 卖出执行价 `exec_price = max(raw_exit_base * (1 - slip), limit_down_yuan)`（若 `limit_down_yuan` 有效）；
  - 实际滑点成本 `slippage_cost = shares * abs(exec_price - raw_base_price)`，确保买卖现金与收益对账残差继续为 0（`< 1e-10`）。
- 同步审查 `research/weekly/screen/mainboard/simulate.py` 的滑点计算，确保止盈/到期卖出价同样受当日跌停价下限约束。

#### A2. 止盈分支补齐一字跌停封死拦截（修复 Probe B）
- 在 `research/backtest/portfolio.py` 的 Stage 3 止盈逻辑（`take_profit_pct is not None`）与 `research/weekly/screen/mainboard/simulate.py` 的 `outcome()` 止盈逻辑中，统一前置 A 股不可卖出判定：
  - 若当日 `high_raw == low_raw == close_raw` 且 `close_raw <= lim_dn`（一字跌停封死），或 `ref_raw <= 0`，严禁触发 `止盈`，必须按跌停顺延处理（`defer_limit_down += 1`）。
  - 同时校验止盈成交基价不得高于当日 `high_raw` 或低于当日 `low_raw`。

#### A3. 配股跳过隔离机制（修复 Probe C）
- 修复 `research/backtest/portfolio.py` Stage 1 公司行动循环：当单个配股事件（`cash_per_share < 0`）因现金不足被跳过时，仅跳过该事件本身并累加 `rights_skipped_count`，**绝不**用 `if pos.get("rights_skipped"): break` 阻断同一日或后续交易日的现金分红（`cash_per_share > 0`）与送转股（`factor != 1, cash_per_share >= 0`）。

#### A4. 退市强平日期守恒与回收率敏感性（修复 Probe D）
- 同步退市强平会计口径：
  - 明确区分 `last_trade_date`（股票最后有效行情日 `sd.dates[last_idx]`）与 `exit_date`（组合实际结算并将残值计入现金/NAV 的交易日 `d`），消除 `trades.exit_date` 与 NAV 现金跳变日期不一致的问题。
  - 新增可配置参数 `delisting_recovery_rate`（默认 `1.0` 作为乐观基线，同时在敏感性表输出 `1.0 / 0.5 / 0.0` 三档退市回收率情景），量化退市风险对 `*_price_only_all` 与基线组合的真实冲击。
  - 明确标注退市触发依赖后验状态 `active_status != "active"` 与 `d > sd.dates[-1]` 的研究边界，不伪装为事前已知退市公告。

#### A5. A 股 100 股整手与最小 5 元佣金真实资金规模口径（修复 P0-2）
- 在 `portfolio.py` 新增显式成交股数模式 `lot_size`（支持 `100` 股整手买入 + 零股一次性全卖，以及研究用 `None` 比例归一化模式）：
  - 在 `lot_size=100` 模式下，买入股数向下取整为 100 的整数倍（不足 1 手记 `insufficient_cash_min_lot` 拒买，不买 51.76 股）；公司行动送转产生的零股在卖出时一次性全额清仓（符合 A 股零股可一次性卖出规则）。
  - 保留原有 `initial_capital=1.0, lot_size=None, min_commission_yuan=None` 作为无资金规模偏置的纯策略对照；同时新增 **真实资金规模情景表**（`100,000` / `500,000` / `2,000,000` 元，`lot_size=100`，`min_commission_yuan=5.0`），覆盖主要基线与 **XG3 固定样本逐笔费用拆解**（`trade_cost_breakdown_xg3.csv` 须同时给出整手+5 元保底真实账户口径，不再出现 50/50 笔 0.999 元佣金与小数股）。

---

### Track B：走步检验、统计推断、基准对齐与隐性幸存者漏斗（P0/P1 修复）

#### B1. 覆盖 2016–2026 全历史的走步检验与年度分段（修复 P0-1）
- 重构 `walkforward.py`（从 `runner.py` 拆出）：
  - 移除 `max_folds_per_mode=4` 对 2021–2026 的人为截断，按 `step_days=120` 自动步进至 `asof`（覆盖 2018 至 2026 全部可评估测试窗口）。
  - 修复 `expanding` 模式的 `train_rows` 统计为真实 `train_e - train_s + 1`（而非硬编码 `train_days`）。
  - 针对冻结固定参数策略，明确声明 `rolling` 与 `expanding` 的测试窗口完全重合，不再重复模拟并输出 100% 重复的测试行；改为输出**单一无冗余的 Purged Walk-Forward 连续测试折（2018–2026）** + **按自然年分段表现（2016–2026 逐年）**，每折记录 `train_rows_rolling`、`train_rows_expanding`、`purge_gap`、`test_start..test_end` 及样本状态。

#### B2. Bootstrap 块长校准、年化区间与多重检验诊断（修复 P1-1 & P1-2）
- 在 `metrics.py` 中：
  - 使用纯 NumPy 实现 Patton-Politis-White (2009) 自动最优块长估计（`optimal_block_length`，参考 `bashtage/arch` 论文与方法定义，独立实现零外部依赖），并按 `max(ppw_block_length, holding_days)` 作为默认平稳 Bootstrap 块长，同时在敏感性表对照 `L=5` 与 `L=20`。
  - 除累计收益外，输出**年化复利收益率（CAGR）95% CI**、**年化 Sharpe 95% CI** 与 **日均收益 95% CI**，并在报告中说明 11 年长窗口复利乘积 CI 的指数放大特性。
  - 修复条件状态持仓日统计：禁止把非连续的 `open_positions > 0` 日直接拼接后送入连续平稳 Bootstrap 或按 `sqrt(252)` 虚高年化；改为输出**完整窗口暴露调整后年化 Sharpe**（含现金日）与**按实际暴露天数标注的持仓期统计（使用连续持仓段/事件段 IID 重采样而非跨空仓拼接）**。
  - 新增纯 NumPy **多重检验校正表（`multiple_testing_summary.csv`）**：对全部 25 个预登记变体计算单变体 Sharpe、**Deflated Sharpe Ratio (DSR, Bailey & López de Prado 2014)** 与 **Holm-Bonferroni 校正 p 值**，防止从 25 个变体中挑出偶然正收益。

#### B3. 强弱市基准与策略开盘执行对齐（修复 P1-3）
- 升级 `aligned_regime_benchmark`：当传入 `index_bars`（含开盘/收盘价）时，主对齐口径采用 **T-1 收盘判定状态 -> T 日开盘切入/切出**（首日收益 `close[d]/open[d] - 1`，退出日收益 `open[d]/close[d-1] - 1`，叠加单边费用与滑点），同时保留 `prev_close_to_close` 作为对照列，与策略 `T+1` 开盘执行时点严格一致。

#### B4. 退市股与基本面缺失过滤流失漏斗（修复 P0-4）
- 借鉴 Alphalens `max_loss` 数据流失门禁思想，在 `diagnostics.py` 中新增 **`delisted_filter_funnel.csv`** 与汇总列：
  - 以各策略纯价量核心信号（`XG1/XG2/XG4 price_core`）为全集，逐层统计在市股 vs 退市股分别被 `board`、`cap_yi`、`f242(holders)`、`f239/f264(top_ok)` 剔除的信号数与比例。
  - 当任一策略的退市股有效保留率 `< 10%`（当前因 `gbbq`/`f242` 缺口实际为 `0%–1.2%`）时，自动打标 `implicit_survivorship_warning=True` 及文字警示，并在报告核心表紧邻 `XG1/XG2/XG4_legacy` 与 `*_main` 处与 `*_price_only_all` 并列披露，彻底杜绝 `+113%~+195%` 的误导解读。

#### B5. 遗留数据与静态检查修补（修复 P1-4、P1-5、P2-1、P2-2）
- `XG3` 静态 `limit_runs` 检查传入真实的 `adjust_events`（从只读库读取该标的除权事件），消除 R5 `events=[]` 的近似遗留。
- `research/weekly/pit.py` 中 `_resolve_share_capital_series` 对 `candidates.items()` 按 `(symbol, day)` 显式排序后再执行 `gpcw` 过期淘汰，消除对字典插入顺序的隐性依赖。
- `research/backtest/data.py` 在 `load_stock_data` 中记录因非正原始 OHLC 或除权异常被跳过的标的数（不泄露代码），写入 `coverage.json`。
- `strategy_matrix.py` 新增**含除权除息事件的合成面板** TDX vs Python 核验项，明确记录原始价 `CLOSE>=3` 与前复权价口径差异。

---

### Track C：架构重构、主仓收敛与仓库结构治理

#### C1. 模块化拆分与正式包命名
- 将临时目录 `candidate-2026-12-27-v2.5.0-r4/src/research/r1/` 收敛重构为主仓正式包 **`research/backtest/`**，把原 60.85 KB 单体 `runner.py` 拆分为职责清晰的模块（单文件建议控制在 400–650 行以内）：
  - `research/backtest/__init__.py`
  - `research/backtest/config.py`
  - `research/backtest/rules.py`
  - `research/backtest/data.py`
  - `research/backtest/signals.py`
  - `research/backtest/portfolio.py`
  - `research/backtest/metrics.py`
  - `research/backtest/walkforward.py`
  - `research/backtest/diagnostics.py`（XG3 固定样本、XG4 子触发诊断、退市过滤漏斗、多重检验）
  - `research/backtest/indicators.py`
  - `research/backtest/strategy_matrix.py`
  - `research/backtest/runner.py`（轻量编排器）
  - 顶层 CLI 入口 `research_cli.py`
- 彻底移除所有对 `CANDIDATE_ROOT`、`formulas_readonly/`、`acceptance_r4/` 的硬编码路径：
  - 公式路径直接指向仓库根目录的真实生产文件（`01_个股与ETF指标/`、`02_指数指标/`、`03_选股策略/`），只读访问并校验冻结 SHA-256；
  - 将 XG3 单期固定真实名单收敛到 `research/backtest/fixtures/xg3_20261218/20261218_主板日周双向上非ST_50只.csv`（核对与原文件逐字节 SHA 一致）。

#### C2. 主仓既有代码、测试与双语文档收敛
- 将 R1–R5 在 `research/weekly/`、`research/weekly/screen/`、`research/weekly/screen/mainboard/`、`scripts/` 中经过验证的改动（含 R6 新增的 `simulate.py` 止盈跌停拦截、`pit.py` 排序加固）完整收敛到主仓对应路径。
- 在 `research/backtest/tests/`（或 `research/backtest/test_*.py`）集中维护全部回归测试与 R6 新增反例测试（覆盖 Probe A/B/C/D、100 股整手+5 元保底、Walk-Forward 2016–2026 覆盖与 `train_rows`、PPW 最优块长与 DSR、退市过滤漏斗、XG3 `limit_runs` 除权事件、T-1 开盘基准对齐、主仓路径零 `candidate-*` 引用检查）。
- 同步更新主仓 `README.md`、`README.en.md`、子目录 `README.md` 与 `.gitignore`（确保忽略 `__pycache__/`、临时运行输出，但不误忽略 `docs/` 与源码），明确标注当前状态为 `v2.5.0-R6 / Research Only / HOLD`、`通达信客户端编译：未验收` 及退市股基本面缺口警示。

#### C3. 验收后归档与可再生候选副本清理（严格按序执行）
- **步骤 1**：先在 `main` 完成全部代码收敛、全量单元测试、前缀截断核验、以及 `--asof 20261225` 与 `--asof 20261228` 真实只读数据库 CLI 实跑，确认全部通过并生成 `docs/2026-12-28-v2.5.0-R6-acceptance/` 证据链。
- **步骤 2**：将 R5 关键历史摘要（`tdx-screener-indicator-system-v2.5.0-R5-研究核验报告.md`、`final_verification_r5.json`、`tdx-screener-indicator-system-v2.5.0-R5-治理清单.md`）归档一份精简只读副本到 `docs/2026-12-28-v2.5.0-R6-acceptance/archived_r5_summary/`，确保历史审计链不断裂。
- **步骤 3**：全仓检索确认主仓源码、配置与测试对 `candidate-2026-12-27-*` 与 `acceptance_r4` 的引用数为 **0**。
- **步骤 4**：清理 4 个过时可再生整仓副本目录（`candidate-2026-12-27-310a61b/`、`candidate-2026-12-27-v2.5.0-research/`、`candidate-2026-12-27-v2.5.0-r3/`、`candidate-2026-12-27-v2.5.0-r4/`），清理后**再次重跑**主仓全量测试套件验证零回归，并记录清理前后的目录树、文件数与体积对比到治理报告。

---

## 四、强制验收命令与交付证据清单

执行者必须实际运行以下全部验证并保留完整退出码、日志与 JSON/CSV 证据到 `docs/2026-12-28-v2.5.0-R6-acceptance/`（禁止凭空声明通过）：

1. **数据库只读与 10 份公式冻结前后核验**：
   - `db_precheck_r6.json` / `db_postcheck_r6.json`（`D:\Projects\stockdata\a_share_prices.db` 的完整 SHA-256、bytes、mtime、侧文件 `[]`、前后一致 `True`）。
   - `frozen_formulas_pre_post_r6.json`（10 份生产 `.txt` 公式前后 SHA-256 逐字节一致 `10/10`）。
2. **全量单元测试与 R6 反例回归（零跳过、零失败）**：
   - 覆盖 `scripts/`、`research/weekly/`、`research/weekly/screen/`、`research/weekly/screen/mainboard/`、`research/backtest/` 全部测试套，含 R6 新增反例测试（Probe A/B/C/D、A 股 100 股整手+5 元保底、Walk-Forward 2016–2026、PPW 块长/DSR、退市漏斗、XG3 `limit_runs` 除权、T-1 开盘基准）。
   - 输出 `test_summary_r6.json` 与逐套日志。
3. **前缀截断因果一致核验**：
   - 合成样本 + 真实库匿名子集（不少于 100 只标的，`20261228` vs `20261130`）逐信号/逐交易/逐 NAV 零差异，输出 `truncation_check_r6.json`。
4. **真实库只读 CLI 实跑**：
   - 跑通 `--asof 20261225`（与 R5 口径对照）以及 `--asof 20261228`（最新完整只读库）两次独立新目录运行，退出码均为 `0`；
   - 验证非零退出码契约（无效窗口=2、损坏库=3、冻结哈希不匹配=4）。
5. **仓库治理与瘦身报告**：
   - `tdx-screener-indicator-system-v2.5.0-R6-治理与验收报告.md`：记录清理前后目录树、文件数、总体积、删除清单与保留依据、R5->R6 关键指标差异、P0/P1 修复前后反例实测结果、G1–G7 门禁状态（G6/T6 明确 `HOLD`）、以及未执行 `git commit/push` 的干净工作区状态。
6. **无残留越界检查**：
   - 确认 `D:\` 根目录与项目外无新增文件、仓库内无 `.github/workflows`、无 `__pycache__`、无剩余 `candidate-*` 副本、`git branch --show-current` 仍为 `main`、`AGENTS.md` 与两份 2026-12-24 任务书完好无损。

---

## 五、交接给主管复核的汇报要求

完成后直接向主管和用户汇报：
1. 全部改动/新增/清理文件路径与关键交付物 SHA-256；
2. 全量测试套数、用例数、退出码、R6 全部新反例（Probe A–D 等）修复后实测值；
3. 真实库只读运行摘要（`asof=20261225` 与 `20261228`、Walk-Forward 2016–2026 覆盖折数、退市过滤漏斗核心数字、100 股整手+5 元保底影响、DSR 多重检验结果）及 DB 前后哈希一致证据；
4. 仓库瘦身前后文件数与体积对比；
5. 明确列出仍处 `HOLD` 的 G6/T6 与未测项，并说明工作区已就绪等待主管审定后统一提交/推送。
