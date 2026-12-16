# PrimoAgent 两个月研发与实验计划

更新时间：2026-09-22  
执行周期：8 周  
建议投入：每周 12 至 18 小时，Codex 负责代码与实验落地，Claude 负责方案复核、提示词审查与研究表达

## 一 方向结论

未来两个月的主线确定为：

```text
PIT 可信数据访问层
        ↓
Walk-forward Benchmark
        ↓
Regime 检测模块
        ↓
动态 Agent 权重
        ↓
Confidence Calibration
        ↓
简单确定性 Risk Optimizer
        ↓
消融实验与 Decision Passport
```

项目定位不再是“多个 Agent 一起预测股票”，而是：

> PrimoAgent 是一个研究金融智能体在真实时间约束、不同市场状态和不确定性条件下如何可靠协作的实验平台。

两个月内不把 TSFM、更多 Agent、GUI、实盘交易或大模型训练放入主线。这些方向有价值，但会分散时间，且无法替代可信数据、严谨评测和机制消融。TSFM 只作为第 8 周之后的扩展项。

参考文档用于确定研究方向，不把其中列出的论文名称、发布时间或实验数字直接视为已核验事实。正式报告引用前，应单独检索原论文并核对来源；本计划本身不依赖这些文献断言才能成立。

## 二 当前项目基线

### 已具备

- 五节点 LangGraph 工作流：数据采集、技术分析、新闻分析、组合决策、风险管理。
- Yahoo 与 Tiingo 十年行情、30 只股票 SEC facts 与 submissions、统一新闻事件库。
- Alpha Vantage 历史新闻 6,402 条、电话会议 425 段。
- Backtrader 回测、佣金与滑点、SPY 与等权基准。
- 风险管理器中已有基于趋势、滚动回撤和波动率的 Regime 逻辑。
- Alpha Vantage、行情和 SEC 数据质量门禁已经通过。

### 当前关键缺口

1. `data_collection_agent.py` 仍会在历史分析时调用实时 Finnhub 数据，PIT 数据尚未成为唯一入口。
2. 当前 Regime 逻辑嵌在 Risk Manager 内，使用 close-only 近似，尚不能作为独立、可消融的研究模块。
3. Portfolio Manager 仍直接采用 LLM 给出的 confidence 与 position size，缺乏样本外校准。
4. 回测尚无统一 walk-forward 折叠、实验配置、数据指纹与结果清单。
5. 现有信号只覆盖约 8 只股票、约 899 行，不足以支撑稳定性结论。
6. 项目几乎没有自动化测试，无法证明时间边界和实验隔离长期不被破坏。

## 三 最终研究问题

主问题：

> 在严格 Point-in-Time 信息约束下，结合市场状态、历史表现和校准后不确定性的动态多智能体协作，能否比单智能体和静态多智能体获得更稳定的风险调整表现？

三个子问题：

- RQ1：静态 Multi-Agent 是否稳定优于 Single-Agent？
- RQ2：Regime-aware 动态权重是否优于 Equal Weight 和固定权重？
- RQ3：Confidence Calibration 与确定性风险分配是否降低最大回撤和过度换手？

研究结论应聚焦“机制是否有效”，不以“是否长期跑赢市场”作为必须证明的目标。

## 四 两条实验轨道

为了避免新闻覆盖不一致污染长期结论，实验必须拆成两条轨道。

### 轨道 A 长周期数值与基本面基准

- 股票池：当前 30 只股票。
- 时间范围：以共同可用区间为准，目标为 2017 至 2026。
- 数据：行情、技术指标、SEC 基本面、SPY 与 VIX；不强行加入稀疏历史新闻。
- 用途：验证 PIT、walk-forward、Regime 和风险控制在长周期与跨股票条件下的稳定性。

### 轨道 B 多模态 Agent 机制实验

- 股票池：AAPL、AMZN、BA、JNJ、META、NFLX、TSLA、WMT。
- 时间范围：优先使用 2023 至 2024 的共同 Alpha Vantage 覆盖；若 2023 缺口仍未补齐，则统一退化为 2024，禁止按股票使用不同区间。
- 数据：行情、SEC、新闻、电话会议可用部分。
- 频率：数值特征每日更新；LLM Agent 采用每周一次或重大事件触发，输出最多向前保持 5 个交易日。
- 用途：验证静态与动态 Agent 协作、confidence calibration 和融合机制。

这两条轨道必须分别汇报，不能把 30 股数值结果与 8 股新闻结果混成一个总收益结论。

## 五 八周执行计划

### 第 1 周 PIT 数据访问层和测试底座

目标：任何历史决策都只能看到当时已经公开的信息。

主要任务：

- 先以 `C:\Users\DELL\Desktop\primoagent\repo` 重新打开项目，重建统一事件库并运行现有数据门禁，消除当前工作区写入范围造成的待落盘状态。
- 新建 `src/data/contracts.py`，定义行情、新闻、基本面、Agent 输出和执行记录的数据合同。
- 新建 `src/data/historical_store.py`，提供：
  - `get_market_window(symbol, as_of, lookback_days)`
  - `get_news_events(symbol, available_at_lte, lookback_days)`
  - `get_fundamentals(symbol, filed_lte)`
  - `get_trading_calendar(start, end)`
- 将 `data_collection_agent.py` 改为优先读取本地 PIT 数据，历史模式禁止调用实时接口。
- 明确四个时间字段：`feature_as_of`、`signal_generated_at`、`execution_at`、`retrieved_at`。
- 新建 `tests/data/`，覆盖未来新闻、未来财报、非交易日、重复数据、缺失字段和时区错误。
- 为输入数据生成稳定指纹，写入每次实验清单。

验收门槛：

- 任意历史日期断网可重跑。
- `available_at > signal_generated_at` 和 `filed > feature_as_of` 的返回行数为 0。
- 同一输入重复运行产生完全相同的数据快照哈希。
- PIT 与数据合同测试全部通过后才能进入第 2 周。

Codex 任务：实现数据层、迁移调用、编写测试和修复失败。  
Claude 任务：审查数据合同、时间语义与泄漏案例，给出遗漏场景清单。  
交付物：`HistoricalDataStore`、测试集、PIT 验证报告、数据快照清单。

### 第 2 周 Walk-forward Benchmark

目标：先建立不可随意改变的评测框架，再开发新机制。

主要任务：

- 新建 `scripts/experiments/run_walk_forward.py`。
- 使用时间顺序折叠，不随机打乱：训练窗口 → 校准窗口 → 测试窗口。
- 轨道 A 采用年度 expanding-window folds；轨道 B 采用 2023 预热与校准、2024 按季度测试。若仅有 2024 新闻，则改为上半年预热、下半年滚动测试，并降低结论强度。
- 明确执行规则：T 日收盘形成特征，盘后产生信号，T+1 日开盘成交。
- 固定佣金、滑点、换手率和现金占用；增加 0、10、20、50 bps 成本敏感性。
- 建立确定性基线：Buy and Hold、SPY、等权组合、Technical-only、Fundamental-only。
- 每次运行保存配置、随机种子、数据指纹、Git 提交号、模型名、提示词版本和结果路径。

验收门槛：

- 同一配置连续运行两次，非 LLM 基线结果完全一致。
- 所有成交都满足 `feature_as_of < signal_generated_at < execution_at`。
- 任何折叠都不得用测试期数据拟合阈值、权重或校准器。
- 一条命令可生成完整折叠结果和汇总报告。

Codex 任务：实现实验编排、执行时间测试、基线和结果清单。  
Claude 任务：以审稿人视角检查评测协议，重点寻找数据窥探和不公平基线。  
交付物：walk-forward runner、基线结果、成本敏感性表、实验 manifest。

### 第 3 周 Regime 模块重构

目标：把现有风险管理器中的 Regime 逻辑变成独立、可解释、可消融的模块。

主要任务：

- 新建 `src/regime/detector.py`，从 `risk_manager_agent.py` 提取 Regime 计算。
- 输入从 close-only 近似升级为真实 OHLCV、SPY 与 VIX，但保留 close-only 回退路径。
- 第一版仅使用透明规则：趋势、波动率、市场回撤，输出 Bull、Neutral、Bear 和置信分数。
- Regime 阈值只在训练期确定，并在实验开始前冻结。
- 检查 Regime 持续性、切换频率和未来数据泄漏；避免每天在三类之间抖动。
- Risk Manager 改为消费 Regime 结果，不再自行计算另一套状态。

验收门槛：

- 同一天所有 Agent 使用相同 Regime。
- Regime 输入全部满足 PIT 时间约束。
- 状态切换和持续时长能够解释，不出现明显单日噪声主导。
- `Regime on` 与 `Regime off` 可由配置切换，便于消融。

Codex 任务：模块重构、特征计算、状态测试、配置开关。  
Claude 任务：审查 Regime 定义的经济含义，检查解释是否与实现一致。  
交付物：独立 RegimeDetector、状态诊断图、单元测试和配置说明。

### 第 4 周 结构化 Agent 输出和动态权重

目标：把“Portfolio Agent 阅读几段文字”升级为可计算的专家融合。

主要任务：

- 统一 Quant、News、Fundamental 三类证据的输出结构：
  - `signal`：-1、0、1
  - `raw_confidence`：0 至 1
  - `evidence_ids`
  - `feature_as_of`
  - `model_version` 与 `prompt_version`
- 暂不新增独立 Fundamental LLM Agent；先把现有 SEC 指标形成确定性 fundamental signal，避免扩大调用成本。
- 新建 `src/fusion/dynamic_weights.py`，依次实现四种权重：
  - Equal Weight
  - Static Weight
  - Rolling Performance Weight
  - Regime-aware Performance Weight
- 权重只能使用过去窗口的命中率、收益贡献和信号稳定性；设置单 Agent 权重上下限，防止某一路径垄断。
- 所有 LLM 输出按输入哈希缓存，失败时返回明确状态，不能把“无新闻”当作“调用失败”。

验收门槛：

- 任一最终信号都能还原三个输入信号和对应权重。
- 权重和为 1，且没有使用当前测试期结果。
- Equal、Static、Performance、Regime-aware 四种方法能在同一 runner 中切换。
- 同一缓存输入不会重复调用模型。

Codex 任务：结构化 schema、权重算法、缓存、回测接口和测试。  
Claude 任务：审查 Agent 输出 schema、提示词和失败语义，抽查 30 至 50 条决策解释。  
交付物：动态权重模块、结构化 Agent 输出、四种权重基线。

### 第 5 周 Confidence Calibration

目标：将 LLM 自报 confidence 转换为可检验的样本外概率。

主要任务：

- 新建 `src/calibration/confidence.py`。
- 标签先固定为可复现定义，例如未来 5 个交易日经成本调整收益方向；标签阈值在测试前冻结。
- 只使用训练和校准窗口拟合 Platt scaling 与 isotonic regression。
- 通过校准窗口的 Brier Score 和 ECE 选择方法，测试窗口只评估一次。
- 样本不足时使用全局或按 Agent 校准，不强行按股票和 Regime 拆分。
- 输出 `raw_confidence`、`calibrated_probability`、`calibration_version`。
- 仓位输入改为校准后 edge，例如 `max(0, 2p - 1)`，不再直接使用 raw confidence。

验收门槛：

- 校准器没有读取测试期标签。
- 报告 Reliability Diagram、Brier Score、ECE 和样本数。
- 若校准后指标没有改善，系统自动回退为保守固定仓位，而不是强行宣称成功。
- 原始 confidence 与校准后概率可同时追溯。

Codex 任务：校准器、walk-forward 拟合、图表数据和防泄漏测试。  
Claude 任务：复核标签定义、概率解释和结论措辞，防止把相关性写成预测能力。  
交付物：校准模块、可靠性数据、Raw 与 Calibrated 对照结果。

### 第 6 周 简单确定性 Risk Optimizer

目标：让 LLM 提供方向与证据，让确定性算法决定 target weight。

两个月版本不引入复杂强化学习或难以解释的黑箱优化器。采用透明的风险预算流程：

1. 融合信号得到方向与 calibrated edge。
2. 使用过去窗口波动率进行 inverse-volatility scaling。
3. 应用 Regime 风险乘数。
4. 施加单标的上限、现金储备、组合总风险和单次换手上限。
5. 输出 target weight，而不是“本次买入可用现金的百分比”。

建议新建 `src/portfolio/risk_optimizer.py`，约束至少包括：

- `0 <= target_weight_i <= max_position_i`
- `sum(target_weight) <= 1 - cash_reserve`
- 单次调仓幅度不超过预设 turnover cap
- Bear Regime 降低总风险预算，Bull Regime 只能放宽到预设上限
- 所有参数来自实验配置，不由 LLM 临时修改

验收门槛：

- 权重始终满足上下限、现金和换手约束。
- BUY、SELL、HOLD 与 target weight 的语义一致。
- 相同输入产生相同权重。
- 风险模块关闭时仍能复现第 5 周结果。

Codex 任务：风险分配器、组合约束测试、Backtrader target-weight 执行语义。  
Claude 任务：审查风险规则是否可解释，检查报告是否把约束效果误写成预测能力。  
交付物：RiskOptimizer、target-weight 策略、约束测试和风险敏感性结果。

### 第 7 周 全量消融和稳健性实验

目标：回答三个研究问题，而不是挑选最好看的回测。

固定实验版本：

| 编号 | 版本 | 用途 |
|---|---|---|
| B0 | Buy and Hold SPY 等权 | 市场和资产基准 |
| B1 | Technical only | 确定性数值基线 |
| B2 | Single fusion agent | 单智能体基线 |
| B3 | Static Multi Agent | 静态多智能体基线 |
| B4 | B3 plus Regime | Regime 单独贡献 |
| B5 | B4 plus Dynamic Weights | 动态权重贡献 |
| B6 | B5 plus Calibration | 校准贡献 |
| B7 | B6 plus Risk Optimizer | 完整 PrimoAgent |

每个版本至少报告：累计收益、年化波动率、Sharpe、Sortino、最大回撤、Calmar、换手率、交易成本、胜率、覆盖率、失败率、Brier Score 和 ECE。概率指标只对产生概率预测的版本计算。

稳健性检查：

- Bull、Bear、高波动和低波动区间分别报告。
- 10、20、50 bps 成本敏感性。
- 按股票 leave-one-symbol-out 检查结果是否由单只股票驱动。
- 对月度或周度收益做配对 block bootstrap，给出区间而不是只给点估计。
- 同时报告负结果，不因结果不显著而更换最终测试集。

验收门槛：

- 所有版本由同一数据、折叠、成本和执行规则驱动。
- 每个研究结论都能对应至少一组直接消融。
- 最终测试集上的参数不再调整。
- 结果表可由一条命令重新生成。

Codex 任务：批量实验、并行执行、统计汇总和结果一致性检查。  
Claude 任务：盲审实验表，找出选择性汇报、比较不公平和过度结论。  
交付物：完整消融表、稳健性结果、失败案例列表。

### 第 8 周 审计轨迹和结题材料

目标：形成可答辩、可复现、可继续写论文的证据链。

主要任务：

- 新建最小版 `Decision Passport`，保存：决策编号、数据时间、证据 ID、各 Agent 信号、动态权重、Regime、校准概率、target weight、风险约束、模型与提示词版本、数据指纹和执行结果。
- 不做复杂 GUI；先输出 JSON、Parquet 和一份可读 Markdown 样例。
- 固化最终架构图、数据流程图、实验协议、消融表和典型案例。
- 编写失败案例：数据缺失、Agent 冲突、过度自信、Regime 切换和风险约束触发。
- 完成答辩演示脚本和论文式目录。

验收门槛：

- 随机抽取任一交易可以完整还原输入、决策和执行。
- 报告中的每张表和每张图都有对应配置与生成命令。
- 能在 8 至 10 分钟内回答“为什么这天没有交易”“动态权重贡献在哪里”“如何证明没有未来数据”。

Codex 任务：Decision Passport、自动报告、复现命令和文档链接检查。  
Claude 任务：模拟答辩委员，审查论文叙事、创新点和限制部分。  
交付物：审计样例、最终实验报告、答辩提纲和可复现说明。

## 六 Codex 与 Claude 的协作方式

### 职责边界

Codex 作为实现者：

- 阅读仓库、修改代码、运行测试、执行数据质量检查和批量实验。
- 维护实验配置、结果目录、数据指纹与可复现命令。
- 每个任务结束后提交变更摘要、验证证据和剩余风险。

Claude 作为第二审查者：

- 在编码前审查方法定义、实验协议、提示词和数据合同。
- 在编码后只读审查 diff、测试覆盖和结论是否超出证据。
- 负责对失败案例、论文表达和答辩问答做对抗式检查。

不要让两者同时修改同一批文件。每次交接使用一个简短任务包：目标、允许修改的文件、禁止改变的实验规则、验收命令和已有证据。

### 每周节奏

- 周一：用 Claude 审查本周方案，冻结接口和验收标准。
- 周二至周四：让 Codex 分小任务实现，每个任务必须带测试。
- 周五：Codex 跑完整门禁和小规模实验，Claude 做只读复核。
- 周末：只修复审查问题并冻结本周版本，不临时增加功能。

## 七 建议目录增量

```text
src/
├─ data/
│  ├─ contracts.py
│  └─ historical_store.py
├─ regime/
│  └─ detector.py
├─ fusion/
│  └─ dynamic_weights.py
├─ calibration/
│  └─ confidence.py
├─ portfolio/
│  └─ risk_optimizer.py
└─ audit/
   └─ decision_passport.py

scripts/experiments/
├─ run_walk_forward.py
├─ run_ablation.py
└─ build_final_report.py

configs/experiments/
├─ track_a_long_horizon.yaml
├─ track_b_multimodal.yaml
└─ ablation_matrix.yaml

tests/
├─ data/
├─ regime/
├─ fusion/
├─ calibration/
├─ portfolio/
└─ experiments/
```

## 八 四个阶段门

### Gate 1 第 1 周末 数据可信

PIT 与数据合同测试全部通过，历史运行不访问实时接口。

### Gate 2 第 2 周末 评测可信

Walk-forward、T+1 执行、成本和基线可复现。未通过时禁止开发动态权重。

### Gate 3 第 6 周末 机制闭环

Regime、动态权重、校准和风险分配均可独立开关，并有单元测试。

### Gate 4 第 8 周末 结论可信

消融、稳健性、审计轨迹和限制说明完整；所有结论能由固定实验重现。

## 九 范围控制

### 两个月内必须完成

- PIT HistoricalDataStore。
- Walk-forward runner 与统一实验 manifest。
- 独立 RegimeDetector。
- Equal、Static、Performance、Regime-aware 四种权重。
- Confidence calibration。
- 简单确定性 Risk Optimizer。
- B0 至 B7 消融和 Decision Passport。

### 有余力再做

- 20 至 30 股多模态扩展。
- 4 周 shadow trading。
- 更精细的 Regime 模型，例如 HMM。
- 行业中性和组合级协方差约束。

### 明确不做

- 新增 Bull Bear 等角色型 Agent。
- 为展示效果优先开发 GUI。
- 接入真实券商或真钱交易。
- 从零训练金融大模型。
- 在最终测试集上反复调参。
- 同时比较大量底层 LLM，把项目退化为模型排行榜。

## 十 风险与降级方案

| 风险 | 触发条件 | 降级方案 |
|---|---|---|
| 2023 新闻未补齐 | 第 2 周仍有股票缺口 | 多模态轨道统一使用 2024，绝不混用区间 |
| LLM 成本或速度过高 | 周频运行仍超预算 | 只保留 8 股、事件触发和缓存；先完成非 LLM 基线 |
| 校准样本不足 | 单股票或单 Regime 样本太少 | 使用按 Agent 全局校准，不做细分校准 |
| 动态权重不稳定 | 权重频繁跳变 | 增加上下限与平滑，只比较预先定义的方法 |
| Regime 结果噪声大 | 单日切换过多 | 使用最短持续期或滞后阈值，不换成黑箱模型 |
| 完整 B7 未按期完成 | 第 6 周仍未闭环 | 保留 B0 至 B5，校准与优化器作为限制和后续工作 |
| 结果不显著 | 消融差异小 | 如实报告机制未带来稳定改善，突出可信评测平台贡献 |

## 十一 第一周可直接交给 Codex 的任务

```text
在不改变现有 Agent 决策逻辑的前提下，实现 PIT HistoricalDataStore。

要求：
1. 只读取 output/data 与 output/cache 中的本地数据。
2. 新闻必须满足 available_at <= signal_generated_at。
3. SEC 基本面必须满足 filed <= feature_as_of。
4. 行情窗口末日不得晚于 feature_as_of。
5. 区分无数据、数据损坏和外部调用失败。
6. 为未来数据泄漏、时区、重复记录、周末日期和确定性快照编写测试。
7. 暂不修改 Portfolio Manager、Regime 和风险参数。

交付：代码、测试、迁移说明、验证命令和剩余风险。
```

## 十二 两个月结束时的最低成功标准

即使最终收益没有显著提升，只要满足以下条件，项目仍然是成功的：

- 历史决策不存在可检测的未来数据泄漏。
- 同一实验能够被一条命令和固定配置复现。
- 可以公平比较 Single、Static Multi-Agent 和 Dynamic Multi-Agent。
- Regime、Calibration 和 Risk Optimizer 的边际贡献通过消融呈现。
- 每一笔决策具有可追溯的证据、版本和执行时间。
- 报告明确区分事实、实验结果、负结果和限制。

这套计划的优先级是“先让评测可信，再让机制变复杂”。对于当前 PrimoAgent，这是两个月内最现实、也最有科研价值的路线。
