# FinSentinel 统一业务接口与交付说明（`feature/trading`）

- 负责人分支：`feature/trading`
- 负责目录：`trading_engine/`、`integration/`
- 系统定位：历史研究、模拟交易与项目展示系统（不连接真实证券账户，不执行真实下单，本轮零外部付费 API / LLM 调用）。

---

## 1. 环境安装说明

- 运行环境：Windows + PowerShell + Python 3.12+（当前实测验证环境：Python 3.13.9）
- 核心依赖（已在仓库 `requirements.txt` 中声明）：`pandas`、`numpy`、`pyarrow`、`ta`、`pydantic`、`pyyaml`、`pytest`、`backtrader`、`langgraph`

```powershell
Set-Location <REPO_ROOT>
pip install -r requirements.txt
pip install pyarrow pytest
```

---

## 2. 系统启动与离线演示命令

所有核心功能均支持**完全离线运行**（历史模式默认开启网络守卫，不调用任何付费外部 API）：

```powershell
Set-Location <REPO_ROOT>

# 1. 运行全套离线演示（就绪度检查 + 统一演示案例 + 真实历史回放 + 三组策略回测）
python -m integration.demo_cli --mode all

# 2. 单独检查三方联调就绪度与本地历史数据覆盖
python -m integration.demo_cli --mode readiness

# 3. 单独运行统一演示案例（MSFT 2023-09-19, high 风险, 60% -> 18%）
python -m integration.demo_cli --mode mock --symbol MSFT --date 2023-09-19

# 4. 单独运行预设风险场景（可选 high_risk_privacy_leak / critical_risk_block_buy / medium_risk_moderate_cut / low_risk_keep_position / unknown_risk_warn_keep / sell_independent_execution）
python -m integration.demo_cli --mode scenario --scenario-id critical_risk_block_buy

# 5. 真实历史数据回放（PIT 严格防未来泄露）
python -m integration.demo_cli --mode replay --symbol MSFT --date 2023-09-19

# 6. 原始五智能体历史落盘 CSV 回放（支持 8 股 2025-01 ~ 2025-06，如 AAPL 2025-06-30）
python -m integration.demo_cli --mode replay --symbol AAPL --date 2025-06-30 --prefer-legacy-csv

# 7. 三组策略对照回测（mock 模式注入明确标记的模拟风险序列用于联调演示）
python -m integration.demo_cli --mode backtest --symbol MSFT --start 2023-08-01 --end 2023-10-31
```

---

## 3. 统一接口文档（供成员 A / 成员 B 接入）

强制支持的导入方式：

```python
from integration.service import (
    get_trading_decision,
    get_risk_analysis,
    get_backtest,
)
```

### 统一数据模式（`data_mode`）

| 模式 | 含义 | 隔离约束 |
|---|---|---|
| `mock` | 固定模拟联调数据（默认对齐 MSFT 2023-09-19 统一演示案例） | 始终读取本地夹具，绝不被成员 A 默认逻辑覆盖；无条件禁止标记为正式实验 |
| `scenario` | 预设多档风险场景（`integration/fixtures/scenarios.json`） | 指定 `scenario_id` 时优先执行对应本地预设场景；未指定 `scenario_id` 且传入非空自定义新闻时，保留调用成员 A 独立分析自定义新闻的能力；无条件禁止标记为正式实验 |
| `replay` | 真实 PIT 历史数据与历史决策回放 | 调用真实成员 A 模块并透传完整时间与来源字段（`id/title/summary/text/url/published_at/available_at/known_at`）；**严禁静默降级为 mock** |
| `live` | 预留在线模式（本轮不调用付费 API） | 受控返回 `status="unavailable"` |

### 3.1 `get_trading_decision(symbol, analysis_date, enable_ai_safety=True, data_mode="mock", ...)`

- 参数：
  - `symbol: str` — 股票代码（如 `"MSFT"`）
  - `analysis_date: str` — 分析日期（`YYYY-MM-DD`）
  - `enable_ai_safety: bool = True` — AI 安全风险融合开关
  - `data_mode: str = "mock"` — `"mock" | "scenario" | "replay" | "live"`
  - 可选扩展参数：`scenario_id`、`prefer_legacy_csv`、`ai_risk_override`
- 核心返回字段（严格可 JSON 序列化，不含 `NaN/Inf`）：
  - `schema_version`, `status` (`"ok"|"unavailable"|"error"`), `data_mode`, `decision_origin`, `symbol`, `analysis_date`
  - 三阶段决策：`original_signal` / `original_position`（组合管理原始）→ `base_signal` / `base_position`（传统风控后）→ `final_signal` / `final_position`（AI 安全融合后）
  - `confidence`（0–1）、`risk_level`（`none|low|medium|high|critical|unknown`）
  - `position_unit`：`BUY` 为 `"available_cash_pct"`（可用现金百分比，0–100）；`SELL` 为 `"held_position_pct"`（卖出当前持仓百分比，0–100）
  - `risk_adjusted`、`ai_risk_adjusted`、`reason`、`warnings`、`agent_results`、`market_data`、`risk`、`message`

### 3.2 `get_risk_analysis(symbol, news=None, analysis_date=None, data_mode="mock", ...)`

- 内部通过 `integration/adapters.py` 隔离调用成员 A 的 `analyze_ai_risk(symbol, news, analysis_date, data_mode)`。
- 必需返回字段：
  `schema_version`, `status`, `data_mode`, `symbol`, `analysis_date`, `risk_level`, `evidence`, `similar_events`, `sample_count`, `expected_car`, `downside_probability`, `volatility_change`, `max_drawdown`, `assessment`, `message`。
- 成员 A 原生扩展字段与双向别名全保留：`is_ai_event`、`event_type`、`event_status`（兼容 `event_nature`）、`relation`（兼容 `company_relation`）、`severity`、`method`、`credibility`、`pit_audit`、`window_metrics`、`risk_factors`、`rationale`、`impact_direction`、`exploratory_prediction`。
- 样本不足保护：当 `sample_count == 0` 时，`expected_car / downside_probability / volatility_change / max_drawdown` 强制返回 `null`，绝不编造统计值。

### 3.3 `get_backtest(symbol="MSFT", start_date="2023-08-01", end_date="2023-10-31", data_mode="mock", ...)`

- 可选参数：`initial_cash=100000.0`、`commission_rate=0.001`、`slippage_rate=0.001`、`stop_loss_pct=0.08`、`prefer_legacy_csv=False`、`ai_risk_schedule`、`ai_risk_resolver`、`ai_safety_risk_source`、`is_formal_ai_safety_experiment=False`。
- 返回结构：`protocol`、`strategies`（`strategy_a` / `strategy_b` / `strategy_c`，每组含全部 10 项核心指标、`equity_curve`、`trades`）、`comparisons`（`b_vs_a` / `c_vs_b` / `c_vs_a`）、`caveats`、`message`。

---

## 4. 数据来源说明

| 数据类型 | 本地路径（只读复用） | 覆盖范围 |
|---|---|---|
| 股票历史 OHLCV | `output/cache/tiingo/{SYMBOL}_ohlcv.parquet` | 30 支美股（含 MSFT/AAPL/TSLA/NVDA 等），`2016-09-16` ~ `2026-09-11` |
| PIT 统一历史新闻 | `output/data/news/news_events_primary.parquet` | 30 股共 86,918 条，严格按 `available_at <= close_time_utc(T)` 过滤 |
| 旧五智能体历史决策 CSV | `output/csv/daily_analysis_{SYMBOL}.csv` | 8 股（AAPL/AMZN/BA/JNJ/META/NFLX/TSLA/WMT）共 899 条记录 |
| 统一联调夹具 / 预设场景 | `integration/fixtures/msft_2023_09_19.json`、`scenarios.json` | 仅用于 `mock` / `scenario` 模式，与真实历史数据严格隔离 |

---

## 5. 五智能体运行流程（`trading_engine/engine.py`）

1. **`data_collection_agent`**：复用 `HistoricalDataProvider`（基于原 `HistoricalDataStore` PIT 时间合同），零联网加载截至 `analysis_date` 收盘的 OHLCV 窗口与 PIT 新闻。
2. **`technical_analysis_agent`**：直接调用原 `src/tools/technical_indicators_tool.py::calculate_technical_indicators`，计算真实 SMA/EMA/RSI/MACD/BBANDS/ADX/CCI（`execution_mode="deterministic_real"`）。
3. **`news_intelligence_agent`**：若启用 `prefer_legacy_csv` 且存在历史落盘记录，则回放真实历史 7 维 NLP 特征（`execution_mode="historical_record", is_real_llm=True`）；否则基于 PIT 新闻采用确定性离线词典规则（明确标明 `execution_mode="offline_rule", is_real_llm=False`，绝不冒充在线 LLM）。
4. **`portfolio_manager_agent`**：综合技术面与新闻面输出原始 `BUY/SELL/HOLD`、置信度与计划仓位（同样明确区分 `historical_record` 与 `offline_rule`）。
5. **`risk_manager_agent`**：直接复用原 `src/agents/risk_manager_agent.py` 中的 `_compute_regime_score`、`_daily_returns`、`_historical_var` 与 `src/config/config.json` 冻结阈值，执行回撤熔断、VaR 上限、Regime 动态单仓上限与现金保留四重传统风控，并完整保留风控前/后两阶段决策。

---

## 6. AI 安全风险融合原理（`trading_engine/risk_fusion.py`）

启发式仓位调整公式（仅作用于新增买入 `BUY`）：

`final_position = base_position × multiplier`

| 风险等级 | 保留比例 `multiplier` | 行为说明 |
|---|---|---|
| `none` / `low` | `1.0` | 维持传统风控后计划买入仓位 |
| `medium` | `0.7` | 适度缩减买入仓位（如 60% → 42%） |
| `high` | `0.3` | 大幅缩减买入仓位（如 60% → 18%） |
| `critical` | `0.0` | 禁止新增买入，仓位归 0 且 `BUY` 自动转为 `HOLD` |
| `unknown` | `1.0`（默认） | 保留基础决策并写入明确警告 |

额外硬约束：`SELL` 与止损信号独立执行不受阻断；`HOLD` 不会自动变为 `BUY`；`enable_ai_safety=False` 完整保留传统风控结果；通过 `already_applied` 防止仓位重复衰减。

---

## 7. 回测实验说明（`trading_engine/backtest.py`）

- 严格防未来数据泄露：**T 日收盘后生成决策 → T+1 日开盘价成交**（扣除双边滑点与单边佣金，现金非负）。
- **价格与公司行动统一协议（三组策略 A/B/C 完全一致）**：
  - 撮合、持仓估值与止损均采用当日原始未复权价格（`raw open/close`），不与全局复权价混用。
  - **股票拆分**（`splitFactor != 1.0`）：在拆股生效日开盘前调整拆股前已有持仓股数（`shares *= splitFactor`）并同步缩放平均持仓成本（`avg_cost /= splitFactor`），先于当日开盘成交，防止虚假亏损与虚假止损。
  - **现金分红**（`divCash > 0`）：在除息日开盘前按除息持仓股数计入现金账户（`cash += shares * divCash`），并记录到 `corporate_actions`。
  - **跨拆股技术指标与传统风控**：`trading_engine/engine.py` 使用截至分析日 `T` 的局部 PIT 拆股复权窗口（仅使用 `<= T` 的已知 `splitFactor`），零未来泄露且无重复复权。
- **完整交易日历与决策失败容错（P0-3）**：
  - 交易日历严格由真实 OHLCV 行情决定；若缺少执行所需真实行情，返回明确 `status="unavailable"`，绝不伪造成交或静默跨日。
  - 若五智能体在某交易日执行失败，绝不删除该交易日：前一日待执行订单仍在该日开盘正常执行，拆股/分红/收盘估值及独立止损照常运行，当日保守暂停新开仓；失败日完整记录于 `risk_audit.pipeline_failures`、纳入覆盖率分母并取消正式实验资格。
- **正式实验资格、输入新闻双时间与语义一致性审计（`risk_audit`）**：
  - 单日历史决策（`replay.py`）与三组对照回测（`backtest.py`）共同调用 `trading_engine/risk_validation.py::validate_risk_record`，保证元数据（`symbol/analysis_date/data_mode`）、事件状态语义冲突（`is_ai_event=False`、`credibility.abstained=True`、`credibility.evidence_verified=False`、`relation="unrelated"` 与有效风险等级冲突均降级 `unknown`）、全字段精确 UTC 时间与因果校验（顶层、`evidence`、`evidence_sources` 与输入新闻独立校验 `known_at` / `available_at` / `available_at_utc` / `published_at` / `time_precision`，拒绝未来时间、非法格式、无时区裸时间、多精确字段冲突及 `published_at > available_time` 因果冲突；仅在 12 项硬条件全部满足的真实受控零新闻弃权场景下接受 `time_precision="missing"`；顶层 `time_precision="mixed"` 逐条验证底层 `exact_utc` 与 `date_only` 证据来源并按真实聚合语义核验，绝不白名单放行；同时核对成员 A `pit_audit` 过滤计数与过滤详情）与实质性证据（拒绝 `[]` / `[{}]`）100% 一致。
  - **调用路径来源资格**：正式科研资格严格按调用路径判定，绝不信任外部字典中的 `_runtime_audit` 或布尔参数；调用方自行传入的 `ai_risk_schedule` / `ai_risk_resolver` 统一视为外部测试来源（可用于交易逻辑测试，不得获得正式科研资格）；仅程序内部真实成员 A 调用路径（`risk_provenance="internal_member_a_runtime"`）可获正式科研资格。
  - `mock` / `scenario` 无条件禁止标记为正式实验；空风险序列、稀疏未覆盖序列或存在决策失败日的回测均不获正式资格。
  - 输出完整 `risk_audit`：区分 `risk_coverage_rate`（已验证连续覆盖率）、`assessment_coverage_rate`（总评估覆盖率）与 `event_coverage_rate`（事件覆盖率），以及 `ai_decision_adjustments`（决策调整次数）、`executable_ai_adjustments`（具下一交易日执行机会次数）、`actual_execution_impact_count`（实际执行影响次数）、`blocked_planned_buys`、`buy_notional_reduction` 及因回测结束/止损/现金约束未执行次数。

---

## 8. 测试运行命令

```powershell
Set-Location <REPO_ROOT>

# 1. 独立运行交易引擎与集成测试（不依赖成员 A 本地合并）
python -m pytest trading_engine/tests integration/tests --import-mode=importlib -v -p no:cacheprovider

# 2. 挂载成员 A（通过 git archive 提取到临时目录）后的真实联合测试
$env:PYTHONPATH = "<TEMP_DIR_WITH_ai_safety_engine>;."
$env:FINSENTINEL_AI_SAFETY_DATA_DIR = "$PWD\data\ai_safety"
python -m pytest trading_engine/tests integration/tests --import-mode=importlib -v -p no:cacheprovider
```

---

## 9. 当前功能限制

1. **成员 A 的 `ai_safety_engine/` 尚未合并**：当前 `replay` 模式调用 `get_risk_analysis` / `get_backtest` 时会返回 `unavailable` / `unknown`（严格不降级为 mock），正式 C 组科研结论需等待成员 A 提供真实可追溯的 PIT 风险序列后运行。
2. **离线五智能体新闻/组合决策为确定性规则替代**：本轮不消耗收费 LLM 额度，因此 `news_intelligence_agent` 与 `portfolio_manager_agent` 在无历史 CSV 覆盖日期运行离线规则并明确标注 `is_real_llm=False`。
3. **单股回测默认入口**：当前 `get_backtest` 默认面向单股三组策略对照（便于前端单股分析页和统一演示案例联动）；若后续需要多股组合版三组对照，可在不破坏现有签名的前提下扩展 `symbols` 参数。

---

## 10. 后续三方联调清单

### 需与成员 A（`feature/ai-safety`）确认
1. 确认入口模块与函数签名：`ai_safety_engine.analyze_ai_risk(symbol, news, analysis_date, data_mode)`（适配器同时兼容 `ai_safety_engine.service.analyze_ai_risk`）。
2. 确认返回字典包含全部 15 个标准字段，且无足够历史相似事件时 `expected_car / downside_probability / volatility_change / max_drawdown` 返回 `None`（`null`）。
3. 确认回测批量风险序列提供方式：每条事件需附带 `known_at`（UTC ISO-8601）以满足 PIT 防泄露校验。

### 需与成员 B（`feature/dashboard`）确认
1. 前端统一通过 `from integration.service import get_trading_decision, get_risk_analysis, get_backtest` 调用，不直接耦合内部实现。
2. 前端页面需清晰展示 `data_mode`、`decision_origin` 与 `caveats`（区分模拟联调、离线规则与真实历史记录，不把模拟回测展示为正式 AI 安全实验结果）。
3. 卖出信号 `position_unit="held_position_pct"` 与买入信号 `position_unit="available_cash_pct"` 在 UI 展示时需分别标注单位含义。
