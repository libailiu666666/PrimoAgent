# Causal Credit Ledger v1 协议与验收

协议日期：2026-10-04；结果定义在首次物化前固定。

## 范围和数据入口

Gate 3B 已通过。账本只接收 `output/expert_states/track_{a,b}_signal_events.parquet` 中当前版本的 **独立、available=true 信号事件**；不接收旧 `output/experts/` 库，不把 carried-forward 状态每天重记为一个新预测。Technical 每日重新产生事件，Fundamental 每月调仓事件，News 每次新意见事件，频率不同且五日窗口可能重叠；不能把所有记录当作 IID 或比较未经频率处理的专家成绩。

Track A 主账本仅 Technical/Fundamental；Track B 保留三路，News 标为旧 NLP 日期级保守来源，仅用于受限机制验证。两轨独立 JSONL 文件与必填 Track 查询，禁止自动混轨。当前八股共同三路窗口仍为空，账本不补造覆盖。

所有输入均为本地既有缓存，冻结 Gate 3B 内容哈希必须先通过；没有网络采集、预测器训练、收益优化、权重更新或 AI Safety 数据输入。

## Schema

不可变 `CreditRecord` 与 JSONL 每行包含：

- 身份：`ledger_id`、`prediction_id`、`track`、`expert_id`、`symbol`、`prediction_kind=signal_event`。
- 预测及证据：`feature_as_of`、`signal_generated_at`、`signal`、`signal_version`、`source_signal_date`、`evidence_ids`、`regime_at_signal`、`regime_threshold_version`。
- 期限和执行：`horizon_trading_days`、`execution_at`、`outcome_end_at`。
- 结果来源：`entry_price`、`exit_price`、`entry_price_available_at`、`exit_price_available_at`、`outcome_available_at`、`price_snapshot_id`、`calendar_version`。
- 结果：`realized_return`、`directional_credit`、`direction_correct`。
- 协议：`outcome_version=next_open_to_hth_close_gross_v1`、`ledger_version=causal_credit_ledger_v1`。

权威 schema 是 `src/credit/ledger.py::LEDGER_COLUMNS`，manifest 同步记录。账本不用日度状态作预测输入，所以无伪造的 state_version；上游状态版本通过 Gate 3B manifest 的 hash 关联。每条记录原始信号版本独立保存，不能当作置信概率或状态版本。

prediction_id 由 Track/专家/标的/特征时点/信号生成时点/信号版本/预测种类确定；ledger_id 再加入 horizon 与结果协议。行情版本不影响预测身份，同一预测同一期限的价格或版本改变触发冲突，不能绕过不可改写限制。同内容重复写入幂等；整批发现未成熟/冲突则写入前拒绝，单写入者语义。若更换行情/日历版本或继续扩展快照，使用新版本目录，不覆盖冻结账本；本版不实现并发写入事务和在线调度。

## 固定五日结果与成熟定义

对 T 收盘独立意见，使用显式真实交易日期列表定位：在 T 后首个交易日开盘形成模拟执行，在 **第 h 个持有交易日收盘**结束，入口算第一日；v1 固定 h=5，即 T+1 开盘至 T+5 收盘。遇周末/节假日按列表计数，不用自然日或 BDay 推算。缺尾部完整期限、缺入场/退出价格或价格非有限/非正时不入账，不缩短期限、不移至下一笔报价、不填值；跳过原因与数量入 manifest funnel。

`realized_return = exit_close / entry_open - 1`，使用 Gate 2 同一 Tiingo 复权 open/close。`directional_credit = signal * realized_return` 是方向诊断，**不是组合净收益或真实因果贡献**：未扣成本、没有组合持仓、Fundamental 0 表示空仓而非预测下跌、Technical/News −1 也不意味着已经允许卖空。

available=true 且 signal=0 的事件保留收益上下文，credit=0、direction_correct=null，不算方向命中或失误；非零信号在真实收益非零时方向乘积正为 true、负为 false；真实收益为零也为 null。available=false 完全不入账。

成熟时刻：

`outcome_available_at = max(outcome_end_at, entry_price_available_at, exit_price_available_at)`

只有 `outcome_available_at <= current feature_as_of` 才能生成或写入成熟结果；仅窗口已结束但所需行情迟到仍不成熟。所有决策/结果时间为带时区 UTC，拒绝 naive/NaT，并校验：

`feature_as_of <= signal_generated_at < execution_at < outcome_end_at <= outcome_available_at`

本地 bar 没有历史供应商版本的入库时间。本次物化显式采用 Gate 1/2 日 bar 在常规收盘可见的历史观测合同，entry 的整根日 bar 也等到当日收盘可见；这通常比单独开盘价可见更保守。**不把当前 retrieved_at 回填为当年的真实历史入库时间，也不声称排除了未来公司行动引起的历史复权修订。** 函数接口要求调用者提供 available_at，延迟行情测试会把成熟时间延后。实际生产有更晚发布/确认时刻时必须使用更晚者。提前收盘日按现有冻结 16:00 合同推迟可得，不改 Gate。

## 读取边界和跨分区

唯一公开历史接口 `CausalCreditLedger.history(feature_as_of=..., track=...)` 必填当前 cutoff，每次先裁剪 `outcome_available_at <= cutoff`，再按专家、股票、信号版本、期限与预测时间筛选。不提供不带 cutoff 的公开 load/聚合函数；现在的全部账本回放到过去，未来结果仍不会返回。

训练/校准分区用 `prediction_start <= feature_as_of < prediction_end`，并传 `outcome_before=下一分区起点`，要求结果**严格早于**该边界，清除跨分区成熟结果。在线历史更新可允许恰好 cutoff 时成熟；分区 purge 使用严格小于，两个规则明确区分。账本自身不拟合模型，不自动构建折，也不根据测试结果改变期限或筛选标准。

后续专家历史表现、权重或校准调用只能使用该历史接口返回的数据，并明确所需版本、Track、期限与分区。当前未实现这些消费者，不能宣称已经证明未来所有算法无泄漏。

## 测试与物化产物

测试覆盖：成熟前一纳秒/恰好成熟、入场和退出报价延迟、历史查询在后续新增结果后不变、未来价格改变不影响过去结果、跨折 purge、未来/naive/NaT 时点拒绝、周末/节假日/DST、缺失价格和尾部期限、不完整批次拒绝、幂等及冲突、伪造成熟时间 fail-closed、状态禁止重复建账、不可用与中性区分、Track/期限/版本筛选。

`output/credit_ledger/v1/` 保存两轨成熟 JSONL、每轨 12 行来源/时间链抽查 CSV、manifest。manifest 固定 schema、价格/信号快照 hash、冻结 Gate 3B manifest hash、当前 cutoff、跳过漏斗及三个真实历史截止回放。验收统计和全套测试结果另见同目录 `acceptance.json`。

本轮到 Ledger 验收为止，不进入 Dynamic Weight；AI Safety Stage 2 结论继续冻结。
