# FinSentinel

多智能体协同的金融决策研究与可信评测系统（大创结题交付包）。

本仓库实现了「多源数据 → 结构化专家 → 协同推理 → 风险控制 → 逐笔可追溯决策」的方法链，并以 **PIT（Point-in-Time）时间约束评测 + Walk-forward 五折基准 + 消融 + Decision Passport** 作为可信评测骨架。系统包含一条**确定性研究主线**与一条**LLM 新闻理解实验轨道**（负结果如实保留）。

> 本项目为科研/课程结题成果，所有性能数字均为历史区间内的描述性结果，**不构成任何投资建议或未来收益承诺**。

---

## 一、快速开始（一键离线演示）

无需 API Key、无需付费模型、不依赖原始大数据，一条命令：

```bash
python finsentinel.py demo
```

该命令读取冻结样例（样例 Decision Passport、回放案例、P3/P5B 结果、精选图表、冻结 LLM 结果），在终端打印五个功能域摘要，并生成静态展示页 `demo/index.html`（浏览器直接打开，无需服务器）。

其他入口命令：

```bash
python finsentinel.py results     # 功能域 E：打印冻结研究成果（正负结果）
python finsentinel.py news        # 功能域 C：新闻风险感知（聚合历史成绩展示，明确标注）
python finsentinel.py passport    # 功能域 D：展示样例 Decision Passport
python finsentinel.py research    # 功能域 A/B/D：确定性统一研究入口（附加入口，需完整冻结输入 + 额外依赖）
python finsentinel.py verify      # 辅助文件存在性检查（非安全扫描、非物理哈希验证）
```

## 二、五个功能域

| 域 | 名称 | 说明 | 离线可用 |
|---|---|---|---|
| A | 金融数据与市场分析 | PIT 历史数据层 + 结构化专家 + 动态权重融合 | ✅（需完整冻结输入） |
| B | 多专家协作与风险管理 | Technical/Fundamental 专家 + R0/R1/R2/R3/Fixed 风险优化 | ✅（需完整冻结输入） |
| C | 金融新闻风险感知（历史成绩） | P7B 四臂新闻理解实验，**聚合历史成绩展示，非实时推理、非逐篇回放** | ✅（展示冻结结果） |
| D | 决策与证据审计 / Decision Passport | 不可变决策主体 + 事后执行 + 回放审计 | ✅ |
| E | 研究成果 | 冻结正负结果（诚实呈现） | ✅ |

> **历史成绩标注**：功能域 C 展示的是已完成的新闻理解实验的冻结**聚合**结果，是「聚合历史成绩展示」，**不是**对当前新闻的实时模型推理，**也不包含**逐篇新闻输入/输出的完整回放，**更不构成**对组合决策的实时融合。该轨道为独立实验轨道，未并入确定性主线。

## 三、架构概览（三条轨道）

| 轨道 | 位置 | 状态 |
|---|---|---|
| 确定性研究主线（Track A） | `src/data/` `src/experts/` `src/fusion/` `src/risk_optimizer/` `src/credit/` `src/regime/` `src/research/` | 主线核心，已完成 |
| LLM 新闻理解实验（Track B / P7B） | `src/news/` `src/news_evidence/` `src/news_agents/` `src/news_agents_v2/` | 独立实验轨道，严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48 |
| 旧 5-agent LangGraph 原型 | `src/agents/` `src/workflows/` | 旧原型，非研究主线 |

详见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

## 四、关键结果（正负同等报告）

**确定性主线（描述性，2022–2026 历史区间）**

- P3 八策略 @10bps：`b1 等权30` 累计 +126.25% / Sharpe 1.123 / 最大回撤 −22.42%，全面领先。
- P5B 十策略 @10bps：`b1_r1`（波动率目标）Sharpe 提升至 1.192，回撤收窄至 −18.46%。
- 已核验负向结果：动态权重（w1/w2/w3）相对等权无正增量；专家无选股 alpha。

**LLM 新闻理解（严格主指标，48 自然样本）**

| 臂 | 严格正确完成率 |
|---|---|
| N0 规则基线 | 0/48 (0.00%) |
| N1 单轮分析 | 15/48 (31.25%) |
| N2 自审 | 13/48 (27.08%) |
| N3 独立审计 | 15/48 (31.25%) |

N3−N2 点估计 +4.17pp，精确 McNemar p=0.5，95% 保守区间 [−8.37, +15.88]pp —— **未确证独立审计优于自审**；修订闭环 5 次非法 / 0 次有效。

完整结果见 [`docs/RESULTS.md`](docs/RESULTS.md)，公开研究摘要见 [`reports/PRIMOAGENT_P7B_6E_PUBLIC_RESEARCH_SUMMARY.md`](reports/PRIMOAGENT_P7B_6E_PUBLIC_RESEARCH_SUMMARY.md)。

## 五、安装

```bash
# 环境：Python 3.12+（本机为 anaconda3 Python 3.13.9，无 venv）
pip install -r requirements.txt
pip install pyarrow        # 仅完整复现确定性主线时需要
```

默认演示不依赖任何 API Key；如需复现确定性主线或 LLM 实验，见 [`docs/INSTALL.md`](docs/INSTALL.md) 与 [`docs/REPRODUCTION.md`](docs/REPRODUCTION.md)。

## 六、文档导航

| 文档 | 内容 |
|---|---|
| [BACKGROUND.md](docs/BACKGROUND.md) | 项目背景与立项-成果对应 |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系统架构与三条轨道 |
| [INSTALL.md](docs/INSTALL.md) | 环境与依赖安装 |
| [FEATURES.md](docs/FEATURES.md) | 功能清单（不虚构） |
| [DEMO.md](docs/DEMO.md) | 离线演示流程 |
| [METHODOLOGY.md](docs/METHODOLOGY.md) | 方法与评测设计 |
| [RESULTS.md](docs/RESULTS.md) | 冻结结果（正负） |
| [REPRODUCTION.md](docs/REPRODUCTION.md) | 复现步骤与命令 |
| [DATA_SOURCES.md](docs/DATA_SOURCES.md) | 数据源与依赖 |
| [ATTRIBUTION_AND_LICENSE.md](docs/ATTRIBUTION_AND_LICENSE.md) | 开源署名与许可 |
| [CONTRIBUTIONS.md](docs/CONTRIBUTIONS.md) | 本项目新增贡献 |
| [LIMITATIONS.md](docs/LIMITATIONS.md) | 已知限制 |

## 七、许可

本项目源码以仓库根目录 `LICENSE` 为准；第三方依赖的署名与许可见 [`docs/ATTRIBUTION_AND_LICENSE.md`](docs/ATTRIBUTION_AND_LICENSE.md)。

## 八、交付说明

本交付包为独立目录（不覆盖主仓库），包含源码、测试、公开报告（经白名单复核）、冻结产物小文件与离线演示数据；**排除** `.env`、私有参考答案/逐样本评分/安全判据、原始大数据（1.7GB）、大体积可复现产物与缓存。物理完整性由 `manifest.json` 与 `SHA256SUMS.txt` 保证；`python finsentinel.py verify` 仅做辅助文件存在性检查，**不**做敏感内容扫描或物理哈希验证。
