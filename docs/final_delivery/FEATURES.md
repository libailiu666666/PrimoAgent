# 功能清单（不虚构）

## 一、实际可运行功能

| 功能 | 入口命令 | 可演示 | 说明 |
|---|---|---|---|
| 确定性统一研究入口 | `python -m scripts.experiments.run_research_entry [--bases … --modes … --folds … --cost-grid …]` | 可（需完整冻结输入） | 只运行 15 条已验证组合，历史模式强制断网，签发 Decision Passport |
| 统一展示入口 | `python finsentinel.py <demo|results|news|passport|research|verify>` | 可（离线） | 五功能域 A-E |
| 离线演示 | `python finsentinel.py demo` | 可（离线） | 读冻结样例，生成静态展示页 |
| 回测引擎 | `python backtest.py`（或 `run_backtest_quick.py`） | 可 | Backtrader + 多基准对比 |
| 旧 5-agent 分析流水线 | `python main.py` | 部分 | 依赖 Tiingo/Finnhub/DeepSeek API 与实时网络，非研究主线 |
| LLM 新闻四臂实验 | `python scripts/experiments/run_p7b5b_formal.py` | 需密钥+付费+授权 | 严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48 |
| 数据质量校验 | `python scripts/quality/verify_data.py` 等 | 可 | 只读本地数据 |

## 二、五个功能域详述

### A · 金融数据与市场分析
PIT 历史数据访问层（`HistoricalDataStore`，`gate1-pit-passed` 冻结）+ 结构化专家信号（Technical / Fundamental）+ 动态权重融合（W0 等权 / W1 静态 / W2 滚动 / W3 状态感知）。历史模式强制断网。

### B · 多专家协作与风险管理
Technical/Fundamental 双专家协作，经融合层与风险优化（R0 原始 / R1 波动率目标 / R2 换手控制 / R3 联合 / Fixed 固定暴露）产出最终组合；RegimeDetector 提供 Bull/Neutral/Bear 三档。

### C · 金融新闻风险感知（聚合历史成绩展示）
P7B 四臂新闻理解实验（N0 规则基线 / N1 单轮分析 / N2 自审 / N3 独立审计），Codex 五字段契约（文章主体/事件类型/风险类别/目标关系/影响方向），支持字段级弃权、原文引用与确定性定位。**聚合历史成绩展示，非实时推理、非逐篇回放；独立轨道，未并入组合决策。**

### D · 决策与证据审计 / Decision Passport
每份 Passport = 不可变 decision_body + 事后 execution，逐笔 fill + 约束校验 + 回放审计（PIT 因果不变量、无杠杆、现金安全）。完整冻结集 3510 份（15 策略 × 5 fold @10bps）。

### E · 研究成果
冻结正负结果同等报告：确定性主线描述性结果 + 已核验负向结果（动态权重无增量、专家无 alpha）+ LLM 严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48（未确证审计增量）+ 方法学限制。

## 三、明确不虚构的功能

- **不做**「独立新闻轨道实时融合进组合决策」——新闻轨道是独立实验，未并入主线。
- **不做**实时模型推理展示——新闻展示为聚合历史成绩展示（非逐篇回放）。
- **不做**未来收益预测/承诺——所有结果为历史区间描述性结论。
- **不宣称**「独立审计角色已证明优于自审」——McNemar p=0.5，未确证。
- **不宣称**「$0.56783 为真实账单」——该数值为保守预算占用，非供应商实际账单。
