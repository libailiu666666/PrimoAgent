# 数据源与依赖

## 一、数据集

| 数据集 | 内容 | 位置（主仓库） |
|---|---|---|
| Track A 主线 | 30 股池，2017–2026（测试 2022–2026 五折），Tiingo OHLCV + SEC 基本面 + SPY + VIX | `output/cache/tiingo/`、`output/data/` |
| Track B 新闻 | 8 股（AAPL/AMZN/BA/JNJ/META/NFLX/TSLA/WMT），统一新闻事件库 87,006 条原始事件 | `output/data/news/`、`output/expert_states/` |
| P7B 评价数据集 | 60 条（12 dev + 48 test）+ 12 合成注入 + 6 压力 = 66 输入 | `review/P7B_CODEX_AUDIT_V2/public/` |
| AI Safety 事件研究 | 独立支线原始数据（1.7G，未随包提供）；31 事件 / 6 案例 Event Study 已完成，但未形成稳定 Market Impact Prediction、未接入主线 | `data/ai_safety/`（主仓库） |

## 二、外部数据/模型依赖

| 依赖 | 用途 | 运行必需？ |
|---|---|---|
| DeepSeek API | LLM（旧原型 deepseek-chat；P7B deepseek-flash） | 仅旧原型/LLM 实验 |
| Tiingo API | OHLCV 行情 + 公司信息（有 Parquet 缓存可离线） | 数据采集 |
| Finnhub API | 新闻/财报/节假日 | 旧原型新闻采集 |
| Alpha Vantage / FRED | SPY 基准 / 宏观序列 | 回测基准 / 宏观诊断 |
| Firecrawl / Perplexity | 网页抓取/检索 | **已弃用** |
| Python 3.13（anaconda3） | 运行环境 | 无 venv |

## 三、数据限制

- News 旧 NLP 行缺文章级 ID 与时间戳（无 article-level provenance）。
- Track B 八股三路同时有效日期为**零**（844 个三路有效专家标的日，分布于 140 交易日）。
- 30 股池存在幸存者偏差；2026 为部分年度（截止 9-11）。

## 四、数据清单

完整数据获取/校验记录见主仓库 `docs/data/`（`DATA_INVENTORY.md`、`ACQUISITION_LOG.md`、`ACQUISITION_COMPLETION_AUDIT.md`、`ALPHA_VANTAGE_VALIDATION.md`）。

## 五、交付包数据边界

交付包**不含**：`data/`（1.7GB 原始数据）、`output/cache/`、`output/data/`、私有参考答案/逐样本评分（`review/*/private/`、`review/P7B_CODEX_FORMAL_EVALUATION/`、`review/P7B_GPT_REVIEW/`）。演示数据为从冻结产物提取的聚合/样例（见 `docs/DEMO.md`）。
