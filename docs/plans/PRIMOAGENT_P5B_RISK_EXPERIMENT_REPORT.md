# PrimoAgent P5B — Risk Optimizer 核心对照实验报告

> 阶段：P5B（Risk Optimizer 核心对照实验）
> 日期：2026-12-10
> 前置：P5A（协议与实现，见 `PRIMOAGENT_P5A_RISK_OPTIMIZER_REPORT.md`）
> 冻结协议：P3 walk-forward fusion（见 P3 报告与 `src/fusion/` 冻结代码）
> 结论先读：**R0 复现门禁通过（40/40 位级一致）；风险叠加层不改变冻结 P3 行为，且在本轮数据上未产生显著的正向收益增益，W0 融合组合相对于 B1 等权的劣势无法被任何风险模式挽回。**

---

## 1. 前置核验

本轮为「验证风险优化的实际效果」，不修改风险机制，不进行参数优化。开工前核验：

- **读取 P5A 报告与 Risk Optimizer v1 代码**：`src/risk_optimizer/`（`constants.py` / `history.py` / `targeting.py` / `turnover.py` / `pipeline.py` / `weights.py`）。
- **读取 P3 协议与 runner**：`src/fusion/p3_execution.py`（`run_p3_backtest` 与 `_cash_safe_rebalance`）、`src/fusion/p3_runner.py`、`src/fusion/p3_targets.py`、`scripts/experiments/run_fusion_experiment.py`。
- **冻结参数**（与 P5A 一致，未改动）：
  | 参数 | 值 |
  |---|---|
  | target_vol | 0.15 |
  | vol_window | 60（交易日）|
  | min_vol_returns | 30 |
  | turnover_budget | 0.20 |
  | trading_days | 252 |
- **k=1 fallback 语义核验**：`vol_target_scale(estimated_vol, target_vol)` 返回 `min(1.0, target_vol / estimated_vol)`；当估计值不可用（`None` / 非有限 / ≤0）时返回 `1.0`。即**波动率不可用时 `k=1` 属于「维持原始风险暴露」的回退，而非保守降仓**（`targeting.py` 注释与实现一致：`scale_stock_weights` 用 `k=1` 时原样保留目标组合，现金不额外增加）。
- **触发原因与次数统计**（`risk_diagnostics.csv`，@10bps，R1+R3 共 936 次波动率决策）：

  | 触发原因 | 次数 |
  |---|---|
  | `insufficient_history`（不足 30 个有效收益） | **0** |
  | `invalid_volatility`（波动率非有限或 ≤0） | **0** |
  | 成功估计（reason 为空） | 936 |
  | 其中 k<1（实际降杠杆） | 398（42.5%）|
  | 其中 k==1（波动率 ≤ 15% 目标，无需缩放，非回退） | 538 |

  **结论**：由于价格缓存自 2016 年起完整，每个测试锚点（含各 fold 首个锚点 2022-01-03）都能读到 ≥60 日的时点已知收盘价，因此「波动率不可用」回退**从未触发**。本实验中的 538 次 `k==1` 全部是「60 日年化波动率 ≤ 15% → 无需降杠杆」的正常情形，**不属于保守降仓，亦不构成风险保护声明**。均值 k=0.877，中位数 k=1.0。

---

## 2. 实验组

10 个策略 = 基准 `{b1, w0}` × 风险模式 `{r0, r1, r2, r3, fixed_exposure}`：

| 策略 id | 含义 |
|---|---|
| `b1_r0` / `w0_r0` | 原始组合（无风险控制，须精确复现 P3）|
| `b1_r1` / `w0_r1` | 波动率目标（k=min(1, 0.15/est)）|
| `b1_r2` / `w0_r2` | 换手控制（预算 0.20）|
| `b1_r3` / `w0_r3` | 波动率目标 + 换手控制 |
| `b1_fixed_exposure` / `w0_fixed_exposure` | 固定暴露（校准期 R1 平均暴露，冻结）|

- 两个基准（B1、W0）调用**同一个** `apply_risk_overlay`，不区分来源（`test_overlay_is_base_agnostic` 已覆盖）。
- 5 折 × 4 成本档 = **200 次实验**；`results.csv` 恰好 200 行。

---

## 3. Runner 集成

新增独立 P5B 适配层，**不改变 P3 已冻结 runner 的任何行为**：

- `src/risk_optimizer/p5b_execution.py` — `run_p5b_backtest`：复刻 `run_p3_backtest` 的执行语义，复用冻结的 `_cash_safe_rebalance` 原语，在基础目标与执行之间注入 `apply_risk_overlay`。
- `src/risk_optimizer/p5b_runner.py` — `run_risk_experiment`：校准固定暴露预算、R0 门禁、10 策略×5fold×4cost 主循环、pooling。
- `scripts/experiments/run_risk_experiment.py` — CLI：加载冻结产物、写全部 artifact。

**复用**（与 P3 一致）：30 股股票池；五折 walk-forward（start_year=2017，train 4y / cal 1y / test 1y，test 2022/2023/2024/2025/2026 部分年）；每 5 交易日调仓；T 日收盘决策、T+1 开盘执行；初始资金 100000；Long-only 无杠杆；现金收益 0。

**时点安全**：
- Risk Optimizer 仅读取：T 日及之前的收盘价（`portfolio_return_series` 严格 `index <= as_of`）、原始目标组合、当前账户实际持仓。
- **换手控制基于当前账户实际持仓**（`p5b_execution._actual_holdings` 用「当日收盘价 × 实际股数 + 现金」还原全向量），而非上一个目标组合。
- 每个策略独立账户；首建仓豁免换手预算但成本照记。

**区分六类量**（在 `risk_diagnostics.csv` 中全部落盘）：
- 目标股票暴露 `base_stock_exposure`；
- 实际（最终）股票暴露 `final_stock_exposure`；
- 预计换手 `turnover`（目标 vs 当前持仓的一侧 L1/2）；
- 真实成交换手 `total_turnover`（执行引擎逐笔成交额累计）；
- 目标风险 `estimated_vol`（60 日年化波动率估计）；
- 实现风险（报告/图 5 中由 pooled 日收益滚动 60 日 std×√252 计算）。

---

## 4. R0 复现门禁（通过）

正式运行其他风险策略前，先复现 P3 的 B1 与 W0。逐 fold、逐成本档核对净值/成交/收益/交易成本/持仓：

- `verify_r0_gate`：2 基准 × 5 fold × 4 cost = **40 项检查，全部通过**（`failures=0`）。
- 位级一致：`run_p5b_backtest(mode=r0)` 与 `run_p3_backtest` 的 equity、cash_ratio、holdings_count 逐日相等，总佣金/滑点/换手相等，成交笔数相等（`test_r0_reproduces_p3_exactly` 断言 `assert_series_equal`）。
- 与冻结 P3 产物 `output/fusion_experiments/p3_v1/results.csv` 交叉核对（@10bps）：所有 fold 的 `total_return` 与 `total_cost` 差值 **0.00e+00**（b1 与 w0 均如此）。

| 校验对象 | 结果 |
|---|---|
| 净值曲线（逐日）| 位级一致 |
| 成交（笔数、佣金、滑点、换手）| 位级一致 |
| 收益 / 成本（对比冻结 P3）| 差值为 0 |
| 持仓（holdings_count 序列）| 一致 |

**未出现实质差异，继续执行后续实验。**

---

## 5. 固定风险暴露对照

- 每个 fold 的固定预算 = **校准期（1 年）R1 股票暴露的均值**，校准后冻结，测试期不拟合。
- 固定预算作为**股票暴露上限**：`_scale_to_exposure` 用 `k = min(1.0, fixed_exposure / stock_sum)`，**不强制将原始专家现金仓位重新投入股票，不允许放大原始股票配置**（当 base 股票和 ≤ 预算时 k=1 原样保留）。

**校准预算**（`protocol.json` / `manifest.json` 落盘）：

| fold | b1 固定预算 | w0 固定预算 |
|---|---|---|
| 0 (2022) | 0.992964 | 0.983136 |
| 1 (2023) | 0.646435 | 0.663766 |
| 2 (2024) | 0.936054 | 0.899410 |
| 3 (2025) | 0.993770 | 0.987353 |
| 4 (2026*) | 0.866577 | 0.871520 |

（fold1 预算最低 ≈0.65，对应 2023 校准期波动率偏高；w0 预算整体略低于 b1，反映融合组合更集中、波动更高。）

**R1 vs Fixed（动态价值）** @10bps pooled：

| 基准 | R1 累计收益 | Fixed 累计收益 | Δ（R1−Fixed）| R1 Sharpe | Fixed Sharpe |
|---|---|---|---|---|---|
| b1 | +1.0149 | +0.9585 | +0.0564 | 1.192 | 0.968 |
| w0 | +0.5074 | +0.5032 | +0.0042 | 0.653 | 0.578 |

动态波动率目标（R1）在两端均优于冻结固定暴露（收益与 Sharpe 双高），且 b1 端优势更明显（ΔSharpe +0.224）。测试期实测平均暴露与校准预算一致（无放大、无补投，见 `risk_diagnostics.csv` 的 `final_stock_exposure` 恒 ≤ `fixed_exposure`）。

---

## 6. 交易成本与执行

- 成本网格：佣金 0/10/20/50 bps，滑点 0（10bps 为主展示档）。
- 首建仓豁免换手预算，但真实交易成本照记（`_cash_safe_rebalance` 逐笔计佣金/滑点）。
- **验证**（`validation.json`）：
  - 成交 245268 笔，因果不变量 `feature_as_of ≤ signal_generated_at < execution_at` 违反 **0**；
  - 杠杆违反 **0**（所有 `final_stock_exposure ≤ 1`）；
  - 负权重违反 **0**；
  - 风险决策 9360 条。
- 无负现金 / 无杠杆 / 无负仓位 / 无 lookahead / 无跨 fold 污染（每 fold 独立重置初始资金与账户）。

---

## 7. 评价指标（@10bps，pooled 跨 5 fold）

| 策略 | 累计收益 | 年化收益 | 年化波动 | Sharpe | 最大回撤 | 换手率(x) | 成交笔数 | 累计成本($) |
|---|---|---|---|---|---|---|---|---|
| b1_r0 | +1.2625 | — | — | 1.123 | -0.2242 | 12.2 | 6960 | 1220 |
| b1_r1 | +1.0149 | — | — | 1.192 | -0.1846 | 12.6 | 6960 | 1265 |
| b1_r2 | +1.2625 | — | — | 1.123 | -0.2242 | 12.2 | 6960 | 1220 |
| b1_r3 | +1.0148 | — | — | 1.189 | -0.1846 | 12.6 | 6960 | 1262 |
| b1_fixed_exposure | +0.9585 | — | — | 0.968 | -0.2227 | 10.8 | 6960 | 1076 |
| w0_r0 | +0.6585 | — | — | 0.668 | -0.2571 | 57.3 | 5257 | 5731 |
| w0_r1 | +0.5074 | — | — | 0.653 | -0.1940 | 50.0 | 5257 | 5002 |
| w0_r2 | +0.6190 | — | — | 0.637 | -0.2517 | 54.1 | 5407 | 5406 |
| w0_r3 | +0.4983 | — | — | 0.645 | -0.1890 | 48.2 | 5339 | 4821 |
| w0_fixed_exposure | +0.5032 | — | — | 0.578 | -0.2532 | 50.2 | 5257 | 5018 |

（年化收益/波动等完整字段见 `results.csv`；此处复用 P3 的 `compute_metrics` / `pool_metrics`，区分标准 Sharpe（RISK_FREE=0，ddof=1，√252）与项目口径——本报告统一采用标准 Sharpe。）

**成本网格敏感性**（pooled 累计收益，随佣金上升单调递减）：

| 策略 | 0bps | 10bps | 20bps | 50bps |
|---|---|---|---|---|
| b1_r0 | 1.2890 | 1.2625 | 1.2362 | 1.1593 |
| b1_r1 | 1.0396 | 1.0149 | 0.9904 | 0.9189 |
| b1_fixed_exposure | 0.9789 | 0.9585 | 0.9383 | 0.8789 |
| w0_r0 | 0.7548 | 0.6585 | 0.5675 | 0.3235 |
| w0_r1 | 0.5825 | 0.5074 | 0.4358 | 0.2408 |
| w0_fixed_exposure | 0.5804 | 0.5032 | 0.4297 | 0.2298 |

W0 端对成本高度敏感（换手率 ~50x，成本侵蚀显著）；B1 端换手低（~12x），成本侵蚀温和。

---

## 8. 核心机制分析

### 8.1 R1 vs R0（波动率目标价值）
| 基准 | Δ收益 | ΔSharpe | Δ最大回撤 | 说明 |
|---|---|---|---|---|
| b1 | **-0.2476** | **+0.069** | **+0.0396**（回撤收窄）| 以收益换风险，风险调整后净改善 |
| w0 | **-0.1512** | **-0.015** | **+0.0631**（回撤收窄）| 回撤显著改善，但 Sharpe 略降 |

**解读**：波动率目标在两端都降低了绝对收益与最大回撤。对充分分散的 B1，风险降幅大于收益降幅 → Sharpe 提升；对高度集中的 W0，波动率目标削减了可观的收益而风险调整收益未改善（Sharpe 微降），仅在回撤维度显著受益。

### 8.2 R2 vs R0（换手控制价值，零成本 vs 计成本）
| 基准 | Δ收益 | ΔSharpe | Δ换手率 | 说明 |
|---|---|---|---|---|
| b1 | **0.0000** | 0.000 | 0.00 | **完全无效果** |
| w0 | **-0.0395** | -0.031 | **-3.25x** | 换手略降，收益/Sharpe 略降 |

**解读**：B1 是固定等权目标，每次调仓仅做漂移修正，自然换手远低于 0.20 预算，故 R2 从不触发（`b1_r2 == b1_r0` 位级一致）。W0 的目标组合跨期变化大，R2 将换手从 57.3x 降至 54.1x，但降低换手的同时也牺牲了部分收益（换手控制把目标向旧持仓回拉，延迟了向新信号的迁移）。

### 8.3 R3 vs R1 / R2（联合作用）
| 对比 | Δ收益 | ΔSharpe | 说明 |
|---|---|---|---|
| b1_r3 vs b1_r1 | -0.0000 | -0.003 | 几乎等价（因 B1 的 R2 不绑定，R3≈R1）|
| b1_r3 vs b1_r2 | -0.2476 | +0.066 | 相对 R2 加入波动率目标 |
| w0_r3 vs w0_r1 | -0.0090 | -0.008 | 换手控制进一步限制迁移，收益/Sharpe 微降 |
| w0_r3 vs w0_r2 | -0.1207 | +0.008 | 相对 R2 加入波动率目标，回撤大幅收窄 |

**解读**：R3 = 波动率目标先行、换手控制后置。对 B1，因换手控制不绑定，R3≈R1；对 W0，波动率目标贡献回撤收窄（-0.252→-0.189），换手控制进一步压缩换手（48.2x），但以小幅收益为代价。R3 换手控制限制向低暴露迁移时，会触发 `risk_target_not_reached`（共 28 次，@10bps，均集中在 W0 端高换手迁移场景），已按协议落盘于 `flags`。

### 8.4 R1 vs Fixed（动态 vs 冻结）
见第 5 节：动态 R1 在收益与 Sharpe 上均优于冻结 Fixed，验证了「时变波动率目标」相对「恒定暴露」的价值；且 Fixed 不放大、不补投，语义为硬上限。

### 8.5 B1-* vs W0-*（融合价值）
| 模式 | Δ收益(W0−B1) | ΔSharpe | Δ换手率 |
|---|---|---|---|
| r0 | -0.6039 | -0.455 | +45.1x |
| r1 | -0.5075 | -0.540 | +37.4x |
| r2 | -0.6434 | -0.486 | +41.9x |
| r3 | -0.5165 | -0.545 | +35.6x |
| fixed | -0.4553 | -0.390 | +39.4x |

**解读**：W0（等权融合）在所有风险模式下均显著落后于 B1（30 股等权），且换手率高出约 4 倍（45x vs 12x）。这与 P3 的既有结论一致——**融合组合的集中度与高换手并未带来超额收益**；风险叠加层亦无法逆转这一劣势。B1 的分散化（30 股等权）本身就是更强健的「风险控制」。

---

## 9. 稳健性与统计

- **五折一致性**（@10bps 每 fold 累计收益）：b1_r0 = [-0.132, +0.373, +0.346, +0.243, +0.134]，五个 fold 均有贡献，fold0 为负、其余为正，**不存在单折主导**（pooled +1.26 由多折共同贡献）。W0 各模式亦呈现类似分布（fold4 接近盈亏平衡）。
- **成本网格**：见第 7 节敏感性表，收益随成本单调递减，方向稳健。
- **Bull/Neutral/Bear 分层**（pooled 日收益按测试期 regime 标签分箱，@10bps）：

  | 策略 | Bull | Neutral | Bear |
  |---|---|---|---|
  | b1_r0 | +0.829 | +0.070 | +0.156 |
  | b1_r1 | +0.810 | +0.043 | +0.068 |
  | b1_r3 | +0.808 | +0.043 | +0.068 |
  | w0_r0 | +0.535 | +0.006 | +0.075 |
  | w0_r1 | +0.515 | -0.033 | +0.028 |

  R1 在三种 regime 下收益均低于 R0（波动率目标系统性压低暴露），其中 Bear 段降幅相对最大；其 Sharpe 改善主要来自波动率的更大幅度下降。regime 标签为回顾性滚动分类，故不据此做因果推断。

- **有效样本**：5 个时间序列 fold（日收益强自相关），有效独立样本有限；配对差异（`comparison_results.csv` 的 `a_wins_folds`）显示 R1 相对 R0 仅在 b1 端 Sharpe 稳健占优（5/5 fold），在 w0 端与 R0 互有胜负（2/5 fold）。**不做因果或泛化过度声明**。

---

## 10. 图表（`output/risk_experiments/p5b_v1/figures/`）

| 图 | 文件 | 内容 |
|---|---|---|
| fig1 | `fig1_nav_10_arms_10bps.png` | 10 策略 pooled NAV（10bps）|
| fig2 | `fig2_drawdown_10bps.png` | 10 策略 pooled 回撤 |
| fig3 | `fig3_return_vol_scatter_10bps.png` | 收益-波动散点（10bps）|
| fig4 | `fig4_turnover_cost_10bps.png` | 换手率 / 累计成本对比 |
| fig5 | `fig5_exposure_vs_realized_vol.png` | B1 端动态暴露 vs 实现波动（含 R0/R1/Fixed）|
| fig6 | `fig6_per_fold_sharpe_10bps.png` | 逐 fold Sharpe（10bps）|

---

## 11. 输出

目录 `output/risk_experiments/p5b_v1/`：

- `protocol.json`（含固定预算表、冻结参数、模式表）
- `manifest.json`（输入哈希、git 状态、r0_gate、验证）
- `results.csv`（200 行）
- `fold_results.csv`（10 策略 × 5 fold @10bps）
- `comparison_results.csv`（5 组机制对比）
- `risk_diagnostics.csv`（9360 行 × 21 列，完整诊断链）
- `equity/`（200 个逐日净值 CSV）
- `fills/`（200 个成交 JSON）
- `decision_logs/`（200 个完整决策 JSON，含权重向量）
- `figures/`（6 图）
- `validation.json`

**输入哈希（可复现）**：
- 数据快照 `cc5b4901438f47f6`
- 配置 `ca3bad52aa2a2d88`
- aligned_evaluation / dynamic_weights 的 SHA-256 见 `manifest.json.inputs`

**复现命令**：
```bash
source venv/Scripts/activate
python scripts/experiments/run_risk_experiment.py
```

**测试**：新增 `tests/risk_optimizer/test_p5b_execution.py`（6 个集成测试：R0 位级复现、R1 降杠杆、R2 首建/换手、R3 标志、固定暴露上限、全模式无杠杆）。全量 pytest **275 passed**（269 原有 + 6 新增，无回归）。

---

## 12. 最终汇报

1. **R0 复现门禁**：通过，40/40 位级一致，与冻结 P3 产物差值为 0。
2. **未修改冻结协议 / 冻结 runner / 风险机制 / 参数**：仅新增 `src/risk_optimizer/` 与 `scripts/experiments/` 下的新文件，未改动 `src/fusion/`。
3. **k=1 fallback 语义**：确认为「维持原始风险暴露」；本实验回退触发 0 次，538 次 `k==1` 均为「波动率 ≤ 目标」的正常情形，不描述为风险保护。
4. **换手控制基于实际持仓**：已实现并落盘（`_actual_holdings`），非上一个目标。
5. **时点安全**：波动率估计严格 `index ≤ as_of`，无 T+1 信息泄漏；验证 0 因果违反。
6. **固定暴露**：校准期均值冻结，作为硬上限，不放大、不补投；动态 R1 在两端优于 Fixed。
7. **核心结论**：波动率目标（R1）以收益换风险，B1 端 Sharpe 提升（1.123→1.192）、W0 端仅回撤改善；换手控制（R2）对 B1 无效、对 W0 收益/Sharpe 略降；R3≈R1（B1）或联合压缩换手（W0）；**W0 相对 B1 的劣势在所有模式下均无法挽回**。
8. **成本敏感性**：W0 因高换手对成本高度敏感，B1 稳健。
9. **稳健性**：无单折主导；成本方向稳健；regime 分层显示 R1 系统性降收益但降波动更多。
10. **产物**：全部落盘（含完整决策日志、6 图、validation、manifest）。
11. **测试**：275 passed，无回归。
12. **未做**：调参、修改冻结协议、扩展 News/LLM/AI Safety、实现 Calibration、进入 P6、git commit/push。

**无论结果好坏均已完整保存。本轮验证完成，停止，等待 GPT 审核。**

（注：`scripts/experiments/p5b_analyze.py` 为只读诊断脚本，用于汇总第 1/8/9 节统计量，不写入任何实验产物。）
