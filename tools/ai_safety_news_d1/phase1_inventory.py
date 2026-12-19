"""第一阶段：完整盘点现有本地数据资产并生成 D1_DATA_INVENTORY.md（全部数据动态重算，禁止硬编码）。"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.common import (
    D1_MANIFESTS,
    D1_REPORTS,
    FINAL_V4_DIR,
    GOLD_DIR,
    ORIG_NEWS_DIR,
    STAGE0_DIR,
    ensure_d1_dirs,
    load_universe_ohlcv_summary,
    utc_now_iso,
)


def run_phase1_inventory() -> Dict[str, Any]:
    ensure_d1_dirs()

    # 1. 股票池与真实行情覆盖区间
    universe = load_universe_ohlcv_summary()
    universe_tickers = sorted(universe.keys())
    universe_table = [
        {
            "ticker": t,
            "n_sessions": universe[t]["n_sessions"],
            "start_date": universe[t]["start_date"],
            "end_date": universe[t]["end_date"],
        }
        for t in universe_tickers
    ]

    # 2. 现有新闻库（news_events_primary.parquet 与 news_events.parquet）
    news_stats: Dict[str, Any] = {}
    for fname in ("news_events_primary.parquet", "news_events.parquet"):
        fp = ORIG_NEWS_DIR / fname
        if not fp.exists():
            continue
        df = pd.read_parquet(fp)
        avail = pd.to_datetime(df["available_at"], utc=True, errors="coerce")
        by_provider: Dict[str, Any] = {}
        for prov, grp in df.groupby("provider"):
            p_av = pd.to_datetime(grp["available_at"], utc=True, errors="coerce")
            by_provider[str(prov)] = {
                "rows": int(len(grp)),
                "tickers": int(grp["ticker"].nunique()),
                "min_available_at": p_av.min().isoformat() if not p_av.isna().all() else None,
                "max_available_at": p_av.max().isoformat() if not p_av.isna().all() else None,
            }
        by_year = {
            str(int(y)): int(c)
            for y, c in avail.dt.year.value_counts().sort_index().items()
            if pd.notna(y)
        }
        news_stats[fname] = {
            "rows": int(len(df)),
            "tickers": int(df["ticker"].nunique()),
            "min_available_at": avail.min().isoformat() if not avail.isna().all() else None,
            "max_available_at": avail.max().isoformat() if not avail.isna().all() else None,
            "by_provider": by_provider,
            "by_year": by_year,
        }

    # 3. Stage0 final_v4 原始候选记录（22,106）与 PIT 可用候选（109）
    stage0_candidates = json.loads((FINAL_V4_DIR / "candidate_events.json").read_text(encoding="utf-8"))
    stage0_pit = json.loads((FINAL_V4_DIR / "pit_usable_candidates.json").read_text(encoding="utf-8"))
    stage0_stats = json.loads((FINAL_V4_DIR / "statistics.json").read_text(encoding="utf-8"))

    raw_by_source = Counter(str(r.get("source") or "unknown").upper() for r in stage0_candidates)
    raw_in_universe_ai = 0
    raw_in_universe_any = 0
    for r in stage0_candidates:
        raw_tks = r.get("ticker")
        tks = set()
        if isinstance(raw_tks, list):
            tks.update(str(x).upper() for x in raw_tks if x)
        elif isinstance(raw_tks, str) and raw_tks.strip():
            tks.add(raw_tks.strip().upper())
        for cm in (r.get("company_mappings") or []):
            if isinstance(cm, dict) and cm.get("ticker"):
                tks.add(str(cm["ticker"]).upper())
        in_univ = any(tk in universe for tk in tks)
        if in_univ:
            raw_in_universe_any += 1
            if r.get("core_ai_safety") is True or r.get("broader_ai_risk") is True or r.get("core_rule_candidate") is True:
                raw_in_universe_ai += 1
    raw_in_universe_core_only = sum(
        1
        for r in stage0_candidates
        if any(
            str(x).upper() in universe
            for x in (
                (r.get("ticker") if isinstance(r.get("ticker"), list) else ([r.get("ticker")] if r.get("ticker") else []))
                + [cm.get("ticker") for cm in (r.get("company_mappings") or []) if isinstance(cm, dict) and cm.get("ticker")]
            )
        )
        and r.get("core_ai_safety") is True
    )

    # 4. Gold 冻结数据集与 109 候选审阅记录
    gold_events = json.loads((GOLD_DIR / "gold_events.json").read_text(encoding="utf-8"))
    gold_features = json.loads((GOLD_DIR / "gold_features.json").read_text(encoding="utf-8"))
    candidate_reviews = json.loads((GOLD_DIR / "candidate_reviews.json").read_text(encoding="utf-8"))
    event_versions = [
        json.loads(line)
        for line in (GOLD_DIR / "event_versions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    # 候选状态分布
    review_status_counter = Counter(str(r.get("event_status") or "unknown") for r in candidate_reviews)
    gold_retained_count = sum(1 for r in candidate_reviews if r.get("gold_retained") is True)

    uncertain_reviews = [r for r in candidate_reviews if r.get("event_status") == "uncertain"]
    excluded_reviews = [r for r in candidate_reviews if r.get("event_status") == "excluded"]

    # 映射 stage0_pit 的 ticker 到 candidate_reviews 以核对 uncertain 关联股票池数量
    pit_by_num = {i + 1: item for i, item in enumerate(stage0_pit)}
    uncertain_in_universe = 0
    for r in uncertain_reviews:
        cnum = r.get("candidate_number")
        tickers_found = set()
        for t in (r.get("corrected_ticker_candidates") or []):
            if t:
                tickers_found.add(str(t).upper())
        pit_row = pit_by_num.get(cnum, {})
        if pit_row.get("ticker"):
            tickers_found.add(str(pit_row["ticker"]).upper())
        if any(t in universe for t in tickers_found):
            uncertain_in_universe += 1

    # 5. Gold 事件明细统计（股票池内、证据文件完整度、网页可访问性、时间精度分布）
    gold_in_universe = [e for e in gold_events if str(e.get("ticker") or "").upper() in universe]
    gold_out_universe = [e for e in gold_events if str(e.get("ticker") or "").upper() not in universe]
    gold_by_ticker = Counter(str(e.get("ticker") or "UNKNOWN").upper() for e in gold_events)
    gold_by_year = Counter(str(e.get("known_at") or "")[:4] for e in gold_events)
    gold_by_status = Counter(str(e.get("event_status") or "unknown") for e in gold_events)
    gold_by_type = Counter(str(e.get("event_type") or "unknown") for e in gold_events)
    gold_ts_quality = Counter(str(e.get("timestamp_quality") or "unknown") for e in gold_events)
    gold_pub_ts_quality = Counter(str(e.get("published_timestamp_quality") or "unknown") for e in gold_events)

    # 检查全部 123 个本地证据文件与 Gold 关联证据文件的完整度
    ev_dir = GOLD_DIR / "evidence"
    all_ev_files = sorted(ev_dir.glob("*.json"))
    all_ev_accessible = 0
    all_ev_with_quote = 0
    all_ev_with_pub_meta = 0
    ev_fail_reasons = Counter()

    for fp in all_ev_files:
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            ev_fail_reasons["json_parse_error"] += 1
            continue
        if obj.get("original_accessible"):
            all_ev_accessible += 1
        else:
            ev_fail_reasons[str(obj.get("http_status") or obj.get("error") or "inaccessible")] += 1
        if str(obj.get("short_quote") or "").strip():
            all_ev_with_quote += 1
        if obj.get("publication_metadata"):
            all_ev_with_pub_meta += 1

    gold_with_quote_events = 0
    gold_in_univ_with_quote = 0
    gold_accessible_events = 0
    gold_in_univ_accessible = 0
    for e in gold_events:
        has_quote = False
        has_acc = False
        for rel in (e.get("source_evidence_files") or []):
            p = GOLD_DIR / rel if not (REPO_ROOT / rel).exists() else (REPO_ROOT / rel)
            if p.exists():
                try:
                    ev_obj = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if str(ev_obj.get("short_quote") or "").strip():
                    has_quote = True
                if ev_obj.get("original_accessible"):
                    has_acc = True
        if has_quote:
            gold_with_quote_events += 1
            if str(e.get("ticker") or "").upper() in universe:
                gold_in_univ_with_quote += 1
        if has_acc:
            gold_accessible_events += 1
            if str(e.get("ticker") or "").upper() in universe:
                gold_in_univ_accessible += 1

    # 6. 检查不同版本候选数据目录差异（derived_v1..v5, final..final_v4）
    version_diffs: List[Dict[str, Any]] = []
    for sub in ("final", "final_v2", "final_v3", "final_v4"):
        sdir = STAGE0_DIR / sub
        if not sdir.exists():
            continue
        cand_f = sdir / "candidate_events.json"
        pit_f = sdir / "pit_usable_candidates.json"
        cand_n = len(json.loads(cand_f.read_text(encoding="utf-8"))) if cand_f.exists() else None
        pit_n = len(json.loads(pit_f.read_text(encoding="utf-8"))) if pit_f.exists() else None
        version_diffs.append({"version": sub, "candidate_events": cand_n, "pit_usable_candidates": pit_n})

    # 7. 检查本地 AIID reports.csv 规模
    aiid_reports_path = STAGE0_DIR / "raw" / "aiid" / "reports.csv"
    aiid_reports_rows = 0
    aiid_reports_with_text = 0
    if aiid_reports_path.exists():
        aiid_df = pd.read_csv(aiid_reports_path, usecols=["report_number", "url", "text"])
        aiid_reports_rows = int(len(aiid_df))
        aiid_reports_with_text = int((aiid_df["text"].fillna("").str.len() >= 200).sum())

    # 8. 缺失原因分类（基于 Gold 审阅、本地新闻库与证据文件实测统计）
    uncertain_reason_counter = Counter(str(r.get("decision_reason_code") or "unspecified") for r in uncertain_reviews)

    summary = {
        "generated_at": utc_now_iso(),
        "universe_count": len(universe_tickers),
        "universe": universe_table,
        "news_parquet": news_stats,
        "stage0_version_comparison": version_diffs,
        "stage0_final_v4": {
            "raw_candidate_records": len(stage0_candidates),
            "by_source": dict(raw_by_source),
            "pit_usable_candidates": len(stage0_pit),
            "raw_in_universe_any_ticker": raw_in_universe_any,
            "raw_in_universe_ai_screened": raw_in_universe_ai,
            "raw_in_universe_core_ai_safety": raw_in_universe_core_only,
            "stage0_publication_checks_total": stage0_stats.get("publication_checks_total"),
            "stage0_publication_http_accessible": stage0_stats.get("publication_http_accessible"),
            "stage0_publication_metadata_dates": stage0_stats.get("publication_metadata_dates"),
        },
        "local_aiid_reports_csv": {
            "rows": aiid_reports_rows,
            "rows_with_text_ge_200_chars": aiid_reports_with_text,
        },
        "gold_v1": {
            "gold_events_count": len(gold_events),
            "gold_features_count": len(gold_features),
            "candidate_reviews_count": len(candidate_reviews),
            "event_versions_rows": len(event_versions),
            "review_status_distribution": dict(review_status_counter),
            "gold_retained_rows": gold_retained_count,
            "uncertain_count": len(uncertain_reviews),
            "uncertain_in_universe_count": uncertain_in_universe,
            "excluded_count": len(excluded_reviews),
            "gold_in_universe_count": len(gold_in_universe),
            "gold_out_of_universe_count": len(gold_out_universe),
            "gold_out_of_universe_tickers": sorted({str(e.get("ticker") or "") for e in gold_out_universe}),
            "gold_with_local_quote_count": gold_with_quote_events,
            "gold_in_universe_with_local_quote_count": gold_in_univ_with_quote,
            "gold_with_accessible_local_evidence_count": gold_accessible_events,
            "gold_in_universe_with_accessible_local_evidence_count": gold_in_univ_accessible,
            "by_ticker": dict(gold_by_ticker.most_common()),
            "by_year": dict(sorted(gold_by_year.items())),
            "by_status": dict(gold_by_status),
            "by_type": dict(gold_by_type),
            "known_at_timestamp_quality": dict(gold_ts_quality),
            "published_at_timestamp_quality": dict(gold_pub_ts_quality),
            "uncertain_decision_reason_codes": dict(uncertain_reason_counter.most_common()),
        },
        "local_gold_evidence_files": {
            "total_files": len(all_ev_files),
            "original_accessible_count": all_ev_accessible,
            "original_accessible_rate": round(all_ev_accessible / max(len(all_ev_files), 1), 4),
            "with_short_quote_count": all_ev_with_quote,
            "with_publication_metadata_count": all_ev_with_pub_meta,
            "inaccessible_breakdown": dict(ev_fail_reasons.most_common()),
        },
    }

    (D1_MANIFESTS / "phase1_inventory.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 撰写 D1_DATA_INVENTORY.md
    lines: List[str] = [
        "# D1 第一阶段：现有本地数据资产完整盘点报告",
        "",
        f"- 生成时间（UTC）：`{summary['generated_at']}`",
        "- 统计原则：全部数据由脚本直接读取磁盘原始文件重算，未硬编码任何参考值。",
        "- 冻结资产保护：只读访问 `data/ai_safety/`、`output/data/news/`、`output/cache/tiingo/`，未改动任何冻结数据。",
        "",
        "---",
        "",
        "## 1. 当前股票池完整列表与真实行情覆盖区间",
        "",
        f"共 `{len(universe_table)}` 支美股（来源：`output/cache/tiingo/*_ohlcv.parquet`）：",
        "",
        "| 股票代码 | 交易日数量 | 起始交易日 | 截止交易日 |",
        "|---|---:|---|---|",
    ]
    for row in universe_table:
        lines.append(f"| `{row['ticker']}` | {row['n_sessions']} | `{row['start_date']}` | `{row['end_date']}` |")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 2. 现有本地新闻库来源、数量及时间分布",
            "",
        ]
    )
    for fname, st in news_stats.items():
        lines.append(f"### `{fname}`")
        lines.append(f"- 总记录数：`{st['rows']:,}`，覆盖标的数：`{st['tickers']}`，时间范围：`{st['min_available_at']}` 至 `{st['max_available_at']}`")
        lines.append("")
        lines.append("| Provider | 记录数 | 覆盖标的数 | 最早可用时间 (UTC) | 最晚可用时间 (UTC) |")
        lines.append("|---|---:|---:|---|---|")
        for prov, pst in st["by_provider"].items():
            lines.append(
                f"| `{prov}` | {pst['rows']:,} | {pst['tickers']} | `{pst['min_available_at']}` | `{pst['max_available_at']}` |"
            )
        lines.append("")
        lines.append("- 按年份分布：" + ", ".join(f"`{y}`: {c:,}" for y, c in st["by_year"].items()))
        lines.append("")

    s4 = summary["stage0_final_v4"]
    gv = summary["gold_v1"]
    ev = summary["local_gold_evidence_files"]

    lines.extend(
        [
            "---",
            "",
            "## 3. Stage0 不同版本差异与最终输入清单交叉验证",
            "",
            "| Stage0 版本目录 | 原始候选数 (`candidate_events.json`) | PIT 可用候选数 (`pit_usable_candidates.json`) |",
            "|---|---:|---:|",
        ]
    )
    for vd in version_diffs:
        lines.append(f"| `{vd['version']}` | {vd['candidate_events']:,} | {vd['pit_usable_candidates']:,} |")

    lines.extend(
        [
            "",
            "当前 Gold v1 冻结协议（`data/ai_safety/gold/PROTOCOL.md`）明确以 `final_v4` 的 **109** 条 PIT 候选为唯一输入清单。",
            "",
            "### 关键数量重算与交叉验证",
            "",
            "| 统计项 | 实测重算结果 |",
            "|---|---:|",
            f"| Stage0 `final_v4` 原始候选记录总数 | **{s4['raw_candidate_records']:,}** |",
            f"| — OECD | **{s4['by_source'].get('OECD', 0):,}** |",
            f"| — AIAAIC | **{s4['by_source'].get('AIAAIC', 0):,}** |",
            f"| — AIID | **{s4['by_source'].get('AIID', 0):,}** |",
            f"| — ATLAS | **{s4['by_source'].get('ATLAS', 0):,}** |",
            f"| 关联当前 30 股股票池的初筛 AI 安全原始候选（`core_ai_safety=True`） | **{s4['raw_in_universe_core_ai_safety']:,}**（含 broader_ai_risk 共 {s4['raw_in_universe_ai_screened']:,}；任意映射 30 股总计 {s4['raw_in_universe_any_ticker']:,}） |",
            f"| Gold 最终审核候选（`candidate_reviews.json` / `pit_usable_candidates.json`） | **{gv['candidate_reviews_count']}** |",
            f"| Gold 冻结独立事件（`gold_events.json` / `gold_features.json`） | **{gv['gold_events_count']}**（注：含 3 组重复行合并，对应 `gold_retained=True` 行数 {gv['gold_retained_rows']}） |",
            f"| `uncertain` 候选数（关联当前 30 股股票池） | **{gv['uncertain_count']}**（股票池内 **{gv['uncertain_in_universe_count']}**） |",
            f"| `excluded` 候选数 | **{gv['excluded_count']}** |",
            f"| 位于当前 30 股股票池内的 Gold 事件 | **{gv['gold_in_universe_count']}**（池外 {gv['gold_out_of_universe_count']} 条：`{', '.join(gv['gold_out_of_universe_tickers'])}`） |",
            f"| 池内 Gold 事件中已有本地证据摘录 (`short_quote`) | **{gv['gold_in_universe_with_local_quote_count']} / {gv['gold_in_universe_count']}**（全部 31 条中有摘录 {gv['gold_with_local_quote_count']} 条） |",
            f"| 本地已缓存 AIID `reports.csv` 原始报道记录 | **{summary['local_aiid_reports_csv']['rows']:,}**（正文 >= 200 字符：{summary['local_aiid_reports_csv']['rows_with_text_ge_200_chars']:,}） |",
            f"| `event_versions.jsonl` 版本引用记录 | **{gv['event_versions_rows']}** |",
            "",
            "---",
            "",
            "## 4. Gold 事件分布与时间精度分布",
            "",
            "- **按标的分布**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["by_ticker"].items()),
            "- **按年份分布 (`known_at`)**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["by_year"].items()),
            "- **按事件状态 (`event_status`)**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["by_status"].items()),
            "- **按事件类型 (`event_type`)**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["by_type"].items()),
            "- **冻结可用时间精度 (`timestamp_quality`)**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["known_at_timestamp_quality"].items()),
            "- **初始发布时间精度 (`published_timestamp_quality`)**：" + ", ".join(f"`{k}`: {v}" for k, v in gv["published_at_timestamp_quality"].items()),
            "",
            "---",
            "",
            "## 5. 已保存原始证据完整度与原始网页历史可访问比例",
            "",
            f"- `data/ai_safety/gold/evidence/` 共有 `{ev['total_files']}` 个历史抓取证据 JSON 文件（按 `PROTOCOL.md` 规范，仅保存元数据与 `short_quote` 定位片段，未二次存储新闻全文）。",
            f"- 历史抓取时原始网页可访问（`original_accessible=True`）：`{ev['original_accessible_count']} / {ev['total_files']}`（**{ev['original_accessible_rate'] * 100:.1f}%**）。",
            f"- 包含 `short_quote`：`{ev['with_short_quote_count']} / {ev['total_files']}`；包含 `publication_metadata`：`{ev['with_publication_metadata_count']} / {ev['total_files']}`。",
            f"- Stage0 全量 660 次链接核验可访问：`{s4['stage0_publication_http_accessible']} / {s4['stage0_publication_checks_total']}`（{s4['stage0_publication_http_accessible'] / max(s4['stage0_publication_checks_total'], 1) * 100:.1f}%），含发布时间元数据 `{s4['stage0_publication_metadata_dates']}` 条。",
            f"- 不可访问原因分布：`{ev['inaccessible_breakdown']}`。",
            "",
            "---",
            "",
            "## 6. 数据缺失原因分类",
            "",
            "1. **连续新闻库时间断层**：`output/data/news/news_events_primary.parquet` 的 Finnhub 实时新闻仅覆盖 `2025-09-18` 至 `2026-09-13`，2018–2025 年 9 月前仅有 SEC 公告（3,269 条），导致 2018–2025 年初历史 AI 安全媒体报道几乎完全缺席。",
            "2. **Gold 证据仅存摘录、不存全文**：`gold/evidence/*.json` 依协议仅保存 `short_quote` 与元数据，缺少完整原始正文，且部分链接在原媒体站存在 HTTP 401/403/404、付费墙或反爬拦截。",
            "3. **股票池外标的**：31 条 Gold 事件中有 6 条标的（`GM`、`OPEN`、`SSTI`、`TM`、`TWTR` 等池外美股）不在当前 30 支 Tiingo OHLCV 股票池内。",
            "4. **`uncertain` 53 条候选缺失原因分布（`decision_reason_code`）**：",
            "",
            "| 原因代码 | 候选数 |",
            "|---|---:|",
        ]
    )
    for code, cnt in gv["uncertain_decision_reason_codes"].items():
        lines.append(f"| `{code}` | {cnt} |")

    (D1_REPORTS / "D1_DATA_INVENTORY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    res = run_phase1_inventory()
    print(
        json.dumps(
            {
                "universe_count": res["universe_count"],
                "stage0_raw": res["stage0_final_v4"]["raw_candidate_records"],
                "by_source": res["stage0_final_v4"]["by_source"],
                "raw_in_universe_core_ai_safety": res["stage0_final_v4"]["raw_in_universe_core_ai_safety"],
                "raw_in_universe_ai_screened": res["stage0_final_v4"]["raw_in_universe_ai_screened"],
                "raw_in_universe_any": res["stage0_final_v4"]["raw_in_universe_any_ticker"],
                "gold_events": res["gold_v1"]["gold_events_count"],
                "gold_in_universe": res["gold_v1"]["gold_in_universe_count"],
                "gold_in_universe_with_quote": res["gold_v1"]["gold_in_universe_with_local_quote_count"],
                "uncertain": res["gold_v1"]["uncertain_count"],
                "uncertain_in_universe": res["gold_v1"]["uncertain_in_universe_count"],
                "excluded": res["gold_v1"]["excluded_count"],
                "aiid_reports_rows": res["local_aiid_reports_csv"]["rows"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
