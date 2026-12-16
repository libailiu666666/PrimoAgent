# 辅助脚本

请在项目根目录使用以下命令；脚本本身也能从其他目录启动。

## 数据任务

```powershell
python scripts/data/fetch_data.py
python scripts/data/fetch_finnhub.py
python scripts/data/prewarm_tiingo.py
python scripts/data/build_news_dataset.py
python scripts/data/fetch_alpha_vantage.py --symbols AAPL --start 2025-01-01 --end 2025-01-31 --mode both --quarters 2025Q1
python scripts/data/fetch_fred.py
```

## 质量检查

```powershell
python scripts/quality/verify_data.py
python scripts/quality/data_report.py
```

## 数据源诊断

```powershell
python scripts/diagnostics/diagnose_yahoo.py
```

抓取类脚本可能访问外部 API；质量脚本只读取本地文件。
