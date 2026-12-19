# FinSentinel

**Multi-Agent Financial Risk Intelligence**

**[项目结题与海报资料中心](docs/poster/README.md)** — 技术架构、创新点、真实实验结果、Logo/图表、海报文案与数据复现指南。公开代码已同步 v1.0.3 历史事件复盘功能；完整授权演示数据另行团队内共享。

融合 AI 安全风险评估的多智能体金融决策系统

使用 FinSentinel（金融哨兵）可以从一笔交易计划出发，查看新闻证据、比较风控前后的交易比例，并通过历史组合与决策档案追溯结果。

**[网页使用指南](dashboard/使用指南.md)** · [工作台部署](dashboard/README.md) · [AI 安全分析](ai_safety_engine/README.md) · [交易接口](integration/README.md)

## 使用工作台

网页使用左侧导航切换功能。命令行演示可在仓库根目录执行 `python finsentinel.py demo`。

- 拿到团队完整交付包后，解压并双击 `Start.cmd`。点击左侧「使用指南」查看 META 模拟订单示例。没有 Python 环境时可用浏览器打开完整包中的 `Offline.html`。
- 从本仓库启动时，先按 [工作台部署](dashboard/README.md) 安装依赖和导入授权数据，然后在仓库根目录运行 `python -m streamlit run dashboard/app.py`。源代码仓库不包含内部交付包、行情缓存或新闻库，仅克隆代码会缺少部分演示内容。联调接口还需要交易与 AI 安全模块的依赖和数据。
- 真实历史组合比较原始策略 A 与传统风控 B。策略 C 的压力测试展示假设干预，不能证明 AI 风控的长期收益。历史回放使用当时可用资料，不会下真实订单。

以下为基础研究流程与命令行使用说明。历史版本标识、环境变量和原始档案名保留以便复现。

## 概述

基础研究流程是一个基于 **LangGraph** 的多智能体 AI 股票分析系统，由 5 个专业化 Agent 组成流水线，整合技术分析、NLP 新闻分析和风险管理，每日输出交易信号（BUY/SELL/HOLD）及置信度。回测引擎支持多基准对比和真实交易成本模拟。

## 核心架构

### 并行流水线（含自适应 Regime 检测）

```
数据采集 Agent
      ↓
[技术分析 Agent ∥ 新闻情报 Agent]   ← 并行执行（asyncio.gather）
      ↓
投资组合管理 Agent
      ↓
风险管理 Agent  ← 自适应 Regime 检测
      │            ├─ 滚动回撤（60 天窗口）
      │            ├─ 趋势强度（SMA 斜率 + MACD + ADX）
      │            └─ 波动率状态（ATR 比率）
      ↓            ┌─ Bear（收紧）| Neutral（默认）| Bull（放宽）
CSV 输出 + 回测引擎
```

### 五个 Agent

| Agent | 职责 | 数据来源 |
|-------|------|---------|
| **数据采集** | 拉取 OHLCV 行情、公司信息、新闻 | Tiingo（主）+ Finnhub（新闻/财报） |
| **技术分析** | SMA、RSI、MACD、布林带、ADX、CCI | Tiingo 历史数据 |
| **新闻情报** | 7 维 NLP 特征提取（情绪、相关性、价格影响等） | Finnhub 新闻 + Firecrawl 抓取 |
| **投资组合管理** | LLM 综合所有数据产出交易信号 + 仓位 | DeepSeek LLM |
| **风险管理** | VaR 仓位上限、最大回撤熔断、现金储备、集中度限制 + **自适应 Regime 检测** | 历史价格数据 |

### 关键特性

- **Tiingo 磁盘缓存**：OHLCV 历史数据以 Parquet 格式缓存至 `output/cache/tiingo/`，首次拉取 10 年全量，后续当天回测零 API 调用
- **并行分析**：技术分析和新闻情报通过 `asyncio.gather` 并发执行
- **条件路由**：Agent 出错时自动跳过后续节点，避免无效 LLM 调用
- **风险预算**：4 道风控（VaR 仓位上限、最大回撤熔断、单仓集中度、现金储备）
- **自适应风控**：三信号 regime 检测（滚动回撤 + 趋势强度 + 波动率状态），动态切换 Bear/Neutral/Bull 三档参数，牛市放宽、熊市收紧
- **真实回测成本**：佣金 0.1% + 滑点 0.1%，Backtrader 引擎
- **多基准对比**：S&P 500 (SPY) + 等权重组合 + Buy & Hold

## 项目结构

```
main.py                         # 多智能体分析入口
backtest.py                     # 回测入口
src/
  agents/
    data_collection_agent.py     # Agent 1：数据采集
    technical_analysis_agent.py  # Agent 2：技术分析
    news_intelligence_agent.py   # Agent 3：新闻情报（NLP）
    portfolio_manager_agent.py   # Agent 4：投资组合管理
    risk_manager_agent.py        # Agent 5：风险管理
  backtesting/
    engine.py                    # Backtrader Cerebro 配置
    strategies.py                # 多智能体 / BuyAndHold 策略
    data.py                      # 数据加载 + SPY 基准 + 等权组合
    plotting.py                  # 图表生成
    reporting.py                 # Markdown 报告
  config/
    config.json                  # 交易参数、模型配置、风控阈值
    config.py                    # 配置读取 + 属性访问
    model_factory.py             # LLM 工厂（OpenAI/Anthropic）
    paths.py                     # 项目统一路径
  news/                          # 新闻标准化、去重与 PIT 校验
  prompts/                       # LLM Prompt 模板
  tools/
    tiingo_tool.py               # Tiingo API + Parquet 磁盘缓存
    finnhub_tool.py              # Finnhub 新闻/财报/节假日
    yfinance_tool.py             # Alpha Vantage OHLCV（备用）
    technical_indicators_tool.py # ta 库技术指标计算
    daily_csv_tool.py            # 日频分析 CSV 持久化（含 regime 列）
  workflows/
    state.py                     # AgentState TypedDict 定义
    workflow.py                  # LangGraph 图定义 + 执行
scripts/
  data/                          # 数据抓取、缓存预热、事件库构建
  quality/                       # 数据盘点与质量验证
  diagnostics/                   # 外部数据源诊断
docs/
  data/                          # 数据清单
  plans/                         # 下一阶段执行计划
  reports/                       # 大创报告
output/
  data/                          # Yahoo / Finnhub / SEC / 统一新闻事件库
  cache/tiingo/                  # OHLCV Parquet 缓存
  csv/                           # 每日分析结果
  backtests/                     # 回测图表 + 报告
```

完整目录约定见 [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md)，当前执行计划见 [`docs/plans/NEXT_STEPS.md`](docs/plans/NEXT_STEPS.md)。

### 数据维护与检查

```bash
# 质量检查（只读本地数据）
python scripts/quality/verify_data.py
python scripts/quality/data_report.py
python scripts/quality/verify_alpha_vantage.py

# 重建统一新闻事件库
python scripts/data/build_news_dataset.py

# 数据抓取任务
python scripts/data/fetch_data.py
python scripts/data/fetch_finnhub.py
python scripts/data/fetch_alpha_vantage.py --help
python scripts/data/fetch_fred.py --help
python scripts/data/prewarm_tiingo.py
```

## 快速开始

### 环境配置

```bash
# 创建虚拟环境（Python 3.12+）
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt
pip install pyarrow         # Parquet 缓存支持
```

### API Key 配置

复制 `.env.example` 为 `.env`（`.env` 已加入 `.gitignore`），再填写所需密钥：

```bash
OPENAI_API_KEY=    # DeepSeek 或 OpenAI API Key
OPENAI_BASE_URL=   # API Base URL（如 https://api.deepseek.com/v1）
TIINGO_API_KEY=    # Tiingo（免费版 50次/小时）
FINNHUB_API_KEY=   # Finnhub（新闻 + 财报）
ALPHA_VANTAGE_API_KEY=  # Alpha Vantage（备用数据源 + SPY 基准）
FRED_API_KEY=           # FRED/ALFRED 宏观序列与修订元数据
```

### 两步工作流

**Step 1：运行分析管线**

```bash
# 交互模式
python main.py

# 或使用环境变量（非交互）
FINSENTINEL_SYMBOL=AAPL FINSENTINEL_START_DATE=2026-03-02 FINSENTINEL_END_DATE=2026-04-30 python main.py
```

**Step 2：回测**

```bash
python backtest.py
# 1 = 单股回测（含 S&P 500 对比）
# 2 = 多股回测（含 S&P 500 + 等权组合）
```

## 最新回测结果

> TSLA 单股，2026-04-08 ~ 2026-05-08（23 个交易日），初始资金 $100,000

| 策略 | 累计收益 | 年化波动 | 最大回撤 | Sharpe | 交易次数 |
|------|---------|---------|---------|--------|---------|
| 多智能体策略 | +3.83% | 14.10% | 2.84% | 2.98 | 9 |
| Buy & Hold | +18.82% | 35.57% | 6.66% | 5.69 | 1 |

> TSLA 在此期间从 $343 反弹至 $411（+20%）。自适应风控通过 60 天滚动回撤替代全局峰值回撤，在反弹中逐步放宽限制（Neutral → Bull），相比改造前（+0.46% / 4 笔交易）收益提升 8 倍、交易次数翻倍，同时最大回撤控制在 2.84%。

## 配置参考

### 风险管理 (`config.json` → `risk`)

**基础参数：**

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `max_position_pct` | 25 | 单仓最大占比 |
| `stop_loss_pct` | 5 | 止损线（%） |
| `take_profit_pct` | 15 | 止盈线（%） |
| `max_drawdown_pct` | 20 | 最大回撤熔断线 |
| `max_daily_var_pct` | 2.0 | 日 VaR 限额（95% 置信） |

**自适应 Regime 检测 (`risk.regime`)：**

三信号加权（趋势 0.4 + 滚动回撤 0.3 + 波动率 0.3）输出 regime score ∈ [-1, 1]：

| 状态 | 阈值 | 回撤限制 | 仓位上限 | VaR 乘数 | 现金储备 | HOLD 覆盖策略 |
|------|------|---------|---------|---------|---------|-------------|
| **Bear** | < -0.3 | 12% | 10% | 0.5x | 20% | BUY/SELL 全拦截 |
| **Neutral** | -0.3 ~ 0.3 | 20% | 25% | 1.0x | 10% | 仅回撤超限时 HOLD |
| **Bull** | > 0.3 | 30% | 30% | 1.5x | 5% | 仅回撤超限且趋势向下时 HOLD |

### 回测成本 (`config.json` → `backtesting`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `initial_cash` | 100000 | 初始资金 |
| `commission_pct` | 0.1 | 佣金费率 |
| `slippage_pct` | 0.1 | 滑点 |

## 引用

Botunac, I. (2025). Implementation of a multi-agent artificial intelligence system for financial trading decision-making. *Oeconomica Jadertina*, 15(2), 90-115.

```bibtex
@article{botunac2025multiagent,
  title={Implementacija vi\v{s}eagentnog sustava umjetne inteligencije
         za dono\v{s}enje financijskih trgova\v{c}kih odluka},
  author={Botunac, Ive},
  journal={Oeconomica Jadertina},
  volume={15},
  number={2},
  pages={90--115},
  year={2025},
  doi={10.15291/oec.4863},
  url={https://hrcak.srce.hr/341777}
}
```

## 免责声明

本项目为学术研究代码，仅供教育目的。所有交易策略均为实验性质，不构成任何投资建议。交易涉及重大损失风险，做出投资决策前请咨询专业金融顾问。
