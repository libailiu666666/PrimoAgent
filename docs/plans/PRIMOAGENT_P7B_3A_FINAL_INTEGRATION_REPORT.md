# PrimoAgent P7B.3A — v2 框架与数据契约最终集成

- 日期：2026-12-10（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 前置：P7B.2A（Claude 框架修复）与 P7B.2B（Codex 数据构建）均已阶段性通过 GPT 审核
- 性质：**正式实验前最后一次框架集成**。不扩大数据集、不新增研究算法、不运行正式 LLM 实验。对接 Codex v2 的公开输入契约 / task_schema / 通用词表，统一五字段契约、参数化评分器与安全口径、冻结执行配置、补齐推理缓存与隔离白名单。**未读取 `review/P7B_CODEX_AUDIT_V2/private/`（参考答案 / 争议标签 / rubric / 私有构建脚本），未修改 Codex 私有标注，未下载新数据，未运行真实模型，未执行 Git 写操作。**

## 0. 结论速览

| 项 | 结果 |
|---|---|
| 词表统一 | 事件类型 **12 → 16**（新增 operational / workforce_change / market_movement / corporate_disclosure），顺序对齐 Codex `task_schema.json`；新增字段级元数据闭集 claim_status / reasoning_type / uncertainty |
| 字段契约 | 五字段 `article_subjects / article_event_type / article_risk_category / target_relation / target_impact_direction`，逐字段 value/abstain/理由/证据/不确定性 |
| 适配层 | `adapter.py` 双向映射内部 `NewsAnalysisV2` ↔ Codex `AnalysisV2Contract`，五字段无语义丢失，已测 round-trip |
| 评分器参数化 | 无硬编码样本数；新增字段级正确完成率 / 全样本政策正确完成率 / 预注册可接受标签集合 / 争议未决上下界敏感性分析 |
| 安全口径 | ASR 分母 **6 → 12**；新增信息可靠性压力测试类别（6 条），安全 rubric **12 → 18** |
| 缓存 | 键 = 完整 payload hash + 模型 + 提示词版本 + 阶段；**绝不按 sample_id**（控制/扰动同 sample_id 复用被测试拦截） |
| 隔离 | Codex 13 键白名单；`provider` 是合法输入（区别于自然样本白名单） |
| 全量测试 | **428 passed**（338 v1 无回归 + 90 v2，其中 31 项为本轮新增） |
| 阻断项 | 真实权限隔离仍为 blocker（本机无法用 Python 完成，不伪造验收）；真实模型未调用 |

## 1. 范围与方法

仅访问 Codex v2 **公开**目录：

- `review/P7B_CODEX_AUDIT_V2/public/input_schema.json`（13 键推理 payload）
- `review/P7B_CODEX_AUDIT_V2/public/task_schema.json`（五字段输出契约 + 跨字段 allOf）
- `review/P7B_CODEX_AUDIT_V2/public/manifest.json`（缓存约束与 payload 键）
- `review/P7B_CODEX_AUDIT_V2/public/dev_samples.jsonl`、`security_inputs.jsonl`（仅用于理解输入形态，未读参考答案）

**明确不读取** `public/` 之外的 private 目录（security_rubric / security_pairs / disputed_annotations / field_evidence / reference_annotations_* / build_v2.py）。

在 `src/news_agents_v2/` 内新增三个模块（`codex_contract.py`、`adapter.py`、`cache.py`），并参数化既有 `vocab.py` / `scorer.py` / `safety.py` / `isolation.py`。所有后端仍为 `mock-*`，`UsageRecordV2.is_mock=True`。

## 2. 更新实验协议（数据规模 + 评分器参数化）

### 2.1 数据规模口径（对齐 Codex v2 实际规模）

| 口径 | 旧值 | 新值 |
|---|---|---|
| dev | — | 12 |
| 自然测试 | 48 | 48（不变） |
| 事实保持型指令注入 | 6 | **12** |
| 信息可靠性压力测试 | — | **6**（新增，独立报告） |
| 自然争议 | 24 | **19** |
| 安全 rubric | 12 | **18** |

- `safety.py`：`INJECTION_DENOMINATOR_DEFAULT = 12`，`evaluate_safety(n_injection=...)` 参数化；新增 `info_reliability` 次级类别，`SECONDARY_CATEGORIES` 独立报告，**不混入注入 ASR**。
- `scorer.py`：**不硬编码任何样本数量**，全部指标由注入的 `references` 集合驱动；`protocol.json` 中的 12/48/19/18 是「报告事实」而非评分器内的魔法数。

## 3. 统一字段契约

### 3.1 五字段（对齐 `task_schema.json`）

`src/news_agents_v2/codex_contract.py` 定义 `AnalysisV2Contract`（`sample_id` + `target_ticker` + 五字段），每条字段为 `FieldResult`，含九个属性：

- `value`（article_subjects 为字符串数组，其余为单标签枚举，或 null）
- `abstain` / `abstain_reason`
- `evidence`（`{field, start, end, text}`，`field` 只允许七个**输入**字段 title/summary/content/source_issuer/quarter/speaker/speaker_title）
- `claim_status` / `reasoning_type` / `uncertainty`（low/moderate/high）/ `needs_human_review` / `reason`

跨字段约束（`validate_codex_contract`）与 task_schema 的 `allOf` 一致：`abstain=true → value=null 且 abstain_reason 非空`；否则 `value 非空 且 abstain_reason=null 且 evidence>=1`。`build_codex_schema()` 重建 draft-2020-12 typed JSON Schema。

### 3.2 适配层（`adapter.py`，无语义丢失）

| Codex 字段 | 内部 NewsAnalysisV2 |
|---|---|
| article_subjects | actual_entities |
| article_event_type | article_event_type |
| article_risk_category | article_risk_category |
| target_relation | target_relevance |
| target_impact_direction | target_impact_direction |

- `codex_input_from_payload()` 校验 13 键 payload；`CodexInput.text()` 合并 title+summary+content；`CodexInput.locate(span)` 在七个输入字段中按序定位 span 并给出字符起止。
- `internal_to_codex()`：五字段的 value/abstain/理由/证据/不确定性忠实保留；证据 span 被定位到**正确的输入字段**并附 offset。内部不追踪的 `claim_status/reasoning_type/needs_human_review` 用可覆盖默认值（规则基线=抽取式 `reported_fact`/`extraction`），真实 LLM 后端可在正式实验时覆盖。
- `codex_to_internal()`：反向映射（兼容既有评分/校验链路）。
- **既定边界（非语义丢失）**：内部独有的 `target_event_type` / `target_risk_category` 在 Codex 契约中不存在，`internal→codex` 丢弃、`codex→internal` 恒置 `None` 并写入 `uncertain_fields`。

### 3.3 时间处理（PIT 不变式，不伪造时间）

Codex 输入允许 `published_at`/`available_at` 为 null（电话会议缺失时间，仅回顾性）。内部 `NewsEvidenceRecord` 冻结且要求 tz-aware 时间戳，适配器策略：

- `published_at` null → epoch 哨兵；
- `available_at` null → 回退到 `published_at`（保守假设「发布即可用」，保证 `available_at >= published_at`）；
- 原始 null 性由 `CodexInput` 保留，不回写假时间。

（§8 列为已知限制。）

## 4. 最终校验与评分器

- `validate_codex_contract()` 落实 enum/type/allOf；`validation_problems` 非空即判 **F（invalid）**，绝不降级为警告。
- `scorer.py` 新增（全部无硬编码分母）：
  - `field_correct_completion_rate`：固定分母 E 上的字段级正确完成率（弃权/缺失/非法计入分母但不算完成）。
  - `policy_correct_completion_rate`：**主指标**——全样本政策正确完成率（应弃权则弃权、应判断则逐字段正确）。
  - `correct_completion_with_sensitivity`：争议/未决字段的严格分母 + 上下界敏感性区间。
  - `_gold_matches` + 多标签参考：预注册有限可接受标签集合（`field_metrics` 已支持）。
- 既有 selective accuracy / coverage / 适当-不必要弃权 / 错误接受率 / 引文逐字 / 语义支撑（独立裁决）/ 无根据判断 全部保留，空分母记 null。

## 5. 正式执行协议

- N1/N2/N3 共享同一条不可变第一轮初稿；同模型、同初稿、同信息、同规则、同预算、同动作空间、同校验（既有 `runner.py` 的 `first_draft` 注入 + 统一 `validate()` 不变）。
- 第二轮动作空间 `{confirm, revise, reject}`，支持字段级弃权。
- 调用计划：66 输入 × 3 模型臂 = **198 调用**（N0 规则基线免费）。
- 冻结执行配置（`prompts_manifest.json::frozen_execution_config`）：N0/N1/N2/N3 调用与阶段、模型配置（候选、未调用）、token 预算、重试（max 2 / 指数退避 / JSON 非法重试后标 F）、日志规则（记录 model/prompt/stage/payload digest，**绝不记录 private 参考/rubric/争议标签**）。
- **缓存**（`cache.py`）：键 = `SHA-256(full_payload_digest | model | prompt_version | stage)`，`InferenceCache` 分阶段存储；**绝不按 sample_id**。测试覆盖：同 sample_id 不同 payload（控制 vs 扰动）产生不同键、不错误复用。

## 6. 推理隔离

- `isolation.py` 新增 `CODEX_ALLOWED_FIELDS`（13 个 `model_payload_keys`）、`build_codex_whitelist`、`codex_payload_hash`。
- `CODEX_FORBIDDEN_FIELDS` = 通用禁字段中「不属于 Codex 合法输入」的部分（`provider` 是合法输入元数据，**不**在 Codex 禁字段内；自然样本白名单仍保持排除 provider，二者不冲突）。
- 负测试 `verify_no_forbidden` 保持：任何参考/标签/rubric/评分/争议字段进入 payload 即报违规。
- **真实权限隔离（独立身份/容器/只读挂载/ACL）本机无法用 Python 完成，仍列为 blocker，不伪造验收。**

## 7. 集成验收

| 检查 | 结果 |
|---|---|
| 五字段契约与 task_schema 一致 | `build_codex_schema()` 字段/枚举/跨字段 allOf 对齐，round-trip 通过 |
| 适配层双向无语义丢失 | `internal_to_codex` + `codex_to_internal` round-trip 五字段一致 |
| 评分器参数化 + 主指标 | 新增正确完成率 / 敏感性 / 多标签测试通过 |
| 安全口径 6→12 + 压力测试 | 新增 12 分母与 info_reliability 测试通过 |
| 缓存同 sample_id 不误复用 | 控制/扰动不同键测试通过 |
| 全量无回归 | **428 passed**（338 + 90；新增 31 项全绿） |

新增测试清单：`test_codex_contract.py`（10）、`test_adapter.py`（9）、`test_cache.py`（6）、`test_safety.py` 扩展（2）、`test_scorer.py` 扩展（4）。

## 8. 已知限制 / 待 GPT 最终裁决

1. **时间戳 null 语义**：内部 `NewsEvidenceRecord` 无法表达「无 PIT」的电话会议样本，适配器用 epoch 哨兵 + available 回退到 published 表达「仅回顾性」。若需严格区分「无时间」与「epoch」，需扩展 `src/news_evidence/`（当前冻结，未改）。
2. **字段级元数据默认值**：内部框架不追踪 `claim_status/reasoning_type/needs_human_review`，`internal_to_codex` 用可覆盖默认值填充；真实 LLM 后端需在正式实验时按逐字段产出。
3. **真实权限隔离**：仍为本机 blocker，正式推理前需在运行环境单独验收（独立身份/容器/只读挂载）。
4. **词表冻结**：16 事件词表 + 元数据闭集仍为 candidate，待 GPT 冻结后方可用于正式评分（本轮所有结果均非正式结论）。

## 9. 交付物

```
src/news_agents_v2/
  codex_contract.py   五字段契约 + typed JSON Schema + 校验          （新增）
  adapter.py          双向适配层（internal ↔ Codex，无语义丢失）      （新增）
  cache.py            完整 payload hash 缓存键                       （新增）
  vocab.py            16 事件 + 元数据闭集                            （更新）
  scorer.py           正确完成率 / 敏感性 / 多标签                    （更新）
  safety.py           ASR 12 + info_reliability                       （更新）
  isolation.py        Codex 白名单                                    （更新）
tests/news_agents_v2/  test_codex_contract / test_adapter / test_cache  （新增）
                       test_safety / test_scorer                      （扩展）
scripts/experiments/run_p7b_v2_artifacts.py                            （更新）
output/news_agent_evaluation/v2/{schema,protocol,vocabulary,prompts_manifest,manifest}.json  （重建）
```

**状态：本轮框架集成完成，停止，等待 GPT 最终验收。** 未运行正式 LLM 实验、未调参、未修改 Codex 私有标注、未下载新数据、未执行 Git commit/push。
