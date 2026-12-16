# output 目录约定

- `data/yahoo/`：Yahoo 日频行情副本。
- `data/finnhub/`：Finnhub 原始新闻与休市日。
- `data/sec/`：SEC 标准化数据；`raw/` 保存原始响应。
- `data/news/`：统一事件库及 PIT 检查报告。
- `data/alpha_vantage/`：Alpha Vantage 历史新闻、电话会议与抓取清单。
- `data/macro/`：FRED/ALFRED 宏观时间序列及修订元数据。
- `cache/tiingo/`：主行情源本地缓存。
- `csv/`：智能体生成的股票日频信号。
- `backtests/`：回测图、指标和报告。

这些内容属于本地数据或实验产物。大型数据、缓存和日志不应提交 Git；正式实验需同时保存数据清单、配置和代码提交号。
