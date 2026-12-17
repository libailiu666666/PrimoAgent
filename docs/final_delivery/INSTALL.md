# 安装

## 一、环境

| 项 | 值 |
|---|---|
| Python | 3.12+（本机为 anaconda3 **Python 3.13.9**，**无 venv**） |
| 平台 | Windows 11（bash 工具用 Unix 语法） |
| 包管理 | pip |

> 说明：仓库 `CLAUDE.md` / 旧 `README.md` 中的 `source venv/Scripts/activate` 指令已过时，实际环境为 anaconda3 全局环境，无 venv。

## 二、安装依赖

```bash
pip install -r requirements.txt
pip install pyarrow          # 仅完整复现确定性主线（Parquet 磁盘缓存）时需要
```

## 三、API Key（按需，默认演示不需要）

| 依赖 | 用途 | 演示必需？ |
|---|---|---|
| Tiingo API | OHLCV 行情 + 公司信息 | 否（离线演示/展示不需要） |
| Finnhub API | 新闻/财报/节假日 | 否 |
| Alpha Vantage / FRED | SPY 基准 / 宏观序列 | 否 |
| DeepSeek API（OPENAI_API_KEY + BASE_URL） | LLM（旧原型 deepseek-chat；P7B deepseek-flash） | 否（仅旧原型/LLM 实验） |
| Firecrawl / Perplexity | 网页抓取/检索 | **已弃用** |

安全模板 `.env.example` 随交付包提供（仅占位，不含真实密钥）；真实密钥写入 `.env`（**不随交付包分发**）。`python finsentinel.py verify` 仅做辅助文件存在性检查，**不**做敏感内容扫描；敏感排除与物理哈希由交付打包/验收独立执行（见 `manifest.json` / `SHA256SUMS.txt`）。

## 四、验证安装

```bash
python finsentinel.py demo       # 离线演示（无 API、无大数据）
python finsentinel.py results    # 打印冻结结果
python -m pytest tests/test_delivery_smoke.py -q   # 交付包轻量测试（7 项，无需大体积冻结输入）
```

> `pytest` 为测试依赖（`requirements.txt` 未强制列出；交付包轻量测试需先 `pip install pytest`）。

## 五、交付包 vs 主仓库测试范围（区分三档，勿混用）

| 场景 | 范围 | 命令 | 说明 |
|---|---|---|---|
| 交付包（轻量） | 7 项 smoke | `python -m pytest tests/test_delivery_smoke.py -q` | 7 passed，校验冻结结果口径/样例结构/入口存在，不覆盖敏感扫描与完整 SHA |
| 交付包全 tests/ 目录 | 收集 493 项 | `python -m pytest -q --import-mode=importlib` | 仅为**收集**数量，多数仍要求未随包的冻结产物，**不是 493 passed** |
| 主仓库（历史） | 486 passed | 主仓库内运行（P7B.6D 口径） | 历史报告值，需完整冻结输入与数据缓存，**非本交付包独立复跑成绩** |

> 交付包轻量测试为 7 项；主仓库「486 passed」为历史报告，不借用为交付包独立成绩。完整复现见 `docs/REPRODUCTION.md`。
