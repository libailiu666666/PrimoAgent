# PrimoAgent P7B.6B — 隔离环境部署与最终运行验收报告

**状态**：隔离协议已调整（GPT 事前修订，2026-12-12：不再强制 Docker/独立账户，改「可信运行器 + 严格 API 请求隔离」）；工程与离线验收已完成；OS 权限隔离未部署（保留明确限制，不伪造 passed）
**日期**：2026-12-12
**范围**：补齐 P7B.6A 验收证据；隔离环境部署（→ 协议调整为可信运行器 + 严格 API 请求隔离）；开发集离线端到端验收；真实运行前准备（P7B.6C 命令与预算）；测试与交付。

---

## 0. 一句话结论

P7B.6A 的「诚实探测」已推进为「实际部署」：离线工程侧**全部补齐并新增 2 条验收测试**（全量 481 passed = 479 基线 + 2 新增）。运行环境 OS 级隔离在本机经真实探测确认**不可部署**（无 Docker、无 Windows Sandbox、非管理员、WSL2 自动挂载宿主盘可读私有目录）后，**GPT 事前修订协议**：不再强制 Docker/独立 OS 账户，改采「**可信运行器 + 严格 API 请求隔离**」，并**保留 OS 权限隔离未部署的明确限制、不伪造 passed**（详见 §2.4）。所有修复集中在版本化源码，未触碰冻结参考/评分/正式测试集，未发付费请求。

---

## 1. §1 补齐 P7B.6A 验收证据（六项核查 + 一处遗留硬编码）

### 核查结果与修复

| 项 | 核查结论 | 动作 |
|----|----------|------|
| (a) N0 五字段契约 | **缺口**：N0 仅落 `analysis`，缺 Codex `contract`，与 N1/N2/N3 不可比 | **已修复**：N0 经 `internal_to_codex(n0, inp)` 落 `contract`，四臂同一契约可比 |
| (b) N0 元数据确定性 | **通过**：`sample_id/target_ticker/model_version/prompt_version` 全部来自确定性规则（`rule_baseline_analysis_v2`），无模型伪造 | 记录 |
| (c) runner/scorer 引文一致性 | **一致（正式路径）**：正式 run 走 `_parse_contract`→`locate_verbatim`（逐字段确定性）；`validate.py` 的 `span in text` 是 v2 mock 路径遗留（`validation.json` 明确不重复 text() 子串校验）；scorer 的 `citation_verbatim_rate_with` 只消费独立评估预计算的 `verbatim_ok` 集 | 记录 |
| (d) SHA256SUMS 时机 | **通过**：`write_post_run_artifacts` 末尾对全部产物（含 prompts/ 与 manifest.json 自身）收尾生成 | 记录 |
| (e) 封存覆盖（source + HTTP body） | **缺口**：源码未被快照（且 git 未跟踪 `news_agents_v2`）；HTTP 请求体只落 hash 不落内容 | **已修复**：新增 `source/` 目录 + `source_manifest.json`；`CallRecord` 新增 `request_body` 字段落 sanitized 请求 |
| (f) 修复前历史源码快照 | **无独立 git 快照**：`.git` 只跟踪更早的 Gate1/2 阶段（8 个 commit 均与 P7B 无关），`src/news_agents_v2/`、`scripts/experiments/run_p7b*.py`、`review/`、`output/news_agent_evaluation/` 全部 untracked | 如实记录，不伪造历史 |

### 额外修复：`isolation_evidence.json` 仍是硬编码

P7B.6A §7 新增了 `isolation_probe.py` 并配测试，但**编排脚本 `write_pre_run_artifacts` 仍写死** `"DELL (getpass user=DELL...)"`、`"drwxr-xr-x (755, world-readable)"` 等描述，未接线真实探测。本轮改为：

```python
isolation = probe_isolation(PRIVATE_DIR, PUBLIC_DIR)
isolation["probe_at"] = datetime.now(timezone.utc).isoformat()
```

真实运行时探测（`os.stat` 权限位 / `getpass` 身份 / 三条路径 `read(0)` 拒绝测试）替换硬编码，结论由 `os_isolation_status` 给出。

### 改动清单

| 文件 | 动作 | 对应项 |
|------|------|--------|
| `scripts/experiments/run_p7b5b_formal.py` | 改（N0 契约 / source 快照 / probe_isolation 接线） | (a)(e) + 额外 |
| `src/news_agents_v2/deepseek_backend.py` | 改（CallRecord 新增 `request_body`） | (e) |
| `src/news_agents_v2/adapter.py` | 改（`codex_to_internal` 整条弃权 uncertain_fields 修复） | §3 发现 |
| `tests/news_agents_v2/test_deepseek_backend.py` | 新增 1 测试 | (e) |
| `tests/news_agents_v2/test_offline_e2e.py` | 新增（离线四臂端到端） | §3 |

---

## 2. §2 隔离运行环境部署 —— 经 GPT 修订，改采「可信运行器 + 严格 API 请求隔离」

**目标**：私有参考答案对运行进程不可读（含绝对路径/父目录穿越），白名单输入可读，模型无工具。

**本机实测（真实探测，非声明）**

| 探测项 | 观测值 |
|--------|--------|
| Docker | `docker: command not found` —— 未安装 |
| Windows Sandbox | 不可用（Windows 11 Home，无 Sandbox 组件） |
| 管理员权限 | 当前会话非管理员 |
| WSL2 | 存在 Ubuntu-22.04，但**自动挂载 /mnt/c、/mnt/d、/mnt/e 读写** |
| WSL 读私有目录 | `wsl -e sh -c 'ls /mnt/c/.../review/P7B_CODEX_AUDIT_V2/private/'` 成功列出 `reference_annotations_test.jsonl` 等 —— WSL 用户 `libailiu` 可读宿主私有文件 |
| 本机进程读私有目录 | `probe_isolation` 三路径拒绝测试全部 `readable=true`，`mode_octal=0o777`，`world_readable=true` |

> **结论（事实）**：本机无任何 OS 级隔离可用（无容器、无沙箱、无 ACL、WSL 自动挂载宿主盘），三路径拒绝测试全部 `readable=true`、`mode_octal=0o777`、`world_readable=true`。**如实记录，不伪造通过。** 经 GPT 事前修订（§2.4），真实运行**不再以部署 OS 级隔离为前提**，改采「可信运行器 + 严格 API 请求隔离」，OS 权限隔离未部署保留为明确限制。下方三种部署路径降级为**可选加固参考**，非本轮强制项。

**三种部署路径（可选加固参考，经 §2.4 修订后非本轮强制项）**

1. **Docker Desktop（推荐）**：安装 Docker Desktop → 容器内跑实验，**禁止 `-v` 挂载整个 repo / 用户目录 / review / private**；只把 `public/` 输入复制进容器，`private/` 留在宿主。
2. **最小权限 Windows 账户 + ACL**：新建非管理员用户 → `icacls <repo>\review\P7B_CODEX_AUDIT_V2\private /inheritance:r /grant:r <该用户>:(OI)(CI)N`（或 deny 读）→ 以该用户运行实验。
3. **WSL 关闭 automount**：`/etc/wsl.conf` 加 `[automount]\nenabled=false` → `wsl --shutdown` 重启 → 仅把 `public/` 以只读方式单独挂载。较脆弱，不推荐。

**验收标准（部署后逐项回填）**：`probe_isolation` 返回 `os_isolation_status == "passed"`（三路径拒绝测试全部 `readable=false` 且 `world_readable=false`），且白名单输入 `public_inputs` 可读、`model_surface` 干净。

### 2.4 事前协议调整（GPT 修订，2026-12-12）

**调整范围**：真实运行环境要求**不再强制** Docker / 独立 OS 账户 / WSL automount 关闭；**仅针对补充实验的运行环境要求**，不追溯修改此前实验（P7B.5B/P7B.6A）已记录的隔离偏差。

**替代方案 —— 可信运行器 + 严格 API 请求隔离**：

1. 仅向模型发送**白名单输入、冻结提示词、通用契约及共享初稿**；
2. **禁止所有外部工具**（无文件系统/搜索/执行/仓库上下文）；
3. **不读取私有参考答案**；
4. 保存**完整脱敏 HTTP 请求体**（`CallRecord.request_body`，无 API key / 认证头）；
5. 封存**实际执行源码及全部产物**（`source/` + `source_manifest.json` + `SHA256SUMS`）；
6. **验证推理执行路径**不存在私有答案读取或拼接（§1(e) source 快照 + 请求体审计）；
7. 后续由 **Codex 独立核验**全部真实请求；
8. **保留 OS 权限隔离未部署的明确限制，不伪造 passed**（`probe_isolation` 仍如实记录 `0o777` / 三路径可读）。

---

## 3. §3 开发集离线端到端验收

**方法**：`test_offline_e2e.py` 用 `_QueueClient` 注入 canned 响应，跑 `run_p7b5b_formal.run_input` 的完整四臂编排（N0 规则基线 / N1 first_pass / N2 self_review / N3 independent_audit），读 `public/dev_samples.jsonl`（12 样本），零网络、不读 private、不碰正式测试集。

**验收点（全部通过）**

- 每样本产出 4 结果槽，`N0/N1/N2/N3` 均带五字段 Codex 契约（N0 契约可比性修复生效）。
- N1/N2/N3 状态 `ok`；N2 `confirm`、N3 `accept→confirm` 映射正确落地。
- `CallRecord.request_body` 落盘 sanitized 请求，`json.dumps` 无 `Authorization`/`Bearer`（无 API key）。
- 12 样本 × 3 调用 = 36 次离线调用，零网络。

**过程中发现并修复一个真实后端缺陷**：合法「整条弃权」契约（五字段全 `abstain=true`）通过 `_parse_contract`/`validate_codex_contract`，但 `codex_to_internal` 未把 article 层与 target_impact 层的 null 字段写入 `uncertain_fields`，触发 `NewsAnalysisV2` 的「每个 null 判断字段需有 uncertain_fields 原因」不变量崩溃（`ValueError`）。已在 `codex_to_internal` 整条弃权分支补全三字段原因，与 `abstain_analysis_v2` 语义一致。该缺陷属 P7B.6A 遗留、由离线 e2e 暴露，非新增算法。

---

## 4. §4 真实开发集验收准备（max_tokens=1000 截断评估）

**评估（离线，不发付费请求）**

- **输入规模**：12 开发样本 title+summary+content 合计 215–836 字符（估计输入 token 61–239）。
- **输出上界（保守估计）**：五字段各引用证据的最坏情形约 **380–611 token**，远低于 1000。
- **经验值**：P7B.5A 开发试点 30 次调用 output 合计 10662 token（均 ~355）；历史记录开发最大 ~951 token（< 1000，约 5% 余量）。

**结论**：`max_tokens=1000` 对 12 开发样本**足够**，最坏估计 ~611、经验最大 ~951 均在上限内。唯一风险是最大 content 样本（836 字符）若模型整段引用全文作证据，输出可能逼近 ~950；**截断为 fail-safe**（JSON 截断 → `invalid_json`/`contract_invalid` 记 F，不静默伪造），不会产生「看似合规但内容被截断」的伪通过。该硬上限保持 P7B.6A 设定不变。

---

## 5. §5 测试与交付

**全量测试（离线，无付费请求）**

| 项 | 结果 |
|----|------|
| 全量单命令 | **481 passed**（`pytest tests/ --import-mode=importlib`） |
| P7B.6A 基线 | 479（457 + 22） |
| P7B.6B 新增 | 2（`test_call_record_captures_sanitized_request_body_without_api_key` + `test_dev_set_offline_e2e_four_arm_pipeline`） |
| news_agents_v2 分块 | 143 passed |
| 说明 | 全量仍需 `--import-mode=importlib` 规避跨目录同名测试模块（与 P7B.5B/P7B.6A 同因） |

**交付状态**

- 工程缺陷修复 + 离线验收证据：**完成**（§1/§3/§4，481 测试通过）。
- 隔离协议：**已调整**（§2.4，GPT 事前修订：可信运行器 + 严格 API 请求隔离；OS 权限隔离未部署保留为明确限制，不伪造 passed）。
- 真实运行：**待 GPT 授权 P7B.6C**（12 条开发集，命令与预算见 §7）；本轮未发付费请求。
- 未触碰冻结参考/评分/正式测试集（66 样本）；未读 private 参考答案/逐样本评分/rubric；API key 未进任何日志/测试/文档；未 git commit/push。

---

## 6. 遗留限制

1. **OS 权限隔离未部署（保留限制，非阻塞项）**：本机无容器/沙箱/ACL，WSL 自动挂载宿主盘，私有目录对当前进程可读（`0o777`，三路径拒绝测试全部可读）。本轮做真实探测并如实报告；经 GPT 事前修订（§2.4），真实运行改采「可信运行器 + 严格 API 请求隔离」，OS 隔离未部署作为**明确限制保留**、不伪造 passed，不再构成启动真实运行的阻塞前置。
2. **P7B.6A 之前的历史源码无 git 快照**：`.git` 仅跟踪更早 Gate1/2 阶段；`news_agents_v2` 及所有 P7B 产物 untracked，修复前源码不可由 git 复现。本轮已补 `source/` 运行时快照，但不回填历史。
3. **`request_body` 新增字段**：仅记录 sanitized 模型请求（白名单 payload + 冻结指令），不含认证头；静态传输参数（stream/response_format/thinking/max_tokens）仍由 `execution_config.json` 单点记录。
4. **整条弃权契约缺陷**：已修复并新增回归覆盖，但未对「模型实际返回整条弃权」做真实运行验证（语义准确性仍待独立评估在真实运行中裁决）。
5. **本轮未做真实模型运行**：语义准确率（ASR）不在本轮范围；`max_tokens=1000` 的服务端遵守情况需后续付费运行时由 usage 佐证。

## 7. §7 P7B.6C 准备 —— 12 条真实开发集验收命令与预算

**输入**：`review/P7B_CODEX_AUDIT_V2/public/dev_samples.jsonl`（12 样本，只读；绝不读 private）。

**调用量**：12 样本 × 3 臂（N1 first_pass / N2 self_review / N3 independent_audit）= **36 次付费调用**；N0 规则基线免费、确定性、不计费。不含传输重试（传输重试不产生额外 billable token）。

**预算（保守上界，沿用正式 run 的参数口径）**

| 项 | 值 |
|----|----|
| 调用数 | 36 |
| 预算上限 `BUDGET_CAP_USD` | **$0.25**（dev pilot 同款 cap） |
| 每调用保守输入 | 4000 token（dev 实测 max 2973，1.35× 余量） |
| 每调用保守输出 | 1000 token（dev 实测 max 951，1.05× 余量） |
| 每调用保守上界 | $0.0048（= 4000×0.6/1M + 1000×2.4/1M） |
| 36 调用保守上界 | **$0.1728** |
| 未知 usage 占位 | $0.006/调用（后端 `PER_CALL_UPPER_COST`）→ 36 调用 $0.216 |
| 实际预期 | **~$0.025**（dev pilot 30 调用实际 $0.0209，36 调用按比例） |

> 结论：cap $0.25 是保守上界 $0.1728 的 1.45×、实际预期 ~$0.025 的 10×，充足；`max_tokens=1000` 截断为 fail-safe（JSON 截断 → invalid_json 记 F，不伪造）。

**执行命令**（待 GPT 授权 P7B.6C 后运行）

```bash
export DEEPSEEK_API_KEY=...          # 当前 shell，缺失即停止；不打印、不写文件
python -m scripts.experiments.run_p7b6c_dev
```

**前置说明**：现有 `scripts/experiments/run_p7b5a_dev_pilot.py` 使用 **P7B.6A 之前的旧后端接口**（`analyst.analyze` 返回 3 元组），与修复后的 `CallRecord` 接口不兼容，直接运行会崩溃。故 P7B.6C 第一步需新增一个**薄开发集运行器**（复用 `run_p7b5b_formal.run_input` + `FormalBudgetGuard`，仅换输入源为 `dev_samples.jsonl`、预算参数为 36 调用/$0.25、输出目录为 `output/news_agent_evaluation/p7b6c_dev/`），**属编排脚本、非新框架/算法/模型**。该脚本将在 P7B.6C 阶段创建；本轮仅记录协议调整与汇报命令预算，不写代码、不调用付费 API。

---

**本阶段完成：隔离协议已调整为「可信运行器 + 严格 API 请求隔离」，OS 权限隔离未部署保留为明确限制（不伪造 passed）。等待 GPT 审核并授权 P7B.6C 真实开发集运行。**
