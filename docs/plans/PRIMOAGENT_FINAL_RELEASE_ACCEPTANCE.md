# PrimoAgent Final.2R — 最终发布定向复核

日期：2026-12-13（北京时间）。复核者：Codex，AI 辅助独立评价，非人工签署。

**最终裁决：PASS WITH MINOR ISSUES，批准当前版本作为最终软件成果交付。** 原 B1/B2 阻塞已解除，未发现继续阻塞发布的隐私泄漏、最终研究结论冲突、物理完整性或核心离线展示运行问题。仅保留两处非阻塞文档问题及此前浏览器整页人工检查事项，不要求重启开发或研究。

## 1. 复核对象及范围

仅针对 Final.2 的 B1/B2、M1/M2/M3 及发布清理后的最小运行回归，不重复科研评分，不运行 research 或完整研究实验。

- 交付目录：`C:\Users\DELL\Desktop\primoagent\PrimoAgent_Final_Delivery`。
- ZIP：`C:\Users\DELL\Desktop\primoagent\PrimoAgent_Final_Delivery.zip`。
- 实测 ZIP SHA-256：`0fe440bbaf589532e7c65a0bb14a8b8f103b16da9a02c0573960bc2396f98232`，与 GPT 指定值完全一致。
- 独立解压目录：`C:\Users\DELL\Desktop\primoagent\Final2R_tmp_x63waiwk\unpacked\PrimoAgent_Final_Delivery`。
- 当前 manifest 为 **v1.1**。未使用 BLOCKED_v1 历史包进行本轮运行；前轮哈希记录只用于核对被移出的私有原件是否保持原样。

读取前轮验收报告、Final.2R 发布修正报告、6E 公开摘要、当前 README 和全部 12 份最终技术文档。对随包 38 份公开报告进行正文扫描及风险段落复核，检查实际公开内容，而非仅凭文件名/白名单声明。

本轮未修改交付源码、ZIP、研究输出、私有参考或评分；未调用付费 API、重跑科研实验、新增功能或执行 Git commit/push。新增文件仅为本复核报告与独立复核证据。

## 2. 独立解压及物理完整性：通过

| 项目 | 实测结果 |
|---|---|
| ZIP 大小 | 2,122,192 字节 |
| ZIP / 原目录 / 解压副本文件数 | **357 / 357 / 357** |
| 内容文件 / 生成文件 | 355 / 2（manifest、SHA256SUMS） |
| SHA256SUMS 记录 | **356 项全部匹配**；缺失/错误/重复名称均为 0 |
| 哈希覆盖例外 | 仅 SHA256SUMS.txt 自身，符合声明 |
| ZIP CRC、路径越界、符号链接、重复条目 | 未发现问题 |
| 目录与 ZIP 逐文件一致性 | 全部一致 |
| 公开报告数量 | **38**，与 manifest 一致 |
| 运行前后 | 原交付目录、ZIP 均未改变；解压副本原有文件内容变化 0、新增文件 0 |

manifest 明确 `n_files=357`、`content_files=355`、`generated_files` 两项和 `sha256_entries=356`，原 M1 的计数歧义已消除。旧阶段报告的历史文件数量不再作为当前发布依据。

## 3. B1 公开边界：通过

### 3.1 排除及正文复核

此前进入公开包的 P7B.1 参考审计、P7B.5C 私有评价、P7B.6E 私有评价及 Final.2 验收报告均不在当前交付包；`isolation_evidence.json` 身份探测原件和两份 docx 对话整理亦已排除。

对 **345 个文本文件**完成内容扫描，其中 **38 份公开报告**逐份解析并记录标题、哈希和风险上下文。核查涉及样本 ID、参考/预期标签、逐例评分及安全判据的段落，未发现残留的私有参考答案、独立语义逐样本评分或逐例冻结安全 rubric。

部分公开执行报告仍保留少量失败样本标识、解析器错误、引文格式错误或请求大小。这些是历史工程运行诊断，不是私有参考答案或独立语义评分；不能仅见样本 ID 就认定参考泄漏。通用输出契约、词表和安全原则也不同于逐例预期答案。此前造成 B1 的私有完整评价内容已移出。

### 3.2 凭据、身份与脱敏影响

- 未发现真实 API Key、Bearer 令牌、私钥或其他扫描命中的敏感凭据；`.env.example` 仍为安全空模板。
- 未发现 `.env`、逐条原始响应/评分/rubric 文件、身份探测 JSON 或 docx；未发现此前用户名及 Windows 用户绝对路径残留。
- MIT LICENSE、原版权署名 **Ive Botunac** 和第三方署名文档与前轮逐字节一致；数据来源说明仍保留。未以脱敏为由抹去第三方许可或来源。
- `isolation_probe.py` 的身份示例已在模块说明中脱敏；移除模块说明字符串后，其可执行 AST 与主仓库原件一致。五个默认离线入口实跑也未发现公开清理破坏运行代码。
- manifest 的 `sanitization` 明确声明占位符处理仅作用于公开交付副本，并列出处理文件；这些公开副本不应作为原始冻结文件的字节级替代。当前 ZIP 的 SHA 清单验证的是当前公开副本。

以上为本轮有针对性的内容检查结论，不将 `verify=0` 或“没有 private 目录”单独当作公开安全证明。

### 3.3 原始私有冻结证据

只读取哈希、清单与版本元数据，不重新解释标签或评分。对照原 6E 独立封存记录和冻结参考 manifest 完成 **93 项哈希检查（含重叠项）**，全部一致；参考 manifest 本身也与原 6E 记录一致。

范围覆盖冻结参考/评分掩码/实体别名/安全 rubric、相关契约包、6E 私有评价产物，以及本次从公开包排除的三份原始审计/评价报告。未发现发布清理改写这些受检原件。此结论仅针对列明的受检范围，不声称整个主仓库所有文件均未变化。

## 4. B2 最终研究一致性：通过

README 的架构与结果区、最终技术文档、公开摘要、展示数据和实际 results/news 输出均采用：

| 臂 | 最终严格主指标 |
|---|---:|
| N0 | **0/48** |
| N1 | **15/48** |
| N2 | **13/48** |
| N3 | **15/48** |

**N3−N2=+4.17pp，精确 McNemar p=0.5；独立审计有效纠错增益未获证实。5 次非法修订，0 次合法生效修订。** 没有重新评分、修改分母或扩大可接受答案。

原先“最终四臂均为 0/48、修复后未重跑”的阻塞性表述已修正。`LIMITATIONS.md` 和 `REPRODUCTION.md` 将“四臂 0/48”明确限定为 P7B.5B 历史阶段；历史报告的执行事实不冒充最终成绩。

最终文档和公开 6E 摘要仍保留：

- N0 严格零分受字段元数据契约限制，不能完全归因为语义能力。
- OS 权限隔离未部署，不是严格隔离盲测；HTTP 传输体未完整原样封存。
- 参考及评分为 AI 辅助评价，无人工 Gold 认证。
- 已见测试集上的事后工程验证、样本小、类别不均、截断及安全控制依赖等限制。
- 约 $0.14071 为最终重跑的记录单价费用估算；**$0.56783 为含首次失败运行的保守预算占用，不是供应商实际账单，累计实际费用未知**。

AI Safety 最终 `DATA_SOURCES.md` 已明确 **31 个事件、6 个案例的 Event Study 已完成**，未随包提供完整数据，未形成稳定 Market Impact Prediction，未接入主线；与 Stage2 独立验收报告的完成状态一致。历史量化索引的含糊位置说明见第 7 节，不视为当前最终结论反转。

## 5. M1 / M2 / M3 逐项结论

| 项 | 裁决 | 依据 |
|---|---|---|
| M1 文件数量及哈希口径 | **PASS** | 357 文件、355 内容文件、2 生成文件、356 哈希项、38 公开报告，实测一致 |
| M2 测试口径 | **PASS WITH MINOR ISSUE** | 精确 7 项 smoke 命令和 pytest 安装条件已说明；历史 486 passed、前轮 493 collected、交付 7 passed 已区分。收集示例命令漏 `--collect-only`，见第 7 节 |
| M3 功能/复现说明 | **PASS** | research 为需完整冻结输入与额外依赖的附加入口；news 明确聚合历史成绩、非逐篇回放/实时推理；verify 明确仅辅助存在性检查 |

完整输入交接条件已说明：需由项目组/指导教师/主仓库持有者直接交接同一冻结快照，范围包括 `output/cache/`、`output/data/` 和冻结 `output/*/`。重新调用外部 API 不能保证复现同一快照；公开演示不依赖这些完整输入。公开脱敏副本与私有原始冻结证据的身份已在 manifest 区分。

## 6. 五入口与 7 项冒烟测试：通过

在上述新 ZIP 的独立解压目录创建全新、不继承系统 site packages 的 Python 3.13.9 venv。五入口仅使用标准库；运行环境按白名单重建，不传入 API Key、令牌、用户凭据目录、PYTHONPATH 或主仓库数据。Python 层审计钩子拒绝网络连接/解析及临时目录之外的项目访问，未发现相关访问尝试；此措施不称 OS 权限隔离。

| 实际命令 | 退出码 | 结果 |
|---|---:|---|
| `python primoagent.py demo` | 0 | 成功生成 index.html、打印五域概览；HTML 与随包版本一致 |
| `python primoagent.py results` | 0 | 正确展示最终四臂成绩和量化正负结果 |
| `python primoagent.py news` | 0 | 明确展示冻结聚合历史成绩、非实时推理、非逐篇完整回放 |
| `python primoagent.py passport` | 0 | 样例决策/证据摘要/风险/成交正常输出 |
| `python primoagent.py verify` | 0 | 辅助路径存在性检查成功，明确不做安全扫描或 SHA 校验 |

实际测试命令：

```text
python -m pytest tests/test_delivery_smoke.py -q --import-mode=importlib -p no:cacheprovider
7 passed in 0.04s
```

**本轮实际 7 通过、0 失败、0 跳过，退出码 0。** pytest 及其依赖由显式提供的本机安装包路径加载，未借用主仓库测试或数据；没有联网安装。历史 486 passed、前轮 493 collected 仅按其原有口径引用，本轮不重跑、不冒充当前测试成绩。

页面资源检查确认 12 个本地图片引用和 3 张表，缺失图片 0、外部资源引用 0。按本轮范围，不重复尝试此前受环境限制的浏览器整页渲染；整页布局与滚动呈现仍保留非阻塞本地人工查看事项，不补造截图或 GUI 通过记录。

## 7. 非阻塞保留项

1. **收集示例缺少参数。** `docs/INSTALL.md` 和 `docs/REPRODUCTION.md` 将全量 tests 命令描述为“收集 493 项”，但示例 `python -m pytest -q --import-mode=importlib` 没有 `--collect-only`，实际会执行测试。应按文字理解为前轮的收集数量；若只收集，命令应加入 `--collect-only`。精确 7 项轻量命令正确且已通过，不影响默认展示或本轮测试结论。
2. **AI Safety 历史索引位置表述含糊。** `reports/PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md:128` 仍在 `output/` 后写“无独立实验产物”，未清楚区分不在该目录/未随包提供与研究未曾完成。最终 DATA_SOURCES 和 Stage2 验收已明确 31 事件/6 案例完成且不支持稳定预测；以这些明确说明为准。该历史索引措辞不改变最终研究结果，不升级为发布阻塞。
3. **浏览器整页人工查看事项。** 沿用 Final.2 的限制，本轮不扩大 GUI 验收范围；不能宣传已有本轮整页渲染验证。

上述均不要求立即开展新实验、算法优化或软件功能开发，不修改当前封存 ZIP。

## 8. 证据封存及最终停止

复核证据保存在 `review/PRIMOAGENT_FINAL_RELEASE_ACCEPTANCE/`：`integrity.json`、`delivery_inventory.json`、`private_integrity.json`、`runs.json` 及六次运行日志、`public_content_scan.json`、`content_adjudications.json`、`copy_provenance.json`、`page_resource_check.json`、验证脚本和最终 validation/manifest/SHA 清单。内容裁决注明 AI 辅助，不伪造人工评分或签署。

**B1 PASS；B2 PASS；M1 PASS；M2 PASS WITH MINOR ISSUE；M3 PASS。最终 PASS WITH MINOR ISSUES，批准当前指定 SHA-256 的软件交付包。**

PrimoAgent 科研实验及软件交付阶段正式结束。完成后停止，后续仅制作结题材料，不开启新研究、功能开发或新一轮实验。
