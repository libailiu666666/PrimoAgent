# PrimoAgent P2：对齐专家评价、动态权重与目标组合融合

- 日期：2026-12-09（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 范围：Track A only（30 股，Technical + Fundamental，只做多，无做空/杠杆/News/LLM/AI Safety/Calibration/Risk Optimizer）。
- 本轮性质：**实现 + 构建 + 诊断**。新增 `src/fusion/` 三个模块与 `tests/fusion/` 测试，构建新派生产物 `output/aligned_evaluation/v1/`、`output/dynamic_weights/v1/`。未修改任何冻结模块/账本/专家定义，未运行组合收益回测，未执行 git 写操作。

> 本文是 P1 协议（`PRIMOAGENT_P1_FUSION_PROTOCOL.md`）的落地实现报告。凡「事实/推导/建议」标注，区分已发生事实与推断。

---

## 0. 交付清单（事实）

新增/修改文件：

| 文件 | 类型 | 说明 |
|---|---|---|
| `src/fusion/__init__.py` | 新增 | 包占位 |
| `src/fusion/aligned_evaluation.py` | 新增 | 对齐专家评价层（P2 §2） |
| `src/fusion/weights.py` | 新增 | W0–W3 权重估计（P2 §3） |
| `src/fusion/portfolio.py` | 新增 | 目标组合融合（P2 §5） |
| `tests/fusion/conftest.py` | 新增 | 合成行情/状态 fixture |
| `tests/fusion/test_aligned_evaluation.py` | 新增 | 12 项测试 |
| `tests/fusion/test_weights.py` | 新增 | 12 项测试 |
| `tests/fusion/test_portfolio.py` | 新增 | 8 项测试 |
| `scripts/experiments/build_aligned_evaluation.py` | 新增 | 评价产物构建 |
| `scripts/experiments/build_dynamic_weights.py` | 新增 | 权重+目标组合+诊断构建 |

冻结模块（`src/experts/`、`src/credit/ledger.py`、`src/regime/detector.py`、`src/data/contracts.py` 等）**零改动**。原 Credit Ledger、ExpertState、Gate 1/2/3B、RegimeDetector 全部保持冻结。

---

## 1. 对齐专家评价（验收项 1）

### 1.1 数据量（事实）

`output/aligned_evaluation/v1/`：

| 指标 | 数值 |
|---|---|
| 评价行数（anchor × expert） | 1002（501 锚点 × 2 专家） |
| 锚点总数 | 501（2016-09-16 ~ 2026-09-11，5 交易日步进） |
| 有效配对锚点（双专家均 valid） | 491 |
| 失败原因（`failure_reason`） | 空集（无 missing_price 失败） |
| Technical：available / unavailable / cash_target / selected | 491 / 10 / 2 / 489 |
| Fundamental：available / unavailable / cash_target / selected | 501 / 0 / 0 / 501 |

- **失败原因分布**：本轮 30 股 Tiingo 调整行情完整，`failure_reason` 为空，未触发「缺行情整锚失败」分支。该分支的语义由测试 `test_missing_price_fails_anchor` 锁定（缺失即整锚失败、不静默重归一）。
- **unavailable 语义**：Technical 有 10 个锚点 `available=False`（历史不足），按协议「全部意见不可用 → unavailable，不解释为现金」，这些锚点不进入跨专家配对（491 = 501 − 10）。
- **cash_target 语义**：Technical 有 2 个锚点「available 但无 signal=+1」→ 100% 现金、现金收益 0；区别于 unavailable。

### 1.2 口径（事实，已实现并测试锁定）

- 锚点：全局固定 5 交易日步进、非重叠；`entry = T+1 open`、`exit = T+5 close`、`feature_as_of = T close`、`outcome_available_at = exit 收盘`。
- `credit = 专家组合 5 日毛收益 − 全池等权 5 日毛收益`；`hit = 1 if credit > 1e-12 else 0`（固定容差 1e-12，`test_hit_zero_when_credit_exactly_zero` 锁定「精确 0 不判为正向超额」）。
- 基准：固定 30 股池等权，双专家完全一致（`test_same_benchmark_both_experts`）。
- 专家目标组合：Technical = 当日 `signal=+1` 等权；Fundamental = 当月有效 Top-10 carried-forward state、`signal=+1` 等权。均从冻结 active-state 快照重构，**不写入 Credit Ledger**。

---

## 2. W0–W3 权重（验收项 2）

全部为**组合级专家权重**（两个标量），非逐股权重；四方法消费同一成熟配对评价历史。

| 方法 | 公式 | 参数 |
|---|---|---|
| W0 | 当前可用专家等权 | — |
| W1 | `p=(hits+1)/(n+2)`，归一化 | 仅当前 fold Train 窗口、train_end 前已成熟；`n<12 → W0` |
| W2 | `p_global=(hits_global+1)/(n_global+2)`，归一化 | 最近 120 交易日（按锚点日）、仅 `outcome_available_at ≤ feature_as_of`；`n<12 → W0` |
| W3 | `p_hat=(n_regime·p_regime + 20·p_global)/(n_regime+20)`，归一化 | 全局 120 日、regime 历史 504 日；`min_global=12`、`min_regime=5`、`λ=20` |

W3 回退链（已实现，测试锁定）：`n_global<12 → W0`；`n_global≥12 但 regime 缺失/regime 样本<5 → W2`；否则 W3。

**未按历史/测试收益调参**；所有参数取自协议常量。

---

## 3. 权重分布诊断（验收项 3、4）

`output/dynamic_weights/v1/dynamic_weights.parquet`：1940 行 = 485 决策锚点 × 4 方法。

每 fold 决策锚点数：fold 0=100、1=100、2=101、3=101、4=83（合计 485；fold 4 为部分测试年）。

### 3.1 W3 按 regime 分层（事实）

| regime | 锚点数 | w_technical 中位数 |
|---|---|---|
| Bull | 286 | ≈ 0.525 |
| Bear | 81 | ≈ 0.50 |
| Neutral | 118 | ≈ 0.49 |

W3 的 `w_technical` 全量分布：min 0.3333 / median 0.5249 / max 0.6241。相邻锚点 `w_technical` 变化：mean ≈ 0.011、max ≈ 0.062（无跳变）。

完整逐 fold × W0–W3 × regime 的 mean/median/P10/P90/max/min、相邻锚点变化、n_global/n_regime 样本数、回退计数见 `output/dynamic_weights/v1/weight_diagnostics.csv`（60 行 = 5 fold × 4 method × 3 regime）。

### 3.2 权重集中度（事实）

- **无极端集中**：W3 `w_technical` 始终落在 [0.33, 0.62]，未出现单一专家权重 ≈ 1 或 ≈ 0 的退化。
- W1（静态）≈ 0.497 / 0.503，W2 在 0.40–0.62 之间波动，W3 向 W2 收缩后区间更窄，符合设计预期。
- 单一专家权重=1 仅可能出现在「另一专家 unavailable」时（availability 重归一），本轮双专家基本全程可用，未见该情形。

---

## 4. 回退计数与原因（验收项 5）

| method | fallback_to | reason | 计数 |
|---|---|---|---|
| w0 | （无） | — | — |
| w1 | （无） | — | 0（Train ≥ 12） |
| w2 | （无） | — | 0（n_global 恒为 23 ≥ 12） |
| w3 | w2 | `regime_samples_below_5` | **8**（fold 3 Bear×4、fold 4 Bear×4） |
| w3 | w0 | — | 0 |

- W3 的 8 次回退全部发生在 2025 年 4–5 月的 **Bear** regime（`n_regime<5`），回退到 W2，符合协议。
- 无 `global_pairs_below_12`、无 `train_pairs_below_12` 触发：`n_global` 全程 = 23（120 交易日 / 5 步进 − 1 未成熟锚点）；Train 窗口样本充足。

---

## 5. 目标组合融合（验收项 6、8）

`output/dynamic_weights/v1/target_portfolios.csv`：485 行（每决策锚点一行，W3 为主方法，回退已内嵌），列 = 11 元数据 + 30 股 + `CASH` + `constraints_ok`。

约束校验（事实）：

| 校验 | 结果 |
|---|---|
| 行数 | 485 |
| 每行权重和 = 1（容差 1e-9） | ✅ 全部通过 |
| 所有头寸非负（≥ −1e-12） | ✅ 全部通过 |
| `constraints_ok` 全 True | ✅ 485 / 485 |
| 显式现金成分 | ✅ 有 `CASH` 列 |
| 约束违规行 | **0** |

融合语义（`src/fusion/portfolio.py`，测试锁定）：`x = w_tech·x_tech + w_fund·x_fund`；不可用专家权重=0、其余重归一；单一专家可用→权重=1；两者均不可用→100% 现金（`no_expert`）；有效现金组合参与权重计算 ≠ unavailable。

**本轮仅输出目标组合，未执行、未回测组合收益。**

---

## 6. 防泄漏与正确性（验收项 7）

| 保障 | 测试 |
|---|---|
| 未来行情不改变过去锚点 | `test_future_bars_do_not_change_past_anchors` |
| W1 仅用 Train（不泄 Cal/Test） | `test_w1_static_train_only_laplace` |
| W2/W3 仅用已成熟配对（`outcome_available_at ≤ feature_as_of`） | `test_w2_global_window_and_maturity` |
| W3 历史记录按**评估锚点**市场状态关联（非未来窗口） | `w3_regime` 实现 + `test_w3_regime_filter_and_shrink` |
| 确定性 | `test_deterministic`（评价层）、`test_deterministic`（融合层） |
| 11/12、4/5 边界 | `test_w2_global_boundary_11_12`、`test_w3_fallback_regime_samples_below_5` |

Regime 时间约束（P2 §4）满足：复用 `output/regime_history/v1/`；fold 级 `threshold_version` 未混用；retrospective Train 标签仅用于 fold 训练完成后的条件历史统计；未修改 Ledger 的 `regime_at_signal`。

---

## 7. 测试结果（验收项 9）

| 项 | 数值 |
|---|---|
| 全量测试 | **199 passed**（`python -m pytest -q --import-mode=importlib`） |
| 既有测试 | 167（无回归） |
| 新增 fusion 测试 | 32（aligned_evaluation 12 + weights 12 + portfolio 8） |

> 说明：仓库存在两个同名测试文件 `tests/data/test_execution_t1.py` 与 `tests/experiments/test_execution_t1.py`（既有现象，非本轮引入），默认 import mode 下会因 basename 冲突报 collection error；用 `--import-mode=importlib` 即可全部收集通过。已在本报告记录，不改动既有测试命名。

---

## 8. 产物清单（事实）

- `output/aligned_evaluation/v1/`：`aligned_evaluation.parquet`（1002 行）、`aligned_pairs.parquet`（491 行）、`manifest.json`。
- `output/dynamic_weights/v1/`：`dynamic_weights.parquet`（1940 行）、`target_portfolios.csv`（485 行）、`weight_diagnostics.csv`（60 行）、`manifest.json`。
- 未覆盖任何冻结产物；构建脚本均带「拒绝覆盖已有产物」保护。

---

## 9. 遗留与阻塞（验收项 11）

- **无阻塞项**。全部 11 项验收已完成。
- 未进入 P3；未修改冻结协议；未执行 git commit/push；未开展投资组合收益实验。

**待 GPT 审核后停止。**
