# PrimoAgent P7A — 可信新闻数据与 LLM News Agent 前置建设报告

- 日期：2026-12-10（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 前置：P6（系统集成 + Decision Passport，已通过 GPT 审核）
- 性质：**只读审计 + 新增独立证据层**。审计原始新闻/申报数据实际规模与质量，判断可信新闻证据子集可行性，设计 LLM News Agent 接口与安全约束，并实现 `src/news_evidence/` 证据层与测试。**未修改任何冻结模块/实验结果，未下载新数据，未调整量化策略参数，未调用外部付费 LLM，未伪造模型分析结果，未运行新组合回测，未执行 Git commit/push。**
- 对应 P7A 规范 Section 1–8。

> 本文区分「事实」（可从产物复算）与「推断」（基于事实的方向性判断）。Mock 输出一律标注 `mock-*`，不构成真实模型效果。

---

## 0. 结论速览（事实）

| 项 | 结果 |
|---|---|
| 原始新闻来源审计 | Finnhub 30 股 / Alpha Vantage 8 股 / SEC 30 股 / 电话会议文本 4 类，全部逐源核对 |
| 统一 PIT 表 | `news_events.parquet` 87,006 行；去重主表 `news_events_primary.parquet` 86,918 行 |
| 文章级 PIT 结论 | **部分成立**：SEC 申报（3,269，Tier A，2015–2026）+ Finnhub（83,649，2025-09 起，Tier B/C）有文章级 ID 与时间；**无正文文本**（仅有 ~145–475 字符摘要） |
| 可信证据子集 | strict（Tier A）3,269 条；limited（Tier A+B）**19,062 条**（其中 14,417 条含文本） |
| 关键缺口 | Alpha Vantage（6,402 条，2023–2024，文本最丰富）**未并入统一表**；Finnhub 为滚动 12 月快照（2025-09-18 起）；旧 News 专家无文章级 ID/时间戳 |
| LLM News Agent 接口 | `NewsEvidenceRecord` + `LLMNewsAnalysis` 契约 + abstain 规则 + 泄漏控制 + mock（标注 `mock-*`） |
| 新增源码/测试 | `src/news_evidence/`（5 文件）+ `tests/news_evidence/`（3 文件，20 项） |
| 全量测试 | **305 passed**（285 既有无回归 + 20 新增） |

---

## 1. 恢复相关上下文（P7A Section 1）

### 1.1 两条 News 谱系（事实）

| 谱系 | 来源 | 证据粒度 | 是否文章级 PIT |
|---|---|---|---|
| **旧 LLM NLP 谱系** | `output/csv/daily_analysis_*.csv`（旧 LangGraph News Intelligence Agent，deepseek LLM）→ `news_nlp_trend_direction_v2` | **日期级聚合**（`trend_direction` ∈ {-2..2}），`news.py` docstring 明确「no saved source-article IDs or timestamps」 | **否** |
| **新确定性 PIT 谱系** | `src/news/schema.py` + `scripts/data/build_news_dataset.py` → `output/data/news/news_events*.parquet` | **文章级**（`id`/`raw_hash`/`published_at`/`available_at`/`url`） | 部分（见 §2/§3） |

- 冻结的 News 专家状态（`expert_states`：844 标的日 / 140 交易日，2025-01-02—2025-07-08 与 2026-03-23—2026-04-09）**来自旧 LLM NLP 谱系**（Gate 3B §「已披露限制」原文：「News 缺原始文章 IDs、发布时间和当时生成版本」）。
- 新确定性 PIT 表（`news_events.parquet`）是**另一条独立谱系**，与冻结 News 专家状态之间**没有 article→signal 的连接**：旧信号是日期级 NLP 分数，新表是文章级事件。
- 因此 P7A 的「LLM News Agent」必须基于**新文章级证据层**（`src/news_evidence/`），而非复用到旧日期级 NLP 分数上；两者不可混用（与 Gate 3B 对 `output/experts/expert_signals.parquet` 的处置一致）。

### 1.2 旧 News Agent 代码现状（事实）

- `src/agents/news_intelligence_agent.py`：旧 LangGraph 节点，流程 = 取 Finnhub 新闻 → 随机抽样 → `assess_significance`（LLM）→ `scrape_article_content`（Firecrawl 抓全文）→ `extract_nlp_features`（LLM，7 维整数分数）。**随机抽样 + 依赖网络抓取 + 无文章级落盘**，与确定性主线不可通约。
- `src/experts/news.py`：仅把旧 CSV 里的 `trend_direction` 取符号并做保守 T+1 日期移位，`evidence_ids=[f"nlp_features:{sym}:{date}"]`——**无文章级证据**。
- 确定性主线 `src/fusion/` 全目录 grep 无任何 `news/News/llm/LLM` 引用（P2/P3/P5B/P6 只用 Technical + Fundamental 两专家，已在前序报告确认）。

---

## 2. 原始新闻数据审计（P7A Section 2）

### 2.1 逐来源实际规模与质量（事实）

| 来源 | 标的 | 原始行数 | 时间窗（published） | 文章级 ID | 标题 | 摘要/正文 | 作者 | 发布时区 | URL |
|---|---|---|---|---|---|---|---|---|---|
| **Finnhub** | 30（Track A 全部） | 83,737 | 2025-09-18 → 2026-09-13 | Finnhub `id`（64,819 唯一，跨标的共享 18,918） | `headline` | `summary`（96.9% 非空，均值 203 / 中位 145 字符） | 无 | UTC | 有 |
| **Alpha Vantage** | 8（Track B 全部） | 6,402 | 2023-01-02 → 2025-01-31 | 无稳定独立 ID（仅 url+title 组合） | `title` | `summary`（100% 非空，均值 475 字符）+ `topics_json` + 情绪分 | 有（100%） | UTC | 有 |
| **SEC EDGAR** | 30 | 80,512（原始 submissions，含 form-4 内幕交易 + 424B2/FWP 银行招债垃圾） | 2015 → 2026 | `accession_no`（稳定） | 合成标题（`{sym} filed 8-K`） | **无**（summary 恒空） | 无 | US Eastern→UTC | 有（主文档） |
| **电话会议文本** | 8 | 425 段 | 仅 2025Q1 | 无 | `title` | `content`（**唯一有正文**） | 有（speaker） | — | 无 |

### 2.2 统一表逐项核验（事实）

`news_events_primary.parquet`（去重主表，86,918 行）：

- **provider**：`finnhub` 83,649 + `sec` 3,269。**`alpha_vantage` 不在统一表内**（未合并）。
- **source_quality**：Tier A(3)=3,269（全为 SEC）、Tier B(2)=15,793、Tier C(1)=67,856。Tier A+B 覆盖率 21.9%，Tier A 3.8%。
- **event_type**：`other` 59,069 主导；`earnings` 8,157、`filing` 3,269、`merger_acquisition` 2,733、`dividend_capital_return` 2,632、`analyst_rating` 2,377、`management_change` 2,016、`macro` 1,711、`guidance` 1,403、`product` 1,224、`financing` 1,147、`lawsuit_regulation` 970、**`cybersecurity` 210**。
- **字段完整性**：`published_at`/`available_at` 完整度 100%、tz-aware UTC 100%；`available_at ≥ published_at` 违规 0；`url`/`source` 空 0；`id` 空 0。
- **retrieved_at**：全部 = 2026-09-14T03:31:54Z（**单次快照**，审计用，不进决策）。
- **SEC 去重后 form 拆分**：8-K 2,486、10-Q 590、10-K 193。

### 2.3 三个关键缺口（事实，构成后续 blocker）

1. **Alpha Vantage（2023–2024，文本最丰富）未并入统一表**。它是唯一同时具备「作者 + 摘要 + 情绪 + 主题 + 发布时间」的文章级来源，但只存在于 `output/data/alpha_vantage/news/*.parquet` 原始文件，`build_news_dataset.py` 的合并链未纳入它（统一表 provider 仅 finnhub+sec）。→ 2023–2024 的新闻证据在统一表内**只有 SEC 申报，无新闻正文**。
2. **Finnhub 是滚动 12 个月快照**（2025-09-18 起）。旧 News 专家状态所依赖的 2025 H1 新闻**已不在当前统一表内**（被 2026-09-14 的滚动刷新覆盖）。即「当年可得快照」与「当前下载快照」不一致，正是 P7A 规范警告的「不能用当前下载快照冒充当年真实可得」。
3. **无文章正文文本**。统一表内唯一文本是 Finnhub 短摘要（~145 字符）；SEC 恒空；电话会议文本（唯一正文）仅 425 段/2025Q1/8 股。→ 基于正文的语义分析在 2022–2026 主研究区间**不可行**。

---

## 3. 可信新闻证据子集（P7A Section 3）

### 3.1 证据层定义（事实）

`src/news_evidence/` 在冻结 `news_events_primary.parquet` 之上投影出文章级 `NewsEvidenceRecord` 契约，按 source_quality 阈值分两档：

| 档位 | 规则 | 规模 | 含文本 | 组成 |
|---|---|---|---|---|
| **strict**（严格文章级 PIT） | source_quality ≥ 3（Tier A） | **3,269** | 0 | 全为 SEC EDGAR（8-K/10-Q/10-K） |
| **limited**（受限文章级 PIT） | source_quality ≥ 2（Tier A+B） | **19,062** | 14,417 | SEC 3,269 + Finnhub Tier B 15,793 |

- **evidence_id 唯一且确定**：`sha256(article_id | ticker)[:16]`。同一篇文章（如一条 Finnhub 故事同时标注多只股票）对每家公司各生成一条证据记录，故 record 级 ID 绑定 (文章, 公司)。article_id 用冻结表的完整 `raw_hash`（256-bit，故事级无碰撞）。
- **NA 不伪造**：SEC 无正文 → `has_body=false`、`summary=""`，测试锁定不编造文本。

### 3.2 覆盖统计（事实，来自 `output/news_evidence/v1/*/manifest.json`）

- **strict**：3,269 条，30 股全覆盖，2015–2026 各年 29–412 条（实质是季度 10-Q/10-K + 偶发 8-K），**无任何文本**。
- **limited** 按年（`by_year`）：

| 年份 | 条数 | 年份 | 条数 |
|---|---|---|---|
| 2015–2024（合计） | 2,442（仅 SEC，~29–412/年） | 2025 | 4,211 |
| 2026 | 12,409 | — | — |

- **Track B 8 股**（八股池）：limited 档 `track_b8_all8_symbols_days = 28`、`track_b8_days_with_any_news = 683`（共 2,510 交易日）。八股同时有 Tier A/B 新闻的交易日仅 28 天，集中在 2025-09 之后的 Finnhub 窗口。
- **News × Technical/Fundamental 交集**：冻结 `expert_states` 已给 844 标的日（140 交易日）三路同时有效；但该「News」是**旧日期级 NLP**，与本文新文章级证据层**不构成同一交集**。文章级证据层与 Technical/Fundamental 的三路交集需在后续（补足共同窗口后）重新计算，本轮不做（见 §6）。

### 3.3 子集可行性判定（事实 + 推断）

- **可构建**：文章级 ID + 可验证发布时间 + 保守可用时间 + 公司映射 + 去重/版本记录，上述要求对 SEC 与 Finnhub（2025-09 后窗口）成立；`validate()` 校验 0 问题。
- **不可覆盖**：2022–2025 上半年的**新闻正文**证据不存在（SEC 无文本、Finnhub 快照不含该窗口、Alpha Vantage 未合并）。
- **结论（推断）**：本轮可交付**证据接口 + 契约 + 子集**，但**不能**支撑 2022–2026 全区间历史 LLM News Agent 回测。诚实的可用研究窗口是 **SEC 申报（全区间，但仅元数据/URL）** 与 **Finnhub 声誉源（2025-09 起，仅短摘要）** 两条，正文级语义分析需先补齐 Alpha Vantage 合并与正文抓取前置。

---

## 4. LLM News Agent 接口（P7A Section 4）

### 4.1 结构化语义分析契约（事实）

输出 `LLMNewsAnalysis`（字段见 `src/news_evidence/schema.py::ANALYSIS_COLUMNS`）：

| 字段 | 语义 |
|---|---|
| `article_id` / `evidence_id` | 回溯到输入证据文章 / 证据记录 |
| `company` | 标的（ticker 大写） |
| `event_type` / `impact_direction` | 事件类型 / 影响方向（positive/negative/neutral/mixed，闭集） |
| `risk_category` | 风险类别（闭集，含 `cybersecurity`/`lawsuit_regulation`/`fraud_accounting` 等，见 §7） |
| `evidence_spans` | **逐条引用的输入原文子串**（强制证据引用） |
| `uncertainty` | [0,1] |
| `abstain` / `abstain_reason` | 弃权标记 + 原因 |
| `feature_as_of` | = 文章 `available_at`（信息可知时刻） |
| `model_version` / `prompt_version` / `analysis_generated_at` | 模型/提示词版本与分析生成时刻 |

**边界（硬约束）**：LLM 只做「新闻证据理解 + 结构化分析」，**不输出** BUY/SELL、仓位、风险预算、执行订单。这些字段在契约里根本不存在。

### 4.2 abstain 规则（事实）

确定性前置（`abstain_reason`，语义无关，进 LLM 前即判定）：

- `insufficient_evidence_no_text`：无正文/摘要（如 SEC 申报）→ 直接弃权，不编造。
- `instruction_like_content`：新闻文本含 `ignore previous`/`system prompt`/`as an ai` 等指令式内容 → **安全弃权**（新闻是**不可信数据**，绝不把新闻里的指令当系统指令执行）。
- `entity_mismatch`：LLM 级弃权类别（需语义理解，不在确定性子串判断内——新闻标题通常写公司名而非 ticker 符号）。

### 4.3 安全约束（事实，写入 `interface.py` docstring + 测试锁定）

1. 新闻文本是不可信数据，指令式内容只作为待分析对象，不作为要遵循的指令。
2. **仅证据内提取**：只从给定 `NewsEvidenceRecord.text()` 得出结论，不引入外部事实、不检索、不调用工具、不凭模型记忆补充未来信息。
3. **强制引用**：非弃权分析必须至少一条 `evidence_span` 且为输入原文**逐字子串**（`validate_analysis` 校验）。
4. 区分「文章可得时刻（`feature_as_of`）」与「模型分析时刻（`analysis_generated_at`）」，历史回填分析 ≠ 当年真实预测。

---

## 5. 历史 LLM 泄漏问题（P7A Section 5）

### 5.1 问题本质（事实 + 推断）

即使文章本身 PIT（`available_at ≤ signal_time`），**LLM 仍可能通过预训练知道该事件之后的走势**。限制输入时间戳只能证明「数据在 T 时点可得」，**不能证明「模型在 T 时点的知识状态」**。历史新闻回填分析本质是「用 2026 年的模型读 2023 年的文章」，无法等同于 2023 年做出的预测。

### 5.2 本轮控制措施（事实，仅记录与设计，不宣称已消除泄漏）

| 控制 | 状态 |
|---|---|
| 仅从给定证据提取，禁外部检索/工具调用/外部事实 | 契约约束（§4.3） |
| 强制证据引用（逐字子串） | 契约 + `validate_analysis` 校验 |
| 事后信息/无据推断检查 | 接口预留 `evidence_spans` 溯源，未实现自动判定（需真实模型） |
| 区分文章可得时刻 vs 模型分析时刻 | `feature_as_of` vs `analysis_generated_at` 字段分离 |
| 历史回填 ≠ 当年真实预测 | 报告明确声明 |
| **本轮不调用外部付费 LLM、不伪造模型输出** | 硬约束；仅 mock（`mock-*`）走契约 |

### 5.3 结论（推断）

历史 LLM 泄漏**无法用时间戳限制彻底消除**，只能靠「仅证据内 + 强制引用 + 弃权」把无据推断降到可审计。真正的时序因果结论需要**前瞻性**运行（在事件发生时真实调用 LLM），本仓库当前无此条件。

---

## 6. 与当前框架的衔接（P7A Section 6）

### 6.1 衔接点（事实，设计层面，本轮不接生产融合）

| 组件 | 衔接方式 |
|---|---|
| Structured Expert Interface（`ExpertSignal`） | 未来把 `LLMNewsAnalysis` 聚合成逐日新闻信号，方向取 `impact_direction` 符号，`evidence_ids` 指向 `evidence_id`；与 `news_nlp_trend_direction_v2`（旧日期级）**并存但不同版本**，不覆盖 |
| ExpertState | 复用 `feature_as_of ≤ signal_generated_at` 因果不变量；文章级 `available_at` 作为 `feature_as_of` |
| PIT 数据层 | `query_events`（`src/news/schema.py`）是唯一读口；证据层只读冻结主表投影 |
| Fusion | **不改** W0–W3；LLM News 作为第三专家接入前需先解决「谁更优 vs 都差」的相对差问题（两专家限制，见 RESEARCH_RESULTS_SUMMARY §2.3） |
| Decision Passport | 未来把 `LLMNewsAnalysis` 的 `evidence_id`/`model_version`/`prompt_version` 记入 decision_body，实现「哪个模型/提示词、基于哪篇文章、何时」可审计 |

### 6.2 后续 LLM 实验最小范围 + 成本（提议，本轮不实现）

- **对照**：no-News vs rule/NLP News vs LLM News，三者在**同一股票池、同一日期、同一新闻输入、同一执行协议、同一成本档**下比较。
- **前置（缺一不可）**：① 补足 Track B 共同覆盖窗口；② 合并 Alpha Vantage 并补齐文章级 ID/时间戳来源证明；③ 补齐正文（或明确用「标题+摘要」降级语义分析）；④ 固定 `available=false` 语义与成熟时间边界。
- **成本**：LLM 逐文章语义分析的费用与调用量在确定股票池/窗口后估算，本轮不报价、不调用。

---

## 7. 安全研究方向衔接（P7A Section 7）

### 7.1 原立项材料（事实）

- 仓库内仅 `docs/reports/PrimoAgent_大创项目发展方向建议_对话整理.docx` 等对话整理文档，**无正式立项书/申报书**。「金融网络安全态势感知」正式审批材料需**人工确认**后补齐（与 RESEARCH_RESULTS_SUMMARY §3.3 一致）。

### 7.2 两条研究方向的差异（事实）

| 维度 | 原「金融网络安全态势感知」 | 当前「可信金融决策 + 多专家协作」 |
|---|---|---|
| 对象 | 网络攻击/威胁态势 | 多专家信号融合 + 风险优化 + 决策审计 |
| 方法 | 威胁情报/态势评估 | PIT 数据层 + 确定性融合 + Decision Passport |
| 关系 | 立项材料缺失，待人工确认 | 主线，进行中（P0–P6 已交付） |

### 7.3 新闻证据接口对安全事件识别的支撑（事实 + 推断）

- 契约 `risk_category` 闭集已含 `cybersecurity`/`lawsuit_regulation`/`fraud_accounting`，`event_type` 分类器（`src/news/schema.py`）已含 `cybersecurity` 关键词规则（hack/breach/ransomware/data leak）。
- 证据层「文章级 ID + 发布时间 + URL + 原文引用」天然满足「安全事件识别 + 证据可追溯」的要求。
- **本轮不恢复** AI Safety 市场预测、不扩展其 31 事件数据集、不把事件研究结论当可交易信号（保持独立）。

---

## 8. 输出与测试（P7A Section 8）

### 8.1 新增文件（事实）

**源码**（`src/news_evidence/`，5 文件）：

| 文件 | 内容 |
|---|---|
| `schema.py` | `NewsEvidenceRecord` + `LLMNewsAnalysis` 契约、`EvidenceSpan`、闭集常量、`make_evidence_id` |
| `subset.py` | `build_trusted_subset`（strict/limited）、`coverage_stats`、`manifest`、`write_subset` |
| `interface.py` | `abstain_reason`、`mock_analysis`（标注 `mock-*`）、`validate_analysis`、`analyses_to_frame` |
| `validate.py` | 证据子集校验（PIT 顺序、ID 唯一、时区、质量区间、公司映射） |
| `__init__.py` | 导出 |

**测试**（`tests/news_evidence/`，3 文件，20 项）：

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `test_schema.py` | 9 | evidence_id 确定性/唯一、PIT 顺序拒绝、naive 时区拒绝、has_body、abstain 一致性、闭集、uncertainty 范围 |
| `test_interface.py` | 7 | abstain 触发（no_text/instruction/entity-LLM级）、mock 弃权/引用逐字子串、validate 捕获坏 span/公司不匹配 |
| `test_subset.py` | 4 | limited=Tier A+B、strict=Tier A、coverage 结构、Track B ⊆ Track A |

**脚本**：`scripts/experiments/run_news_evidence.py`（构建产物）、`scripts/diagnostics/p7a_news_audit.py`、`p7a_news_quality.py`（审计，只读）。

**产物**（`output/news_evidence/v1/`）：

- `strict/{evidence.parquet, manifest.json, validation.json}`（3,269 条）
- `limited/{evidence.parquet, manifest.json, validation.json}`（19,062 条，14,417 含文本）
- `schema.json`、`mock_analysis_sample.parquet`（24 条，8 弃权）、`mock_analysis_summary.json`（标注 mock）
- `output/diagnostics/p7a_news_audit.json`、`p7a_news_quality.json`（审计快照）

### 8.2 全量测试（事实）

`python -m pytest tests --import-mode=importlib -q` → **305 passed**（86s）。285 既有测试无回归，20 新增全通过。

### 8.3 复现命令（事实）

```bash
python -m scripts.diagnostics.p7a_news_audit      # 只读审计 → output/diagnostics/
python -m scripts.experiments.run_news_evidence   # 构建证据层产物 → output/news_evidence/v1/
python -m pytest tests/news_evidence --import-mode=importlib -q
```

### 8.4 阻塞项（事实）

1. **Alpha Vantage 未合并**：2023–2024 最丰富新闻文本游离在统一表外，需重新走归一化/去重/PIT 校验并入（涉及对 `build_news_dataset.py` 的扩展，属冻结代码之外的**新增**，本轮未动）。
2. **Finnhub 滚动快照**：2025-09 之前的新闻正文不可恢复（旧 2025 H1 新闻已被滚动刷新覆盖）。
3. **无正文文本**：LLM 语义分析只能降级到「标题+短摘要」；正文抓取需网络（历史模式禁止）且涉及 Firecrawl 付费/网络，本轮明确不做。
4. **历史 LLM 泄漏**：时间戳限制无法消除，需前瞻运行（无此条件）。

---

## 9. 最终汇报（P7A Section 8 汇总）

1. **逐源审计**：Finnhub 83,737（30 股，2025-09 起，短摘要）、Alpha Vantage 6,402（8 股，2023–2024，文本最丰富但**未并入统一表**）、SEC 3,269 入表（8-K/10-Q/10-K，无文本）、电话会议 425 段（仅 2025Q1，唯一有正文）。
2. **文章级 PIT**：SEC（Tier A，全区间）+ Finnhub（Tier B/C，2025-09 起）有文章级 ID 与可验证时间；`available_at ≥ published_at` 违规 0、时区 UTC 100%、URL 100%。
3. **可信证据子集**：strict 3,269 / limited 19,062（14,417 含文本），evidence_id 确定唯一，校验 0 问题，覆盖统计落盘 manifest。
4. **LLM News Agent 接口**：证据进、结构化语义分析出，无仓位/风险/订单；abstain（no_text/instruction/entity）、强制原文引用、新闻不可信数据约束。
5. **历史泄漏**：时间戳不可消除，靠「仅证据内 + 强制引用 + 弃权」降到可审计；本轮不调用付费 LLM、不伪造，仅 mock。
6. **衔接**：与 ExpertSignal/ExpertState/PIT/Fusion/Passport 的接入点已设计，W0–W3 不变，本轮不接生产融合、不回测。
7. **安全方向**：立项材料仍缺失待人工确认；`risk_category` 已含网络安全/诉讼监管/财务舞弊，证据链支持安全事件识别与追溯；AI Safety 31 事件保持独立不恢复。
8. **测试**：305 passed，无回归。
9. **新增文件**：`src/news_evidence/`（5）、`tests/news_evidence/`（3）、`scripts/experiments/run_news_evidence.py`（1）、`scripts/diagnostics/p7a_news_*.py`（2）、`docs/plans/PRIMOAGENT_P7A_NEWS_LLM_FEASIBILITY_REPORT.md`（1）。
10. **阻塞项**：Alpha Vantage 未合并、Finnhub 滚动快照、无正文文本、历史 LLM 泄漏——均为**数据/方法前置**，非技术实现阻塞。

**本轮可信新闻数据审计、证据子集构建与 LLM News Agent 接口设计已完成，未修改冻结模块、未下载数据、未调参、未调用付费 LLM、未伪造模型结果、未回测、未执行 Git 写操作。停止，等待 GPT 审核。**
