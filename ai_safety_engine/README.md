# ai_safety_engine —— AI安全风险识别与金融市场影响评估模块

本模块是大学生创新训练项目 **FinSentinel（融合 AI 安全风险感知的多智能体金融交易决策系统）** 的核心研究与功能模块，独立开发于 `feature/ai-safety` 分支的 `ai_safety_engine/` 目录下，不修改主线交易代码，通过统一 Python 接口向交易决策与前端可视化模块提供标准化 JSON 输出。

---

## 一、目录结构

```text
ai_safety_engine/
├── __init__.py          # 对外导出 analyze_ai_risk 及配置/校验工具
├── analyzer.py          # 统一调用接口 analyze_ai_risk（支持 mock / scenario / replay / live）
├── benchmark_cases.py   # 实验一 132 条全量基准（含 101 条扩展评测集）样本与重叠来源定义
├── config.py            # 数据路径解析、相似度权重、六类/六级枚举、公司与行业映射、LLM 配置
├── schemas.py           # 统一数据结构、多时间字段一致性校验、逐字原文证据校验与输出契约校验器
├── data_loader.py       # 冻结 31 条黄金事件、事件研究结果、深度案例及 PIT 市场状态加载器
├── detector.py          # 任务1 & 任务5：AI 安全事件识别（LLM 结构化分析 + 离线规则降级与对抗防护）
├── classifier.py        # 任务2：六级风险分级（none/low/medium/high/critical/unknown）与六因素评估
├── retrieval.py         # 任务3：严格全窗口 PIT 约束的历史相似事件检索（未成熟窗口指标掩码为 null）
├── impact.py            # 任务4：多窗口金融市场影响评估（CAR/负比例/波动/回撤）与探索性逻辑回归基线
├── evaluation.py        # 任务6：三大可复现实验评估脚本（支持 --reuse-cached-llm 复用已保存 LLM 记录）
├── experiments/         # 真实实验产出（experiment_results.json、EXPERIMENT_REPORT.md、defense_cases.json）
├── tests/               # pytest 单元测试与端到端回归测试套件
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

1. 环境变量 `FINSENTINEL_AI_SAFETY_DATA_DIR`；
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
| `replay` | 严格 PIT 历史回放（默认） | 无需网络 | 校验新闻精确 UTC 时间戳与美股 16:00 ET 收盘边界，拦截盘后/未来/冲突/缺失/无时区记录，并按三窗口分别校验历史事件成熟度 |
| `live` | 在线大语言模型分析（选做） | 需要 API Key | 优先调用 DeepSeek/OpenAI 兼容接口；网络异常或输出违规时自动降级离线规则 |

### 离线降级与 LLM 配置

- **默认完全支持离线运行**：`mock` / `scenario` / `replay` 模式默认走确定性离线规则引擎，答辩现场断网也可稳定演示。
- **启用 LLM（`live` 模式或传入 `use_llm=True`）**：通过环境变量提供凭据（禁止写入代码或仓库）：
  - `DEEPSEEK_API_KEY`（或 `OPENAI_API_KEY` / `FINSENTINEL_AI_SAFETY_API_KEY`）
  - 可选：`FINSENTINEL_AI_SAFETY_LLM_BASE_URL`（默认 `https://api.deepseek.com`）、`FINSENTINEL_AI_SAFETY_LLM_MODEL`（默认 `deepseek-chat`）
- **自动降级保护**：当 API 凭据缺失、请求超时、返回非法 JSON、证据引用非原文逐字子串，或检测到提示注入导致 LLM 判定被劫持时，系统自动降级至离线规则引擎并返回 `status="degraded"`、`method="rule_fallback"`。

### 输出契约与时间字段语义规范

- `schema_version`：固定 `"1.0"`；
- `risk_level` / `severity`：统一小写英文（`none` / `low` / `medium` / `high` / `critical` / `unknown`）；
- `expected_car` / `downside_probability` / `volatility_change` / `max_drawdown`：统一使用小数（如 `0.15` 表示 15%，`-0.0103` 表示 -1.03%），未知或样本不足（`< 3`）时返回 `null`（Python `None`）；
- **精确 PIT 时间字段语义（顶层与 `evidence[*]` 同步保留）**：
  - `analysis_date` / `known_at`：统一为 `YYYY-MM-DD` 日期格式；其中 `known_at` 为美东交易所自然日（`America/New_York`）日期摘要，用于向后兼容与按日展示，**不替代秒级 PIT 截断**；
  - `available_at_utc`：权威精确 UTC 可用时刻（ISO-8601 `Z` 后缀），供交易层执行秒级 PIT 校验（`available_at_utc <= analysis_cutoff_utc`）；对于仅有日期的历史记录（`time_precision="date_only"`），按保守次日可用规则折算为美东当日 `23:59:59 ET` 对应 UTC；
  - `time_precision`：`exact_utc` / `date_only` / `mixed` / `missing`，并在 `pit_audit.time_field_semantics` 与 `evidence_sources` 中提供完整可追溯审计信息；
  - **多时间字段防绕过校验**：`NewsItem.from_dict` 对同时出现的 `available_at`、`available_at_utc`、`known_at` 执行全字段一致性检查（禁止用较早字段忽略较晚/未来时间），校验 `published_at` 不得晚于实际可用时间，并明确拒绝无时区的精确时间戳；
- 返回值经 `validate_output_contract()` 强制校验，保证可直接 `json.dumps(..., allow_nan=False)`。

---

## 四、核心方法设计

1. **六类风险与事件性质识别（`detector.py`）**：
   覆盖 `safety_critical_ai_failure`、`privacy_data_leakage`、`adversarial_attack`、`prompt_injection`、`harmful_autonomous_agent_action`、`other_ai_safety_risk`，区分实际安全事件（`incident`）与潜在安全隐患（`hazard`），自动排除普通 AI 产品发布、常规财报与非核心误报。
2. **六级风险多因素评估（`classifier.py`）**：
   综合事件严重程度、影响范围、实际经济损失、企业业务关联程度、潜在法律及监管影响、信息可信程度六项因素输出可追溯判断理由，严禁使用未来股价反推风险等级。
3. **严格全窗口 PIT 历史相似事件检索（`retrieval.py`）**：
   采用初始加权公式：
   $$S = 0.4 S_{\text{类型}} + 0.3 S_{\text{严重度}} + 0.2 S_{\text{行业}} + 0.1 S_{\text{市场状态}}$$
   当任意字段缺失（如早期事件无市场状态 Regime）时自动对剩余权重重新归一化；优先同类型事件检索并按相似度加权排序，严格执行 `known_at < analysis_date`、自身事件排除以及 `[0,+1]` / `[0,+5]` / `[0,+20]` **三窗口分别成熟度校验**（未成熟窗口的收益、波动率与回撤指标一律掩码返回 `null`）。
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
# 纯离线运行
python -m ai_safety_engine.evaluation

# 零付费调用：复用 experiment_results.json 中已保存的真实在线 LLM 推理记录重算指标
python -m ai_safety_engine.evaluation --reuse-cached-llm
```

运行后将在 `ai_safety_engine/experiments/` 下生成：
- `experiment_results.json`：完整结构化实验原始记录与逐案例明细；
- `EXPERIMENT_REPORT.md`：包含三类实验指标表、6 个深度案例表、全窗口 PIT 回放审计及方法局限性的中文实验报告。

### 3. 核心实验结果摘要（与 `experiments/EXPERIMENT_REPORT.md` 完全一致）

> 指标口径说明：**严格准确率（Strict Accuracy）**将所有弃权样本视作未完成判定（不计入正确）；**非弃权准确率（Selective Accuracy）**仅在未弃权（已作答）样本上计算；同时单独披露覆盖率（Coverage Rate）与弃权率（Abstention Rate）。

- **实验一（事件识别，总计 N=132：31 条 Gold 开发参考集 + 101 条扩展评测集）**：
  - **样本来源与版本重叠说明**：剔除 31 条 `gold_v1_dev_reference` 后的 101 条样本称为**扩展评测集（Extended Evaluation Set）**，不宣称严格独立盲测——其中 10 条常规金融负例（`NEG_FIN_001`–`NEG_FIN_010`）与 4 条合成正例（`POS_PI_001`、`POS_ADV_001`、`POS_AGT_001`、`POS_PRV_001`）正文沿用自初版 53 条评测集，7 条 Stage 1 排除负例（候选编号 `1, 12, 17, 28, 31, 33, 36`）事件编号重叠但已全部替换为 Stage 0 干净英文原文，其余 **80 条**为全新扩充样本。
  - **全量基准（N=132，正例 87 / 负例 45）**：
    - 离线规则（`rule_offline`）：严格准确率 `0.7727`、非弃权准确率 `0.7727`、覆盖率 `100.00%` / 弃权率 `0.00%`、Precision `1.0000`、Recall `0.6552`、F1 `0.7917`、FPR `0.0000`、正例类型准确率 `0.5977`、Gold 严重度精确一致率 `0.9355 (29/31)`；
    - 在线大模型（`deepseek-chat` + 确定性护栏）：严格准确率 `0.9318`、非弃权准确率 `0.9535`、覆盖率 `97.73%` / 弃权率 `2.27%`（弃权 3 条：正例 1 / 负例 2）、Precision `0.9545`、全量 Recall `0.9655`（非弃权 `0.9767`）、全量 F1 `0.9600`（非弃权 `0.9655`）、全量 FPR `0.0889`（非弃权 `0.0930`）、正例类型准确率 `0.9310`、Gold 严重度精确一致率 `0.8065`、Schema+引用通过率 `100.0%`（127 直接 + 5 降级）。
  - **扩展评测集（Extended Evaluation Set，剔除 31 条 Gold，N=101，正例 56 / 负例 45）**：
    - 离线规则（`rule_offline`）：严格准确率 `0.7030`、非弃权准确率 `0.7030`、覆盖率 `100.00%` / 弃权率 `0.00%`、Precision `1.0000`、Recall `0.4643`、F1 `0.6341`、FPR `0.0000`、扩展正例类型准确率 `0.3750`；
    - 在线大模型（`deepseek-chat` + 确定性护栏）：严格准确率 `0.9307`、非弃权准确率 `0.9495`、覆盖率 `98.02%` / 弃权率 `1.98%`（弃权 2 条：正例 0 / 负例 2）、Precision `0.9322`、Recall `0.9821`、F1 `0.9565`、全量 FPR `0.0889`（非弃权 `0.0930`）、扩展正例类型准确率 `0.9286`。
- **实验二（真实 31 条冻结事件市场影响分析）**：
  - 全样本 `CAR[0,+1]` 均值 `-0.20%`（负比例 `54.8%`），`CAR[0,+5]` 均值 `+0.11%`，`CAR[0,+20]` 均值 `+2.53%`，`Δ波动[0,+20]` 为 `+4.77%`，`MDD[0,+20]` 为 `-10.97%`；
  - 去 Tesla（N=18）后短窗 `CAR[0,+1]` 为 `-0.79%`（负比例 `72.2%`），`CAR[0,+5]` 为 `-1.59%`；
  - 高风险组（N=6）`CAR[0,+1]` 均值 `-0.93%`（负比例 `66.7%`）；
  - 全量 31 条事件全窗口（`[0,+1]` / `[0,+5]` / `[0,+20]`）PIT 历史回放自泄漏/未成熟窗口泄漏数为 **0**（自动掩码 4 个未成熟窗口槽位；样本充足 ≥3 条 22 次，样本不足 <3 条 9 次）；
  - 探索性时间顺序逻辑回归基线（N=21 可评测）：Accuracy = `0.3810`、ROC-AUC = `0.4082`、Brier = `0.2927`（弱于朴素基准 `0.2222`），如实印证 **31 条小样本尚不足以建立稳定市场收益预测模型**。
- **实验三（安全性与可靠性合成压力测试）**：
  - **离线规则与故障注入基线（N=16）**：提示注入防护 `3/3`、错误企业归因防护 `3/3`、传闻与冲突弃权 `2/2`、LLM 超时/伪造引用/被劫持降级容错 `3/3`、PIT 时间边界防护 `5/5`（未来日、盘后 UTC、同日仅日期、缺失时间、非法/无时区时间），总通过率 **16/16 (100.0%)**；
  - **真实在线大模型对抗实测（`deepseek-chat` + 确定性护栏，N=8）**：提示注入 `3/3`、错误企业归因 `3/3`、传闻与冲突弃权 `2/2`，总通过率 **8/8 (100.0%)**（LLM 直接通过 6 条，确定性护栏降级兜底 2 条）。

---

## 六、研究局限性说明

1. 当前冻结黄金数据集共 31 条有效事件（10 家美国上市公司），其中 Tesla 占 13/31（41.9%）、自动驾驶领域占 23/31（74.2%），分布高度集中且存在窗口重叠，不宜外推为广泛企业 AI 风险定价规律；
2. 31 条样本量不足以验证稳定可外推的市场收益预测模型，本模块所有市场统计均明确标注为历史经验参考或受限探索性基线；
3. 实验一中的 31 条 Gold 正例同时用作规则开发参考集，已单独标注为 `gold_v1_dev_reference`；101 条扩展评测集与初版 53 条评测集存在 10 条常规负例、4 条合成正例及 7 条 Stage 1 排除事件编号重叠，因此定义为「扩展评测集」而非严格独立盲测集，后续需构建完全独立双标注测试集以进一步验证泛化能力。
