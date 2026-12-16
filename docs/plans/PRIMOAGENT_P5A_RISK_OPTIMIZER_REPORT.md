# PrimoAgent P5A — Risk Optimizer v1 协议与实现报告

- 日期：2026-12-10（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 性质：**协议冻结 + 模块实现 + 测试**。新增 `src/risk_optimizer/` 与 `tests/risk_optimizer/`，**未运行任何组合收益对照实验**（P5B 冻结协议见 §11）。
- 研究决策（GPT 已审核）：P4A 五项专家历史指标均未证明稳定预测价值 → 停止动态权重公式改进，保留 W0–W3 全部结果，W0 为多专家融合基准；Confidence Calibration 暂缓；本轮转向**组合风险与交易成本控制**。

> 凡「事实/推断」标注区分。本轮只冻结协议、实现模块及测试，不运行正式收益实验。完成后停止，等待 GPT 审核。

---

## 0. 结论速览（事实）

| 项 | 结果 |
|---|---|
| 新增模块 | `src/risk_optimizer/`（6 个源文件，纯函数 + 决策数据类） |
| 新增测试 | `tests/risk_optimizer/`（5 个文件，50 项测试） |
| 全量测试 | **269 passed**（既有 219 项无回归 + 新增 50 项） |
| 冻结模块改动 | **零**（Risk Agent / Gate 2 / Expert / Credit Ledger / W0–W3 / aligned_evaluation / p3_* 全部只读） |
| 正式收益实验 | **未运行**（仅冻结 P5B 协议） |

---

## 1. P4A 口径核验（Section 1，事实）

按 P5A 规范 §1 逐项核验 P3 / P3.1 / P4A 报告与冻结产物，结论如下（仅记录澄清，不覆盖原报告/产物）：

1. **五日结果窗口确实不重叠，与滚动历史估计窗口必须区分**：`anchor_indices(dates, step=5, horizon=5)` 返回 `i ∈ {0,5,10,…}` 且 `i+5 < len`。锚点 `i` 的结果窗口 = 入场 `dates[i+1]` 到退出 `dates[i+5]`（5 个交易日），下一锚点 `i+5` 的窗口 = `dates[i+6]` 到 `dates[i+10]`——**结果/评价窗口严格非重叠**（step = horizon = 5）。冻结产物 `aligned_evaluation.parquet` 的 501 个锚点日期（2016-09-16 起）相邻间隔为 7 个自然日（5 个交易日，含节假日 8/10/11 日）。**但**用于估计历史表现的滚动窗口（R1 的 60 日、W2 的 120 日、W3 的 504 日）在相邻锚点间**高度重叠**——这是「评价窗口非重叠」与「历史估计窗口重叠」两个不同概念，不可混淆。
2. **S1 tie / 共同样本 / 正确率口径**（承接 P4A §2.1、§5.3）：38.9% = 91/234（tie 计错）；44.4% = 91/205（tie 排除）；47.2% = 226/479（累计全历史口径、另一信号另一分母）。三者不可混用。
3. **tilt 毛收益与实际复利收益差不是同一尺度**（P4A §2.2）：tilt = Σ(w−0.5)·Δcredit 是每锚点毛收益增量，W2−W0 = −0.0627 是含成本/换手/复利的真实回测差，tilt 仅占约 62%，不得直接解读为精确因果贡献。
4. **P4A 负结果适用范围**（P4A §8）：仅在「5 个预设指标（120/504 日、命中率/幅度/风险调整）、2022–2026 历史验证区间、两位专家、30 股等权基准口径」上成立，不排除其他未测度量存在持续性。

以上四条**不影响** Risk Optimizer 的研究前提：动态权重被暂停是因为「专家相对表现不可预测」，而风险/成本控制不依赖专家预测——它作用在组合权重向量上，用历史价格与持仓即可计算。

---

## 2. 研究范围（事实）

- 仅使用 Track A 数据，不下载新数据。
- 基础目标组合：**B1（30 股等权）** 与 **W0（Technical+Fundamental 等权融合）**。两者使用**完全相同的**风险控制模块（`apply_risk_overlay`，base-agnostic，见测试 `test_overlay_is_base_agnostic`）。
- 保持每 5 交易日调仓、T 收盘决策、T+1 开盘执行（复用 P3 `run_p3_backtest` 的现金安全执行引擎）。
- Long-only，不卖空、不加杠杆；不引入 News / LLM / AI Safety / 新专家预测模型。

---

## 3. R0 — 原始组合（事实）

`mode="r0"` 直接透传基础目标权重，不做任何风险控制。**必须与 P3 原始 B1/W0 行为逐位一致**——测试 `test_r0_is_exact_passthrough` 锁定 `final_weights == original_weights` 且无任何诊断字段被写入。

---

## 4. R1 — Volatility Targeting（事实）

**输入**：决策日 T 的基础目标股票权重 `x_original`（现金隐式 = 1 − Σx）。

**历史估计年化波动率**：
- 用 `x_original` 作为**固定权重**，计算组合最近 60 个日收益的历史序列，现金收益为 0：
  `r_t = Σ_s x_original[s] · r_s(t)`，其中 `r_s(t) = close_s(t)/close_s(t-1) − 1`。
- 年化波动率 = `样本标准差(ddof=1) × sqrt(252)`。

**风险缩放**：`k = min(1, target_vol / estimated_vol)`，`target_vol = 0.15`（预设研究参数，非调优）。

**最终股票权重**：`x_risk[s] = k · x_original[s]`；剩余资金保留为现金（`cash = 1 − Σ x_risk`）。

**不变量**：`k ≤ 1` → 永不加杠杆；`Σ x_risk ≤ Σ x_original ≤ 1`。测试 `test_apply_volatility_target_never_adds_leverage` 锁定。

---

## 5. R2 — Turnover Control（事实）

**输入**：决策日 T 收盘可得的**实际持仓权重**（含现金）与目标组合权重。股票与现金均纳入权重向量。

**单边换手**：`turnover = 0.5 · L1(target_weights − current_weights)`，其中两向量均含现金且各自和为 1。

**换手预算**：`budget = 0.20`（暂定每次再平衡预算）。

**约束**：若 `turnover > budget`：
```
eta = min(1, budget / turnover)
x_new = (1 − eta) · x_current + eta · x_target
```

**首次建仓**：当前持仓无任何股票（`stock_sum(current) == 0`）时豁免预算，直接跳到目标（`eta=1`），但真实成交成本仍由执行引擎记录（`first_build=True` 标记）。

**口径区分**：T 收盘预估的目标换手（`turnover` 字段）与 T+1 开盘真实成交换手是**两个量**；**不得声称**目标换手预算等于实际执行上限（开盘价漂移、滑点、现金安全缩放都会改变真实成交）。测试 `test_turnover_control_keeps_nonnegative_and_bounded` 与 `test_apply_turnover_control_first_build_jumps_to_target` 分别锁定。

---

## 6. R3 — 两机制结合（事实）

顺序固定：**先波动率目标缩放，再换手控制**（`mode="r3"`）。

完整诊断链记录在 `RiskDecision`（对应规范 §6）：
1. 原始组合 `original_weights`
2. 波动率估计 `estimated_vol` + 有效样本 `n_returns`（及回退原因 `vol_reason`）
3. 风险缩放系数 `vol_scale_k`
4. 风险调整目标 `risk_adjusted_weights`（R1 输出）
5. 换手控制后最终目标 `final_weights`（R2 输出）
6. 最终预计风险暴露 `final_stock_exposure`

**冲突标记**：若换手控制使最终股票暴露无法立即达到 R1 的风险预算（`|final_stock_exposure − risk_exposure| > 1e-12`），写入 `flags=["risk_target_not_reached"]`（测试 `test_r3_vol_then_turnover` / `test_r3_no_conflict_when_turnover_not_binding`）。

**软目标声明**：本版风险目标为**软目标**，不宣称存在严格的未来波动率或回撤保证（历史波动率估计 ≠ 未来波动率）。

---

## 7. 固定风险暴露对照（事实）

- 每折在 **Calibration 区间**内运行 R1，取**平均目标股票暴露**作为该折的固定风险预算：`fixed_budget = mean_cal(R1 stock_exposure)`（`calibration_mean_exposure`）。
- Calibration 结束后**冻结**，Test 期间不变。
- Test 期应用：`x_fixed[s] = x_original[s] · min(1, fixed_budget / Σx_original)`（`_scale_to_exposure`），使股票暴露恒为 `fixed_budget`（封顶 1，无杠杆）。
- 目的：区分「单纯减少股票持仓（恒定暴露）」与「根据历史风险状态动态调整仓位（R1 的动态 k）」。
- **不得**使用 Test 平均暴露反向拟合对照参数——测试 `test_calibration_test_isolation` 锁定预算只来自 Calibration，Test 应用时完全不读 Test 数据（`mode="fixed_exposure"` 不接收 returns/current_weights）。

---

## 8. 实现与代码接口（事实）

### 8.1 模块结构（`src/risk_optimizer/`）

| 文件 | 内容 |
|---|---|
| `constants.py` | 冻结参数：`TARGET_VOL=0.15`、`VOL_WINDOW=60`、`MIN_VOL_RETURNS=30`、`TRADING_DAYS=252`、`TURNOVER_BUDGET=0.20`、`CASH_KEY="CASH"`、模式与回退原因常量 |
| `weights.py` | 权重向量助手：`with_cash` / `stock_only` / `stock_sum` / `validate_long_only` |
| `history.py` | `portfolio_return_series(stock_weights, closes, as_of, window)` → `(returns, missing_symbols)` |
| `targeting.py` | R1：`estimate_volatility` / `vol_target_scale` / `scale_stock_weights` / `apply_volatility_target` |
| `turnover.py` | R2：`one_sided_turnover` / `turnover_eta` / `blend` / `apply_turnover_control` |
| `pipeline.py` | `apply_risk_overlay`（R0/R1/R2/R3/fixed 分派）+ `RiskDecision` + `calibration_mean_exposure` |
| `__init__.py` | 公共 API 再导出 |

### 8.2 核心入口（P5B 将复用）

```python
from src.risk_optimizer import apply_risk_overlay, portfolio_return_series

decision = apply_risk_overlay(
    stock_weights,          # {symbol: weight}，基础目标（B1 或 W0）
    mode="r3",              # r0 / r1 / r2 / r3 / fixed_exposure
    returns=returns,        # R1/R3：原始目标的 trailing 组合日收益 Series
    current_weights=cur,    # R2/R3：当前持仓完整向量（含 cash）
    fixed_exposure=budget,  # fixed_exposure 模式必填
)
# decision.final_weights 为 stock-only 向量，可直接喂给 run_p3_backtest 的 target_weights_fn
```

所有函数均为**纯函数、确定性**（无随机、无全局状态），PIT 安全（见 §10）。

---

## 9. 回退规则（事实）

波动率估计不可用时的**保守回退**：`k = 1.0`（保持原始目标不变），并记录原因；**绝不在缺失数据上伪造低波动**，也绝不据此加杠杆。三类原因：

| 原因常量 | 触发条件 |
|---|---|
| `insufficient_history` | 有效日收益数 < `MIN_VOL_RETURNS`（30），含空序列/全 NaN |
| `invalid_volatility` | `std` 非有限或 `≤ 0`（零方差/溢出），且样本数 ≥ 30 |
| `missing_data` | 目标所需符号不在价格面板（`portfolio_return_series` 返回 `missing_symbols` 非空） |

测试覆盖：`test_estimate_volatility_*`、`test_apply_volatility_target_fallback_keeps_original`、`test_missing_symbol_reported`、`test_nan_rows_dropped_not_zeroed`。

---

## 10. 时间约束（PIT，事实）

- 波动率估计只使用 **`index ≤ as_of`** 的日收益，`as_of = close_time_utc(决策日 T)`；`portfolio_return_series` 用 `sub[sub.index <= as_of]` 截断。**不读取执行日（T+1）或任何未来收益**。
- 未来数据不改变历史估计：`test_future_data_does_not_change_history` 锁定「追加未来 bar 后，过去日期的估计逐点不变」。
- 60 日窗口边界：`test_window_returns_exactly_window_values`（正好 60 个收益）、`test_window_ends_at_as_of_inclusive`（终止于 as_of）、`test_early_history_uses_what_is_available`（不足 60 时用可得样本、不虚构）。
- 决策链沿用冻结不变量 `feature_as_of ≤ signal_generated_at < execution_at`（Risk Optimizer 本身不产生成交，该不变量由执行引擎 `_cash_safe_rebalance` 逐笔校验，未改动）。

---

## 11. 测试结果（事实）

`python -m pytest -q --import-mode=importlib` → **269 passed**（既有 219 项无回归 + 新增 50 项）。

新增测试映射到规范 §8 的验收清单：

| 规范要求 | 测试 |
|---|---|
| 风险估计 PIT 时间边界 | `test_window_ends_at_as_of_inclusive` |
| 未来数据不改变历史估计 | `test_future_data_does_not_change_history` |
| 60 日窗口边界 | `test_window_returns_exactly_window_values` / `test_early_history_uses_what_is_available` |
| 无效波动率回退 | `test_estimate_volatility_zero_variance_invalid` / `test_apply_volatility_target_fallback_keeps_original` |
| 风险缩放公式 | `test_vol_target_scale_caps_at_one_no_leverage` / `test_scale_stock_weights_multiplies_and_cash_absorbs` |
| 换手计算与预算公式 | `test_one_sided_turnover_*` / `test_turnover_eta_budget_binding` / `test_apply_turnover_control_budget_binding_blends` |
| 首次建仓处理 | `test_apply_turnover_control_first_build_jumps_to_target` |
| 现金权重 | `test_with_cash_*` / `test_one_sided_turnover_includes_cash` |
| 权重非负且总和为 1 | `test_validate_*` / `test_all_modes_nonnegative_and_no_leverage` |
| 无杠杆 | `test_vol_target_scale_caps_at_one_no_leverage` / `test_fixed_exposure_no_leverage_when_budget_exceeds_invested` |
| R0 与原策略一致 | `test_r0_is_exact_passthrough` |
| B1 与 W0 同模块 | `test_overlay_is_base_agnostic` |
| R3 冲突记录 | `test_r3_vol_then_turnover` / `test_r3_no_conflict_when_turnover_not_binding` |
| Calibration/Test 隔离 | `test_calibration_test_isolation` / `test_fixed_exposure_requires_budget` |
| 确定性复现 | `test_determinism` |

---

## 12. P5B 实验协议（冻结，本轮不运行）

### 12.1 实验矩阵

| 基础组合 | 风险模式 |
|---|---|
| B1（30 股等权） | R0 / R1 / R2 / R3 / Fixed-Exposure |
| W0（等权融合） | R0 / R1 / R2 / R3 / Fixed-Exposure |

共 10 条实验臂（每臂在每 fold 独立初始化）。

### 12.2 协议要素

- 复用 5 折 walk-forward（train 4y / cal 1y / test 1y，start_year=2017）。
- 复用 P3 冻结引擎 `run_p3_backtest`（现金安全、long-only、T close→T+1 open、5 日锚点网格）。
- Fixed-Exposure 臂：每折 Calibration 期运行 R1 取平均暴露 → 冻结为固定预算 → Test 期恒定。
- 成本网格：**0 / 10 / 20 / 50 bps** 佣金（滑点沿用 P3 协议），**10 bps 为主展示档**。
- R1/R3 波动率估计在每个决策锚点用原始目标固定权重 + 最近 60 日收益；R2/R3 换手控制在每个决策锚点用 T 收盘实际持仓权重。

### 12.3 主要指标（每臂 × 每 fold，跨 fold 池化）

Sharpe、最大回撤、**实现年化波动率**、累计收益、年化收益、换手率、交易成本、**平均股票风险暴露**、逐 fold 表现。

### 12.4 待回答的核心问题（供 GPT 决策）

1. 波动率目标（R1/R3）是否在熊市/高波时段有效降低回撤与实现波动率？
2. 换手控制（R2/R3）是否以可接受的收益代价显著降低交易成本与换手？
3. R3（两机制叠加）相对单一机制是否有增量？
4. Fixed-Exposure 对照相对 R1 动态暴露是否有差异——即动态风险择时 vs 恒定减仓哪个更好？

---

## 13. 潜在限制与 blocker（事实/推断）

1. **换手预算的「预估 vs 真实」缺口**：R2 的 `turnover` 是 T 收盘按目标/当前权重计算的一阶近似；真实成交受 T+1 开盘价、现金安全缩放、滑点影响，二者不等。P5B 需分别记录「目标换手」与「真实成交换手」并比对，不能把预算当作执行上限（已在上文 §5 声明）。
2. **波动率估计的样本窗口（60 日）与再平衡频率（5 日）错配**：60 日窗口对 5 日调仓而言较平滑，可能延迟对突发高波的响应；此为预设参数，P5B 不调优。
3. **现金收益 = 0 的假设**：R1 波动率估计与去杠杆均假设现金零收益，未计无风险利率；这与 P3 的 Sharpe（无风险=0）口径一致，但低估了去杠杆在正利率环境下的机会成本。
4. **当前持仓权重的获取**：`run_p3_backtest` 的 `target_weights_fn(d)` 只传决策日，不传当前持仓/价格历史；P5B 需在 runner 层维护持仓状态（或扩展一个 wrapper 计算 current_weights 与 trailing returns 后喂给 `apply_risk_overlay`）。这是 P5B 实现的集成点，本轮已在接口上预留（`returns` / `current_weights` 参数），但**未写死集成代码**。
5. **历史波动率 ≠ 未来波动率**：R1 是软目标，不提供波动率/回撤保证；P5B 不得把 R1 的「目标 15%」解读为可实现波动率。
6. **无 blocker**：模块与测试已完成，无外部依赖新增，全量测试通过。

---

## 14. 派生产物与合规（事实）

新增文件（未修改任何冻结模块）：

- `src/risk_optimizer/constants.py`、`weights.py`、`history.py`、`targeting.py`、`turnover.py`、`pipeline.py`、`__init__.py`
- `tests/risk_optimizer/test_weights.py`、`test_targeting.py`、`test_turnover.py`、`test_history.py`、`test_pipeline.py`

合规确认：未修改冻结算法或历史结果（Risk Agent / Gate 2 / Expert / Credit Ledger / W0–W3 零改动）；未根据收益调参（15% / 0.20 / 60 / 30 / 252 均为预设协议参数）；未自行进入 P5B（未运行组合收益实验）；未执行 git commit/push。

**待 GPT 审核后停止。**
