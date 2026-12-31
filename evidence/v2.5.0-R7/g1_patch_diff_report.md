# R7 G1 溯源与补丁差异审计记录

- 生成时间：2026-12-29 09:08:16
- 状态：Research Only / HOLD
- 门禁状态：**INSUFFICIENT_EVIDENCE**（T01 哈希核验 PASS；T02 行级补丁差异 证据不足）

## T01 清单哈希核验（实测）

| 清单 | 匹配/总数 | 不一致 | 缺失 | 结论 |
| --- | --- | --- | --- | --- |
| R6 验收文件 acceptance_files | 121/121 | 0 | 0 | PASS |
| R6 key_source_files | 109/115 | 6 | 0 | 6 个补丁文件，见下表 |
| freeze_manifest_r6.json（原始） | 93/99 | 6 | 0 | 6 个补丁文件哈希变化 |
| freeze_manifest_r6_patched.json | 99/99 | 0 | 0 | PASS |
| patched real run 29 项交付 | 29/29 | 0 | 0 | PASS |
| raw real_20261225 | 29/29 | 0 | 0 | 历史输出未改 |
| raw real_20261228 | 29/29 | 0 | 0 | 历史输出未改 |
| 10 个冻结公式 | 10/10 | 0 | 0 | PASS |

## T02 补丁清单差异（实测）

原始 manifest 与 patched manifest 共 6 个文件哈希不同；当前文件均匹配 patched manifest。

| 文件 | 原始哈希(前12) | patched 哈希(前12) | 原始字节 | 当前字节 | 当前行数 |
| --- | --- | --- | --- | --- | --- |
| `README.md` | `1ed619086f06` | `cab4003dcabb` | 14058 | 14032 | 102 |
| `research/backtest/portfolio.py` | `8f8f3c5c1e32` | `b1937c4b7957` | 40126 | 40033 | 797 |
| `research/backtest/test_r3_cli.py` | `7680f7d38b37` | `a918bbe21bab` | 5374 | 5463 | 109 |
| `research/backtest/test_r6_fixes.py` | `370cb5f091ee` | `b01d5e59cba4` | 38601 | 39290 | 682 |
| `research/weekly/screen/mainboard/simulate.py` | `23b6b81f0f9c` | `8042897baecf` | 13618 | 13695 | 315 |
| `research/weekly/screen/mainboard/test_strategy.py` | `b69fd82ba9be` | `abca2d29d665` | 26913 | 27624 | 493 |

- patched note：`R6 post-supervisor-patch freeze manifest (updated hashes for portfolio.py, simulate.py, test_r6_fixes.py, test_strategy.py, README.md)`
- note 未提及但实际变更：['test_r3_cli.py']
- 原始/补丁真实运行输出：29 项中 19 项哈希相同，10 项不同。
- 全期主汇总（baseline/all）有 560 个指标单元格变化（前 40 个最大变化见 JSON）。

最大数值变化（全期主汇总）：

| 行键 | 字段 | 原始 | patched | 绝对差 |
| --- | --- | --- | --- | --- |
| XG1_price_only_all|valid_2021_2023|gross|strong|5|optimistic | nav_total_return_pct | -17.6228 | -46.7023 | 29.0795 |
| XG1_price_only_all|valid_2021_2023|low|strong|5|optimistic | nav_total_return_pct | -18.6599 | -47.3941 | 28.7342 |
| XG1_price_only_all|valid_2021_2023|stamp_flat_0_05|strong|5|optimistic | nav_total_return_pct | -19.1169 | -47.7082 | 28.5913 |
| XG1_price_only_all|valid_2021_2023|baseline|strong|5|optimistic | nav_total_return_pct | -19.3313 | -47.8477 | 28.5164 |
| XG1_price_only_all|valid_2021_2023|stamp_flat_0_10|strong|5|optimistic | nav_total_return_pct | -19.3344 | -47.8496 | 28.5152 |
| XG1_price_only_all|valid_2021_2023|high|strong|5|optimistic | nav_total_return_pct | -20.4006 | -48.5761 | 28.1755 |
| XG1_price_only_all|valid_2021_2023|high30|strong|5|optimistic | nav_total_return_pct | -21.2014 | -49.1292 | 27.9278 |
| XG1_price_only_all|valid_2021_2023|gross|all|5|optimistic | nav_total_return_pct | -8.3923 | -32.4221 | 24.0298 |
| XG1_price_only_all|valid_2021_2023|low|all|5|optimistic | nav_total_return_pct | -12.6317 | -35.6022 | 22.9705 |
| XG1_price_only_all|valid_2021_2023|stamp_flat_0_05|all|5|optimistic | nav_total_return_pct | -14.5841 | -37.0743 | 22.4902 |
| XG1_price_only_all|valid_2021_2023|baseline|all|5|optimistic | nav_total_return_pct | -15.3613 | -37.6539 | 22.2926 |
| XG1_price_only_all|valid_2021_2023|stamp_flat_0_10|all|5|optimistic | nav_total_return_pct | -15.4373 | -37.7099 | 22.2726 |
| XG1_price_only_all|valid_2021_2023|high|all|5|optimistic | nav_total_return_pct | -19.6035 | -40.8465 | 21.243 |
| XG1_price_only_all|valid_2021_2023|high30|all|5|optimistic | nav_total_return_pct | -22.7074 | -43.1878 | 20.4804 |
| XG1_price_only_all|test_2024_2026|gross|all|5|optimistic | nav_total_return_pct | -56.0952 | -69.504 | 13.4088 |

## 行级 hunk 差异阻断（证据不足）

- 原始补丁前源码内容未留存：仓库全量大小候选扫描命中 0 个；git 不可达 blob 2 个，其中匹配原始哈希 0 个。
- 因此无法逐 hunk 判定语义/断言变化，T02 标为证据不足；未触发故障闭锁，但补丁说明遗漏与条件跳过守卫列入主管复核观察项。

## 观察项
- **G1-OBS-1**（review_required）：patched freeze manifest note omits changed file(s) present in its own hash list；哈希清单已列出该文件新哈希且当前文件匹配；补丁说明文本遗漏，需主管复核变更语义
- **G1-OBS-2**（review_required）：patched test files contain conditional skip guards (skipped=0 when DB present)；R6 test_summary skipped=0 且 DB 存在时执行；若补丁新增跳过条件则触及弱化红线，原始内容未留存，无法逐 hunk 判定，需主管复核
- **G1-OBS-3**（insufficient_evidence）：raw pre-patch source blobs are not retained in the workspace/git object store；只能完成清单级哈希差异和原始/补丁运行输出差异审计，无法重建逐行 hunk 差异
