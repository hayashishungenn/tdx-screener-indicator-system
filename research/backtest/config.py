"""Research backtest configuration (v0.5.1 / Research Only / HOLD).

Historical implementation identity: v2.5.0-R6; version mapping is in the taskbook.

The configuration is serialisable to JSON and frozen in an acceptance
manifest before validation/test evaluation.  All paths are repository
relative; there are no candidate-directory or read-only-copy hard codes.

R6 changes (research-only assumptions, never production thresholds):
* execution now clamps slippage fills to the legal daily limit price and
  intercepts take-profit on sealed limit-down sessions;
* optional 100-share lot sizing and 5-yuan minimum commission for realistic
  account-scale scenarios;
* configurable delisting recovery rate (optimistic 1.0 baseline plus
  0.5 / 0.0 sensitivity);
* walk-forward covers 2018-2026 without duplicated rolling/expanding rows
  and reports yearly 2016-2026 segments;
* Patton-Politis-White (2009) automatic block length and multiple-testing
  diagnostics (DSR, Holm-Bonferroni).
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import MappingProxyType

REPO_ROOT = Path(__file__).resolve().parents[2]

STAMP_DUTY_CHANGE_DATE = 20230828

# Controlled production baseline, independent of mutable business configuration.
FROZEN_FORMULA_HASHES = MappingProxyType({
    "01_个股与ETF指标/01_个股穿越牛熊主图.txt": "aba059d1ded75a7ef2ab0fcb00fb8ef8ad8f430935065c3dbfa1901b9402d797",
    "01_个股与ETF指标/02_个股深坑超跌副图.txt": "b78d3e91feea41367674e93e0f6f00c85965aa9c0ba00403130b6f9912eed380",
    "01_个股与ETF指标/03_个股量价共振副图.txt": "5cc21f15a933a622dc47ae49c0f5b2733133059042f19be292fc51e81e876ee8",
    "01_个股与ETF指标/04_个股观察池评分_BYPF.txt": "a315c09f80c3d48d1bd1b417fa3111e5c74b12f4a40b34a14912d972c38218aa",
    "02_指数指标/01_指数波浪缠论主图.txt": "cd2ce9d11c13684b3aa0316af64ac221338c3b22d8f5ff23e5067904d380775e",
    "02_指数指标/02_指数自适应深坑副图.txt": "2492226bd7163ada1613b2bb53761567b09635ef6466b391abfa5ad64a742f36",
    "03_选股策略/01_深坑重拳.txt": "1f8f3ab86a193b0a406e1933b7ed8af3ec5479f7aa14862b0a4a1f0753c2081a",
    "03_选股策略/02_深坑波段底.txt": "f60c85a5d63a5f0d2b96d56087f75ec7518af1e8f8101f676e077e78b639dedf",
    "03_选股策略/03_观察池选股.txt": "84165165854fa8aaa07a4119feef0c7e4c4dc751a243543fd6d4e7b64deb9125",
    "03_选股策略/04_急跌反包与极端深坑.txt": "9cdc782a5feafdb10d98045e6a92c2f2c622bdc9d7ada8d78888b5c85c91f39b",
})

DEFAULT_CONFIG = {
    "research_version": "v0.5.1",
    "qualification_mode": "research_proxy",
    "status": "Research Only / HOLD",
    "asof": 20261228,
    "holding_days": 20,
    "xg3_holding_days": 3,
    "purge_days": 20,
    "embargo_days": 20,
    "capacity_window": "full_2016_2026",
    "max_defer_days": 20,
    "limit_policy": "optimistic",
    "fee_rule_policy": "historical_table_v1",
    "experiment_registry_version": "r6-2026-12-28",
    "delisting_recovery_rate": 1.0,
    "delisting_recovery_rates": [1.0, 0.5, 0.0],
    "assertions": {
        "xg4_price_only_zero_fundamentals": True,
        "no_current_st_historical_filter": True,
        "require_verified_fee_rules_in_window": True,
        "slippage_clamped_to_legal_limit": True,
        "take_profit_blocked_on_sealed_limit_down": True,
        "rights_skip_never_blocks_later_corporate_actions": True,
        "delisting_exit_date_equals_cash_settlement_date": True,
        "lot_size_and_min_commission_real_capital_scenarios": True,
    },
    "walk_forward": {
        "enabled": True,
        "modes": ["rolling", "expanding"],
        "train_days": 500,
        "valid_days": 120,
        "test_days": 120,
        "step_days": 120,
        "max_folds_per_mode": None,
        "variants": ["XG1_legacy", "XG2_legacy", "XG4_legacy",
                     "XG1_main", "XG2_main", "XG4_main"],
        "cost_scenario": "baseline",
        "capacity": 5,
        "annual_years": list(range(2016, 2027)),
    },
    "risk_free_rate": 0.0,
    "annualization": 252,
    "start_date": 20160101,
    "lookback_start": 20140101,
    "windows": {
        "full_2016_2026": [20160101, 20261228],
        "last_1000d": [20221115, 20261228],
        "last_500d": [20241206, 20261228],
        "train_2016_2020": [20160101, 20201231],
        "valid_2021_2023": [20210101, 20231231],
        "test_2024_2026": [20240101, 20261228],
    },
    "cost_scenarios": {
        "gross": {
            "label": "零成本毛收益对照",
            "roundtrip_fee_pct": 0.0,
            "buy_commission_pct": 0.0,
            "buy_transfer_fee_pct": 0.0,
            "sell_commission_pct": 0.0,
            "sell_transfer_fee_pct": 0.0,
            "sell_stamp_duty_pre_pct": 0.0,
            "sell_stamp_duty_post_pct": 0.0,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 0.0,
        },
        "low": {
            "use_fee_rule_table": True,
            "label": "低压力情景(显式佣金/过户费/卖方印花税)",
            "roundtrip_fee_pct": 0.10,
            "buy_commission_pct": 0.02,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.02,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.10,
            "sell_stamp_duty_post_pct": 0.05,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 5.0,
        },
        "baseline": {
            "use_fee_rule_table": True,
            "label": "基线/中压力情景(显式佣金/过户费/卖方印花税)",
            "roundtrip_fee_pct": 0.20,
            "buy_commission_pct": 0.05,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.05,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.10,
            "sell_stamp_duty_post_pct": 0.05,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 10.0,
        },
        "high": {
            "use_fee_rule_table": True,
            "label": "高压力情景(20bp滑点,显式费用拆分)",
            "roundtrip_fee_pct": 0.30,
            "buy_commission_pct": 0.08,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.08,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.10,
            "sell_stamp_duty_post_pct": 0.05,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 20.0,
        },
        "high30": {
            "use_fee_rule_table": True,
            "label": "高压力情景(30bp滑点,显式费用拆分)",
            "roundtrip_fee_pct": 0.30,
            "buy_commission_pct": 0.08,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.08,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.10,
            "sell_stamp_duty_post_pct": 0.05,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 30.0,
        },
        "stamp_flat_0_10": {
            "label": "卖方印花税固定0.10%对照(不随2023-08-28分段)",
            "roundtrip_fee_pct": 0.25,
            "buy_commission_pct": 0.05,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.05,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.10,
            "sell_stamp_duty_post_pct": 0.10,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 10.0,
        },
        "stamp_flat_0_05": {
            "label": "卖方印花税固定0.05%对照(不随2023-08-28分段)",
            "roundtrip_fee_pct": 0.20,
            "buy_commission_pct": 0.05,
            "buy_transfer_fee_pct": 0.001,
            "sell_commission_pct": 0.05,
            "sell_transfer_fee_pct": 0.001,
            "sell_stamp_duty_pre_pct": 0.05,
            "sell_stamp_duty_post_pct": 0.05,
            "stamp_duty_change_date": STAMP_DUTY_CHANGE_DATE,
            "slippage_one_way_bps": 10.0,
        },
    },
    "capacities": [5, 10, 50],
    "default_capacity": 5,
    "portfolio_allocation": {
        "mode": "dynamic_free_slots",
        "min_entry_slot_ratio": 0.10,
        "min_commission_yuan": None,
        "lot_size": None,
    },
    "real_capital_scenarios": {
        "capitals_yuan": [100000, 500000, 2000000],
        "lot_size": 100,
        "min_commission_yuan": 5.0,
        "capacity": 5,
        "xg3_capacity": 50,
        "variants": ["XG1_legacy", "XG2_legacy", "XG4_legacy",
                     "XG1_main", "XG2_main", "XG4_main"],
    },
    "bootstrap": {
        "resamples": 1000,
        "block_length": "ppw_optimal",
        "min_block_length_mode": "holding_days",
        "sensitivity_block_lengths": [5, 20],
        "seed": 20261227,
        "method": "stationary",
        "batch_method": "iid_signal_day",
    },
    "xg3_fixed_sample": {
        "signal_date": 20261218,
        "relative_csv": "research/backtest/fixtures/xg3_20261218/20261218_主板日周双向上非ST_50只.csv",
    },
    "scope_definitions": {
        "legacy": "沪深非北交(含创业板/科创板)，流通市值15-500亿，股东<=15万(缺失放行)，XG1/XG2自由流通<=80亿(历史缺失记缺口)，XG4十大流通<=55%",
        "mainboard": "SH_MAIN/SZ_MAIN，流通市值<=300亿，股东<=10万(缺失排除)，非两融优先(历史缺失记缺口)；主基线为宽边界：不读取当前ST名称过滤历史样本，历史逐日ST状态统一unknown并分层",
    },
    "frozen_formula_hashes": dict(FROZEN_FORMULA_HASHES),
    "notes": [
        "所有成本、滑点与资金分配均为研究情景假设，不代表生产实盘费率或生产资金规则。",
        "真实账户历史佣金、冲击成本、排队成交率与逐日ST限价状态本地库未知，禁止填造。",
        "2024-2026 已被既有报告检视，不得宣称完全盲样本；20261228 之后为未来预注册留出。",
        "R5 已彻底移除当前ST名称过滤历史样本的逻辑(含旧乐观参照变体)，历史ST状态一律unknown并披露上下界。",
        "R6 撮合滑点钳制在法定涨跌停价内；一字跌停封死日禁止止盈成交并按跌停顺延；配股因现金不足跳过后不再屏蔽后续分红送转。",
        "R6 退市强平以组合实际结算日 d 作为 exit_date 并另记 last_trade_date，提供退市回收率 1.0/0.5/0.0 敏感性。",
        "R6 真实资金情景使用 A 股 100 股整手买入、零股一次性全卖与 5 元最低佣金，与 initial_capital=1.0 归一化纯策略对照并列披露。",
        "R6 走步检验覆盖 2018-2026 并输出逐年 2016-2026 分段；默认平稳 Bootstrap 块长为 max(PPW 最优块长, holding_days)，另列 L=5/L=20 敏感性。",
        "R6 条件状态持仓期统计改用完整窗口(含现金日)年化 Sharpe 与连续持仓段 IID 重采样，不跨空仓拼接。",
        "R6 新增退市股/基本面缺失过滤流失漏斗与 25 个预登记变体的 DSR/Holm-Bonferroni 多重检验校正。",
        "R5 涨跌停/印花税/过户费按(交易所,板块,日期,已知状态)历史规则表查询；缺失版本标unknown走保守/分层路径。",
        "R5 撮合/现金扣减/费用/复权参考价基于未复权真实价格；复权序列仅用于信号与触发比例。",
        "R5 纯价量对照路径不读取任何基本面字段；缺失分层与乐观上界/保守下界分列。",
        "历史逐日 ST、历史官方两融、历史自由流通股本、FINANCE(46) 缺失，禁止填造。",
        "生产公式与门槛未修改；T6/G6 保持 HOLD；仅研究修正，不荐股、不实盘、不发布。",
    ],
}

# Keys whose values are collection mappings.  An override replaces them
# wholesale instead of recursively unioning with defaults, so a caller can
# narrow windows/cost scenarios exactly.
REPLACE_KEYS = {"windows", "cost_scenarios", "scope_definitions", "capacities",
                "real_capital_scenarios", "frozen_formula_hashes"}


def load_config(path=None):
    cfg = deepcopy(DEFAULT_CONFIG)
    if path is not None:
        with open(path, "r", encoding="utf-8") as fh:
            override = json.load(fh)
        if not isinstance(override, dict):
            raise ValueError("config root must be an object")
        _merge(cfg, override)
    return cfg


def _merge(base, override):
    for key, value in override.items():
        if key in REPLACE_KEYS:
            base[key] = deepcopy(value)
        elif isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value


def canonical_sha256(config):
    payload = json.dumps(config, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def portfolio_settings(config):
    """Return execution settings from ``portfolio_allocation``."""
    pa = config.get("portfolio_allocation", {}) or {}
    return dict(
        allocation_mode=str(pa.get("mode", "dynamic_free_slots")),
        min_entry_slot_ratio=float(pa.get("min_entry_slot_ratio", 0.10)),
        min_commission_yuan=pa.get("min_commission_yuan"),
        lot_size=pa.get("lot_size"),
    )
