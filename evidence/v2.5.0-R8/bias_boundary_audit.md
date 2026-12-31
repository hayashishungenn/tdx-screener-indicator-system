# v2.5.0-R8 偏差与样本边界核验记录

- 生成时间：2026-12-29 11:58:39；版本：v2.5.0-R8；状态：**HOLD / Research Only**
- 证据状态说明：真实 / 合成 / 未知 / 未测试，逐行标注；严重缺失项维持失败关闭。

| 维度 | 检查 | 结果摘要 | 通过 | 证据状态 | 说明 |
| --- | --- | --- | --- | --- | --- |
| 前视偏差 | LA-01 R6真实库160只子集前缀截断(20261228 vs 20261130) | all_equal=True, signal_rows=775, nav_rows=14080, trades=775 | True | 真实 | R6实测真实库匿名子集；R7未重跑真实多截断日 |
| 前视偏差 | LA-02 R7合成3截断日前缀一致性(20260731/20260930/20261215) | {'20260731': True, '20260930': True, '20261215': True} | True | 合成 | 合成数据；不能代表真实市场收益 |
| 前视偏差 | LA-03 R8指标500/1000日滚动窗口前缀不变性 | windows=9, summary_rows=54, all_ok=True | True | 真实 | 真实sh000300指数窗口；I01/I04仅PIT代理核心子公式，完整公式非PIT标未知 |
| 前视偏差 | LA-04 R8策略500/1000日走步真实库执行 | PAUSED_RESOURCE_GATE | False | 未测试 | 计划窗口已生成；因资源门禁未执行真实库策略回测 |
| 前视偏差 | LA-05 R7/R8走步边界隔离(17折/purge40日/测试尾截断) | folds=17, boundary_issues=0, consistency_issues=0 | True | 真实 | R7 patched真实库输出复核；训练窗重叠为滚动设计，测试窗不重叠 |
| 前视偏差 | LA-06 公告日/报告期与复权时点边界 | 财务字段按known=max(avail_date,f314公告日)可见；复权使用因果乘法复权；历史ST/两融/自由流通缺失执行FAIL_CLOSED | True | 真实 | R8 Phase1门禁FAIL_CLOSED；PIT不可验证字段标未知 |
| 幸存者偏差 | SV-01 本地库退市样本存在性 | delisted=341/5925 (5.76%); last_date_range=19970228..20261027 | True | 真实 | 退市样本确实在库，但历史状态为当前快照+末K线日代理，无官方退市时间线 |
| 幸存者偏差 | SV-02 退市股历史基本面/股本覆盖 | gbbq=4/341, f242=0, f239=0, f264=0 | False | 真实 | 退市股基本面覆盖极低；使用基本面的变体存在隐性幸存者偏差，必须并列price_only_all |
| 幸存者偏差 | SV-03 退市过滤漏斗最终层保留率 | [{'strategy': 'XG1', 'scope': 'legacy', 'delisted_retention_pct': 2.6906, 'warning': 'True'}, {'strategy': 'XG1', 'scope': 'mainboard', 'delisted_retention_p... | False | 真实 | 退市股保留率<10%全部触发隐性幸存者偏差告警 |
| 幸存者偏差 | SV-04 退市回收率上下界敏感性 | [{'variant': 'XG1_legacy', 'forced': '0', 'upper_nav': '109.6562', 'lower_nav': '109.6562', 'peer_nav': '109.6562'}, {'variant': 'XG1_price_only_all', 'force... | True | 真实 | 已同时披露上界(回收率1.0)/下界(0.0/0.5)与剔除对照；不退化为单一点估计 |
| 费用与滑点 | CO-01 研究成本假设显式披露 | 佣金买/卖0.05%/0.05%，过户费0.001%双向，卖方印花税前0.1%/后0.05%(2023-08-28分段)，单边滑点10.0bp | True | 真实 | 研究情景假设，不代表实盘费率 |
| 费用与滑点 | CO-02 基准vs严苛成本敏感性(全期主变体) | {'XG1_legacy': {'gross_net_mean_pct': 2.5748, 'baseline_net_mean_pct': 2.1795, 'strict_high30_net_mean_pct': 1.7134, 'gross_nav_pct': 163.5399, 'baseline_nav... | True | 真实 | R6 patched真实库运行输出的成本档位；不使用零成本结果冒充真实可行结论 |
| 费用与滑点 | CO-03 印花税/过户费历史生效期 | 印花税2023-08-28由0.10%降至0.05%；过户费2022-04-29由0.002%降至0.001%；分段测试通过 | True | 合成 | 规则边界合成日期测试+真实规则表 |
| 停牌与涨跌停 | SL-01 停牌/无成交代理覆盖(2670交易日) | trading_days=2670, suspended_symbol_days_est=187392, zero_volume_bars=1, avg_tradable_coverage_pct=97.87 | True | 真实 | 停牌以无K线/零成交量代理；本地库无官方停复牌原因字段 |
| 停牌与涨跌停 | SL-02 涨停无法买入/跌停无法卖出/滑点钳制反例 | ProbeA buy_exec=11.0, exceeds_limit_up=False; ProbeB status=顺延, sold_on_sealed_limit_down=False | True | 合成 | R6合成反例回归；真实库历史逐日ST未知 |
| 停牌与涨跌停 | SL-03 乐观上界/保守下界涨跌停与顺延敏感性 | [{'variant': 'XG1_legacy', 'delta_net': '-0.0311', 'delta_nav': '-5.2243', 'opt_defer': '3', 'cons_defer': '3'}, {'variant': 'XG1_main', 'delta_net': '-0.295... | True | 真实 | R6 patched真实库输出；历史逐日ST状态未知，涨跌停规则版本在前2026-07-06标unknown |
| 停牌与涨跌停 | SL-04 历史逐日ST/涨跌停真实字段 | 无历史逐日ST字段；stocks.name仅当前快照；G-03 FAIL_CLOSED | False | 未知 | 历史逐日涨停/ST价格限制为未知；仅按规则上下界分层，不标为真实已验证 |
| 退市样本与规则生效期 | DL-01 退市样本数量与覆盖比例 | delisted=341/5925; 退市股gbbq=4/341 | True | 真实 | 样本存在但基本面缺失；退市样本边界按上下界披露 |
| 退市样本与规则生效期 | DL-02 2026规则生效期边界 | G-06=PASS; 2026-07-06前未使用2026限价规则；2026-07-10两融披露仅参考未回溯 | True | 合成 | 规则边界合成日期测试；规则源为真实公开来源摘要 |

## 四态标注抽检
- 抽检行数：22；无效：0；全部合规：True
- 允许四态：真实 / 合成 / 未知 / 未测试

