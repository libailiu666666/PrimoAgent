# PrimoAgent — 大创结题前交付状态审计报告

**性质**：只读审计 + 交付规划。未修改任何代码、未运行新实验、未调用付费 API、未安装软件、未执行 Git 操作。
**日期**：2026-12-12
**主仓库**：`C:\Users\DELL\Desktop\primoagent\repo`

> 本文区分「事实」（可从仓库文件/产物复算）与「推断/规划」。**不虚构尚未完成的系统功能**；**保留原 LLM 实验的实现缺陷、严格主指标 0/48 及权限隔离偏差**；**不将修复后的框架描述为已经通过真实模型实验**。

---

## 1. 当前项目完整状态（成果盘点）

### 1.1 原始立项与方向演进

| 项 | 事实 |
|---|---|
| 原始立项题目 | 《多智能体协同的金融网络安全态势感知系统构建与应用研究》 |
| 原始方法主轴 | 多源采集 — 局部分析 — 协同推理 — 决策响应（LLM + 多智能体 MAS 融合多源异构信息） |
| 原始应用对象 | 金融网络安全事件 |
| 当前实际方向 | 金融市场历史决策 + 可信评测（PIT / Walk-forward / 消融 / Decision Passport） |
| 方向调整手续 | **待指导教师核对正式立项文本与方向调整要求**；仓库内无正式立项书/申报书 |

**关键事实**：方法连续性（LLM/MAS/多源融合/协同决策）保留，但验证对象已从「金融网络安全态势」转到「金融市场历史决策」。仓库内仅找到 `docs/reports/` 下 3 份对话整理文档（`.docx`/`.md`），**未找到正式立项书/申报书**——该材料需人工确认后补齐（见 §3）。

### 1.2 系统架构（三条可区分的轨道）

| 轨道 | 代码位置 | 状态 | 说明 |
|---|---|---|---|
| **旧 5-agent LangGraph 原型** | `src/agents/` + `src/workflows/` | 旧原型，可运行但非研究主线 | 数据采集→技术分析∥新闻情报→组合管理→风险管理→CSV+回测 |
| **确定性研究主线（Track A）** | `src/data/` `src/experts/` `src/fusion/` `src/risk_optimizer/` `src/credit/` `src/regime/` `src/research/` | **主线核心，已完成** | PIT 数据层→结构化专家→融合→风险优化→Decision Passport |
| **LLM 新闻理解实验（Track B / P7B）** | `src/news/` `src/news_evidence/` `src/news_agents/` `src/news_agents_v2/` | 独立实验轨道，主指标 0/48 | 四臂 N0/N1/N2/N3，Codex 五字段契约 |

### 1.3 数据集（事实）

| 数据集 | 内容 | 位置 |
|---|---|---|
| Track A | 30 股池，2017–2026（测试 2022–2026 五折），Tiingo OHLCV + SEC 基本面 + SPY + VIX | `output/cache/tiingo/`、`output/data/` |
| Track B | 8 股（AAPL/AMZN/BA/JNJ/META/NFLX/TSLA/WMT），统一新闻事件库 87,006 条原始事件 | `output/data/news/`、`output/expert_states/` |
| P7B 评价数据集 | 60 条（12 dev + 48 test）+ 12 合成注入 + 6 压力 = 66 输入 | `review/P7B_CODEX_AUDIT_V2/public/` |
| AI Safety 事件研究 | 独立支线原始数据（1.7G，无独立实验产物） | `data/ai_safety/` |

**限制**：News 旧 NLP 行缺文章级 ID 与时间戳（无 article-level provenance）；Track B 八股三路同时有效日期为**零**；30 股池存在幸存者偏差；2026 为部分年度（截止 9-11）。

### 1.4 核心算法模块（已完成，可追溯）

| 模块 | 冻结/状态 | 产物 |
|---|---|---|
| PIT 历史数据访问层（HistoricalDataStore） | **已冻结**（`gate1-pit-passed`） | Gate 1 报告 |
| Walk-forward 五折基准 | **已冻结**（`gate2-benchmark-passed`） | Gate 2 产物 + `configs/experiments/` |
| RegimeDetector（SPY 趋势+回撤+VIX，三档） | 模块完成，诊断产物（无同等级冻结标签） | `output/regime/` |
| 结构化专家信号（Technical/Fundamental/News） | 代码+测试完成，未完成正式冻结验收 | `output/expert_states/` |
| 动态权重融合（W0/W1/W2/W3） | 已完成（P3） | `output/fusion_experiments/p3_v1/`、`output/dynamic_weights/v1/` |
| 风险优化（R0/R1/R2/R3/Fixed） | 已完成（P5B） | `output/risk_experiments/p5b_v1/` |
| Causal Credit Ledger | 已完成 | `output/credit_ledger/v1/` |
| Decision Passport v1 + 回放审计 | 已完成（P6） | `output/decision_passports/v1/`（3510 份） |
| LLM 新闻理解四臂（N0–N3） | 工程修复完成，**未通过真实模型验证** | `output/news_agent_evaluation/p7b5b_test/` |

### 1.5 已完成实验与正负结果（事实，全部可复算）

**确定性主线（描述性结果，非盲集、非因果承诺）**

| 实验 | 核心结果 |
|---|---|
| Gate 2 五折基线 | Equal Weight 累计 +130.32% / Sharpe 1.17（0 bps），领先 Technical/Fundamental/SPY |
| P3 八策略融合 | B1 等权 30 全面领先（+126.25% / Sharpe 1.123）；单专家无选股 alpha |
| P5B 十策略风险 | R1 波动率目标对 B1 提升 Sharpe +0.069；对 W0 仅回撤改善（−0.257→−0.189） |
| P6 集成 | 统一离线入口 + 3510 份 Passport + 7 回放案例全部 reproducible=True、PIT/约束合规 |

**已核验的负向结果（诚实报告，同样有效）**

| 消融 | 结论 |
|---|---|
| 动态权重（W1/W2/W3）vs 等权 W0 | 无正增量；W2 追错专家（押对率 38.9%） |
| 短期命中率持续性 | 无持续性（trailing 押对率 0.472 < 0.5） |
| W3 vs W2 增量来源 | 机制不可辨识（regime 信息与收缩正则化无法分离） |

**LLM 新闻理解（负向主结果，保留不掩盖）**

| 项 | 事实 |
|---|---|
| 严格主指标（政策正确完成率，48 自然样本） | **四臂均 0/48**（N0/N1/N2/N3 = 0.00%） |
| N3 vs N2 配对 | 差异 0pp，精确 McNemar p=1，95% 保守区间 [−8.725, +8.725]pp |
| 诊断（仅值，非主指标） | N0 3/48、N1 13/48、N2 12/48、N3 13/48 |
| 结论 | 独立审计角色**无已实现增量价值**；地板效应 + 实现失败下的信息不足，非等效性证据 |
| 隔离归类 | 2（OS 隔离不合格、历史源码/HTTP 完整包未认证） |

### 1.6 软件模块清单

- `src/`（17 个包，~130 个 `.py` 文件）：`agents` / `workflows` / `data` / `experiments` / `experts` / `fusion` / `risk_optimizer` / `credit` / `regime` / `research` / `news` / `news_evidence` / `news_agents` / `news_agents_v2` / `backtesting` / `tools` / `config` / `prompts`
- `scripts/`：`data` / `quality` / `diagnostics` / `experiments`（17 个实验脚本）
- `tests/`：13 个包、**66 个测试文件**

### 1.7 测试与可复现性

| 项 | 事实 |
|---|---|
| 全量测试 | **481 passed**（P7B.6B 口径；需 `pytest tests/ --import-mode=importlib` 规避跨目录同名测试模块） |
| 测试演进 | 305（P7A）→ 338（P7B）→ 457（P7B.5B）→ 479（P7B.6A）→ 481（P7B.6B） |
| 可复现 | Gate 1/2 有 Git 标签；P3 之后产物有 manifest/protocol/validation + SHA256SUMS 冻结哈希 |
| Git 固化 | **P3 之后全部源码/产物未纳入 Git 跟踪**（仅 Gate 1/2 的 8 个 commit 在 `main`） |

### 1.8 已知限制（不掩盖）

1. **OS 权限隔离未部署**：`review/P7B_CODEX_AUDIT_V2/private/` 对当前进程可读（Windows `0o777`，三路径拒绝测试全部可读）。
2. **LLM 严格主指标 0/48**：实现缺陷 + 地板效应；修复后框架**尚未通过真实模型实验**（P7B.6C 待 GPT 授权）。
3. **News 文章级 provenance 缺失**、Track B 八股共同窗口为零。
4. **30 股池幸存者偏差**、2026 partial year、重叠窗口非 IID、仅两专家相对差。
5. 全部确定性结果为 2022–2026 历史机制验证区间，**非盲集**，不外推为未来收益承诺。

---

## 2. 可以交付的成果

| 类别 | 可交付内容 | 证据 |
|---|---|---|
| 可信数据层 | PIT 历史访问层 + Walk-forward 基准（已冻结） | Gate 1/2 报告 + Git 标签 |
| 核心算法 | 专家信号、动态权重、风险优化、Credit Ledger、Decision Passport | 冻结产物 + 报告 P1–P6 |
| 实验结果 | 正负结果全部如实记录（8 策略 P3 / 10 策略 P5B / 7 项消融 / LLM 0/48） | `PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md` + 各阶段报告 |
| 自动化测试 | 66 测试文件、481 passed | `pytest` |
| 源码 | ~130 个 `.py` 文件，分层清晰、可复现 | `src/` + `scripts/` + `tests/` |
| 技术文档 | 30+ 阶段报告 + README + PROJECT_STRUCTURE + STAGE_PLAN | `docs/plans/`、`docs/reports/` |

---

## 3. 实际可运行功能（不虚构）

| 功能 | 入口命令 | 是否可演示 | 说明 |
|---|---|---|---|
| 确定性统一研究入口 | `python -m scripts.experiments.run_research_entry [--bases … --modes … --folds … --cost-grid …]` | **可** | 只运行 15 条已验证组合，历史模式强制断网 |
| 旧 5-agent 分析流水线 | `python main.py`（或 `PRIMO_SYMBOL=… python main.py`） | 部分 | 依赖 Tiingo/Finnhub/DeepSeek API 密钥与实时网络，非历史研究主线 |
| 回测引擎 | `python backtest.py`（或 `run_backtest_quick.py`） | **可** | Backtrader + 多基准对比 |
| LLM 新闻四臂实验 | `python scripts/experiments/run_p7b5b_formal.py` | 需密钥+付费 API+授权 | 主指标 0/48；修复后框架未重跑 |
| 数据质量校验 | `python scripts/quality/verify_data.py` 等 | **可** | 只读本地数据 |

**四模块整合展示结论（事实）**：量化分析（专家+融合）、风险优化（R0–R3）、Decision Passport 三者已通过 `src/research/` 统一离线入口整合，可一条命令复现并签发 Passport。**LLM 新闻风险分析是独立实验轨道，未并入统一入口**，且其严格主指标为 0/48、修复后框架未通过真实模型验证——**不能作为已跑通的功能展示**。

---

## 4. 尚未完成的必要任务

| # | 任务 | 类别 | 是否阻塞交付 |
|---|---|---|---|
| 1 | 正式立项书/申报书补齐（含方向调整手续） | 人工材料 | P0 |
| 2 | 结题报告撰写 | 文档 | P0 |
| 3 | 答辩 PPT | 文档 | P1 |
| 4 | 系统演示材料（演示脚本/图） | 演示 | P1 |
| 5 | README 更新（venv 指令过时、Firecrawl 弃用、统一入口） | 文档 | P0 |
| 6 | 交付打包清单（排除敏感/大体积产物） | 工程 | P0 |
| 7 | 权限隔离部署（可选加固，非结题阻塞） | 环境 | P2 |
| 8 | P7B.6C 真实开发集验收 | 实验 | P2（可取消） |

---

## 5. 最短结题路径

**目标**：在不动任何研究代码、不新增实验、不掩盖负结果的前提下，形成一套「可运行 + 可复现 + 材料齐全」的结题包。

1. **P0-1 统一可运行入口固化**：以 `scripts/experiments/run_research_entry` 为唯一演示入口，跑通一遍（复用冻结产物，历史模式断网，无需付费 API），生成回测图 + Passport 样例。
2. **P0-2 交付打包**：按 §7 清单打包——源码 + 测试 + 全部报告 + 冻结产物小文件（manifest/protocol/validation/results.csv），排除 `data/`(1.7G)、大体积产物、`.env`、缓存。
3. **P0-3 结题报告**：以本报告 + `PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md` 为骨架，写结题报告（含正负结果、限制、立项-成果对应）。
4. **P0-4 README 修订**：修正 venv 指令（实际为 anaconda3 无 venv）、移除 Firecrawl、补充统一入口说明。
5. **P1 答辩 PPT + 演示材料**：基于结题报告 + 回测图 + 图表（bull/bear 案例、Passport 结构图）。
6. **P1 立项材料**：指导教师补齐原申报书 + 方向调整手续。

**关键原则**：LLM 实验严格主指标 0/48 与权限隔离偏差**原样写入结题报告**，作为「负结果 + 方法学限制」而非隐藏；修复后的框架明确标注「工程缺陷已修复（481 测试通过），但未通过真实模型实验」。

---

## 6. 建议取消 / 降级的任务

| 任务 | 建议 | 理由 |
|---|---|---|
| P7B.6C 12 条真实开发集验收 | **取消或降级为未来工作** | LLM 主指标 0/48，修复后框架无真实验证价值、需付费 API + GPT 授权；对结题无正向贡献 |
| AI Safety 独立事件研究 | **取消（本结题周期）** | 独立支线，仓库内无独立实验产物，与主线结论无耦合 |
| 时间外（OOS）盲测 | **降级为未来工作** | 需要新数据与冻结协议，非结题必需 |
| News/LLM 融合接入确定性主线 | **降级为未来工作** | 需要先补齐文章级 provenance 与共同窗口，工作量超出结题范围 |
| 权限隔离部署（Docker/ACL/WSL） | **可选加固，非结题阻塞** | 已通过协议调整（可信运行器 + 严格 API 请求隔离）替代，OS 隔离未部署保留为明确限制 |

**不将未取得正向结果的研究假设（动态权重增量、审计角色增量、News 融合）作为交付阻塞项。**

---

## 7. 最终交付文件清单

### 7.1 纳入交付（源码 / 测试 / 文档 / 冻结产物小文件）

```
# 源码
src/                          # 全部业务代码（17 包）
scripts/                      # 全部离线脚本（data/quality/diagnostics/experiments）
tests/                        # 全部 66 测试文件
main.py backtest.py run_backtest_quick.py run_batch_backtest.bat
requirements.txt conftest.py

# 文档
README.md  LICENSE  CLAUDE.md
docs/PROJECT_STRUCTURE.md
docs/plans/                   # 全部阶段计划 + 报告（含本报告）
docs/reports/                 # 对话整理 + 项目现状
docs/data/                    # 数据清单

# 冻结产物（小文件，保留可复现证据）
output/**/manifest.json  protocol.json  validation.json  schema.json  results.csv  usage.json
output/decision_passports/v1/{schema,manifest,validation}.json
configs/experiments/*.yaml

# 实验配置与冻结哈希
output/regime/manifest.json  output/regime_history/v1/manifest.json
review/P7B_CODEX_AUDIT_V2/public/          # 输入（不含 private）
review/P7B_CODEX_AUDIT_V2/manifest.json  validation.json
```

### 7.2 排除交付（敏感 / 大体积 / 可再生 / 已 gitignore）

```
# 敏感密钥
.env  .env.example            # 密钥模板与真实密钥

# 原始数据（1.7G）
data/

# 大体积可复现产物（可由 CLI 从冻结输入复现）
output/decision_passports/v1/passports/  replay/          # 76M
output/risk_experiments/p5b_v1/{equity,fills,decision_logs,figures}/   # 133M
output/fusion_experiments/p3_v1/{equity,fills,decision_logs,figures}/  # 62M
output/credit_ledger/v1/                                   # 122M

# 缓存与可再生数据
output/cache/  output/yfcache/  output/data/  output/logs/

# 私有参考答案 / 评分（绝不交付，不读不打包）
review/P7B_CODEX_AUDIT_V2/private/
review/P7B_CODEX_FORMAL_EVALUATION/       # 私有评分（含逐样本评分/rubric）
review/P7B_GPT_REVIEW/
```

### 7.3 数据 / 模型 / API 依赖说明（交付时须注明）

| 依赖 | 用途 | 是否必需（运行） |
|---|---|---|
| DeepSeek API（OPENAI_API_KEY + BASE_URL） | LLM（旧原型 deepseek-chat；P7B deepseek-flash） | 仅旧原型/LLM 实验需要；确定性主线**不需要** |
| Tiingo API | OHLCV 行情 + 公司信息 | 数据采集（有 Parquet 缓存可离线） |
| Finnhub API | 新闻/财报/节假日 | 旧原型新闻采集 |
| Alpha Vantage / FRED | SPY 基准 / 宏观序列 | 回测基准 / 宏观诊断 |
| Firecrawl / Perplexity | 网页抓取/检索 | **已弃用**（README 仍提及，需清理） |
| Python 3.13（anaconda3） | 运行环境 | 无 venv（CLAUDE.md/README 的 venv 指令已过时） |

---

## 8. 系统演示方案

**演示目标**：在 5–10 分钟内展示「可信历史决策 → 多专家协作 → 风险控制 → 逐笔可追溯」，全程离线、不依赖付费 API、不读私有参考答案。

**演示脚本（建议）**

1. **统一入口复现**（~2 分钟）：`python -m scripts.experiments.run_research_entry` 跑通确定性主线，展示 15 条已验证组合、历史模式断网、3510 份 Passport 签发。
2. **回测对比图**（~2 分钟）：展示 P3 八策略 / P5B 十策略回测曲线（Bull/Neutral/Bear 案例），说明 Equal Weight 领先、R1 波动率目标以收益换风险。
3. **Decision Passport 样例**（~2 分钟）：展示一份 Passport 的 decision_body（输入证据、专家、融合、风险）→ execution（逐笔成交、约束校验），说明「逐笔可追溯、不可变决策主体、T+1 执行」。
4. **负结果与限制**（~2 分钟）：如实展示 LLM 四臂 0/48、动态权重无增量、OS 隔离未部署，说明「正负结果同等报告、不夸大」的方法学立场。

**可视化现状（事实）**：无 Web 前端，仅有 `src/backtesting/plotting.py` 生成的 matplotlib 回测 PNG + markdown 报告 + Passport JSON。演示以「命令行 + 已生成图表 + 报告」为主；如需更强可视化，需新增（P1）。

---

## 9. 原立项目标与实际成果的对应关系

| 原立项要素 | 实际成果 | 对应/偏差 |
|---|---|---|
| 多智能体系统（MAS） | 旧 5-agent LangGraph 流水线 + 多专家协作（Technical/Fundamental/News） | **保留并聚焦** |
| 大语言模型（LLM）融合多源异构信息 | 旧原型 LLM 决策 + P7B LLM 新闻理解四臂 | 保留；LLM 新闻严格主指标 0/48（负结果） |
| 多源异构信息融合 | PIT 数据层 + 三路专家 + 动态权重融合 | 保留；动态权重无正增量（负结果） |
| 协同分析 | N1/N2/N3 多智能体审计链 | 保留；审计角色无已实现增量（负结果） |
| 态势感知 | RegimeDetector（Bull/Neutral/Bear） | 保留；诊断完成，未证明动态权重价值 |
| 智能决策 / 可解释 | 决策可追溯 + Decision Passport | 保留并强化（3510 份 Passport） |
| **应用对象：金融网络安全事件** | 金融市场历史决策 | **方向调整，需指导教师确认手续** |
| 可信评测（新增要求） | PIT / Walk-forward / 消融 / 稳健性 | 核心方法学成果，超出原立项 |

**一句话对应**：原立项的「多智能体 + LLM + 多源融合 + 协同决策」方法链完整保留，并新增了「可信时间约束评测 + 逐笔可追溯」这一更严格的方法学骨架；应用对象从金融网络安全转向金融市场历史决策（需正式确认），且 LLM 协同决策在严格评测下**未取得正向结果**——这本身是诚实、可复现的研究结论。

---

## 附：交付阻塞项与建议下一步

**当前无技术阻塞**（所有研究代码可运行、481 测试通过、冻结产物可复现）。唯一非技术阻塞项是**原正式立项书缺失**（人工补齐）。

建议下一步顺序：① 冻结统一入口并验证可运行 → ② 打包清单执行 → ③ 结题报告 → ④ PPT/演示 → ⑤ 人工补齐立项材料。全部工作不触碰冻结参考/评分/正式测试集，不掩盖 0/48 与权限隔离偏差。

**本报告完成，等待 GPT 审核。**
