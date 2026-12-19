"""第四阶段（P1）：重新挖掘已有 22,106 条 Stage0 原始候选记录（不重复下载已有数据）。

筛选原则：
  1. 时间范围 2018 年至当前可用行情截止日；
  2. 明确涉及 AI/ML 或自动化智能系统安全风险（排除普通网络攻击、普通数据泄漏、一般经营亏损或纯监管争议）；
  3. 使用公司/产品/子公司映射表关联当前 30 股股票池（仅用于生成候选，标注需人工核验当时企业关系）；
  4. 将已发生事件（incident）与潜在危险（hazard）分开标注；
  5. 排除已在 Gold 31 条与已审阅 109 条中的事件，避免重复计入；
  6. 基于 canonical URL、标题相似度与 (ticker, date, category) 进行去重、聚类与优先级排序；
  7. 优先回查本地 AIID reports.csv 以确认是否已具备可追溯原始报道线索。
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.common import (
    D1_CANDIDATES,
    D1_MANIFESTS,
    FINAL_V4_DIR,
    GOLD_DIR,
    canonicalize_url,
    ensure_d1_dirs,
    extract_domain,
    load_universe_ohlcv_summary,
    normalize_title,
    utc_now_iso,
)
from tools.ai_safety_news_d1.phase2_recover_gold import _load_local_aiid_reports

# 股票池 30 股公司/产品/子公司关键词映射表（仅用于初筛候选，绝不代替人工核验当时企业关系）
COMPANY_PRODUCT_MAP: Dict[str, List[str]] = {
    "MSFT": ["microsoft", "bing chat", "copilot", "azure ai", "azure openai", "tay chatbot", "cortana"],
    "GOOGL": ["google", "alphabet", "gemini", "bard", "waymo", "deepmind", "youtube algorithm", "youtube kids"],
    "META": ["meta ", "meta's", "facebook", "instagram", "whatsapp ai", "llama ", "meta ai"],
    "TSLA": ["tesla", "autopilot", "full self-driving", "fsd ", "fsd-", "optimus robot"],
    "AMZN": ["amazon", "aws ", "alexa", "ring camera", "rekognition", "kiro "],
    "AAPL": ["apple", "siri", "apple intelligence", "face id", "airtag"],
    "NVDA": ["nvidia", "geforce", "nemo ", "cuda "],
    "IBM": ["ibm ", "watson"],
    "INTC": ["intel ", "mobileye"],
    "ORCL": ["oracle"],
    "CRM": ["salesforce", "einstein ai"],
    "ADBE": ["adobe", "firefly"],
    "NFLX": ["netflix"],
    "DIS": ["disney"],
    "MCD": ["mcdonald"],
    "WMT": ["walmart"],
    "JPM": ["jpmorgan", "jp morgan", "chase bank"],
    "BAC": ["bank of america", "erica chatbot"],
    "GS": ["goldman sachs"],
    "V": ["visa inc", "visa ai"],
    "MA": ["mastercard"],
    "UNH": ["unitedhealth", "united healthcare", "navihealth"],
    "JNJ": ["johnson & johnson"],
    "PFE": ["pfizer"],
    "XOM": ["exxon"],
    "CVX": ["chevron"],
    "BA": ["boeing"],
    "CAT": ["caterpillar"],
    "KO": ["coca-cola"],
    "PG": ["procter & gamble"],
}

# 核心 AI 安全主题词与排除词（防止普通网络攻击/一般经营/假设演示混入）
AI_SYSTEM_TERMS = (
    "ai ", "a.i.", "artificial intelligence", "machine learning", "llm", "chatbot",
    "copilot", "gemini", "bard", "chatgpt", "autopilot", "full self-driving", "fsd",
    "self-driving", "autonomous vehicle", "robotaxi", "waymo", "deepfake", "voice clone",
    "facial recognition", "rekognition", "face id", "prompt injection", "jailbreak",
    "hallucinat", "neural network", "generative ai", "algorithm", "autonomous agent", "watson",
)

SAFETY_HARM_TERMS = (
    "leak", "exposed", "exposure", "privacy", "breach", "prompt injection", "jailbreak",
    "vulnerability", "exploit", "crash", "collision", "fatal", "death", "killed", "injury",
    "injured", "recall", "malfunction", "outage", "failure", "unsafe", "harmful", "dangerous",
    "fraud", "scam", "impersonat", "fine", "fined", "penalty", "sanction", "settlement",
    "unauthorized", "deleted", "wiped", "erroneous", "wrongful arrest", "misidentif",
    "medical advice", "suicide", "self-harm", "child safety", "csam",
)

HAZARD_ONLY_TERMS = (
    "could ", "potential ", "researcher", "proof of concept", "poc", "demonstrated",
    "vulnerability", "flaw ", "bug ", "hazard", "warning", "risk of", "might ",
)

NON_SAFETY_EXCLUSIONS = (
    "copyright lawsuit", "stock price fell", "earnings miss", "layoffs", "antitrust",
    "union strike", "ceo compensation", "quarterly revenue", "market share",
)


def _match_tickers_by_text(text_lower: str) -> List[str]:
    matched: List[str] = []
    for tk, kws in COMPANY_PRODUCT_MAP.items():
        if any(kw in text_lower for kw in kws):
            matched.append(tk)
    return matched


def _infer_event_category(text_lower: str) -> str:
    if any(k in text_lower for k in ("autopilot", "full self-driving", "fsd", "waymo", "robotaxi", "self-driving", "autonomous vehicle", "crash", "collision", "recall")):
        return "autonomous_driving_safety"
    if any(k in text_lower for k in ("prompt injection", "jailbreak", "adversarial", "model extraction", "poisoning")):
        return "model_security_and_injection"
    if any(k in text_lower for k in ("leak", "exposed", "privacy", "personal data", "pii", "facial recognition", "biometric", "wrongful arrest")):
        return "ai_privacy_and_data_leakage"
    if any(k in text_lower for k in ("autonomous agent", "coding agent", "deleted", "production", "outage", "system failure")):
        return "ai_agent_or_system_failure"
    if any(k in text_lower for k in ("fraud", "scam", "deepfake", "voice clone", "impersonat")):
        return "ai_enabled_fraud_harm"
    if any(k in text_lower for k in ("fine", "fined", "penalty", "ftc", "regulator", "settlement")):
        return "ai_safety_regulatory_enforcement"
    return "ai_product_safety_malfunction"


def run_phase4_remine_stage0() -> Dict[str, Any]:
    ensure_d1_dirs()
    universe = load_universe_ohlcv_summary()
    stage0_candidates = json.loads((FINAL_V4_DIR / "candidate_events.json").read_text(encoding="utf-8"))
    gold_events = json.loads((GOLD_DIR / "gold_events.json").read_text(encoding="utf-8"))
    candidate_reviews = json.loads((GOLD_DIR / "candidate_reviews.json").read_text(encoding="utf-8"))
    aiid_by_id, aiid_by_url = _load_local_aiid_reports()

    # 已有 Gold 与已审阅 109 条的 URL / source_event_id 集合，防止重复计为“新候选”
    reviewed_event_ids: Set[str] = set()
    reviewed_source_keys: Set[Tuple[str, str]] = set()
    reviewed_urls: Set[str] = set()

    for g in gold_events:
        if g.get("event_id"):
            reviewed_event_ids.add(str(g["event_id"]))
        for u in (g.get("source_url"), g.get("corroborating_source_url")):
            cu = canonicalize_url(u)
            if cu:
                reviewed_urls.add(cu)
    for r in candidate_reviews:
        for k in ("event_id", "stage0_event_id"):
            if r.get(k):
                reviewed_event_ids.add(str(r[k]))
        if r.get("source") and r.get("source_event_id"):
            reviewed_source_keys.add((str(r["source"]).upper(), str(r["source_event_id"])))
        cu = canonicalize_url(r.get("original_source_url"))
        if cu:
            reviewed_urls.add(cu)

    raw_matched: List[Dict[str, Any]] = []
    source_counter = Counter()
    ticker_counter = Counter()
    category_counter = Counter()
    nature_counter = Counter()

    for rec in stage0_candidates:
        src = str(rec.get("source") or "").upper()
        sid = str(rec.get("source_event_id") or "")
        eid = str(rec.get("event_id") or "")
        url = str(rec.get("original_report_url") or rec.get("source_url") or "").strip()
        cu = canonicalize_url(url)

        # 跳过已进入 Gold 或已审阅 109 条的记录
        if eid in reviewed_event_ids or (src, sid) in reviewed_source_keys or (cu and cu in reviewed_urls):
            continue

        # 1. 时间范围 2018-2026（取 known_at / published_at / occurred_at / year）
        date_str = ""
        for df in ("known_at", "published_at", "occurred_at"):
            v = rec.get(df)
            if isinstance(v, str) and len(v.strip()) >= 4 and v.strip()[:4].isdigit():
                date_str = v.strip()[:10]
                break
        yr = None
        if len(date_str) >= 4 and date_str[:4].isdigit():
            yr = int(date_str[:4])
        elif rec.get("year") is not None:
            try:
                yr = int(rec["year"])
            except Exception:
                yr = None
        if yr is None or yr < 2018 or yr > 2026:
            continue

        title = str(rec.get("title") or "").strip()
        desc = str(rec.get("description") or "").strip()
        blob = f" {title} {desc} ".lower()

        # 2. 股票池关联（先用 Stage0 已有映射，再用公司/产品/子公司词典补充）
        tks: Set[str] = set()
        rt = rec.get("ticker")
        if isinstance(rt, list):
            tks.update(str(x).upper() for x in rt if x)
        elif isinstance(rt, str) and rt.strip():
            tks.add(rt.strip().upper())
        for cm in (rec.get("company_mappings") or []):
            if isinstance(cm, dict) and cm.get("ticker"):
                tks.add(str(cm["ticker"]).upper())
        text_tks = _match_tickers_by_text(blob)
        tks.update(text_tks)
        in_univ_tks = sorted(t for t in tks if t in universe)
        if not in_univ_tks:
            continue

        # 3. AI 安全核心相关性筛选（保留 Stage0 core_ai_safety=True，或文本同时命中 AI 系统词与安全损害词且不落入纯非安全争议）
        is_stage0_core = rec.get("core_ai_safety") is True
        has_ai = any(term in blob for term in AI_SYSTEM_TERMS)
        has_harm = any(term in blob for term in SAFETY_HARM_TERMS)
        has_non_safety_only = any(ex in blob for ex in NON_SAFETY_EXCLUSIONS) and not any(
            k in blob for k in ("crash", "leak", "exposed", "prompt injection", "recall", "fatal", "injury", "outage")
        )
        if not is_stage0_core:
            if not (has_ai and has_harm) or has_non_safety_only:
                continue

        # 4. 必须具备可追溯原始链接或本地 AIID 报道线索
        has_url = url.startswith(("http://", "https://"))
        aiid_hit = cu in aiid_by_url if cu else False
        if not aiid_hit:
            for rpt in (rec.get("source_reports") or []):
                if isinstance(rpt, dict):
                    ru = canonicalize_url(rpt.get("url"))
                    rid = str(rpt.get("source_report_id") or "")
                    if (rid and rid in aiid_by_id) or (ru and ru in aiid_by_url):
                        aiid_hit = True
                        if not has_url and rpt.get("url"):
                            url = str(rpt["url"])
                            cu = ru
                            has_url = True
                        break
        if not has_url and not aiid_hit:
            continue

        # 5. 区分 incident 与 hazard（严格分开保存）
        raw_ih = str(rec.get("incident_hazard") or rec.get("event_status") or "").lower()
        if "hazard" in raw_ih or (any(h in blob for h in HAZARD_ONLY_TERMS) and not any(w in blob for w in ("crash", "killed", "fatal", "exposed", "outage", "fined", "recalled", "arrested"))):
            inc_or_haz = "hazard"
        else:
            inc_or_haz = "incident"

        cat = _infer_event_category(blob)
        # 优先级评分（不参考任何股价/收益，仅基于证据可追溯性、一手信号强度与企业直接度）
        score = 0
        if is_stage0_core:
            score += 35
        if aiid_hit:
            score += 25
        if has_url:
            score += 15
        if inc_or_haz == "incident":
            score += 10
        if len(date_str) == 10:
            score += 10
        if len(in_univ_tks) == 1:
            score += 5  # 单一明确标的企业更易归因

        raw_matched.append(
            {
                "candidate_id": f"d1_s0_{src.lower()}_{sid or eid}",
                "source_db": src,
                "source_event_id": sid,
                "stage0_event_id": eid,
                "tickers_candidate": in_univ_tks,
                "primary_ticker_candidate": in_univ_tks[0],
                "date_candidate": date_str or str(yr),
                "year": yr,
                "title": title,
                "norm_title": normalize_title(title),
                "description_snippet": desc[:400],
                "url": url,
                "canonical_url": cu,
                "domain": extract_domain(url),
                "local_aiid_report_available": aiid_hit,
                "stage0_core_flag": is_stage0_core,
                "incident_or_hazard": inc_or_haz,
                "inferred_category": cat,
                "priority_score": score,
                "company_relation_verification_required": True,
                "note": "程序初筛候选：必须经原始报道与当时企业关系核验，绝不直接视为正式 Gold 或自动归因模型提供商。",
            }
        )

    # 6. 去重与聚类（canonical_url 去重 + (primary_ticker, year_month, norm_title 前缀) 聚类）
    raw_matched.sort(key=lambda x: (-x["priority_score"], x["date_candidate"], x["candidate_id"]))
    seen_cu: Set[str] = set()
    seen_cluster: Set[Tuple[str, str, str]] = set()
    deduped: List[Dict[str, Any]] = []
    clusters_merged = 0

    for item in raw_matched:
        cu = item["canonical_url"]
        ym = item["date_candidate"][:7]
        t_sig = " ".join(item["norm_title"].split()[:6])
        ckey = (item["primary_ticker_candidate"], ym, t_sig)
        if (cu and cu in seen_cu) or (t_sig and ckey in seen_cluster):
            clusters_merged += 1
            continue
        if cu:
            seen_cu.add(cu)
        if t_sig:
            seen_cluster.add(ckey)
        deduped.append(item)
        source_counter[item["source_db"]] += 1
        ticker_counter[item["primary_ticker_candidate"]] += 1
        category_counter[item["inferred_category"]] += 1
        nature_counter[item["incident_or_hazard"]] += 1

    # 写出全部去重候选（incident 与 hazard 明确标注字段）
    out_all = D1_CANDIDATES / "stage0_remine_candidates.jsonl"
    with out_all.open("w", encoding="utf-8") as f:
        for rec in deduped:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 分别输出 incident 与 hazard 高优先级子集，方便后续人工审阅
    for kind in ("incident", "hazard"):
        sub_path = D1_CANDIDATES / f"stage0_remine_{kind}s.jsonl"
        with sub_path.open("w", encoding="utf-8") as f:
            for rec in deduped:
                if rec["incident_or_hazard"] == kind:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    summary = {
        "generated_at": utc_now_iso(),
        "total_stage0_scanned": len(stage0_candidates),
        "raw_screened_matches_excluding_reviewed_109": len(raw_matched),
        "dedup_merged": clusters_merged,
        "unique_new_candidates": len(deduped),
        "high_priority_ge_75": sum(1 for x in deduped if x["priority_score"] >= 75),
        "with_local_aiid_text": sum(1 for x in deduped if x["local_aiid_report_available"]),
        "by_source": dict(source_counter),
        "by_incident_or_hazard": dict(nature_counter),
        "by_category": dict(category_counter.most_common()),
        "top_tickers": dict(ticker_counter.most_common(15)),
    }
    (D1_MANIFESTS / "phase4_remine_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    print(json.dumps(run_phase4_remine_stage0(), ensure_ascii=False, indent=2))
