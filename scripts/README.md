# scripts 说明与治理清单

> **状态：v2.5.0-R6 / Research Only / HOLD**。本目录混合现用研究引擎、回归测试与历史复现脚本；历史脚本保留用于追溯，未经明确授权不得删除历史文件、真实归档或自动清理真实数据。生产公式**通达信客户端编译：未验收**。

## 现用入口

- `tdx_engine.py`：2D NumPy 通达信公式解析/计算库。顶层不再包含任何机器绝对路径；`main()` 必须显式传入 `--db`、`--pool`、`--out-csv`、`--out-md`，数据库以只读 URI（`mode=ro` + `PRAGMA query_only=ON`）打开。`CONST` 绕过、`CURRBARSCOUNT`/`TOTALBARSCOUNT`/`ISLASTBAR`/`CAPITAL`/`FINONE` 等未来或静态快照引用默认拒测；`REF`/`COUNT` 支持逐 bar 变量窗口，其他窗口函数遇到非常数数组会明确报 `不支持变量窗口:<FUNC>`。`NAMELIKE` 为前缀匹配，新增 `NAMEINCLUDE` 子串匹配。
- `test_tdx_engine.py`、`test_backtest_external_entries.py`、`test_backtest_v22.py`、`test_backtest_v23.py`、`test_backtest_watch_pool.py`、`test_backtest_q4_limit_streaks.py`：离线标准库 `unittest` 回归。

## 历史归档脚本（保留，默认不执行）

以下脚本仅用于历史复现；其硬编码路径/旧目录可能已失效，未经明确授权不得删除或重写：

- `dedup_formulas.py`、`backtest_11year.py`、`backtest_bear_lianban.py`、`scan_mainline_latest.py`、`monitor_4stage_growth.py`：硬编码失效的外部行情路径、旧 scratch 模块或已删除的 `formulas/` 目录；其中 `monitor_4stage_growth.py` 含外部 HTTP 请求，本阶段禁止联网运行。
- `backtest_v21.py`、`backtest_watch_pool.py`：仍引用旧 `formulas/` 与 `index_timing/` 目录布局，只作为历史审计参照；其测试可运行不等于旧目录仍存在。
- `backtest_q4_limit_streaks.py`：历史 Q4 连板研究脚本；已修复 `quarter_first == 0` 时的负索引回绕防护，本次仅纳入对应回归测试。

## 本地验证

在 Python 3.12.12、零全局安装条件下，从各目录运行 `python -m unittest`；不创建 `.github/workflows` 或云端 CI/CD，不调用 Microsoft Office。
