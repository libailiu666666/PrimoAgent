# 复现

## 一、离线演示复现（交付包内即可）

```bash
python finsentinel.py demo      # 生成 demo/index.html + 终端摘要
python finsentinel.py results   # 打印冻结结果
python finsentinel.py passport  # 查看样例 Decision Passport
python finsentinel.py news      # 新闻聚合历史成绩展示（非逐篇回放）
```

无需 API Key、无需大数据，读 `demo/data/` 冻结样例。

## 二、确定性主线完整复现（需完整冻结输入 + 数据缓存）

交付包只含冻结产物**小文件**（manifest/validation/schema/results.csv）与样例；完整复现需要主仓库内的冻结输入：

```
output/cache/tiingo/            # 主行情源本地缓存（Parquet，大体积，未随包）
output/aligned_evaluation/v1/    # 冻结对齐评价
output/dynamic_weights/v1/       # 冻结 W0–W3 权重
output/expert_states/            # 专家状态
output/regime_history/v1/        # regime 历史
output/fusion_experiments/p3_v1/{decision_logs,equity,fills}/
output/risk_experiments/p5b_v1/{decision_logs,equity,fills}/
```

命令：

```bash
python -m scripts.experiments.run_research_entry
# 可选：--bases b1,w0 --modes r0,r1 --folds 0,1 --cost-grid 10
```

产出 3510 份 Passport（15 策略 × 5 fold @10bps）+ 7 个回放案例，写入 `output/decision_passports/v1/`（已有产物则拒绝覆盖）。

## 三、LLM 新闻实验复现（需 API + 授权）

```bash
# 需 DEEPSEEK_API_KEY / OPENAI_API_KEY + BASE_URL，付费调用，GPT 授权
python scripts/experiments/run_p7b5b_formal.py
```

- 严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48（N3−N2 +4.17pp、McNemar p=0.5，未确证增量）；P7B.6D 重跑口径见 `reports/PRIMOAGENT_P7B_6D_FAILURE_RECOVERY_REPORT.md`。修复后框架已重跑（66/66），「四臂 0/48」仅属 P7B.5B 历史阶段。
- 请求隔离事实：OS 权限隔离未部署（`os_isolation_status="blocked"`），不伪造 passed。

## 四、测试复现（区分三档，勿混用）

```bash
# 交付包轻量测试（7 项，无需大体积冻结输入/API；需先 pip install pytest）
python -m pytest tests/test_delivery_smoke.py -q

# 交付包全 tests/ 目录：仅收集 493 项，多数要求未随包冻结产物，不是 493 passed
python -m pytest -q --import-mode=importlib

# 主仓库历史全量：486 passed（P7B.6D 口径，需完整冻结输入与数据缓存）
python -m pytest -q --import-mode=importlib
```

> 说明：`pytest` 为测试依赖，`requirements.txt` 未强制列出；`--import-mode=importlib` 规避跨目录同名测试模块；`pytest.ini` 已 `norecursedirs = output`，防止归档 `*_test.py` 被误收集。「486 passed」为主仓库历史报告值，不借用为交付包独立成绩。

## 五、复现边界与事实

- **输入 hash 门**：`test_samples.jsonl` 与 `security_inputs.jsonl` 的 SHA-256 与 `manifest.json` 冻结值一致，无输入漂移。
- **失败现场保留**：`p7b6d_test/`（首次运行 aborted + failure_record.json + 崩溃日志）原样保留，不覆盖。
- **冻结提示词/契约**：不修改提示词、max_tokens、HTML 实体、逐字匹配、参考标签。
- **不重跑正式实验**：交付为集成/打包/验收，不启动新实验、不修改冻结结果。
- **冻结输入交接条件（不保证 API 重采再现同一快照）**：交付包**未随附**完整冻结输入与数据缓存。重新调用 Tiingo/Finnhub/Alpha Vantage 等行情/新闻 API **不能保证**复现与旧冻结输入逐字节一致的快照（行情源更新、历史修正、新闻库增删均可能导致漂移）。要取得**同一冻结快照**，需向项目组（指导教师/主仓库持有者）**直接交接**主仓库内的 `output/cache/`、`output/data/` 及冻结 `output/*/` 产物；本包不提供可独立重新下载同一快照的地址。聚合演示（demo/results/news/passport）不受此影响。
