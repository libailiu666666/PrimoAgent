# PrimoAgent D1：AI 安全历史新闻恢复与免费数据采集工具

本目录包含完全独立于主线业务代码（`trading_engine/`、`integration/`、`ai_safety_engine/`、`dashboard/`、`src/`）的 D1 阶段免费数据恢复、审计与采集脚本。

## 原则与合规边界

- **零费用**：仅使用本地已有历史快照与免费公开网页/开放接口（0 付费 API，不读取或使用任何付费 API Key）。
- **合规抓取**：严格遵守 `robots.txt`、SEC Fair Access `User-Agent`、分域名限流、HTTP 429 指数退避与本地缓存；绝不绕过验证码、付费墙或登录墙。
- **只读保护**：绝不修改 `data/ai_safety/`、`output/data/news/`、`output/cache/tiingo/` 或任何历史科研冻结产物；全部输出独立写入 `data/ai_safety_news_d1/`。
- **标签物理隔离**：交易新闻输入（`gold_news_recovered.parquet`、`ai_safety_news_pit_eligible.parquet`）严禁包含 Gold 人工风险等级、事件类型、`asof_facts` 或未来收益；研究标签独立存于 `processed/research_labels.parquet`。
- **严格 PIT**：直接调用 `c88532d` 主线 `trading_engine.risk_validation.audit_input_news_timing` 执行逐条校验，遵守 Gold v1 日级保守次交易日可用协议。

## 脚本清单与运行命令

在仓库根目录执行：

```powershell
# 一键按顺序执行全部阶段（支持本地 HTTP 缓存与断点续传）
python tools/ai_safety_news_d1/run_all_d1.py

# 或分阶段单独运行
python tools/ai_safety_news_d1/phase1_inventory.py
python tools/ai_safety_news_d1/phase2_recover_gold.py
python tools/ai_safety_news_d1/phase3_uncertain.py
python tools/ai_safety_news_d1/phase4_remine_stage0.py
python tools/ai_safety_news_d1/phase5_external_sources.py
python tools/ai_safety_news_d1/phase6_build_datasets.py
```

## 输出目录结构（`data/ai_safety_news_d1/`）

- `raw/`：本地 HTTP 响应缓存（`http_cache/`）与免费公开接口原始快照（如 `nhtsa_adas_recalls.json`）。
- `evidence/`：31 条 Gold 事件逐条新闻恢复汇总 JSON（`gold_31_recovery_summary.json`）。
- `processed/`：
  - `gold_news_recovered.parquet`：恢复的 31 条 Gold 事件历史真实新闻（交易安全字段）。
  - `ai_safety_news_pit_eligible.parquet`：去重且通过 T6.5.1 PIT 校验的 A/B 级新闻候选库。
  - `ordinary_news_controls.parquet`：同公司同期普通新闻与自然连续新闻流对照库。
  - `research_labels.parquet`：物理隔离的研究标签表（禁止作为交易新闻输入）。
- `candidates/`：
  - `uncertain_recovery_candidates.jsonl`：53 条 uncertain 候选的新增证据与人工复核线索（绝不自动升格 Gold）。
  - `new_event_candidates.jsonl`：Stage0 22,106 条重挖与免费外部渠道合并去重后的新事件候选。
- `rejected/`：`rejected_news.jsonl`（未通过证据等级、时间校验或去重淘汰的记录及原因）。
- `manifests/`：`manifest.json`（全量交付文件 SHA256、数量、许可与版本清单）及各阶段统计 JSON。
- `reports/`：`D1_DATA_INVENTORY.md`、`D1_GOLD_NEWS_RECOVERY.md`、`D1_UNCERTAIN_RECOVERY_REPORT.md`、`D1_EXTERNAL_SOURCE_REPORT.md`、`D1_PIT_AUDIT.md`、`D1_FINAL_REPORT.md`。
