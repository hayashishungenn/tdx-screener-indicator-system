# research/backtest — v2.5.0-R6 研究回测包

> **状态：v2.5.0-R6 / Research Only / HOLD**。仅研究修正，不构成个股推荐、实盘信号或收益承诺。生产公式**通达信客户端编译：未验收**。G6/T6（历史逐日 ST、历史官方两融、自由流通股本、退市股历史基本面、业务参数与客户端编译）维持 `HOLD`。

## 模块

| 模块 | 职责 |
| --- | --- |
| `config.py` | 默认配置、冻结公式 SHA-256、路径根目录、窗口/成本/资金情景 |
| `rules.py` | 历史涨跌停/印花税/过户费/除权参考价规则表与公开来源索引 |
| `data.py` | SQLite 只读连接（`?mode=ro` + `PRAGMA query_only=ON`）、PIT 财务/股本数组、因果乘法复权、跳过原因统计 |
| `signals.py` | 四策略预登记变体与纯价量 `_PriceOnlyView`、退市过滤漏斗阶段掩码 |
| `portfolio.py` | 三阶段日内隔离撮合、法定涨跌停钳制、一字跌停止盈拦截、配股独立处理、退市结算日与回收率、100 股整手与最低佣金 |
| `metrics.py` | PPW(2009) 自动块长、平稳/分段 Bootstrap、CAGR/Sharpe CI、T-1 开盘对齐基准、DSR 与 Holm-Bonferroni |
| `walkforward.py` | 单一无冗余 Purged Walk-Forward（2018–2026）与 2016–2026 逐年表现 |
| `diagnostics.py` | XG3 固定样本（真实 `adjust_events`）、XG4 子触发、退市漏斗、回收率/资金情景、多重检验、实验登记 |
| `indicators.py` | 六指标矩阵与因果前缀核验（真实指数 27 目标 + I01/I04 PIT 代理核心） |
| `strategy_matrix.py` | 四策略公式冻结/令牌/纯价量 TDX vs Python 等价 + 含除权事件面板 + 原始价/前复权 CLOSE>=3 差异 |
| `runner.py` | 扫描与主评估编排 |

顶层 CLI 为仓库根目录 `research_cli.py`；固定样本位于 `fixtures/xg3_20261218/`，公开规则摘要位于 `fixtures/public_sources/`。10 份根目录生产 `.txt` 公式逐字节冻结，CLI 启动时校验 SHA-256。

## 运行与测试

```powershell
python -B research_cli.py --db <readonly.db> --asof 20261228 --config <config.json> --out <new-output-dir>
python -B -m unittest -v test_r6_fixes   # 在 research/backtest 目录执行
```

退出码：`0` 正常；`2` 配置无效；`3` 只读库失败/变更；`4` 冻结哈希不匹配；`5` 前缀截断不一致（外部）；`6` 回归断言失败；`1` 其他显式失败。输出目录非空时拒绝覆盖，聚合输出不含个股代码或原始行情明细。

## 关键 R6 口径

- 滑点成交价钳制在法定涨跌停内；买卖现金与费用对账残差 `< 1e-10`。
- 一字跌停封死或 `ref_raw<=0` 时禁止止盈并按跌停顺延；止盈基价位于当日 `[low, high]`。
- 配股因现金不足跳过只跳过该事件，不再阻断同日或后续分红送转。
- 退市强平 `exit_date` 为组合实际结算日 `d`，另记 `last_trade_date` 与 `exit_price_date`；`delisting_recovery_rate` 支持 `1.0 / 0.5 / 0.0` 敏感性。
- `lot_size=100` 买入向下取整为整手、不足 1 手记 `insufficient_cash_min_lot`、零股一次性全卖；真实资金情景 `100,000 / 500,000 / 2,000,000` 元配合 `min_commission_yuan=5.0`，与 `initial_capital=1.0` 归一化对照并列。
- 走步检验覆盖 2018–2026 并输出 `train_rows_rolling` 与真实 `train_rows_expanding`；`annual_performance.csv` 输出 2016–2026 逐年。
- Bootstrap 默认块长 `max(PPW stationary, holding_days)`，另列 L=5/L=20；输出 CAGR/Sharpe/日均收益 95% CI 并说明长窗口复利 CI 指数放大。
- 条件状态持仓日统计改用完整窗口（含现金日）年化 Sharpe 与连续持仓段 IID 重采样；`multiple_testing_summary.csv` 对 25 个预登记变体给出 DSR 与 Holm-Bonferroni；`delisted_filter_funnel.csv` 给出退市股/在市股逐层过滤保留率，退市保留率 `<10%` 自动打标 `implicit_survivorship_warning`。

## 边界与数据缺口

- 真实库无历史逐日 ST/简称变更表、无历史逐日官方两融资格、无历史自由流通股本；`historical_st_status=unknown`，涨跌停按乐观上界/保守下界分层。
- 341 只退市股中仅极少数（1.17%）有正向 `gbbq` 流通股本，0% 有 `f242`/`f239`/`f264`；启用基本面过滤的 `XG1/XG2/XG4_legacy`、`*_main` 与 `*_price_only_all` 必须并列阅读，避免把 `~0%` 幸存者差误读为无偏。
- XG3 仅 20261218 一期真实固定名单，`insufficient_sample`，禁止外推；全部历史窗口均已查看，非盲样本；20261228 之后为预注册未来留出。
