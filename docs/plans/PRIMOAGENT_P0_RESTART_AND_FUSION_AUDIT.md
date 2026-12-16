# PrimoAgent P0：项目恢复与 Dynamic Weight 前置审计

- 审计日期：2026-12-09（北京时间）
- 主仓库：`C:\Users\DELL\Desktop\primoagent\repo`
- 范围：项目恢复、环境与测试基线、Git 与冻结成果保护、Dynamic Weight（W0—W3）前置条件、实验协议可行性。
- 本轮性质：**只读审计 + 建议**。未实现任何新算法、未修改冻结协议/账本/专家、未执行 git 写操作、未重跑投资策略实验。

> 本文与 `PrimoAgent_项目现状与后续讨论_2026-12-09.md` 互补：那份是项目级梳理，本文是面向下一阶段工程实现的前置审计。凡本文用「事实/推导/建议/待确认」标注，避免把推断写成已发生事实。

---

## 1. 当前项目真实状态

**结论（事实）**：项目已完成的可靠里程碑止于 **2026-10-04** 的 Gate 3B 冻结 + Causal Credit Ledger v1 验收 + AI Safety Stage 2 冻结。Dynamic Weight / Confidence Calibration / 确定性 Risk Optimizer / 完整消融 / Decision Passport 均未实现。Git HEAD 仍停在 `0d70bdc`（2026-09-24），10 月以后的全部成果（Regime / Expert / Ledger / AI Safety 代码、测试、冻结 manifest）都未进入 Git。

模块状态（与讨论文档 §1 一致，此处不再复述表格），需强调三点：

1. **130.32% 是确定性等权基线收益，不是多智能体系统收益**（Gate 2 §2、§11.3）。
2. **`directional_credit` 是未扣成本的方向诊断值，不是组合净收益、也不是因果贡献**（CAUSAL_CREDIT_LEDGER_SPEC.md §Schema、`src/credit/ledger.py:289`）。
3. **AI Safety 支线已冻结为独立研究，暂不接入主系统**（AI_SAFETY_STAGE2_ACCEPTANCE.md）。

---

## 2. 开发环境恢复结果

**结论（事实）：环境完整，无缺失依赖，无需安装/升级。**

| 项 | 值 |
|---|---|
| Python | 3.13.9（`/c/Users/DELL/anaconda3/python`，conda `base`） |
| pandas | 2.3.3 |
| numpy | 2.3.5 |
| pyarrow | 21.0.0 |
| backtrader | 1.9.78.123 |
| pytest | 8.4.2（含 pytest-mock 3.15.1） |
| scipy / PyYAML / python-dotenv / aiohttp / requests | 均存在 |

- **不存在 `venv/`**。仓库 `CLAUDE.md` 第 11 行 `source venv/Scripts/activate` 已过时（该文档其余「架构」描述也多处对应旧五智能体原型，见讨论文档 §6.4）。实际运行直接使用 conda base。
- 未安装、未升级任何依赖（遵守「不改变可能影响原实验的核心依赖」）。

---

## 3. 分组测试结果及异常定位

使用 `python -m pytest <dir> --import-mode=importlib -q -p no:cacheprovider` 分目录运行。

| 目录 | passed | failed | skipped | 耗时 | 慢测试（前 3） |
|---|---:|---:|---:|---:|---|
| tests/data | 37 | 0 | 0 | 51.97s | `test_cache_equivalent_to_uncached` 20.37s；`test_cache_avoids_repeated_parquet_reads` 7.38s；`test_read_historical_context_function` 6.82s |
| tests/experiments | 26 | 0 | 0 | 2.31s | `test_full_walk_forward_is_deterministic` 1.15s |
| tests/regime | 13 | 0 | 0 | 0.85s | — |
| tests/experts | 57 | 0 | 0 | 3.69s | `test_news_expert_does_not_call_llm` setup 2.59s |
| tests/credit | 26 | 0 | 0 | 0.81s | — |
| **合计** | **159** | **0** | **0** | **~60s** | — |

全量 `pytest tests --import-mode=importlib -q` 本次在 **52.21s 内完成，159 passed / 0 failed / 0 skipped**（`EXIT_CODE=0`）。

**异常定位（重要）**：此前「全量测试长时间未结束」并非死锁或挂起，而是 `tests/data` 目录内基本面缓存冷解析测试（`test_fundamentals_cache.py`，尤其 `test_cache_equivalent_to_uncached` 单条 20.37s、其余 5–7s）在冷读 SEC Parquet 时累计约 50s，加上 `-q` 无进度输出，被误判为卡死。**分目录或全量运行现在都能正常结束。**

历史 `acceptance.json` 记录 `159 passed / 0 failed / 0 skipped`（原 133 + Ledger 26），与本次一致。

**结论：无 blocker。测试基线已完全恢复。**

---

## 4. Git 状态与 checkpoint 建议

### 4.1 实际 Git 状态（事实）

```
branch: main
HEAD:   0d70bdc "perf(data): cache PIT fundamentals for walk-forward queries" (2026-09-24)
        领先 upstream/main 8 个提交
tags:   gate1-pit-passed, gate2-benchmark-passed   （无 Gate3B / Ledger / AI Safety 的 git 标签）
remote: origin = github.com/libailiu666666/PrimoAgent；upstream = github.com/re0721/PrimoAgent
```

- 未暂存修改：`README.md`、`src/tools/tiingo_tool.py`（均为旧工作区改动，非本轮引入）。
- 未跟踪文件（大量）：`src/credit/`、`src/experts/`、`src/regime/`、`src/news/`、`src/tools/sec_edgar_tool.py`、`tests/{credit,experts,regime}/`、`scripts/{data,quality,diagnostics,experiments}/`、`docs/plans/*`、`docs/reports/`、`output/{credit_ledger,expert_states,experts,gate3b_freeze,regime}/`、`data/`、`.env.example`。
- 敏感配置：`.env` **已被 `.gitignore` 第 146 行忽略且未被跟踪**（内含真实 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`TIINGO_API_KEY` 等）；`.env.example` 仅含空占位符，可安全入库。**未发现密钥泄漏进 Git。**

### 4.2 大型/敏感数据现状（事实）

| 路径 | 大小 | 是否被 .gitignore 忽略 |
|---|---:|---|
| `data/ai_safety/` | **1.7 GB** | ❌ 否（未被忽略，`git add -A` 会误提交） |
| `output/data/` | 242 MB | ✅ 是（`output/data/`） |
| `output/credit_ledger/v1/track_a.jsonl` | 100 MB | ❌ 否 |
| `output/credit_ledger/v1/track_b.jsonl` | 27 MB | ❌ 否 |
| `output/cache/`、`output/yfcache/`、`output/experiments/` | — | ✅ 是 |
| 已跟踪旧产物 `output/backtests/*.png`（~2.7MB）、`output/yfcache/http_cache.sqlite`（24KB） | — | 已入 Git（历史遗留，`output/backtests/` 未被忽略） |

**关键风险**：`.gitignore` 覆盖了 `output/{cache,data,logs,reports,experiments,yfcache}`，但**没有**覆盖 `data/`（1.7GB AI Safety 数据）和 `output/credit_ledger/`（122MB JSONL）。若直接 `git add -A`，会把 1.7GB + 122MB 二进制/数据文件误提交。

### 4.3 Git checkpoint 建议（仅建议，未执行）

**应当纳入版本控制（源码 / 协议 / 小型完整性锚点）：**

1. 源码：`src/credit/`、`src/experts/`、`src/regime/`、`src/news/`、`src/tools/sec_edgar_tool.py`、以及 Gate 2 已有的 `src/experiments/`、`src/data/`。
2. 测试：`tests/credit/`、`tests/experts/`、`tests/regime/`（补齐 159 项测试基线）。
3. 协议与报告：`docs/plans/` 全部冻结协议与验收报告（`PIT_FROZEN_SPEC.md`、`GATE2_REPORT.md`、`GATE3B_FINAL_REPORT.md`、`CAUSAL_CREDIT_LEDGER_SPEC.md`、`AI_SAFETY_STAGE2_ACCEPTANCE.md` 等）、`docs/reports/`、`docs/data/`、`configs/`、`scripts/`。
4. 冻结完整性锚点（体积小、内容寻址，是复现的钥匙）：各 `manifest.json`、`acceptance.json`、`audit.json`、`*_spot_checks.csv`。
5. `.env.example`（空占位符）。

**不应直接提交（大数据，靠 manifest 哈希 + 生成脚本保证可复现）：**

- `data/`（1.7GB）、`output/data/`、`output/cache/`、`output/yfcache/`、`output/csv/`、`output/experiments/`。
- `output/credit_ledger/v1/track_*.jsonl`（100MB + 27MB，内容已在 `manifest.json` 中以 SHA-256 锚定，可通过 `scripts/experiments/build_credit_ledger.py` 复现）。

**建议更新 `.gitignore`**，新增至少：

```gitignore
# PrimoAgent 冻结产物的大数据体（manifest/acceptance/audit 保留入库）
data/
output/credit_ledger/*.jsonl
output/expert_states/*.parquet
output/experts/*.parquet
output/regime/*.csv
output/backtests/          # 决定是否继续跟踪旧回测图
```

（保留 `manifest.json` / `acceptance.json` / `audit.json` / `*_spot_checks.csv` 不被忽略。）

**建议打标签**：Gate 3B 与 Ledger 目前只有本地内容哈希冻结、没有 git 标签。建议在完成上述入库后为 `gate3b-final-v1`、`causal-credit-ledger-v1`、`ai-safety-stage2-v1` 补建标签（需 GPT/用户确认，属写操作，本轮不执行）。

### 4.4 冻结产物完整性（事实）

以下冻结产物均存在且与验收记录一致（本轮的哈希核验在 2026-12-09 已由讨论文档完成，本轮只确认文件在位、未改动）：

- `output/credit_ledger/v1/`：`manifest.json`、`acceptance.json`、`track_a.jsonl`（77,288 记录）、`track_b.jsonl`（21,203 记录）、两轨 spot_checks CSV。
- `output/gate3b_freeze/v1/`：`manifest.json`（28338B）、`audit.json`（129595B）。
- `output/expert_states/manifest.json`、`output/regime/manifest.json`。
- `output/experiments/gate2_baseline_*/manifest.json` + `results.csv` + `equity/` + `fills/`。

`acceptance.json` 关键统计与讨论文档 §3.7 一致：Track A `technical 73680 + fundamental 3608 = 77288`，Track B `technical 19648 + fundamental 968 + news 587 = 21203`；`test_results.total_passed = 159`；三路历史回放计数与 manifest 一致。

---

## 5. Expert 与 Ledger 实际语义（代码级核对）

### 5.1 Expert 语义（推导自代码，已核对）

| 项 | Technical | Fundamental |
|---|---|---|
| 定义 | SMA20−SMA50 符号 | 每月首个交易日按 PIT ROA 横截面取 top-K |
| signal | `+1`(上穿) / `0`(精确相等=可用中性) / `−1`(下穿) | `+1`(入选 top-K) / `0`(可算但未入选) / **从不发 −1** |
| available=false | 历史不足（`SMA50` 无值） | 无 ROA，或非调仓日 |
| 频率 | 每日重新计算，不沿用 | 仅调仓日产生事件；状态持续到下月首个交易日 |
| 版本 | `technical_sma20_50_v1` | `fundamental_top10_ranking_v1` |
| 代码位置 | `src/experts/technical.py:59-74` | `src/experts/fundamental.py:120-151` |

`available=false` 与 `available=true, signal=0` 的区别在 `src/experts/signal.py:72-73` 强制（不可用必须 signal=0；中性/零配置是 available=true）。两者在融合前必须分开处理（`src/experts/state.py:151` 状态层同样保留此区别）。

### 5.2 审计结论（任务 3.1）：方向命中率不适合直接跨专家比较

**待确认 → 建议结论**：Technical 与 Fundamental 的 `signal` 语义不对称，不能直接做「方向命中率」比较：

- Technical `−1` 是有方向的看空；Fundamental **从不发 −1**，其 `0` = 「可计算但未入选 = 目标配置为零」，**不代表预测下跌**。
- Fundamental 的选股能力只体现在「入选 vs 未入选」的相对区分，不是绝对方向预测。
- 因此 `direction_correct`（`signal × realized_return > 0`）对两个专家含义不同：Technical 的 `direction_correct=false` 是「方向判反」，Fundamental 的 `signal=0` 事件 `direction_correct=null`（`src/credit/ledger.py:89-91`、`289-290`），根本不参与方向命中。

**建议**：用「选股相对表现」而非「方向命中」作为共同口径（见 §7）。

### 5.3 Ledger 语义（事实，代码级核对）

`src/credit/ledger.py`：

- Schema（`CreditRecord`，`LEDGER_COLUMNS` 第 123 行）保留：身份（`ledger_id`/`prediction_id`/`track`/`expert_id`/`symbol`/`prediction_kind`）、预测证据（`feature_as_of`/`signal_generated_at`/`signal`/`signal_version`/`source_signal_date`/`evidence_ids`/`regime_at_signal`/`regime_threshold_version`）、期限执行（`horizon_trading_days`/`execution_at`/`outcome_end_at`）、结果（`entry_price`/`exit_price`/`realized_return`/`directional_credit`/`direction_correct`）、协议（`outcome_version`/`ledger_version`）。
- 结果协议固定 `next_open_to_hth_close_gross_v1`、h=5：`entry_date=dates[i+1]`、`exit_date=dates[i+5]`，`realized_return = exit_close/entry_open − 1`（`src/credit/ledger.py:256-257`、`278`）。
- `directional_credit = signal × realized_return`（`src/credit/ledger.py:289`）。
- 成熟约束：`outcome_available_at = max(outcome_end_at, entry_price_available_at, exit_price_available_at)`，且 `history()` 只返回 `outcome_available_at <= feature_as_of`（`src/credit/ledger.py:184-185`）。
- 只接收独立 `signal_event`，**拒绝**带 `state_version` 的沿用状态（`build_mature_records` 第 219 行 + 测试 `test_carried_news_state_not_input_as_new_prediction`）。即 carried-forward 状态不会每天被重复记账。

### 5.4 审计结论（任务 3.2）：Ledger 对动态权重消费的支持边界

| 检查点 | 结论 |
|---|---|
| 是否保留足够信息重构每次专家选股 | ✅ 是：`symbol + signal + signal_version + feature_as_of + source_signal_date` 足以重建每次选股/看空判断 |
| 能否获得同日期、同股票池可比较未来五日收益 | ⚠️ 部分：每条记录有自己的 `realized_return`（5 日），但**没有「池基准收益」列**；要算「选中 vs 池平均」，需按 `feature_as_of`/调仓日分组，把同池所有事件（含 `signal=0`）的 `realized_return` 平均，作为池基准 |
| 能否按独立信号生成事件聚合 | ✅ 是：`prediction_id` 去重、`history()` 可按 `expert_id/symbol/signal_version/horizon` 过滤 |
| 能否避免 carried-forward 重复评价 | ✅ 是：只记账独立事件，状态不重复入账 |
| 日频 Technical 与月频 Fundamental 对齐 | ⚠️ 需协议：Technical 每交易日 30 只事件、窗口高度重叠；Fundamental 每月一次、窗口基本不重叠 |
| 五日窗口重叠影响 | ⚠️ 是：Technical 相邻日窗口重叠 4/5；不能当作 IID 样本做普通显著性检验（讨论文档 §6.5 已声明） |

---

## 6. 共同专家评价指标的可行性（任务 3.3）

**GPT 待论证方案**：比较「专家选中股票的平均未来五日收益」减「同期可用股票池的平均未来五日收益」。

### 6.1 可行性判断（建议）

**可行，但必须新增一层「派生评价层」，不能改 Ledger 原账本。**

理由：Ledger 每条记录已含 `realized_return`（选中/未选中个股的 5 日毛收益），因此「选中均值」与「池均值」都能从 Ledger **通过分组查询**得到，无需重跑回测：

- Technical：按 `(feature_as_of)` 分组 → 当天所有 available 事件的 `realized_return` 均值 = 池；`signal=+1` 子集均值 = 选中。
- Fundamental：按调仓日分组 → 当天所有 available 事件的均值 = 池；`signal=+1`（top-K）均值 = 选中。

但有两个前提需在协议中固定，否则不可比：

1. **空选股集合**：若某日/月选中集合为空（如 Technical 某日无任何 `SMA20>SMA50`，或 Fundamental 无可用 ROA），该时点不能纳入「选中均值」，需定义回退（例如该时点跳过，或记录为「无持仓收益=0」）。`target_weights` 空时已返回 `{}`（全现金），对应收益应按现金处理还是跳过，需二选一。
2. **频率/数量偏差**：Technical 有 73,680 个事件（每日 30 只），Fundamental 只有 3,608（每月 30 只）。若在**事件级**直接平均，Technical 会主导聚合；若在**日期级**先平均再聚合，则两者权重更均衡，但「五日窗口重叠」仍未解决（相邻日不是独立样本）。

### 6.2 更简单、可靠的共同口径（建议）

优先采用 **日期级（或调仓期级）的「选股超额 = 选中等权收益 − 池等权收益」，再按 fold/年份聚合为平均超额与逐期序列**，并**只做描述性对比**（均值 + 分年 + 分 regime），不做对 Technical/Fundamental 的显著性强断言（因窗口重叠与频率不齐）。这比「方向命中率」更贴合两者都是「选股/择时」的语义，也避开了 Fundamental 无 −1 的不对称问题。

> 保留 Ledger v1 原账本不动；派生评价层作为只读查询脚本，输出到新目录。

---

## 7. 目标组合融合方案的可行性（任务 3.4）

### 7.1 Gate 2 真实目标持仓逻辑（事实）

- `TechnicalStrategy.target_weights`（`src/experiments/strategies.py:103-115`）：每日，仅对 `SMA20>SMA50` 的股票做多，等权；`−1`/`0` 都映射为「不在多头名单」→ 权重 0（退出/空仓），**不卖空**。
- `FundamentalStrategy.target_weights`（`src/experiments/strategies.py:118-138`）：每月，top-K ROA 等权做多，权重 0 = 空仓，**不卖空**。
- 两者都是「只做多、选中等权、未选中权重 0」。执行层 `_clip_weights`（`src/experiments/execution.py:109-118`）只做非负裁剪，无卖空/杠杆。

### 7.2 融合接口缺口（推导）

现有 `BaselineStrategy` 是「单体策略 → `target_weights(d, view)`」，**不是可组合的专家接口**。要实现「每个专家各自形成只做多目标组合，再按专家权重融合两个目标组合」，需要新增：

1. **专家→目标权重的适配层**：把 Expert 的日度 active state（不是 Ledger 事件）转成 `{symbol: weight}`。关键点：**Fundamental 的每日持仓应来自 carried-forward state**（`src/experts/state.py:110-115`），而不是只在调仓日产生非零权重；Technical 每日重算，直接用当日 state。
2. **融合策略类**：`target_weights(d, view) = w_tech × tech_targets + w_fund × fund_targets`，其中权重由 W0/W1/W2/W3 决定。
3. **权重估计器**：W2/W3 通过 `CausalCreditLedger.history(feature_as_of=当日收盘, track="track_a", outcome_before=下一分区起点)` 读取已成熟历史表现。该接口已强制 cutoff 与 purge（`src/credit/ledger.py:170-204`），天然防前视。

### 7.3 衔接与成本要点（建议）

- 月度 Fundamental 与日频 Technical 衔接：融合组合**每日调仓**时，Fundamental 侧权重来自其 carried-forward state（月度稳定），Technical 侧每日变动 → 整体仍会产生日频换手（叠加在 Technical 的高换手之上）。
- 技术负信号 → 空仓/退出：沿用 Gate 2「`−1`=不在多头名单=权重 0」，第一版**不卖空**（与冻结基线一致）。
- 直接复用 Walk-forward runner？✅ 可以复用 `runner.run_walk_forward` 的折构建、数据加载、`run_backtest` 执行引擎、成本模型、metrics/manifest；但需把融合策略注册进 `STRATEGY_CLASSES` 并新增配置。**注意**：`runner.py:91` 目前只在 `"fundamental_only" in strategies` 时实例化 `HistoricalDataStore`；融合策略若需要 ROA，也得触发 store 实例化，或让融合策略自持 store。
- 额外调仓与成本：融合每天重算权重会引入比「纯 Fundamental」更高的换手，必须在 `commission_bps` 网格下与 `technical_only` 一样做成本敏感性（`technical_only` 50bps 下 76.92%→0.42% 是前车之鉴，Gate 2 §3、§11.1）。

---

## 8. W0—W3 的前置条件审计（任务 3.5 相关）

### 8.1 Regime 数据覆盖（重要发现）

**发现（事实 + 推导）**：当前 `build_regime_map` 只为**测试折日期**生成 regime 标签（`src/experts/regime.py:44-51`：`detect_series(spy, vix, test_dates)`）。因此：

- Ledger 的 `regime_at_signal` / `regime_threshold_version` 只在 2022—2026 测试日期有值；**2017—2021 训练/校准年的 Ledger 记录 `regime_at_signal` 为空（`UNKNOWN_REGIME=""`）**。
- **后果**：W3（regime-aware 权重）要在历史训练期「按 regime 条件估计专家表现」，但训练期记录没有 regime 标签，无法直接条件化。要么（a）为 2017—2021 补算 regime 标签（`RegimeDetector.detect_series` 是因果/确定性的，技术上可行，但属于**新的派生产物**，需协议授权，且要明确「这不是重建冻结数据、不覆盖已冻结测试标签」）；要么（b）只在测试期做 regime 条件（样本严重不足）。

**这是 W3 最关键的阻塞前置条件，需 GPT 决策**（见 §10 问题 5）。

### 8.2 Regime 阈值与折的 PIT 约束（事实）

- `RegimeDetector.fit` 只用该折 train 窗口 VIX 拟合 q40/q70，cal/test 永不参与（`src/regime/detector.py:173-192`）；`detect_series` 只用 `<=T` 的滚动窗口（因果）。**满足 PIT 约束**。
- 各折阈值已冻结在 `output/regime/manifest.json`（fold 0 的 q40=13.35/q70=19.60 … fold 4 q40=15.46/q70=20.87，`threshold_version` 各异）。

### 8.3 分折 regime 样本不均衡（事实，来自 `output/regime/manifest.json` diagnostics）

| fold | 测试年 | Bull | Neutral | Bear |
|---|---:|---:|---:|---:|
| 0 | 2022 | 4.78% | 24.30% | **70.92%** |
| 1 | 2023 | 59.20% | 37.60% | 3.20% |
| 2 | 2024 | **97.22%** | 2.78% | **0%** |
| 3 | 2025 | 65.60% | 26.40% | 8.00% |
| 4 | 2026(partial) | 84.48% | 15.52% | **0%** |

**后果（建议）**：fold 2、fold 4 **没有 Bear 样本**，fold 0 几乎全是 Bear。W3 按 regime 分桶估计会出空单元格。必须预先固定「样本不足回退规则」（例如：某 regime 桶样本 < 阈值时向全局均值收缩，或回退到 W2 的滚动表现权重），否则各折结果不可比。

### 8.4 历史窗口候选参数的适用性（待确认 → 建议不自动照搬）

过去讨论的「global rolling window=60 交易日、regime history=252 交易日、shrinkage λ=20、Beta smoothing」均**未冻结**。结合实际样本结构：

- Technical 每交易日约 30 个事件（长期 73,680 条 ≈ 2461 天 × 30 只），60 交易日窗口 ≈ 1800 个事件，样本充足。
- Fundamental 每月才 30 个事件，60 交易日（~2.7 月）只积累 ~2 个月的调仓事件，样本偏少；252 交易日（~1 年）也只有 ~12 个月。**Fundamental 的滚动窗口必须比 Technical 长（或用「月」而非「交易日」计数），否则权重估计噪声极大**。
- shrinkage/Beta smoothing 具体参数需在冻结协议中由数据驱动确定，不能照搬讨论值。

---

## 9. 实验协议可行性审计（任务四）

### 9.1 可直接复用 / 需新增（结论）

| 组件 | 复用 / 新增 |
|---|---|
| 股票池（30 股，`configs/experiments/gate2_baseline.yaml` universe） | ✅ 复用（W0—W3 必须同一股票池） |
| 折构建 `build_annual_expanding_folds` + `select_dates` | ✅ 复用（同一 5 折，`src/experiments/folds.py`） |
| 数据加载 `load_universe` / `load_spy` | ✅ 复用 |
| T+1 执行 `run_backtest` + `CostModel` | ✅ 复用（`src/experiments/execution.py`） |
| 指标/汇聚 `compute_metrics` / `pool_metrics` | ✅ 复用 |
| manifest 构建 | ✅ 复用 |
| 专家→权重适配层（active state → 目标权重） | ➕ 新增 |
| 融合策略类（W0/W1/W2/W3） | ➕ 新增 |
| Ledger 消费权重估计器（W2/W3） | ➕ 新增 |
| 训练/校准年 regime 标签（W3 需要） | ➕ 新增派生产物（需授权） |
| 共同评价派生层（§6） | ➕ 新增只读查询 |

### 9.2 未来信息泄漏风险（需在协议中逐条封堵）

1. 权重估计必须经 `Ledger.history(feature_as_of=决策日收盘, outcome_before=下一分区起点)`（purge 跨分区成熟结果），且只读 train+cal 分区（`prediction_start/prediction_end`）。
2. regime 标签在决策时点必须因果可得（detector 已因果）；但 W3 若用「训练期补算的 regime 标签」，其阈值仍必须只用该折 train 窗口拟合。
3. 融合策略的 `target_weights` 只能通过 `PITView` 读当日及以前数据（`execution.py:254-260` 已截断到 `as_of`）。

### 9.3 重复评价 / 频率不公平（需决策）

- Technical 日频事件在权重评价中会支配 Fundamental（§6.2）。需决定：权重按「专家级」估（2 个专家，天然均衡）还是「事件级」估（Technical 支配）。建议**专家级**：每个专家先汇总出自己的历史表现标量/序列，再据此定专家权重。
- 五日窗口重叠：不把事件当 IID；聚合到「日期级超额」后再跨期比较。

### 9.4 毛表现 vs 净收益（需分列报告）

`Ledger.directional_credit` 是**未扣成本的方向诊断**；组合收益是**扣成本净收益**。两者必须分列：用 Ledger 估「专家毛选股能力」用于定权重，用 `run_backtest` 报告「融合组合扣成本净收益」。融合若抬高换手，毛/净会显著背离（参照 `technical_only` 成本塌缩）。

### 9.5 历史测试区间定位（事实 + 建议）

- 现有 2022—2026 测试折结果（等权 130.32% 等）**已被查看**（讨论文档 §8.1 已警示）。这些年份已不再是「完全未见的最终测试集」。
- 建议：在协议中区分「开发验证区间」与「最终时间外评测区间」。数据止于 2026-09-11；若后续有 2026-09-11 之后的新数据，可作为**新增时间外评测**，但必须在算法冻结后再取用，且沿用同一折定义与成本口径。

### 9.6 时间外评测（可行性）

算法冻结后新增时间外区间**可行**：数据层按日期范围扩展即可，折定义是数据驱动的（`folds.py`），但需要（1）先冻结融合协议，（2）确认新数据与既有 Tiingo/Yahoo 复权快照口径一致，否则哈希与结果不可比。

---

## 10. 必须由 GPT 与用户决定的研究设计问题

1. **信号到仓位的映射**：`−1` 是第一版就定义为「退出/空仓（权重 0）」还是「卖空」？建议沿用冻结基线：**只做多，−1=退出，不卖空、不加杠杆**。
2. **融合层级**：确认「每个专家各自形成只做多目标组合，再按专家权重融合两个组合」（GPT 已倾向），而不是「先融合信号再形成单一组合」。
3. **Fundamental 每日持仓是否用 carried-forward state**：确认月频调仓后的日度持仓延续到下次调仓（否则月度选股与日频 Technical 无法在同一日调仓框架下融合）。
4. **共同评价口径**：确认采用「选股超额（选中等权收益 − 池等权收益）」而非「方向命中率」；并固定空选股集合、频率不齐、窗口重叠的处理。
5. **训练/校准年 regime 标签**：是否授权为 2017—2021 补算 regime 标签（新派生产物，因果/确定性，不覆盖已冻结测试标签）以支撑 W3？还是 W3 暂只在有标签的年份内做，或改用非 regime 的滚动窗口（W2）先行？
6. **权重粒度与更新频率**：专家级（2 个权重）还是专家×股票级？每日更新还是每月更新？权重上下限、失效回退如何固定？
7. **样本不足回退**：Fundamental 月度样本、regime 分桶空单元格（fold 2/4 无 Bear）的最小样本与收缩/回退规则。
8. **缺失专家处理**：单专家不可用日是否只对可用专家重归一化？中性（`available=true, signal=0`）是否保留权重？
9. **开发验证 vs 最终时间外**：既然 2022—2026 已看过，如何划分开发验证区间与新增时间外评测区间（及是否等待新数据）。
10. **Git 入库与标签**：是否授权执行 §4.3 的 checkpoint 入库 + 为 Gate3B/Ledger/AI Safety 补 git 标签（属写操作，需明确授权）。

---

## 11. 推荐的下一阶段最小实现范围

**在 P1 只做（不越界）：**

1. 冻结「融合到持仓」协议文档（回答 §10 的 1–3、6–8）。
2. 实现**专家→目标权重适配层** + **W0（等权融合两专家组合）** + **W1（静态权重）**，作为动态方法的直接对照；复用 Gate 2 runner/execution/cost/metrics。
3. 实现**只读 Ledger 消费的 W2（滚动表现权重）**；W3（regime 感知）待 §10 问题 5 决策后再启动。
4. 新增**共同评价派生层**（§6，只读查询）用于专家级毛表现对比。
5. 在既定 5 折、同成本网格下比较 W0—W3，报告跨折差异、换手、回撤、失败情况。

**本轮严格不做**：实现 Dynamic Weight、改 Ledger、改 Expert 定义、改冻结协议、重建冻结数据、跑新策略回测、Confidence Calibration、Risk Optimizer、AI Safety 扩展、Git 写操作、覆盖既有报告/产物。

---

## 附：本轮新增/修改文件

- 新增：`docs/plans/PRIMOAGENT_P0_RESTART_AND_FUSION_AUDIT.md`（本报告）。
- 未修改任何源码、测试、冻结产物、协议或 Git 状态。

## 附：证据索引（相对主仓库）

- 专家语义：`src/experts/technical.py`、`src/experts/fundamental.py`、`src/experts/signal.py`、`src/experts/state.py`
- 账本：`src/credit/ledger.py`、`output/credit_ledger/v1/{manifest,acceptance}.json`
- 基准持仓与执行：`src/experiments/strategies.py`、`src/experiments/execution.py`、`src/experiments/runner.py`
- Regime：`src/regime/detector.py`、`src/regime/data.py`、`src/experts/regime.py`、`output/regime/manifest.json`
- 冻结协议：`docs/plans/{PIT_FROZEN_SPEC,GATE2_REPORT,GATE3B_FINAL_REPORT,CAUSAL_CREDIT_LEDGER_SPEC,AI_SAFETY_STAGE2_ACCEPTANCE}.md`
- 配置：`configs/experiments/gate2_baseline.yaml`
