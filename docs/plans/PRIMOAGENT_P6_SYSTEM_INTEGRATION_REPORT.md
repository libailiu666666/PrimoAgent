# PrimoAgent P6 — 系统集成、Decision Passport 与研究闭环

- 日期：2026-12-10（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 前置：P5B（Risk Optimizer 核心对照实验，已审核）
- 性质：**系统集成 + 只读闭环**。新增 `src/research/` 统一离线研究入口、Decision Passport v1、决策回放与审计；**未修改任何冻结算法/协议/结果，未运行新收益实验，未下载新数据，未进入时间外验证，未执行 git 写操作。**
- 对应 P6 规范 Section 2（统一入口）、Section 3（Passport）、Section 4（回放）、Section 7（Git 清单）、Section 8（测试与输出）、Section 9（最终汇报）。

> 本文区分「事实」（可从产物复算）与「推断」。完成后停止，等待 GPT 审核。

---

## 1. 结论速览（事实）

| 项 | 结果 |
|---|---|
| 新增源码 | `src/research/`（6 文件）+ `scripts/experiments/run_research_entry.py` |
| 新增测试 | `tests/research/`（4 文件，10 项） |
| 全量测试 | **285 passed**（275 既有无回归 + 10 新增） |
| Decision Passport | **3510 份**（15 个已验证 base×mode 策略，5 fold，@10bps） |
| 回放审计 | **7 个代表性真实案例，全部 reproducible=True、PIT 合规、约束合规、Passport 有效** |
| 校验问题 | **0** |
| 冻结模块改动 | **零**（`src/fusion/`、`src/risk_optimizer/` 只读复用） |

---

## 2. 统一离线研究入口（P6 Section 2）

### 2.1 六层审计（事实）

统一入口把六层串起来，全部复用冻结模块，未复制算法：

| 层 | 冻结来源 | 入口复用 |
|---|---|---|
| 数据 | `src/data/`（Tiingo 价格缓存，历史模式网络守卫） | `load_context` |
| 专家 | `src/experts/`（Technical + Fundamental 状态） | `resolve_expert_layer` |
| 评价 | `output/aligned_evaluation/v1`（冻结对齐评价） | `expert_index` |
| 融合 | `output/dynamic_weights/v1`（冻结 W0–W3 权重） | `resolve_fusion_layer` |
| 风险 | `src/risk_optimizer/`（R0/R1/R2/R3/Fixed） | `run_p5b_backtest` |
| 执行 | `src/fusion/p3_execution.py`（现金安全、T close→T+1 open） | `run_p5b_backtest` |

### 2.2 入口能力（事实）

`src/research/entry.py::run_unified_research` 提供：

- 支持 B1/B2/B3、W0/W1/W2/W3 七个基础策略 × R0/R1/R2/R3/Fixed 五种风险模式，但**只运行已验证组合**（`VALIDATED_MODES` 注册表 15 条，`resolve_validated_combos` 拒绝未验证组合并抛 `ValueError`）。
- 支持 fold / 日期范围 / 成本档 / 数据版本配置。
- 历史回放（`replay_decision`）+ 完整日志（results / equity / fills / passports）。
- **历史模式强制**：`load_context` 开启 `historical_mode` 网络守卫，任何实时数据或外部 LLM 调用都会抛 `HistoricalModeViolation`。
- **与旧应用入口明确区分**：旧 LangGraph 5-agent 应用入口在 `src/workflows/`；本入口在 `src/research/`，纯确定性、无 News/LLM。

### 2.3 已验证组合注册表（事实）

| base | 已验证风险模式 |
|---|---|
| b1, w0 | r0 / r1 / r2 / r3 / fixed_exposure |
| b2, b3, w1, w2, w3 | r0（仅 P3 验证） |

共 15 条。B0（SPY 持有）为单资产市场参考，不在 5 日锚点网格内，明确排除。

---

## 3. Decision Passport v1（P6 Section 3）

### 3.1 结构（事实）

每份 Passport = **不可变 decision_body** + **事后追加的 execution 块**：

```
passport_version / passport_id / generated_at
decision_body   { base, cost_bps, data_time, experts, fusion, risk }
execution       { execution_date, n_fills, totals, constraint_checks, fills }
```

- **data_time**：fold_id、anchor_id、anchor_date、feature_as_of(T 收盘)、signal_generated_at(T 收盘)、execution_at(T+1 开盘)、data_source、data_version、config_hash、input_evidence_hash。
- **experts**：expert_id、signal_id/state_id、signal_version/state_version、available、signal_generated_at、carried_forward、n_carried_forward_symbols、target、evidence_ids。
- **fusion**（w0–w3 有，单专家/等权为 null）：fusion_method、expert_weights、n_global/n_regime、regime、regime_threshold_version、fallback_to/fallback_reason、outcome_available_at。
- **risk**：risk_method、original_target、estimated_vol、vol_window、n_returns、vol_scale_k、expected_turnover、turnover_eta、turnover_controlled、first_build、risk_adjusted_target、final_target、final_stock_exposure、target_vol、turnover_budget、fixed_exposure、risk_target_not_reached。
- **execution**：逐笔 fill（symbol、direction、qty、fill_price、notional、commission、slippage、时间戳）+ 约束校验（causal_order / nonnegative_weights / no_leverage / cash_safe / positions_within_universe）。

### 3.2 关键设计原则（事实）

- **passport_id 唯一且确定**：16 位 hex = sha256(base, mode, fold_id, anchor_id, cost_bps, data_version) 前 16 位。
- **NA 字段明确标记为 null，不伪造**：冻结产物无 `signal_id` / `state_id` / `maturity_eval_id` → 一律记 `null`（测试 `test_build_passport_structure_and_na_fields` 锁定）。
- **决策时 vs 事后执行分离**：decision_body 在决策收盘冻结（不可变），execution 在 T+1 开盘成交后单独追加，事后执行永远无法改写决策时主体。
- **input_evidence_hash**：对决策时全部输入（base/mode/fold/anchor/original_target/expert_layer/fusion_layer/data_version/config_hash）做 sha256，保证输入证据可追溯。

### 3.3 产出（事实）

`output/decision_passports/v1/`：

- `passports/`（15 个策略 JSON，共 3510 份 Passport）
- `replay/`（7 个回放审计 JSON）
- `schema.json`（Passport v1 字段说明）
- `manifest.json`（数据/配置哈希、组合清单、校验问题）
- `validation.json`（n_passports=3510、validation_problems=[]、7 案例回放摘要）

---

## 4. 决策回放与审计（P6 Section 4）

### 4.1 回放方法（事实）

`src/research/replay.py::replay_decision` 从冻结输入重跑冻结执行引擎，逐字段核对冻结决策日志：

- **P5B 风险臂（b1/w0 × r0/r1/r2/r3/fixed）**：核对 P5B `decision_logs/*.json` 完整权重向量（权重容差 1e-9、标量 1e-6）。
- **P3 融合臂（w3 等 R0）**：核对 P3 `decision_logs/decision_logs.csv`（selected_symbols + w_technical/w_fundamental + regime/fallback）。
- **PIT 因果不变量**：逐笔校验 `feature_as_of ≤ signal_generated_at < execution_at`。
- **约束校验**：非负权重、无杠杆（final_stock_exposure ≤ 1）、现金安全。

### 4.2 七个代表性案例（事实，全部通过）

| 案例 | base/mode | 回放来源 | reproducible | pit_ok | constraints_ok | passport_valid |
|---|---|---|---|---|---|---|
| 牛市(Bull) | w3/r0 | p3 | ✓ | ✓ | ✓ | ✓ |
| 震荡(Neutral) | w3/r0 | p3 | ✓ | ✓ | ✓ | ✓ |
| 熊市(Bear) | w3/r0 | p3 | ✓ | ✓ | ✓ | ✓ |
| W3 样本不足回退 | w3/r0 | p3 | ✓ | ✓ | ✓ | ✓ |
| R1 波动率降杠杆 | b1/r1 | p5b | ✓ | ✓ | ✓ | ✓ |
| R2 换手控制 | w0/r2 | p5b | ✓ | ✓ | ✓ | ✓ |
| R3 风险目标未达 | w0/r3 | p5b | ✓ | ✓ | ✓ | ✓ |

- 三个 regime 案例验证「融合公式可审阅」；W3 回退案例验证 `fallback_to=w2` 可复现；R1/R2/R3 案例验证「风险调整可审阅」与完整决策链复现。
- 全部案例 `frozen_log_found=True`、`n_mismatches=0`，无未来数据泄漏（`no_leakage=True`）。

---

## 5. 测试与输出（P6 Section 8）

### 5.1 新增测试（事实）

| 文件 | 测试 | 覆盖 |
|---|---|---|
| `tests/research/test_passport.py` | 4 | passport_id 确定性/唯一性、结构+NA 字段、risk_target_not_reached 标记、validate 捕获问题 |
| `tests/research/test_entry.py` | 4 | 已验证组合注册表、组合展开/拒绝、统一入口签发 Passport |
| `tests/research/test_replay.py` | 2 | 回放案例选择（≥5）、回放可复现+PIT+约束 |

### 5.2 全量测试（事实）

`python -m pytest -q --import-mode=importlib` → **285 passed**（77s），275 既有测试无回归。

### 5.3 输出产物（事实）

- `output/decision_passports/v1/`（见 §3.3）
- `docs/plans/PRIMOAGENT_P6_SYSTEM_INTEGRATION_REPORT.md`（本文）
- `docs/plans/PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md`（结果核验 + 消融 + 方向衔接）

**复现命令**：

```bash
python -m scripts.experiments.run_research_entry
# 可选：--bases b1,w0 --modes r0,r1 --folds 0,1 --cost-grid 10
```

---

## 6. Git checkpoint 准备（P6 Section 7）

> 本节仅为**清单与建议**，未执行任何 git add/commit/push/reset/clean。

### 6.1 仓库当前状态（事实）

- 分支 `main`；最近提交 `0d70bdc perf(data): cache PIT fundamentals for walk-forward queries`（Gate 2 / P2 时期）。
- P3 之后的全部成果（报告、源码、产物）均为**未跟踪**状态。

### 6.2 文件级检入分类

**应纳入检入（源码 / 测试 / 协议 / 清单 / 报告）**：

| 类别 | 文件 |
|---|---|
| 源码 | `src/research/__init__.py`、`constants.py`、`context.py`、`passport.py`、`entry.py`、`replay.py` |
| 测试 | `tests/research/conftest.py`、`test_passport.py`、`test_entry.py`、`test_replay.py` |
| 脚本 | `scripts/experiments/run_research_entry.py` |
| 报告 | `docs/plans/PRIMOAGENT_P6_SYSTEM_INTEGRATION_REPORT.md`、`PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md`，以及 P1–P5B 全部报告 |
| 清单/校验（小文件） | `output/decision_passports/v1/{schema,manifest,validation}.json`；各阶段 `manifest.json` / `protocol.json` / `validation.json` |

**应排除（大体积数据 / 敏感 / 可再生）**：

| 类别 | 文件 | 原因 |
|---|---|---|
| 敏感 | `.env`、`.env.example` | 密钥模板 |
| 原始数据 | `data/`（1.7G） | 原始行情缓存 |
| 大体积产物 | `output/decision_passports/v1/passports/`、`replay/`（76M）；`output/risk_experiments/p5b_v1/{equity,fills,decision_logs,figures}/`（133M）；`output/fusion_experiments/p3_v1/{equity,fills,decision_logs,figures}/`（62M） | 可由 CLI 从冻结输入复现 |
| 缓存 | `output/cache/`、`output/yfcache/` | 已有 .gitignore |

### 6.3 建议新增 .gitignore 规则（不执行）

```gitignore
# PrimoAgent: 敏感模板与原始数据
.env.example
data/

# PrimoAgent: 大体积可复现产物（保留 manifest/protocol/validation/schema 与 results.csv 等小汇总）
output/decision_passports/v1/passports/
output/decision_passports/v1/replay/
output/risk_experiments/p5b_v1/equity/
output/risk_experiments/p5b_v1/fills/
output/risk_experiments/p5b_v1/decision_logs/
output/risk_experiments/p5b_v1/figures/
output/fusion_experiments/p3_v1/equity/
output/fusion_experiments/p3_v1/fills/
output/fusion_experiments/p3_v1/figures/
```

### 6.4 本地 checkpoint 命令（供 GPT 审核后执行，本轮不执行）

```bash
# 1) 按分类暂存（非 -A，避免误纳敏感/大文件）
git add src/research tests/research scripts/experiments/run_research_entry.py
git add docs/plans/PRIMOAGENT_P6_SYSTEM_INTEGRATION_REPORT.md docs/plans/PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md
git add output/decision_passports/v1/schema.json output/decision_passports/v1/manifest.json output/decision_passports/v1/validation.json

# 2) 本地提交（不 push）
git commit -m "feat(research): P6 unified offline entry + Decision Passport + replay audit"

# 3) 如需纳入冻结输入哈希（小文件），另行确认后逐个 add
# git add output/aligned_evaluation/v1/manifest.json output/dynamic_weights/v1/manifest.json
```

---

## 7. 最终汇报（P6 Section 9）

1. **统一入口用法**：`python -m scripts.experiments.run_research_entry [--bases ... --modes ... --folds ... --cost-grid ...]`，只运行已验证组合，历史模式强制断网。
2. **Passport 结构**：不可变 decision_body（data_time/expert/fusion/risk）+ 事后 execution，NA 字段记 null、不伪造，passport_id 确定性唯一。
3. **真实案例**：3510 份 Passport（15 策略 × 5 fold @10bps）+ 7 个回放案例全部可复现。
4. **回放一致性**：P5B 臂核对完整权重向量、P3 臂核对融合元数据，0 不匹配；PIT/无杠杆/现金安全全部合规。
5. **消融结论**：见 `PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md`（7 项消融全部已核验，W3−W2 增量机制不可辨识，News/LLM/Calibration/时间外明确未做）。
6. **研究限制**：2022–2026 历史区间（非盲集）、重叠窗口非 IID、两专家相对差。
7. **News/LLM + 原项目剩余工作**：Track B 新闻仅 844 有效专家标的日、八股三路有效为零；原「金融网络安全态势感知」正式立项材料缺失，待人工确认。
8. **Git 清单**：见 §6，源码/测试/报告/清单纳入，敏感与大体积产物排除，命令待 GPT 审核后执行。
9. **全量测试**：285 passed，无回归。
10. **新增/修改文件**：`src/research/`（6）、`tests/research/`（4）、`scripts/experiments/run_research_entry.py`（1）、`docs/plans/`（2 报告）、`output/decision_passports/v1/`（产物）。
11. **阻塞项**：无技术阻塞。原立项材料缺失为**人工确认项**，非技术阻塞。

**本轮系统集成与决策闭环已完成，未修改冻结协议、未调参、未开发新权重算法、未实现 Calibration、未运行新收益实验、未下载新数据、未进入时间外验证。停止，等待 GPT 审核。**
