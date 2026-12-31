# Tongdaxin screener and indicator library

[简体中文](README.md) | English

A local A-share research repository for Tongdaxin formulas, historical backtesting and a weekly main-board watchlist. Four stock/ETF indicators, two index indicators, four conditional screeners and Python utilities. Research outputs only: no brokerage connection or trade execution.

> **Current status: v2.5.0-R9 (research backtest package v2.5.0-R6) / Research Only / HOLD**. As of 2026-12-31, the R7–R9 audit and evidence rounds all remain `HOLD / Research Only`; the R9 low-memory optimization stopped on a resource-gate breach and was rolled back (`FAILED_STOPPED_ROLLBACK`). The real database still lacks historical daily ST status, historical official margin eligibility and historical free-float shares (all coverage 0%), and delisted-stock historical fundamental coverage is near zero; production formulas **Tongdaxin client compile: not verified**.

## Latest acceptance data (2026-12-28, read-only real database, asof=20261228)

- Data source: `D:/Projects/stockdata/a_share_prices.db` (5,922 stocks, 3,488 main board, 341 delisted; full 2016–2026 window, 2,669 trading days).
- Execution: signal at T close → fill at T+1 open; 5 slots; baseline cost (slippage clamped to legal price limits, 100-share lots, 5-yuan minimum commission, delisting settled on actual settlement date); benchmark CSI 300 full-window `+12.02%`, max drawdown `-45.60%`.
- `main` = main-board scope, `legacy` = legacy formula scope; net mean/median are per completed trade; NAV/CAGR/max drawdown/Sharpe are portfolio-level.

| Variant | Completed | Net mean/trade | Net median/trade | NAV | CAGR | Max DD | Sharpe | Excess |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| XG1_legacy | 296 | +2.18% | +1.10% | +109.66% | 7.24% | -45.80% | 0.402 | +97.63% |
| XG1_main | 246 | +2.84% | +2.29% | +186.49% | 10.45% | -36.11% | 0.559 | +174.46% |
| XG2_legacy | 297 | +2.53% | -0.23% | +197.25% | 10.84% | -42.78% | 0.516 | +185.23% |
| XG2_main | 236 | +2.92% | -0.29% | +139.63% | 8.60% | -51.76% | 0.469 | +127.61% |
| XG4_legacy | 128 | +5.35% | +2.14% | +183.06% | 10.33% | -31.20% | 0.582 | +171.03% |
| XG4_main | 65 | +3.58% | +3.36% | +35.49% | 2.91% | -26.71% | 0.283 | +23.47% |

**Price-only comparison (survivorship-bias check)**

| Variant | Completed | Net mean/trade | NAV | Sharpe | Excess |
|---|---:|---:|---:|---:|---:|
| XG1_price_only_active | 317 | +3.05% | +317.34% | 0.613 | +305.31% |
| XG2_price_only_active | 322 | +3.01% | +305.63% | 0.611 | +293.60% |
| XG4_price_only_active | 168 | +2.08% | +49.61% | 0.279 | +37.59% |
| XG1_price_only_all | 366 | -1.73% | -89.78% | -0.543 | -101.81% |
| XG2_price_only_all | 348 | +0.78% | -3.31% | 0.133 | -15.33% |
| XG4_price_only_all | 247 | +0.06% | -32.50% | -0.017 | -44.52% |

**Delisted-stock filter funnel**: XG1_legacy kept only 12 of 446 delisted core signals (2.69%), XG1_main kept 4 (0.90%), XG2_legacy kept 3 of 187 (1.60%). Fundamental filters structurally remove delisted stocks; read the implicit survivorship warning together with the table above.

**Purged Walk-Forward (2018-11-16 → 2026-12-28, 17 folds, 40-trading-day purge)**

| Variant | Completed in test folds | Weighted net mean/trade |
|---|---:|---:|
| XG1_main | 127 | +4.02% |
| XG2_main | 114 | +3.21% |
| XG4_main | 28 | +8.36% |
| XG1_legacy | 148 | +1.55% |
| XG2_legacy | 137 | +0.91% |
| XG4_legacy | 54 | +0.88% |

**Multiple testing (25 pre-registered variants, Holm-Bonferroni)**: only 2 variants significant — `XG1_legacy_resonance_ge5` (adjusted p=0.046) and `XG4_S_DROP2` (adjusted p=0.0048); DSR > 0.95 is 0/25.

**XG3 fixed sample 2026-12-18 (50 names, 3-day hold, baseline)**: normalized net mean -0.64%, net median -0.68%, computed win rate 40% (20/50), NAV -0.64%, benchmark -1.84%; real capital 100k: 39/50 filled (11 skipped for insufficient cash for one lot), net mean -1.13%, win rate 28.2% (11/39); 500k / 2M: 50/50 filled, net mean -0.65% / -0.64%. Marked `insufficient_sample=True`; descriptive facts only.

## Audit and evidence status (R7–R9)

| Round | Date | Verdict | Key points |
|---|---|---|---|
| R7 independent audit | 2026-12-29 | HOLD / Research Only | G0 PASS; G1–G4 insufficient evidence; G5 HOLD; T01/T03/T04/T12 PASS, others partial or untested |
| R8 research quality | 2026-12-29 | HOLD / Research Only | Historical ST, margin and free-float PIT qualification: three FAIL_CLOSED; walk-forward paused by resource gate |
| R8 continuation | 2026-12-29 | HOLD / Research Only | 34 regression tests passed; walk-forward safely paused at available memory 5.109 GiB < 10 GiB, not executed |
| R9 low-memory optimization | 2026-12-29 | FAILED_STOPPED_ROLLBACK / HOLD | aborted at after-sample start when available memory hit 0.668 GiB < 4 GiB; three source files rolled back to baseline hashes, new test removed |

Evidence entry points:

- `docs/2026-12-28-v2.5.0-R6-acceptance/`: R6 acceptance evidence and real run outputs
- `evidence/v2.5.0-R7/`: R7 independent audit and gate report
- `evidence/v2.5.0-R8/`, `evidence/v2.5.0-R8-resume-20261229/`: R8 and continuation evidence
- `evidence/v2.5.0-R9-final-report.md`: R9 failure-stop and rollback report
- `docs/2026-12-31-仓库结构治理与瘦身报告.md`: 2026-12-31 repository governance record (23 suites, 181 tests all passed)

## Repository layout

```text
tdx-screener-indicator-system/
├── 01_个股与ETF指标/     # 4 stock/ETF charts (create BYPF first)
├── 02_指数指标/          # 2 index charts
├── 03_选股策略/          # XG1/XG2/XG3/XG4 conditional screeners
├── research/backtest/    # v2.5.0-R6 formal research backtest package
├── research/weekly/      # weekly watchlist, main-board charts and 3-day paper simulation
├── research_cli.py       # read-only CLI entry
├── scripts/              # backtest engine, research scripts, r8/r9 evidence scripts and tests
├── docs/                 # task books, acceptance and governance reports
├── evidence/             # R7–R9 audit and evidence artifacts
└── reports/              # archived historical reports (old methodology; not current data)
```

## Current research

- [Weekly research](research/weekly/README.md) · [Main-board watchlist, daily/weekly charts and three-day paper simulation](research/weekly/screen/mainboard/README.md) · [Legacy pool](research/weekly/screen/README.md)
- Current main-board screening (XG3): Shanghai/Shenzhen main board non-ST, free-float capitalization ≤ RMB 30bn, shareholders ≤ 100,000, non-margin-eligible prioritized. Stop when data is missing.
- Scope boundaries: XG3 and legacy formulas XG1/XG2/XG4 (non-BSE, RMB 1.5–50bn, ≤150,000 shareholders, XG1/XG2 also free-float ≤ RMB 8bn), BYPF and legacy weekly (RMB 30bn / 120,000 shareholders) remain separate until an explicit business decision; do not mix them.
- Adjustment and backtest limits: stored `*_qfq` columns use `affine-qfq-v1` with non-positive historical prices; `simulate.py`, `strategy.py`, `weekly_pool.py` and `factors.py` now use causal multiplicative adjustment from raw prices plus `adjust_events` ordered by `date, seq`; archived return tables do not represent the corrected methodology.
- Formula limits: pure price/volume technical logic has no future functions; `FINONE`, `FINANCE(7/46/52)`, `CAPITAL` and `NAMELIKE` are current snapshots rather than point-in-time series during historical replay; not recompiled one by one in the Tongdaxin client, so do not claim "all zero syntax errors".

## Current research backtest package (v2.5.0-R6)

- Formal package: `research/backtest/{config,rules,data,signals,portfolio,metrics,walkforward,diagnostics,indicators,strategy_matrix,runner}.py`; read-only CLI: `research_cli.py`.
- Read-only run (`?mode=ro` + `PRAGMA query_only=ON`, existing non-empty output directories refused):

  ```powershell
  python -B research_cli.py --db <readonly.db> --asof 20261228 --config <config.json> --out <new-output-dir>
  ```

  Exit codes: `0` ok; `2` config invalid; `3` read-only DB failure; `4` frozen formula or manifest hash mismatch; `5` prefix-truncation mismatch; `6` regression assertion failed; `1` other explicit failure.
- Frozen inputs: the 10 production `.txt` formulas at the repository root remain byte-frozen and SHA-256 checked at CLI start (`Tongdaxin client compile: not verified`); the fixed XG3 sample is in `research/backtest/fixtures/xg3_20261218/`; public rule summaries in `research/backtest/fixtures/public_sources/`.
- Tests: all run locally with `python -B` (zero `__pycache__`). On 2026-12-31, 23 suites / 181 tests all passed locally (56.6 s; uv CPython 3.12.12 + pandas 3.0.3 / numpy 2.4.6).
- HOLD boundaries: T6/G6 (historical daily ST, historical official margin, free-float shares, delisted historical fundamentals, business parameters and Tongdaxin desktop client compilation) remain `HOLD`; research only, no stock recommendations or live trading.

## Quick start

Import [stock/ETF indicators](01_个股与ETF指标/), [index indicators](02_指数指标/) and [screeners](03_选股策略/) via Tongdaxin Ctrl+F formula manager; create BYPF first. The [main-board module](research/weekly/screen/mainboard/README.md) documents Python 3.12+, NumPy, input schema and commands. Keep actual market data and outputs outside the repository.

## Historical archive

Old reports `reports/01`–`31` are archived originals under the legacy adjustment and cost methodology; their return tables and win-rate figures are no longer cited as current data. This README has been rewritten using the latest acceptance data.
