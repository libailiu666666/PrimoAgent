# 本项目新增贡献

本文件梳理相对「通用 LLM/回测库」之外，本项目自身新增的、可复现的工程与研究方法学贡献。

## 一、可信时间约束评测骨架（核心方法学）

- **PIT（Point-in-Time）历史数据访问层** `src/data/`（`HistoricalDataStore`，`gate1-pit-passed` 冻结）：只暴露截至决策时点可见的数据。
- **Walk-forward 五折基准**（`gate2-benchmark-passed`）：避免随机切分的未来泄漏。
- **因果不变量校验**：`feature_as_of ≤ signal_generated_at < execution_at`，逐笔落盘。

## 二、决策可追溯与审计

- **Decision Passport v1** `src/research/passport.py`：不可变 decision_body + 事后 execution，passport_id 确定性唯一（sha256），input_evidence_hash 保证输入证据可追溯，NA 字段记 null 不伪造。
- **决策回放与审计** `src/research/replay.py`：从冻结输入重跑冻结引擎，逐字段核对冻结决策日志（P5B 核对完整权重向量、P3 核对融合元数据），PIT/无杠杆/现金安全校验。
- **Causal Credit Ledger** `src/credit/`：逐标的因果归因。

## 三、多专家协作与风险管理

- **结构化专家信号** `src/experts/`（Technical / Fundamental）。
- **动态权重融合** `src/fusion/`（W0/W1/W2/W3）。
- **风险优化** `src/risk_optimizer/`（R0/R1/R2/R3/Fixed），含波动率目标、换手控制、RegimeDetector（Bull/Neutral/Bear 三档）。

## 四、LLM 新闻理解实验框架（P7B）

- **四臂审计链** N0/N1/N2/N3 + Codex 五字段契约。
- **字段级弃权 + 原文引用 + 确定性证据定位** `src/news_agents_v2/`。
- **统一修订接口 + 调用增量日志**（`FormalJournal` 增量持久化、`CallRecord` 类型化往返、`FormalBudgetGuard` 累计预算守卫）。
- **故障恢复机制**：首次运行崩溃 → 最小 N0 修复 + 增量持久化 + 免费门禁 → 重跑成功（见 `reports/PRIMOAGENT_P7B_6D_FAILURE_RECOVERY_REPORT.md`）。

## 五、统一离线入口与演示

- `scripts/experiments/run_research_entry.py`：六层统一离线入口，历史模式强制断网。
- `finsentinel.py` + `demo/`：五功能域统一展示入口 + 离线演示数据包（本交付包新增）。

## 六、测试

- 13 个测试包、66 个测试文件；主仓库全量 486 项通过（P7B.6D 口径）。
- 覆盖契约映射、Passport 结构/NA 字段、回放可复现、故障注入持久化、免费门禁等。

## 七、未做（明确边界）

- 未新增研究算法、未重新训练、未调参诱导通过。
- 未实现 News/LLM 融合接入确定性主线、未实现 Confidence Calibration、未进入时间外盲测。
- 未把「工程接口可运行」等同于「研究假设成立」。
