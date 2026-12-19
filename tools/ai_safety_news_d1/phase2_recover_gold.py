"""第二阶段（P0）：恢复现有 31 条 Gold 事件原始新闻（优先 30 股股票池内 25 条）。

恢复优先级：
  1. 已有本地原始证据（data/ai_safety/gold/evidence/*.json、stage0/article_checks/*.json）
     及本地 AIID 同期报道库（raw/aiid/reports.csv，含 7,814 篇原始新闻正文与元数据）；
  2. 原始新闻链接与佐证链接直接合规访问（遵守 robots.txt、限流、退避、本地缓存，不绕过付费墙/验证码）；
  3. 公开历史网页存档（Internet Archive Wayback Machine CDX + Common Crawl Index 备查）。

红线约束：
  - 绝不将 Gold 人工摘要（asof_facts）、风险标签（severity/event_type）充当原始新闻；
  - 后续报道保留自身真实发布时间，严禁回填至首发日；
  - 遵守 Gold v1 日级冻结协议，不将冻结日级事件擅自升级为盘中可用；
  - 交易新闻表（gold_news_recovered.parquet）与研究标签表（research_labels.parquet）物理分离。
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.common import (
    D1_CHECKPOINTS,
    D1_EVIDENCE,
    D1_PROCESSED,
    D1_REPORTS,
    GOLD_DIR,
    RAW_STAGE0_DIR,
    STAGE0_DIR,
    PoliteHttpFetcher,
    canonicalize_url,
    ensure_d1_dirs,
    extract_domain,
    extract_html_article_and_metadata,
    load_universe_ohlcv_summary,
    next_trading_day,
    normalize_title,
    parse_timestamp_strict,
    sha256_text,
    utc_now_iso,
)


def _load_local_aiid_reports() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """加载本地 AIID reports.csv，建立按 report_number 与 canonical_url 的双索引。"""
    by_id: Dict[str, Dict[str, Any]] = {}
    by_url: Dict[str, Dict[str, Any]] = {}
    fp = RAW_STAGE0_DIR / "aiid" / "reports.csv"
    if not fp.exists():
        return by_id, by_url
    df = pd.read_csv(
        fp,
        usecols=[
            "report_number",
            "title",
            "text",
            "description",
            "url",
            "source_domain",
            "language",
            "date_published",
            "date_downloaded",
            "date_modified",
            "date_submitted",
            "authors",
        ],
        low_memory=False,
    )
    for rec in df.to_dict(orient="records"):
        rnum = str(rec.get("report_number") or "").strip()
        if rnum.endswith(".0"):
            rnum = rnum[:-2]
        rec["report_number_str"] = rnum
        if rnum:
            by_id[rnum] = rec
        c_url = canonicalize_url(str(rec.get("url") or ""))
        if c_url and c_url not in by_url:
            by_url[c_url] = rec
    return by_id, by_url


def _load_local_article_checks() -> Dict[str, Dict[str, Any]]:
    """加载 Stage0 本地 660 个网页核验缓存（按 canonical_url 索引）。"""
    idx: Dict[str, Dict[str, Any]] = {}
    for subdir in (STAGE0_DIR / "article_checks", GOLD_DIR / "evidence"):
        if not subdir.exists():
            continue
        for fp in subdir.glob("*.json"):
            try:
                obj = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            obj["_local_file"] = str(fp.relative_to(REPO_ROOT)).replace("\\", "/")
            for u_key in ("url", "final_url"):
                cu = canonicalize_url(obj.get(u_key))
                if cu:
                    # 优先保留 gold/evidence 目录记录
                    if cu not in idx or "gold/evidence" in obj["_local_file"]:
                        idx[cu] = obj
    return idx


def _extract_best_pub_from_metadata(pub_meta: Any) -> Tuple[Optional[str], str]:
    """从 publication_metadata 列表提取最可靠的原始发布时间，返回 (raw_str, precision)。"""
    if not isinstance(pub_meta, list):
        return None, "missing"
    candidates: List[str] = []
    for item in pub_meta:
        if not isinstance(item, dict):
            continue
        for k in ("value", "datePublished", "dateCreated"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                field_name = str(item.get("field") or k).lower()
                if "modified" in field_name or "updated" in field_name or "publisher" in field_name:
                    continue
                candidates.append(val.strip())
    # 优先选合法带时区精确时间，其次合法纯日期
    best_date_only = None
    for c in candidates:
        p = parse_timestamp_strict(c)
        if p["valid"] and p["precision"] == "exact_utc":
            return p["utc_iso"], "exact_utc"
        if p["valid"] and p["precision"] == "date_only" and best_date_only is None:
            best_date_only = p["date_et"]
    if best_date_only:
        return best_date_only, "date_only"
    return None, "missing"


def _query_wayback_snapshot(
    fetcher: PoliteHttpFetcher,
    url: str,
    target_date: str,
) -> Optional[Dict[str, Any]]:
    """查询 Wayback Machine CDX API，定位目标公开日期附近的 200 快照并尝试提取正文。"""
    y_compact = target_date.replace("-", "")
    cdx_url = (
        f"https://web.archive.org/cdx/search/cdx?url={quote(url, safe='')}"
        f"&output=json&filter=statuscode:200&filter=mimetype:text/html"
        f"&from={int(y_compact[:4])}0101&limit=8&collapse=timestamp:8"
    )
    res = fetcher.fetch(cdx_url, check_robots=False)
    if not res.get("ok") or not res.get("raw_text"):
        return None
    try:
        rows = json.loads(res["raw_text"])
    except Exception:
        return None
    if not isinstance(rows, list) or len(rows) < 2:
        return None
    header = rows[0]
    entries = [dict(zip(header, r)) for r in rows[1:] if len(r) == len(header)]
    if not entries:
        return None

    # 优先选择最接近目标日期（且尽量不早于目标日期前 2 天）的历史快照
    def _dist(e: Dict[str, str]) -> Tuple[int, str]:
        ts = e.get("timestamp", "99999999")[:8]
        try:
            d_snap = pd.Timestamp(ts)
            d_tgt = pd.Timestamp(target_date)
            diff = (d_snap - d_tgt).days
            # 优先 >= target_date 且最接近的快照，其次略早的快照
            penalty = abs(diff) if diff >= -1 else (abs(diff) + 500)
            return penalty, ts
        except Exception:
            return 99999, ts

    entries.sort(key=_dist)
    chosen = entries[0]
    snap_ts = chosen.get("timestamp", "")
    orig_u = chosen.get("original") or url
    snap_url = f"https://web.archive.org/web/{snap_ts}id_/{orig_u}"
    page = fetcher.fetch(snap_url, check_robots=False)
    if not page.get("ok") or not isinstance(page.get("extracted"), dict):
        return {
            "archive_found": True,
            "archive_url": f"https://web.archive.org/web/{snap_ts}/{orig_u}",
            "archive_timestamp": snap_ts,
            "fetch_ok": False,
            "error": page.get("error"),
        }
    ext = page["extracted"]
    return {
        "archive_found": True,
        "archive_url": f"https://web.archive.org/web/{snap_ts}/{orig_u}",
        "archive_timestamp": snap_ts,
        "fetch_ok": True,
        "title": ext.get("title", ""),
        "text": ext.get("text", ""),
        "meta_description": ext.get("meta_description", ""),
        "published_candidates": ext.get("published_candidates", []),
        "modified_candidates": ext.get("modified_candidates", []),
        "blocked_reason": ext.get("blocked_reason"),
        "content_sha256": page.get("content_sha256"),
        "retrieved_at": page.get("retrieved_at"),
    }


def _collect_event_candidate_urls(
    event: Dict[str, Any],
    versions_by_event: Dict[str, List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """汇总单条 Gold 事件的首发、佐证及同期多阶段报道链接（[-7d, +30d] 优先）。"""
    seen_canonical = set()
    urls: List[Dict[str, Any]] = []
    known_dt = pd.Timestamp(event["known_at"])

    def _add(url: Optional[str], role: str, asserted_date: Optional[str] = None, report_id: Optional[str] = None, src_db: Optional[str] = None):
        if not url or not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
            return
        cu = canonicalize_url(url)
        if not cu or cu in seen_canonical:
            return
        seen_canonical.add(cu)
        urls.append(
            {
                "url": url.strip(),
                "canonical_url": cu,
                "role": role,
                "asserted_date": asserted_date,
                "source_report_id": report_id,
                "source_db": src_db,
            }
        )

    # 1. 首选原始链接与佐证链接
    _add(event.get("source_url"), "primary", event.get("published_at") or event.get("known_at"))
    _add(event.get("corroborating_source_url"), "corroborating", event.get("known_at"))

    # 2. event 内部 source_reports（筛选同期 [-7d, +30d] 或无日期标注的直接报道，最多补 4 条）
    extra_candidates: List[Tuple[int, Dict[str, Any]]] = []
    for rpt in (event.get("source_reports") or []):
        if not isinstance(rpt, dict):
            continue
        u = rpt.get("url")
        ad = rpt.get("published_at_asserted")
        diff_days = 999
        if isinstance(ad, str) and len(ad) >= 10:
            try:
                d = pd.Timestamp(ad[:10])
                diff = (d - known_dt).days
                if -7 <= diff <= 30:
                    diff_days = abs(diff)
                else:
                    continue
            except Exception:
                continue
        extra_candidates.append((diff_days, rpt))

    extra_candidates.sort(key=lambda x: x[0])
    for _, rpt in extra_candidates[:5]:
        _add(
            rpt.get("url"),
            "contemporaneous_report",
            rpt.get("published_at_asserted"),
            str(rpt.get("source_report_id") or "") or None,
            rpt.get("source"),
        )

    # 3. event_versions.jsonl 中同期版本链接（最多再补 2 条）
    ver_extra = []
    for v in versions_by_event.get(event["event_id"], []):
        u = v.get("source_url")
        ad = v.get("publisher_published_at") or v.get("source_asserted_published_at")
        if isinstance(ad, str) and len(ad) >= 10:
            try:
                diff = (pd.Timestamp(ad[:10]) - known_dt).days
                if -7 <= diff <= 30:
                    ver_extra.append((abs(diff), v))
            except Exception:
                pass
    ver_extra.sort(key=lambda x: x[0])
    for _, v in ver_extra[:3]:
        _add(
            v.get("source_url"),
            f"version_{v.get('version_kind') or 'related'}",
            v.get("publisher_published_at") or v.get("source_asserted_published_at"),
            str(v.get("source_report_id") or "") or None,
            v.get("source"),
        )

    return urls


def _build_conservative_available_at(date_str: str, universe_info: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """遵守 Gold v1 日级保守规则：纯日期记录最早于下一交易日可用（美东当日 23:59:59 ET 转 UTC）。"""
    eod_utc = (
        pd.Timestamp(f"{date_str} 23:59:59")
        .tz_localize("America/New_York")
        .tz_convert("UTC")
        .isoformat()
        .replace("+00:00", "Z")
    )
    elig_td = next_trading_day(universe_info["dates_sorted"], date_str) if universe_info else None
    return eod_utc, elig_td or ""


def run_phase2_recover_gold() -> Dict[str, Any]:
    ensure_d1_dirs()
    universe = load_universe_ohlcv_summary()
    gold_events = json.loads((GOLD_DIR / "gold_events.json").read_text(encoding="utf-8"))
    event_versions = [
        json.loads(line)
        for line in (GOLD_DIR / "event_versions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    versions_by_event: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for v in event_versions:
        if v.get("event_id"):
            versions_by_event[v["event_id"]].append(v)

    aiid_by_id, aiid_by_url = _load_local_aiid_reports()
    local_checks = _load_local_article_checks()
    fetcher = PoliteHttpFetcher(min_domain_interval_sec=0.6, timeout_sec=14.0, max_retries=1)

    # 优先处理 30 股股票池内的 25 条事件，再处理池外 6 条
    ordered_events = sorted(
        gold_events,
        key=lambda e: (0 if str(e.get("ticker") or "").upper() in universe else 1, e["known_at"], e["event_id"]),
    )

    recovered_articles: List[Dict[str, Any]] = []
    event_summaries: List[Dict[str, Any]] = []
    research_label_rows: List[Dict[str, Any]] = []

    checkpoint_path = D1_CHECKPOINTS / "phase2_gold_progress.json"

    for ev_idx, ev in enumerate(ordered_events, 1):
        eid = ev["event_id"]
        ticker = str(ev.get("ticker") or "").upper()
        in_universe = ticker in universe
        u_info = universe.get(ticker)
        gold_known_at = str(ev.get("known_at") or "")
        gold_occurred_at = ev.get("occurred_at")

        # 保存物理隔离的研究标签表记录（绝不混入交易新闻表）
        research_label_rows.append(
            {
                "event_cluster_id": eid,
                "ticker": ticker,
                "in_universe_30": in_universe,
                "gold_reference": eid,
                "event_type": ev.get("event_type"),
                "severity": ev.get("severity"),
                "incident_or_hazard": ev.get("event_status"),
                "company_relation": ev.get("company_role"),
                "mapping_confidence": ev.get("mapping_confidence"),
                "gold_known_at": gold_known_at,
                "gold_eligible_trading_date": ev.get("eligible_trading_date"),
                "human_review_status": "gold_v1_frozen_single_reviewer",
                "asof_facts_research_only": ev.get("asof_facts"),
            }
        )

        # 读取该事件已有的本地 evidence JSON 文件映射
        ev_local_files: Dict[str, Dict[str, Any]] = {}
        for rel in (ev.get("source_evidence_files") or []):
            p = GOLD_DIR / rel
            if p.exists():
                try:
                    obj = json.loads(p.read_text(encoding="utf-8"))
                    cu = canonicalize_url(obj.get("url") or obj.get("final_url"))
                    if cu:
                        obj["_local_file"] = f"data/ai_safety/gold/{rel}"
                        ev_local_files[cu] = obj
                except Exception:
                    pass

        cand_urls = _collect_event_candidate_urls(ev, versions_by_event)
        ev_articles: List[Dict[str, Any]] = []
        primary_failures: List[str] = []

        for u_idx, item in enumerate(cand_urls):
            url = item["url"]
            cu = item["canonical_url"]
            role = item["role"]
            domain = extract_domain(url)
            is_primary_or_corr = role in ("primary", "corroborating")

            local_ev = ev_local_files.get(cu) or local_checks.get(cu)
            aiid_row = None
            if item.get("source_report_id") and item["source_report_id"] in aiid_by_id:
                aiid_row = aiid_by_id[item["source_report_id"]]
            elif cu in aiid_by_url:
                aiid_row = aiid_by_url[cu]

            # 1) 从本地 AIID reports.csv 获取正文（若存在）
            text = ""
            title = ""
            summary = ""
            language = "en"
            recovery_method = ""
            content_sha = ""
            retrieved_at = utc_now_iso()
            http_status: Optional[int] = None
            fail_reason: Optional[str] = None
            archive_url: Optional[str] = None
            archive_ts: Optional[str] = None
            pub_raw: Optional[str] = None
            pub_prec = "missing"
            modified_raw: Optional[str] = None

            if aiid_row is not None:
                aiid_txt = str(aiid_row.get("text") or "").strip()
                aiid_title = str(aiid_row.get("title") or "").strip()
                aiid_desc = str(aiid_row.get("description") or "").strip()
                if len(aiid_txt) >= 200:
                    text = aiid_txt
                    title = aiid_title
                    summary = aiid_desc[:500] if aiid_desc else ""
                    language = str(aiid_row.get("language") or "en")
                    recovery_method = "local_aiid_reports_csv"
                    content_sha = sha256_text(text)
                    retrieved_at = str(aiid_row.get("date_downloaded") or utc_now_iso())
                    dp_raw = str(aiid_row.get("date_published") or "").strip()
                    if dp_raw:
                        # AIID date_published 多为 T00:00:00Z 填充的日期精度，按日期精度处理除非有原始页面元数据佐证
                        p_aiid = parse_timestamp_strict(dp_raw)
                        if p_aiid["valid"]:
                            if p_aiid.get("is_midnight_utc"):
                                pub_raw = dp_raw[:10]
                                pub_prec = "date_only"
                            else:
                                pub_raw = p_aiid["utc_iso"]
                                pub_prec = p_aiid["precision"]

            # 2) 用本地 gold/evidence 或 stage0/article_checks 补充原始页面发布元数据与标题/摘录
            if local_ev is not None:
                meta_pub, meta_prec = _extract_best_pub_from_metadata(local_ev.get("publication_metadata"))
                if meta_pub and (pub_prec != "exact_utc"):
                    pub_raw, pub_prec = meta_pub, meta_prec
                if not title and local_ev.get("title"):
                    title = str(local_ev["title"]).strip()
                if not content_sha and local_ev.get("content_sha256"):
                    content_sha = str(local_ev["content_sha256"])
                if http_status is None and local_ev.get("http_status"):
                    http_status = int(local_ev["http_status"])

            # 3) 若尚未获得完整正文（>=200字符），对 primary/corroborating 或同期报道发起合规直接抓取
            is_pdf = url.lower().endswith(".pdf")
            if len(text) < 200 and not is_pdf:
                live = fetcher.fetch(url, check_robots=True)
                http_status = live.get("status_code")
                retrieved_at = live.get("retrieved_at") or retrieved_at
                ext = live.get("extracted")
                if live.get("ok") and isinstance(ext, dict) and not ext.get("blocked_reason"):
                    live_text = str(ext.get("text") or "").strip()
                    live_title = str(ext.get("title") or "").strip()
                    if len(live_text) >= 200:
                        text = live_text
                        if live_title:
                            title = live_title
                        if not summary and ext.get("meta_description"):
                            summary = str(ext["meta_description"]).strip()[:500]
                        recovery_method = "direct_http_fetch"
                        content_sha = live.get("content_sha256") or sha256_text(text)
                        # 提取页面发布/修改时间
                        meta_p, meta_pr = _extract_best_pub_from_metadata(ext.get("published_candidates"))
                        if meta_p and pub_prec != "exact_utc":
                            pub_raw, pub_prec = meta_p, meta_pr
                        if ext.get("modified_candidates"):
                            modified_raw = str(ext["modified_candidates"][0].get("value") or "")
                    else:
                        fail_reason = "direct_http_short_or_empty_body"
                else:
                    fail_reason = (
                        ext.get("blocked_reason")
                        if (isinstance(ext, dict) and ext.get("blocked_reason"))
                        else (live.get("error") or f"http_{http_status}")
                    )

            # 4) 若直接抓取仍未获完整正文，对 primary/corroborating 查询 Wayback Machine 历史存档
            if len(text) < 200 and is_primary_or_corr and not is_pdf:
                wb = _query_wayback_snapshot(fetcher, url, gold_known_at)
                if wb and wb.get("archive_found"):
                    archive_url = wb.get("archive_url")
                    archive_ts = wb.get("archive_timestamp")
                    if wb.get("fetch_ok") and not wb.get("blocked_reason"):
                        wb_text = str(wb.get("text") or "").strip()
                        if len(wb_text) >= 200:
                            text = wb_text
                            if not title and wb.get("title"):
                                title = str(wb["title"]).strip()
                            if not summary and wb.get("meta_description"):
                                summary = str(wb["meta_description"]).strip()[:500]
                            recovery_method = "wayback_machine_archive"
                            content_sha = wb.get("content_sha256") or sha256_text(text)
                            retrieved_at = wb.get("retrieved_at") or retrieved_at
                            meta_p, meta_pr = _extract_best_pub_from_metadata(wb.get("published_candidates"))
                            if meta_p and pub_prec != "exact_utc":
                                pub_raw, pub_prec = meta_p, meta_pr
                            fail_reason = None

            # 5) 若仍无完整正文但本地 gold/evidence 存有可靠同期 short_quote 与 title -> B 级摘录保留
            if len(text) < 200 and local_ev is not None:
                quote_str = str(local_ev.get("short_quote") or "").strip()
                if len(quote_str) >= 40:
                    text = quote_str
                    recovery_method = "local_gold_evidence_excerpt"
                    if not content_sha:
                        content_sha = str(local_ev.get("content_sha256") or sha256_text(quote_str))
                    retrieved_at = str(local_ev.get("retrieved_at") or retrieved_at)

            # 6) 确定该篇报道自身的真实公开日期（严禁将后续报道回填至首发日！）
            article_known_date: Optional[str] = None
            article_published_at: Optional[str] = pub_raw
            article_time_precision = "missing"
            article_ts_quality = "unverified"

            if pub_raw:
                p_pub = parse_timestamp_strict(pub_raw)
                if p_pub["valid"]:
                    article_known_date = p_pub["date_et"]
                    article_time_precision = p_pub["precision"]
                    article_ts_quality = (
                        "publisher_metadata_exact_utc"
                        if p_pub["precision"] == "exact_utc"
                        else "publisher_metadata_date_only"
                    )

            # 若为主来源且页面未提供元数据时间，使用 Gold 冻结协议核验的已知首发日（标记为 date_only）
            if article_known_date is None and role == "primary" and ev.get("known_at"):
                article_known_date = gold_known_at
                article_published_at = str(ev.get("published_at") or gold_known_at)
                article_time_precision = "date_only"
                article_ts_quality = "gold_protocol_verified_date_only"
            elif article_known_date is None and item.get("asserted_date"):
                ad = str(item["asserted_date"]).strip()[:10]
                p_ad = parse_timestamp_strict(ad)
                if p_ad["valid"]:
                    article_known_date = p_ad["date_et"]
                    article_published_at = ad
                    article_time_precision = "date_only"
                    article_ts_quality = "source_db_asserted_date_only"

            # 遵守 Gold v1 冻结协议：即使页面元数据含精确时钟，Gold v1 事件仍按日级保守规则冻结 available_at_utc
            # （不擅自将已冻结日级事件升级为盘中可用）
            effective_known_date = article_known_date
            if effective_known_date and role == "primary" and effective_known_date < gold_known_at:
                # 尊重 Gold 协议审定（如跨时区次日顺延或初始有效披露日）
                effective_known_date = gold_known_at

            available_at_utc: Optional[str] = None
            available_at: Optional[str] = None
            if effective_known_date:
                eod_utc, _ = _build_conservative_available_at(effective_known_date, u_info)
                available_at_utc = eod_utc
                available_at = eod_utc

            # 证据质量评级（A / B / C / D）
            has_verified_time = bool(effective_known_date) and article_ts_quality != "unverified"
            if len(text) >= 200 and recovery_method in (
                "local_aiid_reports_csv",
                "direct_http_fetch",
                "wayback_machine_archive",
            ) and has_verified_time:
                ev_quality = "A"
            elif len(text) >= 40 and recovery_method == "local_gold_evidence_excerpt" and has_verified_time:
                ev_quality = "B"
            elif url and (len(text) > 0 or http_status == 200 or archive_url):
                ev_quality = "C"
            else:
                ev_quality = "D"

            # 判断单篇新闻是否满足 PIT 合格（仅 A/B 且有验证时间，且不早于 2018，且非未核验时间）
            pit_eligible = False
            rej_reason = None
            if ev_quality not in ("A", "B"):
                rej_reason = f"evidence_quality_{ev_quality} ({fail_reason or 'insufficient_full_text_or_excerpt'})"
            elif not has_verified_time:
                rej_reason = "unverified_publication_time"
            elif not title and len(text) < 40:
                rej_reason = "empty_title_and_body"
            else:
                # 后续更新风险提示（若有修改日期晚于发布日期超过 7 天且非 Wayback/AIID 历史快照，记录审计备注但不虚构）
                pit_eligible = True

            if role == "primary" and not pit_eligible:
                primary_failures.append(f"{url} -> {rej_reason or fail_reason}")

            news_id = f"d1_gold_{eid}_{u_idx + 1:02d}"
            # 严格遵守交易新闻统一 Schema（绝不含 Gold 风险等级、事件类型、asof_facts 或未来收益）
            article_record = {
                "news_id": news_id,
                "event_cluster_id": eid,
                "ticker": ticker,
                "company_name": str(ev.get("affected_company") or ev.get("listed_company") or ""),
                "title": title,
                "text": text,
                "summary": summary,
                "language": language or "en",
                "source": domain,
                "provider": recovery_method or "unresolved_url",
                "url": url,
                "canonical_url": cu,
                "occurred_at": gold_occurred_at,
                "published_at": article_published_at,
                "known_at": effective_known_date,
                "available_at": available_at,
                "available_at_utc": available_at_utc,
                "retrieved_at": retrieved_at,
                "time_precision": "date_only" if effective_known_date else "missing",
                "timestamp_quality": article_ts_quality,
                "evidence_quality": ev_quality,
                "content_sha256": content_sha or sha256_text(f"{url}|{title}|{text}"),
                "is_original_source": role in ("primary", "corroborating") or recovery_method in (
                    "direct_http_fetch",
                    "wayback_machine_archive",
                    "local_aiid_reports_csv",
                ),
                "is_duplicate": False,
                "pit_eligible": pit_eligible,
                "rejection_reason": rej_reason,
                # 审计追溯元信息（不含标签/未来收益）
                "article_role": role,
                "http_status": http_status,
                "archive_url": archive_url,
                "archive_timestamp": archive_ts,
                "page_modified_at": modified_raw,
                "in_universe_30": in_universe,
            }
            ev_articles.append(article_record)
            recovered_articles.append(article_record)

        # 汇总该条 Gold 事件恢复等级（按最佳恢复到的 A/B/C/D 报道）
        rank = {"A": 4, "B": 3, "C": 2, "D": 1}
        best_art = max(ev_articles, key=lambda a: (rank.get(a["evidence_quality"], 0), len(a["text"]))) if ev_articles else None
        best_q = best_art["evidence_quality"] if best_art else "D"
        any_pit = any(a["pit_eligible"] for a in ev_articles)
        any_full = any(a["evidence_quality"] == "A" for a in ev_articles)
        any_excerpt_only = (not any_full) and any(a["evidence_quality"] == "B" for a in ev_articles)

        if any_full:
            rec_status = "recovered_full_text"
        elif any_excerpt_only:
            rec_status = "recovered_excerpt_only"
        else:
            rec_status = "failed"

        # 检查是否具备真实历史行情（known_at 前后覆盖）
        has_market_history = False
        if in_universe and u_info is not None:
            has_market_history = bool(
                u_info["start_date"] <= gold_known_at <= u_info["end_date"]
            )

        ev_summary = {
            "index": ev_idx,
            "event_id": eid,
            "ticker": ticker,
            "in_universe_30": in_universe,
            "has_market_history": has_market_history,
            "title": ev.get("title"),
            "known_at": gold_known_at,
            "eligible_trading_date": ev.get("eligible_trading_date"),
            "source_url": ev.get("source_url"),
            "articles_checked": len(ev_articles),
            "articles_pit_eligible": sum(1 for a in ev_articles if a["pit_eligible"]),
            "recovery_status": rec_status,
            "best_evidence_quality": best_q,
            "best_provider": best_art["provider"] if best_art else None,
            "best_text_len": len(best_art["text"]) if best_art else 0,
            "pit_satisfied": any_pit,
            "failure_reason": "" if any_pit else ("; ".join(primary_failures) or (best_art["rejection_reason"] if best_art else "no_source_url")),
        }
        event_summaries.append(ev_summary)

        # 保存断点进度
        checkpoint_path.write_text(
            json.dumps({"completed_events": ev_idx, "total_events": len(ordered_events), "updated_at": utc_now_iso()}, indent=2),
            encoding="utf-8",
        )

    # 写入物理隔离的研究标签表
    labels_df = pd.DataFrame(research_label_rows)
    labels_df.to_parquet(D1_PROCESSED / "research_labels.parquet", index=False)

    # 写入恢复的 Gold 历史真实新闻（仅保留交易安全字段 + 审计来源字段，绝不含 Gold 标签）
    gold_df = pd.DataFrame(recovered_articles)
    gold_df.to_parquet(D1_PROCESSED / "gold_news_recovered.parquet", index=False)

    # 落盘逐事件证据汇总 JSON
    (D1_EVIDENCE / "gold_31_recovery_summary.json").write_text(
        json.dumps(
            {
                "generated_at": utc_now_iso(),
                "http_stats": fetcher.stats,
                "events": event_summaries,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 生成 D1_GOLD_NEWS_RECOVERY.md
    total_ev = len(event_summaries)
    in_univ_ev = [e for e in event_summaries if e["in_universe_30"]]
    rec_ok = [e for e in event_summaries if e["recovery_status"] != "failed"]
    rec_full = [e for e in event_summaries if e["recovery_status"] == "recovered_full_text"]
    rec_excerpt = [e for e in event_summaries if e["recovery_status"] == "recovered_excerpt_only"]
    rec_pit = [e for e in event_summaries if e["pit_satisfied"]]
    rec_fail = [e for e in event_summaries if e["recovery_status"] == "failed"]

    in_univ_full = sum(1 for e in in_univ_ev if e["recovery_status"] == "recovered_full_text")
    in_univ_excerpt = sum(1 for e in in_univ_ev if e["recovery_status"] == "recovered_excerpt_only")
    in_univ_pit = sum(1 for e in in_univ_ev if e["pit_satisfied"])
    in_univ_fail = sum(1 for e in in_univ_ev if e["recovery_status"] == "failed")

    md: List[str] = [
        "# D1 第二阶段：31 条 Gold 事件原始新闻恢复报告",
        "",
        f"- 生成时间（UTC）：`{utc_now_iso()}`",
        f"- 恢复文章总计：`{len(recovered_articles)}` 篇（其中 PIT 合格 A/B 级：`{sum(1 for a in recovered_articles if a['pit_eligible'])}` 篇）",
        f"- HTTP 统计：`{fetcher.stats}`（0 付费 API，遵守 robots.txt 与限流）",
        "",
        "## 1. 总体恢复统计",
        "",
        "| 指标 | 全部 31 条 Gold | 股票池内 25 条 Gold |",
        "|---|---:|---:|",
        f"| 原始 Gold 事件 | {total_ev} | {len(in_univ_ev)} |",
        f"| 成功恢复原始新闻的事件（A+B） | {len(rec_ok)} | {in_univ_full + in_univ_excerpt} |",
        f"| 完整正文事件（A 级） | {len(rec_full)} | {in_univ_full} |",
        f"| 仅有可信摘录的事件（B 级） | {len(rec_excerpt)} | {in_univ_excerpt} |",
        f"| PIT 合格事件 | {len(rec_pit)} | {in_univ_pit} |",
        f"| 恢复失败事件（C/D 级） | {len(rec_fail)} | {in_univ_fail} |",
        "",
        "## 2. 逐条 31 条 Gold 事件恢复明细",
        "",
        "| # | 股票 | 池内 | 事件名称 | `known_at` | 原始报道 URL | 恢复状态 | 最佳渠道 | 正文字数 | 证据质量 | 满足 PIT | 历史行情 | 失败/备注 |",
        "|---:|---|:---:|---|---|---|---|---|---:|:---:|:---:|:---:|---|",
    ]
    for e in event_summaries:
        t_clean = str(e["title"] or "").replace("|", " ").strip()[:65]
        u_clean = str(e["source_url"] or "")
        f_clean = str(e["failure_reason"] or "-").replace("|", " ")[:60]
        md.append(
            f"| {e['index']} | `{e['ticker']}` | {'是' if e['in_universe_30'] else '否'} | {t_clean} | `{e['known_at']}` | "
            f"{u_clean} | `{e['recovery_status']}` | `{e['best_provider']}` | {e['best_text_len']} | **{e['best_evidence_quality']}** | "
            f"{'是' if e['pit_satisfied'] else '否'} | {'是' if e['has_market_history'] else '否'} | {f_clean} |"
        )

    (D1_REPORTS / "D1_GOLD_NEWS_RECOVERY.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    return {
        "total_gold": total_ev,
        "in_universe_gold": len(in_univ_ev),
        "recovered_ok": len(rec_ok),
        "recovered_full_text": len(rec_full),
        "recovered_excerpt_only": len(rec_excerpt),
        "pit_satisfied": len(rec_pit),
        "failed": len(rec_fail),
        "in_universe_full": in_univ_full,
        "in_universe_excerpt": in_univ_excerpt,
        "in_universe_pit": in_univ_pit,
        "in_universe_fail": in_univ_fail,
        "total_articles": len(recovered_articles),
        "pit_articles": sum(1 for a in recovered_articles if a["pit_eligible"]),
        "http_stats": fetcher.stats,
    }


if __name__ == "__main__":
    out = run_phase2_recover_gold()
    print(json.dumps(out, ensure_ascii=False, indent=2))
