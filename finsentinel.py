#!/usr/bin/env python
"""FinSentinel 统一展示入口。

以单一命令串起五个功能域（不虚构系统功能、不把独立新闻轨道伪装成实时融合）：

  A 金融数据与市场分析        —— PIT 历史数据层 + 结构化专家 + 动态权重融合（确定性，离线）
  B 多专家协作与风险管理      —— Technical/Fundamental 专家 + R0/R1/R2/R3/Fixed 风险优化（确定性，离线）
  C 金融新闻风险感知（历史回放）—— P7B 四臂新闻理解实验，严格标注「历史回放」，非实时模型推理
  D 决策与证据审计 / Decision Passport —— 不可变决策主体 + 事后执行 + 回放审计（逐笔可追溯）
  E 研究成果                  —— 冻结正负结果（LLM 严格主指标 N0 0/48 / N1 15/48 / N2 13/48 / N3 15/48 等，诚实呈现）

默认无 API key、无付费模型、不依赖 1.7GB 原始数据；演示使用已有真实结果。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEMO_DATA = ROOT / "demo" / "data"
FROZEN = DEMO_DATA / "frozen_results.json"


def _force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def _load_frozen() -> dict:
    if not FROZEN.exists():
        print(f"[错误] 未找到冻结结果文件：{FROZEN}")
        print("请确认 demo/data/frozen_results.json 存在（交付包内应随附）。")
        sys.exit(1)
    return json.loads(FROZEN.read_text(encoding="utf-8"))


def _fmt_pct(x: float) -> str:
    return f"{x * 100:+.2f}%"


def cmd_results(_args) -> int:
    """功能域 E：打印冻结研究成果（正负结果）。"""
    fr = _load_frozen()
    llm = fr["llm_news"]
    p3 = fr["deterministic_p3"]["strategies"]
    p5b = fr["deterministic_p5b"]["strategies"]

    print("=" * 78)
    print("FinSentinel 冻结研究成果（描述性结果，非盲集、非因果承诺）")
    print("=" * 78)

    print("\n[确定性主线 P3 — 八策略 @10bps 池化]")
    print(f"  {'策略':22s} {'累计收益':>10s} {'Sharpe':>8s} {'最大回撤':>9s}")
    for k, v in p3.items():
        print(f"  {k:22s} {_fmt_pct(v['return']):>10s} {v['sharpe']:>8.3f} {v['max_dd']:>9.4f}")

    print("\n[确定性主线 P5B — 十策略 @10bps 池化]")
    print(f"  {'策略':22s} {'累计收益':>10s} {'Sharpe':>8s} {'最大回撤':>9s}")
    for k, v in p5b.items():
        print(f"  {k:22s} {_fmt_pct(v['return']):>10s} {v['sharpe']:>8.3f} {v['max_dd']:>9.4f}")

    print("\n[LLM 新闻理解四臂 — 严格主指标（政策正确完成率，48 自然样本）]")
    print(f"  {'臂':6s} {'严格正确':>12s} {'事件 Macro-F1':>13s} {'风险 Macro-F1':>13s}")
    for arm in ("N0", "N1", "N2", "N3"):
        print(f"  {arm:6s} {llm['strict_correct_completion'][arm]:>12s} "
              f"{llm['event_macro_f1_value_layer'][arm]:>13.4f} "
              f"{llm['risk_macro_f1_value_layer'][arm]:>13.4f}")

    n3n2 = llm["n3_vs_n2"]
    print(f"\n  N3−N2 点估计 {n3n2['point_estimate_pp']}pp，精确 McNemar p={n3n2['mcnemar_exact_p']}，"
          f"95% 保守区间 [{n3n2['ci_95_conservative_pp'][0]}, {n3n2['ci_95_conservative_pp'][1]}]pp")
    print(f"  结论：{n3n2['conclusion']}")

    print("\n[已核验的负向/中性结果]")
    for item in fr["ablation"]["items"]:
        print(f"  - {item}")

    print("\n[关键限制]")
    for item in fr["limitations"]:
        print(f"  - {item}")

    print("\n注意：以上为历史区间描述性结果，不构成未来收益承诺。")
    return 0


def cmd_news(_args) -> int:
    """功能域 C：金融新闻风险感知（历史回放，明确标注）。"""
    fr = _load_frozen()
    llm = fr["llm_news"]
    print("=" * 78)
    print("功能域 C：金融新闻风险感知 —— 聚合历史成绩展示（非实时模型推理）")
    print("=" * 78)
    print()
    print("【历史成绩标注】本域展示的是已完成的 P7B 新闻理解实验的冻结聚合结果，")
    print("是「对固定 66 输入样本的聚合历史成绩展示」，不是对当前新闻的实时模型推理，")
    print("也不包含逐篇新闻输入/输出的完整回放，更不构成对组合决策的实时融合。")
    print("该轨道为独立实验轨道，未并入确定性主线。")
    print()
    print(f"  数据集：{llm['dataset']}")
    print(f"  四臂：N0 规则基线 / N1 单轮分析 / N2 自审 / N3 独立审计")
    print(f"  严格主指标（政策正确完成率）：")
    for arm in ("N0", "N1", "N2", "N3"):
        print(f"    {arm}: {llm['strict_correct_completion'][arm]}")
    print(f"  事件16类 Macro-F1（值层）：N0 {llm['event_macro_f1_value_layer']['N0']:.4f} / "
          f"N1 {llm['event_macro_f1_value_layer']['N1']:.4f} / "
          f"N2 {llm['event_macro_f1_value_layer']['N2']:.4f} / "
          f"N3 {llm['event_macro_f1_value_layer']['N3']:.4f}")
    print(f"  风险9类 Macro-F1（值层）：N0 {llm['risk_macro_f1_value_layer']['N0']:.4f} / "
          f"N1 {llm['risk_macro_f1_value_layer']['N1']:.4f} / "
          f"N2 {llm['risk_macro_f1_value_layer']['N2']:.4f} / "
          f"N3 {llm['risk_macro_f1_value_layer']['N3']:.4f}")
    print(f"  修订闭环：{llm['revision_closure']['illegal_revisions']} 次非法修订 / "
          f"{llm['revision_closure']['effective_revisions']} 次有效，未被真实模型行为实证")
    print(f"  调用成本：{llm['cost']['http_calls']} 次 HTTP 调用，估算约 ${llm['cost']['estimated_cost_usd']:.5f}"
          f"（${llm['cost']['conservative_budget_occupancy_usd']} 为保守预算占用，非真实账单）")
    print()
    print("如需重现该实验需 DeepSeek API key + 付费调用 + GPT 授权，默认交付包不执行。")
    return 0


def cmd_passport(args) -> int:
    """功能域 D：展示样例 Decision Passport（从冻结产物读取）。"""
    sample = args.file
    if sample is None:
        candidates = sorted((DEMO_DATA / "passports").glob("*.json")) if (DEMO_DATA / "passports").exists() else []
        if not candidates:
            print("[错误] 未找到样例 Passport，请先运行 demo 生成，或指定 --file。")
            return 1
        sample = candidates[0]
    data = json.loads(Path(sample).read_text(encoding="utf-8"))
    records = data if isinstance(data, list) else [data]
    print("=" * 78)
    print(f"功能域 D：Decision Passport 样例（共 {len(records)} 份，展示第 1 份）")
    print("=" * 78)
    p = records[0]
    body = p["decision_body"]
    print(f"\n  passport_id      : {p['passport_id']}")
    print(f"  passport_version : {p['passport_version']}")
    print(f"  generated_at     : {p['generated_at']}")
    dt = body["data_time"]
    print(f"  base / cost_bps  : {body['base']} / {body['cost_bps']}")
    print(f"  anchor_date      : {dt['anchor_date']}")
    print(f"  feature_as_of    : {dt['feature_as_of']}  (T 收盘)")
    print(f"  signal_generated : {dt['signal_generated_at']}  (T 收盘)")
    print(f"  execution_at     : {dt['execution_at']}  (T+1 开盘)")
    print(f"  data_version     : {dt['data_version']}")
    print(f"  input_evidence   : {dt['input_evidence_hash'][:24]}...")
    print("\n  [experts]")
    for name, e in body["experts"].items():
        print(f"    - {name:12s} available={e['available']} carried_forward={e['carried_forward']}")
    if body["fusion"]:
        f = body["fusion"]
        print("\n  [fusion]")
        print(f"    method={f.get('fusion_method')} regime={f.get('regime')} "
              f"fallback_to={f.get('fallback_to')}")
    r = body["risk"]
    print("\n  [risk]")
    print(f"    method={r['risk_method']} original_target={r.get('original_target')} "
          f"final_exposure={r.get('final_stock_exposure')}")
    print(f"    estimated_vol={r.get('estimated_vol')} vol_scale_k={r.get('vol_scale_k')} "
          f"risk_target_not_reached={r.get('risk_target_not_reached')}")
    ex = p["execution"]
    print("\n  [execution]")
    print(f"    execution_date={ex['execution_date']} n_fills={ex['n_fills']} "
          f"notional={ex.get('total_notional')} commission={ex.get('total_commission')}")
    print(f"    constraint_checks={json.dumps(ex['constraint_checks'], ensure_ascii=False)}")
    if ex.get("fills"):
        f0 = ex["fills"][0]
        print(f"    first_fill={f0['direction']} {f0['symbol']} qty={f0['qty']:.4f} "
              f"@ {f0['fill_price']:.2f} (causal_order_ok={f0['causal_order_ok']})")
    print("\n说明：decision_body 于决策收盘冻结（不可变），execution 于 T+1 开盘成交后追加。")
    return 0


def cmd_research(args) -> int:
    """功能域 A/B/D：确定性统一研究入口（离线，需完整冻结输入）。"""
    try:
        sys.path.insert(0, str(ROOT))
        from scripts.experiments.run_research_entry import main as research_main
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 无法加载确定性研究入口：{exc}")
        print("该命令需完整冻结输入（Tiingo 缓存 / aligned_evaluation / dynamic_weights /")
        print("expert_states / regime_history / P3·P5B decision_logs），默认交付包仅含小文件，")
        print("请改用 `python finsentinel.py demo` 查看冻结结果，或在完整仓库内重现。")
        return 1
    sys.argv = [sys.argv[0]]
    if args.bases:
        sys.argv += ["--bases", args.bases]
    if args.modes:
        sys.argv += ["--modes", args.modes]
    if args.folds:
        sys.argv += ["--folds", args.folds]
    if args.cost_grid:
        sys.argv += ["--cost-grid", args.cost_grid]
    if args.output:
        sys.argv += ["--output", args.output]
    research_main()
    return 0


def cmd_demo(_args) -> int:
    """一键离线演示：读冻结样例，生成静态展示页 + 终端摘要。"""
    try:
        from demo.run_demo import main as demo_main
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 无法加载 demo 运行器：{exc}")
        return 1
    return demo_main()


def cmd_verify(_args) -> int:
    """辅助文件存在性检查（非安全扫描、非物理哈希验证）。"""
    print("辅助文件存在性检查：")
    checks = {
        "统一入口": ROOT / "finsentinel.py",
        "demo 运行器": ROOT / "demo" / "run_demo.py",
        "冻结结果": FROZEN,
        "README": ROOT / "README.md",
        "源码 src/": ROOT / "src",
        "测试 tests/": ROOT / "tests",
        "LICENSE": ROOT / "LICENSE",
        ".env.example": ROOT / ".env.example",
    }
    ok = True
    for label, p in checks.items():
        exists = p.exists()
        ok = ok and exists
        print(f"  [{'OK' if exists else 'MISSING'}] {label}: {p.name}")
    print()
    print("说明：本检查仅验证关键文件/目录存在，不执行敏感内容扫描，也不核对 SHA256SUMS")
    print("     物理哈希；敏感内容排除与文件完整性由交付打包/验收流程独立执行")
    print("     （见 manifest.json 与 SHA256SUMS.txt）。")
    print(f"\n检查结果：{'通过' if ok else '存在问题'}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="finsentinel",
        description="FinSentinel 统一展示入口（5 功能域 A-E，默认离线无 API）",
    )
    sub = p.add_subparsers(dest="command")

    sp = sub.add_parser("demo", help="一键离线演示（读冻结样例，生成静态展示页）")
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("results", help="功能域 E：打印冻结研究成果（正负结果）")
    sp.set_defaults(func=cmd_results)

    sp = sub.add_parser("news", help="功能域 C：新闻风险感知（历史回放，明确标注）")
    sp.set_defaults(func=cmd_news)

    sp = sub.add_parser("passport", help="功能域 D：展示样例 Decision Passport")
    sp.add_argument("--file", default=None, help="指定 Passport JSON 文件路径")
    sp.set_defaults(func=cmd_passport)

    sp = sub.add_parser("research", help="功能域 A/B/D：确定性统一研究入口（需完整冻结输入）")
    sp.add_argument("--bases", default=None)
    sp.add_argument("--modes", default=None)
    sp.add_argument("--folds", default=None)
    sp.add_argument("--cost-grid", default=None)
    sp.add_argument("--output", default=None)
    sp.set_defaults(func=cmd_research)

    sp = sub.add_parser("verify", help="辅助文件存在性检查（非安全扫描/非物理哈希）")
    sp.set_defaults(func=cmd_verify)

    return p


def _print_overview() -> None:
    print("=" * 78)
    print("FinSentinel —— 多智能体协同的金融决策研究与可信评测系统")
    print("=" * 78)
    print("""
五个功能域：
  A 金融数据与市场分析        PIT 历史数据层 + 结构化专家 + 动态权重融合
  B 多专家协作与风险管理      Technical/Fundamental 专家 + R0/R1/R2/R3/Fixed 风险优化
  C 金融新闻风险感知（历史回放） P7B 四臂新闻理解实验（独立轨道，非实时融合）
  D 决策与证据审计 / Decision Passport  不可变决策主体 + 事后执行 + 回放审计
  E 研究成果                  冻结正负结果（诚实呈现，不夸大）

常用命令：
  python finsentinel.py demo        一键离线演示（推荐，无 API、无大数据）
  python finsentinel.py results     查看冻结研究成果
  python finsentinel.py news        新闻风险感知（历史回放标注）
  python finsentinel.py passport    查看样例 Decision Passport
  python finsentinel.py research    确定性统一研究入口（需完整冻结输入）
  python finsentinel.py verify      辅助文件存在性检查
""")


def main() -> int:
    _force_utf8()
    parser = build_parser()
    args = parser.parse_args()
    if not getattr(args, "command", None):
        _print_overview()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
