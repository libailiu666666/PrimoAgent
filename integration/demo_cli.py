#!/usr/bin/env python3
"""FinSentinel feature/trading 一键离线演示与三方联调自检脚本。

运行方式（仓库根目录）：
    python -m integration.demo_cli --mode mock
    python -m integration.demo_cli --mode replay --symbol MSFT --date 2023-09-19
    python -m integration.demo_cli --mode backtest --symbol MSFT --start 2023-08-01 --end 2023-10-31
    python -m integration.demo_cli --mode readiness
"""
from __future__ import annotations

import argparse
import json
import sys

from integration.service import (
    check_integration_readiness,
    get_backtest,
    get_risk_analysis,
    get_trading_decision,
)


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main() -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(description="FinSentinel 统一业务接口离线演示与自检")
    parser.add_argument(
        "--mode",
        choices=("mock", "scenario", "replay", "backtest", "readiness", "all"),
        default="all",
        help="演示模式",
    )
    parser.add_argument("--symbol", default="MSFT")
    parser.add_argument("--date", default="2023-09-19")
    parser.add_argument("--start", default="2023-08-01")
    parser.add_argument("--end", default="2023-10-31")
    parser.add_argument("--scenario-id", default=None)
    parser.add_argument("--disable-ai-safety", action="store_true")
    parser.add_argument("--prefer-legacy-csv", action="store_true")
    args = parser.parse_args()

    enable_ai = not args.disable_ai_safety

    if args.mode in ("readiness", "all"):
        print("=== [1] 三方集成就绪度检查 ===")
        print(json.dumps(check_integration_readiness(), indent=2, ensure_ascii=False))

    if args.mode in ("mock", "all"):
        print("\n=== [2] 统一演示案例（mock: MSFT 2023-09-19）===")
        dec = get_trading_decision(args.symbol, args.date, enable_ai_safety=enable_ai, data_mode="mock")
        summary = {
            k: dec[k]
            for k in (
                "status", "data_mode", "symbol", "analysis_date",
                "original_signal", "base_signal", "original_position", "base_position",
                "risk_level", "final_signal", "final_position", "position_unit",
                "risk_adjusted", "reason",
            )
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))

    if args.mode == "scenario":
        print("\n=== [预设场景演示] ===")
        dec = get_trading_decision(
            args.symbol,
            args.date,
            enable_ai_safety=enable_ai,
            data_mode="scenario",
            scenario_id=args.scenario_id,
        )
        print(json.dumps(dec, indent=2, ensure_ascii=False))

    if args.mode in ("replay", "all"):
        print(f"\n=== [3] 真实历史回放（replay: {args.symbol} {args.date}）===")
        dec = get_trading_decision(
            args.symbol,
            args.date,
            enable_ai_safety=enable_ai,
            data_mode="replay",
            prefer_legacy_csv=args.prefer_legacy_csv,
        )
        compact = {
            k: dec[k]
            for k in (
                "status", "data_mode", "decision_origin", "symbol", "analysis_date",
                "original_signal", "base_signal", "original_position", "base_position",
                "confidence", "risk_level", "final_signal", "final_position",
                "risk_adjusted", "pit_check", "warnings", "message",
            )
            if k in dec
        }
        print(json.dumps(compact, indent=2, ensure_ascii=False))

    if args.mode in ("backtest", "all"):
        print(f"\n=== [4] 三组策略对照回测（mock 模拟风险序列演示: {args.symbol} {args.start}..{args.end}）===")
        bt = get_backtest(
            symbol=args.symbol,
            start_date=args.start,
            end_date=args.end,
            data_mode="mock",
        )
        compact_bt = {
            "status": bt.get("status"),
            "symbol": bt.get("symbol"),
            "range": [bt.get("start_date"), bt.get("end_date")],
            "protocol": bt.get("protocol"),
            "metrics": {
                k: v["metrics"] for k, v in (bt.get("strategies") or {}).items()
            },
            "comparisons": bt.get("comparisons"),
            "caveats": bt.get("caveats"),
        }
        print(json.dumps(compact_bt, indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
