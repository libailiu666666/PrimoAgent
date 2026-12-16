# PrimoAgent P7B.6C — 12 条真实开发集验收报告

**状态**：已完成（真实 DeepSeek API 运行，12 开发样本 × 4 臂，34 次付费调用，$0.0676 消费 / cap $0.25）
**日期**：2026-12-12
**范围**：执行 P7B.6C 真实开发集验收；重点验证真实模型 `revise` 动作的工程闭环；封存全部产物；如实记录 OS 隔离未部署。**本轮不评估语义正确性**（由后续 Codex 独立评分裁决）。

---

## 0. 一句话结论

P7B.6C 已真实运行完成：12 条冻结开发样本 × 4 臂 = 48 结果槽，**44 ok / 2 F / 2 upstream_blocked**，34 次付费调用、消费 $0.0676（cap $0.25，充足），模型 `deepseek-flash`。**重点发现：真实模型在全部 12 样本上产生 0 次 `revise` 动作**——N2 自审全部 `confirm`、N3 独立审计全部 `accept`，因此「revise 正确解析 → 实际应用 → 改变最终分析」的工程闭环**未被真实模型行为触发**，仅由离线 mock 测试覆盖。两处 F 均为真实、已正确拒绝（HTML 实体逐字不匹配、max_tokens 截断），未伪造通过。

---

## 1. 执行概况（事实）

| 项 | 值 |
|----|----|
| 输入 | `review/P7B_CODEX_AUDIT_V2/public/dev_samples.jsonl`（12 条冻结，input hash 门通过） |
| 臂 | N0 规则基线 / N1 first_pass / N2 self_review / N3 independent_audit |
| 结果槽 | 48（= 12 × 4） |
| 付费调用 | 34（预期 36；减 2：1 样本 N1 失败 → N2/N3 跳过） |
| 模型 | `deepseek-flash`（`thinking` 关闭，`response_format=json_object`，`max_tokens=1000`，`tools` 禁用） |
| 消费 | spent $0.0676146 / actual $0.02594221 / cap $0.25（cap 为实际 2.6× 上界、actual 9.6× 上界） |
| usage | input 62,359 / output 12,583 / cached_input 26,752；unknown_usage 0 |
| 槽状态 | ok 44 / F 2 / M 0 / upstream_blocked 2 |
| 合规率 | N0 12/12 · N1 11/12 · N2 10/12 · N3 11/12 |
| N2 decisions | `confirm` 10（全部） |
| N3 verdicts | `accept` 11（全部） |

---

## 2. 重点验证：`revise` 动作的工程闭环（P7B.6C 协议核心）

**结论（事实，不含语义判断）**：本轮真实模型在 12 样本上**未产生任何 `revise`**。

| 指标 | N2 self_review | N3 independent_audit |
|------|----------------|----------------------|
| `revise` 次数 | **0** | **0** |
| `revise_parsed`（decision==revise 且 revised_internal 落地） | 0 | 0 |
| `revise_changed_final`（解析且最终 analysis ≠ N1 初稿） | 0 | 0 |
| 其余动作分布 | confirm 10 | accept 11 |

**含义**：

1. 工程闭环（revise 被解析、`revised_internal` 落地、`_finalize` 应用并改变最终 analysis）在**代码层已由离线 mock 测试覆盖**，但**真实模型未触发**该路径——因为 `deepseek-flash` 对全部成功的 N2 自审返回 `confirm`（保留初稿）、对全部 N3 审计返回 `accept`（保留分析师输出）。
2. **不得将「审计动作名」等同「有效纠错」**（协议明确要求）：本轮 0 次 revise 意味着**无法用真实模型行为实证**「revise 能实际改变最终分析」；同理 N3 全 `accept` 亦不能证明审计「有效发现并纠正了错误」——审计是否**漏检**（对含错初稿仍 accept）属**语义正确性**，须由后续 Codex 独立评分裁决，本轮不作任何结论。
3. 因此 `revise_verification.json` 的 0 值是对「真实模型从未选择修订」的**诚实记录**，不是「修订路径已通过真实验证」。该限制明确保留。

---

## 3. 两处 F 失败（真实、已正确拒绝，未伪造）

| 样本 | 臂 | 状态 | 根因（事实） |
|------|----|------|--------------|
| `v2-dfef14147309f718`（PG） | N1 first_pass | `contract_invalid` → F | 模型引用的证据文本与 source 非逐字匹配：源 `summary` 含 HTML 实体 `&amp;`（及多处连续空格），模型引用时已解码/规范化，确定性 `locate_verbatim` 正确判定「非逐字子串」并拒绝整份契约（5 字段同因）。N1 失败 → N2/N3 标记 `upstream_blocked`（2 槽）。 |
| `v2-0275487fab54796e`（NFLX） | N2 self_review | `invalid_json` → F | 自审输出在 `max_tokens=1000` 上限处被截断（`Unterminated string ... char 4442`），JSON 不完整 → F。**这正是 fail-safe 设计**：截断 → `invalid_json` → F，不产生「看似合规但内容被截断」的伪通过。 |

> 两处均为真实缺陷、被确定性校验/截断护栏**正确拦截**，未重跑、未修改模型输出、未移出分母。

---

## 4. 预算与 usage（事实）

- 34 次调用全部有 usage（`unknown_usage=0`），`models_seen=["deepseek-flash"]`。
- spent $0.0676 ＜ cap $0.25（预检投影 $0.1728 的 39%，实际 $0.0259 的 2.6×）。
- 未发生 `BudgetExceeded`；无传输重试产生的额外 billable token；未自动追加预算、未切换模型。

---

## 5. 封存产物（`output/news_agent_evaluation/p7b6c_dev/`，18 文件 + SHA256SUMS 35 行）

```
execution_config.json        运行配置（模型/预算/输入 hash/prompt 版本/硬约束）
prompts_manifest.json        冻结提示词清单（sha256）
prompts/                     analyst_N1 / reviewer_N2 / auditor_N3 提示词正文
source/ + source_manifest.json   实际执行源码快照（news_agents_v2/*.py + run_p7b5b_formal.py + run_p7b6c_dev.py）
isolation_evidence.json      probe_isolation 真实探测（见 §7）
engineering_manifest.json    工程清单（测试基线 481 / 依赖状态 / 输入 hash）
request_manifest.json        34 调用请求元数据（payload_digest/request_hash/draft_digest）
raw_responses.jsonl          34 条 CallRecord 全文（含脱敏 request_body、raw_response、usage）
final_outputs.jsonl          48 结果槽（含 N0 契约 + N1/N2/N3 analysis + audit/decision）
audit_actions.jsonl          N2/N3 动作与审计字段逐条落盘
validation.json              契约级校验（status / contract_valid / error）
revise_verification.json     §2 的 revise 逐样本核对（0 revise 的诚实记录）
usage.json                   预算/usage 汇总
manifest.json                 运行状态（completed）+ 汇总
SHA256SUMS.txt               全部产物物理字节 SHA-256 收尾
```

**输入 hash 门**：`dev_samples.jsonl` 的 SHA-256 与 `manifest.json` 冻结值一致，未发生输入漂移。

---

## 6. 请求隔离与凭据（事实）

- `request_body` 记录脱敏模型请求（白名单 payload + 冻结指令），**无 API key / 认证头**。
- 精确扫描全部产物：**无 `sk-` + 20+ 十六进制 的 API-key 形状 token**；`Authorization/Bearer` 仅出现在 `source/src/news_agents_v2/deepseek_backend.py` 源码快照（构建鉴权头的代码本身，非泄漏）。
- `model_surface`：`no_tools_field=true`、`whitelist_keys_only=true`、`no_forbidden_fields=true`（无工具、无文件系统/搜索/执行/仓库上下文）。
- `DEEPSEEK_API_KEY` 仅存在于进程环境变量，未打印、未写任何文件。

---

## 7. OS 权限隔离：未部署（如实记录，不伪造 passed）

`probe_isolation` 真实探测：`private_dir` 与 `public_dir` 均 `mode_octal=0o777`、`world_readable=true`；三条路径拒绝测试（含父目录穿越 `public\..\private\...`）全部 `readable=true`；`os_isolation_status = "blocked"`。

按已修订协议（P7B.6B §2.4）采用「可信运行器 + 严格 API 请求隔离」（§6），OS 级 ACL/容器/只读挂载隔离**未部署保留为明确限制、不伪造 passed**。

---

## 8. 未触碰项（事实）

未读 `private/` 参考答案/逐样本评分/rubric；未修改冻结参考/评分/正式测试集（66 样本）；未重跑正式实验；未新增算法/扩大数据集；未安装 Docker；未 git commit/push。

---

## 9. 遗留限制与下一步

1. **`revise` 工程闭环未被真实模型行为实证**（0 次 revise，§2）——真实模型在 dev 集上从不选择修订；该路径仅由离线 mock 测试覆盖，语义层「修订是否必要/审计是否漏检」待 Codex 独立评分裁决。
2. **两处 F 的语义层含义未评估**：PG 的 HTML 实体逐字不匹配暴露 source 文本含 HTML 实体（`&amp;`）的**数据预处理问题**；NFLX 的 `max_tokens=1000` 截断暴露自审输出较长时的**上限风险**。二者均为真实缺陷、已正确拦截，但**是否需在 P7B.6D 前修复（如输入侧 HTML 实体解码）属协议决策**，本轮不擅自改动冻结输入。
3. **N3 审计全 `accept`**：不能据此判断审计有效；是否存在「应 reject/revise 却 accept」的漏检，由 Codex 独立评分裁决。
4. **OS 权限隔离未部署**：保留限制（§7）。

**下一步**：等待 GPT 决定是否批准 P7B.6D（及是否先处理 PG 样本的 HTML 实体问题）。本轮完成 P7B.6C 后即停止，未进入 P7B.6D、未做最终交付打包。

---

**本阶段完成：P7B.6C 真实开发集验收已执行并封存全部产物；核心发现为真实模型 0 次 revise（工程闭环未由真实行为触发）。停止，等待 GPT 审核并决定 P7B.6D。**
