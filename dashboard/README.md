# PrimoAgent Web 工作台

Streamlit 应用包括智能交易决策、AI 安全风险中心、策略回测分析和决策审计。界面使用美股日频数据，交易与压力测试用于课程研究展示。

## 安装和启动

在仓库根目录打开 PowerShell。建议使用 Python 3.12 或 3.13。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r dashboard/requirements.txt
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

环境激活后也可以直接运行 `python -m streamlit run dashboard/app.py`。如果包镜像缺少依赖版本，可在安装命令中使用 `--index-url https://pypi.org/simple`。

## 导入交付数据

首次运行前，在仓库根目录执行以下命令，参数为两个原始 ZIP 的路径。

```powershell
python dashboard/import_handoff.py "D:/path/PrimoAgent_Handoff_1216.zip" "D:/path/发给室友B_AI安全交付包.zip"
```

脚本选取行情、真实回测净值、传统风控配对记录、Passport 精选回放及 AI 安全数据，写入本地 `dashboard/handoff/`。此目录由 Git 忽略，收到交付包的队友可运行同一命令。导入后无需 API 密钥或联网服务即可使用四页。缺少交付包时，应用仍可启动，并尝试使用仓库里的旧版收盘价与历史 Passport。

| 来源 | 支持的功能 |
|---|---|
| Tiingo OHLCV 交付快照 | 30 股交易日范围、历史 K 线、量价、技术指标。首屏价格使用原始收盘，交易页价格图、日涨跌幅和技术指标按截至分析日已发生的拆股统一口径 |
| 仓库的旧版日分析 CSV | 旧版信号、情绪/相关性编码和记录比例。该信号档案的价格口径可能与交付行情不同 |
| P5B 冻结组合结果 | 固定 10 bps 的 A (`w0_r0`) / B (`w0_r3`) 配对曲线和历史仓位。组合回撤按所选窗口计算 |
| AI 安全交付包 | 31 个事件的研究汇总和 MSFT、TSLA、AMZN 的真实历史分析回放。案例的实际表现位于事后回顾区 |
| 任务书交易样例 | META 模拟 BUY 从 60% 到 18%。三个风险案例可独立展示假设干预，场景使用真实行情和假设订单 |
| 决策 Passport | 历史组合决策的时间、专家、融合、传统风控、复现和模拟成交 |

## 演示步骤

1. 首页分析 META 2025-05-28。开关切换同一份已保存结果，保持分析对象和风险等级一致。审计页保留当前选择，并提供原始分析的两种方案供对照。
2. 风险中心查看 MSFT 2023-09-19、TSLA 2024-04-25 和 AMZN 2026-02-23。TSLA 回放可展示 17 条成熟相似样本的经验统计，其余两案可验证样本不足状态。
3. 回测页先查看 10 bps 真实历史组合，再选择模拟安全事件压力测试并开始回测。策略 C 的干预日标记与假设成交会显示在行情图中。
4. 审计页查看会话决策，随后筛选真实历史组合 Passport。历史档案按组合权重展示。
5. 断网后重启 Streamlit，使用新的浏览器会话重复上述操作。

## 联调和数据边界

页面通过 `dashboard/services/api.py` 读取本地或后端数据。本分支可独立运行。联调环境需提供交易分支的 `integration.service` 与相应数据，AI 风险结果的可用性取决于集成环境。

`integration.service` 可导入后，侧栏提供「联调接口」。交易页兼容单日行情和多日行情，绘图截断至分析日。回测页将手续费、滑点分别按 bps 转成费率，并从返回的 `protocol` 读取实际成本。风险审计区区分决策调整、执行机会与成交影响。弃权、降级及不可用状态会显示服务给出的说明。

本地交易演示按风险等级折扣新增买入，未知风险保留基础决策并提示。独立的离线回测压力测试使用假设的仓位冲击，用于比较不同暴露下的表现。

离线自定义新闻支持关键词初筛，证据来自输入文本。规则初筛结果保留待核实状态。日期以日为精度时，分析日须晚于新闻公开日。三个已核验案例按原样回放。

## 验证

```powershell
python -m pip install pytest
python -m pytest -o addopts='' dashboard/tests -q
```
