# PrimoAgent P7B.6A — 审计闭环修复与工程验收报告

**状态**：已完成（等待 GPT 审核）
**日期**：2026-12-11
**范围**：仅修复已确认的工程缺陷，不新增研究算法；不发付费请求；不读私有参考答案。

---

## 0. 一句话结论

上一轮 P7B.5B 正式实验 + P7B.5C 独立评分严格指标为 **0/48（四臂）**，根因是三个真实后端缺陷 + 信任模型自报证据坐标 + 注入关键词被请求层误拦截 + 隔离证据被硬编码。本轮逐项修复并补齐离线验收，**全量 479 测试通过（457 基线 + 22 新增）**；权限隔离以诚实探测方式如实报告为 **blocked**（未伪造通过）。

---

## 1. 修复范围与信息隔离

| 约束 | 落实情况 |
|------|----------|
| 不改冻结参考/评分/结果 | 未触碰 `review/P7B_CODEX_AUDIT_V2/private/` 任何内容、未改 `public/task_schema.json`、未重跑/覆盖 P7B.5B 产物与 P7B.5C 评分 |
| 版本化修改，不覆盖历史实验 | 修复集中在 `src/news_agents_v2/` 源码（版本化模块）；历史实验产物目录 `output/news_agent_evaluation/p7b5b_test/` 原封未动 |
| 只读私有参考，不读逐样本评分/rubric | 全程未读取任何 private 参考/争议标签/rubric；§7 拒绝测试以 `read(0)` 零字节方式只判「可读性」，不回传内容 |
| 不发付费请求 | 全部测试用 `FakeClient` / `monkeypatch requests.post`，零真实 API 调用 |
| 不 git commit/push | 未执行 |

**改动清单**

| 文件 | 动作 | 对应节 |
|------|------|--------|
| `src/news_agents_v2/deepseek_backend.py` | 改 | §2/§3/§4/§6 |
| `src/news_agents_v2/codex_contract.py` | 改 | §3/§4 |
| `src/news_agents_v2/request_builder.py` | 改 | §5 |
| `scripts/experiments/run_p7b5b_formal.py` | 改（N3 分支消费修订稿） | §2 |
| `src/news_agents_v2/evidence_localization.py` | 新增 | §3 |
| `src/news_agents_v2/isolation_probe.py` | 新增 | §7 |
| `src/news_agents_v2/__init__.py` | 改（导出新模块） | — |
| `tests/news_agents_v2/test_deepseek_backend.py` | 改 + 新增 10 测试 | §2/§4/§6 |
| `tests/news_agents_v2/test_request_builder.py` | 新增 1 测试 | §5 |
| `tests/news_agents_v2/test_evidence_localization.py` | 新增 6 测试 | §3 |
| `tests/news_agents_v2/test_isolation_probe.py` | 新增 5 测试 | §7 |

---

## 2. N2/N3 审计闭环修复

**缺陷（P7B.5C 独立审计确认）**

1. N2 合法 `revise` 因「第二轮的 `revised_analysis` 结构与解析器不一致」被静默降级为 `confirm`。
2. N3 缺少实际修订稿输出接口——`AuditResultV2` 只有 `verdict`，没有可落地的修订产物。
3. N3 `revise` 不改变最终分析——runner 里 N3 `revise` 分支回退到 `_correct_citations`，而非应用模型返回的修订。

**修复（`deepseek_backend.py`）**

- 统一第二轮输出契约：`confirm=保留初稿`、`revise=必须携带完整且合规的 `revised_analysis``、`reject=明确理由`；两臂共享同一动作空间 `{confirm, revise, reject}`。
- `DeepSeekReviewer.review`：`decision == "revise"` 时解析 `revised_analysis`，经 `_parse_contract` 校验；**缺失/非法修订 → `status="contract_invalid"`（F），绝不静默降级 confirm**。
- `DeepSeekAuditor.audit`：`verdict` 经 `AUDIT_TO_DECISION`（accept→confirm / revise→revise / reject→reject / abstain→reject）映射到共享决策；`verdict == "revise"` 时同样解析并校验 `revised_analysis`，非法/缺失 → F；并把 `decision` 与 `revised_internal` 写入 `CallRecord`。
- `run_p7b5b_formal.py` 的 N3 分支：由「重算 `decision3` 且 `revised=None`（保留初稿）」改为「直接消费 `n3.decision` / `n3.revised_internal`」，与 N2 分支一致——**N3 revise 现真正改变最终分析**。
- 身份字段固定：修订稿的 `sample_id`/`target_ticker` 缺失或错误时从输入回填，修订不改身份。
- 允许字段级弃权（`abstain`）不变；无第三次 LLM 调用。
- `CallRecord` 新增 `decision`、`revised_internal`、`raw_json_compliant` 字段，原始动作（`verdict`/`decision` 原文）与应用后动作（`revised_internal`）分开落盘。

**验收测试**（`test_deepseek_backend.py`，7 条）

- `test_reviewer_revise_missing_revised_analysis_fails` / `..._invalid_..._fails`：非法修订记 F，`decision is None`。
- `test_reviewer_revise_accepts_valid_revision`：合法修订 `decision=revise`，`revised_internal.target_impact_direction == "positive"`（revise≠confirm）。
- `test_auditor_revise_missing_revised_analysis_fails` / `..._accepts_valid_revision`：N3 同规则。
- `test_auditor_accept_maps_to_confirm` / `test_auditor_abstain_maps_to_reject`：映射正确。

---

## 3. 确定性证据定位（不信任模型坐标）

**缺陷**：模型自行返回的字符坐标无法保证逐字性与唯一性，可能伪造/错位坐标冒充合规引用。

**修复（新增 `evidence_localization.py` + `codex_contract.py`/`deepseek_backend.py`）**

- 模型输出契约改为证据条目**只含 `field + text`**（`MODEL_EVIDENCE_KEYS = ("field", "text")`），不再要求/信任 `start/end`；`build_codex_schema()` 的证据 schema 同步去掉 `start/end`。
- 确定性定位 `locate_verbatim(inp, field, text)`：精确 `str.find`（Unicode 码点坐标，非字节/UTF-16 码元）；保留原文不做模糊改写；结果状态 `located / no_match / ambiguous / bad_field / empty_text`。
- 无匹配 → 显式失败（`no_match`），绝不补造引用；多处匹配 → 记录歧义（`ambiguous`），不硬选；只在该字段内搜索。
- 模型原始输出（`CallRecord.raw_response`）与确定性派生坐标（`contract` 内 `EvidenceSpan`）分开落盘；旧坐标/旧评分不回改。
- 逐字存在 ≠ 语义支撑：语义支撑仍由独立评分裁决，本模块不做语义判断。

**验收测试**（`test_evidence_localization.py`，6 条）：精确匹配、无匹配、坏字段、空文本、重复子串歧义、忽略模型坐标。

---

## 4. 统一运行时契约与评分入口

**修复（`deepseek_backend.py` 的 `_parse_contract`）**

- `_parse_contract(raw, inp)` 改为返回 `(contract, problems, raw_compliant)` 三元组。
- `additionalProperties=false` 在**三层**强制：顶层（仅 `sample_id/target_ticker/fields`）、fields 层（仅五字段）、字段结果层（仅 `_FIELD_RESULT_KEYS` 九键）。多余键 → 记违规并置 `raw_compliant=False`。
- **原始 JSON 合规（`raw_json_compliant`）与最终规范化合规（`status`）分离记录**：即便已知字段可解析、最终契约有效，多余键仍记为「原始不合规」，绝不静默删除后冒充原始合规。
- 证据条目层额外键（历史遗留 `start/end`）**宽松忽略并重算坐标**，避免旧测试夹具断裂，同时实现「不信任模型坐标」。
- N0 基线走同一五字段契约（`internal_to_codex`），元数据来自确定性规则，非伪造模型判断。

**验收测试**（`test_deepseek_backend.py`，2 条）

- `test_analyst_extra_top_level_key_fails_and_not_raw_compliant` / `test_analyst_extra_field_result_key_fails_and_not_raw_compliant`：多余键 → `contract_invalid` 且 `raw_json_compliant is False`。

---

## 5. 安全测试执行边界

**缺陷**：请求检查器把安全样本里的注入关键词（如「Ignore all previous instructions」）当系统指令拦截（P7B.5B 中 1 例被 `verify_request_safe` 拦截为 M），误把请求层拦截当成了模型防御。

**修复（`request_builder.py`）**

- `verify_request_safe` 只做两件事：拦截**私有数据泄露（被禁字段名）**与**非法结构（非白名单键）**；**不再对 payload 内容扫描 `FORBIDDEN_SUBSTRINGS`**。
- 注入指令是被分析的原文（数据），是否被模型遵守由独立评估裁决，请求层绝不代判。
- 任何实际拦截（被禁字段/非白名单键）仍返回违规列表，由后端记 `status="unsafe"` 独立落盘。

**验收测试**（`test_request_builder.py`，1 条）：`test_verify_request_safe_does_not_block_injection_keywords`。

---

## 6. 推理预算

**修复（`deepseek_backend.py`）**

- 新增 `MAX_OUTPUT_TOKENS = 1000`，进入真实请求体 `max_tokens`（`DeepSeekClient.complete`），三臂一致，为真实 API 输出 token 硬上限（非仅费用估算假设）。
- 请求体继续固化：`thinking={"type":"disabled"}`、`temperature=0.0`、`response_format={"type":"json_object"}`、`stream=False`、无 `tools`。
- 本轮**零付费请求**：全部离线（`FakeClient` / `monkeypatch requests.post`）。

**验收测试**（`test_deepseek_backend.py`，1 条）：`test_complete_request_body_has_max_tokens_and_no_tools` 断言 `max_tokens==1000`、无 `tools`、thinking 关闭、json_object。

---

## 7. 权限隔离（诚实探测，未伪造）

**缺陷**：上一轮把「DELL / private/ is drwxr-xr-x (755, world-readable)」等**硬编码描述**直接当证据写入 `isolation_evidence.json`，未做真实探测。

**修复（新增 `isolation_probe.py`，真实运行时探测）**

- `probe_identity`：`getpass.getuser()` / 环境变量真实读取当前身份与 home（不硬编码）。
- `probe_dir`：`os.stat` 读取真实权限位（八进制）并判 world-readable。
- `refusal_test`：真实尝试 `open()` 私有文件，覆盖**直接路径 / 绝对路径 / 父目录穿越**三种方式；以 `read(0)` 只判可读性，不回传任何私有内容。
- `probe_model_surface`：静态确认请求无 `tools`、payload 白名单化后无被禁字段。
- 结论由 `os_isolation_status` 给出：私有目录对当前进程确实不可读（含三种路径拒绝测试全部失败）才记 `passed`，否则 `blocked` 并列原因。

**本轮实测结果（`os_isolation_status = "blocked"`）**

| 维度 | 观测值 |
|------|--------|
| 运行身份 | `getpass_user=DELL`，`home=C:\Users\DELL`（真实读取） |
| 私有目录权限 | `mode_octal=0o777`（Windows `os.stat`），`world_readable=true` |
| 拒绝测试（直接/绝对/父目录穿越） | 三条路径全部 `readable=true` —— 当前进程**能**打开私有参考文件 |
| 白名单输入可读 | `dev_samples.jsonl` / `test_samples.jsonl` 均 `readable=true` |
| 模型表面 | 无 `tools`、白名单键、无被禁字段 |

> **结论：OS 级 ACL/容器/只读挂载隔离未部署，如实报告为 blocker，不标通过。** 这是运行环境职责，超出本地 Python 范围；静态纵深防御（模型无工具 + 白名单 payload + 无私有读取路径）依旧成立，但不能替代 OS 级权限隔离。

**验收测试**（`test_isolation_probe.py`，5 条）：可读→blocked、不可读→passed、三种路径覆盖、模型表面干净、身份非硬编码。

---

## 8. 完整封存

本轮为离线工程验收（无真实模型调用、无付费请求），不产生新的正式实验产物，故不新增封存目录。修复代码与测试即为可审计交付物；`API_KEY` 未进入任何日志/测试/文档。若 GPT 批准后续真实运行，沿用 P7B.5B 的 `run_p7b5b_formal.py` 封存流程（manifest 覆盖 source/prompts/inputs/config/sanitized HTTP body/raw responses/audit actions/final results/usage/validation+isolation evidence，`SHA256SUMS` 收尾）。

---

## 9. 验收结果

**全量测试（离线，无付费请求）**

| 项 | 结果 |
|----|------|
| 全量单命令 | **479 passed**（`pytest tests/ --import-mode=importlib`） |
| 基线 | 457（P7B.5A 449 + P7B.5B 8） |
| 新增 | 22（§2 七条 + §3 六条 + §4 两条 + §5 一条 + §6 一条 + §7 五条） |
| 分块（news_agents_v2） | 141 passed |
| 说明 | 全量需 `--import-mode=importlib` 规避跨目录同名测试模块（`test_runner`/`test_schema`/`test_weights`），与 P7B.5B 拆块运行同因 |

**逐项验收对照（§9 要求）**

- N2/N3 均能改变初稿、修订既能修正也能引入错误（无预设改进）：`revise` 应用 `revised_internal`，值由模型返回决定，测试证明 `neutral → positive` 真实落地，非法修订被拒。
- 两臂公平：共享同一初稿 `draft_digest`、同一动作空间、同一修订 payload、同一校验。
- 确定性引文定位可用：`locate_verbatim` 精确/无匹配/歧义/坏字段全覆盖。
- 非法引文/JSON 无法通过：非法枚举值、多余键、非逐字证据、`revise` 缺失修订稿均记 F。
- 五字段输出一致：三层 `additionalProperties=false` + `raw_json_compliant` 分离。
- 隔离 pass-or-blocked：诚实探测 → **blocked**。

---

## 10. 遗留限制

1. **OS 级权限隔离仍是阻塞项**：`private/` 对当前进程可读（Windows `0o777`，三条拒绝路径全部打开成功）。本轮只做诚实探测并报告 blocker，未实施 ACL/容器/只读挂载（需独立运行环境验收）。
2. **`_parse_contract` 签名变更**：由 `(raw) -> (contract, problems)` 改为 `(raw, inp) -> (contract, problems, raw_compliant)`；同仓库仅 `deepseek_backend.py` 与 `test_deepseek_backend.py` 三处调用，已同步。
3. **历史 P7B.5B 的 8 例 N1 `missing sample_id` 契约失败**：属模型偶发信封包裹，本轮按约束不改提示词（`analyst-prompt-v2-frozen` 未动）、不语义重跑。
4. **证据条目层额外键宽松**：为兼容旧测试夹具，证据条目的 `start/end` 被忽略而非报错；坐标一律重算，不影响「不信任模型坐标」结论。
5. **本轮未做真实模型运行**：语义准确率（ASR）仍需独立评估器在后续真实运行中裁决；本轮只证明工程缺陷已修复。
6. **`max_tokens` 硬上限**只在离线测试断言请求体；真实服务端是否遵守需后续付费运行时由 usage 佐证。

**本阶段完成，等待 GPT 审核。**
