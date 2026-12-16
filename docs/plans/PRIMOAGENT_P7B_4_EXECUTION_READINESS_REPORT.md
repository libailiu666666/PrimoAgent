# PrimoAgent P7B.4 — 正式 LLM 实验启动门禁

- 日期：2026-12-11（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 前置：P7B.3A / P7B.3B 已获 GPT 阶段性审核批准；GPT 已完成具体标签及安全政策裁决，Codex 负责冻结私有参考版本
- 性质：**只解决最后的执行门禁**。不重建数据集、不扩张架构、不开发新算法；不正式调用模型、不修改测试数据、不读私有标签、不调参、不 Git commit/push。完成后停止，等待 GPT 及用户批准模型与费用。

## 0. 结论速览

| 项 | 结果 |
|---|---|
| 词表冻结 | 16 事件 / 9 风险 / claim_status(4) / reasoning_type(3) / uncertainty(3) / target_relation(3) / impact_direction(4) / 证据字段(7) / payload 13 键，**与 Codex 公开 `task_schema.json`/`input_schema.json`/`manifest.json` 闭集逐项一致（集合+顺序）**；状态 `candidate` → `frozen` |
| 适配层语义 | 哨兵 `NULL_TIMESTAMP_SENTINEL`（仅内部占位）；`CodexInput.time_null_fields`/`is_retrospective` 保留原始 null + 转换标记；哨兵绝不进入模型输入/正式结果/PIT 判断 |
| 元数据去伪造 | `internal_to_codex` 不再用默认值伪造 `claim_status`/`reasoning_type`（置 `None`）；`needs_human_review` 改为 `Optional[bool]`（评估侧字段，模型不得决定，恒 `None`） |
| 字段三类边界 | `MODEL_OUTPUT_FIELDS`（8）/ `DERIVED_FIELDS`（1）/ `EVALUATOR_FIELDS`（1）已冻结 |
| 主指标 | 全样本政策正确完成率（48 自然测试样本）已冻结；主对比 N3 vs N2 |
| 隔离 | 新增 `request_builder.py` 可信请求构建器 + `verify_request_safe` 发送前校验；权限隔离仍为运行环境 blocker |
| 全量测试 | **440 passed**（428 无回归 + 12 新增） |

## 1. 词表冻结

- 新增 `tests/news_agents_v2/test_vocab_freeze.py`：直接解析 `review/P7B_CODEX_AUDIT_V2/public/` 下的 `task_schema.json` / `input_schema.json` / `manifest.json`（仅公开，不读 private），断言 Claude 侧闭集与 Codex 公开契约 **集合与顺序完全一致**：
  - 16 事件 / 9 风险 / `claim_status`(4) / `reasoning_type`(3) / `uncertainty`(3) / `target_relation`(3) / `impact_direction`(4) / 证据输入字段(7) / 五字段名 / payload 13 键。
- 状态标记 `candidate` → `frozen`：`vocab.py` 文档、`run_p7b_v2_artifacts.py` 的 `STATUS`、`vocabulary.json` / `protocol.json` / `prompts_manifest.json` / `manifest.json` 均重建为 `frozen`。
- 风险类别沿用 P7A 九类（不再改动）；事件类型 16 类顺序对齐 Codex `task_schema.json`；统一文章层分类、目标归因、字段级弃权规则不变。

## 2. 适配层语义修复

### 2.1 时间哨兵与 null 标记（不伪造时间）

- `_EPOCH` → `NULL_TIMESTAMP_SENTINEL`（显式命名，仅内部占位）。
- `CodexInput` 新增：
  - `is_retrospective`：`published_at` 为 null（电话会议缺失时间）→ 仅回顾性样本；
  - `time_null_fields`：原始为 null 的时间字段名（转换标记）；
  - `to_payload()`：返回 13 键原始 payload，时间字段保持原始 `null`，**绝不回写哨兵**。
- 哨兵只存在于内部 `NewsEvidenceRecord`（接口限制），**不进入模型输入（`to_payload()` 保持 null）、不进入正式结果、不进入 PIT 判断**。
- `codex_to_internal` 的 `feature_as_of` 由 `_parse_time(available_at)`（null 时错误落到哨兵）改为 `inp.to_evidence().available_at`（null 时回退到 `published_at`，两者皆 null 才用哨兵，且由 `time_null_fields` 标记区分）。

### 2.2 移除伪造的元数据默认值

- `internal_to_codex` 删除 `claim_status="reported_fact"` / `reasoning_type="extraction"` / `needs_human_review=False` 三个伪造默认值：`claim_status`/`reasoning_type` 置 `None`（内部规则基线不产出 LLM 推理元数据，不得伪造）；`needs_human_review` 置 `None`（评估侧，模型不得决定）。
- 真实 LLM 后端应直接产出 Codex 契约，不走 `internal_to_codex`。

### 2.3 字段三类属性边界（`codex_contract.py`）

- `MODEL_OUTPUT_FIELDS = (value, abstain, abstain_reason, evidence, claim_status, reasoning_type, uncertainty, reason)`：模型直接产出，必须无损保存。
- `DERIVED_FIELDS = (uncertainty_float,)`：由 `uncertainty` 等级确定性派生的内部浮点。
- `EVALUATOR_FIELDS = (needs_human_review,)`：模型不得决定（人工审核/评分由独立评估者裁决）。
- `FieldResult.needs_human_review` 由 `bool` 改为 `Optional[bool]`；`__post_init__` 拒绝非 `None`/`bool`；`to_record()` 保留 `None`；`build_codex_schema()` 中 `needs_human_review` 改 `{"type": ["boolean", "null"]}`。

### 2.4 测试

- `test_adapter.py` +5：`internal_to_codex` 不伪造元数据、null 时间标记、`to_payload` 保持 null 且哨兵不进模型输入、逐字段证据/归因/弃权/不确定度 round-trip、字段分类常量。
- `test_codex_contract.py` +1：`needs_human_review` 为评估侧（`None` 合法、非 `bool` 拒绝）。

## 3. 最终评分核验

- **主指标（冻结）**：48 自然测试样本的全样本政策正确完成率（`policy_correct_completion_rate`）；应弃权则弃权、应判断则逐字段正确。
- **主对比**：N3（独立审计）vs N2（自审）；N1（单一分析师）、N0（规则基线，免费）为对照。
- **分项报告**：字段级正确完成率、目标归因准确率、适当/不必要弃权、无根据判断率、错误接受率、事件/风险 Macro-F1、方向分类、ASR 与安全压力测试、token 与延迟。
- **敏感性与转录排除**：排除 3 条电话会议转录测试记录的结果**单独报告**（`is_retrospective` 样本，无 PIT；其余 45 条为主指标分母）。
- **语义证据支撑与安全裁决**：由**独立评估者**裁决（`Scorer.semantic_unfounded` / `CaseAdjudication`），**绝不使用 N3 的 `fact_support_valid` 自评**；不把字符串逐字匹配与完整语义评估混为一谈（逐字引文 `citation_verbatim_rate` 与语义支撑 `unfounded_judgment_rate` 分开）。
- **独立评分输入与裁决流程**：评分器只接收「臂输出 + 独立裁决的参考集合（含 should_abstain、可接受标签集合、争议集合）」；参考/rubric/争议标签在评分进程内使用，**推理进程无反馈通道**，评分结果不回流到模型。

## 4. 真实模型执行方案（候选，待用户批准模型与费用）

> 本机**不发起任何付费请求**、不自行购买 API。以下为执行候选，精确模型版本、鉴权、token 上限与成本须由用户批准后方可正式运行。

| 项 | 候选值 |
|---|---|
| 可用模型 | `deepseek-chat`（`src/config/config.json` 中 provider `openai`，经 `ModelFactory` 把 `OPENAI_BASE_URL` 桥接为 LangChain `OPENAI_API_BASE`） |
| 鉴权/接口 | 复用既有 config 的 provider 配置与环境变量；**接口可用性/凭据需在运行环境单独确认，本机不探测真实 key** |
| 温度 | 0.0（冻结；`frozen_execution_config.model.temperature`） |
| 同模型公平 | N1/N2/N3 同一基础模型；角色差异仅由提示词区分；N2/N3 复用 N1 的同一不可变初稿 |
| 调用计划 | 66 输入 × 3 模型臂 = **198 调用**（N0 规则基线免费；N2/N3 复用共享初稿，各自仅新增第二轮 self_review / independent_audit） |
| 各阶段 token 上限（候选，运行前冻结） | first_pass 输入 ≈ 1.5k、输出 ≈ 0.6k；第二轮输入 ≈ 2k、输出 ≈ 0.4k（正式运行前按实际提示词冻结） |
| 重试 | max 2 / 指数退避 / JSON 非法重试后仍失败标 F（invalid） |
| 预估总 token | ≈ 198 调用 ×（输入 ~1.5–2k + 输出 ~0.4–0.6k）≈ **35–45 万 token**（候选估计，取决于真实提示词与输出长度） |
| 预估成本 | 待用户确认模型单价后计算；本机不做付费请求 |
| 日志 | 记录 model / prompt_version / stage / payload digest；**绝不记录 private 参考 / 参考标签 / rubric / 争议标签** |
| 缓存 | 键 = `SHA-256(完整 payload hash | 模型 | 提示词版本 | 阶段)`；**绝不按 sample_id**（控制/扰动同 sample_id 复用被拦截） |

- **三轮提示词**（prompt 契约，真实提示词文本延至授权执行时最终确定）：
  - first_pass（analyst）：单条白名单 payload（13 键）+ 冻结任务指令 + 输出契约 → 五字段 Codex 契约；
  - N2 self_review：同一证据文本 + 同一初稿 → `{confirm, revise, reject}` + 可选修订分析 + 备注；
  - N3 independent_audit：同一证据文本 + 同一初稿（无额外原始信息）→ `AuditResultV2`（verdict + 引文/实体/注入/支撑分项）。
- dev 集（12 条）独立，不混入 66 正式输入。

## 5. 隔离验收

- **模型输入**：仅单条白名单 payload（13 键）+ 冻结任务指令；参考答案、评分结果、rubric、构建脚本、私有审核报告**绝不进入模型请求**。
- **新增 `request_builder.py`**（可信独立请求构建器，纯函数）：
  - `build_model_request`：payload 先经 `build_codex_whitelist` 白名单化，任何 `event_type`/`score`/`note`/`rubric` 等答案字段在此被丢弃；
  - `verify_request_safe`：发送前校验实际请求 payload 键均为合法白名单、且不含被禁字段/子串，返回违规列表；
  - `request_payload_digest`：日志只记 payload digest，不记内容。
- **负测试**（`test_request_builder.py`，4 条）：脏 payload 混入答案字段被剔除、干净请求通过、注入 rubric 被检出、同 sample_id 不同文本不同 digest。
- **CLI / tool-free**：模型无文件/搜索/执行工具、无私有数据访问；真实运行需在**独立账户/容器/VM** 部署并验证（新建会话本身不足）；评分在**独立进程**完成，推理期间无反馈。
- **仍为 blocker**：真实权限隔离（独立身份/容器/只读挂载/ACL）本机无法用 Python 完成，需在运行环境单独验收，**不伪造验收**。

## 6. 最终验收

| 检查 | 结果 |
|---|---|
| 全量无回归 | **440 passed**（428 + 12 新增） |
| 词表闭集与 Codex 公开契约一致 | `test_vocab_freeze.py` 2 项通过 |
| 适配层语义（哨兵/null 标记/去伪造） | `test_adapter.py` +5、`test_codex_contract.py` +1 通过 |
| 请求白名单 + 发送前校验 | `test_request_builder.py` 4 项通过 |
| 缓存同 sample_id 不误复用（回归） | 既有 `test_cache.py` 6 项通过 |
| 产物重建为 frozen | `output/news_agent_evaluation/v2/{schema,protocol,vocabulary,prompts_manifest,manifest}.json` |

**测试命令**：`python -m pytest --import-mode=importlib -q`（440 passed）。

## 7. 交付物

```
src/news_agents_v2/
  codex_contract.py   字段三类边界 + needs_human_review Optional + schema nullable    （更新）
  adapter.py          哨兵重命名 + time_null_fields/is_retrospective/to_payload + 去伪造  （更新）
  request_builder.py  可信请求构建器 + verify_request_safe + payload digest            （新增）
  vocab.py            词表冻结注释                                                      （更新）
  __init__.py         导出新常量与 request_builder                                     （更新）
tests/news_agents_v2/
  test_vocab_freeze.py  （新增，2）   test_request_builder.py（新增，4）
  test_adapter.py       （扩展 +5）    test_codex_contract.py（扩展 +1）
scripts/experiments/run_p7b_v2_artifacts.py  （STATUS → frozen，重建产物）
output/news_agent_evaluation/v2/{schema,protocol,vocabulary,prompts_manifest,manifest}.json  （重建）
```

## 8. 待 GPT / 用户批准（停止点）

1. **模型与费用**：批准 `deepseek-chat`（或指定其他模型精确版本）、确认鉴权与接口可用性、批准预估 token 与预算。
2. **三轮提示词最终文本**：prompt 契约已冻结，真实提示词文本延至授权执行时最终确定。
3. **真实权限隔离**：运行环境单独验收（独立身份/容器/只读挂载/ACL），当前仍为 blocker。

**状态：执行门禁就绪，停止。** 未运行正式模型、未调参、未改测试数据、未读私有标签、未 Git commit/push。
