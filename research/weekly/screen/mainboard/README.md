# XG3 主板周观察池

> **状态：v2.5.0-R6 / Research Only / HOLD**。本模块已改为“原始价 + `adjust_events` 因果乘法复权”，但当前库仍缺历史逐日 ST 状态、历史官方两融资格快照与历史自由流通股本，退市股历史基本面覆盖近乎 0%（隐性幸存者偏差警示）；历史 `--asof` 回算只能作为研究对照，固定样本结果不得外推为可交易表现；生产公式**通达信客户端编译：未验收**。当前宿主库审计基线提交 `310a61b`（历史 `v24`）。

每周五北京时间 18:00 核验当周最后交易日的收盘数据。入库延迟时等到 18:30，整周休市或数据仍缺失则跳过。主板最终名单从全体沪深主板独立复选，旧版 weekly_pool.py 仅保留作研究对照。调度、收盘完整性核验、官方两融快照采集由调用方负责。仓库命令只读取本地数据，生成研究文件，无交易接口。

## 运行

Python 3.12+、NumPy。生成图集另需 PyMuPDF、Typst 命令行和微软雅黑字体。缠论引擎使用 [chanlun-skill V6.7 的 chan_core.py](https://github.com/cjohnchen/chanlun-skill/blob/96c2238b0315099b53a42219c0bce5dad36d1c09/scripts/chan_core.py)，按上游许可自行准备。只传入可信的本地 Python 文件。下例在本目录执行，日期替换为实际收盘日。

~~~powershell
python strategy.py --db market.db --asof 20261218 --margin margin.csv --core chan_core.py --out output --pdf
python simulate.py --db market.db --root output --asof 20261218 --out simulation-20261218.csv
python backtest_truthfulness.py --db market.db --xg3-root output --legacy-archive 03_逐笔状态与交易.csv.gz --asof 20261224 --out report
python -m unittest discover -s . -p test_strategy.py
~~~

- SQLite 输入采用同项目周池数据结构。stocks 需含 symbol、code、name、board、active_status。daily_prices 需含 symbol、date、原始 open/high/low/close_raw（价格均为分）与 volume_shares、amount_yuan；库内 `*_qfq` 列不再用于本模块技术指标与收益计算。另需 trading_calendar 的 date 与 is_trading、share_capital 的 symbol/date/float_a_shares、financials 的 symbol/avail_date/report_date/f242/f314（财报公告日 YYMMDD）、adjust_events 的 symbol/date/m_factor/c_amount（除权除息参考价）。`stocks.active_status` 与 `name` 是当前值，历史 `--asof` 回算存在幸存者与当前 ST 口径偏差；历史复核须使用当时生成的名单。`trading_calendar` 中已知休市日 `20181231` 会被显式告警并剔除，不再当作交易日。
- 股东户数按统一 PIT 口径：`f314` 经 `YYMMDD` 解析（`<=0`、`>=991231` 或空为未知，`900000–991230` 映射 1990–1999 年），`known = max(avail_date, 公告日)`，取 `known` 不晚于截止日的最新正报告。除权参考价按 `(前收 - c_amount * 100) / m_factor` 逐事件四舍五入到分，连续除权按 `date, seq` 顺序逐次计算；复权序列为因果乘法，截断后不受未来除权事件影响。
- margin.csv 采用 date,symbol 两列，日期为八位数字，代码形如 sh600000、sz000001。必须先核验当日两市完整融资买入标的资格与生效调整。程序检查日期和双市场覆盖，完整性依赖上游。缺数据时停止，禁止用交易明细代替官方资格。
- output 下按截止日期新建目录。目录已存在时退出，避免覆盖。输出按排名排列的 CSV、六位代码 TXT 与 SEL。加 --pdf 且满 50 只时另生成横版图集，封面后每股依次日K、周K，校验 101 页、151 个书签、日期、顺序与文字边界。图集失败保留名单。预览和中间文件在 build 下。请把真实数据和结果放在仓库外。

## 复选规则

1. 在市沪深主板，排除 ST 和退市标记。信号日有成交，至少 260 根有效日K，原始收盘价至少 3 元，流通市值大于 0 且不超过 300 亿元。按截止日可用的最新报告取正股东户数，最多 10 万户。最近 180 根有效日K窗口内，连续两次收盘等于最高价且达到四舍五入后的主板 10% 涨停价即排除；除权日按参考价比较（原 9.5% 近似口径已弃用）。
2. 日线最多 500 根，周线最多 300 根，分别计算。A 类要求两个周期均非下跌趋势，且各自为上涨趋势或价格在活动中枢上方。两周期都要有主选向上推动浪，结束日距截止日最多 24 个月。收盘 ZigZag 采用三倍 ATR 比例，阈值 4% 至 12%，推动浪与 ABC 规则见 waves.py。历史推动浪并不保证后续上涨。
3. B 类要求 MA5、10、20、60 极差相对最低均线最多 8%。近 20 日收盘落在当日 MA20 上下 3% 内至少 10 次，高于及低于或等于 MA20 各至少 3 次，严格穿越至少两次。MA20 不低于五日前。日周均非下跌趋势且周价在中枢内或上方，无推动浪要求。
4. A、B 取并集，非两融优先，再按流通市值、代码升序取前 50 只，不足报告缺口。近 5 日均量与此前 20 日均量之比、日线中枢位置、近 20 日确认三卖仅作观察。

## 三日纸面模拟

simulate.py 读取输出根目录下截至指定交易日的历期名单，按信号日重算。请另存每期模拟 CSV，已有文件拒绝覆盖。历史复盘应使用当时生成的名单，当前在市状态会引入幸存者偏差。

信号次日开盘等权买入，买入日计第 1 日。买入日无行情（停牌）或开盘达到主板 10% 涨停价时留现金。涨停价与跌停价按前交易参考价乘 1.1 或 0.9 后四舍五入到分；除权除息日的前交易参考价由 `adjust_events` 换算，缺少参考价时买入按未成交、退出按无法确认跌停而顺延。基准在第 3 日收盘退出，不设固定止盈止损。对照组从第 2 日起触及 10% 即止盈，跳空按开盘，否则按阈值。到期停牌或收最低且达到跌停价时顺延至可退出收盘。收益与止盈触发使用“原始价 + `adjust_events` 因果乘法复权价”，原始价与 `ref_raw` 仅用于涨跌停判定；滑点只作用于买卖成交价，不抬高止盈触发阈值；非正入场价显式拒绝。R6 起滑点成交价钳制在当日法定涨跌停内（买入不高于涨停价、卖出不低于跌停价）；一字跌停封死（high=low=close 且 close<=跌停价）或缺少参考价时禁止止盈成交并按跌停顺延；止盈成交基价限制在当日 [low, high] 区间内。每笔默认扣 0.10 个百分点；可用 `--cost`、`--slippage-bps` 调整成本与单边滑点，`--legacy-limits` 复现旧版 9.5%/9.05% 近似阈值；可选 `--st-symbols` 为历史已知 ST 标的启用 5% 限价对照（默认主板非 ST 10% 不变）。日K模拟未处理委托排队、盘中开板与除权日以外的公司行动。

两个方案独立占用资金，整批退出后下一交易日方可复用。included=0 表示未纳入资金模拟，逐股观察仍保留；已平仓的 included=0 批次仍给出 batch_net_pct 作为逐股观察汇总，汇总资金曲线时只应取 included=1。net_pct 为单笔净收益百分数，batch_net_pct 为整批等权净收益百分数（未成交按 0 计入全池等权），同一信号和方案只计一次。待开盘或待退出批次不填批次收益。报告脚本 `backtest_truthfulness.py` 只读数据库与固定名单，输出成本、滑点、阈值、截断不变性与旧版固定名单前后半段对照，不重新选股或覆盖既有文件。
