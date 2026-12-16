# PIT_FROZEN_SPEC — Point-in-Time 冻结规范

- 状态：**冻结**（本文件为实现阶段的唯一规范性依据，不修改业务代码）
- 版本：1.1
- 冻结日期：2026-09-22
- 适用范围：`src/data/` 数据访问层、回测执行、以及所有历史决策路径
- 关联文档：`TWO_MONTH_CODEX_CLAUDE_ROADMAP.md`（第 1 周交付）
- 协作分工：**方案审查 = ChatGPT；仓库实现 = Claude Code**

> 本文档只定义语义与验收，不写实现。实现必须严格按本规范执行；凡与本规范冲突的现有代码，以本规范为准（P0/P1/P2 的先后顺序决定修复时点，见各节）。

---

## 1. 术语与时间字段（冻结）

四个时间字段全部为 **tz-aware UTC datetime**，禁止使用 naive datetime、日期字符串或本地时间进入决策路径。

| 字段 | 定义 | 是否进决策 |
|---|---|---|
| `feature_as_of` | **所有决策输入的统一 PIT cutoff**。行情、新闻、基本面只能返回此时刻之前已可知的记录 | **是**（三者共同的 cutoff） |
| `signal_generated_at` | 模型实际完成决策的时刻。**仅表示决策完成时间，不再作为任何数据的 cutoff** | 是（仅参与顺序校验） |
| `execution_at` | 成交时刻 | 是（只读，参与顺序校验） |
| `retrieved_at` | 我们抓取数据的时刻 | **否**（仅审计/溯源，永不进入任何过滤或决策条件） |

### 统一 PIT 字段 `known_at`

所有决策输入记录必须带统一的「对市场可知时刻」`known_at`，并按来源映射：

| 来源 | `known_at` 取值 |
|---|---|
| 行情日线 bar | T 日交易所官方收盘时刻（转 UTC，见 §3.3） |
| 新闻 | `available_at` |
| 基本面 | `acceptance_datetime`；缺省时用 `filed` 并按同日保守排除（见 §2.3） |

### 核心不变量（唯一因果链）

```
feature_as_of  <=  signal_generated_at  <  execution_at
```

- 左侧 `<=`，右侧严格 `<`。
- 任一违反，数据入口处直接报错（而非静默放行）。
- `retrieved_at` 不参与该不等式，也不得出现在任何过滤条件中。

### 默认执行约定（冻结）

```
T 日收盘形成特征  →  T 日盘后产生信号  →  T+1 日开盘成交
```

对应关系：`feature_as_of` = T 收盘时刻；`signal_generated_at` = T 盘后；`execution_at` = T+1 开盘。若实验配置采用其它频率，必须在实验 manifest 中显式声明同样的三段映射，且仍满足不变量。

---

## 2. 四个接口（冻结签名与语义）

统一 cutoff 参数名为 `as_of`，且**一律绑定 `feature_as_of`**。所有数据接口只返回 `known_at <= feature_as_of` 的记录。

```
get_market_window(symbol, as_of, lookback_days)
get_news_events(symbol, as_of, lookback_days)
get_fundamentals(symbol, as_of)
get_trading_calendar(start, end)
```

### 2.1 get_market_window(symbol, as_of, lookback_days)

- `as_of` **必须绑定 `feature_as_of`**。
- 返回的最后一根日线 bar 的 `date` 必须满足「T bar 的收盘价在 `as_of` 之前已经可知」，即 `close_time_utc(T) <= feature_as_of`（见 §3.3）。
- `lookback_days` 语义冻结为**自然日**；实现内部换算到交易日 bar 数时，必须用 `get_trading_calendar` 而非简单 `as_of - lookback_days` 再取日历日。
- 禁止返回 `known_at` 晚于 `feature_as_of` 的 bar。

### 2.2 get_news_events(symbol, as_of, lookback_days)

- `as_of` **必须绑定 `feature_as_of`**（不再是 `signal_generated_at`）。
- 过滤键为 `known_at`（= `available_at`），规则：`known_at <= feature_as_of`，且（若指定 lookback）`known_at > feature_as_of - lookback_days`。
- 禁止使用 `published_at` 作为决策过滤键；`published_at` 仅用于展示与去重。
- `available_at` 在无证据证明真实延迟时**默认保守**：不得默认 `available_at == published_at`；若数据源无法给出检索延迟，须采用已声明的保守延迟模型，否则该来源应被标记为「不可用于历史决策」而非静默乐观处理。

### 2.3 get_fundamentals(symbol, as_of)

- `as_of` **必须绑定 `feature_as_of`**。
- 两步过滤顺序（严格按此顺序）：
  1. **披露时间过滤**：只保留 `known_at <= feature_as_of`（`known_at` = `acceptance_datetime`，缺省时用 `filed`）。
  2. **版本选择**：在上一步子集内，对同一 `(concept, unit, 报告期/period_end)`，选择 `known_at` **最新**的版本，即「当时已经公开的**最新有效版本**」。
- **禁止**用未来 amendment/restatement 回填历史；但 amendment 在其公开之后，**允许**被后续历史时点看到。
- 无 `acceptance_datetime` 时的保守处理：若仅有日期粒度的 `filing_date` 且 `filing_date == feature_as_of.date()`，默认**视为未知、排除**，除非有证据证明 acceptance 早于 cutoff。

### 2.4 get_trading_calendar(start, end)

- 无 `as_of` 参数——对已公告假日，过去日历是确定性的，不构成泄漏。
- 返回值必须包含**交易日**与**休市日**；数据须带 `calendar_version` / 来源指纹。
- 本接口只保证「已公告假日」的确定性；非常规临时休市与早收市属 P1（见 §5.3），P0 阶段须在报告中显式声明该限制，不得静默当作不存在。

---

## 3. P0 — 两个月主线必须解决（冻结要求）

### 3.1 时间字段与不变量

- 四字段全部 tz-aware UTC datetime。
- 入口强制校验 `feature_as_of <= signal_generated_at < execution_at`，违反即报错。
- `retrieved_at` 永不进决策。
- `signal_generated_at` 仅表示决策完成时间，不作为任何数据 cutoff。

**验收**：任一交易路径都满足该不等式；`retrieved_at` 不出现在任何过滤表达式里。

### 3.2 cutoff 统一由 feature_as_of 派生

- market / news / fundamentals 的 `as_of` **全部 = `feature_as_of`**。
- 三者只能返回 `known_at <= feature_as_of` 的记录。
- 调用方**不能自由指定未来时间**：任何 cutoff 若晚于 `feature_as_of`，或晚于当前实际时刻，接口必须拒绝（历史模式无「当前时刻」概念，见 §3.5）。

**验收**：所有决策输入的 `known_at > feature_as_of` 返回行数 = 0。

### 3.3 日线 T bar 可见性按交易所收盘时间判断

- 日期为 T 的日线 bar（含收盘价）只有在 **T 日交易所官方收盘时刻**之后才「可知」。
- 收盘时刻用交易所时区经 tz 数据库转换到 UTC，禁止硬编码单一常量。
  - US equities：16:00 America/New_York → 20:00 UTC（夏令时）/ 21:00 UTC（冬令时），仅作示例，实现用 tz 转换。
- 判定规则：`T bar 可见 ⇔ feature_as_of >= close_time_utc(T, exchange)`。
- 若未来引入盘中数据，同样规则推广为「该数据点时间戳 + 声明延迟 ≤ feature_as_of」。

**验收**：`feature_as_of` 落在 T 日盘中时，不得返回 T 日收盘 bar；只能返回 T-1 及更早。

### 3.4 SEC 先按披露时间过滤，再选当时已知的最新有效版本

- 顺序冻结：**先**披露时间过滤（`known_at <= feature_as_of`），**再**在已公开子集内选 `known_at` 最新版本（见 §2.3）。
- 禁止用未来 amendment/restatement 回填历史；amendment 公开后允许被后续时点看到。
- 无 `acceptance_datetime` 时，同日 filing 默认保守排除。

**验收**：对存在 restatement 的 concept，历史日期查询返回的是「当时已公开的最新版本」，而非最终修正值；同日且无 acceptance 的 filing 被排除。

### 3.5 历史模式禁止实时数据接口

- `HistoricalDataStore` 在历史模式下**只读本地数据**（`output/data`、`output/cache`），不得调用 Finnhub / Tiingo / Alpha Vantage / Yahoo 等实时端点。
- 提供显式模式（historical / live）；历史模式触达网络即报错/中止，不得静默回退到实时源。
- 确定性：同一输入重复运行，产出完全相同的快照哈希。

**验收**：任意历史日期断网可重跑；同一输入两次运行快照哈希一致；历史模式无任何外部网络请求。

---

## 4. 待实现前事实核验（核验前不修改相关实现）

以下三项先做**只读事实核验**并给出证据，核验完成前不修改相关实现、不进入 P0 实现。结论回填后由 ChatGPT 复核，再决定是否进入 P1。

### V1 Backtrader 是否真的同 bar 成交

- 检查点：`src/backtesting/strategies.py` 的 `PrimoAgentStrategy.next()` 是否在读取信号的同一天触发 `self.buy()` / `self.sell()`。
- 必须确认：是否启用了 `cheat-on-close` / `cheat-on-open`。
- 证据要求：以**成交日志**（order/execution 时间戳 vs bar 时间戳）证明成交价来自 T 收盘还是 T+1 开盘。
- 判定：若同 bar 成交，则该问题列入 P0（属于执行泄漏，须改为 T+1 开盘成交）；若已是次日成交，则仅记录结论，不改代码。

### V2 Tiingo 当前是 raw 还是 adjusted OHLC

- 检查点：`src/tools/tiingo_tool.py` 及 `output/cache/tiingo/*_ohlcv.parquet` 的字段与复权语义。
- 必须确认：当前缓存是未复权（raw）还是复权（split/dividend adjusted）。
- 进一步确认：未来 corporate action 是否**实际影响**当前使用的技术特征（即技术特征是否对拆股/分红敏感）。
- 判定：若为 adjusted 且特征受影响，则 corporate action 问题由「待办」升级为 P1 确认项。

### V3 SEC 当前筛选顺序是否会引入未来 restatement

- 检查点：`src/tools/sec_edgar_tool.py` 的 facts 落盘与任何读取路径。
- 必须确认：当前读取是否按「先 `filed` 过滤、再取当时版本」，还是「取该 concept 最新值」，从而把后续 restatement 带入历史日期。
- 证据要求：找一个真实发生 restatement 的 concept，对比 `filed<=T` 的当时版本 vs 最新版本，看历史查询返回哪个。
- 判定：若带入 restatement，则 as-filed 版本选择列入 P1 实施清单（P0 的保守过滤仍先落地）。

---

## 5. P1 — 确认问题存在后再处理

触发条件为第 4 节 V2/V3 等核验结论（或数据源补齐）。未确认前不实施。

### 5.1 Corporate actions（拆股/分红/分拆/退市）

- 目标：未复权价格 + 独立 corporate action 表，按 `feature_as_of` 应用调整，替代直接吞复权序列。
- 触发：V2 确认当前为 adjusted 且特征受影响。

### 5.2 SEC 版本选择（完整版）

- 目标：按 accession 维护 `(concept, unit, period)` 的版本链，严格取 `feature_as_of` 时点已公开的最新版本。
- P0 已包含保守过滤 + 最新有效版本选择；本项是在 P0 之上补齐完整版本链与 accession 级实现。

### 5.3 Early close / 临时休市

- 目标：在 `get_trading_calendar` 中补充半天（早收）会话与非常规临时休市（9/11、Sandy 2012、2018/2019 全国哀悼日等），并基于**公告日**构建，避免用「今天的日历」冒充「T 时刻已知的日历」。
- P0 阶段仅需显式声明该限制并记录于报告。

---

## 6. P2 — 研究限制（不进入两个月主线）

以下项**仅作为研究限制**写入论文/报告，两个月内不实现、不作为验收项：

- PIT universe / 指数成分股（survivorship-free 股票池）。
- 退市股票与退市事件。
- 历史行业/板块归属（`valid_from` / `valid_to`）。
- 分析师一致预期 / consensus（point-in-time estimates）。

在结论中须显式声明：当前结果受幸存者偏差与静态行业归属限制，不得外推为无偏差的横截面结论。

---

## 7. 验收门槛与最小测试集（冻结）

### 7.1 验收门槛（对齐 roadmap Gate 1）

1. 任意历史日期断网可重跑。
2. 所有决策输入的 `known_at > feature_as_of` 返回行数 = 0（涵盖 news / market / fundamentals）。
3. 行情窗口末日不晚于 `feature_as_of`，且 T bar 按收盘时间可见性判断。
4. 同一输入重复运行产生完全相同的快照哈希。
5. 所有成交满足 `feature_as_of <= signal_generated_at < execution_at`。
6. 历史模式无任何实时接口调用。
7. SEC 历史查询不包含未来 restatement；amendment 仅在公开后被后续时点可见。

### 7.2 最小测试集（tests/data/）

- 未来新闻（`known_at > feature_as_of`）被排除。
- 未来财报（`known_at > feature_as_of`）被排除。
- 非交易日（周末/假日）的 `feature_as_of` 不返回当日 bar。
- 重复数据不产生重复决策影响。
- 缺失字段（无 `known_at`/`available_at`/`filed`/时区）显式失败或保守排除，不得静默乐观。
- 时区错误（naive datetime、本地时间）被拒绝。
- 确定性快照哈希一致。

---

## 8. 变更流程（冻结后如何修改本规范）

- 本规范冻结后，任何语义变更必须经 **ChatGPT 方案审查复核**并**重新冻结**（升版本号）。
- P0 项不接受降级；P1/P2 的升降级以第 4 节事实核验证据为准。
- Claude Code 不得在未更新本规范的情况下改变时间语义或 cutoff 绑定。
