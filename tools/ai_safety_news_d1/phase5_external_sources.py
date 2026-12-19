"""第五阶段（P2）：免费公开外部数据源增量检查与定向采集（AIID / OECD / AIAAIC / NHTSA / SEC EDGAR / GDELT / 官方安全博客）。

严格遵守：
  - 全部使用免费公开接口/网页，0 付费 API，不绕过验证码/登录/付费墙；
  - 遵守 robots.txt、SEC Fair Access User-Agent 及分域限流；
  - 任一渠道失败或限流时忠实记录状态并继续其余渠道，绝不反复冲击同一网站；
  - 绝不将数据库收录时间（如 GDELT seendate）伪装成新闻原始发布时间；
  - 输出 D1_EXTERNAL_SOURCE_REPORT.md 与合并去重后的 new_event_candidates.jsonl。
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.common import (
    D1_CANDIDATES,
    D1_MANIFESTS,
    D1_RAW,
    D1_REPORTS,
    RAW_STAGE0_DIR,
    SEC_USER_AGENT,
    PoliteHttpFetcher,
    canonicalize_url,
    ensure_d1_dirs,
    extract_domain,
    normalize_title,
    utc_now_iso,
)

# NHTSA 自动驾驶/ADAS 关键词过滤（排除普通轮胎/座椅/雨刷召回）
NHTSA_ADAS_TERMS = (
    "autopilot", "full self-driving", "fsd", "autosteer", "automated driving",
    "autonomous", "self-driving", "traffic-aware cruise", "forward collision",
    "automatic emergency braking", "aeb", "driver monitoring", "lane keeping",
    "summon", "stop sign", "rolling stop", "intersection",
)

# SEC EDGAR 目标公司 CIK（官方公开映射）
SEC_TARGET_CIKS = {
    "MSFT": "0000789019",
    "GOOGL": "0001652044",
    "META": "0001326801",
    "TSLA": "0001318605",
    "AMZN": "0001018724",
    "NVDA": "0001045810",
    "AAPL": "0000320193",
    "MCD": "0000063908",
}


def _check_aiid_snapshots(fetcher: PoliteHttpFetcher) -> Dict[str, Any]:
    local_tar = sorted(RAW_STAGE0_DIR.glob("backup-*.tar.bz2"))
    local_version = local_tar[-1].name if local_tar else None
    url = "https://incidentdatabase.ai/research/snapshots/"
    res = fetcher.fetch(url, check_robots=True)
    latest_found: List[str] = []
    if res.get("ok"):
        # 从缓存页面提取 backup-YYYYMMDDHHMMSS.tar.bz2 链接名
        ext = res.get("extracted") or {}
        blob = (ext.get("text") or "") + " " + (res.get("raw_text") or "")
        # 直接从原始网页缓存正则查快照文件名（若仅存提取文本则通过直接抓取轻量检查）
        latest_found = sorted(set(re.findall(r"backup-\d{14}\.tar\.bz2", blob)))
        if not latest_found:
            try:
                r = fetcher.session.get(url, timeout=12.0)
                if r.status_code == 200:
                    latest_found = sorted(set(re.findall(r"backup-\d{14}\.tar\.bz2", r.text)))
            except Exception:
                pass
    latest_remote = latest_found[-1] if latest_found else None
    return {
        "channel": "AIID Snapshots",
        "url": url,
        "accessible": bool(res.get("ok")),
        "http_status": res.get("status_code"),
        "error": res.get("error"),
        "license": "CC BY-SA 4.0（原始新闻版权归属原媒体）",
        "local_snapshot": local_version,
        "latest_remote_snapshot": latest_remote,
        "remote_snapshots_listed": len(latest_found),
        "has_newer_snapshot": bool(latest_remote and local_version and latest_remote > local_version),
        "note": "本轮未覆盖历史备份，若远端存在新快照可按需增量下载对比；本地已完整拥有 1,703 条事件及 7,814 篇原始报道。",
    }


def _check_oecd_and_aiaaic(fetcher: PoliteHttpFetcher) -> List[Dict[str, Any]]:
    out = []
    # OECD
    oecd_url = "https://oecd.ai/en/incidents-methodology"
    r_oecd = fetcher.fetch(oecd_url, check_robots=True)
    out.append(
        {
            "channel": "OECD AI Incidents Monitor",
            "url": oecd_url,
            "accessible": bool(r_oecd.get("ok")),
            "http_status": r_oecd.get("status_code"),
            "error": r_oecd.get("error"),
            "license": "OECD Terms & Conditions（仅复用原始新闻来源链接，不使用后期聚合摘要充当历史特征）",
            "local_records": 18071,
            "note": "已优先复用本地完整 18,071 条 OECD 历史窗口数据，避免重复批量抓取。",
        }
    )
    # AIAAIC
    aiaaic_url = "https://www.aiaaic.org/aiaaic-repository"
    r_aiaaic = fetcher.fetch(aiaaic_url, check_robots=True)
    out.append(
        {
            "channel": "AIAAIC Repository",
            "url": aiaaic_url,
            "accessible": bool(r_aiaaic.get("ok")),
            "http_status": r_aiaaic.get("status_code"),
            "error": r_aiaaic.get("error"),
            "license": "CC BY-SA 4.0",
            "local_records": 2259,
            "note": "已优先复用本地 2,259 条 AIAAIC 记录与原始报道链接。",
        }
    )
    return out


def _collect_nhtsa_adas_recalls(fetcher: PoliteHttpFetcher) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """调用 NHTSA 官方免费公开 API 采集 Tesla 等自动驾驶/ADAS 相关安全召回。"""
    queries = [
        ("TSLA", "TESLA", "MODEL 3"),
        ("TSLA", "TESLA", "MODEL Y"),
        ("TSLA", "TESLA", "MODEL S"),
        ("TSLA", "TESLA", "MODEL X"),
    ]
    years = [2021, 2022, 2023, 2024, 2025]
    seen_campaigns = set()
    candidates: List[Dict[str, Any]] = []
    req_ok = 0
    req_total = 0

    for ticker, make, model in queries:
        for yr in years:
            api_url = (
                f"https://api.nhtsa.gov/recalls/recallsByVehicle"
                f"?make={quote(make)}&model={quote(model)}&modelYear={yr}"
            )
            req_total += 1
            res = fetcher.fetch(api_url, check_robots=False)
            if not res.get("ok") or not res.get("raw_text"):
                continue
            req_ok += 1
            try:
                data = json.loads(res["raw_text"])
            except Exception:
                continue
            for item in (data.get("results") or []):
                camp = str(item.get("NHTSACampaignNumber") or "").strip()
                if not camp or camp in seen_campaigns:
                    continue
                summary = str(item.get("Summary") or "")
                consequence = str(item.get("Consequence") or "")
                comp = str(item.get("Component") or "")
                blob = f"{comp} {summary} {consequence}".lower()
                if not any(term in blob for term in NHTSA_ADAS_TERMS):
                    continue
                seen_campaigns.add(camp)
                # 严格区分报告提交日期（ReportReceivedDate）与事件发生窗口
                raw_rcv = str(item.get("ReportReceivedDate") or "").strip()
                rcv_iso = None
                m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", raw_rcv)
                if m:
                    rcv_iso = f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
                elif re.match(r"^\d{4}-\d{2}-\d{2}", raw_rcv):
                    rcv_iso = raw_rcv[:10]

                nhtsa_url = f"https://www.nhtsa.gov/recalls?nhtsaId={camp}"
                candidates.append(
                    {
                        "candidate_id": f"d1_nhtsa_{camp}",
                        "source_db": "NHTSA_API",
                        "source_event_id": camp,
                        "tickers_candidate": [ticker],
                        "primary_ticker_candidate": ticker,
                        "date_candidate": rcv_iso or str(yr),
                        "report_received_date": rcv_iso,
                        "public_disclosure_note": "NHTSA ReportReceivedDate 为厂商向 NHTSA 提交日期，监管公开时间需核验 NHTSA 公告 PDF 发布日。",
                        "year": int(rcv_iso[:4]) if rcv_iso else yr,
                        "title": f"NHTSA Recall {camp} ({make} {model}): {comp}",
                        "norm_title": normalize_title(f"NHTSA Recall {camp} {comp}"),
                        "description_snippet": (summary + " " + consequence).strip()[:500],
                        "url": nhtsa_url,
                        "canonical_url": canonicalize_url(nhtsa_url),
                        "domain": "nhtsa.gov",
                        "incident_or_hazard": "hazard",
                        "inferred_category": "autonomous_driving_safety",
                        "priority_score": 82,
                        "company_relation_verification_required": False,
                        "note": "官方 NHTSA 免费公开召回记录（区分提交日与监管公开日，严禁直接替代首日媒体报道）。",
                    }
                )

    (D1_RAW / "nhtsa_adas_recalls.json").write_text(
        json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    info = {
        "channel": "NHTSA Official Free API",
        "url": "https://api.nhtsa.gov/recalls/recallsByVehicle",
        "accessible": req_ok > 0,
        "requests_succeeded": f"{req_ok}/{req_total}",
        "license": "U.S. Government Public Domain",
        "new_adas_recalls_found": len(candidates),
        "note": "已按 ADAS/Autopilot/FSD 关键词精确过滤，显式区分 ReportReceivedDate 与监管公开日。",
    }
    return info, candidates


def _collect_sec_edgar_submissions(fetcher: PoliteHttpFetcher) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """按 SEC Fair Access 规范访问 data.sec.gov 公开 submissions API，统计近期 8-K/10-K/10-Q 覆盖。"""
    sec_headers = {"User-Agent": SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"}
    ok_cnt = 0
    total_8k = 0
    per_ticker: Dict[str, Any] = {}
    candidates: List[Dict[str, Any]] = []

    for tk, cik in SEC_TARGET_CIKS.items():
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        res = fetcher.fetch(url, extra_headers=sec_headers, check_robots=False, max_bytes=3_000_000)
        if not res.get("ok") or not res.get("raw_text"):
            per_ticker[tk] = {"ok": False, "error": res.get("error")}
            continue
        ok_cnt += 1
        try:
            obj = json.loads(res["raw_text"])
            recent = (obj.get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            fdates = recent.get("filingDate") or []
            accs = recent.get("accessionNumber") or []
            pdocs = recent.get("primaryDocument") or []
            items_list = recent.get("items") or []
            c_8k = 0
            c_105 = 0  # Item 1.05 Material Cybersecurity Incidents
            for form, fdt, acc, pdoc, itms in zip(forms, fdates, accs, pdocs, items_list):
                if form == "8-K" and str(fdt) >= "2023-01-01":
                    c_8k += 1
                    itm_str = ",".join(itms) if isinstance(itms, list) else str(itms or "")
                    if "1.05" in itm_str:
                        c_105 += 1
                        acc_clean = str(acc).replace("-", "")
                        doc_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_clean}/{pdoc}"
                        candidates.append(
                            {
                                "candidate_id": f"d1_sec_{tk}_{acc_clean}",
                                "source_db": "SEC_EDGAR",
                                "source_event_id": acc,
                                "tickers_candidate": [tk],
                                "primary_ticker_candidate": tk,
                                "date_candidate": str(fdt),
                                "year": int(str(fdt)[:4]),
                                "title": f"SEC Form 8-K Item 1.05 ({tk}, {fdt}): Material Cybersecurity Incident",
                                "norm_title": normalize_title(f"SEC 8-K Item 1.05 {tk} {fdt}"),
                                "description_snippet": f"Form 8-K Items={itm_str} filed {fdt}; 需人工核验是否涉及 AI 系统安全事件，绝不将普通网络攻击自动归为 AI 安全事件。",
                                "url": doc_url,
                                "canonical_url": canonicalize_url(doc_url),
                                "domain": "sec.gov",
                                "incident_or_hazard": "incident",
                                "inferred_category": "sec_item_105_requires_ai_check",
                                "priority_score": 68,
                                "company_relation_verification_required": True,
                                "note": "SEC 8-K Item 1.05 重大安全事件披露，需人工核查正文确认是否涉及 AI 安全。",
                            }
                        )
            total_8k += c_8k
            per_ticker[tk] = {"ok": True, "8k_since_2023": c_8k, "8k_item_1_05": c_105}
        except Exception as exc:
            per_ticker[tk] = {"ok": False, "error": str(exc)}

    info = {
        "channel": "SEC EDGAR Official API",
        "url": "https://data.sec.gov/submissions/",
        "accessible": ok_cnt > 0,
        "companies_succeeded": f"{ok_cnt}/{len(SEC_TARGET_CIKS)}",
        "total_8k_since_2023_scanned": total_8k,
        "item_1_05_candidates_found": len(candidates),
        "per_ticker": per_ticker,
        "license": "U.S. Government Public Domain (SEC Fair Access)",
        "note": "严格排除 10-K 泛化风险提示，仅筛查具象 8-K Item 1.05 重大事件披露并标注需人工确认 AI 参与。",
    }
    return info, candidates


def _collect_gdelt_targeted(fetcher: PoliteHttpFetcher) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """按目标公司与 AI 安全关键词定向查询免费 GDELT 2.0 Doc API（绝不把 seendate 当原始发布时间）。"""
    queries = [
        ("MSFT", '("Microsoft" OR "Bing" OR "Copilot") ("AI" OR "artificial intelligence") ("data leak" OR "prompt injection" OR "vulnerability" OR "exposed")'),
        ("GOOGL", '("Google" OR "Waymo" OR "Gemini") ("AI" OR "self-driving" OR "robotaxi") ("recall" OR "crash" OR "vulnerability" OR "privacy")'),
        ("TSLA", '("Tesla" AND ("Autopilot" OR "Full Self-Driving")) ("crash" OR "recall" OR "NHTSA" OR "investigation")'),
        ("META", '("Meta" OR "Facebook") ("AI" OR "Llama") ("privacy" OR "data leak" OR "safety" OR "bug")'),
        ("AMZN", '("Amazon" OR "AWS" OR "Alexa") ("AI" OR "artificial intelligence") ("outage" OR "privacy" OR "FTC" OR "data leak")'),
    ]
    ok_cnt = 0
    candidates: List[Dict[str, Any]] = []
    seen_cu = set()

    for tk, q in queries:
        api_url = (
            f"https://api.gdeltproject.org/api/v2/doc/doc"
            f"?query={quote(q)}&mode=ArtList&maxrecords=15&format=json&sort=HybridRel"
        )
        res = fetcher.fetch(api_url, check_robots=False)
        if not res.get("ok") or not res.get("raw_text"):
            continue
        try:
            data = json.loads(res["raw_text"])
        except Exception:
            continue
        ok_cnt += 1
        for art in (data.get("articles") or []):
            u = str(art.get("url") or "").strip()
            cu = canonicalize_url(u)
            if not cu or cu in seen_cu:
                continue
            seen_cu.add(cu)
            seen_raw = str(art.get("seendate") or "")
            seen_date = f"{seen_raw[:4]}-{seen_raw[4:6]}-{seen_raw[6:8]}" if len(seen_raw) >= 8 and seen_raw[:8].isdigit() else None
            title = str(art.get("title") or "").strip()
            candidates.append(
                {
                    "candidate_id": f"d1_gdelt_{tk}_{len(candidates) + 1:03d}",
                    "source_db": "GDELT_DOC_2_0",
                    "source_event_id": cu[:64],
                    "tickers_candidate": [tk],
                    "primary_ticker_candidate": tk,
                    "date_candidate": seen_date or "unknown",
                    "gdelt_seen_at": seen_raw or None,
                    "year": int(seen_date[:4]) if seen_date else None,
                    "title": title,
                    "norm_title": normalize_title(title),
                    "description_snippet": f"GDELT 线索（domain={art.get('domain')}, lang={art.get('language')}）；seendate 仅为索引收录时间，非原始发布时间。",
                    "url": u,
                    "canonical_url": cu,
                    "domain": str(art.get("domain") or extract_domain(u)),
                    "incident_or_hazard": "unclassified_clue",
                    "inferred_category": "gdelt_news_clue",
                    "priority_score": 55,
                    "company_relation_verification_required": True,
                    "note": "GDELT 2.0 仅覆盖近 3 个月滚动窗口，且 seendate 严禁替代原始发布时间，仅作 URL 发现线索。",
                }
            )

    info = {
        "channel": "GDELT 2.0 Doc API",
        "url": "https://api.gdeltproject.org/api/v2/doc/doc",
        "accessible": ok_cnt > 0,
        "queries_succeeded": f"{ok_cnt}/{len(queries)}",
        "clues_discovered": len(candidates),
        "license": "GDELT Open Data",
        "note": "GDELT 2.0 Doc API 仅支持近 3 个月历史滚动查询，已显式区分 gdelt_seen_at 与原始发布时间。",
    }
    return info, candidates


def _collect_official_security_feeds(fetcher: PoliteHttpFetcher) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """检查企业官方安全博客与公开研究机构 RSS/Feed（免费公开、无需登录）。"""
    feeds = [
        ("MSFT", "Microsoft Security Response Center", "https://msrc.microsoft.com/blog/feed/"),
        ("GOOGL", "Google Security Blog", "https://security.googleblog.com/feeds/posts/default?alt=rss"),
        ("AMZN", "AWS Security Blog", "https://aws.amazon.com/blogs/security/feed/"),
        ("MULTI", "Wiz Research Blog", "https://www.wiz.io/blog/rss.xml"),
    ]
    ai_sec_terms = ("ai ", "llm", "copilot", "gemini", "model", "prompt", "agent", "bedrock", "openai", "azure ai")
    feed_status: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []

    for tk, name, url in feeds:
        res = fetcher.fetch(url, check_robots=True)
        matched_cnt = 0
        total_items = 0
        if res.get("ok") and res.get("raw_text"):
            try:
                root = ET.fromstring(res["raw_text"].encode("utf-8", errors="ignore"))
                items = root.findall(".//item")
                total_items = len(items)
                for it in items:
                    title = (it.findtext("title") or "").strip()
                    link = (it.findtext("link") or "").strip()
                    pub = (it.findtext("pubDate") or "").strip()
                    desc = re.sub(r"<[^>]+>", " ", (it.findtext("description") or "")).strip()
                    blob = f" {title} {desc} ".lower()
                    if any(w in blob for w in ai_sec_terms) and link:
                        matched_cnt += 1
                        candidates.append(
                            {
                                "candidate_id": f"d1_feed_{tk.lower()}_{len(candidates) + 1:03d}",
                                "source_db": "OFFICIAL_SECURITY_FEED",
                                "source_event_id": canonicalize_url(link)[:64],
                                "tickers_candidate": [tk] if tk != "MULTI" else [],
                                "primary_ticker_candidate": tk,
                                "date_candidate": pub[:16] if pub else "unknown",
                                "published_raw_rss": pub or None,
                                "year": None,
                                "title": title,
                                "norm_title": normalize_title(title),
                                "description_snippet": desc[:400],
                                "url": link,
                                "canonical_url": canonicalize_url(link),
                                "domain": extract_domain(link),
                                "incident_or_hazard": "hazard",
                                "inferred_category": "official_security_advisory",
                                "priority_score": 62,
                                "company_relation_verification_required": True,
                                "note": f"来自 {name} 公开 RSS，需进一步核验原始发布日期与更新日期及是否为安全事故/漏洞。",
                            }
                        )
            except Exception:
                pass
        feed_status.append(
            {
                "name": name,
                "url": url,
                "accessible": bool(res.get("ok")),
                "http_status": res.get("status_code"),
                "error": res.get("error"),
                "feed_items_seen": total_items,
                "ai_security_matched": matched_cnt,
            }
        )

    info = {
        "channel": "Official Enterprise & Research Security Feeds",
        "accessible": any(f["accessible"] for f in feed_status),
        "feeds": feed_status,
        "ai_security_clues_found": len(candidates),
        "license": "Public Official RSS Feeds",
    }
    return info, candidates


def run_phase5_external_sources() -> Dict[str, Any]:
    ensure_d1_dirs()
    fetcher = PoliteHttpFetcher(min_domain_interval_sec=0.8, timeout_sec=15.0, max_retries=1)

    aiid_info = _check_aiid_snapshots(fetcher)
    oecd_aiaaic_info = _check_oecd_and_aiaaic(fetcher)
    nhtsa_info, nhtsa_cands = _collect_nhtsa_adas_recalls(fetcher)
    sec_info, sec_cands = _collect_sec_edgar_submissions(fetcher)
    gdelt_info, gdelt_cands = _collect_gdelt_targeted(fetcher)
    feeds_info, feed_cands = _collect_official_security_feeds(fetcher)

    # 合并 Phase 4 Stage0 重挖候选 + Phase 5 外部新增候选，做全局去重，生成 new_event_candidates.jsonl
    stage0_cands: List[Dict[str, Any]] = []
    s0_path = D1_CANDIDATES / "stage0_remine_candidates.jsonl"
    if s0_path.exists():
        with s0_path.open(encoding="utf-8") as f:
            stage0_cands = [json.loads(line) for line in f if line.strip()]

    all_external = nhtsa_cands + sec_cands + gdelt_cands + feed_cands
    combined = stage0_cands + all_external
    combined.sort(key=lambda x: (-int(x.get("priority_score") or 0), str(x.get("date_candidate") or ""), str(x.get("candidate_id") or "")))

    seen_cu = set()
    seen_title_key = set()
    unique_new: List[Dict[str, Any]] = []
    dup_count = 0
    for item in combined:
        cu = item.get("canonical_url") or canonicalize_url(item.get("url"))
        nt = item.get("norm_title") or normalize_title(item.get("title"))
        tk = str(item.get("primary_ticker_candidate") or "")
        tkey = (tk, " ".join(nt.split()[:6])) if nt else None
        if (cu and cu in seen_cu) or (tkey and tkey in seen_title_key):
            dup_count += 1
            continue
        if cu:
            seen_cu.add(cu)
        if tkey:
            seen_title_key.add(tkey)
        unique_new.append(item)

    out_new = D1_CANDIDATES / "new_event_candidates.jsonl"
    with out_new.open("w", encoding="utf-8") as f:
        for rec in unique_new:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    by_source = Counter(str(r.get("source_db") or "unknown") for r in unique_new)
    summary = {
        "generated_at": utc_now_iso(),
        "channels": {
            "aiid": aiid_info,
            "oecd": oecd_aiaaic_info[0],
            "aiaaic": oecd_aiaaic_info[1],
            "nhtsa": nhtsa_info,
            "sec_edgar": sec_info,
            "gdelt": gdelt_info,
            "official_security_feeds": feeds_info,
        },
        "external_raw_candidates_discovered": len(all_external),
        "stage0_remine_candidates": len(stage0_cands),
        "combined_before_dedup": len(combined),
        "dedup_removed": dup_count,
        "unique_new_event_candidates": len(unique_new),
        "unique_by_source": dict(by_source),
        "http_stats": fetcher.stats,
    }
    (D1_MANIFESTS / "phase5_external_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 撰写 D1_EXTERNAL_SOURCE_REPORT.md
    md: List[str] = [
        "# D1 第五阶段：免费外部数据源获取情况与限制报告",
        "",
        f"- 生成时间（UTC）：`{summary['generated_at']}`",
        f"- 付费 API 调用次数：**0**；实际花费：**$0**",
        f"- HTTP 统计：`{fetcher.stats}`",
        "",
        "## 1. 各免费渠道接入与覆盖汇总",
        "",
        "| 渠道 | 可访问性 | 许可/访问政策 | 实际获取/核验结果 | 已知限制 |",
        "|---|:---:|---|---|---|",
        f"| **AIID Snapshots** | {'正常' if aiid_info['accessible'] else '受限'} (`{aiid_info['http_status']}`) | {aiid_info['license']} | 本地 `{aiid_info['local_snapshot']}`；远端最新 `{aiid_info['latest_remote_snapshot']}`（存在更新：`{aiid_info['has_newer_snapshot']}`） | 不覆盖历史快照；报道 `date_published` 常为 `T00:00:00Z` 需以原页面或日级保守口径核验 |",
        f"| **OECD AI Incidents** | {'正常' if oecd_aiaaic_info[0]['accessible'] else '受限'} (`{oecd_aiaaic_info[0]['http_status']}`) | OECD Terms | 复用本地 `18,071` 条，重挖产生 `{by_source.get('OECD', 0)}` 条新候选 | 聚合摘要含后期更新，不可直接充当历史交易特征 |",
        f"| **AIAAIC** | {'正常' if oecd_aiaaic_info[1]['accessible'] else '受限'} (`{oecd_aiaaic_info[1]['http_status']}`) | CC BY-SA 4.0 | 复用本地 `2,259` 条，重挖产生 `{by_source.get('AIAAIC', 0)}` 条新候选 | 需回溯原始媒体报道确认精确发布日 |",
        f"| **NHTSA 公开 API** | {'正常' if nhtsa_info['accessible'] else '受限'} ({nhtsa_info['requests_succeeded']}) | Public Domain | 检出 **{nhtsa_info['new_adas_recalls_found']}** 条 Tesla ADAS/Autopilot/FSD 安全召回 | `ReportReceivedDate` 为提交日，监管正式公开日需核验官方 PDF |",
        f"| **SEC EDGAR API** | {'正常' if sec_info['accessible'] else '受限'} ({sec_info['companies_succeeded']}) | Public Domain (Fair Access) | 扫描 2023+ 共 `{sec_info['total_8k_since_2023_scanned']}` 份 8-K，检出 Item 1.05 披露 `{sec_info['item_1_05_candidates_found']}` 条 | 需人工确认是否涉及 AI 系统安全，排除普通网络攻击与泛化风险提示 |",
        f"| **GDELT 2.0 Doc API** | {'正常' if gdelt_info['accessible'] else '受限'} ({gdelt_info['queries_succeeded']}) | GDELT Open Data | 定向检出 `{gdelt_info['clues_discovered']}` 条新闻 URL 线索 | Doc 2.0 仅支持近 3 个月滚动窗口，且 `seendate` 严禁替代原始发布时间 |",
        f"| **企业官方安全博客 RSS** | {'正常' if feeds_info['accessible'] else '受限'} | Official Public RSS | 检出 `{feeds_info['ai_security_clues_found']}` 条 AI 安全相关公告线索 | RSS 仅含近期滚动条目，历史长周期仍依赖本地库与 Wayback 存档 |",
        "",
        "## 2. 合并去重后新发现候选事件统计（`new_event_candidates.jsonl`）",
        "",
        f"- Stage0 重挖候选：`{summary['stage0_remine_candidates']:,}` 条",
        f"- 第五阶段外部渠道新增候选：`{summary['external_raw_candidates_discovered']:,}` 条",
        f"- 跨源去重合并：`{summary['dedup_removed']:,}` 条",
        f"- **最终独立新事件候选总数：`{summary['unique_new_event_candidates']:,}` 条**",
        "",
        "| 数据源 | 独立新候选数 |",
        "|---|---:|",
    ]
    for src, cnt in sorted(by_source.items(), key=lambda x: -x[1]):
        md.append(f"| `{src}` | {cnt:,} |")

    md.extend(
        [
            "",
            "## 3. 企业官方安全博客 RSS 逐渠道状态",
            "",
            "| 机构 | HTTP | 抓取条目数 | AI 安全命中数 | 错误/备注 |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for f in feeds_info["feeds"]:
        md.append(
            f"| {f['name']} | `{f['http_status']}` | {f['feed_items_seen']} | {f['ai_security_matched']} | `{f['error'] or 'ok'}` |"
        )

    (D1_REPORTS / "D1_EXTERNAL_SOURCE_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run_phase5_external_sources(), ensure_ascii=False, indent=2))
