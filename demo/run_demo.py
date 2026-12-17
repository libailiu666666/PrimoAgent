#!/usr/bin/env python
"""FinSentinel 一键离线演示。

读取 demo/data/ 下的冻结样例（样例 Passport、回放案例、P3/P5B results.csv、
精选图表、冻结 LLM 结果），在终端打印五个功能域摘要，并生成静态展示页
demo/index.html（无需服务器，浏览器直接打开）。

默认无 API key、无付费模型、不依赖 1.7GB 原始数据；全部内容来自已有真实结果。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
FROZEN = DATA / "frozen_results.json"
PASSPORTS_DIR = DATA / "passports"
REPLAY_DIR = DATA / "replay"
FIGURES_DIR = DATA / "figures"
OUT_HTML = ROOT / "index.html"


def _load_json(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt_pct(x: float) -> str:
    return f"{x * 100:+.2f}%"


def _html_escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


def _collect_figures() -> list[tuple[str, str]]:
    """返回 (标题, 相对路径) 列表，按文件名排序。"""
    if not FIGURES_DIR.exists():
        return []
    mapping = {
        "p3_fig1": "P3 八策略净值", "p3_fig2": "P3 W0/W3 回撤",
        "p3_fig3": "P3 收益 vs 成本", "p3_fig4": "P3 逐 fold 收益",
        "p3_fig5": "P3 W2/W3 权重·regime", "p3_fig6": "P3 换手成本",
        "p5b_fig1": "P5B 十策略净值", "p5b_fig2": "P5B 回撤",
        "p5b_fig3": "P5B 收益-波动散点", "p5b_fig4": "P5B 换手成本",
        "p5b_fig5": "P5B 暴露 vs 实现波动", "p5b_fig6": "P5B 逐 fold Sharpe",
    }
    out = []
    for png in sorted(FIGURES_DIR.glob("*.png")):
        stem = png.stem
        title = mapping.get(stem, stem.replace("_", " ").title())
        out.append((title, f"data/figures/{png.name}"))
    return out


def _print_summary() -> None:
    fr = _load_json(FROZEN)
    if fr is None:
        print("[错误] 未找到 demo/data/frozen_results.json")
        return
    llm = fr["llm_news"]
    p3 = fr["deterministic_p3"]["strategies"]
    p5b = fr["deterministic_p5b"]["strategies"]

    print("=" * 78)
    print("FinSentinel 离线演示 —— 五个功能域")
    print("=" * 78)

    print("\n[A] 金融数据与市场分析 —— PIT 历史数据 + 专家 + 融合（确定性，离线）")
    print("    入口：python finsentinel.py research（需完整冻结输入，详见 REPRODUCTION）")

    print("\n[B] 多专家协作与风险管理 —— 专家 + R0/R1/R2/R3/Fixed（确定性，离线）")
    print(f"    十策略 Sharpe 最佳：b1_r1={p5b['b1_r1']['sharpe']:.3f}，回撤 −{abs(p5b['b1_r1']['max_dd']):.4f}")
    print(f"    十策略累计收益最佳：b1_r0/b1_r2={_fmt_pct(p5b['b1_r0']['return'])}")

    print("\n[C] 金融新闻风险感知 —— 历史回放（非实时模型推理，独立轨道）")
    print(f"    严格主指标：N0 {llm['strict_correct_completion']['N0']} / "
          f"N1 {llm['strict_correct_completion']['N1']} / "
          f"N2 {llm['strict_correct_completion']['N2']} / "
          f"N3 {llm['strict_correct_completion']['N3']}")
    print(f"    N3−N2 点估计 {llm['n3_vs_n2']['point_estimate_pp']}pp，McNemar p={llm['n3_vs_n2']['mcnemar_exact_p']}")

    print("\n[D] 决策与证据审计 / Decision Passport —— 逐笔可追溯")
    n_passports = 0
    for pf in PASSPORTS_DIR.glob("*.json") if PASSPORTS_DIR.exists() else []:
        d = _load_json(pf)
        n_passports += len(d) if isinstance(d, list) else 1
    print(f"    样例 Passport 文件 {len(list(PASSPORTS_DIR.glob('*.json')) if PASSPORTS_DIR.exists() else [])} 份"
          f"（完整冻结集 3510 份见 manifest）")

    print("\n[E] 研究成果 —— 冻结正负结果（诚实呈现）")
    print(f"    确定性主线：b1 等权30 {_fmt_pct(p3['b1_equal_weight_30']['return'])} / "
          f"Sharpe {p3['b1_equal_weight_30']['sharpe']:.3f}")
    print("    动态权重 w1/w2/w3 相对等权无正增量；LLM 审计角色无已实现增量——均如实报告")

    print("\n静态展示页已生成：demo/index.html（浏览器直接打开，无需服务器）")


def _render_html() -> str:
    fr = _load_json(FROZEN) or {}
    llm = fr.get("llm_news", {})
    p3 = fr.get("deterministic_p3", {}).get("strategies", {})
    p5b = fr.get("deterministic_p5b", {}).get("strategies", {})
    ablation = fr.get("ablation", {}).get("items", [])
    limits = fr.get("limitations", [])

    figures = _collect_figures()

    def table(rows: list[tuple[str, str, str, str]], headers=("策略", "累计收益", "Sharpe", "最大回撤")):
        th = "".join(f"<th>{h}</th>" for h in headers)
        trs = "".join(f"<tr><td>{_html_escape(r[0])}</td><td>{r[1]}</td>"
                      f"<td>{r[2]}</td><td>{r[3]}</td></tr>" for r in rows)
        return f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>"

    p3_rows = [(k, _fmt_pct(v["return"]), f"{v['sharpe']:.3f}", f"{v['max_dd']:.4f}") for k, v in p3.items()]
    p5b_rows = [(k, _fmt_pct(v["return"]), f"{v['sharpe']:.3f}", f"{v['max_dd']:.4f}") for k, v in p5b.items()]

    llm_rows = []
    for arm in ("N0", "N1", "N2", "N3"):
        llm_rows.append((arm, llm["strict_correct_completion"][arm],
                         f"{llm['event_macro_f1_value_layer'][arm]:.4f}",
                         f"{llm['risk_macro_f1_value_layer'][arm]:.4f}"))

    fig_cards = "".join(
        f'<figure><img src="{_html_escape(src)}" alt="{_html_escape(title)}">'
        f'<figcaption>{_html_escape(title)}</figcaption></figure>'
        for title, src in figures
    ) if figures else "<p class='muted'>（图表未随附，完整图集见完整仓库 output/…/figures/）</p>"

    ablation_li = "".join(f"<li>{_html_escape(x)}</li>" for x in ablation)
    limits_li = "".join(f"<li>{_html_escape(x)}</li>" for x in limits)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FinSentinel 系统展示</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         max-width: 1080px; margin: 2rem auto; padding: 0 1.25rem; line-height: 1.6; color: #1a1a1a; }}
  h1 {{ border-bottom: 3px solid #2563eb; padding-bottom: .5rem; }}
  h2 {{ margin-top: 2.5rem; color: #1e3a8a; }}
  h3 {{ color: #334155; }}
  table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; font-size: .9rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: .4rem .6rem; text-align: right; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ background: #eff6ff; }}
  figure {{ margin: 1rem 0; text-align: center; }}
  img {{ max-width: 100%; border: 1px solid #e2e8f0; border-radius: 6px; }}
  figcaption {{ font-size: .85rem; color: #64748b; margin-top: .3rem; }}
  .banner {{ background: #fef3c7; border: 1px solid #f59e0b; border-radius: 6px; padding: .8rem 1rem; margin: 1rem 0; }}
  .note {{ background: #f1f5f9; border-left: 4px solid #64748b; padding: .8rem 1rem; margin: 1rem 0; }}
  .muted {{ color: #64748b; }}
  code {{ background: #f1f5f9; padding: .1rem .35rem; border-radius: 4px; }}
</style>
</head>
<body>
<h1>FinSentinel 系统展示</h1>
<p>多智能体协同的金融决策研究与可信评测系统 —— 本页由 <code>demo/run_demo.py</code> 从冻结结果生成，全部内容为已有真实结果，无虚构数据。</p>

<div class="banner"><strong>历史回放标注：</strong>功能域 C（金融新闻风险感知）展示的是已完成的 P7B 新闻理解实验的冻结结果，是「历史回放」，非实时模型推理；该轨道为独立实验轨道，未并入组合决策，不构成实时融合。</div>

<h2>A · 金融数据与市场分析</h2>
<p>PIT（Point-in-Time）历史数据访问层 + 结构化专家信号（Technical / Fundamental）+ 动态权重融合（W0 等权 / W1 静态 / W2 滚动 / W3 状态感知）。历史模式强制断网，无实时数据与外部 LLM。</p>

<h2>B · 多专家协作与风险管理</h2>
<p>Technical / Fundamental 双专家协作，经融合层与风险优化（R0 原始 / R1 波动率目标 / R2 换手控制 / R3 联合 / Fixed 固定暴露）产出最终组合。</p>
<h3>P5B 十策略 @10bps（历史区间）</h3>
{table(p5b_rows)}

<h2>C · 金融新闻风险感知（历史回放）</h2>
<p>P7B 四臂新闻理解实验：N0 规则基线 / N1 单轮分析 / N2 自审 / N3 独立审计，Codex 五字段契约（文章主体/事件类型/风险类别/目标关系/影响方向）。</p>
<h3>LLM 严格主指标（政策正确完成率，48 自然样本）</h3>
<table><thead><tr><th>臂</th><th>严格正确</th><th>事件 Macro-F1</th><th>风险 Macro-F1</th></tr></thead>
<tbody>{''.join(f'<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td></tr>' for r in llm_rows)}</tbody></table>
<p class="note">N3−N2 点估计 +{llm['n3_vs_n2']['point_estimate_pp']}pp，精确 McNemar p={llm['n3_vs_n2']['mcnemar_exact_p']}，95% 保守区间
[{llm['n3_vs_n2']['ci_95_conservative_pp'][0]}, {llm['n3_vs_n2']['ci_95_conservative_pp'][1]}]pp —— <strong>未确证独立审计优于自审</strong>。
修订闭环 {llm['revision_closure']['illegal_revisions']} 次非法 / {llm['revision_closure']['effective_revisions']} 次有效，未被真实模型行为实证。</p>

<h2>D · 决策与证据审计 / Decision Passport</h2>
<p>每份 Passport = 不可变 <code>decision_body</code>（T 收盘冻结）+ 事后追加 <code>execution</code>（T+1 开盘成交），逐笔 fill + 约束校验（因果顺序/非负权重/无杠杆/现金安全/标的在池）。完整冻结集 3510 份。</p>

<h2>E · 研究成果（正负结果同等报告）</h2>
<h3>确定性主线 P3 八策略 @10bps</h3>
{table(p3_rows)}
<h3>已核验的负向/中性结果</h3>
<ul>{ablation_li}</ul>

<h2>图表（精选）</h2>
{fig_cards}

<h2>关键限制</h2>
<ul>{limits_li}</ul>

<p class="muted">本页数据来源：<code>demo/data/frozen_results.json</code> 及冻结产物 <code>results.csv</code>/<code>manifest.json</code>。所有结果为历史区间描述性结论，不构成未来收益承诺。复现与背景见交付包 <code>docs/</code> 与 <code>README.md</code>。</p>
</body>
</html>
"""


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    _print_summary()
    html = _render_html()
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"\n静态展示页已写入：{OUT_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
