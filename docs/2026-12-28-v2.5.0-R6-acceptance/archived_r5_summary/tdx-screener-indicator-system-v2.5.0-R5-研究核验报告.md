# 通达信四策略六指标 v2.5.0-R5 研究核验与补全报告（Research Only / HOLD）

- 生成时间：2026-12-28 21:03:30（北京时间）
- 状态：**Research Only / HOLD**；非正式发布，不构成荐股、实盘或交易依据
- 基线：main `310a61bce515a9f5e29ac9cb403e670ceb107d68`；R4 中断候选原位延续，未新建项目/分支/工作树/整仓副本
- 任务书：`docs/2026-12-28-v2.5.0-R5-Helium-Medium-研究与开发任务书.md`
- 冻结配置 SHA-256：`52f43438e24485a0aa18be8ab26698dffd3ba7139dce16b24f0b9ea7be8d39aa`；R5 代码树 SHA-256：`48c4ee1d44eab7d1ccb7a5499a6d18082b50467b0857556fdec8f0407fc506f4`（方法：sha256 over sorted relpath NUL file-sha256 LF for all src files）
- 真实库只读运行：退出码 `0`，耗时 `318.6` 秒；DB SHA-256 前后一致=`True`
- 最终自检：`final_verification_r5.json`（结论以该文件为准）；独立审查待主管/独审方执行

## 一、执行边界、R4 盘点与零污染

1. **R4 候选盘点**：开工前只读盘点 `72` 个文件（源码 `71`，含 `50` 个 Python 模块；合成输入 `1` 个），逐文件登记路径、字节、mtime、SHA-256 与语法导入检查，见 `r4_initial_inventory_r5.json`、`preflight_r5.json`。
2. **R3 基线差异**：R4 初始相对 R3 `310a61b` 仅 7 文件有差异（config/metrics/portfolio/runner/signals/pit/test_r3_fixes），为中断半成品；R5 在 R4 原位继续，最终未改动冻结 R4 文件 `63` 个，R5 修改/新增 `12` 个（清单见 `module_change_manifest_r5.json`）。
3. **R3 历史证据零改**：R3 交付清单 140 项全部匹配（missing=0, mismatch=0）；R3 源码树哈希匹配冻结值 `ad5b588c6ed48122d28cf282f50f75659921bd109510f4932e12985d4e676b97` = `True`。
4. **治理与公式**：根 `AGENTS.md` v1.1 SHA-256 `a2a4d39130f380bb3b4340bee0f5a45b899f1c59816184b43ad3e2cf61a412e7`，旧 v1.0 记录 `cfc2a6d66f2faaba8bddf19ceb7d5a1e70ef3d76fe2bd0f8a57a01bce6b3c7fb` 保留在追加式台账 `AGENTS_hash_ledger_r5.json`；根 10 份生产公式与 R4 `src/formulas_readonly` 副本逐字节未改（`True` / `True`）。
5. **只读数据库**：`D:\Projects\stockdata\a_share_prices.db`，运行前大小 `3426447360` 字节、SHA-256 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`；运行后 `3426447360` 字节、SHA-256 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`；侧文件 `[]`；前后一致=`True`。说明：R3 记录的 `8f33...` 为 12-25 旧库，2026-12-28 16:05 全量更新后为新基线 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`。
6. **路径卫生**：全部写入限于 `candidate-2026-12-27-v2.5.0-r4/acceptance_r5/` 与 `src/` 内 R5 授权文件；未写盘根目录/项目外；临时真库子集与合成库运行后删除（`truncation_check_r5.json.tmp_removed=true`、`synthetic_db_removed=true`）；无 `__pycache__`/`.pyc`（`True`）；Git 仍 `main` `310a61bce515a9f5e29ac9cb403e670ceb107d68`，无 `.github/workflows`。

## 二、R3 独审缺陷清零（3 项 P1 + 4 项 P2）

| 缺陷 | 级别 | R5 实现位置与修复 | 验证证据 |
| --- | --- | --- | --- |
| P1-1 强弱市对齐基准1日前视/成本漏扣/跨状态截断 | P1 | `metrics.py: aligned_regime_benchmark` 以 `d_{i-1}` 收盘状态决定 `d_i` 暴露；按切换腿计买卖费用+滑点；`aggregate_group` 输出 `cond_*`、`pnl_attr_*`、`pnl_attr_cross_state_carryover_pct`，跨状态盈亏独立列且强+弱+unknown+跨状态=总净值 | T-P1-1；`test_r5_fixes.R5P1RegimeTests`；真实强/弱市行见第五节 |
| P1-2 T+1开盘买入循环泄露同日收盘价 | P1 | `portfolio.py` 拆为 Stage1 盘前快照/公司行动、Stage2 开盘撮合（只读快照+open/ref/limit/scale）、Stage3 收盘退出与盯市；新仓 `last_price=entry_open_adj`，收盘统一盯市 | T-P1-2 收盘±20%反例不改开盘决策；`stage_isolation=preopen_snapshot_then_open_fill` |
| P1-3 收窄窗口硬编码 full_2016_2026 KeyError | P1 | `runner.py` 容量/敏感性窗口从 `capacity_window` 回退到首个配置窗口；`xg4_subtrigger_diagnostics` 周期键由当前 windows 动态派生；报告/输出键动态 | T-P1-3 四类窗口(500d/1000d/valid/tiny_custom) CLI rc=0 且无硬编码键 |
| P2-1 股本PIT陈旧季报覆盖新gbbq/同日冲突 | P2 | `weekly/pit.py` 统一按(生效/可见日, 报告期, seq)三级优先级解析；较晚gbbq覆盖旧报告期gpcw；同生效日冲突无法消歧标 `unknown` 并记录异常键；`data.cap_arrays` 对 unknown 置 NaN | T-P2-1 合成DB；异常键 `share_capital_conflict:b:20250101`；真实库异常数见 coverage |
| P2-2 最小佣金混算印花税/过户费 | P2 | `portfolio.py: _buy_fill/_sell_fill/_cost_components` 分列佣金、过户费、印花税与滑点；最小佣金仅作用于佣金；卖出总费用封顶成交额；交易费用四舍五入逐笔对账残差≈0 | T-P2-2；XG3 逐笔费用表 `trade_cost_breakdown_xg3.csv`；summary 费用合计与残差列 |
| P2-3 XG4纯价量对照残留top_ok | P2 | `signals.py: _PriceOnlyView` 仅暴露价量字段，`_price_only_arrays` 计算纯价量三策略；XG4完整版保留 `top_ok`；配置断言 `xg4_price_only_zero_fundamentals=true` | T-P2-3 在市/缺失基本面双标的价量信号完全一致；禁用属性缺失/AST无字段读取 |
| P2-4 治理/中英文描述不一致 | P2 | 配置版本统一 `v2.5.0-R5`；移除旧乐观ST参照变体与描述；规则/未知枚举/局限声明中英文一一对应；英文报告表头全英文 | T-P2-4；`strategy_matrix.json`、`rules_registry.json`；本报告与英文报告 |


**历史污染清除**：`signals.py` 不再生成 `*_optimistic_nonst_ref`，不读取 `is_st_current` 过滤历史样本；`runner.py` 生存偏差统计不再按当前ST名剔除；涨跌停按规则表查询，历史ST状态一律 `unknown` 并给上下界；不存在把2026-07-06后的10%或更早5%全局倒填的逻辑。

## 三、公开规则补查（2026-12-28，仅公开来源）

所有外查仅访问公开页面/公开 GitHub API，未发送任何私有代码、数据库、真实证券名单或参数配置。核验勾选结果见 `source_verification_r5.json`（13/13 通过）。

| 主题 | 结论（公开来源核实） |
| --- | --- |
| 上交所主板风险警示涨跌幅 | 2026-04-24 公告（上证发〔2026〕41号）：主板风险警示股票涨跌幅由 5% 调整为 10%，自 **2026-07-06** 施行；交易规则2026修订同步生效。 |
| 深交所主板风险警示涨跌幅 | 2020修订交易规则 3.3.15：ST/*ST 5%、其他10%；2026-04-24 修订通知及《交易规则（2026年修订）》自 **2026-07-06** 施行，3.3.13 主板10%、创业板20%，风险警示板条款不再单列主板5%。2023修订全文未单独提取，区间标注依据与局限。 |
| 创业板/科创板/北交所 | 证监会上海监管局 2026 文章：创业板与科创板风险警示股票此前已统一为20%（创业板2020-08-24起），北交所风险警示股票30%。 |
| 除权除息参考价 | 深交所2020修订4.4.2与2026修订4.4.2、2018-10-17投教：`[(前收盘价-现金红利)+配股价格×股份变动比例]/(1+股份变动比例)`；交易所同意的重整等特殊调整未建模，沿用数据库 m_factor/c_amount 的因果乘法复权。 |
| 证券交易印花税 | 财政部/税务总局2023年第39号公告：自 **2023-08-28** 起减半征收；印花税法1‰、出让方单边→实际0.05%；此前（2008-09-19起）1‰单边；更早双边期标 `unknown`（窗口外）。 |
| 过户费 | 中国结算：2015-08-01起沪深A股统一按成交金额 **0.02‰** 双向；2022-04-29总体下调50%至 **0.01‰** 双向；2015-08-01前沪市按成交面值0.3‰、深市按成交额0.0255‰口径不同，标 `unknown`。 |
| Qlib / Alphalens-reloaded | 仅用 `gh api` 查元数据：Qlib main 最新提交 `8a165037...`（2026-12-07）；Alphalens-reloaded 最新 release 0.5.1（2026-10-26）、0.5.0（2026-10-17），main 最新提交 `f1468f16...`（2026-12-21）。未安装、未复制代码，仅参考 PIT/交易日历/分组与换手诊断思想。 |


主要公开来源链接（完整列表与本地证据文件见 `rules_registry.json` 与 `source_verification_r5.json`）：
- [上海证券交易所交易规则（2026年修订）发布通知](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)（2026-04-24，生效 2026-07-06）
- [关于发布《深圳证券交易所交易规则（2026年修订）》的通知](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html)（2026-04-24，生效 2026-07-06）
- [深圳证券交易所交易规则（2026年修订）全文](https://docs.static.szse.cn/www/lawrules/rule/trade/current/W020260424690713155663.pdf)（2026-04-24，生效 2026-07-06）
- [深圳证券交易所交易规则（2020年修订）](https://cs.com.cn/tj/03/03/202003/P020200313662839077446.pdf)（2020-03-13）
- [深交所投教问答（2023年第2期）：主板风险警示股票涨跌幅5%（检索摘要，未单独拉取正文）](https://www.szse.cn/www/investor/knowledge/t20230306_599093.html)（2023-03-06）
- [microsoft/qlib main latest commit (gh api)](https://github.com/microsoft/qlib)（2026-12-07）
- [alphalens-reloaded releases (gh api)](https://github.com/stefan-jansen/alphalens-reloaded/releases)（2026-10-26）
- [alphalens-reloaded main latest commit (gh api)](https://github.com/stefan-jansen/alphalens-reloaded)（2026-12-21）
- [如何计算除权（除息）价？](https://investor.szse.cn/knowledge/stock/other/t20181017_555756.html)（2018-10-17）
- [深交所就调整主板风险警示股票价格涨跌幅限制比例公开征求意见](https://www.szse.cn/aboutus/trends/news/t20250627_614643.html)（2025-06-27）
- [风险警示板交易事项指南（2026年修订）](https://www.szse.cn/lawrules/service/member/t20260630_621404.html)（2026-06-30，生效 2026-07-06）
- [A股交易新规7月6日起施行](https://www.csrc.gov.cn/shanghai/c105566/c7643909/content.shtml)（2026-07）
- [财政部 税务总局关于减半征收证券交易印花税的公告（2023年第39号）](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm)（2023-08-27，生效 2023-08-28）
- [中国结算：4月29日起股票交易过户费下调50%](https://jrj.sh.gov.cn/SCDT197/20220429/f715759a877b4158812eb6df70ccb49e.html)（2022-04-29）
- [中国结算：沪深两市交易过户费统一下调至0.02‰（引中国结算通知）](https://finance.sina.com.cn/stock/y/20150709/222322641178.shtml)（2015-08-01）

规则引擎落地：`rules.py` 按(交易所,板块,日期,已知状态)查询涨跌停与税费版本；历史ST未知时主板/创业板2020前等区间给出乐观上界(10%/20%)与保守下界(5%)，2026-07-06后主板收敛为10%，2020-08-24后创业板收敛为20%；缺失版本 `rule_status=unknown` 走分层。

## 四、四策略六指标冻结核验矩阵

### 4.1 四选股策略（生产公式逐字节冻结）

| 策略 | 名称 | 公式SHA前16位 | 关键条件 | TDX-Python纯价量核心 | 客户端编译 |
| --- | --- | --- | --- | --- | --- |
| XG1 | 深坑重拳 | 1f8f3ab86a193b0a | 通过 | True (TDX=1, Py=1) | 通达信客户端编译：未验收 |
| XG2 | 深坑波段底 | f60c85a5d63a5f0d | 通过 | True (TDX=2, Py=2) | 通达信客户端编译：未验收 |
| XG3 | 观察池/主板复选 | 84165165854fa8aa | 通过 | 跳过 | 通达信客户端编译：未验收 |
| XG4 | 急跌反包及极端深坑 | 9cdc782a5feafdb1 | 通过 | True (TDX=1, Py=1) | 通达信客户端编译：未验收 |


XG3 固定样本校验：`{'sample_symbols': 50, 'ma_stats_evaluated': 50, 'ma_stats_ok': 40, 'limit_runs_flagged': 0, 'benchmark_window_rule': 'entry_open_to_exit_close_aligned (20261221 open -> 20261223 close); excluded 20261224,20261225', 'entry_day': 20261221, 'planned_exit_day': 20261223, 'note': '仅 1 期真实固定名单（20261218），insufficient_sample，仅作描述性事实，禁止外推或输出置信区间/p值结论；A 类日周双向上+缠论/波浪复选需要外部 chan_core 且缺历史官方两融/逐日ST，R5 不执行多期代理重放。limit_runs 静态检查未传入 adjust_events（仅原始价近似），不作为精确涨停判定证据。'}`

| 指标 | 前缀不变 | 变值确认 | 假阳性过滤 | 静态快照拦截 | TDX客户端编译 |
| --- | --- | --- | --- | --- | --- |
| I01 | True | True | True | True | 通达信客户端编译：未验收 |
| I02 | True | True | True | True | 通达信客户端编译：未验收 |
| I03 | True | True | True | True | 通达信客户端编译：未验收 |
| I04 | True | True | True | True | 通达信客户端编译：未验收 |
| I05 | True | True | True | True | 通达信客户端编译：未验收 |
| I06 | True | True | True | True | 通达信客户端编译：未验收 |

六指标语义、复权口径与 PIT 局限（`indicator_matrix.json`）：

| 指标 | 图形/信号与警告区分 | 复权/计算口径 | 历史可得性与PIT局限 | 因果性 |
| --- | --- | --- | --- | --- |
| I01 | 主图叠加：MA13/MA60、涨跌停K线变色、POOL1/POOL2/WAVE_PRIO入池标记、TECHBUY启动买点、修复/旗形观察、20日防守线与四级卖点；入池≠买点。 | 第9节要求日线前复权；第10节 PT_OK 硬要求 TQFLAG=0（不复权），同图互斥，属 T6 HOLD；ZDF_LIM 未区分 ST 5%。 | CAPITAL / FINVALUE(242) / NAMELIKE 为当前快照字段，历史回放非PIT；默认引擎拦截 CAPITAL/FINVALUE/NAMELIKE/NAMEINCLUDE。 | 价格逻辑使用 BARSLAST+REF(LOW,KEY_BAR)+COUNT 因果；TECHBUY 用 QID_RAW 绕过 BASE_OK，WAVE_RAW 停留 BAVG<=-15 与 XG2 漂移，均属 T6 HOLD。 |
| I02 | 副图：三周期平均乖离、21日慢KDJ、底部脉冲 S_B3/S_B1/S_B2/S_B4；顶部卖点 SELL_HOT/SELL_DIV/SELL_BRK；底部脉冲不等于全策略买点。 | 日线前复权；建议因果乘法复权，避免 affine-qfq 非正价扭曲 B6/B24/B32 除法。 | 纯价量因果逻辑，无财务/快照字段。 | 纯价量因果；前缀截断逐位一致（引擎 target_signal 验证）。 |
| I03 | 副图：资金动能柱、地量点、SCORE_5D、SIG_A2主力进场、双轨共振、MACD+RSI14顶底背离警示；观察提示不等于买入指令。 | 日线及多周期前复权（量比/价差比值要求正价格复权）。 | 纯价量因果逻辑；变量窗口 REF(...,A1_D+1) 逐bar因果计算。 | 变量 REF/COUNT 因果；前缀截断逐位一致。 |
| I04 | 副图110分制观察评分：PASS/SCORE/RANKKEY/PREFER/CAND/BACKUP；仅观察池评分，不等同 XG3 正式复选或买入信号。 | 注释要求日线前复权；但 C>=3 与 CAPYI=FINANCE(7)*C 在客户端受前复权缩放影响，与 Python 未复权价存在口径差异（T6 HOLD）。 | FINANCE(3/7/52)、FINONE(242,0,0/1/2)、FINVALUE(242)、NAMELIKE/NAMEINCLUDE 为当前快照，历史非PIT；默认引擎拦截 FINANCE/FINONE/FINVALUE/NAMELIKE/NAMEINCLUDE。 | 价量部分因果；财务字段历史不可精确复现；客户端历史回放为快照口径。 |
| I05 | 宽基主图：MA20/60/250、缠论一/二/三买 SIG_C1/C2/C3、SIG_ZDEEP深坑、SIG_RES双底共振、SIG_TOP顶背驰、15日防守线；预警≠必然上涨。 | 宽基指数无除权除息，直接原始点位计算。 | 纯指数价格因果逻辑；五大宽基历史覆盖完整（科创50自20191231）。 | 纯价格因果（含 REF(LLV(LOW,10),KEY_N) 逐bar因果）；前缀截断逐位一致。 |
| I06 | 宽基副图：波动率Z-Score×20、21日慢KDJ、正轴 SIG_ZDEEP/C2/C1/KDJ、负轴与顶部 MACD+RSI14 背离；缺少主图 SIG_C3。 | 宽基指数原始点位，无需复权。 | 纯指数价格因果逻辑，无未来函数；历史宽基完整覆盖。 | 纯价格因果；前缀截断逐位一致。 |


真实 `sh000300` 指标前缀审计：目标数 `27`，全部一致=`True`；I01/I04 使用 PIT 代理核心子公式，I02/I03/I05/I06 为完整公式27目标。

全部“通达信客户端编译：未验收”，未进行客户端编译或实盘验证；公式文本未修改。

## 五、窗口、走步切分、净化与前缀截断

### 5.1 配置窗口（基线成本、regime=all；500日/1000日/全历史动态截取）

| 变体 | 窗口 | 评估起点 | 窗口交易日 | 信号 | 完成 | 净均值% | NAV% | 基准% | 超额pp | 样本不足 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | full_2016_2026 | 20160101 | 2668 | 4024 | 296 | 2.2200 | 113.52 | 12.11 | 101.42 | False |
| XG1_legacy | last_1000d | 20221114 | 1000 | 2855 | 110 | 3.7711 | 67.86 | 2.51 | 65.36 | False |
| XG1_legacy | last_500d | 20241205 | 500 | 1283 | 54 | 2.5019 | 4.68 | -0.83 | 5.50 | False |
| XG1_legacy | train_2016_2020 | 20160101 | 1218 | 600 | 122 | 0.8548 | 2.15 | 49.62 | -47.47 | False |
| XG1_legacy | valid_2021_2023 | 20210201 | 727 | 579 | 77 | 2.3728 | 35.95 | -36.89 | 72.84 | False |
| XG1_legacy | test_2024_2026 | 20240130 | 723 | 2822 | 83 | 5.0386 | 71.56 | 19.85 | 51.71 | False |
| XG2_legacy | full_2016_2026 | 20160101 | 2668 | 1863 | 297 | 2.5271 | 195.08 | 12.11 | 182.97 | False |
| XG2_legacy | last_1000d | 20221114 | 1000 | 1045 | 104 | 3.0118 | 60.79 | 2.51 | 58.28 | False |
| XG2_legacy | last_500d | 20241205 | 500 | 663 | 59 | 2.0484 | 20.91 | -0.83 | 21.74 | False |
| XG2_legacy | train_2016_2020 | 20160101 | 1218 | 633 | 136 | 1.5465 | 20.29 | 49.62 | -29.32 | False |
| XG2_legacy | valid_2021_2023 | 20210201 | 727 | 199 | 68 | 4.7647 | 81.99 | -36.89 | 118.88 | False |
| XG2_legacy | test_2024_2026 | 20240130 | 723 | 1005 | 79 | 3.9133 | 61.37 | 19.85 | 41.52 | False |
| XG4_legacy | full_2016_2026 | 20160101 | 2668 | 610 | 128 | 5.3539 | 183.06 | 12.11 | 170.95 | False |
| XG4_legacy | last_1000d | 20221114 | 1000 | 517 | 61 | 9.3791 | 147.35 | 2.51 | 144.85 | False |
| XG4_legacy | last_500d | 20241205 | 500 | 462 | 37 | 2.6538 | 13.52 | -0.83 | 14.34 | False |
| XG4_legacy | train_2016_2020 | 20160101 | 1218 | 64 | 42 | 1.4408 | 6.13 | 49.62 | -43.49 | False |
| XG4_legacy | valid_2021_2023 | 20210201 | 727 | 30 | 26 | 3.8270 | 19.32 | -36.89 | 56.21 | True |
| XG4_legacy | test_2024_2026 | 20240130 | 723 | 505 | 52 | 11.5852 | 160.42 | 19.85 | 140.58 | False |
| XG1_main | full_2016_2026 | 20160101 | 2668 | 2255 | 246 | 2.8843 | 190.64 | 12.11 | 178.53 | False |
| XG1_main | last_1000d | 20221114 | 1000 | 1480 | 80 | 4.3400 | 82.82 | 2.51 | 80.31 | False |
| XG1_main | last_500d | 20241205 | 500 | 450 | 41 | 5.3176 | 44.14 | -0.83 | 44.97 | False |
| XG1_main | train_2016_2020 | 20160101 | 1218 | 486 | 120 | 1.9371 | 26.37 | 49.62 | -23.25 | False |
| XG1_main | valid_2021_2023 | 20210201 | 727 | 295 | 51 | 4.3274 | 49.45 | -36.89 | 86.34 | False |
| XG1_main | test_2024_2026 | 20240130 | 723 | 1460 | 66 | 4.4790 | 67.06 | 19.85 | 47.21 | False |
| XG2_main | full_2016_2026 | 20160101 | 2668 | 1153 | 236 | 2.9035 | 137.26 | 12.11 | 125.16 | False |
| XG2_main | last_1000d | 20221114 | 1000 | 496 | 73 | 0.1255 | -11.33 | 2.51 | -13.83 | False |
| XG2_main | last_500d | 20241205 | 500 | 209 | 45 | 3.2772 | 24.15 | -0.83 | 24.97 | False |
| XG2_main | train_2016_2020 | 20160101 | 1218 | 546 | 121 | 3.0060 | 52.48 | 49.62 | 2.87 | False |
| XG2_main | valid_2021_2023 | 20210201 | 727 | 103 | 45 | 5.5511 | 53.99 | -36.89 | 90.88 | False |
| XG2_main | test_2024_2026 | 20240130 | 723 | 481 | 60 | 1.7445 | 9.20 | 19.85 | -10.65 | False |
| XG4_main | full_2016_2026 | 20160101 | 2668 | 138 | 65 | 3.5847 | 35.49 | 12.11 | 23.39 | False |
| XG4_main | last_1000d | 20221114 | 1000 | 82 | 23 | 13.8410 | 72.26 | 2.51 | 69.76 | True |
| XG4_main | last_500d | 20241205 | 500 | 53 | 16 | 4.6746 | 14.27 | -0.83 | 15.10 | True |
| XG4_main | train_2016_2020 | 20160101 | 1218 | 47 | 34 | -0.1233 | -7.02 | 49.62 | -56.64 | False |
| XG4_main | valid_2021_2023 | 20210201 | 727 | 6 | 5 | -9.0465 | -8.86 | -36.89 | 28.03 | True |
| XG4_main | test_2024_2026 | 20240130 | 723 | 82 | 23 | 13.8410 | 72.26 | 19.85 | 52.42 | True |


- 窗口收窄与自定义窗口验证：T-P1-3 四类收窄配置均退出码0，无硬编码 `full_2016_2026` 键依赖（见 `counterexamples_r5.json`）。训练/验证窗净化隔离带按 `max(holding+max_defer, purge_days)` 并从模拟后再次剔除跨边界待退出头寸。

### 5.2 走步切分（滚动 rolling / 扩展 expanding）

| fold | 模式 | 训练区间 | 验证区间 | 测试区间 | 训练行 | 验证行 | 测试行 | 净化带 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rolling_0 | rolling | 20160104–20180117 | 20180322–20180912 | 20181116–20190517 | 500 | 120 | 120 | 40 |
| rolling_1 | rolling | 20160701–20180718 | 20180913–20190318 | 20190520–20191112 | 500 | 120 | 120 | 40 |
| rolling_2 | rolling | 20161227–20190114 | 20190319–20190909 | 20191113–20200513 | 500 | 120 | 120 | 40 |
| rolling_3 | rolling | 20170628–20190715 | 20190910–20200312 | 20200514–20201109 | 500 | 120 | 120 | 40 |
| expanding_0 | expanding | 20160104–20180117 | 20180322–20180912 | 20181116–20190517 | 500 | 120 | 120 | 40 |
| expanding_1 | expanding | 20160104–20180718 | 20180913–20190318 | 20190520–20191112 | 500 | 120 | 120 | 40 |
| expanding_2 | expanding | 20160104–20190114 | 20190319–20190909 | 20191113–20200513 | 500 | 120 | 120 | 40 |
| expanding_3 | expanding | 20160104–20190715 | 20190910–20200312 | 20200514–20201109 | 500 | 120 | 120 | 40 |


测试段结果（仅滚动/扩展测试区间，已净化尾部与模拟后边界）：

| fold | 模式 | 变体 | 训练信号 | 验证信号 | 测试原始 | 测试保留 | 测试剔除 | 完成 | 净均值% | NAV% | 评估 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rolling_0 | rolling | XG1_legacy | 287 | 111 | 33 | 13 | 20 | 11 | 10.2489 | 15.10 | True |
| rolling_0 | rolling | XG2_legacy | 271 | 80 | 41 | 23 | 18 | 13 | 7.9371 | 13.22 | True |
| rolling_0 | rolling | XG4_legacy | 21 | 16 | 2 | 0 | 2 | 0 | — | — | False |
| rolling_0 | rolling | XG1_main | 231 | 84 | 30 | 13 | 17 | 11 | 11.1127 | 16.64 | True |
| rolling_0 | rolling | XG2_main | 223 | 68 | 34 | 18 | 16 | 12 | 15.3452 | 28.17 | True |
| rolling_0 | rolling | XG4_main | 14 | 11 | 0 | 0 | 0 | 0 | — | — | False |
| rolling_1 | rolling | XG1_legacy | 177 | 62 | 13 | 13 | 0 | 9 | 1.1718 | 2.10 | True |
| rolling_1 | rolling | XG2_legacy | 159 | 49 | 12 | 7 | 5 | 6 | -4.7307 | -5.66 | True |
| rolling_1 | rolling | XG4_legacy | 22 | 8 | 3 | 3 | 0 | 2 | 4.5057 | 1.80 | True |
| rolling_1 | rolling | XG1_main | 149 | 49 | 13 | 13 | 0 | 9 | 2.9489 | 5.24 | True |
| rolling_1 | rolling | XG2_main | 147 | 43 | 12 | 9 | 3 | 8 | -2.7974 | -4.53 | True |
| rolling_1 | rolling | XG4_main | 21 | 6 | 3 | 3 | 0 | 2 | -7.0513 | -2.82 | True |
| rolling_2 | rolling | XG1_legacy | 246 | 33 | 47 | 36 | 11 | 5 | 6.9321 | 6.93 | True |
| rolling_2 | rolling | XG2_legacy | 214 | 25 | 160 | 151 | 9 | 5 | 17.7981 | 17.80 | True |
| rolling_2 | rolling | XG4_legacy | 36 | 5 | 4 | 1 | 3 | 1 | 24.9906 | 5.00 | True |
| rolling_2 | rolling | XG1_main | 205 | 30 | 42 | 33 | 9 | 6 | 4.8372 | 5.73 | True |
| rolling_2 | rolling | XG2_main | 194 | 25 | 152 | 147 | 5 | 5 | 17.7981 | 17.80 | True |
| rolling_2 | rolling | XG4_main | 31 | 3 | 2 | 2 | 0 | 2 | 15.1560 | 6.07 | True |
| rolling_3 | rolling | XG1_legacy | 256 | 36 | 18 | 8 | 10 | 7 | 11.7333 | 17.05 | True |
| rolling_3 | rolling | XG2_legacy | 204 | 156 | 15 | 4 | 11 | 4 | -5.2907 | -4.25 | True |
| rolling_3 | rolling | XG4_legacy | 39 | 1 | 3 | 2 | 1 | 2 | 6.5556 | 2.64 | True |
| rolling_3 | rolling | XG1_main | 210 | 33 | 14 | 10 | 4 | 9 | 14.2100 | 27.18 | True |
| rolling_3 | rolling | XG2_main | 185 | 150 | 9 | 3 | 6 | 3 | -8.0815 | -4.84 | True |
| rolling_3 | rolling | XG4_main | 30 | 2 | 2 | 2 | 0 | 2 | 6.5556 | 2.64 | True |
| expanding_0 | expanding | XG1_legacy | 287 | 111 | 33 | 13 | 20 | 11 | 10.2489 | 15.10 | True |
| expanding_0 | expanding | XG2_legacy | 271 | 80 | 41 | 23 | 18 | 13 | 7.9371 | 13.22 | True |
| expanding_0 | expanding | XG4_legacy | 21 | 16 | 2 | 0 | 2 | 0 | — | — | False |
| expanding_0 | expanding | XG1_main | 231 | 84 | 30 | 13 | 17 | 11 | 11.1127 | 16.64 | True |
| expanding_0 | expanding | XG2_main | 223 | 68 | 34 | 18 | 16 | 12 | 15.3452 | 28.17 | True |
| expanding_0 | expanding | XG4_main | 14 | 11 | 0 | 0 | 0 | 0 | — | — | False |
| expanding_1 | expanding | XG1_legacy | 426 | 62 | 13 | 13 | 0 | 9 | 1.1718 | 2.10 | True |
| expanding_1 | expanding | XG2_legacy | 354 | 49 | 12 | 7 | 5 | 6 | -4.7307 | -5.66 | True |
| expanding_1 | expanding | XG4_legacy | 38 | 8 | 3 | 3 | 0 | 2 | 4.5057 | 1.80 | True |
| expanding_1 | expanding | XG1_main | 336 | 49 | 13 | 13 | 0 | 9 | 2.9489 | 5.24 | True |
| expanding_1 | expanding | XG2_main | 295 | 43 | 12 | 9 | 3 | 8 | -2.7974 | -4.53 | True |
| expanding_1 | expanding | XG4_main | 30 | 6 | 3 | 3 | 0 | 2 | -7.0513 | -2.82 | True |
| expanding_2 | expanding | XG1_legacy | 496 | 33 | 47 | 36 | 11 | 5 | 6.9321 | 6.93 | True |
| expanding_2 | expanding | XG2_legacy | 414 | 25 | 160 | 151 | 9 | 5 | 17.7981 | 17.80 | True |
| expanding_2 | expanding | XG4_legacy | 52 | 5 | 4 | 1 | 3 | 1 | 24.9906 | 5.00 | True |
| expanding_2 | expanding | XG1_main | 393 | 30 | 42 | 33 | 9 | 6 | 4.8372 | 5.73 | True |
| expanding_2 | expanding | XG2_main | 346 | 25 | 152 | 147 | 5 | 5 | 17.7981 | 17.80 | True |
| expanding_2 | expanding | XG4_main | 40 | 3 | 2 | 2 | 0 | 2 | 15.1560 | 6.07 | True |
| expanding_3 | expanding | XG1_legacy | 533 | 36 | 18 | 8 | 10 | 7 | 11.7333 | 17.05 | True |
| expanding_3 | expanding | XG2_legacy | 452 | 156 | 15 | 4 | 11 | 4 | -5.2907 | -4.25 | True |
| expanding_3 | expanding | XG4_legacy | 57 | 1 | 3 | 2 | 1 | 2 | 6.5556 | 2.64 | True |
| expanding_3 | expanding | XG1_main | 428 | 33 | 14 | 10 | 4 | 9 | 14.2100 | 27.18 | True |
| expanding_3 | expanding | XG2_main | 380 | 150 | 9 | 3 | 6 | 3 | -8.0815 | -4.84 | True |
| expanding_3 | expanding | XG4_main | 43 | 2 | 2 | 2 | 0 | 2 | 6.5556 | 2.64 | True |


### 5.3 前缀截断不变性（T-CUT）

- 合成库（`test_r5_fixes.test_prefix_truncation_full_vs_physical_cut`）：完整运行 vs 物理截断至 T_cut，信号/持仓/NAV ≤T_cut 逐项一致，Python 单元回归通过。
- 真实匿名子集：`160` 只匿名真实标的、`2022-10-01..20261225` 复制只读子集；完整 asof=20261225 vs 物理截断 asof=20261130；比较信号 `817` 条一致=`True`，NAV `14080` 行跨 `20` 键零差异，交易 `817` 条（建仓 `213`/完成退出 `213`）零差异；临时库已删除=`True`。

## 六、交易仿真、费用、NAV、基准与归因

### 6.1 主基线与成本/容量（全期 2016–2026，基线成本，regime=all）

| 变体 | 信号 | 成交 | 完成 | 净均值% | NAV% | 最大回撤% | 基准% | 超额pp | CI低 | CI高 | 样本不足 | 完整层 | 缺失层 | 纯价量层 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | 4024 | 297 | 296 | 2.2200 | 113.52 | -45.80 | 12.11 | 101.42 | -58.88 | 906.80 | False | 4007 | 17 | 0 |
| XG1_main | 2255 | 246 | 246 | 2.8843 | 190.64 | -36.11 | 12.11 | 178.53 | -32.67 | 1169.56 | False | 2255 | 0 | 0 |
| XG2_legacy | 1863 | 298 | 297 | 2.5271 | 195.08 | -42.78 | 12.11 | 182.97 | -47.82 | 1663.45 | False | 1859 | 4 | 0 |
| XG2_main | 1153 | 236 | 236 | 2.9035 | 137.26 | -51.76 | 12.11 | 125.16 | -61.03 | 1082.30 | False | 1153 | 0 | 0 |
| XG4_legacy | 610 | 128 | 128 | 5.3539 | 183.06 | -31.20 | 12.11 | 170.95 | -22.06 | 1008.24 | False | 605 | 5 | 0 |
| XG4_main | 138 | 65 | 65 | 3.5847 | 35.49 | -26.71 | 12.11 | 23.39 | -42.64 | 259.92 | False | 138 | 0 | 0 |


费用情景（XG1_legacy 全期，regime=all）：

| 成本情景 | 规则表 | 信号 | 完成 | 净均值% | NAV% | 超额pp | 买方佣金(归一) | 过户费(归一) | 卖方印花(归一) | 总成本(归一) | 对账残差 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gross | False | 4024 | 296 | 2.6168 | 168.57 | 156.06 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00000000 |
| low | True | 4024 | 296 | 2.3837 | 134.73 | 122.44 | 0.02 | 0.00 | 0.06 | 0.19 | 0.00000000 |
| baseline | True | 4024 | 296 | 2.2200 | 113.52 | 101.42 | 0.04 | 0.00 | 0.06 | 0.31 | 0.00000000 |
| high | True | 4024 | 296 | 1.9545 | 83.08 | 71.26 | 0.06 | 0.00 | 0.06 | 0.47 | 0.00000000 |
| high30 | True | 4024 | 296 | 1.7508 | 62.66 | 51.07 | 0.05 | 0.00 | 0.05 | 0.58 | 0.00000000 |
| stamp_flat_0_10 | False | 4024 | 296 | 2.2050 | 111.70 | 99.65 | 0.04 | 0.00 | 0.08 | 0.33 | 0.00000000 |
| stamp_flat_0_05 | False | 4024 | 296 | 2.2562 | 118.06 | 105.95 | 0.04 | 0.00 | 0.04 | 0.29 | 0.00000000 |


注：主回测初始资金为 1.0，上表费用分量为同一归一化货币单位（非人民币元）；实际元口径逐笔见第6.5节 XG3 逐笔费用表（初始资金100,000元，50槽，每槽约2,000元）。


容量敏感性（容量窗口全期，基线成本，regime=all）：

| 策略 | 变体 | 容量 | 信号 | 完成 | 净均值% | NAV% | 最大回撤% |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XG1 | XG1_legacy | 5 | 4024 | 296 | 2.2200 | 113.52 | -45.80 |
| XG1 | XG1_legacy | 10 | 4024 | 441 | 2.7260 | 146.87 | -36.96 |
| XG1 | XG1_legacy | 50 | 4024 | 944 | 6.4122 | 204.55 | -23.72 |
| XG2 | XG2_legacy | 5 | 1863 | 297 | 2.5271 | 195.08 | -42.78 |
| XG2 | XG2_legacy | 10 | 1863 | 446 | 3.9402 | 309.90 | -36.58 |
| XG2 | XG2_legacy | 50 | 1863 | 871 | 6.5743 | 176.17 | -22.47 |
| XG4 | XG4_legacy | 5 | 610 | 128 | 5.3539 | 183.06 | -31.20 |
| XG4 | XG4_legacy | 10 | 610 | 158 | 7.6194 | 177.82 | -21.06 |
| XG4 | XG4_legacy | 50 | 610 | 281 | 14.6132 | 109.94 | -15.66 |
| XG1 | XG1_main | 5 | 2255 | 246 | 2.8843 | 190.64 | -36.11 |
| XG1 | XG1_main | 10 | 2255 | 359 | 4.1052 | 249.59 | -29.14 |
| XG1 | XG1_main | 50 | 2255 | 792 | 7.3138 | 197.97 | -16.12 |
| XG2 | XG2_main | 5 | 1153 | 236 | 2.9035 | 137.26 | -51.76 |
| XG2 | XG2_main | 10 | 1153 | 356 | 4.4795 | 236.53 | -30.88 |
| XG2 | XG2_main | 50 | 1153 | 686 | 8.1866 | 180.80 | -14.32 |
| XG4 | XG4_main | 5 | 138 | 65 | 3.5847 | 35.49 | -26.71 |
| XG4 | XG4_main | 10 | 138 | 80 | 6.6728 | 54.59 | -13.49 |
| XG4 | XG4_main | 50 | 138 | 117 | 13.7197 | 34.28 | -4.79 |

### 6.2 强/弱市 T-1 基准、跨状态结转与守恒

| 变体 | regime | 信号 | NAV% | T-1基准净% | T-1基准毛% | 基准持仓日 | 超额pp | 强市归因% | 弱市归因% | 跨状态结转% | 归因残差 | 基准规则 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | all | 4024 | 113.52 | 12.11 | 12.50 |  | 101.42 | 116.95 | -3.42 | 0.00 | -0.000000 | full_window_csi300 |
| XG1_legacy | strong | 828 | 170.15 | 4.74 | 21.78 | 1470 | 165.40 | 74.98 | 0.00 | 95.16 | 0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |
| XG1_legacy | weak | 3196 | 21.17 | -20.83 | -7.62 | 1197 | 42.00 | 0.00 | -26.55 | 47.72 | 0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |
| XG2_legacy | all | 1863 | 195.08 | 12.11 | 12.50 |  | 182.97 | 99.98 | 95.10 | 0.00 | 0.000000 | full_window_csi300 |
| XG2_legacy | strong | 372 | 14.59 | 4.74 | 21.78 | 1470 | 9.85 | 0.30 | 0.00 | 14.29 | 0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |
| XG2_legacy | weak | 1491 | 229.88 | -20.83 | -7.62 | 1197 | 250.71 | 0.00 | 112.12 | 117.77 | 0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |
| XG4_legacy | all | 610 | 183.06 | 12.11 | 12.50 |  | 170.95 | 23.33 | 159.73 | 0.00 | 0.000000 | full_window_csi300 |
| XG4_legacy | strong | 158 | 21.43 | 4.74 | 21.78 | 1470 | 16.69 | -14.91 | 0.00 | 36.34 | 0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |
| XG4_legacy | weak | 452 | 172.29 | -20.83 | -7.62 | 1197 | 193.11 | 0.00 | 109.28 | 63.01 | -0.000000 | causal_t_minus_1_regime_close_else_cash_switch_cost |


### 6.3 XG4 纯价量对照与退市敏感性（全期、基线成本、regime=all）

| 变体 | 信号 | 完成 | 净均值% | NAV% | 退市完成 | 退市净均值% | 退市信号差 | 退市净均值差pp | 退市NAV差pp |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_price_only_all | 5939 | 366 | -2.3834 | -94.84 | 117 | -9.6892 | 446 | -5.4697 | -406.94 |
| XG1_price_only_active | 5493 | 317 | 3.0863 | 312.10 | 0 | — |  | — | — |
| XG2_price_only_all | 2512 | 348 | 0.7714 | -5.31 | 60 | -4.4005 | 187 | -2.2237 | -302.96 |
| XG2_price_only_active | 2325 | 322 | 2.9951 | 297.65 | 0 | — |  | — | — |
| XG4_price_only_all | 1282 | 247 | -0.1392 | -40.14 | 89 | -3.8938 | 194 | -2.2210 | -89.75 |
| XG4_price_only_active | 1088 | 168 | 2.0818 | 49.61 | 0 | — |  | — | — |

### 6.4 缺失分层与乐观上界/保守下界

覆盖缺口（真实只读库 `coverage.json`）：
- 历史逐日ST覆盖率 `0.0`（状态=`unknown`）；历史官方两融 `0.0`；历史自由流通 `0.0`；f239/f264 双正覆盖 `0.939716`（5565/5922）。
- 退市股 341 只：gbbq正股本覆盖 `0.01173`（4），f242覆盖 `0.0`（0），f239_f264双正 `0.0`；share_capital 异常键数 `0`。

分层（全期基线 regime=all；三层的信号计数之和严格等于总信号）：

| 变体 | 完整层信号 | 完成 | 净均值% | 缺失层信号 | 完成 | 净均值% | 纯价量层信号 | 完成 | 净均值% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG1_legacy | 4007 | 292 | 2.3780 | 17 | 4 | -9.3179 | 0 | 0 | — |
| XG1_price_only_all | 0 | 0 | — | 0 | 0 | — | 5939 | 366 | -2.3834 |
| XG4_legacy | 605 | 125 | 5.1524 | 5 | 3 | 13.7482 | 0 | 0 | — |
| XG4_price_only_all | 0 | 0 | — | 0 | 0 | — | 1282 | 247 | -0.1392 |


乐观上界（10%主板/历史ST未知按非ST限价，较少拒买/顺延）与保守下界（历史ST未知按5%下界，更多涨停拒买/跌停顺延）同信号对照：

| 边界 | 变体 | 信号 | 成交 | 完成 | 净均值% | NAV% | 基准% | 超额pp | 缺失层信号 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| optimistic_upper | XG1_legacy | 4024 | 297 | 296 | 2.2200 | 113.52 | 12.11 | 101.42 | 17 |
| optimistic_upper | XG2_legacy | 1863 | 298 | 297 | 2.5271 | 195.08 | 12.11 | 182.97 | 4 |
| optimistic_upper | XG4_legacy | 610 | 128 | 128 | 5.3539 | 183.06 | 12.11 | 170.95 | 5 |
| optimistic_upper | XG1_main | 2255 | 246 | 246 | 2.8843 | 190.64 | 12.11 | 178.53 | 0 |
| optimistic_upper | XG2_main | 1153 | 236 | 236 | 2.9035 | 137.26 | 12.11 | 125.16 | 0 |
| optimistic_upper | XG4_main | 138 | 65 | 65 | 3.5847 | 35.49 | 12.11 | 23.39 | 0 |
| conservative_lower | XG1_legacy | 4024 | 291 | 290 | 2.1877 | 107.77 | 12.11 | 95.66 | 17 |
| conservative_lower | XG2_legacy | 1863 | 296 | 295 | 2.2642 | 143.00 | 12.11 | 130.89 | 4 |
| conservative_lower | XG4_legacy | 610 | 127 | 127 | 5.4792 | 188.10 | 12.11 | 175.99 | 5 |
| conservative_lower | XG1_main | 2255 | 240 | 240 | 2.5594 | 145.10 | 12.11 | 132.99 | 0 |
| conservative_lower | XG2_main | 1153 | 232 | 232 | 2.8478 | 120.37 | 12.11 | 108.26 | 0 |
| conservative_lower | XG4_main | 138 | 63 | 63 | 3.5082 | 33.47 | 12.11 | 21.36 | 0 |

### 6.5 XG3 固定样本与 insufficient_sample

| 止盈 | 成本 | 信号 | 完成 | 净均值% | NAV% | 基准% | 超额pp | insufficient_sample | CI低 | CI高 | 统计口径 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | gross | 50 | 50 | -0.2897 | -0.29 | -1.49 | 1.20 | True |  |  | insufficient_sample |
| 0 | low | 50 | 50 | -0.4810 | -0.48 | -1.68 | 1.20 | True |  |  | insufficient_sample |
| 0 | baseline | 50 | 50 | -0.6401 | -0.64 | -1.84 | 1.20 | True |  |  | insufficient_sample |
| 0 | high | 50 | 50 | -0.8981 | -0.90 | -2.10 | 1.20 | True |  |  | insufficient_sample |
| 0 | high30 | 50 | 50 | -1.0961 | -1.10 | -2.29 | 1.20 | True |  |  | insufficient_sample |
| 0 | stamp_flat_0_10 | 50 | 50 | -0.6898 | -0.69 | -1.89 | 1.20 | True |  |  | insufficient_sample |
| 0 | stamp_flat_0_05 | 50 | 50 | -0.6401 | -0.64 | -1.84 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | gross | 50 | 50 | -0.2897 | -0.29 | -1.49 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | low | 50 | 50 | -0.4810 | -0.48 | -1.68 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | baseline | 50 | 50 | -0.6401 | -0.64 | -1.84 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | high | 50 | 50 | -0.8981 | -0.90 | -2.10 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | high30 | 50 | 50 | -1.0961 | -1.10 | -2.29 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | stamp_flat_0_10 | 50 | 50 | -0.6898 | -0.69 | -1.89 | 1.20 | True |  |  | insufficient_sample |
| 10.0 | stamp_flat_0_05 | 50 | 50 | -0.6401 | -0.64 | -1.84 | 1.20 | True |  |  | insufficient_sample |


XG3 仅 20261218 一期真实 50 只固定名单；全部行标记 `insufficient_sample` 且不输出置信区间/p值；逐笔费用分项见 `trade_cost_breakdown_xg3.csv`（50 笔，按初始资金100,000元/50槽生成，金额为人民币元；含买卖佣金/过户费/印花税/滑点/对账残差，不含个股代码）。

### 6.6 XG4 子触发诊断（成交额分位、次日跳空/涨停拒买，聚合无代码）

| 变体 | 区间 | 信号 | 成交额中位亿 | 250日分位中位 | 次日跳空中位% | 高开占比 | 涨停拒买数 | 停牌数 | 归属净均值% | 低样本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| XG4_S_HALVE | full_2016_2026 | 174 | 3.2351 | 0.692 | -0.5408 | 0.362069 | 0 | 0 | 1.0121 | False |
| XG4_S_HALVE | 2024_2026 | 125 | 3.9808 | 0.68 | -0.7293 | 0.368 | 0 | 0 | 8.8924 | True |
| XG4_S_DROP2 | full_2016_2026 | 188 | 1.8127 | 0.624 | -1.9366 | 0.058511 | 1 | 0 | 13.4751 | False |
| XG4_S_DROP2 | 2024_2026 | 168 | 1.7067 | 0.612 | -2.0461 | 0.017857 | 0 | 0 | 22.0986 | True |
| XG4_S_GAPUP | full_2016_2026 | 287 | 3.2756 | 0.66 | -0.9745 | 0.275261 | 1 | 0 | 12.4965 | False |
| XG4_S_GAPUP | 2024_2026 | 254 | 3.6646 | 0.662 | -1.0664 | 0.244094 | 1 | 0 | 21.4429 | False |

### 6.7 统计不确定性与盲样本标注

- 收益/NAV 使用 Politis–Romano 平稳块自助法（日频连续 NAV，1000 次，均值块长5，种子20261227）；非连续信号日 batch 使用信号日 IID 自助法；所有不足样本行在 R5 中标记 `insufficient_sample` 并清空置信区间字段（保留描述性数值）。
- 2016–2020、2021–2023、2024–2026 及全部历史窗口均为 `viewed_non_blind`（R1–R4 已查看）；仅 20261225 之后预注册留出为未查看。所有尝试（含失败/废弃/未采用）登记在 `experiment_registry.json`，未做参数网格搜索或择优取参。

## 七、单只读 CLI、真实运行与完整性

- 命令：`C:\Users\Hayas\AppData\Roaming\uv\python\cpython-3.12.12-windows-x86_64-none\python.exe -B D:\Projects\tdx-screener-indicator-system\candidate-2026-12-27-v2.5.0-r4\src\research_cli.py --db D:\Projects\stockdata\a_share_prices.db --asof 20261225 --config D:\Projects\tdx-screener-indicator-system\candidate-2026-12-27-v2.5.0-r4\acceptance_r5\config_r5.json --out D:\Projects\tdx-screener-indicator-system\candidate-2026-12-27-v2.5.0-r4\acceptance_r5\runs\real_20261225 --freeze-manifest D:\Projects\tdx-screener-indicator-system\candidate-2026-12-27-v2.5.0-r4\acceptance_r5\freeze_manifest_r5.json`
- 退出码 `0`，耗时 `318.6` 秒；`run_meta.json`：扫描 `131.88`s、评估 `161.75`s、RSS `848.07`MB/峰值 `948.15`MB。
- 行数：主汇总 `2919`、容量 `18`、上下界层 `36`、走步明细 `48`、走步折 `8`、分层 `1001`、XG3 `14`、XG4诊断 `18`、信号记录 `46948`、保留个股数据 `3931`。
- 产物清单见 `runs/real_20261225/manifest_sha256.json`（21 个文件），日志 `runs/real_20261225.stdout.log` 末尾 `EXIT_CODE=0`。
- 只读保护：`data.connect_ro` 使用 SQLite URI `mode=ro` + `PRAGMA query_only=ON` 并校验标志；真实运行前后主库/侧文件字节、mtime、SHA-256 完全一致；T-ERR 合成测试验证写操作被拒、损坏库/非法窗口/冻结哈希不匹配分别返回退出码 3/2/4 且不创建输出目录。

## 八、测试矩阵与合成反例结果

- 回归与新增：22 套 / 161 项（R3 既有 21 套 145 项 + R5 新增 1 套 16 项），失败 0、跳过 0、耗时 44.92s；逐套唯一日志在 `test_logs_r5/`。
| 组 | 套件 | rc | 例数 | 跳过 | 失败/错误 | 日志 |
| --- | --- | --- | --- | --- | --- | --- |
| r3_regression | scripts::test_tdx_engine | 0 | 14 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_tdx_engine.log |
| r3_regression | scripts::test_backtest_external_entries | 0 | 3 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_backtest_external_entries.log |
| r3_regression | scripts::test_backtest_v22 | 0 | 3 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_backtest_v22.log |
| r3_regression | scripts::test_backtest_v23 | 0 | 6 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_backtest_v23.log |
| r3_regression | scripts::test_backtest_watch_pool | 0 | 4 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_backtest_watch_pool.log |
| r3_regression | scripts::test_backtest_q4_limit_streaks | 0 | 1 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_backtest_q4_limit_streaks.log |
| r3_regression | research\weekly::test_factors | 0 | 4 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly__test_factors.log |
| r3_regression | research\weekly::test_risk | 0 | 4 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly__test_risk.log |
| r3_regression | research\weekly::test_r1_factors_pit | 0 | 2 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly__test_r1_factors_pit.log |
| r3_regression | research\weekly\screen::test_weekly_pool | 0 | 14 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly_screen__test_weekly_pool.log |
| r3_regression | research\weekly\screen::test_r1_fixes | 0 | 3 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly_screen__test_r1_fixes.log |
| r3_regression | research\weekly\screen\mainboard::test_strategy | 0 | 28 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly_screen_mainboard__test_strategy.log |
| r3_regression | research\weekly\screen\mainboard::test_backtest_truthfulness | 0 | 7 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly_screen_mainboard__test_backtest_truthfulness.log |
| r3_regression | research\weekly\screen\mainboard::test_r1_fixes | 0 | 5 | 0 | 0 | acceptance_r5/test_logs_r5/research_weekly_screen_mainboard__test_r1_fixes.log |
| r3_regression | scripts::test_r1_tdx_engine | 0 | 5 | 0 | 0 | acceptance_r5/test_logs_r5/scripts__test_r1_tdx_engine.log |
| r3_regression | research\r1::test_r1_portfolio | 0 | 13 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r1_portfolio.log |
| r3_regression | research\r1::test_r1_causal_truncation | 0 | 4 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r1_causal_truncation.log |
| r3_regression | research\r1::test_r1_indicators | 0 | 1 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r1_indicators.log |
| r3_regression | research\r1::test_r1_cli | 0 | 2 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r1_cli.log |
| r3_regression | research\r1::test_r3_fixes | 0 | 20 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r3_fixes.log |
| r3_regression | research\r1::test_r3_cli | 0 | 2 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r3_cli.log |
| r5_new | research\r1::test_r5_fixes | 0 | 16 | 0 | 0 | acceptance_r5/test_logs_r5/research_r1__test_r5_fixes.log |


合成反例预期矩阵（实际结果）：

| 编号/测试 | 结果 | 关键实测值 |
| --- | --- | --- |
| T-REG | 通过 | 21套145项 + R5 16项全通过，0跳过 |
| T-P1-1 | 通过 | {'t1_strong_gross_pct': 15.5, 'same_day_lookahead_wrong_pct': -1.0, 'pnl_attr_residual_pct': 0.0} |
| T-P1-2 | 通过 | {'same_open_decisions': True, 'nav_up_pct': 110.0, 'nav_down_pct': 90.0} |
| T-P1-3 | 通过 | {'narrowed_windows': {'last_500d': {'returncode': 0, 'out_exists': True, 'summary_exists': True}, 'last_1000d': {'returncode': 0, 'out_exists': True, 'summary_exists': True}, 'tiny_custom': {'returncode': 0, 'out_exists': True, 'summary_exists': True}}, 'invalid_window': {'returncode': 2, 'error_code': 'CONFIG_INVALID_WINDOW', 'out_created': False}} |
| T-P2-1 | 通过 | {'date': 20250101, 'status': 'unknown', 'float_a_shares': None} |
| T-P2-2 | 通过 | {'shares': 99.399605, 'trade_amount': 994.99005, 'commission': 5.0, 'transfer': 0.00995, 'stamp': 0.0, 'fee_yuan': 5.00995} |
| T-P2-3 | 通过 | True |
| T-P2-4 | 通过 | v2.5.0-R5 |
| T-CUT | 通过 | 合成单元通过；真实匿名子集817信号/14080NAV行/817交易零差异 |
| T-RULE | 通过 | {'sh_pre': 0.05, 'sh_post': 0.1, 'sz_pre': 0.05, 'sz_post': 0.1, 'stamp_pre': 'STAMP_20080919_SELLER_1PERMIL', 'stamp_post': 'STAMP_20230828_HALF'} |
| T-CLI | 通过 | 退出码0；DB前后SHA一致=True；侧文件[] |
| T-ERR | 通过 | {'invalid_window': {'returncode': 2, 'error_code': 'CONFIG_INVALID_WINDOW', 'out_created': False}, 'corrupt_db': {'returncode': 3, 'error_code': 'DB_READONLY_OPEN_FAILED', 'out_created': False}, 'freeze_mismatch': {'returncode': 4, 'error_code': 'FROZEN_HASH_MISMATCH', 'out_created': False}, 'query_only_write_blocked': True} |


补充：R4 中断时基线重跑为 21 套 145 项，其中 `test_r3_fixes.test_fix6_bench_cost_ir_and_maxdd_and_regime_alignment` 仍断言旧同日前视公式而失败（R4 半成品）；R5 修正为 T-1 语义并补全断言后 145/145 通过，另新增 16 项 R5 回归（共 161 项）。

## 九、验收门禁 G1–G7 与 T6/G6

| 门禁 | 状态 | 依据 |
| --- | --- | --- |
| G1 基线与冻结 | PASS | R4 盘点72文件；R3 140项+源码树零漂移；AGENTS v1.1摘要追加台账；10公式逐字节一致；路径卫生 |
| G2 历史污染与PIT | PASS | T-RULE/T-P2-1/T-P2-3通过；无当前ST过滤；历史ST/缺失版本unknown并分层；异常键登记 |
| G3 时序与防前视 | PASS | T-P1-1/T-P1-2通过；T-CUT 合成+真实子集零差异；阶段状态机隔离 |
| G4 成交与费用口径 | PASS | 原始未复权价撮合/公司行动/最小佣金分离/费用对账残差0/NAV守恒/XG4对照对称；强/弱市成本与跨状态结转守恒 |
| G5 回归与窗口 | PASS | 21套145项+R5 16项全通过；四类收窄窗口rc=0无KeyError；走步切分与边界净化；T-ERR非零退出码 |
| G6 统计与T6/G6 | HOLD | 历史逐日ST/两融/自由流通/退市股本户数缺口未闭环；XG3仅1期；历史窗口均已查看非盲；T6业务参数与通达信客户端编译未验收 |
| G7 只读CLI与交付证据 | PASS | 真实只读CLI退出码0；DB及侧文件前后SHA/mtime/size一致；规则/治理中英文对齐；证据链闭环（最终校验以 final_verification_r5.json 为准） |


T6（业务门槛/通达信客户端编译）与 G6 维持 **HOLD**；未放宽门槛、未编造缺口数据、未以历史绩效荐股。

## 十、风险、限制与未验证边界

- 历史逐日ST状态、历史官方两融、自由流通股本(FINANCE(46))、退市股历史股本/户数覆盖严重不足，历史结果不可外推；已显式分层并披露乐观上界/保守下界。
- 2026-07-06前主板风险警示5%与10%边界按规则表上下界处理，未声称单日精确ST状态；创业板2020-08-24前、深主板2020-03-13前规则全文未单独核验，`unknown` 标记。
- XG3 仅 1 期真实固定名单，`insufficient_sample`，禁止多期代理重放或统计外推。
- 真实库于 2026-12-28 16:05 更新（行情至 2026-12-28），R5 仍按任务书 `asof=20261225`；旧 R3 DB 哈希 `8f33...` 与现库不同，非污染。
- 通达信真实客户端未验收；全部生产公式 `.txt` 未改但“客户端编译：未验收”；不宣称实盘或客户端通过。
- 佣金率为研究情景假设（可配置最小5元保底），滑点/冲击/排队为情景假设；公司行动按 m_factor/c_amount 因果乘法复权口径，特殊重整调整未建模；送转/分红按除权日持股调整，现金红利不再投资，权利配股现金不足时放弃配股（保守）。
- 成本明细与逐笔对账覆盖XG3固定样本（100,000元/50槽，真实元口径）及合成测试；全量真实运行仅保留归一化汇总费用分量与残差，未导出逐笔真实明细以保护不泄露个股。
- 研究口径允许小数股（未强制100股整手），涨跌停按前收盘/除权参考价分四舍五入到分；同日多信号按(信号日, priority, 代码)固定排序，未使用盘中/收盘信息反向挑选；这些简化按研究假设披露，不代表生产交易规则。
- 未执行本地 Git 提交/推送：G6/T6 维持 HOLD，独立审查尚未完成，且工作区含既有未跟踪历史资料；按任务书要求保留现场等待主管与独立审查，不强推、不混入无关改动。
- 独立审查尚未执行；本报告不构成 GO/发布结论。

## 十一、交付物索引

- 报告与治理：本文件、`tdx-screener-indicator-system-v2.5.0-R5-Research-Report-EN.md`、`tdx-screener-indicator-system-v2.5.0-R5-治理清单.md`、`tdx-screener-indicator-system-v2.5.0-R5-验收命令与退出码.md`、`deliverables_manifest_r5.json`、`final_verification_r5.json`
- 基线与冻结：`r4_initial_inventory_r5.json`、`preflight_r5.json`、`module_change_manifest_r5.json`、`manifest_freeze_r5.json`、`freeze_manifest_r5.json`、`config_r5.json`、`AGENTS_hash_ledger_r5.json`、`db_precheck_r5.json`、`db_postcheck_r5.json`
- 校验与证据：`source_verification_r5.json`、`counterexamples_r5.json`、`truncation_check_r5.json`、`postcheck_r5.json`、`test_logs_r5/test_summary_r5.json` 及22份唯一日志、`runs/synthetic_20261231*`、`runs/real_20261225*`、`public_sources/`
- 代码：`src/research/r1/{rules,portfolio,metrics,signals,runner,config,data,strategy_matrix,test_r5_fixes}.py`、`src/research/weekly/pit.py`、`src/research_cli.py`（R5改动/新增清单见 `module_change_manifest_r5.json`；R4 未改冻结文件另见 `freeze_manifest_r5.json`）
