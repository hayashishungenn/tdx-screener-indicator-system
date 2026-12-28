# Tongdaxin screener and indicator library

[简体中文](README.md) | English

A local A-share research repository for Tongdaxin formulas, historical backtesting and a weekly main-board watchlist. Four stock/ETF indicators, two index indicators, four conditional screeners and Python utilities. Research outputs only: no brokerage connection or trade execution.

> **Current status: v2.5.0-R6 / Research Only / HOLD** (baseline `310a61b`, historical `v24`). As of 2026-12-28 the research backtest lives in the main package `research/backtest/` with the read-only top-level CLI `research_cli.py`, covering R6 fixes: slippage clamped to legal price limits, sealed limit-down take-profit blocking, independent rights-skip handling, delisting settlement date and recovery-rate sensitivity, 100-share lots with a 5-yuan minimum commission, 2018–2026 purged walk-forward and 2016–2026 annual segments, PPW automatic block length with DSR/Holm multiple-testing diagnostics, delisted-stock filter attrition funnel, T-1 open-aligned regime benchmark, and XG3 `adjust_events` limit-run checks. The real database still lacks historical daily ST status, historical official margin snapshots and historical free-float shares; among 341 delisted stocks only a handful have positive share-capital/holder records (near-zero historical fundamental coverage), so the **implicit survivorship warning must be read next to the price-only comparison**; production formulas **Tongdaxin client compile: not verified**. Historical return tables must not be treated as tradable performance, stock recommendations or live signals.

## Current research backtest package (v2.5.0-R6)

- Formal package: `research/backtest/{config,rules,data,signals,portfolio,metrics,walkforward,diagnostics,indicators,strategy_matrix,runner}.py`; read-only CLI: `research_cli.py`. The database is opened with URI `?mode=ro` and `PRAGMA query_only=ON`; existing non-empty output directories are refused. Exit codes: `0` ok, `2` config invalid, `3` read-only DB failure, `4` frozen hash mismatch, `5` prefix-truncation mismatch (external), `6` regression assertion failed, `1` other explicit failure.
- Frozen inputs: the 10 production `.txt` formulas at the repository root remain byte-frozen and are SHA-256 checked at CLI start (`Tongdaxin client compile: not verified`); the fixed XG3 sample is in `research/backtest/fixtures/xg3_20261218/` and public rule summaries in `research/backtest/fixtures/public_sources/`. No legacy candidate directory, read-only formula copy or old acceptance input path is used.
- Tests: all `test_*.py` suites under `research/backtest/`, `research/weekly/`, `research/weekly/screen/`, `research/weekly/screen/mainboard/` and `scripts/` run locally with `python -B`. Acceptance evidence: `docs/2026-12-28-v2.5.0-R6-acceptance/`.
- HOLD boundaries: T6/G6 (historical daily ST, official historical margin, free-float shares, delisted historical fundamentals, business parameters and Tongdaxin desktop client compilation) remain `HOLD`; research only, no stock recommendations or live trading.

## Current research

- [Weekly research](research/weekly/README.md) · [Main-board watchlist, daily/weekly charts and three-day paper simulation](research/weekly/screen/mainboard/README.md) · [Legacy pool](research/weekly/screen/README.md)
- Current screening excludes ST names; free-float capitalization ≤ RMB 30 billion, shareholders ≤ 100,000, non-margin-eligible names prioritized. Follow detailed module rules; stop when data is missing.
- **Scope boundaries**: current XG3 main-board screening uses Shanghai/Shenzhen main board non-ST, capitalization ≤ RMB 30bn, shareholders ≤ 100,000. Legacy formula `XG1`/`XG2`/`XG4` keep the non-BSE, RMB 1.5–50bn, ≤150,000 shareholders rule (missing holders pass), with an additional free-float ≤ RMB 8bn condition in XG1/XG2; `BYPF` and legacy `weekly` use RMB 30bn / 120,000 holders. These boundaries remain separate until an explicit business decision.
- **Adjustment and data limits**: stored `*_qfq` columns use affine subtraction (`affine-qfq-v1`) and contain non-positive historical prices; `simulate.py`, `strategy.py`, `weekly_pool.py` and `factors.py` now use causal multiplicative adjustment from raw prices plus `adjust_events` ordered by `date, seq`, while raw prices and cent-rounded `ref_raw` are reserved for price-limit/threshold checks. Archived returns were not produced by this corrected path and are not a promise of returns. Historical tests remain bounded by point-in-time lists/financials, suspensions, price limits, costs and missing historical ST/margin/free-float data; using current listing status introduces survivorship bias.
- **Formula limitations**: pure price/volume technical logic has no future functions, but `FINONE`, `FINANCE(7/46/52)`, `CAPITAL` and `NAMELIKE` are current snapshots rather than point-in-time series during historical replay. Formulas were not recompiled one by one in the Tongdaxin client in this stage, and several research formulas state that they have not been compiled; do not claim "all zero syntax errors".

## Quick start

Import [stock/ETF indicators](01_个股与ETF指标/), [index indicators](02_指数指标/) and [screeners](03_选股策略/) via Tongdaxin Ctrl+F formula manager; create BYPF first. The [main-board module](research/weekly/screen/mainboard/README.md) documents Python 3.12+, NumPy, input schema and commands. Keep actual market data and outputs outside the repository.

## Historical research archive

Historical records below are retained for reproducibility, not fresh acceptance or current performance. The [Chinese archive](README.md#历史研究档案) retains full original tables, metrics and provenance.

A Tongdaxin (TDX) formula library and research repository: 4 stock/ETF indicators, 2 index indicators and 4 stock screeners. The archived claim "all free of future functions" is corrected here: pure price/volume logic is causal, while `FINONE`, `FINANCE(7/46/52)`, `CAPITAL` and `NAMELIKE` are current-snapshot fields in historical replay, and not every file has been client-compiled. Legacy machine-specific data paths from earlier notes are retired; pass the external read-only database and archives through CLI parameters instead.

The archived backtest covers 2015-12-04 to 2026-12-04 (11 years) on a local adjusted daily database including delisted stocks and historical ST names, which the archived report treated as addressing survivorship bias; the current retrospective workflow needs separate verification. Signals fire at the close and fill at the next open, with 0.20% round-trip cost and slippage. These tables are historical archive excerpts under the old affine-qfq-v1 convention and are not tradable performance.

Highlights (20-day holding, next-open entry):

- `XG1` deep-pit heavy punch: 4,991 samples, +16.75% 20-day mean, 86.5% win rate.
- `XG2` deep-pit swing bottom: 7,462 samples, +10.58% 20-day mean, 71.9% win rate.
- `XG4` sharp-drop reversal: 57,605 samples, +5.52% 20-day mean, 54.7% win rate.

Import the `.txt` formulas through TDX `Ctrl+F` -> Technical Indicators / Conditional Stock Screening. Reports under `reports/` document the methodology and the 11-year results.

For research only; not investment advice.

Historical five-slot portfolio figures (not rerun after fixes): XG1 resonance-day +153.7% (drawdown -22.6%); unrestricted XG1 -8.2%, XG2 -58.8%, combined -78.5%, XG4 -99.9%. [Archived backtest](reports/29_v24_jiuyan_11year_retest_20261206.md) · [Historical optimized variants](reports/31_screener_opt_dual_model_verification_20261206.md). Actual returns are not guaranteed.
