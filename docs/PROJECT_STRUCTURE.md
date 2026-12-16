# PrimoAgent 项目结构说明

## 1. 唯一主目录

当前唯一需要继续开发、运行和提交 Git 的目录是：

`C:\Users\DELL\Desktop\primoagent\repo`

桌面目录已整理为：

```text
primoagent/
├─ repo/       当前主仓库
└─ archive/    第一版项目快照，仅用于查阅

PrimoAgent_legacy_backup/  整理前的完整安全备份
```

`archive` 和 `PrimoAgent_legacy_backup` 不参与运行。确认主仓库稳定并完成外部备份前，不删除它们。

## 2. 主仓库结构

```text
repo/
├─ main.py                    交互式分析入口
├─ backtest.py                回测入口
├─ src/                       可复用业务代码
│  ├─ agents/                 五个智能体
│  ├─ workflows/              LangGraph 状态与流程
│  ├─ tools/                  外部数据源和技术指标工具
│  ├─ news/                   新闻标准化、去重和 PIT 校验
│  ├─ backtesting/            回测引擎、策略、绘图和报告
│  ├─ prompts/                LLM 提示词与结构化输出
│  └─ config/                 参数、模型和统一路径配置
├─ scripts/                   可重复执行的离线任务
│  ├─ data/                   数据抓取、缓存预热、事件库构建
│  ├─ quality/                数据盘点与质量验证
│  └─ diagnostics/            数据源连通性诊断
├─ docs/
│  ├─ data/                   数据清单
│  ├─ plans/                  阶段计划
│  ├─ reports/                大创报告与项目梳理文档
│  └─ superpowers/             已完成设计记录
└─ output/                    本地数据和实验产物
   ├─ data/                   Yahoo、Finnhub、SEC、统一新闻库
   ├─ cache/tiingo/           Tiingo 行情缓存
   ├─ csv/                    智能体日频信号
   └─ backtests/              回测结果
```

## 3. 文件归属规则

- `src/` 只放会被应用导入的代码，不放一次性抓取脚本。
- `scripts/` 只放可重复运行的离线任务；脚本应从项目根目录解析路径。
- `docs/` 放设计、计划、数据说明和项目报告。
- `output/` 放可再生成的数据与结果，不放源代码。
- 密钥只保存在 `.env`，仓库仅保留 `.env.example`。
- 大型 Parquet、缓存和日志不提交 Git；通过生成脚本和数据清单保证可复现。

## 4. 常用入口

```powershell
python main.py
python backtest.py
python scripts/quality/verify_data.py
python scripts/quality/data_report.py
python scripts/data/build_news_dataset.py
```

所有脚本现在使用 `src/config/paths.py` 解析项目路径，可以从其他工作目录启动。
