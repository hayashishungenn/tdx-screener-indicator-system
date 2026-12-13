# 周末观察池与股东户数下降筛选

每周最后一个交易日收盘并更新财报后运行。默认按总分降序选取最多50只，分数相同时优先选距250日最高价回撤较大的股票，再按代码排序。筛选条件不足50只时保留实际数量。所有版本都是待观察名单。

## 运行

使用 Python 3.12、NumPy 与 pandas。示例中的 market.db 为使用者准备的 SQLite 行情库，脚本以只读方式打开。文件名自行指定，已有结果文件受保护，另选新文件名即可再次运行。

```powershell
uv run --no-project --python 3.12 --with numpy --with pandas python weekly_pool.py --db market.db --mode weekly --out weekly.csv
uv run --no-project --python 3.12 --with numpy --with pandas python weekly_pool.py --db market.db --mode oversold --out oversold.csv
```

默认截止日为最新行情日。可加 --asof YYYYMMDD 指定有行情的交易日。--limit 控制数量上限，--cap 为流通市值上限（亿元），--holders 为户数上限。股票状态与名称取库内当前值，前复权行情和财报可能在日后修订，历史复核需使用当时留存的数据库。

## 四种筛选方式

共同范围为沪深在市主板、简称不含 ST 或退、至少260根日线、股东户数为正、20日平均成交额至少5000万元。

- weekly 为统一 BYPF 周池，流通市值≤300亿元，户数≤12万，股价≥3元。保留 PREFER 优选标记，按 RANKKEY 取前50。距250日最高价回撤至少25%，20日涨幅不超过20%，RSI14不超过75。排除成交额达到20日均额1.5倍但涨幅低于3%的股票，以及20日内至少两次最高价比收盘价高4%以上的股票。技术40分、底部30分、户数30分、形态10分。取最近300个市场交易日，前复权计算均线，前复权计算回撤、涨幅及RSI。按可用日不晚于截止日取最近正户数报告，允许跨季，只有一期时给12分。
- oversold、twice、strict 独立研究组沿用150亿元和10万户。oversold 要求连续两个报告季度的户数环比下降，且 RSI14≤35 或收盘低于20日均线至少8%。保留放量滞涨和反复冲高回落标签。降幅30分、连降10分、RSI低位25分、负乖离15分、收阳上穿5日线10分、放量收阳上涨10分。成交量达到5日均量即视为放量。
- twice 在 oversold 基础上要求连续三份相邻季度报告满足最新户数小于上一季、上一季小于再上一季。
- strict 在 oversold 基础上排除 weekly 的两类量价风险。

后三种使用2016年起正成交量日线，原始价格按除权事件衔接。最近正户数报告的可用日和有效公告日都必须早于截止日。名单只用于研究，评分表达条件匹配程度，未涵盖财务恶化和交易可行性。

## 输入表

日期为 YYYYMMDD 整数，证券以 symbol 关联，各证券日线按日期唯一。

|表|所需字段|
|---|---|
|stocks|symbol, code, name, board（SH_MAIN、SZ_MAIN）, active_status（active）|
|trading_calendar|date, is_trading|
|daily_prices|symbol, date, open_raw, high_raw, low_raw, close_raw, open_qfq, high_qfq, low_qfq, close_qfq（价格为分）, amount_yuan, volume_shares|
|share_capital|symbol, date, float_a_shares, total_shares（股）|
|financials|symbol, report_date, avail_date, f242（户）, f314（公告日 YYMMDD）|
|adjust_events|symbol, date, m_factor, c_amount（每股现金，元，后三种模式使用）|

## 通达信

先导入仓库 01_个股与ETF指标/04_个股观察池评分_BYPF.txt，命名 BYPF，再导入周池选股.txt。旧名称 ZC50 仅用于兼容，周池评分.txt 直接引用 BYPF。将户减超卖评分.txt 导入为 HJCM，再导入户减超卖选股、连降选股、严格选股。日线下运行，按对应评分降序取前50。专业财务需完整。通达信同一图表按统一复权方式计算，FINONE 的历史可见性和报告期连续性需核对，排序可能与 Python 略有差异。公式尚未在客户端编译。
