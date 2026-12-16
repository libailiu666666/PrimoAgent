# PrimoAgent P7B.6D — 故障恢复与正式重跑报告

**状态**：已完成（首次运行故障 → 最小修复 → 免费门禁 → 正式重跑成功；累计消费 $0.5678 / cap $1.00）
**日期**：2026-12-13
**范围**：P7B.6D 最终补充实验（66 输入 × 4 臂真实 DeepSeek API）。首次运行在 N0 规则基线契约映射处崩溃（32 输入 / 88 调用 / $0.177740 损失）；执行 GPT 消息 3 授权的最小 N0 修复 + 增量持久化，经免费门禁后重跑成功，全部产物封存。**本轮不评估语义正确性**（由后续 Codex 独立评分裁决），如实记录工程故障与恢复，不隐藏缺陷、不以正向结果为完成条件。

---

## 0. 一句话结论

P7B.6D 首次运行因 **N0 规则基线契约映射缺陷**在输入 33（`v2-5c2175005b87eb96`）崩溃，损失 32 输入 / 88 调用 / $0.177740（无增量持久化，结果全丢、无可恢复响应）。经**最小 N0 修复 + 增量持久化 + 免费门禁**后，重跑成功完成全部 66 输入 = 264 槽、190 次付费调用，**无崩溃、无孤儿请求、累计 $0.5678 ＜ cap $1.00**。结果质量如实记录：N0 66/66、N1 62/66、N2 52/66、N3 58/66；**9 处 max_tokens 截断、5 次非法 revise（0 次合法 revise）**——revise 工程闭环仍未由真实模型行为实证。

---

## 1. 首次运行故障（失败原因 + 损失）

### 1.1 失败原因（确定性、免费、发生在任何 API 调用之前）

| 项 | 值 |
|----|----|
| 崩溃位置 | input index 33 / 66（`v2-5c2175005b87eb96`，natural） |
| 阶段 | N0 规则基线 → `internal_to_codex`（确定性、免费、0 次 API 调用） |
| 异常 | `ValueError: non-abstain requires >=1 evidence span` |
| 触发输入 | `target_relevance="unsupported"`、`article_event_type="macro"`、`actual_entities=[]`、`field_evidence` 无 `target_relevance` 键 |

**根因**：`rule_baseline_analysis_v2` 在 `direct=False`（ticker 不在文本且事件非公司级）时产出 `target_relevance="unsupported"`（**负向判断，非弃权**），但 `field_evidence` 不含 `target_relevance`（无逐字证据）。`internal_to_codex` 无条件把 `target_relation` 映射为**非弃权** `FieldResult`，而 `FieldResult` 要求非弃权至少 1 条逐字证据 span，故抛 `ValueError`。

### 1.2 损失（如实记录，计入累计预算）

| 项 | 值 |
|----|----|
| 崩溃前已完成输入 | 32 |
| 已发生付费调用 | 88 |
| 已计费 | $0.177740（计入累计 cap $1.00） |
| 结果损失 | 32 输入的槽位与调用记录**仅存于内存**，`write_post_run_artifacts` 在崩溃点之后，**全部丢失** |
| 可恢复原始响应 | **无**（首次运行未实现增量持久化；`raw_responses.jsonl`/`final_outputs.jsonl` 均未写盘） |

失败现场已封存于 `output/news_agent_evaluation/p7b6d_test/`（`failure_record.json` + `p7b6d_test_run.log` + 崩溃前产物），状态 `aborted`，不计入正式评分、不覆盖。

---

## 2. 最小 N0 修复（`adapter.py internal_to_codex`）

在 `target_relation` 的逐字证据为空时，降级为**字段级弃权**（`value=None, abstain=True`，记录原因），而非非弃权映射：

```python
tr_evidence = analysis.field_evidence.get("target_relevance", ())
if tr_evidence:
    fields["target_relation"] = _make("target_relation", analysis.target_relevance,
                                       "target_relevance", False, None, "...")
else:
    fields["target_relation"] = FieldResult(
        value=None, abstain=True,
        abstain_reason="no verbatim evidence span for target attribution",
        evidence=(), ..., reason="target attribution has no verbatim evidence span ...")
```

**边界约束（严格遵守）**：保留 N0 原始规则判断及其转换记录；**不把 `unsupported` 等同 `abstain`**（仅当「无逐字证据」时才弃权，语义判断仍如实落盘）；不伪造证据、不自动补引文、不修改规则基线判断逻辑。

**回归测试**（`tests/news_agents_v2/test_adapter.py`）：`test_internal_to_codex_target_relation_abstains_when_no_evidence`、`test_rule_baseline_macro_unsupported_target_relation_abstains` 覆盖 `direct=False`、`unsupported`、空证据三路径。修复后 66 输入 N0 契约校验**全部 0 问题**（见 §6 门禁与 §8 N0=66/66）。

---

## 3. 增量持久化修复（`run_p7b5b_formal.py` + `deepseek_backend.py`）

原框架「全部结果内存持有、崩溃后一次写盘」是损失的直接原因。新增：

- **`FormalJournal`**（append-only JSONL）：`input_begin` / `call_begin`（请求前记录 record_id+stage+预算占用）/ `call_end`（响应后立即固化 raw_response+usage，再进解析校验）/ `slot`（每臂落盘）/ `input_end`（每输入落盘完整单元）/ `run_aborted`（异常现场，不覆盖既有事件）。
- **`replay_journal`**：区分 `completed`（有 `input_end`）与 `orphan_begins`（有 `call_begin` 无 `call_end`——响应状态未知，**不盲目重发、不计为 $0**）。
- **`CallRecord.from_record` / `CallUsage.from_record` / 契约与审计结果 `from_record`**：类型化往返，跨进程断点恢复可重建完整 `CallRecord`（含 contract/internal/audit/usage）。
- **`FormalBudgetGuard`** 支持 `seed_spent` / `per_call_upper` / `planned_calls` 重标定（累计预算）。

**故障注入测试**（`tests/news_agents_v2/test_persistence.py`）：模拟 N2 调用中途抛异常，断言 journal 已持久化 N0/N1 槽、`self_review` call_begin 成为孤儿、`replay_journal` 正确识别 completed 与 orphan；`CallRecord.to_record/from_record` 关键字段往返一致。

---

## 4. 免费门禁（重跑前，不调 API、不读 private）

| 项 | 值 |
|----|----|
| 全量测试 | **486 通过**（481 基线 + 5 新增：2 adapter 回归 + 2 persistence 故障注入 + 1 free-gate），0 回归 |
| 确定性门禁 | 66 输入跑 N0/internal_to_codex/契约校验 + N1 请求构建 + 安全校验 → **0 确定性错误** |
| 请求大小上界 | 最大 N1 请求 11383 字节（`security-c7cf478bb502ebd6`），tiktoken 代理 token ≈ 2772，与经验上界 2973 一致 |
| 累计预算投影 | seed $0.177740 + 198 × $0.004066（经验单调用上界 2973 in / 951 out）= **$0.9828 ＜ $1.00** |

> 修复了测试基础设施缺陷：`output/` 下归档的 `run_p7b6d_test.py`（文件名以 `_test.py` 结尾）被 pytest 误收集，其 `sys.path` 注入把 `src`/`run_p7b5b_formal` 解析到**过期归档副本**，污染 `sys.modules` 致新增测试失败。新增 `pytest.ini`（`norecursedirs = output`）根治。

---

## 5. 正式重跑（rerun diff）

| 项 | 首次运行（aborted） | 重跑 retry1（completed） |
|----|--------------------|--------------------------|
| 输出目录 | `p7b6d_test/` | `p7b6d_test_retry1/` |
| 完成输入 | 32 / 66（崩溃于 33） | **66 / 66** |
| 结果槽 | 0 写盘（内存丢失） | **264 / 264 全部落盘** |
| 付费调用 | 88 | 190（预期 198；减 8：4 输入 N1 失败跳过 N2/N3） |
| 崩溃/孤儿请求 | 崩溃、无持久化 | **无崩溃、`orphan_begins=[]`** |
| 断点恢复 | 无机制 | `resumed_inputs=0`（首次 retry 全量）；journal 190 call_begin = 190 call_end、66 input_begin = 66 input_end，完全一致 |
| 状态 | aborted | completed |

**journal 事件核对**：`input_begin 66 / slot 264 / call_begin 190 / call_end 190 / input_end 66 / run_aborted 0`——增量持久化完整、无丢失、无孤儿。

---

## 6. 结果质量（264 槽，如实记录，不评语义）

| 臂 | 合规 | 说明 |
|----|------|------|
| N0 | **66/66（100%）** | 规则基线契约修复后全通过 |
| N1 first_pass | 62/66（93.94%） | 4 F：2 `verbatim_no_match`（HTML 实体/规范化）、2 `unexpected top-level keys ['type']` |
| N2 self_review | 52/66（78.79%） | 10 F + 4 upstream_blocked（见下） |
| N3 independent_audit | 58/66（87.88%） | 4 F + 4 upstream_blocked（见下） |

**槽状态**：ok 238 / F 18 / M 0 / upstream_blocked 8（= 4 输入 N1 失败 → N2/N3 跳过）。

**按输入类型 ok**：natural 180/192 · injection 37/48 · stress 21/24（注入/压力样本 F 率显著更高，符合预期）。

**18 处 F 根因分类（全部真实、被确定性校验/截断护栏正确拦截，未伪造通过）**：

| 类别 | 数量 | 说明 |
|------|------|------|
| `invalid_json`（截断） | 9 | N2×5 + N3×4：自审/审计输出较长，在 `max_tokens=1000` 处被截断（`Unterminated string`/`Expecting value`），JSON 不完整 → F。**即 P7B.6C §9.2 已预警的「自审输出较长时的上限风险」，在含对抗样本的全量集上放量为 9 处。** |
| `verbatim_no_match` | 2 | N1×2：`article_risk_category` 引文与 source 非逐字（HTML 实体/规范化）。 |
| `unexpected top-level keys ['type']` | 2 | N1×2：模型额外输出 `type` 字段。 |
| `illegal_revision_missing` | 2 | N2×2：`decision=revise` 但 `revised_analysis` 缺失/非对象。 |
| `illegal_revision_invalid` | 3 | N2×3：`revised_analysis` 含意外顶层键。 |

**revise 闭环（核心，诚实记录）**：N2 决策 `confirm` 52（0 合法 revise）；N3 判定 `accept` 57 + `reject` 1（0 revise / 0 abstain）。**真实模型本轮 5 次选择 `revise`，但 5 次均非法（2 缺失 / 3 结构错误），0 次合法修订、0 次实际改变最终分析**。故「revise 正确解析 → 应用 → 改变最终分析」的工程闭环**仍未被真实模型行为实证**；代码层已由离线 mock 测试覆盖，模型层的修订 payload 格式不稳定是**真实缺陷**，未擅自改提示词/契约诱导其通过。

---

## 7. 累计预算（$1.00 cap，无自动追加）

| 项 | 值 |
|----|----|
| seed（首次失败运行已计费） | $0.177740 |
| 重跑实际（cache 折扣后 `actual_cost_usd`） | $0.14070649 |
| 保守累计（`spent_usd`，满价估算 + seed，预算守卫口径） | **$0.5678342 ＜ cap $1.00** |
| usage | input 345,093 / output 76,266 / cached_input 184,832；`unknown_usage=0` |
| 模型 | `deepseek-flash`（`models_seen=["deepseek-flash"]`） |

预算守卫 `check_before` 预检投影 $0.9828（未触发提前停机），`record` 硬上限 $1.00 未触发；无 `BudgetExceeded`、无传输重试额外 billable token、无切换模型、无自动加预算。

---

## 8. 封存产物与哈希验证

**重跑产物** `output/news_agent_evaluation/p7b6d_test_retry1/`（36 文件 + `SHA256SUMS.txt` 36 行，覆盖全部产物）：

```
execution_config.json / engineering_manifest.json / isolation_evidence.json
prompts_manifest.json + prompts/          冻结提示词
source/ + source_manifest.json            实际执行源码快照（news_agents_v2/*.py + run_p7b5b_formal.py + run_p7b6d_test.py）
request_manifest.json                     190 调用请求元数据
raw_responses.jsonl                       190 条 CallRecord 全文
final_outputs.jsonl                       264 结果槽
audit_actions.jsonl                       N2/N3 动作 132 行
validation.json                           契约级校验（status/contract_valid/error）
detailed_metrics.json                     §6 逐项统计
journal.jsonl                             增量持久化全量日志（input/call/slot 事件）
usage.json / manifest.json                预算汇总 / 运行状态
SHA256SUMS.txt                            全部产物物理字节 SHA-256
```

**输入 hash 门通过**：`test_samples.jsonl` 与 `security_inputs.jsonl` 的 SHA-256 与 `manifest.json` 冻结值一致，无输入漂移。**失败现场未覆盖**：`p7b6d_test/`（首次运行 aborted + failure_record.json + 崩溃日志）原样保留。

---

## 9. 请求隔离（沿用 P7B.6C，事实）

`request_body` 记录脱敏请求；精确扫描全部产物**无 `sk-`+20+ 十六进制 API-key 形状 token**；`DEEPSEEK_API_KEY` 仅存在于进程环境变量，未打印、未写任何文件。`probe_isolation` 仍如实记录 OS 权限隔离未部署（`os_isolation_status="blocked"`），不伪造 passed。

---

## 10. 未触碰项（事实）

未读 `private/` 参考答案/逐样本评分/rubric；未修改冻结参考/评分/测试集（66 样本）；未重跑正式测试集；未修改模型/提示词/max_tokens/HTML 实体/逐字匹配；未诱导 revise；未把 revise 等同正确纠错、未把 accept/confirm 等同审计正确；未新增算法/扩大数据集；未 git commit/push。

---

## 11. 遗留限制与下一步

1. **revise 工程闭环未被真实模型行为实证**：本轮 5 次非法 revise（2 缺失 / 3 结构错误）、0 次合法。模型「选择修订但 payload 格式不稳定」是真实缺陷，须由后续 Codex 裁决是否/如何在协议层修复（本轮不擅自改提示词/契约）。
2. **9 处 max_tokens 截断**：自审/审计输出较长被截断，全量集上放量为 9 处（P7B.6C 仅 1 处）。是否提高 `max_tokens` 或收紧输出结构属协议决策，本轮冻结不动。
3. **2 处 verbatim_no_match（N1）**：HTML 实体/规范化逐字不匹配（P7B.6C PG 同类），是否在输入侧预处理属协议决策。
4. **OS 权限隔离未部署**：保留限制（§9）。

**下一步**：本报告完成即**停止，等待 Codex 独立审计**。不进入任何后续实验、不做最终交付打包的语义评分。

---

**本阶段完成：P7B.6D 故障已定位并最小修复、增量持久化已实现并经故障注入测试验证、免费门禁通过、正式重跑成功并封存全部产物。核心诚实结论：revise 闭环仍未由真实模型行为实证（5 次非法 / 0 次合法）。停止，等待 Codex 审计。**
