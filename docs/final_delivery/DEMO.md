# 离线演示

## 一、目标

5–10 分钟内展示「可信历史决策 → 多专家协作 → 风险控制 → 逐笔可追溯」，全程离线、不依赖付费 API、不读私有参考答案。

## 二、一条命令启动

```bash
python finsentinel.py demo
```

输出：
1. 终端打印五个功能域摘要（A–E）。
2. 生成静态展示页 `demo/index.html`（浏览器直接打开，无需服务器）。

## 三、演示流程（建议）

1. **统一入口复现**（~2 分钟）：`python finsentinel.py results` 打印冻结正负结果，说明 15 条已验证组合、历史模式断网、3510 份 Passport。
2. **回测对比图**（~2 分钟）：打开 `demo/index.html`，展示 P3 八策略 / P5B 十策略回测曲线与结果表，说明等权领先、R1 波动率目标以收益换风险。
3. **Decision Passport 样例**（~2 分钟）：`python finsentinel.py passport`，展示 decision_body（输入证据/专家/融合/风险）→ execution（逐笔成交、约束校验），说明「逐笔可追溯、不可变决策主体、T+1 执行」。
4. **新闻风险感知（历史回放）**（~1 分钟）：`python finsentinel.py news`，展示四臂严格主指标与「历史回放」标注，说明该轨道独立、非实时融合。
5. **负结果与限制**（~1 分钟）：如实展示 LLM 四臂 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48（N3−N2 未确证增量）、动态权重无增量、OS 隔离未部署，说明「正负结果同等报告、不夸大」。

## 四、演示数据来源

`demo/data/` 内为从冻结产物提取的**真实样例**（非虚构）：

| 文件 | 来源 |
|---|---|
| `frozen_results.json` | 公开研究摘要 + 结果汇总（聚合口径，无私有数据） |
| `passports/sample_b1_r0.json` | `output/decision_passports/v1/passports/b1_r0.json` 前 3 份 |
| `replay/*.json` | `output/decision_passports/v1/replay/` 7 个回放案例 |
| `p3_results.csv` / `p5b_results.csv` | 冻结 results.csv |
| `figures/*.png` | P3/P5B 冻结 matplotlib 图表（12 张） |

## 五、边界

- 演示**不重新生成** 3510 份 Passport（避免大体积产物），只读冻结样例；完整复现见 `docs/REPRODUCTION.md`。
- 演示**不调用**任何付费 API，**不读取**私有参考答案/逐样本评分。
- 静态页 HTML 由 `demo/run_demo.py` 从冻结结果生成，可随时重生成。
