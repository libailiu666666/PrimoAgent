# PrimoAgent P1：融合协议与 Regime 历史标签数据准备

- 日期：2026-12-09（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 范围：Track A only（30 股，Technical + Fundamental，只做多，无做空/杠杆/News/LLM/AI Safety/Calibration/Risk Optimizer）。
- 本轮性质：**数据准备 + 协议审计**。已授权新增 fold 级 Regime 历史标签（新派生产物 `output/regime_history/v1/`）；未实现任何动态权重算法、未修改冻结模块/账本/专家定义、未运行新策略收益实验、未执行 git 写操作。

> 本文是 P0 审计（`PRIMOAGENT_P0_RESTART_AND_FUSION_AUDIT.md`）的续篇，聚焦融合协议与评价数据准备。凡「事实/推导/建议/待确认」标注，区分已发生事实与推断。

---

## 1. 专家目标组合语义（可重构性核对）

**结论（事实）**：融合目标组合 `x = w_tech · x_tech + w_fund · x_fund` 的两个被加项，都能从冻结状态快照中重构，无需新增信号或改动专家定义。

| 项 | Technical | Fundamental |
|---|---|---|
| 目标组合来源 | 每日 active state（`signal=+1` 的股票等权做多，`−1/0` = 权重 0） | 每月调仓的 carried-forward state（top-K ROA 等权做多，权重 0 = 空仓） |
| 权重值 | `1 / n_long`（当日多头名单内等权） | `1 / K`（top-K 等权） |
| 非调仓日 | 每日重算 | 沿用上次调仓的 carried-forward state |
| 是否可从状态层重构 | ✅ `src/experts/state.py` 的 active state + `technical.py`/`fundamental.py` 信号 | ✅ 但必须读 carried-forward state（`state.py:110-115`），不是 Ledger 事件 |

**关键推导**：`x_tech` 与 `x_fund` 的「每日权重向量」可以直接由状态快照生成。融合层只需做「专家级标量加权」：

```
target_weights(d, view) = w_tech(d) · tech_targets(d) + w_fund(d) · fund_targets(d)
```

其中 `w_tech(d) + w_fund(d) = 1`（等权 W0 时各 0.5），`tech_targets`/`fund_targets` 各自内部等权且非负（不卖空、不加杠杆，与冻结基线一致）。

**待确认**：§10 问题 2（融合层级确认）、§10 问题 3（Fundamental 每日持仓是否用 carried-forward state）。

---

## 2. 对齐专家评价：数据结构与成熟度

### 2.1 共同口径（结论）

采用 P0 §6.2 建议的口径（已被采纳为 P1 评价协议）：

- **credit = 专家组合 5 日毛收益 − 共同池等权 5 日毛收益**（超额收益）。
- **hit = credit > 0**。
- 锚点为**非重叠 5 交易日**（`dates[0::5]`），窗口 `[i+1, i+5]`（entry i+1 开盘，exit i+5 收盘）。
- 只在**日期级（锚点级）**聚合，不做事件级平均（规避 Technical 日频 73,680 事件对 Fundamental 月频 3,608 事件的支配，以及 5 日窗口重叠 4/5 的伪 IID 问题）。

### 2.2 数据结构成熟度（事实 + 推导）

评价一个锚点需要：该锚点日**每个专家各自的目标组合**（`{symbol: weight}`）+ 这些股票与全池的 **5 日毛收益**。

- **Technical**：每日 active state 覆盖每个锚点（491/501），可直接重建目标组合。
- **Fundamental**：月频 carried-forward state 覆盖每个锚点（501/501），但**目标组合只在调仓日产生新事件**；非调仓锚点日的持仓来自 carried-forward，**不在 Ledger 里**（Ledger 是事件键控的，`build_mature_records` 拒绝 carried-forward state 重复入账）。

### 2.3 审计结论：需要新增共同评价数据构建器

**结论（建议，已基本确定）**：**需要新增一个「共同评价数据构建器」**（只读派生层），不能直接复用 Causal Credit Ledger。

理由：

| 检查点 | 能否直接复用 Ledger | 说明 |
|---|---|---|
| Technical 锚点日组合 | ⚠️ 部分 | Ledger 有每日事件，但「锚点日组合」是「当日全部 available 股票的 signal」，需按 `feature_as_of` 分组重建，且要补齐 `signal=0`（未入选）股票作为池成员 |
| Fundamental 非调仓锚点日组合 | ❌ 不能 | Ledger 只有调仓日事件；非调仓锚点日的 carried-forward 持仓不在账本中 |
| 池等权基准 | ❌ 不能 | Ledger 无「池基准收益」列，需按日期把全池股票的 5 日收益等权平均 |
| 成熟度约束 | ✅ 能借鉴 | `history(feature_as_of, outcome_before)` 的 cutoff/purge 语义应被复用为防前视范式 |

**建议实现**：新增只读构建器，输入 `ExpertState` 快照（`output/expert_states/`）+ PIT 价格层，输出「锚点 × 专家 × 股票」的 `{weight, realized_return}`，再派生 `credit`/`hit`。它**不改 Ledger**，作为 `scripts/experiments/build_aligned_evaluation.py` 之类的独立脚本，写到新目录（如 `output/aligned_evaluation/v1/`）。§7 给出接口草案。

---

## 3. 5 日锚点与窗口边界定义

**结论（事实，已实现并测试）**：锚点/窗口语义已在 `src/regime/history.py` 固定并通过 8 项测试。

- `evaluation_anchors(dates, step=5)` = `dates[0::5]`（非重叠 5 交易日锚点）。
- `usable_anchors(dates, step=5)`：仅保留 `i + step < len(dates)` 的锚点，即**最后一个不足 5 日的尾部窗口被排除**。
- 窗口边界：锚点 `dates[i]` → entry `dates[i+1]` 开盘，exit `dates[i+5]` 收盘（与 Ledger `next_open_to_hth_close_gross_v1` 一致）。

**实测覆盖**（2016-09-16 → 2026-09-11，共 2510 个公共交易日）：

| 项 | 数量 | 说明 |
|---|---:|---|
| 公共交易日 | 2510 | 数据完整无缺口 |
| 5 日锚点（可用） | 501 | 尾部 1 个不足 5 日的窗口被排除 |
| Technical 可用锚点 | 491 / 501 | 2016 年初 10 个 SMA50 预热缺口 |
| Fundamental 可用锚点 | 501 / 501 | 全区间可算 |
| 两专家同时可用 | 491 / 501 | 交集 |

---

## 4. Regime 历史回填协议与覆盖

### 4.1 回填协议（事实，已实现）

`build_regime_history()`（`src/regime/history.py`）为每个年度扩展折：

1. 用**该折 train 窗口**的 VIX 拟合 `RegimeDetector` 阈值（q40/q70），cal/test 永不参与 → 满足 PIT。
2. 用该折冻结阈值对**完整历史**（train + calibration + test）打 regime 标签。
3. 每行打 `labeling_mode`：`"pit"`（date > train_end，阈值在该日已确定，可当实时状态）vs `"retrospective"`（train 窗口内，阈值用整段 train 拟合，**不是**实时状态）。
4. `fit_cutoff = train_end`，`threshold_version` 逐折隔离。

产出列（`HISTORY_COLUMNS`）：`fold_id, date, split, regime, regime_score, trend_signal, drawdown_signal, volatility_signal, train_vix_q40, train_vix_q70, threshold_version, fit_cutoff, labeling_mode`。

**产物**：`output/regime_history/v1/`（`manifest.json` + `regime_history.csv`）。

### 4.2 回填结果（事实）

- **成功补齐**：9980 行，覆盖 5 折。
- **不覆盖**冻结 `RegimeDetector` 定义、不覆盖 Ledger 的 `regime_at_signal`（仍为 test-fold only）、不覆盖既有 `output/regime/` 冻结阈值。

### 4.3 各折评价锚点数量（事实）

| fold | 测试年 | 测试锚点数 | 测试区间 regime 分布（Bull/Neutral/Bear） |
|---|---:|---|---|
| 0 | 2022 | 50 | Bull=2 / Neutral=13 / Bear=35 |
| 1 | 2023 | 50 | —（见 §4.4 说明） |
| 2 | 2024 | 51 | Bull=50 / Neutral=1 / Bear=0 |
| 3 | 2025 | 50 | — |
| 4 | 2026(partial) | 33 | Bull=28 / Neutral=5 / Bear=0 |

> 注：fold 1、3 的测试区间 regime 分布本轮样本分析未单独展开到折级，可在 `output/regime_history/v1/manifest.json` 的 `anchor_coverage_by_fold_split` 中复核；训练/校准/测试三段的锚点计数均已写入 manifest。

### 4.4 关键发现：504 日窗口的 regime 覆盖远优于「测试年窗口」

P0 曾指出「fold 2、fold 4 测试年 Bear 样本为 0%」是 W3 的隐患。本轮用 504 日 regime 窗口（见 §5.3）复核，发现**长窗口跨 train+cal+test，regime 混合度大幅改善**，Bear 样本不再稀缺：

| fold | 504 日窗口 regime 分布（Bull/Neutral/Bear，约 100 个锚点） |
|---|---|
| 0 | Bull=36 / Neutral=54 / Bear=10 |
| 1 | Bull=36 / Neutral=31 / Bear=33 |
| 2 | Bull=31 / Neutral=35 / Bear=34 |
| 3 | Bull=78 / Neutral=20 / Bear=2 |
| 4 | Bull=82 / Neutral=14 / Bear=4 |

**结论（建议）**：fold 3、fold 4 的 Bear 样本仍偏少（2、4 个锚点），但 fold 2 的 Bear 从「测试年 0%」恢复到 34/100。W3 若用 504 日 regime 窗口，Bear 分桶基本可用，仅 fold 3/4 仍需收缩回退（§6.3）。

---

## 5. W0—W3 参数可行性与样本量

| 协议 | 权重公式 | 窗口 | 最小样本 | 本轮实测 |
|---|---|---|---|---|
| W0 | 等权（w_tech = w_fund = 0.5） | 无 | 无 | 直接可用 |
| W1 | `w = (hits + 1) / (n + 2)` | 无（全历史或指定段） | 无 | 直接可用 |
| W2 | 滚动表现权重 | 120 交易日 | ≥ 12 锚点 | ✅ 24 锚点 / 23 成熟 |
| W3 | regime 感知 + 收缩 | 504 交易日 | 分 regime 桶 | ⚠️ 100 成熟锚点，但 Bear 桶 fold 3/4 偏少 |

### 5.1 W2（120 交易日窗口）— 可行

- 120 交易日 ≈ 24 个 5 日锚点，其中 23 个已成熟（exit 收盘价可用）。
- **≥ 12 锚点的最低样本要求被轻松满足**（23/24 成熟），无阻塞。

### 5.2 W3（504 交易日窗口 + λ=20 收缩）— 基本可行，但需固定收缩回退

- 504 交易日 ≈ 101 个 5 日锚点，其中 100 个成熟。
- regime 分布见 §4.4：fold 0–2 Bear 桶充足（10/33/34），fold 3 Bear=2、fold 4 Bear=4 明显不足。
- **λ=20 收缩在 Bear 桶样本 < 5 时会把权重拉向全局（接近 W2）**，这正是预期行为，但必须作为协议显式固定：**某 regime 桶成熟样本 < 阈值时向全局滚动权重收缩，或直接回退 W2 权重**，否则 fold 3/4 的 W3 结果不可解释。

**结论（待确认 → 建议）**：W0/W1/W2 参数在当前样本结构下**无阻塞、可直接实现**；W3 需 GPT 固定「样本不足回退规则」（§6.3、§10 问题 7）。

---

## 6. 缺失 / 现金 / 回退处理

### 6.1 缺失专家（单专家不可用日）

- Technical 有 10 个 SMA50 预热锚点不可用（2016 年初），Fundamental 全可用。
- **建议**：单专家不可用日，该专家权重重归一化到剩余专家（即权重全给可用专家）；两专家都不可用的锚点跳过（不计入 credit/hit）。
- 中性（`available=true, signal=0`）≠ 缺失：中性表示「可计算但目标权重为 0」，保留其「池成员」身份参与池基准，但专家组合权重为 0。

### 6.2 空选股集合 / 现金

- 某专家在某锚点日选股集合为空 → 专家目标组合为空 `{}` → 全现金。
- **建议**：全现金专家组合的 5 日收益按 0 计（现金收益），其 credit = 0 − 池超额 = 负池超额；或该锚点对「该专家」标记为「无持仓」并在 hit 统计中单独报告。**需 GPT 二选一**（§10 问题 8）。

### 6.3 regime 桶样本不足（W3 特有）

- 固定回退：某 regime 桶成熟样本 < 5 → 向 W2 全局滚动权重收缩（λ=20 的极端形态）或直接复用 W2 权重。**需 GPT 固定阈值与回退方向**（§10 问题 7）。

---

## 7. 未来组合实验接口设计（草案）

P2 实现 W0—W3 时建议新增以下接口（本轮**未实现**，仅设计）：

1. **专家→目标权重适配层**：`expert_target_weights(expert_state, date, universe) -> {symbol: weight}`，Technical 读当日 active state、Fundamental 读 carried-forward state。
2. **融合策略类**：`FusedStrategy(W0|W1|W2|W3)`，实现 `target_weights(d, view) = w_tech·tech + w_fund·fund`，注册进 `STRATEGY_CLASSES`（`src/experiments/strategies.py`）。
3. **权重估计器**：`WeightEstimator`，W2/W3 通过 `CausalCreditLedger.history(feature_as_of=当日收盘, outcome_before=下一分区起点)` 读已成熟表现；W3 额外按 `regime_history` 的 `labeling_mode="pit"` 标签条件化。
4. **共同评价构建器**（§2.3）：`build_aligned_evaluation(...)` → `output/aligned_evaluation/v1/`，产出锚点级 `{expert, fold, anchor_date, credit, hit}`。

**防前视约束（逐条封堵）**：权重估计只用 `feature_as_of = 决策日收盘` 且 `outcome_before = 下一分区起点`（purge 跨分区）；regime 标签只用 `labeling_mode="pit"` 的因果可得行；`target_weights` 只读 `PITView` 当日及以前数据。

---

## 8. 防前视测试计划

新增 8 项 `tests/regime/test_regime_history.py` 已覆盖 regime 历史标签侧的防前视，**全部通过**：

| 测试 | 防前视/正确性目标 |
|---|---|
| `test_columns_and_labeling_mode` | 输出列 + split/labeling_mode 语义（train→retrospective，cal/test→pit） |
| `test_fit_cutoff_equals_train_end` | fit_cutoff = train_end |
| `test_same_train_window_gives_same_threshold` | 同 train 窗口 → 同阈值（确定性） |
| `test_per_fold_different_train_gives_different_version` | 不同 train → 不同 threshold_version（逐折隔离） |
| `test_no_lookahead_future_bar_does_not_change_past` | 未来一根 K 线不改变历史标签（3 日持久化过滤压制单日跳变） |
| `test_deterministic` | 两次构建逐帧相等 |
| `test_empty_train_vix_skips_fold` | train 无 VIX → 跳过该折 |
| `test_usable_anchors_exclude_partial_window` | 尾部不足 5 日窗口被排除 |

P2 实现融合策略与共同评价构建器后，需**补充**以下防前视测试（本轮未写，属 P2 范围）：

1. 权重估计器在 `feature_as_of` 只看到 `<= T` 的成熟记录（purge 跨分区结果）。
2. `labeling_mode="retrospective"` 的行永不被 W3 当作决策时可得的 regime 状态。
3. 融合策略 `target_weights` 不读取 `as_of` 之后的价格。
4. 共同评价构建器对同一锚点，用截断到锚点日的数据与完整数据构建出的 credit/hit 一致（no-lookahead）。

---

## 9. Git 检查点清单（仅建议，未执行）

沿 P0 §4.3，P1 新增文件需纳入 checkpoint（`git add` 精确到文件，**禁止 `git add -A`**）：

**应纳入版本控制：**

- 源码：`src/regime/history.py`（新增）。
- 脚本：`scripts/experiments/build_regime_history.py`（新增）。
- 测试：`tests/regime/test_regime_history.py`（新增，8 项）。
- 报告：`docs/plans/PRIMOAGENT_P1_FUSION_PROTOCOL.md`（本报告）。
- 小型完整性锚点：`output/regime_history/v1/manifest.json`（体积小、内容寻址）。

**不应提交（大数据，靠 manifest 复现）：**

- `output/regime_history/v1/regime_history.csv`（9980 行，可复现）。
- 沿用 P0 的 `data/`（1.7GB）、`output/credit_ledger/*.jsonl`（122MB）排除规则。

**.gitignore 建议新增**（追加到 P0 建议之后）：

```gitignore
output/regime_history/*.csv
output/aligned_evaluation/
```

**待确认**：P2 前是否授权执行 checkpoint 入库 + 打标签（写操作，需明确授权，§10 问题 10）。

---

## 10. 必须由 GPT 与用户决定的研究设计问题（P1 遗留）

1. **共同评价构建器命名与输出目录**：确认新增 `scripts/experiments/build_aligned_evaluation.py` → `output/aligned_evaluation/v1/`（§2.3）。
2. **融合层级**：确认「每个专家各自形成只做多目标组合，再按专家权重融合两个组合」（而非先融合信号再形成单一组合）。
3. **Fundamental 每日持仓是否用 carried-forward state**（月度选股延续到下次调仓）——否则无法与日频 Technical 在同一调仓框架融合。
4. **空选股集合处理**：全现金专家组合 credit 按现金（收益 0）还是跳过该锚点（§6.2）。
5. **W3 Bear 桶样本不足**（fold 3=2、fold 4=4）的收缩/回退阈值与方向（§6.3）。
6. **权重粒度与更新频率**：专家级（2 个权重）每日/每月更新？上下限与失效回退。
7. **共同口径确认**：是否正式冻结「credit = 专家组合 5 日毛收益 − 池等权 5 日毛收益；hit = credit > 0」为 W1—W3 的评价口径（§2.1）。
8. **开发验证 vs 最终时间外**：2022—2026 测试折已看过，是否等待 2026-09-11 之后新数据作时间外评测。
9. **Git checkpoint 授权**：是否授权 P2 前执行 §9 的 checkpoint 入库。

---

## 附：本轮新增/修改文件

**新增：**

- `src/regime/history.py` — fold 级 regime 历史标签构建（`build_regime_history`、`evaluation_anchors`、`usable_anchors`、`regime_distribution`）。
- `scripts/experiments/build_regime_history.py` — CLI，产出 `output/regime_history/v1/`。
- `tests/regime/test_regime_history.py` — 8 项测试。
- `output/regime_history/v1/manifest.json` + `regime_history.csv` — 新派生产物（9980 行，5 折）。
- `docs/plans/PRIMOAGENT_P1_FUSION_PROTOCOL.md` — 本报告。

**修改：** 无（未修改任何冻结模块/账本/专家定义/协议/Git 状态）。

## 附：证据索引（相对主仓库）

- regime 历史：`src/regime/history.py`、`scripts/experiments/build_regime_history.py`、`tests/regime/test_regime_history.py`、`output/regime_history/v1/manifest.json`
- 冻结 detector：`src/regime/detector.py`、`src/regime/data.py`
- 专家状态：`src/experts/state.py`、`src/experts/technical.py`、`src/experts/fundamental.py`、`src/experts/signal.py`
- 账本：`src/credit/ledger.py`、`output/credit_ledger/v1/{manifest,acceptance}.json`
- 执行/成本：`src/experiments/strategies.py`、`src/experiments/execution.py`、`src/experiments/runner.py`
- 折构建：`src/experiments/folds.py`、`src/experiments/config.py`
- 前置审计：`docs/plans/PRIMOAGENT_P0_RESTART_AND_FUSION_AUDIT.md`
