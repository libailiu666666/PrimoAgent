# 数据、复现与交付

## 版本与来源
- 研究主线冻结基线：35bd553；交易 T6.5.1：c88532d；AI 安全成员 A：faaa86c；Dashboard 成员 B：02dbb09；Logo：25c3f7d；v1.0.3 本地网页复盘改动：5992557。
- [公开源码与许可说明](../final_delivery/ATTRIBUTION_AND_LICENSE.md)、[原始数据来源](../final_delivery/DATA_SOURCES.md)、[研究复现](../final_delivery/REPRODUCTION.md)。
- D1 使用 AIID 已有快照、公开网页、Wayback Machine、NHTSA、SEC、官方安全博客 RSS、原有行情/新闻；记录中付费 API 成本为 0。新闻恢复中仍需区别历史首发和后续佐证、页面后续修改，不将后续文章日期回填。
- D1 与 D1.1 清洗集分别冻结；D1.1 73 事件新闻+1,005 控制新闻不能作为自然连续新闻流或独立事件数量。D1.1 研究包未自动接入仪表板回测。

## 公开源代码与私有交付包
GitHub 含代码、可公开研究报告、数据采集/清洗脚本、图表和海报说明。历史原始新闻全文、受授权约束数据、完整交易缓存、学校签字文件、个人信息和密钥不入公开仓。授权团队内部请向负责人获取：
- FinSentinel_v1.0.3.zip — 完整本地演示，包括启动器、必要的授权数据及 SHA256SUMS；
- PrimoAgent_D1_1_Delivery_v2_1.zip — 单独冻结的新闻研究材料，按团队审查版本使用；归档验证器曾收到后续严格 fallback 修正，核实脚本版本后使用。
- D1 原始交接材料及经审核数据：data/ai_safety_news_d1，内含 processed、candidates、manifests、reports。

## 运行
公开源码：按 [安装说明](../final_delivery/INSTALL.md) 和 [工作台说明](../../dashboard/README.md) 装依赖与获授权数据，再运行 `python -m streamlit run dashboard/app.py`。
完整离线包：解压，在包根目录运行 `python launch.py --verify`（文件完整性）、`python launch.py --smoke`（快速运行检查）或双击 Start.cmd。无 Python 环境可查看 Offline.html（一份归档展示，不执行实时分析）。
单元测试（依赖及数据齐备后）：
```powershell
python -m pytest trading_engine/tests integration/tests ai_safety_engine/tests dashboard/tests tests/credit tests/regime tests/research
```
D1 脚本 [README](../../tools/ai_safety_news_d1/README.md)；D1.1 公共移植脚本 [README](../../tools/ai_safety_news_d1_1/README.md)。不要在海报工作阶段启动长时间数据下载或在线模型调用；既有实验产物足以制作海报。

本次同步不重新执行付费/长实验；所有统计以冻结报告、工程交付报告和归档为准。原始受限数据不在公开仓内，所以 GitHub 克隆不等于完整离线运行包。
