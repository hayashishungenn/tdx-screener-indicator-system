# R8 续验：官方点时源补充研究与 000877.SZ 公开控制案例

- 生成时间：2026-12-29 12:49:58；版本：v2.5.0-R8；状态：**HOLD / Research Only**
- 约束：未联网抓取、未购买积分、未导入数据、未写库、未生成交易或荐股内容。

## 官方源参考（仅登记，未拉取）

| 来源 | 文档/公告编号 | 用途 | 访问状态 | 证据状态 |
| --- | --- | --- | --- | --- |
| Tushare stock_st | 397 | 历史ST/风险警示状态 | not_fetched_no_subscription_no_bulk_network | 未知 |
| Tushare margin_secs | 326 | 历史融资融券资格变动 | not_fetched_no_subscription_no_bulk_network | 未知 |
| Tushare daily_basic | 32 | 每日股本/流通股本/自由流通股本 | not_fetched_no_subscription_no_bulk_network | 未知 |
| 深圳证券交易所风险警示与两融相关公告 | t20261203_624245 | 公开规则/资格变动案例依据 | identifier_supplied_by_supervisor_not_fetched | 真实 |
| 巨潮资讯公告 | 1225704616 | 公开公司公告案例依据 | identifier_supplied_by_supervisor_not_fetched | 真实 |

## 000877.SZ 控制案例

- 主管提供公开事实：2026-12-03 停牌；2026-12-04 ST/风险警示与两融资格移除生效（来源标识 t20261203_624245、1225704616）。
- 本地只读库交叉核对：找到标的=True；20261203停牌一致=True；20261204恢复交易一致=True；当前名称快照仅披露（真实）。
- PIT契约测试：ST/两融移除自20261204可见、20261203不可见；停牌仅20261203可见；全部匹配=True（合成测试）。
- 四态抽检：14行，无效0，合规=True。

## 结论

- 官方源补充仍需完整PIT数据导入与覆盖审计；当前三项资格继续FAIL_CLOSED，维持HOLD / Research Only。

