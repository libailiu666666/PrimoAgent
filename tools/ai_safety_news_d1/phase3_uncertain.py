"""第三阶段（P1）：重新挖掘 53 条 uncertain 候选事件（优先 30 股股票池内 44 条）。

目标与约束：
  - 完整保留原始 Gold 数据与旧审核结论，绝不自动将 uncertain 提升为正式 Gold；
  - 对 53 条 uncertain 候选按 10 类未纳入原因重新归类统计；
  - 通过本地 AIID reports.csv（7,814 篇）、Stage0 缓存及合规免费直连/Wayback Machine 存档补充独立新证据；
  - 区分真实事件（incident）、潜在危险（hazard）和未经证实的指控（unconfirmed_allegation）；
  - 输出 uncertain_recovery_candidates.jsonl 与 D1_UNCERTAIN_RECOVERY_REPORT.md。
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.common import (
    D1_CANDIDATES,
    D1_REPORTS,
    FINAL_V4_DIR,
    GOLD_DIR,
    RAW_STAGE0_DIR,
    PoliteHttpFetcher,
    canonicalize_url,
    ensure_d1_dirs,
    extract_domain,
    load_universe_ohlcv_summary,
    parse_timestamp_strict,
    sha256_text,
    utc_now_iso,
)
from tools.ai_safety_news_d1.phase2_recover_gold import (
    _extract_best_pub_from_metadata,
    _load_local_aiid_reports,
    _load_local_article_checks,
    _query_wayback_snapshot,
)


def _classify_uncertain_reason(code: str, note: str) -> str:
    """将 Gold v1 审阅原因代码与审阅说明映射为 D1 标准 10 类未纳入原因。"""
    c = (code or "").lower()
    n = (note or "").lower()
    if any(k in c for k in ("no_ai", "ai_engagement", "ai_failure", "manual_control", "investigation_is_not")):
        return "AI参与证据不足"
    if any(k in c for k in ("anonymous", "optin", "allegation")) or "指控" in n or "匿名" in n:
        return "未确认的指控"
    if any(k in c for k in ("duplicate", "not_new_event", "followup_not_new", "employment_story", "continuing_recall")):
        return "事件边界不明确"
    if any(k in c for k in ("mapping",)):
        return "企业归因不明确"
    if any(k in c for k in ("unavailable", "blocked", "paywall")):
        return "原始网页无法访问"
    if any(k in c for k in ("first_", "earlier_", "cross_day", "cross_month", "cross_year", "intraday", "september", "wrong_publication", "revised_primary", "version_gap", "later_update")):
        return "无法确认首次公开时间"
    if "二手" in n or "secondary" in c or "summary" in c:
        return "只有二手报道"
    return "历史证据不足"


def _classify_claim_nature(row: Dict[str, Any]) -> str:
    """区分真实事件（incident_candidate）、潜在危险（hazard_candidate）与未经证实的指控（unconfirmed_allegation）。"""
    c = str(row.get("decision_reason_code") or "").lower()
    n = str(row.get("review_note_not_historical_feature") or "").lower()
    title = str(row.get("original_stage0_title_audit_only") or "").lower()
    if any(k in c for k in ("unconfirmed", "anonymous", "investigation", "allegation", "no_ai_proof")) or any(
        w in n for w in ("指控", "未证实", "调查中", "声称", "尚未确认")
    ):
        return "unconfirmed_allegation"
    if any(w in title for w in ("vulnerability", "bug", "flaw", "risk", "hazard", "could", "prompt")) or any(
        w in n for w in ("隐患", "hazard", "潜在")
    ):
        return "hazard_candidate"
    return "incident_candidate"


def run_phase3_uncertain() -> Dict[str, Any]:
    ensure_d1_dirs()
    universe = load_universe_ohlcv_summary()
    candidate_reviews = json.loads((GOLD_DIR / "candidate_reviews.json").read_text(encoding="utf-8"))
    stage0_pit = json.loads((FINAL_V4_DIR / "pit_usable_candidates.json").read_text(encoding="utf-8"))
    pit_by_num = {i + 1: item for i, item in enumerate(stage0_pit)}

    aiid_by_id, aiid_by_url = _load_local_aiid_reports()
    local_checks = _load_local_article_checks()
    # 建立 AIID incident_id -> reports 列表索引（借助 raw/aiid/incidents.csv）
    inc_to_reports: Dict[str, List[str]] = {}
    inc_csv = RAW_STAGE0_DIR / "aiid" / "incidents.csv"
    if inc_csv.exists():
        idf = pd.read_csv(inc_csv, usecols=["incident_id", "reports"], low_memory=False)
        for rec in idf.to_dict(orient="records"):
            iid = str(rec.get("incident_id") or "").strip()
            rstr = str(rec.get("reports") or "")
            rids = [x.strip() for x in rstr.strip("[]").split(",") if x.strip()]
            if iid and rids:
                inc_to_reports[iid] = rids

    uncertain = [r for r in candidate_reviews if r.get("event_status") == "uncertain"]
    fetcher = PoliteHttpFetcher(min_domain_interval_sec=0.6, timeout_sec=12.0, max_retries=1)

    reason_counter = Counter()
    nature_counter = Counter()
    results: List[Dict[str, Any]] = []

    # 优先处理关联 30 股股票池的候选
    def _extract_tickers(r: Dict[str, Any]) -> List[str]:
        tks = []
        for t in (r.get("corrected_ticker_candidates") or []):
            if t and str(t).upper() not in tks:
                tks.append(str(t).upper())
        pit_row = pit_by_num.get(r.get("candidate_number"), {})
        if pit_row.get("ticker") and str(pit_row["ticker"]).upper() not in tks:
            tks.append(str(pit_row["ticker"]).upper())
        return tks

    ordered = sorted(
        uncertain,
        key=lambda r: (0 if any(t in universe for t in _extract_tickers(r)) else 1, r.get("candidate_number") or 999),
    )

    for r in ordered:
        cnum = r.get("candidate_number")
        pit_row = pit_by_num.get(cnum, {})
        tickers = _extract_tickers(r)
        in_univ_tickers = [t for t in tickers if t in universe]
        in_universe = len(in_univ_tickers) > 0

        reason_code = str(r.get("decision_reason_code") or "unspecified")
        note = str(r.get("review_note_not_historical_feature") or "")
        reason_cat = _classify_uncertain_reason(reason_code, note)
        claim_nature = _classify_claim_nature(r)
        reason_counter[reason_cat] += 1
        nature_counter[claim_nature] += 1

        orig_url = str(r.get("original_source_url") or pit_row.get("original_report_url") or pit_row.get("source_url") or "").strip()
        orig_cu = canonicalize_url(orig_url)
        target_date = str(pit_row.get("known_at") or r.get("occurred_at_corrected") or "")[:10]

        new_evidences: List[Dict[str, Any]] = []
        seen_urls = set()

        def _add_ev(ev_dict: Dict[str, Any]):
            cu = canonicalize_url(ev_dict.get("url"))
            if cu and cu in seen_urls:
                return
            if cu:
                seen_urls.add(cu)
            new_evidences.append(ev_dict)

        # 1. 从本地 AIID incidents -> reports.csv 挖掘同一事件下所有独立原始报道（特别寻找更早的首发报道或完整正文）
        aiid_ids = set()
        if str(r.get("source") or "").upper() == "AIID" and r.get("source_event_id"):
            aiid_ids.add(str(r["source_event_id"]))
        for aid in (pit_row.get("aiid_ids") or []):
            aiid_ids.add(str(aid))

        matched_rids = []
        for aid in aiid_ids:
            matched_rids.extend(inc_to_reports.get(aid, []))
        for rpt in (pit_row.get("source_reports") or []):
            if isinstance(rpt, dict) and rpt.get("source_report_id"):
                matched_rids.append(str(rpt["source_report_id"]))

        for rid in list(dict.fromkeys(matched_rids))[:8]:
            arow = aiid_by_id.get(rid)
            if not arow:
                continue
            txt = str(arow.get("text") or "").strip()
            u = str(arow.get("url") or "").strip()
            if len(txt) < 150 or not u:
                continue
            dp = str(arow.get("date_published") or "").strip()[:10]
            _add_ev(
                {
                    "evidence_channel": "local_aiid_reports_csv",
                    "report_id": rid,
                    "url": u,
                    "domain": extract_domain(u),
                    "title": str(arow.get("title") or "").strip(),
                    "published_date": dp or None,
                    "text_length": len(txt),
                    "excerpt": txt[:320],
                    "content_sha256": sha256_text(txt),
                    "is_earlier_than_stage0": bool(dp and target_date and dp < target_date),
                    "is_different_url_from_original": canonicalize_url(u) != orig_cu,
                }
            )

        # 2. 对因网页不可访问 / 版本缺失 / 首日存档缺口而入 uncertain 的池内候选，查询 Wayback Machine 历史存档
        needs_archive = reason_cat in ("原始网页无法访问", "无法确认首次公开时间", "历史证据不足")
        wayback_checked = False
        if in_universe and needs_archive and orig_url.startswith(("http://", "https://")) and len(target_date) == 10:
            wayback_checked = True
            wb = _query_wayback_snapshot(fetcher, orig_url, target_date)
            if wb and wb.get("archive_found"):
                wb_txt = str(wb.get("text") or "").strip()
                meta_p, meta_pr = _extract_best_pub_from_metadata(wb.get("published_candidates"))
                _add_ev(
                    {
                        "evidence_channel": "wayback_machine_archive",
                        "url": orig_url,
                        "archive_url": wb.get("archive_url"),
                        "archive_timestamp": wb.get("archive_timestamp"),
                        "domain": extract_domain(orig_url),
                        "title": str(wb.get("title") or "").strip(),
                        "published_date": meta_p[:10] if isinstance(meta_p, str) and len(meta_p) >= 10 else None,
                        "published_precision": meta_pr,
                        "text_length": len(wb_txt),
                        "excerpt": wb_txt[:320],
                        "content_sha256": wb.get("content_sha256"),
                        "fetch_ok": bool(wb.get("fetch_ok") and len(wb_txt) >= 200 and not wb.get("blocked_reason")),
                    }
                )

        # 3. 评估是否具备人工重新审核的条件（绝不自动提升为正式 Gold）
        has_wayback_full = any(
            ev.get("evidence_channel") == "wayback_machine_archive" and ev.get("fetch_ok") for ev in new_evidences
        )
        has_alt_earlier_or_new_report = any(
            ev.get("evidence_channel") == "local_aiid_reports_csv"
            and (ev.get("is_earlier_than_stage0") or ev.get("is_different_url_from_original"))
            for ev in new_evidences
        )
        re_review_eligible = False
        re_review_basis = []
        if has_wayback_full:
            re_review_eligible = True
            re_review_basis.append("获取了目标公开日期附近的 Wayback Machine 历史网页正文存档，可核验初始版本")
        if has_alt_earlier_or_new_report:
            re_review_eligible = True
            re_review_basis.append("从本地 AIID 同期报道库发现额外独立报道或更早披露线索，可供人工复核首次公开日与 AI 参与事实")
        if reason_cat in ("AI参与证据不足", "未确认的指控") and not re_review_basis:
            re_review_basis.append("仍缺少原始同期确认 AI 参与的独立一手证据，维持 uncertain")

        record = {
            "candidate_number": cnum,
            "event_id": r.get("event_id"),
            "tickers": tickers,
            "in_universe_30": in_universe,
            "in_universe_tickers": in_univ_tickers,
            "original_gold_status": "uncertain",
            "auto_promoted_to_gold": False,
            "claim_nature": claim_nature,
            "old_reason_code": reason_code,
            "reason_category": reason_cat,
            "old_review_note_audit_only": note,
            "stage0_known_at": target_date or None,
            "original_source_url": orig_url,
            "wayback_checked": wayback_checked,
            "new_evidence_count": len(new_evidences),
            "new_evidences": new_evidences,
            "re_review_eligible": re_review_eligible,
            "re_review_basis": re_review_basis,
            "pit_warning": "后续资料确认的事实不得提前回填至初始日期；所有重新审核必须由人工二次确认。",
            "checked_at": utc_now_iso(),
        }
        results.append(record)

    # 写出 uncertain_recovery_candidates.jsonl
    out_jsonl = D1_CANDIDATES / "uncertain_recovery_candidates.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for rec in results:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    total_unc = len(results)
    in_univ_unc = [x for x in results if x["in_universe_30"]]
    with_new_ev = [x for x in results if x["new_evidence_count"] > 0]
    total_new_ev_items = sum(x["new_evidence_count"] for x in results)
    re_review_list = [x for x in results if x["re_review_eligible"]]
    in_univ_re_review = [x for x in in_univ_unc if x["re_review_eligible"]]

    md: List[str] = [
        "# D1 第三阶段：53 条 Uncertain 候选事件重新调查报告",
        "",
        f"- 生成时间（UTC）：`{utc_now_iso()}`",
        "- 原则声明：原始 Gold 数据与旧审核结论完整保留；**本阶段未自动将任何 uncertain 提升为正式 Gold**。",
        "",
        "## 1. 总体统计",
        "",
        "| 指标 | 全部 uncertain | 股票池内 uncertain |",
        "|---|---:|---:|",
        f"| uncertain 原始数量 | {total_unc} | {len(in_univ_unc)} |",
        f"| 获得新增独立证据线索的候选数 | {len(with_new_ev)} | {sum(1 for x in in_univ_unc if x['new_evidence_count'] > 0)} |",
        f"| 新增独立证据条目总数 | {total_new_ev_items} | {sum(x['new_evidence_count'] for x in in_univ_unc)} |",
        f"| 具备人工重新审核条件的数量 | {len(re_review_list)} | {len(in_univ_re_review)} |",
        "",
        "## 2. 未纳入 Gold 原因分类统计",
        "",
        "| 未纳入原因类别 | 候选数 |",
        "|---|---:|",
    ]
    for k, v in reason_counter.most_common():
        md.append(f"| {k} | {v} |")

    md.extend(
        [
            "",
            "## 3. 事件性质区分",
            "",
            "| 事件性质 | 候选数 |",
            "|---|---:|",
        ]
    )
    for k, v in nature_counter.most_common():
        md.append(f"| `{k}` | {v} |")

    md.extend(
        [
            "",
            "## 4. 具备重新审核条件的候选明细（优先股票池内）",
            "",
            "| 候选号 | 标的 | 池内 | 原原因分类 | 事件性质 | 新增证据数 | 复核依据摘要 |",
            "|---:|---|:---:|---|---|---:|---|",
        ]
    )
    for rec in re_review_list:
        tks = ", ".join(rec["tickers"]) or "-"
        basis = "; ".join(rec["re_review_basis"]).replace("|", " ")
        md.append(
            f"| #{rec['candidate_number']} | `{tks}` | {'是' if rec['in_universe_30'] else '否'} | "
            f"{rec['reason_category']} | `{rec['claim_nature']}` | {rec['new_evidence_count']} | {basis} |"
        )

    (D1_REPORTS / "D1_UNCERTAIN_RECOVERY_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    return {
        "uncertain_total": total_unc,
        "uncertain_in_universe": len(in_univ_unc),
        "candidates_with_new_evidence": len(with_new_ev),
        "new_evidence_items_total": total_new_ev_items,
        "re_review_eligible_total": len(re_review_list),
        "re_review_eligible_in_universe": len(in_univ_re_review),
        "reason_distribution": dict(reason_counter),
        "claim_nature_distribution": dict(nature_counter),
        "http_stats": fetcher.stats,
    }


if __name__ == "__main__":
    print(json.dumps(run_phase3_uncertain(), ensure_ascii=False, indent=2))
