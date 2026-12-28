# 周末观察池与股东户数下降筛选

> **状态：v2.5.0-R6 / Research Only / HOLD**。本目录为旧周池研究对照；`weekly` 与 `oversold/strict/twice` 已统一使用原始价 + `adjust_events` 因果乘法复权（按分四舍五入参考价）并统一 RSI14 初始化；历史回算仍受当前上市状态、非时点 ST/两融/自由流通数据限制，退市股历史基本面覆盖近乎 0%，公式**通达信客户端编译：未验收**，不得作为当前实盘信号。

当前主板策略见 [mainboard](mainboard/README.md)。下文为旧版周池研究说明。

每周最后一个交易日收盘并更新财报后运行，周内不重筛。weekly 每次只处理一个板块，固定选出50只，先取满足全部条件的股票，不足时先放宽距250日最高价回撤，仍不足再放宽两项量价风控。其余三种模式仍按分数、回撤、代码排序，未达到上限时只列实际数量。所有版本都是待观察名单。

[固定50只历史复测](融合周池复测.md) · [分组统计](对比.csv)

## 运行

使用 Python 3.12、NumPy 与 pandas。示例中的 market.db 为使用者准备的 SQLite 行情库，脚本以只读方式打开。文件名自行指定，已有结果文件受保护，另选新文件名即可再次运行。

```powershell
uv run --no-project --python 3.12 --with numpy --with pandas python weekly_pool.py --db market.db --mode weekly --board main --margin margin.csv --out weekly-main.csv
uv run --no-project --python 3.12 --with numpy --with pandas python weekly_pool.py --db market.db --mode weekly --board chinext --out weekly-chinext.csv
uv run --no-project --python 3.12 --with numpy --with pandas python weekly_pool.py --db market.db --mode oversold --out oversold.csv
```

默认截止日为最新行情日。周池模式要求该日为已确认的本周最后一个交易日；周中或数据库不能确认后续休市时，程序拒绝导出。节假日提前收周，可通过 `--calendar calendar.csv` 补交官方日历，字段 `date,is_trading`，明确标出后续工作日是否开市。只应在当日收盘、数据库更新完整后运行，本程序不负责判断盘中数据是否已收盘。可加 --asof YYYYMMDD 指定有行情的交易日。weekly 固定50只，其余模式用 --limit 控制数量上限，--cap 为流通市值上限（亿元），--holders 为户数上限。股票状态与名称取库内当前值，历史复核需使用当时留存的数据库。技术指标统一使用原始价 + `adjust_events` 因果乘法复权价，原始价只用于 `>=3元` 与流通市值门槛；`load_prices` 显式过滤 `volume_shares > 0`，RSI14 在 weekly 与 oversold 中采用同一初始化。已知休市日 `20181231` 会在日历加载时告警并剔除。财报可见性统一为 `known = max(avail_date, 公告日 f314)`：非 legacy 模式先按 `known < asof` 过滤再取最近三期，legacy 模式保持 `known <= asof`；`f314<=0`、`>=991231` 或空按未知处理，1990–1999 年六位日号按 19YY 解析。

## 两融名单及排序

主板 weekly 必须提供 --margin，且须覆盖主板。创业板没有覆盖创业板的两融快照时不要传入主板快照；留空时创业板两融状态为未知，不按两融分优先级。使用完整的沪深两融快照 CSV（UTF-8），包含 date、symbol（例如 sh600000）或 date、code（例如 600000）。日期支持 YYYYMMDD 和 YYYY-MM-DD，可带时分秒。程序选取不晚于信号日的最近一份快照，记录 margin_date。没有符合日期的快照时报错。名单未命中按非两融近似处理，若用融资交易明细代理资格名单、名单存在遗漏或沿用旧快照，会有误判。

按 tier 从小到大取满50只。0 为严格入围，1 为仅年高回撤不足25%，2 为出现放量滞涨或反复冲高回落且不限制回撤。其余门槛始终保留。每组依次按非两融优先、流通市值由低到高、总分由高到低、距年高回撤由深到浅、代码升序排列。排序使用未按亿元取整的 float_yuan。输出的 rank 为最终序号，margin 为是否在两融名单，supplement 为是否经任一档补位。三组总数仍不足50只则报告错误，避免输出不完整名单。prefer 仅在严格组保留 BYPF 优选标签，补位股一律为 False，rankkey 只保留为旧评分参考。

## 四种筛选方式

默认范围为沪深在市主板，weekly 可显式切换至在市创业板、分别运行；均要求简称不含 ST 或退、至少260根日线、股东户数为正、20日平均成交额至少5000万元。

- weekly 为统一 BYPF 周池，流通市值≤300亿元，户数≤12万，股价≥3元。保留 PREFER 优选标记。严格组距250日最高价回撤至少25%，补位组不设回撤下限，20日涨幅不超过20%，RSI14不超过75。严格组和第一补位组排除成交额达到20日均额1.5倍但涨幅低于3%的股票，以及20日内至少两次最高价比收盘价高4%以上的股票。技术40分、底部30分、户数30分、形态10分。取最近300个市场交易日，技术指标统一用因果乘法复权价计算；原始价只用于3元门槛与流通市值。按可用日不晚于截止日取最近正户数报告，允许跨季，只有一期时给12分；周池模式同时要求公告日 f314（若有效）不晚于截止日，公告日缺失或为 991231 哨兵时只按 avail_date 判断。
- oversold、twice、strict 独立研究组沿用150亿元和10万户。oversold 要求连续两个报告季度的户数环比下降，且 RSI14≤35 或收盘低于20日均线至少8%。保留放量滞涨和反复冲高回落标签。降幅30分、连降10分、RSI低位25分、负乖离15分、收阳上穿5日线10分、放量收阳上涨10分。成交量达到5日均量即视为放量。
- twice 在 oversold 基础上要求连续三份相邻季度报告满足最新户数小于上一季、上一季小于再上一季。
- strict 在 oversold 基础上排除 weekly 的两类量价风险。

后三种使用2016年起正成交量日线，原始价格按除权事件衔接。最近正户数报告的可用日和有效公告日都必须早于截止日。名单只用于研究，评分表达条件匹配程度，未涵盖财务恶化和交易可行性。

## 输入表

日期为 YYYYMMDD 整数，证券以 symbol 关联，各证券日线按日期唯一。

|表|所需字段|
|---|---|
|stocks|symbol, code, name, board（SH_MAIN、SZ_MAIN、CHINEXT）, active_status（active）|
|trading_calendar|date, is_trading|
|daily_prices|symbol, date, open_raw, high_raw, low_raw, close_raw, open_qfq, high_qfq, low_qfq, close_qfq（价格为分）, amount_yuan, volume_shares|
|share_capital|symbol, date, float_a_shares, total_shares（股）|
|financials|symbol, report_date, avail_date, f242（户）, f314（公告日 YYMMDD）|
|adjust_events|symbol, date, m_factor, c_amount（每股现金，元，后三种模式使用）|

## 观察标记

先按原规则固定入池与排名，再添加以下栏位，不增删股票、不改变序号：

- `daily_macd_cross_5d`、`daily_kdj_cross_5d`：最近五个市场交易日内各自是否上穿；`daily_double_cross_5d` 要求两项都发生且截至收盘仍在多头，不要求同日。
- `weekly_strengthening`：已收盘的周线 K>D 且 DIF−DEA 差值比上一根周线扩大；另附日期、K、D、MACD 差值和变化。少于 35 根有效周线时周线标记留空，不以补值冒充已核验。日线与周线均用 MACD(12,26,9) 和 KDJ(9,3,3)，由本地行情计算，不保证与客户端初始化数值完全一致。
- 这些字段不是入池条件或交易指令。固定 ETF 清单仍独立。导出只支持观察，不会自动下单或改变已有名单。

本地单元测试：`python -m unittest discover -s research/weekly/screen -p test_weekly_pool.py`（从仓库根目录运行）。

## 通达信

先导入仓库 01_个股与ETF指标/04_个股观察池评分_BYPF.txt，命名 BYPF，再导入唯一主源 [03_选股策略/03_观察池选股.txt](../../../03_选股策略/03_观察池选股.txt)。原 `research/weekly/screen/周池选股.txt` 与其逐字节重复，已退役为单一主源引用，不再单独维护副本（候选合并时删除旧副本；未获明确授权前保留历史文件）。旧名称 ZC50 仅用于兼容，周池评分.txt 直接引用 BYPF。将户减超卖评分.txt 导入为 HJCM，再导入户减超卖选股、连降选股、严格选股。通达信日线公式采用 FINANCE(52) 与市值排序。精确市值并列时以 Python 的 weekly 输出为准。专业财务需完整。通达信同一图表按统一复权方式计算，FINONE 的历史可见性和报告期连续性需核对，排序可能与 Python 略有差异。公式尚未在客户端编译。
