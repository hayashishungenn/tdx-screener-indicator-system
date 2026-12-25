# Tongdaxin screener and indicator library

[简体中文](README.md) | English

A local A-share research repository for Tongdaxin formulas, historical backtesting and a weekly main-board watchlist. Four stock/ETF indicators, two index indicators, four conditional screeners and Python utilities. Research outputs only: no brokerage connection or trade execution.

## Current research

- [Weekly research](research/weekly/README.md) · [Main-board watchlist, daily/weekly charts and three-day paper simulation](research/weekly/screen/mainboard/README.md) · [Legacy pool](research/weekly/screen/README.md)
- Current screening excludes ST names; free-float capitalization ≤ RMB 30 billion, shareholders ≤ 100,000, non-margin-eligible names prioritized. Follow detailed module rules; stop when data is missing.
- The 2026-12-24 change corrected adjustment factors, NAV exits and engine semantics. Archived returns are not a post-fix rerun or a promise of returns. Historical tests must account for point-in-time lists/financial data, suspensions, price limits and costs; using current listing status can introduce bias.

## Quick start

Import [stock/ETF indicators](01_个股与ETF指标/), [index indicators](02_指数指标/) and [screeners](03_选股策略/) via Tongdaxin Ctrl+F formula manager; create BYPF first. The [main-board module](research/weekly/screen/mainboard/README.md) documents Python 3.12+, NumPy, input schema and commands. Keep actual market data and outputs outside the repository.

## Historical research archive

Historical records below are retained for reproducibility, not fresh acceptance or current performance. The [Chinese archive](README.md#历史研究档案) retains full original tables, metrics and provenance.

A Tongdaxin (TDX) formula library and research repository: 4 stock/ETF indicators, 2 index indicators and 4 stock screeners (10 formulas total, all free of future functions).

The backtest covers 2015-12-04 to 2026-12-04 (11 years) on a local adjusted daily database including delisted stocks and historical ST names, which the archived report treated as addressing survivorship bias; the current retrospective workflow needs separate verification. Signals fire at the close and fill at the next open, with 0.20% round-trip cost and slippage.

Highlights (20-day holding, next-open entry):

- `XG1` deep-pit heavy punch: 4,991 samples, +16.75% 20-day mean, 86.5% win rate.
- `XG2` deep-pit swing bottom: 7,462 samples, +10.58% 20-day mean, 71.9% win rate.
- `XG4` sharp-drop reversal: 57,605 samples, +5.52% 20-day mean, 54.7% win rate.

Import the `.txt` formulas through TDX `Ctrl+F` -> Technical Indicators / Conditional Stock Screening. Reports under `reports/` document the methodology and the 11-year results.

For research only; not investment advice.

Historical five-slot portfolio figures (not rerun after fixes): XG1 resonance-day +153.7% (drawdown -22.6%); unrestricted XG1 -8.2%, XG2 -58.8%, combined -78.5%, XG4 -99.9%. [Archived backtest](reports/29_v24_jiuyan_11year_retest_20261206.md) · [Historical optimized variants](reports/31_screener_opt_dual_model_verification_20261206.md). Actual returns are not guaranteed.
