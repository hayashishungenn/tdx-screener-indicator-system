# v2.5.0-R8 点时资格数据证据审计与失败关闭门禁

- 生成时间：2026-12-29 11:54:22；版本：v2.5.0-R8；状态：**FAIL_CLOSED_HOLD**（整体维持 HOLD / Research Only）
- 证据状态：真实（数据库只读实测/R7冻结证据交叉核对）、合成（规则生效期边界测试）、未知（缺失点时字段）

## 1. 点时数据契约

- 契约：任何历史日期t的资格判定仅可读取 effective_date<=t 且 (expiry_date为空或expiry_date>=t) 的记录
- 缺失处理：缺失历史资格即FAIL_CLOSED，阻断'真实可回放已验证'标记；禁止当前名单/静态股本回填与默认全市场放行

## 2. 三项关键点时资格审计

| 字段 | 可用性 | 时点覆盖率 | 缺失区间 | 受影响策略数 | 受影响指标数 | 门禁 |
| --- | --- | --- | --- | --- | --- | --- |
| 历史ST/风险警示状态 | False | 0.0% | 20160101–20261228 | 4 | 2 | **FAIL_CLOSED** |
| 历史融资融券资格 | False | 0.0% | 20160101–20261228 | 4 | 1 | **FAIL_CLOSED** |
| 历史流通股本/自由流通股本 | True | 95.75% | 20160101–20261228 | 4 | 2 | **FAIL_CLOSED** |

- 受影响策略：XG1, XG2, XG3, XG4；受影响指标：I01, I04
- 被阻断标记：`真实可回放已验证`；当前名单回填已阻断：True；默认全市场放行已阻断：True

### 流通股本逐年独立复算（真实）

| 年份 | 观察股票 | gbbq任意覆盖% | gbbq年内更新% | 缺失% | gpcw覆盖% | 退市股gbbq覆盖% |
| --- | --- | --- | --- | --- | --- | --- |
| 2016 | 3035 | 92.36 | 69.82 | 7.64 | 14.07 | 0.85 |
| 2017 | 3471 | 93.17 | 70.27 | 6.83 | 12.88 | 0.84 |
| 2018 | 3572 | 93.42 | 70.58 | 6.58 | 12.57 | 0.84 |
| 2019 | 3769 | 93.9 | 68.19 | 6.1 | 11.94 | 0.86 |
| 2020 | 4194 | 94.68 | 72.34 | 5.32 | 10.87 | 0.89 |
| 2021 | 4700 | 95.57 | 73.62 | 4.43 | 10.04 | 0.95 |
| 2022 | 5109 | 96.28 | 74.81 | 3.72 | 9.38 | 1.55 |
| 2023 | 5380 | 97.25 | 74.03 | 2.75 | 8.98 | 2.63 |
| 2024 | 5432 | 98.16 | 72.46 | 1.84 | 8.89 | 3.85 |
| 2025 | 5499 | 99.07 | 69.03 | 0.93 | 8.84 | 7.27 |
| 2026 | 5605 | 99.64 | 65.58 | 0.36 | 8.67 | 16.67 |

- R8独立复算与R7冻结逐年覆盖率一致：True；share_capital来源：{'gbbq': {'rows': 128598, 'symbols': 5585, 'min_date': 19901219, 'max_date': 20261127}, 'gpcw': {'rows': 4236, 'symbols': 1545, 'min_date': 19931231, 'max_date': 20260630}}
- 当前名称ST快照：194只活跃标的，仅披露不用于历史资格。

## 3. 规则生效期边界（合成测试 + 真实规则表）

| 测试 | 日期 | 板块 | 模式 | 期望 | 实测limit | 规则ID | 匹配 | 证据状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SH_MAIN_pre_20260706_optimistic | 20260705 | SH_MAIN | optimistic | 0.1 | 0.1 | SSE_MAIN_RISK_5PCT | True | 合成 |
| SH_MAIN_pre_20260706_conservative | 20260705 | SH_MAIN | conservative | 0.05 | 0.05 | SSE_MAIN_RISK_5PCT | True | 合成 |
| SH_MAIN_post_20260706_optimistic | 20260706 | SH_MAIN | optimistic | 0.1 | 0.1 | SSE_MAIN_RISK_10PCT | True | 合成 |
| SH_MAIN_post_20260706_conservative | 20260706 | SH_MAIN | conservative | 0.1 | 0.1 | SSE_MAIN_RISK_10PCT | True | 合成 |
| SH_MAIN_post_20260706_known_st | 20260706 | SH_MAIN | conservative | 0.1 | 0.1 | SSE_MAIN_RISK_10PCT | True | 合成 |
| SZ_MAIN_pre_20200313_unknown | 20200312 | SZ_MAIN | optimistic | 0.1 | 0.1 | SZSE_MAIN_UNKNOWN_PRE2020 | True | 合成 |
| SZ_MAIN_20200313_segment | 20200313 | SZ_MAIN | conservative | 0.05 | 0.05 | SZSE_MAIN_2020_RISK_5PCT | True | 合成 |
| SZ_MAIN_post_20260706 | 20260706 | SZ_MAIN | conservative | 0.1 | 0.1 | SZSE_MAIN_2026_RISK_10PCT | True | 合成 |
| CHINEXT_pre_20200824 | 20200823 | CHINEXT | conservative | 0.05 | 0.05 | SZSE_CHINEXT_PRE2020_RISK_5PCT | True | 合成 |
| CHINEXT_post_20200824 | 20200824 | CHINEXT | conservative | 0.2 | 0.2 | SZSE_CHINEXT_20PCT | True | 合成 |

- 2026-07-06前误用2026规则段：无；G-06=PASS
- 2026-07-10两融披露日期硬编码到历史规则/配置：无（仅参考，未回溯）
- 印花税/过户费分段边界测试全部匹配：True

## 4. 门禁结论

- G-03 历史ST：**FAIL_CLOSED**
- G-04 历史融资融券：**FAIL_CLOSED**
- G-05 历史流通股本：**FAIL_CLOSED**
- G-06 规则生效期：**PASS**
- 阶段1整体：**FAIL_CLOSED_HOLD**；真实回放已验证声明被阻断，维持 HOLD / Research Only

