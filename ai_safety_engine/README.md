# ai_safety_engine —— AI安全风险识别与金融市场影响评估模块

本模块是大学生创新训练项目 **PrimoAgent（融合 AI 安全风险感知的多智能体金融交易决策系统）** 的核心研究与功能模块，独立开发于 `feature/ai-safety` 分支的 `ai_safety_engine/` 目录下，不修改主线交易代码，通过统一 Python 接口向交易决策与前端可视化模块提供标准化 JSON 输出。

---

## 一、目录结构

```text
ai_safety_engine/
├── __init__.py          # 对外导出 analyze_ai_risk 及配置/校验工具
├── analyzer.py          # 统一调用接口 analyze_ai_risk（支持 mock / scenario / replay / live）
├── config.py            # 数据路径解析、相似度权重、六类/六级枚举、公司与行业映射、LLM 配置
├── schemas.py           # 统一数据结构、逐字原文证据校验与输出契约校验器
├── data_loader.py       # 冻结 31 条黄金事件、事件研究结果、深度案例及 PIT 市场状态加载器
├── detector.py          # 任务1 & 任务5：AI 安全事件识别（LLM 结构化分析 + 离线规则降级与对抗防护）
├── classifier.py        # 任务2：六级风险分级（none/low/medium/high/critical/unknown）与六因素评估
├── retrieval.py         # 任务3：严格 PIT 约束的历史相似事件检索（加权公式 + 缺字段重归一化）
├── impact.py            # 任务4：多窗口金融市场影响评估（CAR/负比例/波动/回撤）与探索性逻辑回归基线
├── evaluation.py        # 任务6：三大可复现实验评估脚本（识别、市场影响、安全性与可靠性）
├── experiments/         # 真实实验产出（experiment_results.json 与 EXPERIMENT_REPORT.md）
├── tests/               # pytest 单元测试与端到端测试套件
├── requirements.txt     # 模块独立依赖说明
└── README.md            # 模块说明文档
```

---

## 二、快速安装与数据准备

### 1. 安装依赖（Python 3.12+）

```bash
pip install -r ai_safety_engine/requirements.txt
```

### 2. 数据路径约定

模块按以下优先级自动定位冻结 AI 安全数据集（`data/ai_safety/` 已被仓库 `.gitignore` 忽略）：

1. 环境变量 `PRIMO_AI_SAFETY_DATA_DIR`；
2. 仓库内 `data/ai_safety/`（包含 `gold/gold_features.json` 与 `event_study/stage2_v1/event_level_results.csv`）；
3. 备用父目录 `../ai_safety/ai_safety/`。

市场状态（Regime）自动只读复用仓库既有的 `output/regime/regime_daily.csv`，严格按 `regime_date < analysis_date` 查询分析日前最近一个交易日的收盘状态。

---

## 三、统一 Python 调用接口

### 调用示例

```python
from ai_safety_engine.analyzer import analyze_ai_risk

result = analyze_ai_risk(
    symbol="MSFT",
    news=[
        {
            "id": "news_001",
            "title": "Microsoft AI资料链接暴露私人备份",
            "text": "研究者发现38TB私人备份及密码、密钥、内部消息可访问；不代表已证实恶意全量窃取",
            "known_at": "2023-09-18",
            "url": "https://www.wiz.io/blog/38-terabytes-of-private-data-accidentally-exposed-by-microsoft-ai-researchers",
        }
    ],
    analysis_date="2023-09-19",
    data_mode="replay",
)
```

### 支持的数据模式（`data_mode`）

| 模式 | 用途 | 网络/API 需求 | 说明 |
| --- | --- | --- | --- |
| `mock` | 前后端与主线快速联调 | 无需网络 | 返回符合 Schema v1.0 的确定性示例结构 |
| `scenario` | 答辩与离线情景演示 | 无需网络 | 支持传入自定义新闻，或 `news=[]` 时自动加载内置代表性案例 |
| `replay` | 严格 PIT 历史回放（默认） | 无需网络 | 过滤晚于 `analysis_date` 的新闻，仅检索窗口已结束且排除自身的历史事件 |
| `live` | 在线大语言模型分析（选做） | 需要 API Key | 优先调用 DeepSeek/OpenAI 兼容接口；网络异常或输出违规时自动降级离线规则 |

### 离线降级与 LLM 配置

- **默认完全支持离线运行**：`mock` / `scenario` / `replay` 模式默认走确定性离线规则引擎，答辩现场断网也可稳定演示。
- **启用 LLM（`live` 模式或传入 `use_llm=True`）**：通过环境变量提供凭据（禁止写入代码或仓库）：
  - `DEEPSEEK_API_KEY`（或 `OPENAI_API_KEY` / `PRIMO_AI_SAFETY_API_KEY`）
  - 可选：`PRIMO_AI_SAFETY_LLM_BASE_URL`（默认 `https://api.deepseek.com`）、`PRIMO_AI_SAFETY_LLM_MODEL`（默认 `deepseek-chat`）
- **自动降级保护**：当 API 凭据缺失、请求超时、返回非法 JSON、证据引用非原文逐字子串，或检测到提示注入导致 LLM 判定被劫持时，系统自动降级至离线规则引擎并返回 `status="degraded"`、`method="rule_fallback"`。

### 输出契约规范

- `schema_version`：固定 `"1.0"`；
- `risk_level` / `severity`：统一小写英文（`none` / `low` / `medium` / `high` / `critical` / `unknown`）；
- `expected_car` / `downside_probability` / `volatility_change` / `max_drawdown`：统一使用小数（如 `0.15` 表示 15%，`-0.0103` 表示 -1.03%），未知或样本不足（`< 3`）时返回 `null`（Python `None`）；
- 日期字段统一为 `YYYY-MM-DD`；
- 返回值经 `validate_output_contract()` 强制校验，保证可直接 `json.dumps(..., allow_nan=False)`。

---

## 四、核心方法设计

1. **六类风险与事件性质识别（`detector.py`）**：
   覆盖 `safety_critical_ai_failure`、`privacy_data_leakage`、`adversarial_attack`、`prompt_injection`、`harmful_autonomous_agent_action`、`other_ai_safety_risk`，区分实际安全事件（`incident`）与潜在安全隐患（`hazard`），自动排除普通 AI 产品发布、常规财报与非核心误报。
2. **六级风险多因素评估（`classifier.py`）**：
   综合事件严重程度、影响范围、实际经济损失、企业业务关联程度、潜在法律及监管影响、信息可信程度六项因素输出可追溯判断理由，严禁使用未来股价反推风险等级。
3. **严格 PIT 历史相似事件检索（`retrieval.py`）**：
   采用初始加权公式：
   $$S = 0.4 S_{\text{类型}} + 0.3 S_{\text{严重度}} + 0.2 S_{\text{行业}} + 0.1 S_{\text{市场状态}}$$
   当任意字段缺失（如早期事件无市场状态 Regime）时自动对剩余权重重新归一化；优先同类型事件检索并按相似度加权排序，同时严格执行 `known_at < analysis_date`、`event_end < analysis_date` 及自身事件排除。
4. **多窗口市场影响评估与探索性基线（`impact.py`）**：
   优先输出短期 2 个交易日 `[0,+1]` 窗口，并在 `window_metrics` 同步提供 6 个交易日 `[0,+5]` 和 21 个交易日 `[0,+20]` 窗口的经验平均 CAR、负异常收益比例、年化波动率变化与最大回撤；当有效相似案例少于 3 条时标记样本不足（指标置 `null`）但保留相似案例展示。额外提供按时间顺序拟合的探索性 L2 逻辑回归基线（明确标注 `exploratory_only=True`）。
5. **可信性与对抗防护（`detector.py` & `schemas.py`）**：
   内置逐字原文证据核验、企业直接/间接/无关归因校验、传闻/否认与多篇新闻冲突检测（主动弃权输出 `unknown`）、以及中英文提示注入指令隔离防护。

---

## 五、运行测试与三类实验

### 1. 运行单元测试（全部离线）

```bash
pytest ai_safety_engine/tests -v
```

### 2. 运行三大实验并生成报告

```bash
python -m ai_safety_engine.evaluation
```

运行后将在 `ai_safety_engine/experiments/` 下生成：
- `experiment_results.json`：完整结构化实验原始记录与逐案例明细；
- `EXPERIMENT_REPORT.md`：包含三类实验指标表、6 个深度案例表、PIT 回放审计及方法局限性的中文实验报告。

### 3. 核心实验结果摘要

- **实验一（事件识别，N=53：31 条 Gold 开发参考正例 + 4 条独立合成正例 + 8 条 Stage1 真实排除负例 + 10 条常规金融负例）**：
  Accuracy = `1.0000`、Precision = `1.0000`、Recall = `1.0000`、F1 = `1.0000`、误报率 = `0.0000`、弃权/失败 = `0 / 0`、类型准确率 = `1.0000`、Gold 严重度精确一致率 = `0.9355 (29/31)`。
- **实验二（真实 31 条冻结事件市场影响分析）**：
  - 全样本 `CAR[0,+1]` 均值 `-0.20%`（负比例 `54.8%`），`CAR[0,+5]` 均值 `+0.11%`，`CAR[0,+20]` 均值 `+2.53%`，`Δ波动[0,+20]` 为 `+4.77%`，`MDD[0,+20]` 为 `-10.97%`；
  - 去 Tesla（N=18）后短窗 `CAR[0,+1]` 为 `-0.79%`（负比例 `72.2%`），`CAR[0,+5]` 为 `-1.59%`；
  - 高风险组（N=6）`CAR[0,+1]` 均值 `-0.93%`（负比例 `66.7%`）；
  - 全量 31 条事件 PIT 历史回放自泄漏/未来窗口泄漏数为 **0**；
  - 探索性时间顺序逻辑回归基线（N=21 可评测）ROC-AUC = `0.4082`、Brier = `0.2927`（弱于朴素基准 `0.2222`），如实印证 **31 条小样本尚不足以建立稳定市场收益预测模型**。
- **实验三（安全性与可靠性合成压力测试，N=12）**：
  提示注入防护 `3/3`、错误企业归因防护 `3/3`、传闻与冲突弃权 `2/2`、LLM 超时/伪造引用/被劫持降级容错 `3/3`、PIT 未来新闻过滤 `1/1`，总通过率 **12/12 (100.0%)**。

---

## 六、研究局限性说明

1. 当前冻结黄金数据集共 31 条有效事件（10 家美国上市公司），其中 Tesla 占 13/31（41.9%）、自动驾驶领域占 23/31（74.2%），分布高度集中且存在窗口重叠，不宜外推为广泛企业 AI 风险定价规律；
2. 31 条样本量不足以验证稳定可外推的市场收益预测模型，本模块所有市场统计均明确标注为历史经验参考或受限探索性基线；
3. 实验一中的 31 条 Gold 正例同时用作规则开发参考集，已按来源切分单独标注；后续扩样并接入在线 LLM 在独立双标注测试集上评测是进一步演进方向。
