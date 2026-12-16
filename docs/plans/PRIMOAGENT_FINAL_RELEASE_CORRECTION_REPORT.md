# PrimoAgent Final.2R —— 最小发布修正与重新打包报告

**日期**：2026-12-13
**性质**：发布清理 + 文档修正 + 重新打包。不新增研究算法、不修改研究成绩、不调用付费 API、不运行新科研实验、不修改冻结私有参考、不执行 git commit/push。

> 本报告对应 Codex 独立验收 `PRIMOAGENT_FINAL_INDEPENDENT_DELIVERY_ACCEPTANCE.md`（结论 BLOCKED）的逐项修复，供 GPT/Codex 定向复核。

## 0. 一句话结论

Final.1 的两个阻塞项已修复：B1（私有评价报告/身份记录/个人路径进入公开交付包）与 B2（最终技术文档残留与冻结四臂成绩冲突的「0/48」表述）。M1/M2/M3 清单与说明已对齐。重新打包为独立交付目录 + ZIP。

## 1. B1 —— 数据公开边界（阻塞）

### 1.1 改为显式报告白名单

`build_delivery.py` 由「整目录复制 docs/plans + 文件名黑名单」改为「显式 `PUBLIC_REPORTS` 白名单」。逐份复核后排除 4 份：

| 排除文件 | 原因 |
|---|---|
| `PRIMOAGENT_P7B_6E_FINAL_INDEPENDENT_EVALUATION_REPORT.md` | 第 1 行标「私有」，含逐样本评分/修订判定 |
| `PRIMOAGENT_P7B_5C_INDEPENDENT_EVALUATION_REPORT.md` | 「私有评估报告」，含样本标识/参考政策/错误分析 |
| `PRIMOAGENT_P7B_1_CODEX_INDEPENDENT_AUDIT.md` | 含逐样本争议、正常判断及安全判据讨论 |
| `PRIMOAGENT_FINAL_INDEPENDENT_DELIVERY_ACCEPTANCE.md` | 上一轮验收报告，描述修复前 BLOCKED 状态并引用私有位置，非研究阶段报告 |

保留 `PRIMOAGENT_P7B_6E_PUBLIC_RESEARCH_SUMMARY.md` 作为公开 LLM 结果依据（其自述「不含私有参考答案、样本文本、实体别名或逐条评分」）。

### 1.2 排除身份记录

从 `FROZEN_FILES` 移除 `isolation_evidence.json`（含 `identity`/`home`/`private_dir`/`refusal_tests` 与私有路径）。

### 1.3 个人绝对路径/用户名脱敏

复制文本文件时对以下做脱敏（单反斜杠与 JSON 双反斜杠转义形式均处理）：

| 原始 | 占位符 |
|---|---|
| `C:\Users\DELL\Desktop\primoagent\repo`（及父路径） | `<repo>` / `<primoagent>` |
| `C:\Users\DELL` / `C:/Users/DELL` | `<user-home>` |
| `DELL`（运行身份/属主/`getpass_user=` 等） | `<user>` |
| `libailiu`（WSL 用户） / `libailiu666666` / `re0721`（GitHub 用户） | `<user>` / `<github-user>` |

仅作用于公开交付副本；主仓库冻结原件不修改。覆盖 docs/plans（19 份）、docs/data（3 份）、docs/status（1 份）、docs/PROJECT_STRUCTURE.md、`output/experts/manifest.json`（JSON 双反斜杠路径）。

### 1.4 排除 .docx 对话整理

`docs/reports` 仅复制 `.md`（排除 2 份 `.docx` 对话整理，其内部 OOXML 含个人路径），映射为 `docs/status/`。

### 1.5 不伪造「无敏感内容」

不因删除 `private/` 目录即声称安全；公开边界由「白名单 + 脱敏 + 独立敏感扫描」共同保证（扫描结果见 §7）。

## 2. B2 —— 研究真实性（阻塞）

统一最终发布文档的四臂成绩为冻结口径 **N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48**（N3−N2 +4.17pp、精确 McNemar p=0.5、未确证独立审计增量），并保留「四臂 0/48 仅属 P7B.5B 历史阶段」标注。修改位置：

| 文件 | 修改 |
|---|---|
| `docs/LIMITATIONS.md` 第 5 行 | 「严格主指标 0/48 / 修复后未重跑」→ 四臂完整成绩 + 未确证审计增量 + 5B 历史阶段标注 |
| `docs/DEMO.md` 第三节第 5 步 | 「LLM 四臂 0/48」→ 四臂完整成绩 |
| `docs/REPRODUCTION.md` 第三节 | 「严格主指标 0/48（未重跑）」→ 四臂完整成绩 + 修复后已重跑（66/66） |
| `README.md` 第 48 行（架构表） | 新闻轨道行四臂完整成绩 |
| `docs/ARCHITECTURE.md` 新闻轨道行 | 四臂完整成绩 |
| `docs/BACKGROUND.md` 对应表 | 四臂完整成绩 + 未确证增量 |
| `docs/FEATURES.md` 第一/第五域 | 四臂完整成绩 |
| `docs/DATA_SOURCES.md` | AI Safety「无独立实验产物」→「31 事件/6 案例 Event Study 已完成，未随包提供，无稳定 Market Impact Prediction、未接入主线」 |
| `primoagent.py` 模块 docstring | 「LLM 严格主指标 0/48 等」→ 四臂完整成绩 |

保留的限制（未改动）：N0 严格 0/48 的缺失字段元数据契约限制、AI 辅助评分（无人工 Gold 认证）、OS 权限隔离未部署、测试集已见（事后工程验证）、$0.56783 为保守预算占用非真实账单、累计实际费用未知、AI Safety 未形成稳定预测且未接入主线。

## 3. M1 —— 清单说明

- manifest 统一计数口径：`n_files` = 内容文件 + `manifest.json` + `SHA256SUMS.txt` 两个生成文件；新增 `content_files`、`generated_files`、`sha256_entries` 字段明确拆分（`sha256_entries = n_files - 1`，因 SHA256SUMS.txt 自身不入清单）。
- 本报告 §6 给出实际物理文件数、报告数、哈希条目数，与 manifest/SHA256SUMS 一致。

## 4. M2 —— 测试说明

- 轻量命令精确为 `python -m pytest tests/test_delivery_smoke.py -q`（7 项）。
- 说明 `pytest` 为测试依赖（`requirements.txt` 未强制列出，需 `pip install pytest`）。
- 区分三档，不混用：
  - **7 passed**：交付包轻量 smoke（校验冻结结果口径/样例结构/入口存在）。
  - **493 collected**：交付包全 `tests/` 目录的收集数量，多数要求未随包冻结产物，**不是 493 passed**。
  - **486 passed**：主仓库历史全量（P7B.6D 口径，需完整冻结输入），**不借用为交付包独立成绩**。

## 5. M3 —— 功能/复现说明

- **research**：附加入口，需完整冻结输入 + 额外依赖（numpy/pandas/pyarrow）；默认交付包仅含小文件，`research` 在缺失输入处停止并建议 `demo`。
- **news**：聚合历史成绩展示（非逐篇实时推理、非逐篇完整回放）。
- **verify**：辅助文件存在性检查（非敏感内容扫描、非物理哈希验证）；敏感排除与 SHA 完整性由打包/验收独立执行。
- **冻结输入交接条件**：交付包未随附完整冻结输入；重新调用行情/新闻 API **不能保证**复现同一冻结快照，需向项目组（指导教师/主仓库持有者）直接交接 `output/cache/`、`output/data/` 及冻结 `output/*/` 产物。

## 6. 交付规模（实际物理口径）

| 项目 | 值 |
|---|---|
| 文件总数（`n_files`） | 357 |
| 内容文件（`content_files`） | 355 |
| 公开报告数（白名单） | 38（排除私有 4 份） |
| 哈希条目（`sha256_entries`） | 356（`n_files − 1`，SHA256SUMS.txt 自身不入清单） |
| ZIP 大小 | 约 2.02 MB（精确字节值见提交消息） |

以上与 `manifest.json`（`n_files`/`content_files`/`sha256_entries`/`report_whitelist`）及 `SHA256SUMS.txt` 条目数一致。

## 7. 验收结果（事实）

| 验收项 | 结果 |
|---|---|
| 5 入口 exit 0 | `demo`/`results`/`news`/`passport`/`verify` 全部 exit 0 |
| 轻量 smoke | `tests/test_delivery_smoke.py` 7 passed |
| 敏感扫描 | `sk-` 形 token 命中 0；无 `.env`/`private/`/`*.docx`/`isolation_evidence.json`/逐条 jsonl |
| 路径脱敏覆盖 | 交付副本内 `DELL`/`libailiu`/`re0721`/`Users\[/\\]DELL` 残留 0 |
| SHA 完整性 | `sha256sum -c SHA256SUMS.txt` 356 OK / 0 FAILED |
| 演示产物 | `demo/index.html` 12 图表 + 3 结果表 |

## 8. 未触碰项（事实）

未新增算法、未修改研究成绩、未调用付费 API、未运行新实验、未修改冻结私有参考/评分/测试集、未修改提示词/max_tokens/HTML 实体/逐字匹配诱导通过、未 git commit/push；未把「工程接口可运行」等同「研究假设成立」；未把独立新闻轨道虚构为实时融合。

---

**停止，等待 Codex 对 Final.2R 的定向复核。**
