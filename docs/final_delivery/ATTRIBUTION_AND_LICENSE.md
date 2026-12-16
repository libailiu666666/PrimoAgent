# 开源署名与许可

## 一、本项目许可

源码许可以仓库根目录 `LICENSE` 为准。

## 二、第三方依赖（主要）

本项目复用了以下开源库，特此署名致谢。完整依赖版本见 `requirements.txt`。

| 依赖 | 用途 | 许可类型 |
|---|---|---|
| LangChain / LangGraph | 多智能体工作流框架 | MIT |
| Backtrader | 回测引擎 | GPL-3.0 |
| pandas / numpy | 数据处理与数值计算 | BSD-3-Clause |
| matplotlib | 图表绘制 | PSF-style |
| yfinance | OHLCV 回退数据源 | Apache-2.0 |
| finnhub-python | Finnhub 数据客户端 | Apache-2.0 |
| openai / anthropic | LLM 客户端 | Apache-2.0 / 各自 |
| pydantic | 数据校验 | MIT |
| tiktoken | token 计数（请求大小上界） | MIT |
| requests / httpx / aiohttp | HTTP | Apache-2.0 |
| PyYAML | 配置解析 | MIT |
| ta | 技术指标 | MIT |

> 许可类型为通用归类，具体以各依赖自身 LICENSE 文件为准。Backtrader 采用 GPL-3.0，若对外分发需注意 GPL 传染性合规；本项目以研究/课程结题用途为主，未做商业分发。

## 三、数据源署名

- **Tiingo**：OHLCV 行情与公司信息。
- **Finnhub**：新闻、财报、节假日。
- **Alpha Vantage / FRED**：SPY 基准 / 宏观序列。
- **SEC**：基本面数据。

## 四、未打包的第三方内容

- 私有参考答案、逐样本评分、rubric 均不打包（见 `review/*/private/`，主仓库内，交付包已排除）。
- `.env` 真实密钥不打包，仅随附安全模板 `.env.example`。

## 五、如发现署名/许可遗漏

本项目为结题交付，依赖清单尽力完整；如发现遗漏或不准确，以各第三方库官方许可声明为准，并可向仓库维护者反馈修正。
