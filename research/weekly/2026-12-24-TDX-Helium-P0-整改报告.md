# TDX Helium Medium P0 时点、复权与公式引擎整改报告（2026-12-24）

基准 main `1f46ab5`。本轮按任务书完成 P0 三项必修改与 P1 第 4、5 项；未新建分支或 worktree，未新增 GitHub Actions，未调用 Microsoft Office，未进行实盘交易，未修改用户自选名单、日常任务、行情库或既有归档结果。阶段停在验收，等待独立 Helium Medium 全量审查。

## 一、基线与环境

- 开工前 `git status --short`：tracked 文件干净；未跟踪文件为 `AGENTS.md`、前一轮任务书与本轮任务书，均保留原样、不纳入提交。
- 环境：Python 3.12.12（`C:/Users/Hayas/AppData/Roaming/uv/python/cpython-3.12.12-windows-x86_64-none/python.exe`），NumPy 2.4.6，pandas 3.0.3，SQLite 3.50.4；仓库无 pytest，全部测试用 unittest。
- 实际库：`D:/Projects/stockdata/a_share_prices.db`，3,426,099,200 字节，mtime 2026-12-24 16:05:39，SHA256 `56f4f7b0fdd02b15bdd0ef9f45b9a1a14646f8969a68c3fd758da5cd5ac9dbdb`。全部真实数据访问均使用只读 URI；运行前后 mtime 与大小一致（见第四节）。
- 官方函数语义依据：本机通达信 `C:/new_tdx/TCalc.dll` 内嵌函数帮助（GB18030 文本）逐项核对，未凭猜测修改指标。

## 二、P0 修复

### P0.1 `research/weekly/factors.py` 复权技术指标与输入口径

原第 61 行 `m5,m10,m20,m60=[roll(c,t) for t in [5,10,20,60]]` 用未复权 `c` 覆盖了第 52 行已按前复权 `C` 计算的四个均线，导致 `tech`、`st`、`pb`、`duck`、`prefer`、`score` 与 `gate` 中的价格变化/上影线条件混用原始价与前复权指标。修复后：

- 删除覆盖赋值，`m5/m10/m20/m60` 全程保留前复权序列 `M(t)=roll(C,t)`（新第 57 行）。
- `dev` 改为 `C/m20-1`（新第 66 行），`tech` 使用 `C` 与 `dev`（新第 73 行），`gate` 的 3% 涨幅与 4% 上影线使用 `C/H`（新第 67 行），`pb` 使用 `L/C`（新第 78 行），`duck` 使用 `C`（新第 79 行），`stall/fade` 输出同步改为 `C/H`（新第 82 行）。
- 原始价格仅保留用于真实价格 `price=c/100`、真实流通市值 `mv`、涨跌停参考价 `prev`（含除权调整）与成交/限价检查 `good`、`sell`、`r5/r20` 中的前复权开盘收益口径不变。
- 除权事件查询补 `order by date, seq`（新第 29 行），同日多条按稳定 `seq` 顺序逐次调整 `prev`。
- 财报可见性由原 `avail_date` 单一字段改为 `known = max(avail_date, f314公告日)`（新第 43-49 行），`f314` 为 0、空值或 991231 哨兵时回退 `avail_date`；按 `known` 与 `report_date` 稳定排序后 `searchsorted(...,'left')`，保持原先“公告日早于信号日”的语义。
- ST 限价：主查询读取 `stocks.name`（新第 113 行）；`calc(sym, board, name)` 对名称含 `ST` 或 `退` 的主板（及 2020-08-24 前创业板）使用 5% 涨跌停，STAR 与注册制创业板维持 20%，其余 10%（新第 83-86 行）。

合成回归 `research/weekly/test_factors.py`（4 项，全部通过）：

- 除权断层等价：`sh600001` 除权日前原始价翻倍并在除权日 `m_factor=2.0`，`sh600002` 无事件；两者前复权序列只差常数倍。信号期窗口跨越除权日时，`st/pb/duck/tech/score/rsi/dev/bavg/dist/r/vr/bot/gp/prefer/lift/turn/entry/price/mv` 全部等价（`rtol=1e-9`）。同一合成库在修复前代码上 `st/pb/tech/score` 各错 4 行，证明测试能复现原缺陷。
- 同日 seq：`sh600006` 按 seq 顺序插入两条同日事件，`sh600007` 逆序插入但 `seq` 相同；修复后两者特征完全一致。修复前按插入顺序读取时结果不同。
- ST 限价：同一行情下 `ST测试` 在 +5% 开盘日 `entry` 全为 0，`普通测试` 在可交易信号日 `entry` 正常生成；修复前 ST 也按 10% 被当作可买（12 笔误入）。
- 公告日：合成的第二期财报 `avail_date=dates[265]`、`f314=dates[275]`，在 `dates[269]/dates[274]` 仍只看到旧报告 `gd=50000`，`dates[279]` 起看到新报告 `gd=80000`；修复前在 `dates[269]/[274]` 已提前读到 `80000`。

真实库差异（旧版 `1f46ab5` 代码与新版同库、同输入、只读运行；旧结果 SHA256 `f33efdf795141e8df15dbd98e26d2c205c040bb040347e5300688938270ec506`，新结果 `4cace9fda3688c3fc127fd6995a1ebc6f89bd0d97cf24f175e9009cc4633cc6f`）：

| 指标 | 旧 | 新 | 差异行 | 原因 |
|---|---:|---:|---:|---|
| 特征总行数 | 313,828 | 313,827 | 1 | 仅旧有 20190628 `sz002263`：`f314=190628` 当日公告的 20190331 报告不再提前可见，可见户数由 94,970 变为 107,666，超过 10 万户门槛，`base` 不再成立 |
| symbols | 2,800 | 2,800 | 0 | 同一股票池 |
| score / tech | 313,828 行 | 313,827 行 | 5,679 / 4,209 | 前复权均线、回踩、老鸭头与原始价混用修复 |
| st / pb / duck | — | — | 1,522 / 724 / 1,090 | 同上 |
| prefer / gate | — | — | 515 / 71 | 同上及 `f314` 可见性 |
| entry | — | — | 213 | 全部来自 93 只当前 ST 名称股票，5% 涨跌停限价生效 |
| gd | — | — | 203 | `f314` 公告日过滤（含上表 1 行整行差异） |
| dev / dist / rsi / bavg / r / vr / price / mv | — | — | 0 | 这些字段原本或修复后口径一致 |

差异明细见 `research/weekly/2026-12-24-Helium-P0-对照/factors_real_compare.csv` 与 `factors_real_changed_examples.csv`。没有修改任何评分或策略参数，没有利用结果调参。

### P0.2 `research/weekly/screen/mainboard/backtest_truthfulness.py` 非交易退出净值

原 `nav_series()` 第 159-160 行在 `d > exit_max` 时用 `nav[d - 1]` 取上一净值，`d` 为 `YYYYMMDD` 整数，跨周末、节假日或月底时 `d-1` 不在交易日历中，导致 `base` 回退到批次开始前净值、丢失整批盈亏。修复（新第 138-195 行）：

- 仅遍历交易日历 `window`；维护 `last_nav`（最后有效交易日净值）与 `cur`（当前活跃批次及 `exit_max`）。
- 当退出日 `exit_max` 落在非交易日期，下一交易日进入 `d > exit_max` 分支时使用 `base = last_nav` 释放批次，随后可在同一交易日按新 `base` 启用下一批次；不再用日历整数减一。
- 正常交易日退出时 `d == exit_max` 以当批盯市净值结转 `base = last_nav`；空持仓区间净值保持 `base`，不回退；`days` 为空的批次跳过；窗口结束仍未退出的批次按收盘盯市不虚增。
- 同时修复报告 001 指出的同文件 P1：`load_quotes` 增加第 8 项 `low_qfq`（前 7 项顺序保持不变，`outcome` 继续取前 7 项），`lows` 改为前复权最低价/入场开盘（新第 446 行）；`xg3_signal_vs_execution` 的止盈、未买入、停牌数量与最高个股说明改为从基线结果动态统计（新第 451-476 行）。

合成回归 `research/weekly/screen/mainboard/test_backtest_truthfulness.py`（5 项，全部通过）：

- 跨月末周末退出：`20260226/27/28(周六)/20260302`，净值 `[1.0, 1.1, 1.1]`，不丢批次收益且不回退；修复前会变为 `1.0`。
- 国庆节假日样本：`20260930 → 20261009`，退出日 `20261010(周六)`，净值 `[1.0, 1.02, 1.02]`。
- 非交易日退出后紧接下一批次：2/27 批次锁定 1.10，3/2 以 `1.10 × 204/200 = 1.122` 接续，3/3 到期 `1.10 × 1.05 = 1.155`。
- 正常交易日退出与空持仓：空持仓全 1.0；正常批次 `[1.0, 1.05, 1.10]`。
- 窗口末仍未退出：按收盘盯市不出现负值或伪造退出。

### P0.3 `scripts/tdx_engine.py` CONST / TFILTER / SUMBARS

依据本机通达信内嵌帮助原文：

- `CONST(A):取A最后的值为常数`，`CONST(INDEXC)表示取指数现价`；在因果回测中等于把最后值广播到全历史。
- `TFILTER(买入条件,卖出条件,N):过滤掉买入(卖出)信号发出后,下一个反向信号发出前的所有买入(卖出)信号. N=1表示仅对买入信号过滤; N=2表示仅对卖出信号过滤; N=0表示对买入和卖出信号都过滤,返回1,2表示买入或卖出条件成立; 同一K线上只能有一个信号.`
- `SUMBARS(X,A):将X向前累加直到大于等于A,返回这个区间的周期数,若所有的数据都累加后还不能达到A,则返回此时前面的总周期数.`

修复：

- 从函数表移除 `CONST`、`TFILTER`、`SUMBARS` 三个伪实现（原第 619、631、632 行），不再返回广播最后值、硬编码过滤 5、恒定 10.0。
- `eval_formula_and_get_signal` 增加 `_has_const_call`（新第 678 行，忽略字符串字面量）；非绘图语句出现 `CONST(...)` 一律返回 `(None, "含未来函数:CONST")`（新第 741 行）；纯绘图语句中的 CONST 仍按原逻辑跳过。`CONST`、`TFILTER`、`SUMBARS` 均不再存在于函数表。
- 未实现的 `TFILTER`、`SUMBARS` 由解析器抛出 `Unsupported func`，`eval_formula_and_get_signal` 捕获后返回 `(None, "不支持函数:TFILTER")` 或 `(None, "不支持函数:SUMBARS")`（新第 769 行），由 `main` 计入跳过原因，不返回伪值。
- 函数表上方注明官方语义与拒绝原因（新第 683-692 行）。

合成回归 `scripts/test_tdx_engine.py`（7 项，全部通过）：非绘图 `A:=CONST(C); XG:C<A;` 与 `XG:C<CONST(C);` 均被拒为 `含未来函数:CONST`；`DRAWTEXT_FIX(CONST(C),...)` 装饰行跳过，`XG:C>0;` 正常返回 OK；`TFILTER`、`SUMBARS` 分别返回 `不支持函数:...`；三项函数名均不在函数表中。

## 三、P1 修复与核验

### 1. 公式引擎语义（脚本真实行）

| 项目 | 官方帮助原文 | 修复位置与行为 | 手算/合成测试 |
|---|---|---|---|
| `HHV`/`LLV` N=0 | `HHV(X,N),求N周期内X最高值,N=0则从第一个有效值开始.`；`LLV(LOW,0)表示求历史最低价` | 原 `fn_hhv`/`fn_llv` 第 96/121 行 `_to_int(n,1,250)` 把 0 钳为 1，并用 `-1e30`、`<= -1e29` 哨兵。新 `_window_n`（第 96 行）区分 0，`fn_hhv`（第 106 行）N=0 用 `np.maximum.accumulate`，N>0 用 `-inf` 哨兵并在结束按有限性转 NaN | `[1,3,2,4]` → HHV(0)=`[1,3,3,4]`、LLV(0)=`[1,1,1,1]`；前导 NaN、全 NaN、`-1e30`/`1e30` 极值均保持；N=2 结果不变 |
| `STD` 与 `STDP` | `STD(X,N) 返回估算标准差,N支持变量`；`STDP(X,N) 返回总体标准差,N支持变量` | 原第 572 行 `STDP` 与 `STD` 同用样本标准差。新 `fn_std(x,n,ddof=1)`（第 137 行），`STD` 传 `ddof=1`（第 598 行），`STDP` 传 `ddof=0`（第 599 行） | `[2,4,4,4,5,5,7,9]`：STDP=2.0，STD=sqrt(32/7)≈2.13809 |
| `WMA` 参数 | `WMA(X,N):X的N日加权移动平均.算法:Yn=(1*X1+2*X2+...+n*Xn)/(1+2+...+n)` | 原第 192 行未走 `_to_int`，NaN/inf 抛异常且无上限。新第 204 行改用 `_to_int(n,1,250)`（非法值回退 1，上限 250） | `[1,2,3,4]`、N=3 → 第 3/4 根 `14/6`、`20/6`；NaN→原序列；10000→按 250 截断返回 NaN；数组 N 取中位数 |
| `ROUND2` 数组位数 | `ROUND2(X,N),返回X四舍五入到N位小数的数值` | 原第 604 行 `int(d)` 对数组报错。新 `fn_round2`（第 218 行）支持标量/0 维/数组 D，位数裁剪 0 至 10，NaN 位数按 2 | 标量 2 位与 `np.full(shape,2.0)` 结果一致；逐元素位数 `[0,1,2,3]` 与逐行 `np.round` 一致 |
| 信号连续值采样 | 报告指 `v_fin[:50000]` 只覆盖前约 10 个交易日 | 新第 786-789 行改为全量有限值检查 `np.all((v_fin == 0) \| (v_fin == 1))` | `(600,100)` 阵列前 500 行 0、后 100 行公式输出 2.5：不再被当作离散买点；真 0/1 信号 `XG:C>0.5;` 仍返回 OK（10,000 个信号） |

说明：`ROUND2` 沿用原 `np.round` 标量行为；在恰好 .5 的二进制边界上与帮助文字的“四舍五入”可能相差 1 个最小单位，本轮未更改既有标量舍入口径，列为待确认项。`STDP/STD` 的“N支持变量”当前仍以中位数标量化，未改为逐 bar 窗口，列为剩余 P1。

### 2. 同日除权 seq、ST 限价、公告日可见性核验

- `research/weekly/factors.py`：`adjust_events` 查询 `order by date, seq`（第 29 行）；ST 5% 限价按 `stocks.name` 当前名称分支（第 83-86 行）；财报按 `max(avail_date, f314)` 可见（第 43-49 行）。
- `research/weekly/screen/mainboard/strategy.py`：`limit_runs` 原 `sorted(events)` 会按 `m_factor/c_amount` 重排同日事件，改为按日期稳定排序 `sorted(events or [], key=lambda item: item[0])`（第 62 行），保留调用方由 `ORDER BY date,seq` 给出的同日顺序；新增 `test_limit_runs_same_day_event_order` 验证顺序不同结果不同。
- `research/weekly/screen/weekly_pool.py`：`adjust_events` 查询补 `order by symbol,date,seq`（第 141 行）；`test_continuous_same_day_events_follow_given_order` 验证同日两事件按给定顺序依次计算，`(12-0.5)/1.2` 与逆序结果不同且与手算一致。
- 现有本地库字段核验：`financials` 共 294,750 行，`report_date>=20161231` 中 `f314=991231` 为 0 行（全部 42 行均为 19991231 报告，已被既有日期过滤排除）；`f314<=0` 全库 97 行、2016 年后 73 行；`(symbol, report_date)` 重复 0；主板 `f242>0` 且 `f314>avail_date` 共 3,405 行；`20260930` 主板 `f314>avail_date` 仅 1 行且 `f242=0`。`research/weekly/pool.py` 与 `risk_filter.py` 对 991231 的解析在当前库中不会命中（哨兵行报告期 1999 年，被 `>=20161231/20160101` 过滤；即使保留也因 `known=20991231` 被日期条件排除），本轮未改动；重复财报在库内为 0。
- 未确认独立记录：`stocks` 只有当前名称，无历史逐日 ST 状态；`share_capital.date` 混合报告期末与事件日；`f314` 是原始公告日还是更正日无法仅凭库表确认。因此历史 ST 5% 限价与公告日过滤均为基于现有字段的保守近似，不宣称历史逐日无误。

### 3. v23 路径修复与回归

- 原因：提交 `b28472c` 将旧 `formulas/`、`index_timing/` 重组为 `01_个股与ETF指标/`、`02_指数指标/`、`03_选股策略/`，`scripts/test_backtest_v23.py:16` 仍用 `parents[1] / "formulas"` 通配 `01_*.txt`，导致 `StopIteration`。修复为明确路径 `01_个股与ETF指标/01_个股穿越牛熊主图.txt`（第 16 行），保留全部 6 个测试，未删改断言。
- 修复后 `test_backtest_v23` 6/6 通过。

## 四、测试、真实样本与数据污染证据

### 1. 最终测试命令与退出码（Python 3.12.12）

| 模块（工作目录） | 时间 | 退出码 | 结果 |
|---|---|---:|---|
| `test_tdx_engine`（scripts） | 21:51:33 | 0 | 7 项通过（新增） |
| `test_backtest_external_entries`（scripts） | 21:51:33 至 21:51:34 | 0 | 3 项通过 |
| `test_backtest_v22`（scripts） | 21:51:34 至 21:51:35 | 0 | 3 项通过 |
| `test_backtest_v23`（scripts） | 21:51:35 至 21:51:36 | 0 | 6 项通过（修复前 1 项路径报错） |
| `test_backtest_watch_pool`（scripts） | 21:51:36 | 0 | 4 项通过 |
| `test_strategy`（research/weekly/screen/mainboard） | 21:51:37 | 0 | 20 项通过（新增同日 seq 1 项） |
| `test_backtest_truthfulness`（mainboard） | 21:51:37 至 21:51:38 | 0 | 5 项通过（新增） |
| `test_weekly_pool`（research/weekly/screen） | 21:51:38 | 0 | 9 项通过（新增同日 seq 1 项） |
| `test_factors`（research/weekly） | 21:51:38 至 21:51:40 | 0 | 4 项通过（新增） |
| `test_risk`（research/weekly） | 21:51:41 | 0 | 2 项通过 |

合计 63 项通过，0 失败。

### 2. 旧固定样本回放

- 回放脚本：`backtest_truthfulness.py --db D:/Projects/stockdata/a_share_prices.db --xg3-root <归档20261218目录> --legacy-archive 03_逐笔状态与交易.csv.gz --asof 20261224 --out <新目录>`；执行成功，退出码 0。
- 与基准 `research/weekly/2026-12-24-对照数据/` 逐文件比较：`asof_truncation.csv`、`daily_nav.csv`、`per_batch.csv`、`risk_metrics.csv`、`sensitivity.csv`、`status_distribution.csv`、`trades_legacy.csv`、`trades_xg3.csv`、`simulation-20261224.csv` 共 9 个文件字节一致；`summary_tables.md` 与 `xg3_signal_vs_execution.csv` 仅 `xg3_signal_vs_execution` 的 note 文本由硬编码改为动态说明，`metric/value` 全部一致。比较表与 replay 文件见 `research/weekly/2026-12-24-Helium-P0-对照/`。
- `simulate.py --asof 20261218` 输出与归档 `sim.csv` 字节一致；`--asof 20261224` 输出与基准 `simulation-20261224.csv` 字节一致。数值结果没有因本轮修改变化。
- 真实 factors 回放：旧版 21:48:01 至 21:49:15，退出码 0，313,828 行，SHA256 `f33efdf7...`；新版 21:46:38 至 21:47:53，退出码 0，313,827 行，SHA256 `4cace9fd...`；差异及原因见 P0.1 表。

### 3. 输入与结果 hash、无数据污染

- 行情库：`56f4f7b0fdd02b15bdd0ef9f45b9a1a14646f8969a68c3fd758da5cd5ac9dbdb`（3,426,099,200 字节，mtime 2026-12-24 16:05:39）；factors 新旧两次真实运行前后 mtime 与大小完全一致，脚本以 `mode=ro` 打开，未写库。
- 公式文件 `01_个股与ETF指标/01_个股穿越牛熊主图.txt`：`aba059d1ded75a7ef2ab0fcb00fb8ef8ad8f430935065c3dbfa1901b9402d797`。
- 修改后源文件：`factors.py` `8973fdd400f39a99a3301bf16919aaab6d33695c910759457fdb37afd3fa3166`；`tdx_engine.py` `85e490a7398a19501df897d7aa10640e331c6ff6cb7e66f9e1da7acffe2e2b80`；`backtest_truthfulness.py` `246e8dd9d7a14590a37cc674429c1d425aac1708210ea439305b4f2c029f181f`。
- 其他输入：上一轮 XG3 归档 TXT `f54406d8...`、SEL `e8d09c88...`、两融快照 `ebc001b9...`、旧版 51 周归档 `04ae46e2...` 未变。
- 基准 11 个对照文件的新旧 SHA256 见 `fixed_sample_replay_compare.csv`。
- 仅改动本轮任务范围内文件；`AGENTS.md`、两份任务书、既有 `research/weekly/2026-12-24-对照数据/` 与归档均未修改。

## 五、未测项与遗留

- `TFILTER`、`SUMBARS` 按安全显式拒测处理，未实现向量化官方语义；使用它们的公式从原静默伪值改为被跳过，外部 239 篇公式库不在本机（`D:/BaiduSyncdisk/...` 不存在），无法统计具体被跳过的篇数，未宣称公式排行榜重放。
- 非绘图 `CONST` 一律拒测；仅用于 DRAWTEXT/DRAWICON/STICKLINE 等装饰行且不进入信号的 CONST 仍被跳过。
- `ROUND2` 标量舍入仍为 `np.round`；`STD/STDP` 的 N 变量未逐 bar 化；`HHVBARS` 等函数的 N=0 语义未在本轮扩展。
- `research/weekly/pool.py`、`risk_filter.py` 的 991231 与重复财报问题在当前库未触发，未修改；`weekly_pool.py` 非 legacy 分支 `dist_ma20` 未复权/复权混用与 `continuous` 同日多事件合并等报告项不在本轮任务清单内，保留待下阶段评估。
- Helium 报告 001/002/003 中其余 P0/P1（如 `backtest_q4_limit_streaks` 负索引、`backtest_11year` NaN 胜率与幸存者、`backtest_v21` 停牌窗口、各脚本空集合等）不在本轮任务书范围，未改动。
- 历史 ST 状态、`f314` 更正公告语义、`share_capital` 披露时点无法由当前表独立确认；本轮按现有字段保守处理并记录。
- 阶段交付等待独立 Helium Medium 全量审查；下一阶段由主管另行派发。
