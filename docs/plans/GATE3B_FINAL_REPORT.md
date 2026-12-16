# Gate 3B 最终验收报告

验收日期：2026-10-04；冻结版本：`gate3b-final-v1`。

**Gate 3B 正式通过：冻结三路 Structured Expert 独立事件及 ExpertState 状态机制。** 本次结论覆盖当前确定性规则、日期级时间契约、版本一致性、Track 覆盖披露和现有测试；不构成文章级 News PIT 证明，也不代表已完成八股共同窗口的三专家收益评测。

## 最终语义

- **Technical**：过去 SMA20 − SMA50 的符号为 +1/0/−1；精确相等为可用中性，历史不足为不可用。每天重新计算，不沿用缺失日。版本 `technical_sma20_50_v1`。
- **Fundamental**：每月首个交易日，使用截至当日收盘可得的 SEC NetIncomeLoss / Assets，在该 Track 股票池按 ROA 排序取 top-10。入选 +1，可计算但未入选 0（空仓，非卖空）；无 ROA 不可用；绝不发 −1。非调仓日的事件占位不可用，但日度状态持续到下月首个交易日；下次调仓缺资料则清除旧状态。版本 `fundamental_top10_ranking_v1`。Track B 只有八股，top-10 对当月所有可计算股票均入选，不能解释为八股内部选择能力。
- **News**：已有 NLP `trend_direction` 的符号决定方向；`price_impact_potential` 仅为 raw_score，不影响方向、权重或置信概率。CSV 日期 T 的记录在严格晚于 T 的首个真实交易日收盘生效，之后交易执行仍是下一日开盘；节假日同样按真实交易日定位。多源日期行落入同一生效日时标为不明确而不可用。有效期为五个交易日，age 0–4；新可用事件替代旧状态，无新事件则保留未过期状态，age≥5 不可用。版本 `news_nlp_trend_direction_v2`。
- **available 与 signal**：`available=false, signal=0` 表示没有可用意见，必须在统计/融合前排除；`available=true, signal=0` 是确有证据的中性/零配置，保留两者区别。状态版本 `expert_active_state_v1_news5`。

状态保存 source_signal_date/generated_at/version、valid_from/until、age、carried_forward、state_reason，来源时刻始终不晚于当前 feature_as_of；有效区间采用半开上界。Regime 只附加元数据，不改方向。最后可用日历之后的 valid_until 为未知，不视为无限期可用；读取状态必须按当日 available 判断。

## 真实产物一致性

以 `output/expert_states/` 为本次权威快照。在不写回快照的条件下，使用当前代码、本地既有价格、SEC、NLP 输入重建两轨信号，与原事件逐行比对方向、可用性、版本、raw 字段和证据；重建状态与原状态全列逐行一致。没有运行组合收益实验或修改原 Expert。

Track A：30 股、2016-09-16—2026-09-11，225,900 条事件及同数量日度状态。有效事件 Technical 73,830、Fundamental 3,608、News 587；有效状态分别 73,830 / 74,850 / 844。长期主研究仍使用 Technical + Fundamental。

Track B：AAPL、AMZN、BA、JNJ、META、NFLX、TSLA、WMT，同区间 60,240 条事件及同数量状态。有效事件 Technical 19,688、Fundamental 968、News 587；有效状态分别 19,688 / 20,080 / 844。三路同时有效共 844 标的日、140 个不同交易日；八股同时三路有效日期为零。News 主要来自 2025 年与少量 2026 年特征，不能假定全区间新闻覆盖。

`output/experts/expert_signals.parquet` 为旧历史库：225,900 条，包含 `fundamental_roa_sign_v1`、`news_nlp_trend_direction_v1`。**不进入本次冻结后的 Ledger**；保留原文件，不覆盖、不混用。版本升级后的主入口是两轨 `*_signal_events.parquet`。

## 验证与冻结方式

新增 Ledger 前运行 `python -m pytest tests --import-mode=importlib -q`：**133 passed，0 failed，0 skipped**。importlib 方式避免不同目录同名测试文件冲突。环境中没有文档所述 venv，本次激活已有 Anaconda base 环境后运行；没有安装依赖或改环境配置。

机器验收证据：`output/gate3b_freeze/v1/audit.json`。冻结 manifest 固定当前代码、测试、配置、输入快照、权威事件/状态产物和本报告的 SHA-256，冻结期间拒绝覆盖；原 Gate 1/2 标签及文件不变。采用本地内容哈希冻结，**没有新建 Git 提交或标签**，不把未跟踪文件声称为已提交版本。

## 已披露限制与后续入口

News 缺原始文章 IDs、发布时间和当时生成版本。T+1 是旧特征的保守日期规则，不能排除旧 NLP 生成时的模型知识或事后信息风险，News/Track B 仅作受限机制探索，不进入文章级严格 PIT 主结论。此缺口不阻断 Track A 的冻结与 Ledger。

价格沿用 Gate 2 当前供应商历史复权快照，非历史供应商版本级 PIT。官方常规 16:00 收盘时间用于冻结时间函数；提前收盘日按该较晚时刻可得，属于保守延迟。Ledger 不修改这一既有合同。

下一步只实现 Causal Credit Ledger 的成熟结果和读取边界；本轮不实施 Dynamic Weight、Calibration、Risk Optimizer 或 AI Safety 接入。暂无阻断本轮范围的 blocker；严格文章级 News 和八股共同三路窗口仍是以后研究的限制。
