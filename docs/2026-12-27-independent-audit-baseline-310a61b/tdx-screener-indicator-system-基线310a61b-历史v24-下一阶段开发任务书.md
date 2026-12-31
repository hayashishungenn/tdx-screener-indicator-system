# tdx-screener-indicator-system 下一阶段开发任务书（基线提交 310a61b / 历史 v24，下一版命名待确认）

- 编制日期：2026-12-27
- 编制依据：独立深度审查报告 [2026-12-27-独立深度审查与回测质量核验报告.md](2026-12-27-独立深度审查与回测质量核验报告.md) 及冻结证据目录 [evidence/](evidence/)
- 仓库根目录：`D:\Projects\tdx-screener-indicator-system`
- 仓库分支与基线：`main` 提交 `310a61b`（历史最新已证实版本 `v2.4.0` / `v24`，其后 12/06–12/26 无标签提交，**下一版命名待确认**，严禁自行编造 `0.1.0` 或篡改历史标签）
- 执行方式：待主管验真本任务书后派发 Claude Code 实施（遵循 `AGENTS.md` 单线 `main` 开发、Claude Code 最高权限模式 `bypassPermissions` 仅限本任务书授权范围）

---

## 一、原始输入冻结与前置裁决

### 1.1 关键源码与只读库原始输入 SHA-256（开工前必须逐项核对）

完整 79 文件台账见 [evidence/source_ledger.csv](evidence/source_ledger.csv)。本轮允许修改范围内的核心文件基线如下：

| 文件路径 | 基线行数 | 基线 SHA-256 |
| :--- | ---: | :--- |
| `research/weekly/screen/mainboard/simulate.py` | 207 | `6a356aec3df966906236e5180758c062794b1df6a8cdd0bbf9bda18002a52d97` |
| `research/weekly/screen/mainboard/strategy.py` | 275 | `9c7bbecf984d18b0b3c5d18291a823a2bebcddd8451c4cdb4d5bb876df09522a` |
| `research/weekly/screen/mainboard/backtest_truthfulness.py` | 532 | `246e8dd9d7a14590a37cc674429c1d425aac1708210ea439305b4f2c029f181f` |
| `research/weekly/screen/weekly_pool.py` | 400 | `6cf8d2f433c06bf2471543f29adf616d5b3d880f8e1d100e41ba6bfd061c1627` |
| `research/weekly/screen/weekly_labels.py` | 91 | `fae5536fade03dd9d1fdfb33e4870914d400772c2c16638590539e6428febb45` |
| `research/weekly/risk_filter.py` | 61 | `2ede47c526e19810fa5142707510805e976c66969ff6d8a3778fe66f8b3280c2` |
| `research/weekly/factors.py` | 121 | `8973fdd400f39a99a3301bf16919aaab6d33695c910759457fdb37afd3fa3166` |
| `scripts/tdx_engine.py` | 1124 | `85e490a7398a19501df897d7aa10640e331c6ff6cb7e66f9e1da7acffe2e2b80` |
| `scripts/backtest_q4_limit_streaks.py` | 176 | `720a3be088cc7a871093a59429f3d2e7e29cefb0e5e059c8a7d2c054ba48ce60` |
| `01_个股与ETF指标/01_个股穿越牛熊主图.txt` | 174 | `aba059d1ded75a7ef2ab0fcb00fb8ef8ad8f430935065c3dbfa1901b9402d797` |
| `README.md` / `README.en.md` | 84 / 35 | `f99fffad4923b2b5...` / `6830b9926eac42f6...` |
| 本地只读行情库 `D:\Projects\stockdata\a_share_prices.db` | `3,426,283,520` 字节（截至 `20261225`） | `8f3301d95d5afd0bbfe30a8f3f3bfd9f991d834576c2a38cd61be66bbf1a1fd5` |

### 1.2 必须先由用户/主管确认的策略业务裁决（未确认前不得擅自改策略参数）

1. **版本号命名**：确认下一阶段是否延续 `v2.4.1` / `v2.5.0`，或在确认版本迁移策略前继续保持无版本标签的阶段编号。
2. **公式门槛冲突裁决**：
   - `XG1`/`XG2`/`XG4`（当前为非北交、15–500 亿、自由流通≤80 亿、≤15 万户缺失放行）与现行主板周池（沪深主板非 ST、≤300 亿、≤10 万户、非两融优先）是否保持**适用域分离**，还是将 `XG1`/`XG2`/`XG4` 同步收紧。
   - `04_个股观察池评分_BYPF.txt` 与 `weekly_pool.py(weekly)` 的户数上限 `12万户` 是否保持历史对照不动，还是收紧至 `10万户`。
   - `01_个股穿越牛熊主图.txt` 第 10 节 `PT_OK`（要求 `TQFLAG=0` 不复权）与前复权主图互斥：确认拆分为独立不复权副图/辅助指标，还是保留显式开关说明；确认 `TECHBUY` 是否修正为 `QID_OK` 及 `WAVE_RAW` 是否对齐 `02_深坑波段底.txt` 优化版。
   - `04_急跌反包与极端深坑.txt` 第 19 行 `S_DROP2` 分母 `CLOSE`（等价 `-16.67%`）确认保持原公式或改为 `REF(CLOSE,2)`（`-20%`）。

**开工约束**：在用户未对 1.2 中公式业务参数作出明确裁决前，**优先完成 T1–T5 全部纯代码工程缺陷修复（不改任何策略选股门槛与参数）**；T6 公式对齐仅在用户书面确认对应裁决项后执行。

---

## 二、允许修改范围与非目标

### 允许修改范围

- 公共只读工具与主链路修复：`research/weekly/screen/mainboard/`（`simulate.py`、`strategy.py`、`backtest_truthfulness.py` 及对应测试）、`research/weekly/screen/`（`weekly_pool.py`、`weekly_labels.py` 及对应测试）、`research/weekly/`（`factors.py`、`risk_filter.py` 及对应测试）、`scripts/tdx_engine.py`、`scripts/test_tdx_engine.py`、`scripts/backtest_q4_limit_streaks.py`。
- 经用户确认 T6 裁决后的指定公式文件（仅限确认项）与双语 `README.md` / `README.en.md` / 子目录 `README.md`。
- 本阶段验收报告与隔离测试输出（写入本任务阶段新建的单一验收子目录，禁止覆盖 `research/weekly/2026-12-24-对照数据/` 与 `research/weekly/2026-12-24-Helium-P0-对照/`）。

### 严格非目标（禁止执行）

- 禁止修改、删除或覆盖未跟踪文件 `AGENTS.md`、两份 12/24 任务书、`reports/` 下历史 01–31 号研究报告、`research/weekly/2026-12-24-*` 既有报告与对照数据。
- 禁止写入或修改 `D:\Projects\stockdata\a_share_prices.db`、`D:\Projects\jiuyan-industry-library`、用户通达信安装目录、自选名单、日常定时任务。
- 禁止联网补采行情/财报/研报、禁止查询真实账户、禁止实盘下单、禁止输出面向用户的实时荐股或交易信号。
- 禁止新建 Git 分支/worktree、禁止创建 `.github/workflows` 或云端 CI/CD、禁止安装全局 `pytest` 或引入重型外部回测框架（如 Qlib/Nautilus/vectorbt）、禁止调用 Microsoft Office。
- 禁止复制整套工程或构建缓存，禁止自动清理真实数据或用户归档。

---

## 三、分阶段开发任务清单（T1–T7）

### T1（P0）：全链路因果乘法复权统一与原始价/复权价边界隔离（对应门禁 G1）

1. **问题根因**：`a_share_prices.db` 存储的 `*_qfq` 为 `affine-qfq-v1`（线性扣减分红），全库存在 `762,242` 行（2016+ `10,919` 行）非正值，导致收益比值失真（旧 51 周 505/2,544 笔偏差 `>0.01%`，全历史最高 `3,185.9%`）及 25%–40% 信号分歧；`weekly_pool.py` `weekly` 模式还在 L255/294/297/300 将未复权 `price` 与前复权 `ma20`/`m60` 混算。
2. **实施要求**：
   - 在 `research/weekly/` 下抽取轻量公共只读复权函数（零外部依赖，复用 `raw` 价格 + `adjust_events ORDER BY date, seq`），实现因果乘法复权序列 `open_adj/high_adj/low_adj/close_adj` 与按分 `ROUND_HALF_UP` 除权参考价 `ref_raw`。
   - `simulate.py`：`load_quotes` 与 `outcome` 改用因果乘法复权价计算收益与止盈目标，原始价与 `ref_raw` 专用于涨跌停判定；明确滑点仅作用于成交价而非抬高止盈触发阈值（或保留可选参数并明示语义）；显式拒绝非正入场价。
   - `strategy.py`：`candidates` 改用因果乘法复权计算 `ma_stats`、周K、缠论与波浪输入，原始 `cr` 专用于 `>=3元`、流通市值与 `limit_runs`；同步确保截断测试在跨越事后分红/送转事件时严格满足点时不变性。
   - `weekly_pool.py`：`weekly` 模式全部技术指标（`dist_ma20`、`回踩20日线`、`老鸭头`、`tech`、`day_pct`/`stale`）统一改用因果乘法复权价，`price`（未复权）仅用于 `>=3元` 与流通市值计算；`load_prices` 显式过滤 `volume_shares > 0`；统一 `weekly` 与 `oversold` 的 `RSI14` 初始化方式（避免 `prepend=c[0]` 与 `.diff()` 分裂）；参考 `pandas` `7bea84d268`（2026-11-19）确保 `ewm(adjust=False)` 输入无停牌 `NaN`。
   - `factors.py`：除权参考价 `prev[j]` 与 `simulate.py` 对齐按分四舍五入，修复 `shift` 前导填 `0` 改为 `np.nan` 并核实 `cross`/`r`/`duck` 边界。
3. **合成验收测试**：
   - 构造“交易结束后发生大额现金分红（令 `affine-qfq` 缩水甚至转负）”合成库，验证 `simulate.py`、`strategy.py`、`weekly_pool.py` 截断前后（含/不含未来分红）信号、排名与收益率**逐位一致**。
   - 构造“历史 `--asof` 位于 10 送 10 拆股前”合成库，验证 `weekly_pool.py` `dist_ma20` 为 `0.0%` 而非 `+100%`，除权日 `+5%` 放量不误判 `stale=True`。

### T2（P0）：PIT 财报可见性统一与 `0430` 年报/一季报碰撞修复（对应门禁 G2）

1. **问题根因**：真实库 2016+ 存在 **44,104 对**同 `(symbol, avail_date)` 碰撞（100% 在 `0430`），`risk_filter.py:16` 使用 `merge_asof(..., right_on='avail_date')` 在一季报未披露而年报已披露时丢弃有效年报；`weekly_pool.py:109` 非 legacy 分支在 `.tail(3)` 前未滤除未披露季报；1991–1999 年 65 行 `f314` 被 `+20000000` 错算为 209x 年。
2. **实施要求**：
   - 借鉴 `microsoft/qlib` `qlib/data/pit.py`（MIT，仅概念参考，不复制源码）双时间轴 PIT 思路，在公共模块实现统一 `parse_f314_date`（`f314<=0` 或 `>=991231` 视作未知；`f314>=900000` 按 `19000000 + f314` 或按 `report_date` 世纪推断）与统一 `known = max(avail_date, ann_date)` 规则。
   - 重写 `risk_filter.py:flag()`：对每个 `(symbol, date)` 从 `known < date`（严格早于信号日）的已披露报告中按 `report_date` 取最新一期，再匹配其去年同期（同样要求 `known_y < date`），彻底消除 `merge_asof` 对 `0430` 双报告的覆盖丢弃。
   - 修复 `weekly_pool.py:visible_financials()` 非 legacy 路径：先按 `known < asof` 过滤再取 `.tail(3)`。
   - 统一 `trading_calendar` 对已知休市日（如 `20181231`）的校验或显式告警，不静默把休市日当作可交易日。
3. **合成验收测试**：
   - 固化反例 `ce_risk_filter_avail_date_collision`（`20241231` 年报 `f314=250320` + `20250331` 一季报 `f314=250515`，在 `20250505` 查询应命中 `20241231` 年报且 `valid=True`；在 `20250516` 查询切换至 `20250331` 一季报）。
   - 覆盖 `f314=990428`（1999 年报）、`f314=991231`、`f314=0`、`f314=NULL` 边界测试。

### T3（P0/P1）：`scripts/tdx_engine.py` 因果语义、变量窗口、停牌对齐与数值精度整改（对应门禁 G3）

1. **问题根因**：变量 `N` 被 `_to_int` 取全期（含未来）中位数坍缩；2D 停牌 `NaN` 撕裂 `MA`/`REF` 与 `EMA` 语义；`DRAW_*:=CONST(...)` 绕过未来函数拦截；`fn_std` 大数抵消；`_namelike` 错做子串匹配；`main()` 硬编码失效路径与未来泄露变量。
2. **实施要求**：
   - **变量周期参数**：按 `backtest_v21.py` 已有 `variable_ref` / `variable_count` 风格，在 `tdx_engine.py` 为 `REF` 与 `COUNT` 实现真正的逐 bar 因果变量 `N` 支持；对于暂未实现逐 bar 变长窗口的函数（如 `MA`/`HHV`/`LLV`/`STD`/`EMA`/`SMA`），当传入非常数数组 `N` 时**显式抛出并拒测**（标注 `不支持变量窗口:<FUNC>`），严禁再使用全期 `np.nanmedian(n)` 静默坍缩！
   - **停牌 `NaN` 语义一致性**：区分“逐股压缩有效交易 bar 计算后再映射回 2D 日历网格”模式（与 TDX 客户端逐股 K 线语义一致），或对停牌空洞做显式策略说明并保证 `REF`/`MA`/`HHV`/`LLV`/`EMA`/`SMA`/`FILTER` 行为一致。
   - **未来函数与绕过封堵**：修复 `_has_const_call` 豁免逻辑——仅允许语句以纯绘图函数调用开头（`re.match(r"^(DRAWTEXT|DRAWTEXT_FIX|DRAWICON|STICKLINE|...)\s*\(", st_up)`），禁止变量赋值含 `DRAW` 绕过；在因果模式下显式拦截 `CURRBARSCOUNT`、`TOTALBARSCOUNT`、`ISLASTBAR`、非时点 `CAPITAL`、`FINONE` 等未来/静态快照引用，或要求显式传入 PIT 2D 序列。
   - **数值与函数语义**：借鉴 `numpy` `sliding_window_view` 思想，将 `fn_std` 改为两遍/中心化方差计算以消除大数灾难性抵消；将 `_namelike` 改为前缀匹配 `nm.startswith(p)` 并新增 `NAMEINCLUDE`（子串匹配）；修复除法 `<1e-12` 阈值误杀（仅对 `== 0` 置 `NaN`）。
   - **路径解耦**：移除 `tdx_engine.py` 顶部硬编码 `D:\stockdata` 与 `d:\BaiduSyncdisk\...`，改为 CLI 参数必传且默认只读 URI。
3. **合成验收测试**：
   - 将本轮 5 个反例（`ce_tdx_variable_ref`、`ce_tdx_const_draw_bypass`、`ce_tdx_suspension_nan`、`ce_tdx_std_cancellation`、`ce_tdx_namelike_prefix`）全部转为 `scripts/test_tdx_engine.py` 正式单元测试并全部通过。

### T4（P0/P1）：`mainboard` 执行边界与 NAV 部分待退出修复（对应门禁 G4）

1. **涉及文件**：`research/weekly/screen/mainboard/strategy.py`、`simulate.py`、`backtest_truthfulness.py`、`scripts/backtest_q4_limit_streaks.py`。
2. **实施要求**：
   - `backtest_truthfulness.py:149`：`nav_series` 计算 `exit_max` 时同步检查 `pending = g.status.str.startswith("待").any()`，存在任一 `待退出` 标的时 `exit_max = end`，彻底修复部分平仓批次提前冻结净值（反例 `ce_nav_series_partial_pending` 真值 `0.955`）。
   - `backtest_truthfulness.py:409,433-446`：消除 `20261218..20261224` 硬编码，改为从输入 `xg3_lists` 与 `--asof` 动态推导信号日、入场日、第 3 日与截断序列；同时让 `truncate_db` 在截断测试中基于原始价 + `adjust_events` 验证因果乘法复权截断不变性。
   - `strategy.py:77-78`：删除 `limit_runs` 中冗余的 `if i == 0: continue`（当 `before` 存在且 `base_close` 有效时正常检测 `sub[0]` 是否涨停）；保留 `before is None` 时跳过 `i == 0`。
   - `strategy.py:52`：`is_B` 对 `d["chan"]["trend"]` 与 `w["chan"]["trend"]` 增加 `or ""` 判空防护。
   - `simulate.py`：支持可选 ST 5% 限价参数（用于历史对照样本中已知 ST 标的）；保持默认主板非 ST 10% 规则不变。
   - `scripts/backtest_q4_limit_streaks.py:82`：修复 `quarter_first == 0` 时的负索引回绕防护。
3. **合成验收测试**：
   - 将 `ce_strategy_limit_runs_i0_skip`、`ce_strategy_is_B_none_trend`、`ce_nav_series_partial_pending` 全部纳入 `test_strategy.py` 与 `test_backtest_truthfulness.py` 并全部通过。

### T5（P1）：只读真实库重跑对照与 500/1000 日/全历史质量复核（真实与合成严格隔离）

1. **真实与合成隔离规范**：
   - 所有合成单元测试一律使用 `:memory:` 或 `tempfile.TemporaryDirectory()`，测试结束后自动销毁，不得在仓库内残留临时 `.db`/`.csv`。
   - 只读真实库回归必须显式传入 `--db D:\Projects\stockdata\a_share_prices.db`，统一 `mode=ro` + `PRAGMA query_only=ON`，并在执行前后记录文件大小、`mtime` 与 SHA-256。
   - 真实回放输出仅写入新创建的独立验收子目录（或仓库外指定临时目录），不得覆盖既有 `research/weekly/2026-12-24-对照数据/` 与 `research/weekly/2026-12-24-Helium-P0-对照/`。
2. **必须交付的量化对照表（仅汇总指标，禁止输出个股推荐）**：
   - 旧版 51 周固定样本与 XG3 20261218 固定样本在“修复前 `affine-qfq-v1` vs 修复后因果乘法复权”下的逐项差异归因（样本数、批次均值、累计、最大回撤、止盈触发数、偏差分布）。
   - 主板 500 日 / 1000 日 / 全历史（2016–2026）各时间切分下：逐笔均值 vs 按日等权均值、含退市 vs 仅在市幸存者偏差、未成交/停牌/跌停顺延分布。

### T6（P0，需用户确认 1.2 裁决后执行）：TDX 主图/选股公式一致性与客户端编译校验（对应门禁 G5）

- 仅在用户明确裁决 1.2 中的每一项口径后实施：
  - 消除 `01_个股穿越牛熊主图.txt` 中 `TQFLAG=0`（不复权对子顶/豹子顶）与前复权主图的同文件互斥；
  - 修正 `TECHBUY`（`QID_RAW` → `QID_OK`）及 `WAVE_RAW` 与 `02_深坑波段底.txt` 的漂移；
  - 修正主图 `ZDF_LIM` 对 ST 5% 与 ETF 涨跌幅的区分，以及 `ST_OK` 补充 `退`/`退市` 过滤；
  - 全部改动公式须在本地通达信客户端实际编译确认 0 语法错误并记录结果（若本轮未在 GUI 内编译，须显式标注未测项，不得伪造“0 语法错误”）。

### T7（P2）：双语 README 同步与仓库结构治理（对应门禁 G7）

1. **双语 README 修正**：
   - 更新 `README.md` 与 `README.en.md`：移除失效路径 `D:\stockdata`、`D:\jiuyan-industry-library`（或明确标注历史路径已迁移至仓库外配置参数）；修正“全部严格零未来函数，0 语法错误”为准确表述（区分纯价格技术逻辑无未来函数 vs 客户端历史回放中 `FINONE`/`FINANCE(7/46/52)`/`CAPITAL`/`NAMELIKE` 的当前快照限制，以及尚未客户端编译的文件）；明确标注各策略适用域边界（主板 300亿/10万户 vs 公式旧口径 500亿/15万户/12万户）与当前 **HOLD / 仅研究** 定位。
2. **仓库结构卫生与去重**：
   - 核对并治理逐字节重复文件：`03_选股策略/03_观察池选股.txt` 与 `research/weekly/screen/周池选股.txt`（保留单一主源并更新引用说明）。
   - 在 `scripts/README.md`（或治理清单）中将 5 个硬编码失效路径脚本（`dedup_formulas.py`、`backtest_11year.py`、`backtest_bear_lianban.py`、`scan_mainline_latest.py`、`monitor_4stage_growth.py`）及 `backtest_v21.py`/`backtest_watch_pool.py` 的旧 `formulas/` 路径明确标为“历史归档脚本”，未经明确授权**不得删除历史文件或自动清理真实数据**。
   - 检查 `.gitignore` 确保 `__pycache__/`、`.pytest_cache/`、临时输出目录不入库；禁止复制整套工程或存留多份重复构建缓存。

---

## 四、验收命令与阶段放行标准

实施者（Claude Code）须在 Python 3.12.12 环境下逐项运行并记录时间戳、退出码与摘要（全部命令必须 exit code 0）：

```powershell
# 1. 仓库状态与无 CI 检查
git status --short --branch
Test-Path .github   # 必须为 False

# 2. 数据库操作前/后只读零污染校验
Get-FileHash D:\Projects\stockdata\a_share_prices.db -Algorithm SHA256

# 3. 全部 10 套既有 + 新增回归单元测试（Python 3.12.12，零全局安装）
$py = "C:\Users\Hayas\AppData\Roaming\uv\python\cpython-3.12.12-windows-x86_64-none\python.exe"
# 依次在 scripts / research/weekly / research/weekly/screen / research/weekly/screen/mainboard 执行：
& $py -m unittest -v test_tdx_engine test_backtest_external_entries test_backtest_v22 test_backtest_v23 test_backtest_watch_pool
& $py -m unittest -v test_factors test_risk
& $py -m unittest -v test_weekly_pool
& $py -m unittest -v test_strategy test_backtest_truthfulness

# 4. 只读真实库固定样本回放对照（写入独立新输出目录，不覆盖 12/24 基线）
& $py research/weekly/screen/mainboard/backtest_truthfulness.py --db D:\Projects\stockdata\a_share_prices.db --xg3-root <归档20261218目录> --legacy-archive <旧51周归档> --asof 20261225 --out <隔离输出目录>
```

### 放行门禁总表

| 门禁 | 放行条件 |
| :--- | :--- |
| G1 因果乘法复权 | T1 合成测试 + 真实库 51 周与多切分对照完成，无 `affine-qfq` 非正价/比值失真 |
| G2 PIT 财报与 `0430` 碰撞 | T2 `0430` 碰撞与 199x/991231 回归全部通过 |
| G3 `tdx_engine.py` 因果语义 | T3 5 项反例全部转正通过，无静默中位数变量窗口与 `CONST` 绕过 |
| G4 执行边界与 NAV | T4 3 项反例全部转正通过，`backtest_truthfulness.py` 无硬编码日期 |
| G5 公式口径一致性 | 须用户确认 1.2 裁决后完成 T6，未在客户端编译则如实标未测 |
| G6 数据缺口声明 | 历史 ST / 两融 / 自由流通缺口在报告与 README 显式声明，不伪造历史业绩 |
| G7 仓库卫生与文档 | 重复文件治理完成、无新增缓存/无 `.github/workflows`、原未跟踪文件完好保留 |

---

## 五、执行契约

- 仅在现有 `main` 单线实施，不建分支或 worktree，不覆盖既有未跟踪文件（`AGENTS.md` 与两份 12/24 任务书）。
- 每完成一项修复须记录精确修改文件路径、行号、原因、测试命令与退出码，产出同目录阶段验收报告，**停在阶段验收等待主管与独立审查复核**；仅在验收全部通过且符合当次授权范围时，再由主管确认是否普通提交推送（严禁 `git add -A` 或纳入无关未跟踪文件）。
- 禁止调用 Microsoft Office，禁止联网抓取、禁止实盘下单、禁止修改用户自选名单与日常任务。
