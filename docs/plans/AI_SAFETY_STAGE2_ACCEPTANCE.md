# AI Safety Stage 2 只读验收与结论冻结

验收日期：2026-10-04；对象：`stage2-v1` / `gold-v1-20261004`。

**验收通过，Event Study + Case Study 已完成。当前 31 个 Gold 事件不支持稳定 Market Impact Prediction；AI Safety 暂不接入 PrimoAgent，仅在独立合格样本显著扩充后重新考虑 Prediction。** 此结论作为本阶段冻结结果，后续主线实施不改变它。

## 核验依据

只读核对 `data/ai_safety/event_study/stage2_v1/manifest.json` 列出的 72 项输出 SHA-256，全部一致，包括 `AI_SAFETY_EVENT_STUDY_REPORT.md`。报告主表七项指标的均值、中位数、标准差、均值区间与 `summary_statistics.csv` 的显示精度逐项一致；事件结果 31 条、案例结果 6 条。全样本 CAR 三个窗口均值约为 −0.20%、+0.11%、+2.53%，公司聚类均值区间全部跨零，与报告限制性结论一致。没有执行事件研究脚本、重估统计量、调整样本、日期或结论。

与 Stage 2 开始前的 `input_manifest.json` 核对：263 项受保护上游文件及 3 项必需输入 SHA-256 全部一致。保护清单包含 Gold 全目录、原有 src/config/configs/tests/scripts、Gate 1/2 报告及协议、既有专家代码和 Regime 产物。已有 README 与 tiingo_tool 工作区修改也与当时基线一致；这证明 Stage 2 没有改动这些文件，**不意味着它们与 Git HEAD 完全相同**。

验收机器记录：`output/gate3b_freeze/v1/audit.json` 的 `stage2` 和 `baseline_files`。该记录随后用于保护原有主线和 AI Safety 产物；本轮新建 Credit Ledger 属于另行授权的主线工作。

## 冻结边界

- 原 Stage 2 报告、manifest、统计输出和 Gold Dataset 原样保留。
- 31＜40 是项目范围管理依据，不是统计功效证明；公司/类型集中及混杂限制仍然成立。
- 不训练预测器、不扩样、不接入 Expert 或 PrimoAgent、不开展 AI Risk 收益优化。
- 样本明显扩充后，需重新冻结预测协议和时间外评测边界，才能决定是否开展 Prediction；本次不启动下一阶段。
