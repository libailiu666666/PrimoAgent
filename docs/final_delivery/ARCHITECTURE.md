# 系统架构

## 一、三条轨道（明确区分，不混用）

| 轨道 | 代码位置 | 状态 | 说明 |
|---|---|---|---|
| 确定性研究主线（Track A） | `src/data/` `src/experts/` `src/fusion/` `src/risk_optimizer/` `src/credit/` `src/regime/` `src/research/` | 主线核心，已完成 | PIT 数据 → 结构化专家 → 融合 → 风险优化 → Decision Passport |
| LLM 新闻理解实验（Track B / P7B） | `src/news/` `src/news_evidence/` `src/news_agents/` `src/news_agents_v2/` | 独立实验轨道 | 四臂 N0/N1/N2/N3，Codex 五字段契约，严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48 |
| 旧 5-agent LangGraph 原型 | `src/agents/` `src/workflows/` | 旧原型，非主线 | 数据采集→技术分析∥新闻情报→组合管理→风险管理→CSV+回测 |

**关键边界**：确定性主线（Track A）**不含任何 News/LLM**，与旧原型、新闻实验轨道在代码层面完全分离；`src/research/` 统一离线入口只读复用冻结模块，不复制算法。

## 二、确定性主线六层（P6 统一入口）

`scripts/experiments/run_research_entry.py` 把六层串起来，全部复用冻结模块：

| 层 | 冻结来源 | 复用 |
|---|---|---|
| 数据 | `src/data/`（Tiingo 价格缓存，历史模式网络守卫） | `load_context` |
| 专家 | `src/experts/`（Technical + Fundamental 状态） | `resolve_expert_layer` |
| 评价 | `output/aligned_evaluation/v1`（冻结对齐评价） | `expert_index` |
| 融合 | `output/dynamic_weights/v1`（冻结 W0–W3 权重） | `resolve_fusion_layer` |
| 风险 | `src/risk_optimizer/`（R0/R1/R2/R3/Fixed） | `run_p5b_backtest` |
| 执行 | `src/fusion/p3_execution.py`（现金安全、T close→T+1 open） | `run_p5b_backtest` |

已验证组合注册表 `VALIDATED_MODES`（15 条）：`b1/w0 × {r0,r1,r2,r3,fixed_exposure}`，`b2/b3/w1/w2/w3 × {r0}`。未验证组合被 `resolve_validated_combos` 拒绝并抛 `ValueError`。

## 三、Decision Passport v1

每份 Passport = **不可变 decision_body** + **事后追加的 execution 块**：

```
passport_version / passport_id / generated_at
decision_body   { base, cost_bps, data_time, experts, fusion, risk }
execution       { execution_date, n_fills, totals, constraint_checks, fills }
```

- **data_time**：fold_id / anchor_id / anchor_date / feature_as_of(T 收盘) / signal_generated_at(T 收盘) / execution_at(T+1 开盘) / data_source / data_version / config_hash / input_evidence_hash。
- **experts**：每专家 expert_id / signal_id / state_id / 版本 / available / carried_forward / target / evidence_ids（NA → null，不伪造）。
- **fusion**：w0–w3 有（method / weights / n_global / n_regime / regime / fallback），单专家/等权为 null。
- **risk**：method / original_target / estimated_vol / vol_scale_k / expected_turnover / risk_target_not_reached 等。
- **execution**：逐笔 fill（symbol/direction/qty/fill_price/notional/commission/slippage/时间戳）+ 约束校验（causal_order / nonnegative_weights / no_leverage / cash_safe / positions_within_universe）。

设计原则：passport_id 确定性唯一（sha256 前 16 位）；决策时与事后执行分离（execution 永远无法改写 decision_body）；input_evidence_hash 保证输入证据可追溯。

## 四、旧 5-agent LangGraph 原型

`data_collection → [technical_analysis ∥ news_intelligence] → portfolio_manager → risk_manager → CSV`，风险阶段含 Adaptive Regime Detection（rolling drawdown + trend + vol → Bear/Neutral/Bull）。该原型依赖 Tiingo/Finnhub/DeepSeek API 与实时网络，**非历史研究主线**。

## 五、目录结构

```
src/                  17 个包，~130 个 .py 文件
  data/ experts/ fusion/ risk_optimizer/ credit/ regime/ research/   # 确定性主线
  news/ news_evidence/ news_agents/ news_agents_v2/                  # 新闻实验轨道
  agents/ workflows/                                                 # 旧原型
scripts/              data/ quality/ diagnostics/ experiments/（17 个实验脚本）
tests/                13 个包，66 个测试文件
demo/                 离线演示数据与运行器
docs/                 技术文档 + plans/（阶段报告）+ data/ + reports/
```

## 六、设计约束

- **历史模式强制**：`load_context` 开启 `historical_mode`，任何实时数据或外部 LLM 调用抛 `HistoricalModeViolation`。
- **只读复用**：统一入口只 READ 冻结产物，不修改冻结算法/协议/结果。
- **NA 不伪造**：冻结产物缺失字段一律记 `null`（测试 `test_build_passport_structure_and_na_fields` 锁定）。
