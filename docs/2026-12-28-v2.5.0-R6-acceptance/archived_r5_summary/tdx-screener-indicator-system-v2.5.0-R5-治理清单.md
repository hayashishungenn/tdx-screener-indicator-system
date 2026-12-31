# v2.5.0-R5 治理清单（仅登记，不删除/不覆盖历史基线）

- 生成日期：2026-12-28；状态：Research Only / HOLD；基线：main `310a61b`。
- 主仓 79 文件基线与 R3/R1/R2 历史证据未修改；R3 140 项交付物核验 140 项全部一致；R3 源码树哈希匹配 `True`。
- R4 初始盘点 72 文件（源码 71 + 合成输入 1）；R4 未改动冻结 63 个，R5 修改/新增 12 个。
- AGENTS.md v1.1 SHA-256 `a2a4d39130f380bb3b4340bee0f5a45b899f1c59816184b43ad3e2cf61a412e7`（v1.0 旧条目 `cfc2a6d66f2faaba8bddf19ceb7d5a1e70ef3d76fe2bd0f8a57a01bce6b3c7fb` 保留不删改）；10 份根生产公式与 10 份只读副本逐字节未改。
- 只读母库：D:\Projects\stockdata\a_share_prices.db，前后 SHA-256 `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47` -> `4995c3fa1755ab9ed63d7196bce30c49103ead6369c13204d423da42a222db47`，侧文件 `[]`，零污染。

## 新增/修改文件清单（R5）

- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/config.py` (modified_in_r5, 9743 bytes, SHA `cdfe05bfbfd02537...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/data.py` (modified_in_r5, 25080 bytes, SHA `015fc442bf3c2d6f...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/metrics.py` (modified_in_r5, 33452 bytes, SHA `5436f5b70ace3137...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/portfolio.py` (modified_in_r5, 32153 bytes, SHA `d781800f77cac6b4...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/rules.py` (new_in_r5, 20129 bytes, SHA `c409a58d5015b797...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/runner.py` (modified_in_r5, 60853 bytes, SHA `25a622b68b2cb0c3...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/signals.py` (modified_in_r5, 15749 bytes, SHA `ed22d007de1e8465...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/strategy_matrix.py` (new_in_r5, 15254 bytes, SHA `bde665c70d2ad6e2...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/test_r3_fixes.py` (modified_in_r5, 40270 bytes, SHA `28aae894ee454739...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/r1/test_r5_fixes.py` (new_in_r5, 45504 bytes, SHA `f9470f9f35fa9a62...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research/weekly/pit.py` (modified_in_r5, 10610 bytes, SHA `60ed1907004163be...`)
- `candidate-2026-12-27-v2.5.0-r4/src/research_cli.py` (modified_in_r5, 26135 bytes, SHA `7fc3a842227a4cf0...`)

## 冻结未改动 R4 文件（清单）

- 共 63 个，逐文件哈希见 `module_change_manifest_r5.json` 与 `freeze_manifest_r5.json`；全部前后哈希一致（postcheck mismatch=0）。

## 调试/临时运行登记

- `acceptance_r5/runs/synthetic_20261231/`：合成DB端到端运行（1.05s，退出码0，DB前后一致，无个股代码），纳入验收证据；临时合成DB已删除。
- `acceptance_r5/runs/real_20261225/`：真实只读母库全量运行（退出码0，DB零污染），纳入验收结论。
- `acceptance_r5/runs/_tmp_truncation/`：真库匿名子集物理截断对比临时目录，运行后删除（`tmp_removed=true`），未保留任何真实库副本。
- 未保留 R4 中断前缓存/日志；未创建任何项目外文件、快捷方式、链接、副本或第二工作区。

## 保留依据与后续建议

1. 历史逐日ST/官方两融/自由流通/退市股本户数缺口保持 unknown，不插值伪造；G6 维持 HOLD。
2. XG3 仅1期真实固定名单，禁止外推；全部历史窗口已查看，非盲样本。
3. 生产公式与门槛冻结核对；通达信客户端编译与 T6 业务参数裁决保持 HOLD。
4. 未执行实盘、荐股、推送、部署、云端 CI 或 Microsoft Office 调用；未另开会话/派工。
5. 本地提交状态：未提交、未推送。G6/T6 维持 HOLD，独立审查未完成，工作区存在既有未跟踪历史资料；按任务书保留完整现场等待主管与独立审查，不混入无关改动。
