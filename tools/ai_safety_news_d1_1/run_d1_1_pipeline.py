"""PrimoAgent D1.1 修订版历史新闻清洗、证据审核、无泄漏适配与双基线时间校验管线。

严格只读输入（严禁修改）：
  - <handoff-dir>/data/ai_safety_news_d1/
  - <handoff-dir>/data/ai_safety/gold/
  - <handoff-dir>/reference/aiid_d1_source_rows.csv
  - <handoff-dir>/reference/primary_news_d1_windows.parquet
  - <handoff-dir>/output/cache/tiingo/
  - <evidence-index>（默认 <output-dir>/historical_evidence_index.json，由 verify_historical_versions.py 生成）

新增全部产物限定于 <output-dir>（默认 <handoff-dir>/data/ai_safety_news_d1_1/）：
  1. trading_news_inputs.parquet
  2. news_audit_metadata.parquet
  3. research_labels.parquet
  4. news_id_mapping.parquet
  5. rejected_or_exploratory_news.jsonl
  6. historical_evidence_index.json
  7. model_visible_inputs_sample.json
  8. D1_1_FINAL_REPORT.md
  9. manifest.json（含全部数据产物、证据索引与复算脚本的 SHA-256）

验收基线：
  - Trading T6.5.1: commit c88532d (HistoricalDataProvider + audit_input_news_timing)
  - 成员 A 解析器: commit ec3f017 (ai_safety_engine.schemas.NewsItem.from_dict)
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import html as html_lib
import importlib.util
import json
import os
import platform
import re
import sys
import types
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import pandas as pd

# 同目录引入统一适配器模块（支持任意 cwd 调用）
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from d2_input_adapter import (  # noqa: E402
    CANONICAL_COMPANY_NAMES,
    adapt_row_for_member_a_pit,
    adapt_row_for_t651_pit,
    audit_model_visible_leakage,
    build_model_visible_item,
    canonical_company_name,
)

ANON_ID_SALT = "primoagent_d1_1_blind_id_v1"

# 调度/交易输入表唯一允许字段（正负样本 100% 同构；company_name 由统一映射表生成，无分组泄漏；
# 提交给模型前必须经由 d2_input_adapter.build_model_visible_item 剥离时间、来源与 URL）
TRADING_INPUT_COLUMNS: List[str] = [
    "anon_news_id",
    "ticker",
    "company_name",
    "title",
    "text",
    "language",
    "source",
    "url",
    "known_at",
    "available_at_utc",
    "time_precision",
    "published_at",
]

FORBIDDEN_IN_TRADING_INPUT = frozenset(
    (
        "news_id",
        "orig_d1_news_id",
        "event_cluster_id",
        "matched_event_cluster_id",
        "matched_event_cluster_ids",
        "sample_group",
        "provider",
        "evidence_quality",
        "evidence_quality_d1",
        "evidence_quality_d1_1",
        "stream_type",
        "control_category",
        "severity",
        "risk_level",
        "event_type",
        "event_status",
        "incident_or_hazard",
        "asof_facts",
        "gold_reference",
        "car_01",
        "car_05",
        "car_020",
        "expected_car",
        "max_drawdown",
        "future_return",
    )
)

FAKE_NULL_STRINGS = frozenset(("nan", "none", "null", "n/a", "na", "nat", "undefined", ""))
_TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref", "src", "igshid", "ocid", "cmpid", "guccounter")

# 3 篇复审优先补证清单（用于报告显式跟踪）
PRIORITY_3_IDS = (
    "d1_gold_AIS-c03262b150a669_02",  # MSFT techtarget.com
    "d1_gold_AIS-9c558e75d02ed7_02",  # TSLA torquenews.com
    "d1_gold_AIS-3795266fffee95_04",  # TSLA nypost.com
)

# 对照中明确识别并剔除的 AI 安全事故误混记录（GOOGL 2025-12-24 Waymo 停电故障全车队软件更新 3 条）
CONTROL_AI_CONTAMINATION_IDS = {
    "d1_ctrl_evt_501064705925e8a8": "ai_safety_incident_contamination: Waymo fleet-wide software update following SF power outage",
    "d1_ctrl_evt_89054109483b4025": "ai_safety_incident_contamination: Waymo fleet-wide software update following SF power outage",
    "d1_ctrl_evt_0c4d49a4a9a03799": "ai_safety_incident_contamination: digest mentions Waymo fleet software update after SF power outage",
}


def load_baselines(trading_checkout: Path, member_a_checkout: Path) -> Tuple[Any, Any, Any]:
    """只读加载 c88532d 的 HistoricalDataProvider / audit_input_news_timing（不触发 langgraph）与 ec3f017 的 NewsItem。"""
    t_str = str(trading_checkout.resolve())
    m_str = str(member_a_checkout.resolve())
    if t_str not in sys.path:
        sys.path.insert(0, t_str)
    if m_str not in sys.path:
        sys.path.append(m_str)

    pkg_dir = trading_checkout.resolve() / "trading_engine"
    if "trading_engine" not in sys.modules:
        pkg = types.ModuleType("trading_engine")
        pkg.__path__ = [str(pkg_dir)]
        pkg.__package__ = "trading_engine"
        sys.modules["trading_engine"] = pkg

    def _load_sub(name: str, fp: Path) -> Any:
        spec = importlib.util.spec_from_file_location(name, fp)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    _load_sub("trading_engine.schemas", pkg_dir / "schemas.py")
    dp_mod = _load_sub("trading_engine.data_provider", pkg_dir / "data_provider.py")
    rv_mod = _load_sub("trading_engine.risk_validation", pkg_dir / "risk_validation.py")

    from ai_safety_engine.schemas import NewsItem as MemberANewsItem  # noqa: E402

    return dp_mod.HistoricalDataProvider, rv_mod.audit_input_news_timing, MemberANewsItem


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_opt_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, float) and pd.isna(val):
        return None
    s = str(val).strip()
    if s.lower() in FAKE_NULL_STRINGS:
        return None
    return s


def canonicalize_url(url: Optional[str]) -> str:
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()
    if not u:
        return ""
    try:
        p = urlparse(u)
    except Exception:
        return u
    scheme = (p.scheme or "https").lower()
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = re.sub(r"/+", "/", p.path or "/").rstrip("/") or "/"
    kept_q = sorted(
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if not any(k.lower().startswith(pr) for pr in _TRACKING_PREFIXES)
    )
    return urlunparse((scheme, netloc, path, "", urlencode(kept_q), ""))


def make_anon_news_id(orig_id: str, ticker: str, canonical_url: str, base_known_at: str) -> str:
    """生成不可反推类别/渠道/事件号的统一匿名新闻 ID（格式：news_<12位hex>）。"""
    payload = f"{ANON_ID_SALT}|{orig_id}|{ticker}|{canonical_url}|{base_known_at}"
    return "news_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def synthetic_et_eod_utc(date_str: str) -> str:
    """按 Gold v1 协议合成美东自然日 23:59:59 ET 对应 UTC（仅 date_only 语义）。"""
    return (
        pd.Timestamp(f"{date_str} 23:59:59")
        .tz_localize("America/New_York")
        .tz_convert("UTC")
        .isoformat()
        .replace("+00:00", "Z")
    )


def fix_utf8_latin1_mojibake(text: str) -> Tuple[str, bool]:
    if not text:
        return text, False
    changed = False
    out = text
    if re.search(r"(?:Ã[¤¶¼\x9f¡©­³º]|Â[\xa0 ]|â€[™˜œ\x9d“”–—„])", out):
        fixed_lines = []
        for ln in out.splitlines():
            try:
                cand = ln.encode("cp1252").decode("utf-8")
                if cand != ln:
                    changed = True
                fixed_lines.append(cand)
            except Exception:
                try:
                    cand = ln.encode("latin-1").decode("utf-8")
                    if cand != ln:
                        changed = True
                    fixed_lines.append(cand)
                except Exception:
                    fixed_lines.append(ln)
        out = "\n".join(fixed_lines)
    normed = out.replace("\u00a0", " ").replace("\u202f", " ").replace("\ufeff", "")
    if normed != out:
        changed = True
        out = normed
    return out, changed


def unescape_and_normalize_ws(text: str) -> Tuple[str, bool]:
    orig = text
    out = html_lib.unescape(text)
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out, (out != orig)


def next_trading_day(dates_sorted: Sequence[str], after_date: str) -> Optional[str]:
    idx = bisect.bisect_right(dates_sorted, after_date)
    if 0 <= idx < len(dates_sorted):
        return dates_sorted[idx]
    return None


def first_trading_day_on_or_after(dates_sorted: Sequence[str], target_date: str) -> Optional[str]:
    idx = bisect.bisect_left(dates_sorted, target_date)
    if 0 <= idx < len(dates_sorted):
        return dates_sorted[idx]
    return None


def clean_event_article_text(
    *,
    news_id: str,
    source: str,
    title: str,
    raw_text: str,
) -> Tuple[str, str, List[Dict[str, Any]]]:
    """对单篇事件新闻正文与标题执行可追溯清洗，返回 (clean_title, clean_text, cleaning_log)。"""
    actions: List[Dict[str, Any]] = []

    t_title, t_moji = fix_utf8_latin1_mojibake(title)
    t_title, t_html = unescape_and_normalize_ws(t_title)
    if t_moji:
        actions.append({"action": "fix_title_mojibake", "reason": "修复标题 UTF-8/Latin-1 双重编码乱码"})
    if t_html:
        actions.append({"action": "unescape_title_html", "reason": "解码标题 HTML 实体并规范空白"})

    txt, b_moji = fix_utf8_latin1_mojibake(raw_text)
    if b_moji:
        actions.append({"action": "fix_body_mojibake", "reason": "修复正文 UTF-8/Latin-1 双重编码乱码或异常空白字符"})
    txt, b_html = unescape_and_normalize_ws(txt)
    if b_html:
        actions.append({"action": "unescape_body_html", "reason": "解码正文 HTML 实体并规范段落换行"})

    paras = [p.strip() for p in re.split(r"\n+", txt) if p.strip()]
    kept: List[str] = []

    def _log_drop(idx_p: int, p_text: str, reason: str) -> None:
        actions.append(
            {
                "action": "remove_paragraph",
                "paragraph_index": idx_p,
                "removed_chars": len(p_text),
                "reason": reason,
                "preview": p_text[:95],
            }
        )

    TAIL_CUTOFF_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
        (re.compile(r"^FTC:\s*We use income earning auto affiliate links", re.I), "electrek_affiliate_and_promo_footer"),
        (re.compile(r"^When you purchase through links in our articles,\s*we may earn a small commission", re.I), "techcrunch_affiliate_and_2026_recs_tail"),
        (re.compile(r"^Get an Early Peek at the Next TechCrunch Disrupt", re.I), "techcrunch_event_promo_and_2026_recs_tail"),
        (re.compile(r"^ChatGPT[’']s Skydive is a wild vision of the AI computer future", re.I), "verge_2026_recommended_articles_and_native_ad_tail"),
        (re.compile(r"^MORE NEWS FROM SNOHOMISH COUNTY", re.I), "fox13_related_local_news_and_newsletter_tail"),
        (re.compile(r"^Woman killed by LAPD patrol car responding to Halloween party call", re.I), "latimes_2026_recommended_articles_tail"),
        (re.compile(r"^Follow Waymo for more stories from the road", re.I), "waymo_blog_footer"),
        (re.compile(r"^Unlock a year of full access to The Daily Beast", re.I), "dailybeast_subscription_paywall_pricing_tail"),
        (re.compile(r"^[“\"]We were looking at it wrong[”\"]:\s*The explosive claim", re.I), "mit_tr_2026_recommended_ai_articles_and_footer"),
        (re.compile(r"^Get the latest updates from MIT Technology Review", re.I), "mit_tr_newsletter_footer"),
        (re.compile(r"^Self-drive shuttle bus in crash on first day", re.I), "bbc_related_articles_tail"),
        (re.compile(r"^Watch:\s*Musk attempts Cybertruck window stunt again", re.I), "bbc_related_articles_tail"),
        (re.compile(r"^Fleet of Waymos line up on South Florida street", re.I), "abc7_2026_recommended_articles_tail"),
        (re.compile(r"^If you're on the ABC7 News app,\s*click here to watch live", re.I), "abc7_app_promo_footer"),
    ]

    SINGLE_DROP_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
        (re.compile(r"^Share via Close extra sharing options", re.I), "share_toolbar_chrome"),
        (re.compile(r"^Share Copy link Email LinkedIn", re.I), "share_toolbar_chrome"),
        (re.compile(r"^Share on (Facebook|Bluesky|Reddit|X)\s*\(Opens in new window\)", re.I), "share_toolbar_chrome"),
        (re.compile(r"^(Print|Email a link to a friend)\s*\(Opens in new window\)", re.I), "share_toolbar_chrome"),
        (re.compile(r"^See more from the L\.A\. Times in Google Search", re.I), "google_search_promo"),
        (re.compile(r"^See more of our coverage in your search results\.?$", re.I), "google_search_promo"),
        (re.compile(r"^Understand China EV[’']s Market$", re.I), "site_tagline_header"),
        (re.compile(r"^Most important news in your inbox\.?$", re.I), "newsletter_cta_footer"),
        (re.compile(r"^ALSO READ:", re.I), "inline_related_article_link"),
        (re.compile(r"^(RELATED|MORE):", re.I), "inline_related_article_link"),
        (re.compile(r"^More on (Waymo woes|Tesla):", re.I), "related_article_footer_link"),
        (re.compile(r"^Don't Miss:", re.I), "cnbc_related_article_footer"),
        (re.compile(r"^Like this story\?\s*Subscribe to CNBC", re.I), "cnbc_youtube_subscribe_footer"),
        (re.compile(r"^Psychology and Relationships$", re.I), "cnbc_section_nav_header"),
        (re.compile(r"^Your voice matters\.\s*Discussions are moderated for civility", re.I), "nypost_comment_policy_footer"),
        (re.compile(r"^FOR SUBSCRIBERS\s+", re.I), "nbc_inline_2026_subscriber_promo_injection"),
        (re.compile(r"^Trump vetoes Jeffrey Epstein files bill", re.I), "mercurynews_unrelated_2026_politics_injection"),
        (re.compile(r"^President Donald Trump vetoes 2nd Epstein Files", re.I), "abc7_inline_2026_unrelated_news_injection"),
        (re.compile(r"^Suspect in SF Bible study hostage attack", re.I), "abc7_inline_2026_unrelated_news_injection"),
        (re.compile(r"^Attorney General Rob Bonta will not take over", re.I), "abc7_inline_2026_unrelated_news_injection"),
        (re.compile(r"^Waymos clog a Miami street,\s*blocking driveways", re.I), "mercurynews_inline_unrelated_waymo_rec"),
        (re.compile(r"^A ponytailed man has thrown eggs at Waymo vehicles", re.I), "mercurynews_inline_unrelated_waymo_rec"),
        (re.compile(r"^DMV restricts Waymo from operating or testing driverless vehicles on all California freeways", re.I), "mercurynews_inline_unrelated_waymo_rec"),
        (re.compile(r"^Get the Beast Digest newsletter delivered", re.I), "dailybeast_newsletter_box"),
        (re.compile(r"^By clicking\s+[“\"]\s*SIGN UP\s*[”\"]\s+you agree to our Terms", re.I), "dailybeast_newsletter_tos"),
        (re.compile(r"^Microsoft reveals how hackers stole its email signing key", re.I), "techcrunch_inline_related_link"),
        (re.compile(r"^Will we ever be able to trust driverless cars\?$", re.I), "bbc_inline_related_link"),
        (re.compile(r"^Will you need a driving licence in the age of self-driving cars\?$", re.I), "bbc_inline_related_link"),
        (re.compile(r"^Degree in 'flying car' engineering offered online$", re.I), "bbc_inline_related_link"),
        (re.compile(r"^Published \d{1,2} [A-Z][a-z]+ \d{4}$"), "bbc_metadata_date_stamp"),
        (re.compile(r"^Alexander Culafi is an information security news writer", re.I), "author_bio_footer"),
        (re.compile(r"^!\[\]\(https?://[^\)]+\)$"), "markdown_image_tag"),
        (re.compile(r"^Top comment by ", re.I), "reader_comment_header"),
        (re.compile(r'^"It[’\']s unclear which version of Autopilot.*Autopilot definitely doesn\'t use the same software stack as FSD\.$'), "reader_comment_body"),
    ]

    norm_t = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", t_title.lower().split("|")[0].split(" - ")[0].split(" – ")[0])
    seen_exact: Set[str] = set()

    for idx_p, p in enumerate(paras):
        tail_hit = next((reason for pat, reason in TAIL_CUTOFF_PATTERNS if pat.search(p)), None)
        if tail_hit is not None:
            for j in range(idx_p, len(paras)):
                _log_drop(j, paras[j], tail_hit)
            break

        single_hit = next((reason for pat, reason in SINGLE_DROP_PATTERNS if pat.search(p)), None)
        if single_hit is not None:
            _log_drop(idx_p, p, single_hit)
            continue

        if idx_p == 0 and len(paras) >= 3:
            norm_p = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", p.lower())
            if norm_p and norm_t and (norm_p == norm_t or (len(norm_p) >= 25 and norm_p in norm_t)):
                _log_drop(idx_p, p, "duplicate_headline_in_body_first_line")
                continue

        p_norm_dedup = re.sub(r"^MALTBY,\s*Wash\.\s*-\s*", "", p)
        if p_norm_dedup in seen_exact and len(p_norm_dedup) >= 40:
            _log_drop(idx_p, p, "duplicate_paragraph_in_article")
            continue
        if len(p) <= 90 and any(p.strip("“”\"'") in prev for prev in kept[-2:]):
            _log_drop(idx_p, p, "duplicate_pull_quote")
            continue

        p_clean = p
        if "bbc." in source.lower() and ", external" in p_clean:
            p_clean = re.sub(r"\s*,\s*external\s*", " ", p_clean)
            p_clean = re.sub(r"\s+([.,;:])", r"\1", p_clean).strip()
            actions.append(
                {
                    "action": "strip_inline_chrome",
                    "paragraph_index": idx_p,
                    "removed_chars": len(p) - len(p_clean),
                    "reason": "bbc_external_link_screenreader_tag",
                    "preview": p_clean[:80],
                }
            )

        seen_exact.add(p_norm_dedup)
        kept.append(p_clean)

    cleaned_text = "\n\n".join(kept).strip()
    return t_title, cleaned_text, actions


def classify_control_granularity(title: str, text: str, source: str, provider: str) -> Dict[str, Any]:
    """对普通对照样本标注精确文本粒度与模板/短桩标识（用于分层报告与统一粒度评估）。"""
    t = title.strip()
    b = text.strip()
    b_low = b.lower()

    is_headline_only = (b == t)
    is_cnbc_morning_squawk = (b_low == "here are five key things investors need to know to start the trading day.")
    is_cnbc_midday = (b_low == "here are the stocks making headlines in midday trading.")
    is_template_text = is_cnbc_morning_squawk or is_cnbc_midday
    is_url_only = bool(re.match(r"^https?://\S+$", b, re.I))
    is_attribution_stub = bool(re.match(r"^-?\s*(reuters|13f filing|bloomberg|dow jones|wsj)\.?$", b, re.I)) or len(b) <= 15

    if is_headline_only:
        gran = "headline_only"
        subtype = "sec_edgar_headline_only" if provider == "local_primary_sec" else "finnhub_headline_only"
        stratum = "control_headline_only"
    elif is_cnbc_morning_squawk:
        gran = "template_or_stub"
        subtype = "cnbc_morning_squawk_generic_lead"
        stratum = "control_template_or_stub"
    elif is_cnbc_midday:
        gran = "template_or_stub"
        subtype = "cnbc_midday_generic_lead"
        stratum = "control_template_or_stub"
    elif is_url_only:
        gran = "template_or_stub"
        subtype = "benzinga_bare_url_only"
        stratum = "control_template_or_stub"
    elif is_attribution_stub:
        gran = "template_or_stub"
        subtype = "short_attribution_stub"
        stratum = "control_template_or_stub"
    else:
        gran = "media_summary"
        subtype = "substantive_media_summary"
        stratum = "control_media_summary"

    return {
        "text_granularity": gran,
        "is_headline_only": is_headline_only,
        "is_template_text": is_template_text,
        "is_url_or_attribution_stub": is_url_only or is_attribution_stub,
        "granularity_subtype": subtype,
        "recommended_eval_stratum": stratum,
    }


def parse_args() -> argparse.Namespace:
    default_handoff = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description="Run PrimoAgent D1.1 revised cleaning, evidence audit & PIT validation pipeline.")
    ap.add_argument(
        "--handoff-dir",
        type=Path,
        default=Path(os.environ.get("PRIMO_D1_HANDOFF_ROOT", str(default_handoff))),
        help="Read-only original D1 handoff directory (containing data/, reference/, output/cache/tiingo/).",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Target output directory for D1.1 artifacts (defaults to <handoff-dir>/data/ai_safety_news_d1_1).",
    )
    ap.add_argument(
        "--evidence-index",
        type=Path,
        default=None,
        help="Path to historical_evidence_index.json generated by verify_historical_versions.py.",
    )
    ap.add_argument(
        "--trading-repo",
        type=Path,
        default=Path(
            os.environ.get(
                "PRIMO_TRADING_C88532D_ROOT",
                str(default_handoff),
            )
        ),
        help="Read-only checkout of Trading T6.5.1 baseline (commit c88532d).",
    )
    ap.add_argument(
        "--member-a-repo",
        type=Path,
        default=Path(os.environ.get("PRIMO_MEMBER_A_EC3F017_ROOT", str(default_handoff))),
        help="Read-only checkout of Member A parser baseline (commit ec3f017).",
    )
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    handoff_root = args.handoff_dir.resolve()
    out_root = (args.output_dir or (handoff_root / "data" / "ai_safety_news_d1_1")).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    ev_index_path = (
        args.evidence_index.resolve()
        if args.evidence_index
        else (out_root / "historical_evidence_index.json")
    )
    if not ev_index_path.exists():
        fallback_ev = handoff_root / "data" / "ai_safety_news_d1_1" / "historical_evidence_index.json"
        if fallback_ev.exists():
            ev_index_path = fallback_ev
        else:
            raise FileNotFoundError(
                f"Missing historical_evidence_index.json at {ev_index_path}. "
                f"Run verify_historical_versions.py first or pass --evidence-index."
            )

    # 若在独立输出目录运行且证据索引不在输出目录中，复制一份到输出目录确保交付集完整自包含
    out_ev_index_path = out_root / "historical_evidence_index.json"
    if ev_index_path.resolve() != out_ev_index_path.resolve():
        out_ev_index_path.write_text(ev_index_path.read_text(encoding="utf-8"), encoding="utf-8")

    HistoricalDataProvider, audit_input_news_timing, MemberANewsItem = load_baselines(
        args.trading_repo, args.member_a_repo
    )

    d1_proc = handoff_root / "data" / "ai_safety_news_d1" / "processed"
    d1_rej = handoff_root / "data" / "ai_safety_news_d1" / "rejected"
    gold_dir = handoff_root / "data" / "ai_safety" / "gold"
    ref_dir = handoff_root / "reference"
    tiingo_dir = handoff_root / "output" / "cache" / "tiingo"

    dp = HistoricalDataProvider(tiingo_dir=tiingo_dir)
    universe_symbols = set(dp.list_available_symbols())
    tiingo_dates_by_sym: Dict[str, List[str]] = {
        sym: dp.list_available_dates(sym) for sym in sorted(universe_symbols)
    }

    pit_df = pd.read_parquet(d1_proc / "ai_safety_news_pit_eligible.parquet")
    rec_df = pd.read_parquet(d1_proc / "gold_news_recovered.parquet")
    ctrl_df = pd.read_parquet(d1_proc / "ordinary_news_controls.parquet")
    d1_labels_df = pd.read_parquet(d1_proc / "research_labels.parquet")
    prim_df = pd.read_parquet(ref_dir / "primary_news_d1_windows.parquet")
    aiid_df = pd.read_csv(ref_dir / "aiid_d1_source_rows.csv", low_memory=False)
    gold_events = json.loads((gold_dir / "gold_events.json").read_text(encoding="utf-8"))
    gold_by_id = {e["event_id"]: e for e in gold_events}
    d1_rejected_lines = [
        json.loads(ln)
        for ln in (d1_rej / "rejected_news.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]

    ev_index = json.loads(out_ev_index_path.read_text(encoding="utf-8"))
    pubmed_bmj = ev_index["pubmed_bmj"]
    sec_tsla_windows = ev_index["sec_tsla_windows"]

    aiid_by_cu: Dict[str, Dict[str, Any]] = {}
    for rec in aiid_df.to_dict(orient="records"):
        cu = canonicalize_url(str(rec.get("url") or ""))
        if cu and cu not in aiid_by_cu:
            aiid_by_cu[cu] = rec

    merged_91 = pit_df.merge(
        rec_df[["news_id", "article_role", "http_status", "archive_url", "archive_timestamp", "page_modified_at", "in_universe_30"]],
        on="news_id",
        how="left",
    )

    # -----------------------------------------------------------------------
    # 步骤 A：逐篇审查、清洗、历史正文证据闭环核验原 D1 的 91 篇事件候选
    # -----------------------------------------------------------------------
    trading_rows: List[Dict[str, Any]] = []
    audit_rows: List[Dict[str, Any]] = []
    mapping_rows: List[Dict[str, Any]] = []
    rejected_or_exploratory: List[Dict[str, Any]] = []
    event_audit_summary_rows: List[Dict[str, Any]] = []

    for _, r in merged_91.iterrows():
        orig_id = str(r["news_id"])
        eid = str(r["event_cluster_id"])
        tk = str(r["ticker"]).upper()
        in_u30 = tk in universe_symbols
        # 统一使用同一张标准公司映射表，彻底消除原 Gold company_name（如 Waymo LLC / McHire deployer）与对照 ticker 差异泄漏！
        std_company_name = canonical_company_name(tk)
        url = clean_opt_str(r["url"]) or ""
        cu = clean_opt_str(r["canonical_url"]) or canonicalize_url(url)
        source = clean_opt_str(r["source"]) or ""
        provider = clean_opt_str(r["provider"]) or ""
        orig_q = clean_opt_str(r["evidence_quality"]) or "D"
        lang = clean_opt_str(r["language"]) or "en"
        raw_title = str(r["title"] or "")
        raw_text_d1 = str(r["text"] or "")
        raw_sha = sha256_text(raw_text_d1)
        orig_known_at = clean_opt_str(r["known_at"]) or ""
        orig_pub = clean_opt_str(r["published_at"])
        orig_retrieved = clean_opt_str(r["retrieved_at"])
        page_mod = clean_opt_str(r["page_modified_at"])

        aiid_row = aiid_by_cu.get(cu)
        aiid_pub = clean_opt_str(aiid_row.get("date_published")) if aiid_row else None
        aiid_dl = clean_opt_str(aiid_row.get("date_downloaded")) if aiid_row else None
        aiid_mod = clean_opt_str(aiid_row.get("date_modified")) if aiid_row else None
        aiid_sub = clean_opt_str(aiid_row.get("date_submitted")) if aiid_row else None

        ev_rec = ev_index["records"].get(orig_id) or {}
        wb_cdx = ev_rec.get("cdx") or {}
        wb_snap = ev_rec.get("snapshot_check") or {}
        adopted_txt = ev_rec.get("adopted_full_text")

        wb_arch_url = wb_cdx.get("chosen_archive_url")
        wb_arch_ts = wb_cdx.get("chosen_timestamp")
        wb_arch_utc = wb_cdx.get("chosen_utc")
        wb_gap_days = wb_cdx.get("chosen_gap_days")
        wb_cont = wb_snap.get("containment_vs_d1")
        wb_jacc = wb_snap.get("jaccard_vs_d1")
        wb_d1in = wb_snap.get("d1_in_snap_ratio")
        wb_snin = wb_snap.get("snap_in_d1_ratio")
        wb_len = wb_snap.get("text_len") or 0
        wb_blocked = wb_snap.get("blocked")
        wb_excerpt = wb_snap.get("verified_excerpt")
        wb_sha = wb_snap.get("text_sha256")
        wb_fetch_ok = bool(wb_snap.get("fetch_ok"))

        # 匿名 ID 基于原始稳定键计算，保证修订前后对同一新闻的 anon_news_id 完全稳定可追溯
        base_known_for_id = "2026-02-21" if orig_id == "d1_gold_AIS-89794130a3f334_03" else orig_known_at
        anon_id = make_anon_news_id(orig_id, tk, cu, base_known_for_id)

        # 1. 选择清洗输入正文 + 修正已知披露日与语言
        effective_known_at = orig_known_at
        effective_pub = orig_pub
        text_source_used = "d1_cleaned"
        working_title = raw_title
        working_text = raw_text_d1
        pre_actions: List[Dict[str, Any]] = []

        if orig_id == "d1_gold_AIS-6dcc13936932d3_01" and adopted_txt:
            working_title = "Tesla 'full self-driving' triggered an eight-car crash, a driver tells police | CNN Business"
            working_text = adopted_txt
            text_source_used = "wayback_contemporaneous_snapshot_20221221"
            pre_actions.append(
                {
                    "action": "replace_with_wayback_initial_snapshot",
                    "reason": "使用 2022-12-21 当日 Wayback 快照 jsonld_articleBody（2,785字）替代原 D1 212 字乱码摘录",
                    "archive_url": wb_arch_url,
                }
            )
        elif orig_id == "d1_gold_AIS-f91cc875793402_01" and adopted_txt:
            working_text = adopted_txt
            text_source_used = "wayback_initial_snapshot_20220527"
            pre_actions.append(
                {
                    "action": "replace_with_wayback_initial_snapshot",
                    "reason": "使用 2022-05-27 11:04:54 UTC 当日 Wayback 初版快照替代含后续更新注（This story has been updated...）的 AIID 晚抓取版本",
                    "archive_url": wb_arch_url,
                }
            )
        elif orig_id == "d1_gold_AIS-2762db3dc95acd_06" and adopted_txt:
            working_text = adopted_txt
            text_source_used = "wayback_initial_snapshot_20230818"
            pre_actions.append(
                {
                    "action": "replace_with_wayback_initial_snapshot",
                    "reason": "使用 2023-08-18 14:24:24 UTC 当日 Wayback 初版快照替代次日扩写版（含 DMV 裁减 50% 车队）及 12 条 2026 推荐",
                    "archive_url": wb_arch_url,
                }
            )
        elif orig_id == "d1_gold_AIS-89794130a3f334_04" and adopted_txt:
            working_text = adopted_txt
            text_source_used = "wayback_initial_snapshot_20260220"
            pre_actions.append(
                {
                    "action": "replace_with_wayback_initial_snapshot",
                    "reason": "使用 2026-02-20 20:22:25 UTC 当日 Wayback 初版快照（2,662字）替代含 2026-02-21 之后追加 Amazon 回应的 AIID 晚抓取版本",
                    "archive_url": wb_arch_url,
                }
            )
        elif orig_id == "d1_gold_AIS-90260ddde6ec23_01":
            working_title = pubmed_bmj["title"]
            working_text = pubmed_bmj["abstract"]
            text_source_used = "pubmed_official_abstract_pmid_39353736"
            pre_actions.append(
                {
                    "action": "replace_with_pubmed_official_abstract",
                    "reason": "原 D1 摘录实为页面面包屑导航，已替换为 PubMed 官方摘要（PMID 39353736，entrez=2024-10-01）",
                    "pubmed_url": pubmed_bmj["url"],
                }
            )
        elif orig_id == "d1_gold_AIS-89794130a3f334_03":
            effective_known_at = "2026-02-21"
            effective_pub = "2026-02-21T16:58:00Z"
            pre_actions.append(
                {
                    "action": "adjust_known_at_to_update_disclosure_date",
                    "reason": "原文末尾含 'Update, February 21 2026, 11:58AM ET' 追加 Amazon 完整声明，已由 2026-02-21T19:31:54Z Wayback 快照全量核验一致（cont=1.0, d1_in_snap=1.0），按真实披露日调整 known_at 为 2026-02-21",
                }
            )
        elif orig_id == "d1_gold_AIS-e83b0ce72cd679_03":
            if lang != "de":
                lang = "de"
                pre_actions.append(
                    {
                        "action": "fix_language_label",
                        "reason": "原语言误标为 'en'，经原文核验实为德语，修正为 'de'",
                    }
                )

        clean_title, clean_text, clean_actions = clean_event_article_text(
            news_id=orig_id,
            source=source,
            title=working_title,
            raw_text=working_text,
        )

        # -------------------------------------------------------------------
        # 2. 严格“截至决策收盘时刻可核正文”历史版本复核与 A/B/C/D 定级
        # -------------------------------------------------------------------
        aiid_dl_gap: Optional[int] = None
        if aiid_dl and len(aiid_dl) >= 10 and orig_known_at:
            try:
                aiid_dl_gap = int((pd.Timestamp(aiid_dl[:10]) - pd.Timestamp(orig_known_at)).days)
            except Exception:
                aiid_dl_gap = None

        # 计算原始 known_at 对应的首个交易日及其美东收盘 UTC（用于核验存档是否在收盘前已存在）
        def _resolve_elig_and_close(ka_str: str) -> Tuple[bool, Optional[str], Optional[pd.Timestamp]]:
            if in_u30 and ka_str:
                ds = tiingo_dates_by_sym[tk]
                hm = bool(ds and ds[0] <= ka_str <= ds[-1])
                etd = next_trading_day(ds, ka_str)
                cl = dp.get_feature_as_of(etd) if etd else None
                return hm, etd, cl
            # 池外股票按日历次日 20:00Z 近似参考收盘（仅用于审计，池外绝不入 trading_news_inputs）
            g_meta = gold_by_id.get(eid, {})
            etd = clean_opt_str(g_meta.get("eligible_trading_date"))
            if not etd or etd <= ka_str:
                etd = (pd.Timestamp(ka_str) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            cl = dp.get_feature_as_of(etd)
            return False, etd, cl

        _, orig_elig_td, orig_close_utc = _resolve_elig_and_close(effective_known_at)
        wb_utc_ts = pd.Timestamp(wb_arch_utc) if wb_arch_utc else None

        # 判定 Wayback 正文是否匹配（英文正文 >=300 字且 cont>=0.83；中文界面新闻 >=180 字且 cont>=0.90）
        min_snap_len = 180 if lang == "zh" or "jiemian" in source.lower() else 300
        wb_text_matched = (
            wb_fetch_ok
            and wb_blocked is None
            and wb_len >= min_snap_len
            and wb_cont is not None
            and wb_cont >= 0.83
        )
        wb_before_orig_close = bool(
            wb_utc_ts is not None and orig_close_utc is not None and wb_utc_ts <= orig_close_utc
        )

        ev_q_new = "C"
        text_gran = "full_article"
        version_basis = ""
        residual_risk = ""
        verified_ev_source: Optional[str] = None
        verified_ev_url: Optional[str] = None
        verified_ev_utc: Optional[str] = None
        verified_ev_excerpt: Optional[str] = None
        verification_action = "verified_as_original_date"

        if orig_id == "d1_gold_AIS-89794130a3f334_01":
            ev_q_new = "D"
            text_gran = "paywall_stub"
            version_basis = "paywall_stub_only_ft_com"
            residual_risk = "FT.com 原始页与当日 Wayback 快照均为付费墙拦截（Subscribe to read），无可用同期原文"
            verified_ev_source = "wayback_paywall_blocked"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verification_action = "rejected_D_paywall"
        elif orig_id == "d1_gold_AIS-90260ddde6ec23_01":
            ev_q_new = "B"
            text_gran = "abstract_or_excerpt"
            entrez_d = pubmed_bmj.get("entrez_date") or "2024-10-01"
            version_basis = f"pubmed_official_abstract_verified (PMID 39353736, entrez={entrez_d})"
            residual_risk = "官方同行评审完整摘要而非全文 PDF；PubMed Entrez 公开日为 2024-10-01（早于 2024-10-02 收盘）"
            verified_ev_source = "pubmed_efetch_official_abstract"
            verified_ev_url = pubmed_bmj["url"]
            verified_ev_utc = f"{entrez_d}T23:59:59Z"
            verified_ev_excerpt = clean_text[:400]
            verification_action = "replaced_with_pubmed_official_abstract"
        elif orig_id == "d1_gold_AIS-e83b0ce72cd679_03":
            ev_q_new = "B"
            text_gran = "abstract_or_excerpt"
            version_basis = f"wayback_0d_snapshot_verified_excerpt (utc={wb_arch_utc}, cont={wb_cont}, d1_in_snap={wb_d1in})"
            residual_risk = "德语原文付费墙前公开导语片段（5 段），非完整全文；已通过当日 Wayback 快照核验并修复 UTF-8 乱码与语言标注 de"
            verified_ev_source = "wayback_contemporaneous_snapshot"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verified_ev_excerpt = wb_excerpt or clean_text[:400]
            verification_action = "verified_contemporaneous_excerpt_B"
        elif orig_id in (
            "d1_gold_AIS-6dcc13936932d3_01",
            "d1_gold_AIS-f91cc875793402_01",
            "d1_gold_AIS-2762db3dc95acd_06",
            "d1_gold_AIS-89794130a3f334_04",
        ):
            ev_q_new = "A"
            version_basis = f"wayback_0d_initial_snapshot_adopted (utc={wb_arch_utc}, cont={wb_cont}, len={wb_len})"
            residual_risk = "已直接采用发布当日（收盘前）Wayback 初版快照正文，彻底剔除后期追加更新与网页推荐"
            verified_ev_source = "wayback_initial_snapshot_adopted"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verified_ev_excerpt = clean_text[:400]
            verification_action = "adopted_0d_wayback_initial_snapshot"
        elif wb_text_matched and wb_before_orig_close:
            ev_q_new = "A"
            version_basis = f"wayback_pre_close_text_verified (utc={wb_arch_utc}, gap={wb_gap_days:+d}d, cont={wb_cont}, d1_in_snap={wb_d1in})"
            residual_risk = (
                f"已通过决策收盘前 Wayback 存档（{wb_arch_utc}）核验正文一致（cont={wb_cont}, d1_in_snap={wb_d1in}）"
                + (f"；页面修改时间 {page_mod} 晚于首发日，但早期快照已证实核心正文无事后改写" if page_mod and page_mod[:10] > effective_known_at else "")
            )
            verified_ev_source = "wayback_pre_close_snapshot"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verified_ev_excerpt = wb_excerpt or clean_text[:400]
            verification_action = (
                "adjusted_to_update_date_and_verified_pre_close"
                if orig_id == "d1_gold_AIS-89794130a3f334_03"
                else "verified_pre_close_wayback_text"
            )
        elif provider == "local_aiid_reports_csv" and aiid_dl_gap == 0:
            # AIID 抓取日 == 公开日（0天滞后），AIID 本身即为公开日当日原始存档（早于次交易日收盘）
            ev_q_new = "A"
            wb_corrob = f"; wayback_corrob(utc={wb_arch_utc}, cont={wb_cont})" if wb_text_matched else ""
            version_basis = f"aiid_same_day_archive_verified (aiid_dl={aiid_dl[:10]}, gap=0d{wb_corrob})"
            residual_risk = "AIID 于公开日当日完成抓取存档（0 天滞后，早于次交易日收盘）" + (
                "，并有后续 Wayback 快照印证正文一致" if wb_text_matched else "；目标站屏蔽 Wayback 故以 AIID 当日存档为唯一独立时间证"
            )
            verified_ev_source = "aiid_same_day_archive"
            verified_ev_url = wb_arch_url or url
            verified_ev_utc = f"{aiid_dl[:10]}T23:59:59Z"
            verified_ev_excerpt = clean_text[:400]
            verification_action = "verified_aiid_day0_archive"
        elif wb_text_matched and wb_gap_days is not None and 0 <= wb_gap_days <= 14 and wb_arch_utc:
            # 3 篇优先核查样本（techtarget +2d, torquenews +1d, nypost +6d）：
            # 快照正文 100% 核验通过但存档 UTC 晚于原定可用交易日收盘 -> 严格推迟 known_at 至首个有证快照日期，
            # 使 date_only 次交易日收盘严格晚于 wb_arch_utc，确保 100% 截至决策时刻可核！
            new_ka = wb_arch_utc[:10]
            if new_ka > effective_known_at:
                pre_actions.append(
                    {
                        "action": "defer_known_at_to_first_verified_archive_date",
                        "reason": (
                            f"最早公开 Wayback 存档时刻为 {wb_arch_utc}，晚于原定可用交易日 {orig_elig_td} 收盘（{orig_close_utc}）；"
                            f"已核验该快照正文一致（cont={wb_cont}, d1_in_snap={wb_d1in}），按严格 PIT 原则将 known_at 由 {effective_known_at} 推迟至 {new_ka}"
                        ),
                        "archive_url": wb_arch_url,
                    }
                )
                effective_known_at = new_ka
                # 同步检查 published_at 因果，published_at 仍早于推迟后的 known_at，保持真实首发时间独立语义
            ev_q_new = "A"
            version_basis = f"wayback_verified_deferred_to_archive_date (utc={wb_arch_utc}, cont={wb_cont}, d1_in_snap={wb_d1in}, deferred_ka={effective_known_at})"
            residual_risk = (
                f"无早于原定交易日收盘的公开存档，已核验最早 Wayback 快照（{wb_arch_utc}，cont={wb_cont}）正文一致，"
                f"并将可用日期保守顺延至有证快照日期 {effective_known_at} 的下一交易日"
            )
            verified_ev_source = "wayback_verified_deferred"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verified_ev_excerpt = wb_excerpt or clean_text[:400]
            verification_action = "deferred_to_first_verified_archive_date"
        else:
            # 无收盘前可核存档正文（含 MIT TR +468d、NBC 2021、Guardian 2023/2018、以及本轮复审严格降级的
            # globalvillagespace AIID+14d / 11alive AIID+33d / gotrust AIID+11d+WB+39d / 池外 statnews cont=0.71 / 池外 jiemian +16d）
            ev_q_new = "C"
            if provider == "local_aiid_reports_csv":
                version_basis = (
                    f"aiid_late_download_unverified_pre_close (aiid_dl={aiid_dl}, aiid_gap={aiid_dl_gap}d, "
                    f"wb_utc={wb_arch_utc}, wb_gap={wb_gap_days}d, wb_cont={wb_cont})"
                )
                residual_risk = (
                    f"AIID 晚抓取（+{aiid_dl_gap} 天）且缺少决策收盘前可核验的 Wayback 同期正文匹配"
                    f"（wb_utc={wb_arch_utc}, cont={wb_cont}），按严格 PIT 口径降级 C 暂不入严格回放"
                )
            else:
                version_basis = (
                    f"current_web_no_pre_close_verified_archive (wb_cnt={wb_cdx.get('snapshot_count', 0)}, "
                    f"wb_utc={wb_arch_utc}, wb_gap={wb_gap_days}d, wb_cont={wb_cont})"
                )
                residual_risk = "无法取得发布同期免费 Wayback 存档核验历史正文版本，按严格 PIT 口径降级 C 暂不入严格回放"
            verified_ev_source = "unverified_pre_close"
            verified_ev_url = wb_arch_url
            verified_ev_utc = wb_arch_utc
            verified_ev_excerpt = wb_excerpt
            verification_action = "downgraded_C_no_pre_close_text_evidence"

        all_actions = pre_actions + clean_actions
        if clean_opt_str(r.get("summary")) is None and str(r.get("summary")) in ("nan", ""):
            all_actions.append({"action": "fix_fake_null_summary", "reason": f"清理原 summary 假缺失值 {r.get('summary')!r} 为真实 null"})
        cleaned_sha = sha256_text(clean_text)

        # -------------------------------------------------------------------
        # 3. 最终时间字段与统一适配器双基线校验（T6.5.1 c88532d + 成员 A ec3f017）
        # -------------------------------------------------------------------
        synth_avail_utc = synthetic_et_eod_utc(effective_known_at) if effective_known_at else None
        has_market_history, elig_td, final_close_utc = _resolve_elig_and_close(effective_known_at)

        # 确认所有进入交易输入表的记录均严格满足 verified_evidence_utc <= final_close_utc
        evidence_before_final_close: Optional[bool] = None
        if verified_ev_utc and final_close_utc is not None:
            evidence_before_final_close = bool(pd.Timestamp(verified_ev_utc) <= final_close_utc)

        row_for_adapter: Dict[str, Any] = {
            "anon_news_id": anon_id,
            "ticker": tk,
            "company_name": std_company_name,
            "title": clean_title,
            "text": clean_text,
            "language": lang,
            "source": source,
            "url": url,
            "known_at": effective_known_at,
            "available_at_utc": synth_avail_utc,
            "time_precision": "date_only",
            "published_at": effective_pub,
        }

        # 经由统一 D2 适配器调用真实成员 A（ec3f017::NewsItem.from_dict）
        ma_adapted = adapt_row_for_member_a_pit(row_for_adapter, include_published_at=True)
        ma_item = MemberANewsItem.from_dict(ma_adapted)
        # 确认经由真实适配器解析后，date_only 精度被原生保留且合成 EOD UTC 逐秒一致！
        ma_adapter_ok = (
            ma_item.time_status == "ok"
            and ma_item.time_precision == "date_only"
            and ma_item.available_at_utc == synth_avail_utc
        )

        # 经由统一 D2 适配器调用真实 T6.5.1（c88532d::audit_input_news_timing）
        t651_probe = adapt_row_for_t651_pit(row_for_adapter)
        same_day_audit = audit_input_news_timing(
            [t651_probe],
            signal_date=effective_known_at,
            feature_as_of=dp.get_feature_as_of(effective_known_at),
        )
        t651_same_day_blocked = not same_day_audit["all_verified"]

        t651_next_day_passed = False
        t651_next_day_reasons: List[str] = []
        if elig_td and elig_td > effective_known_at:
            next_day_audit = audit_input_news_timing(
                [t651_probe],
                signal_date=elig_td,
                feature_as_of=dp.get_feature_as_of(elig_td),
            )
            t651_next_day_passed = bool(next_day_audit["all_verified"])
            t651_next_day_reasons = list(next_day_audit.get("reasons") or [])
        else:
            t651_next_day_reasons = ["no_next_trading_day_in_tiingo"]

        time_verified = t651_same_day_blocked and t651_next_day_passed and ma_adapter_ok

        # 最终处置与状态分类
        if ev_q_new == "D":
            disposition = "rejected_invalid_or_paywall_D"
            status_cat = "rejected_D_paywall_or_invalid"
            rej_reason = version_basis
        elif ev_q_new == "C":
            disposition = "rejected_version_unverified_C"
            status_cat = "time_passed_text_pending_audit_C" if time_verified else "time_failed_and_text_C"
            rej_reason = version_basis
        elif not in_u30 or not has_market_history or not elig_td:
            disposition = "exploratory_out_of_universe_no_market_data"
            status_cat = "no_market_data_out_of_universe"
            rej_reason = f"ticker_{tk}_not_in_30_stock_tiingo_universe"
        elif not time_verified:
            disposition = "rejected_time_validation_failed"
            status_cat = "time_validation_failed"
            rej_reason = "; ".join(t651_next_day_reasons) or (ma_item.time_error or "time_check_failed")
        elif evidence_before_final_close is False:
            disposition = "rejected_evidence_after_decision_close"
            status_cat = "rejected_evidence_after_close"
            rej_reason = f"verified_ev_utc={verified_ev_utc} > close({elig_td})={final_close_utc}"
        else:
            disposition = "accepted_trading_input"
            status_cat = "passed_text_and_time"
            rej_reason = None

        in_trading = disposition == "accepted_trading_input"
        if in_trading:
            trading_rows.append(row_for_adapter)
        else:
            rejected_or_exploratory.append(
                {
                    "anon_news_id": anon_id,
                    "orig_d1_news_id": orig_id,
                    "sample_group": "gold_event_candidate",
                    "event_cluster_id": eid,
                    "ticker": tk,
                    "in_universe_30": in_u30,
                    "disposition": disposition,
                    "t651_status_category": status_cat,
                    "evidence_quality_d1": orig_q,
                    "evidence_quality_d1_1": ev_q_new,
                    "rejection_reason": rej_reason,
                    "version_evidence_basis": version_basis,
                    "residual_risk": residual_risk,
                    "known_at": effective_known_at,
                    "known_at_adjusted_from": orig_known_at if effective_known_at != orig_known_at else None,
                    "available_at_utc": synth_avail_utc,
                    "published_at": effective_pub,
                    "url": url,
                    "source": source,
                    "title": clean_title,
                    "raw_text_sha256": raw_sha,
                    "cleaned_text_sha256": cleaned_sha,
                    "cleaned_char_len": len(clean_text),
                }
            )

        audit_rows.append(
            {
                "anon_news_id": anon_id,
                "sample_group": "gold_event_candidate",
                "disposition": disposition,
                "t651_status_category": status_cat,
                "in_trading_news_inputs": in_trading,
                "ticker": tk,
                "in_universe_30": in_u30,
                "has_market_history": has_market_history,
                "eligible_trading_date": elig_td if in_u30 else None,
                "reference_next_day_out_of_universe": elig_td if not in_u30 else None,
                "source": source,
                "provider": provider,
                "article_role": clean_opt_str(r["article_role"]),
                "language": lang,
                "text_source_used": text_source_used,
                "text_granularity": text_gran,
                "is_headline_only": False,
                "is_template_text": False,
                "is_url_or_attribution_stub": False,
                "granularity_subtype": f"event_{text_gran}",
                "recommended_eval_stratum": "event_full_or_excerpt",
                "evidence_quality_d1": orig_q,
                "evidence_quality_d1_1": ev_q_new,
                "raw_text_sha256": raw_sha,
                "cleaned_text_sha256": cleaned_sha,
                "raw_char_len": len(raw_text_d1),
                "cleaned_char_len": len(clean_text),
                "removed_char_count": max(0, len(raw_text_d1) - len(clean_text)) if text_source_used == "d1_cleaned" else 0,
                "cleaning_action_count": len(all_actions),
                "cleaning_actions_json": json.dumps(all_actions, ensure_ascii=False),
                "published_at_raw": effective_pub,
                "known_at": effective_known_at,
                "known_at_adjusted_from": orig_known_at if effective_known_at != orig_known_at else None,
                "available_at_utc": synth_avail_utc,
                "available_at_utc_is_synthetic_eod": True,
                "time_precision": "date_only",
                "aiid_date_published": aiid_pub,
                "aiid_date_downloaded": aiid_dl,
                "aiid_date_modified": aiid_mod,
                "aiid_date_submitted": aiid_sub,
                "aiid_download_gap_days": aiid_dl_gap,
                "wayback_archive_timestamp": wb_arch_ts,
                "wayback_archive_utc": wb_arch_utc,
                "wayback_archive_url": wb_arch_url,
                "wayback_gap_days": wb_gap_days,
                "wayback_containment_vs_d1": wb_cont,
                "wayback_d1_in_snap_ratio": wb_d1in,
                "wayback_jaccard_vs_d1": wb_jacc,
                "wayback_snapshot_sha256": wb_sha,
                "verified_evidence_source": verified_ev_source,
                "verified_evidence_url": verified_ev_url,
                "verified_evidence_utc": verified_ev_utc,
                "verified_evidence_before_decision_close": evidence_before_final_close,
                "verified_evidence_excerpt": (verified_ev_excerpt or "")[:360] if verified_ev_excerpt else None,
                "historical_verification_action": verification_action,
                "direct_fetched_at": orig_retrieved if provider == "direct_http_fetch" else None,
                "page_modified_at": page_mod,
                "version_evidence_basis": version_basis,
                "residual_risk": residual_risk,
                "t651_same_day_blocked": t651_same_day_blocked,
                "t651_eligible_day_passed": t651_next_day_passed,
                "t651_failure_reasons": "; ".join(t651_next_day_reasons) if not t651_next_day_passed else None,
                "member_a_parser_status": ma_item.time_status,
                "member_a_parsed_precision": ma_item.time_precision,
                "member_a_parsed_known_at": ma_item.known_at,
                "member_a_parsed_available_at_utc": ma_item.available_at_utc,
                "member_a_adapter_verified": ma_adapter_ok,
                "control_stream_type": None,
                "control_category": None,
                "rejection_reason": rej_reason,
            }
        )

        mapping_rows.append(
            {
                "anon_news_id": anon_id,
                "orig_d1_news_id": orig_id,
                "sample_group": "gold_event_candidate",
                "event_cluster_id": eid,
                "matched_event_cluster_ids_json": json.dumps([eid], ensure_ascii=False),
                "matched_event_window_count": 1,
                "source_provider": provider,
                "disposition": disposition,
                "in_trading_news_inputs": in_trading,
            }
        )

        event_audit_summary_rows.append(
            {
                "orig_id": orig_id,
                "anon_id": anon_id,
                "eid": eid,
                "ticker": tk,
                "in_u30": in_u30,
                "gold_known_at": gold_by_id[eid]["known_at"],
                "orig_known_at": orig_known_at,
                "known_at": effective_known_at,
                "elig_td": elig_td if in_u30 else None,
                "provider": provider,
                "source": source,
                "q_d1": orig_q,
                "q_d1_1": ev_q_new,
                "disposition": disposition,
                "status_cat": status_cat,
                "raw_len": len(raw_text_d1),
                "clean_len": len(clean_text),
                "n_actions": len(all_actions),
                "version_basis": version_basis,
                "wb_arch_utc": wb_arch_utc,
                "wb_arch_url": wb_arch_url,
                "wb_cont": wb_cont,
                "wb_d1in": wb_d1in,
                "verified_ev_source": verified_ev_source,
                "verified_ev_url": verified_ev_url,
                "verified_ev_utc": verified_ev_utc,
                "verified_ev_excerpt": (verified_ev_excerpt or "")[:160],
                "verification_action": verification_action,
            }
        )

    # -----------------------------------------------------------------------
    # 步骤 B：复核 1,013 条普通新闻对照（质量、时间、粒度分层、去重与重叠窗口关联）
    # -----------------------------------------------------------------------
    in_u30_gold_events = [e for e in gold_events if str(e["ticker"]).upper() in universe_symbols]

    def _find_overlapping_gold_events(tk: str, avail_utc_str: str) -> List[str]:
        try:
            adt = pd.Timestamp(avail_utc_str)
            adt = adt.tz_localize("UTC") if adt.tzinfo is None else adt.tz_convert("UTC")
        except Exception:
            return []
        hits = []
        for ev in in_u30_gold_events:
            if str(ev["ticker"]).upper() != tk:
                continue
            kdt = pd.Timestamp(ev["known_at"], tz="UTC")
            if kdt - pd.Timedelta(days=15) <= adt <= kdt + pd.Timedelta(days=30):
                hits.append(ev["event_id"])
        return sorted(set(hits))

    seen_ctrl_text_key: Set[Tuple[str, str]] = set()
    ctrl_stats: Dict[str, Any] = {
        "total_input": int(len(ctrl_df)),
        "by_stream_input": Counter(),
        "by_stream_accepted": Counter(),
        "by_stream_rejected": defaultdict(Counter),
        "by_granularity_accepted": Counter(),
        "by_subtype_accepted": Counter(),
        "matched_events_d1_single_col_accepted": set(),
        "matched_events_overlap_window_accepted": set(),
        "matched_events_from_event_stream_only_overlap": set(),
        "multi_event_overlap_control_count": 0,
        "ctrl_cleaned_count": 0,
    }

    ctrl_sorted = ctrl_df.sort_values(["ticker", "available_at_utc", "news_id"]).reset_index(drop=True)

    for _, r in ctrl_sorted.iterrows():
        orig_id = str(r["news_id"])
        tk = str(r["ticker"]).upper()
        std_company_name = canonical_company_name(tk)
        stream_type = str(r["stream_type"])
        ctrl_cat = clean_opt_str(r["control_category"])
        orig_matched_ev = clean_opt_str(r["matched_event_cluster_id"])
        ctrl_stats["by_stream_input"][stream_type] += 1

        raw_title = str(r["title"] or "")
        raw_text = str(r["text"] or "")
        raw_sha = sha256_text(raw_text)
        url = clean_opt_str(r["url"]) or ""
        cu = clean_opt_str(r["canonical_url"]) or canonicalize_url(url)
        source = clean_opt_str(r["source"]) or ""
        provider = clean_opt_str(r["provider"]) or ""
        known_at = clean_opt_str(r["known_at"]) or ""
        avail_utc = clean_opt_str(r["available_at_utc"]) or ""
        pub_at = clean_opt_str(r["published_at"])
        retrieved_at = clean_opt_str(r["retrieved_at"])

        c_actions: List[Dict[str, Any]] = []
        clean_title, t_m = fix_utf8_latin1_mojibake(raw_title)
        clean_title, t_h = unescape_and_normalize_ws(clean_title)
        clean_text, b_m = fix_utf8_latin1_mojibake(raw_text)
        clean_text, b_h = unescape_and_normalize_ws(clean_text)
        if t_m or b_m:
            c_actions.append({"action": "fix_mojibake", "reason": "修复对照新闻编码乱码或异常空白"})
        if t_h or b_h:
            c_actions.append({"action": "unescape_html_entities", "reason": "解码对照新闻 HTML 实体"})
        if clean_opt_str(r.get("event_cluster_id")) is None and str(r.get("event_cluster_id")) == "":
            c_actions.append({"action": "fix_fake_null_fields", "reason": "清理空串 event_cluster_id / summary / matched_event_cluster_id 为真实 null"})
        if c_actions:
            ctrl_stats["ctrl_cleaned_count"] += 1
        cleaned_sha = sha256_text(clean_text)

        gran_info = classify_control_granularity(clean_title, clean_text, source, provider)
        anon_id = make_anon_news_id(orig_id, tk, cu, known_at)

        row_ctrl_adapter: Dict[str, Any] = {
            "anon_news_id": anon_id,
            "ticker": tk,
            "company_name": std_company_name,
            "title": clean_title,
            "text": clean_text,
            "language": "en",
            "source": source,
            "url": url,
            "known_at": known_at,
            "available_at_utc": avail_utc,
            "time_precision": "exact_utc",
            "published_at": pub_at,
        }

        ma_item = MemberANewsItem.from_dict(adapt_row_for_member_a_pit(row_ctrl_adapter, include_published_at=True))
        ma_adapter_ok = (
            ma_item.time_status == "ok"
            and ma_item.time_precision == "exact_utc"
            and ma_item.available_at_utc == avail_utc
        )

        ds = tiingo_dates_by_sym.get(tk, [])
        has_mkt = False
        elig_td: Optional[str] = None
        t651_elig_passed = False
        t651_fail_reasons: List[str] = []
        t651_same_day_blocked: Optional[bool] = None

        probe_ctrl = adapt_row_for_t651_pit(row_ctrl_adapter)
        if ds and known_at and ds[0] <= known_at <= ds[-1] and avail_utc:
            has_mkt = True
            cand_td = first_trading_day_on_or_after(ds, known_at)
            if cand_td is not None:
                avail_ts = pd.Timestamp(avail_utc)
                avail_ts = avail_ts.tz_localize("UTC") if avail_ts.tzinfo is None else avail_ts.tz_convert("UTC")
                if avail_ts <= dp.get_feature_as_of(cand_td):
                    elig_td = cand_td
                    t651_same_day_blocked = False
                else:
                    elig_td = next_trading_day(ds, cand_td)
                    sd_aud = audit_input_news_timing(
                        [probe_ctrl],
                        signal_date=cand_td,
                        feature_as_of=dp.get_feature_as_of(cand_td),
                    )
                    t651_same_day_blocked = not sd_aud["all_verified"]

        if elig_td is not None:
            aud_el = audit_input_news_timing(
                [probe_ctrl],
                signal_date=elig_td,
                feature_as_of=dp.get_feature_as_of(elig_td),
            )
            t651_elig_passed = bool(aud_el["all_verified"])
            t651_fail_reasons = list(aud_el.get("reasons") or [])
        else:
            t651_fail_reasons = ["outside_tiingo_30_stock_trading_calendar"]

        # 逐项执行对照剔除规则（保留 3 条 CNBC 通用导语与 136 条标题级对照进入分层审计，不删除 SEC 窗口历史对照；
        # 仅剔除 AI 安全事故误混 3 条 + 超 Tiingo 区间 4 条 + 同公司完全重复正文 1 条）
        text_norm_key = (tk, re.sub(r"\s+", " ", clean_text.lower()).strip())
        disposition = "accepted_trading_input"
        status_cat = "passed_text_and_time"
        rej_reason: Optional[str] = None

        if orig_id in CONTROL_AI_CONTAMINATION_IDS:
            disposition = "rejected_control_ai_safety_contamination"
            status_cat = "rejected_control_ai_safety_contamination"
            rej_reason = CONTROL_AI_CONTAMINATION_IDS[orig_id]
        elif not has_mkt or elig_td is None:
            disposition = "rejected_control_out_of_tiingo_range"
            status_cat = "no_market_data_out_of_tiingo_range"
            rej_reason = f"control_outside_tiingo_trading_dates (known_at={known_at}, avail={avail_utc}, range={ds[0]}..{ds[-1]})"
        elif not t651_elig_passed or not ma_adapter_ok:
            disposition = "rejected_control_time_validation_failed"
            status_cat = "time_validation_failed"
            rej_reason = "; ".join(t651_fail_reasons) or (ma_item.time_error or "time_check_failed")
        elif len(clean_text) >= 40 and not gran_info["is_template_text"] and text_norm_key in seen_ctrl_text_key:
            disposition = "rejected_control_duplicate_text"
            status_cat = "rejected_control_duplicate"
            rej_reason = "duplicate_same_ticker_identical_body_text"
        else:
            if not gran_info["is_template_text"]:
                seen_ctrl_text_key.add(text_norm_key)

        overlap_evs = _find_overlapping_gold_events(tk, avail_utc)
        in_trading = disposition == "accepted_trading_input"

        if in_trading:
            ctrl_stats["by_stream_accepted"][stream_type] += 1
            ctrl_stats["by_granularity_accepted"][gran_info["text_granularity"]] += 1
            ctrl_stats["by_subtype_accepted"][gran_info["granularity_subtype"]] += 1
            if orig_matched_ev:
                ctrl_stats["matched_events_d1_single_col_accepted"].add(orig_matched_ev)
            if len(overlap_evs) >= 2:
                ctrl_stats["multi_event_overlap_control_count"] += 1
            for oe in overlap_evs:
                ctrl_stats["matched_events_overlap_window_accepted"].add(oe)
                if stream_type == "event_window_matched_ordinary_control":
                    ctrl_stats["matched_events_from_event_stream_only_overlap"].add(oe)

            trading_rows.append(row_ctrl_adapter)
        else:
            ctrl_stats["by_stream_rejected"][stream_type][disposition] += 1
            rejected_or_exploratory.append(
                {
                    "anon_news_id": anon_id,
                    "orig_d1_news_id": orig_id,
                    "sample_group": "ordinary_control",
                    "control_stream_type": stream_type,
                    "orig_matched_event_cluster_id": orig_matched_ev,
                    "ticker": tk,
                    "in_universe_30": tk in universe_symbols,
                    "disposition": disposition,
                    "t651_status_category": status_cat,
                    "rejection_reason": rej_reason,
                    "known_at": known_at,
                    "available_at_utc": avail_utc,
                    "published_at": pub_at,
                    "url": url,
                    "source": source,
                    "title": clean_title,
                    "raw_text_sha256": raw_sha,
                    "cleaned_text_sha256": cleaned_sha,
                }
            )

        audit_rows.append(
            {
                "anon_news_id": anon_id,
                "sample_group": "ordinary_control",
                "disposition": disposition,
                "t651_status_category": status_cat,
                "in_trading_news_inputs": in_trading,
                "ticker": tk,
                "in_universe_30": tk in universe_symbols,
                "has_market_history": has_mkt,
                "eligible_trading_date": elig_td,
                "reference_next_day_out_of_universe": None,
                "source": source,
                "provider": provider,
                "article_role": None,
                "language": "en",
                "text_source_used": "d1_control_cleaned",
                "text_granularity": gran_info["text_granularity"],
                "is_headline_only": gran_info["is_headline_only"],
                "is_template_text": gran_info["is_template_text"],
                "is_url_or_attribution_stub": gran_info["is_url_or_attribution_stub"],
                "granularity_subtype": gran_info["granularity_subtype"],
                "recommended_eval_stratum": gran_info["recommended_eval_stratum"],
                "evidence_quality_d1": clean_opt_str(r["evidence_quality"]),
                "evidence_quality_d1_1": clean_opt_str(r["evidence_quality"]) if in_trading else "D",
                "raw_text_sha256": raw_sha,
                "cleaned_text_sha256": cleaned_sha,
                "raw_char_len": len(raw_text),
                "cleaned_char_len": len(clean_text),
                "removed_char_count": max(0, len(raw_text) - len(clean_text)),
                "cleaning_action_count": len(c_actions),
                "cleaning_actions_json": json.dumps(c_actions, ensure_ascii=False),
                "published_at_raw": pub_at,
                "known_at": known_at,
                "known_at_adjusted_from": None,
                "available_at_utc": avail_utc,
                "available_at_utc_is_synthetic_eod": False,
                "time_precision": "exact_utc",
                "aiid_date_published": None,
                "aiid_date_downloaded": None,
                "aiid_date_modified": None,
                "aiid_date_submitted": None,
                "aiid_download_gap_days": None,
                "wayback_archive_timestamp": None,
                "wayback_archive_utc": None,
                "wayback_archive_url": None,
                "wayback_gap_days": None,
                "wayback_containment_vs_d1": None,
                "wayback_d1_in_snap_ratio": None,
                "wayback_jaccard_vs_d1": None,
                "wayback_snapshot_sha256": None,
                "verified_evidence_source": "local_primary_news_exact_utc",
                "verified_evidence_url": url or None,
                "verified_evidence_utc": avail_utc,
                "verified_evidence_before_decision_close": bool(t651_elig_passed) if elig_td else False,
                "verified_evidence_excerpt": clean_text[:240],
                "historical_verification_action": "control_primary_news_verified",
                "direct_fetched_at": retrieved_at,
                "page_modified_at": None,
                "version_evidence_basis": "local_primary_news_parquet_exact_utc",
                "residual_risk": (
                    f"对照粒度={gran_info['text_granularity']}（{gran_info['granularity_subtype']}）；"
                    f"SEC 公告对照为标题级结构化记录，Finnhub 为媒体摘要（2025-09 起）"
                ),
                "t651_same_day_blocked": t651_same_day_blocked,
                "t651_eligible_day_passed": t651_elig_passed,
                "t651_failure_reasons": "; ".join(t651_fail_reasons) if not t651_elig_passed else None,
                "member_a_parser_status": ma_item.time_status,
                "member_a_parsed_precision": ma_item.time_precision,
                "member_a_parsed_known_at": ma_item.known_at,
                "member_a_parsed_available_at_utc": ma_item.available_at_utc,
                "member_a_adapter_verified": ma_adapter_ok,
                "control_stream_type": stream_type,
                "control_category": ctrl_cat,
                "rejection_reason": rej_reason,
            }
        )

        mapping_rows.append(
            {
                "anon_news_id": anon_id,
                "orig_d1_news_id": orig_id,
                "sample_group": "ordinary_control",
                "event_cluster_id": orig_matched_ev,
                "matched_event_cluster_ids_json": json.dumps(overlap_evs, ensure_ascii=False),
                "matched_event_window_count": len(overlap_evs),
                "source_provider": provider,
                "disposition": disposition,
                "in_trading_news_inputs": in_trading,
            }
        )

    # -----------------------------------------------------------------------
    # 步骤 C：构造输出表、强制防泄漏校验并导出模型可见入参样例
    # -----------------------------------------------------------------------
    trading_df = pd.DataFrame(trading_rows, columns=TRADING_INPUT_COLUMNS)
    trading_df = trading_df.sort_values(["ticker", "available_at_utc", "anon_news_id"]).reset_index(drop=True)

    assert set(trading_df.columns) == set(TRADING_INPUT_COLUMNS)
    assert not (set(trading_df.columns) & FORBIDDEN_IN_TRADING_INPUT)
    assert trading_df["anon_news_id"].is_unique
    assert trading_df["anon_news_id"].str.match(r"^news_[0-9a-f]{12}$").all()
    assert not (trading_df["company_name"] == trading_df["ticker"]).any(), "company_name==ticker leak detected!"

    # 全表构造模型可见载荷并执行零分组泄漏红队检查
    all_model_visible_native = [build_model_visible_item(r, granularity_mode="native") for r in trading_df.to_dict(orient="records")]
    all_model_visible_lead = [build_model_visible_item(r, granularity_mode="matched_lead") for r in trading_df.to_dict(orient="records")]
    mv_errs = audit_model_visible_leakage(all_model_visible_native) + audit_model_visible_leakage(all_model_visible_lead)
    assert not mv_errs, f"Model-visible payload leakage check failed: {mv_errs[:5]}"

    audit_df = pd.DataFrame(audit_rows)
    mapping_df = pd.DataFrame(mapping_rows)

    # 选取 2 条事件 + 2 条对照作为真实模型可见入参样例（展示 native 与 matched_lead 两种模式）
    ev_in_ids = set(audit_df[(audit_df["sample_group"] == "gold_event_candidate") & (audit_df["in_trading_news_inputs"])]["anon_news_id"])
    ctrl_in_ids = set(audit_df[(audit_df["sample_group"] == "ordinary_control") & (audit_df["in_trading_news_inputs"]) & (audit_df["text_granularity"] == "media_summary")]["anon_news_id"])
    sample_ev_rows = trading_df[(trading_df["anon_news_id"].isin(ev_in_ids)) & (trading_df["ticker"].isin(["MSFT", "TSLA"]))].head(2).to_dict(orient="records")
    sample_ctrl_rows = trading_df[(trading_df["anon_news_id"].isin(ctrl_in_ids)) & (trading_df["ticker"].isin(["MSFT", "TSLA"]))].head(2).to_dict(orient="records")
    # 注意：实际提交给模型的序列化批次不包含 sample_group，这里仅在样例说明文档的顶层注释说明来源，payload 数组本身 100% 为真实提交格式
    sample_combined_rows = sorted(sample_ev_rows + sample_ctrl_rows, key=lambda x: x["anon_news_id"])
    model_sample_obj = {
        "schema_version": "d1.1-model-visible-payload-sample-v2",
        "generated_at": utc_now_iso(),
        "adapter_module": "tools/ai_safety_news_d1_1/d2_input_adapter.py",
        "note": (
            "以下 payload_native 与 payload_matched_lead 为经独立时间过滤后、通过统一构造函数 "
            "build_model_visible_item() 实际提交给模型的盲测 JSON 载荷（已彻底剥离 available_at_utc、"
            "time_precision、published_at、known_at、source、url 及一切标签字段，且 company_name 由同一张 30 股标准映射表生成）。"
        ),
        "leak_audit_on_full_1078_rows_errors": len(mv_errs),
        "sample_payload_native": [
            build_model_visible_item(r, granularity_mode="native", as_of_date="2026-03-01")
            for r in sample_combined_rows
        ],
        "sample_payload_matched_lead": [
            build_model_visible_item(r, granularity_mode="matched_lead", lead_max_chars=360, as_of_date="2026-03-01")
            for r in sample_combined_rows
        ],
    }

    # 构造研究标签表（物理隔离 Gold v1 + D1.1 修订版事件级覆盖汇总）
    q_order = {"A": 4, "B": 3, "C": 2, "D": 1}
    ev_rows_by_eid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in event_audit_summary_rows:
        ev_rows_by_eid[row["eid"]].append(row)

    labels_out_rows = []
    for _, lr in d1_labels_df.iterrows():
        eid = str(lr["event_cluster_id"])
        arts = ev_rows_by_eid.get(eid, [])
        ab_arts = [a for a in arts if a["q_d1_1"] in ("A", "B")]
        on_day_arts = [a for a in ab_arts if a["known_at"] == str(lr["gold_known_at"])]
        in_tr_arts = [a for a in arts if a["disposition"] == "accepted_trading_input"]
        best_q = max((a["q_d1_1"] for a in arts), key=lambda q: q_order.get(q, 0)) if arts else "D"
        on_day_best_q = max((a["q_d1_1"] for a in on_day_arts), key=lambda q: q_order.get(q, 0)) if on_day_arts else None
        row_d = lr.to_dict()
        row_d["d1_1_total_reviewed_articles"] = len(arts)
        row_d["d1_1_strict_ab_article_count"] = len(ab_arts)
        row_d["d1_1_trading_input_article_count"] = len(in_tr_arts)
        row_d["d1_1_best_quality"] = best_q
        row_d["d1_1_on_known_at_best_quality"] = on_day_best_q
        row_d["d1_1_strict_covered"] = len(ab_arts) > 0
        row_d["d1_1_in_trading_inputs"] = len(in_tr_arts) > 0
        labels_out_rows.append(row_d)
    labels_df = pd.DataFrame(labels_out_rows)

    p_trading = out_root / "trading_news_inputs.parquet"
    p_audit = out_root / "news_audit_metadata.parquet"
    p_labels = out_root / "research_labels.parquet"
    p_mapping = out_root / "news_id_mapping.parquet"
    p_rej = out_root / "rejected_or_exploratory_news.jsonl"
    p_sample = out_root / "model_visible_inputs_sample.json"
    p_report = out_root / "D1_1_FINAL_REPORT.md"
    p_manifest = out_root / "manifest.json"

    trading_df.to_parquet(p_trading, index=False)
    audit_df.to_parquet(p_audit, index=False)
    labels_df.to_parquet(p_labels, index=False)
    mapping_df.to_parquet(p_mapping, index=False)
    with p_rej.open("w", encoding="utf-8") as f:
        for obj in rejected_or_exploratory:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    p_sample.write_text(json.dumps(model_sample_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # -----------------------------------------------------------------------
    # 步骤 D：统计汇总与生成修订版 D1_1_FINAL_REPORT.md
    # -----------------------------------------------------------------------
    ev_q_counts = Counter(x["q_d1_1"] for x in event_audit_summary_rows)
    ev_status_counts = Counter(x["status_cat"] for x in event_audit_summary_rows)
    ev_ab_all = [x for x in event_audit_summary_rows if x["q_d1_1"] in ("A", "B")]
    ev_ab_u30 = [x for x in ev_ab_all if x["in_u30"]]
    ev_ab_out = [x for x in ev_ab_all if not x["in_u30"]]
    uniq_ev_ab_all = sorted({x["eid"] for x in ev_ab_all})
    uniq_ev_ab_u30 = sorted({x["eid"] for x in ev_ab_u30})
    uniq_ev_ab_out = sorted({x["eid"] for x in ev_ab_out})

    ev_meta_ab = [gold_by_id[eid] for eid in uniq_ev_ab_all]
    ev_meta_u30 = [gold_by_id[eid] for eid in uniq_ev_ab_u30]
    ev_by_ticker_all = Counter(e["ticker"] for e in ev_meta_ab)
    ev_by_ticker_u30 = Counter(e["ticker"] for e in ev_meta_u30)
    ev_by_year_all = Counter(e["known_at"][:4] for e in ev_meta_ab)
    ev_by_year_u30 = Counter(e["known_at"][:4] for e in ev_meta_u30)
    art_by_ticker_u30 = Counter(x["ticker"] for x in ev_ab_u30)
    art_by_year_u30 = Counter(x["known_at"][:4] for x in ev_ab_u30)

    on_day_summary = Counter()
    for lr in labels_out_rows:
        q_on = lr["d1_1_on_known_at_best_quality"]
        if q_on == "A":
            on_day_summary["A_on_known_at"] += 1
        elif q_on == "B":
            on_day_summary["B_only_on_known_at"] += 1
        else:
            on_day_summary["followup_only_after_known_at"] += 1

    ev_audit_df = audit_df[audit_df["sample_group"] == "gold_event_candidate"]
    ctrl_audit_in_df = audit_df[(audit_df["sample_group"] == "ordinary_control") & (audit_df["in_trading_news_inputs"])]
    ev_in_audit_df = ev_audit_df[ev_audit_df["in_trading_news_inputs"]]

    ev_cleaned_articles = int((ev_audit_df["cleaning_action_count"] > 0).sum())
    ev_text_changed = int((ev_audit_df["raw_text_sha256"] != ev_audit_df["cleaned_text_sha256"]).sum())
    ev_total_chars_removed = int(ev_audit_df["removed_char_count"].sum())

    # 动态统计 Wayback 核验口径（区分仅 cont>=0.85 vs 未受阻且 >=300 字符）
    idx_recs = ev_index.get("records", {})
    wb_fetched_count = sum(
        1 for rec in idx_recs.values() if ((rec.get("snapshot_check") or {}).get("containment_vs_d1") is not None or (rec.get("snapshot_check") or {}).get("text_len"))
    )
    wb_cont_ge_085_all = sum(
        1 for rec in idx_recs.values() if ((rec.get("snapshot_check") or {}).get("containment_vs_d1") or 0) >= 0.85
    )
    wb_cont_ge_085_unblocked_300 = sum(
        1
        for rec in idx_recs.values()
        if ((rec.get("snapshot_check") or {}).get("containment_vs_d1") or 0) >= 0.85
        and not (rec.get("snapshot_check") or {}).get("blocked")
        and ((rec.get("snapshot_check") or {}).get("text_len") or 0) >= 300
    )

    # 动态统计正文原长事后诊断（事件 vs 对照）
    ev_in_ids_set = set(ev_in_audit_df["anon_news_id"])
    ev_tr_lens = trading_df[trading_df["anon_news_id"].isin(ev_in_ids_set)]["text"].str.len()
    ctrl_tr_lens = trading_df[~trading_df["anon_news_id"].isin(ev_in_ids_set)]["text"].str.len()
    ev_len_median = int(round(float(ev_tr_lens.median())))
    ctrl_len_median = int(round(float(ctrl_tr_lens.median())))
    ev_len_min = int(ev_tr_lens.min())
    ctrl_ge_ev_min = int((ctrl_tr_lens >= ev_len_min).sum())

    # 动态统计 23:59:59Z 日级推导边界记录
    day_boundary_rows = ev_in_audit_df[ev_in_audit_df["verified_evidence_utc"].fillna("").str.endswith("23:59:59Z")]
    day_boundary_aiid = int((day_boundary_rows["verified_evidence_source"] == "aiid_same_day_archive").sum())
    day_boundary_pubmed = int((day_boundary_rows["verified_evidence_source"] == "pubmed_efetch_official_abstract").sum())
    deferred_rows = [x for x in event_audit_summary_rows if x["verification_action"] == "deferred_to_first_verified_archive_date"]
    newly_downgraded_c = [
        x for x in event_audit_summary_rows
        if x["q_d1_1"] == "C" and x["orig_id"] not in (
            "d1_gold_AIS-5c5d984dd349aa_02",
            "d1_gold_AIS-dec813caefcd87_05",
            "d1_gold_AIS-e83b0ce72cd679_05",
            "d1_gold_AIS-e6254f1dc34f02_05",
        )
    ]

    py_ver = platform.python_version()
    pd_ver = pd.__version__
    try:
        import pyarrow  # type: ignore
        pa_ver = pyarrow.__version__
    except Exception:
        pa_ver = "unknown"

    sample_ev_json = json.dumps(model_sample_obj["sample_payload_native"][:2], ensure_ascii=False, indent=2)
    sample_lead_json = json.dumps(model_sample_obj["sample_payload_matched_lead"][:2], ensure_ascii=False, indent=2)

    report_lines: List[str] = [
        "# PrimoAgent D1.1（修订版）历史新闻清洗、证据闭环核验与无泄漏适配最终报告",
        "",
        f"- **生成时间（UTC）**：`{utc_now_iso()}`",
        f"- **运行环境版本**：Python `{py_ver}` · pandas `{pd_ver}` · pyarrow `{pa_ver}`",
        "- **交易引擎时间校验基线**：`c88532d`（`trading_engine/risk_validation.py::audit_input_news_timing` + `HistoricalDataProvider`）",
        "- **事件解析器校验基线**：`ec3f017`（`ai_safety_engine/schemas.py::NewsItem.from_dict`）",
        "- **统一输入适配器**：`tools/ai_safety_news_d1_1/d2_input_adapter.py`",
        "- **付费 API 调用 / 实际费用**：**0 次 / $0.00**（全量核验仅使用免费公开来源：Wayback Machine CDX/快照、PubMed NCBI E-utilities、SEC EDGAR 官方 Submissions API）",
        "- **只读约束合规性**：原 D1 数据、Gold v1 冻结资产、仓库业务代码、策略参数与历史产物均 **0 修改**；所有路径全面参数化，可在任意独立目录复算。",
        "",
        "---",
        "",
        "## 一、修订前后核心计数对比（D1 → D1.1 初版 → D1.1 修订版）",
        "",
        "| 统计口径 | 原 D1 | D1.1 初版 | **D1.1 修订版** | 修订变动说明 |",
        "|---|---:|---:|---:|---|",
        f"| 原 D1 事件候选复核总数 | 91 | 91 | **91** | 全部 91 篇均已执行 Wayback CDX/正文核验 |",
        f"| 事件候选 **A 级**（截至决策收盘可核完整原文） | 88 | 84 | **{ev_q_counts.get('A', 0)}** | 池内 3 篇晚抓取 AIID 无收盘前快照降 C；池外 2 篇（statnews/jiemian）按同口径降 C |",
        f"| 事件候选 **B 级**（官方摘要 / 同期导语片段） | 3 | 2 | **{ev_q_counts.get('B', 0)}** | BMJ PubMed 官方摘要（entrez=2024-10-01）+ Handelsblatt 0d 德语导语 |",
        f"| 事件候选 **C 级**（无法在收盘前核验正文 → 剔除） | 0 | 4 | **{ev_q_counts.get('C', 0)}** | 原 4 篇 + 新增 {len(newly_downgraded_c)} 篇缺收盘前可核正文存档记录 |",
        f"| 事件候选 **D 级**（付费墙存根 → 剔除） | 0 | 1 | **{ev_q_counts.get('D', 0)}** | FT.com `Subscribe to read` 付费墙弹窗 |",
        f"| 30 股池内严格合格事件新闻（进入 `trading_news_inputs`） | 81 | 76 | **{len(ev_ab_u30)}** | 3 篇优先核查报道顺延至首个有证存档日；Gizmodo 替换为 0d 初版；3 篇无早期存档 AIID 降 C |",
        f"| 30 股池内独立事件覆盖数（分母 25） | 25 / 25 | 25 / 25 | **{len(uniq_ev_ab_u30)} / 25** | **100% 保持覆盖**（去重后全 31 事件亦保持 **{len(uniq_ev_ab_all)} / 31** 覆盖） |",
        f"| 池外探索 A/B 级事件新闻（保留于探索/审计表） | 10 | 10 | **{len(ev_ab_out)}** | 覆盖池外独立事件 **{len(uniq_ev_ab_out)} / 6**（BIDU 1 篇 jiemian 晚存档 + IBM 1 篇 statnews 截断改入 C） |",
        f"| 公开当日最佳材料评级（31 独立事件） | - | A 27 / 仅B 1 / 仅后续 3 | **A {on_day_summary['A_on_known_at']} / 仅B {on_day_summary['B_only_on_known_at']} / 仅后续 {on_day_summary['followup_only_after_known_at']}** | 修订后全部公开当日 A 级均有收盘前可核正文证据 |",
        f"| 合格普通新闻对照（按 `anon_news_id` 去重） | 1,013 | 1,005 | **{sum(ctrl_stats['by_stream_accepted'].values())}** | 事件流 {ctrl_stats['by_stream_accepted']['event_window_matched_ordinary_control']} + 自然流 {ctrl_stats['by_stream_accepted']['natural_continuous_stream_control']}；全量标注粒度分层（实质摘要 {ctrl_stats['by_granularity_accepted']['media_summary']} / 标题级 {ctrl_stats['by_granularity_accepted']['headline_only']} / 模板及短桩 {ctrl_stats['by_granularity_accepted']['template_or_stub']}） |",
        f"| **`trading_news_inputs.parquet` 最终总行数** | - | 1,081 | **{len(trading_df)}** | 池内事件 **{len(ev_ab_u30)}** + 去重对照 **{sum(ctrl_stats['by_stream_accepted'].values())}**（100% 满足 `verified_evidence_utc <= close(eligible_trading_date)`） |",
        f"| 剔除/探索表 `rejected_or_exploratory_news.jsonl` 行数 | 68（原D1） | 23 | **{len(rejected_or_exploratory)}** | C/D 降级事件 + 池外探索事件 + 8 条剔除对照（均保留详细剔除原因） |",
        "",
        "---",
        "",
        "## 二、消除分组信息泄漏：统一模型可见内容与 D2 输入适配器",
        "",
        "### 2.1 修复结构性分组泄漏（区分适配器检查与实际发送检查）",
        f"1. **修复 `company_name == ticker` 100% 还原分组问题**：原 D1.1 初版中事件组保留 Gold 原始公司名（含 `Waymo LLC`、`McDonald's Corporation / McHire deployer` 等），而对照组填入 `ticker`。修订版已引入唯一标准映射表 `d2_input_adapter.CANONICAL_COMPANY_NAMES`（覆盖 30 股 + 4 只池外股），`trading_news_inputs.parquet` 与模型可见载荷中同一 `ticker` 的 `company_name` 100% 相同，`company_name == ticker` 为 **0 / {len(trading_df)}**。",
        f"2. **适配器层检查（`d2_input_adapter`）**：`time_precision`（`date_only` vs `exact_utc`）、`available_at_utc`（含合成美东日终 `03:59:59Z`/`04:59:59Z`）、`published_at`、`known_at`、`source` 与 `url` 全部留在调度/时间过滤与审计层；模型**只接收**通过独立时间过滤后、经由唯一构造函数 `d2_input_adapter.build_model_visible_item()` 产出的盲测载荷，红队扫描全表 **{len(trading_df)}** 条序列化载荷（`native` 与 `matched_lead` 两种模式）均检出 **0 条**结构性分组泄漏。",
        f"3. **实际发送层检查（`ai_safety_engine/detector.py` 模拟 `requests.post` 截获）**：针对 v2 复审指出的 `_call_openai_compatible_llm` 另行拼装 `known_at`、`source`、`url` 问题，成员 A 侧已在最终请求处改为统一白名单构造函数 `build_llm_user_payload()`（仅保留 `target_symbol`、统一映射 `company_name` 以及单条新闻白名单 `id`/`title`/`text`），保留合规匿名 `id` 并对含原始编号的 `id` 自动匿名化与响应还原；原始 `source`、`url` 与时间戳保留在 PIT 过滤后的 `NewsItem` 中专供审计和逐字证据回查，绝不将盲测载荷重新当作带时间的原始新闻。`verify_d1_1_outputs.py` 通过本地 mock `requests.post` 全量截获 **{len(trading_df)}** 条最终 `messages`（0 外部网络请求），断言无来源、网址字段、时间精度、原始编号或研究标签泄漏，且返回证据 100% 正确映射回原始来源与时间字段。",
        "",
        "### 2.2 统一 D2 输入适配器与真实 `ec3f017` / `c88532d` 精度复验",
        f"- `adapt_row_for_member_a_pit(row)` 在 `time_precision == 'date_only'` 时自动省略合成 `available_at_utc`、仅向 `ec3f017::NewsItem.from_dict` 传入 `known_at`（+ `published_at`），使全部 **{int((ev_in_audit_df['member_a_parsed_precision']=='date_only').sum())} / {len(ev_in_audit_df)}** 篇池内事件在经过真实适配器后原生解析为 **`time_precision='date_only'`**，且 `ec3f017` 自主合成的美东日终 UTC 与调度表及 T6.5.1（`c88532d`）**100% 逐秒一致**。",
        f"- 全部 **{int((ctrl_audit_in_df['member_a_parsed_precision']=='exact_utc').sum())} / {len(ctrl_audit_in_df)}** 条普通对照经同一适配器传入 `ec3f017` 后原生解析为 **`time_precision='exact_utc'`**，盘前/盘中当日放行、盘后顺延至下一交易日，与 T6.5.1 实测 **100% 一致**。",
        f"- 全部 **{len(ev_in_audit_df)} / {len(ev_in_audit_df)}** 篇事件新闻在 `known_at` 同日收盘被 T6.5.1 100% 拦截，首次可用日均等于严格晚于 `known_at` 的首个行情交易日；全表 **{len(trading_df)} / {len(trading_df)}** 条入库记录在首次可用交易日 100% 通过 T6.5.1 与 `ec3f017` 双校验。",
        "",
        "### 2.3 实际提交给模型的盲测序列化入参样例（完整 4 条样例见 `model_visible_inputs_sample.json`）",
        "",
        "模式 A：`granularity_mode='native'`（保留清洗后完整正文/摘要，供分层评估）：",
        "```json",
        sample_ev_json,
        "```",
        "",
        "模式 B：`granularity_mode='matched_lead'`（正负样本统一规整为 ≤360 字标题+导语，消除长文 vs 摘要长度捷径）：",
        "```json",
        sample_lead_json,
        "```",
        "",
        "---",
        "",
        "## 三、历史正文证据闭环复核（优先 3 篇 + 晚抓取 AIID + 存档正文对照）",
        "",
        "### 3.1 优先补证 3 篇的最终处置结果",
        "",
        "| 匿名编号 | 原 D1 ID | 标的 | 来源 | 原公开日 → 修订公开日 | 修订可用交易日 | 最早 Wayback UTC | 正文匹配（`cont` / `d1_in_snap`） | 最终处置 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    by_oid = {x["orig_id"]: x for x in event_audit_summary_rows}
    for pid in PRIORITY_3_IDS:
        x = by_oid[pid]
        report_lines.append(
            f"| `{x['anon_id']}` | `{x['orig_id']}` | `{x['ticker']}` | {x['source']} | `{x['orig_known_at']}` → **`{x['known_at']}`** | **`{x['elig_td']}`** | `{x['wb_arch_utc']}` | `{x['wb_cont']}` / `{x['wb_d1in']}` | 确认无更早免费存档（含 Wayback 前缀与 Common Crawl），核验快照正文一致后**保守顺延至有证快照日下一交易日**（A 级） |"
        )

    report_lines.extend(
        [
            "",
            "### 3.2 晚抓取 AIID（27 篇）与未核正文快照（15 篇）全量核查结论",
            f"- **全量 91 篇 Wayback CDX & 正文核验**：升级后的 `verify_historical_versions.py` 已内置 DOM + JSON-LD + React/Next.js + 收盘前修订复核逻辑，共对 **{wb_fetched_count}** 篇命中存档的报道拉取并比对快照正文；其中仅按 `containment >= 0.85` 计为 **{wb_cont_ge_085_all}** 篇，另同时要求未受阻（`not blocked`）且快照正文不少于 300 字符（`text_len >= 300`）时为 **{wb_cont_ge_085_unblocked_300}** 篇（差出的 1 篇为池外 `jiemian.com`，`cont=0.8594` 但正文仅 233 字符且晚存档 +16d 已归入 C 级；所有核验摘要、存档链接、UTC 与哈希均纳入 `historical_evidence_index.json`）。",
            "- **原 15 篇仅查索引未核正文的池内记录**：全部完成正文提取与双向匹配计分（其中 `aboutamazon.com` 修正 `<div class='contentItem-role-text'>` 提取达 `cont=1.0, d1_in_snap=0.9281`；`engadget.com` 2026-02-21 修订版达 `cont=1.0, d1_in_snap=1.0`；`gizmodo.com` 2026-02-20 检出 AIID 文本混入 2 月 21 日后追加的 Amazon 回应，已直接替换为 **2026-02-20T20:22:25Z 0d Wayback 初版快照** `2,662` 字，`cont=1.0`）。",
            "- **原 27 篇按 `AIID lag <= 60d` 自动评 A 的池内记录**：",
            "  - **24 / 27** 篇命中决策收盘前 Wayback 同期快照且正文核验一致（含 `apnews.com` 2022-12-22 21:14:55Z 同日完整版 `cont=0.9968, d1_in_snap=0.9778`），全部保留 **A 级**；",
            "  - **3 / 27** 篇缺少决策收盘前可核验 Wayback 正文，按严格 PIT 准则**降级为 C 级并移出 `trading_news_inputs.parquet`**（所属事件均已有 2–3 篇同事件收盘前 A 级报道覆盖）：",
            "    1. `d1_gold_AIS-450fb11d16002d_05`（TSLA `2023-05-17`, `globalvillagespace.com`, AIID +14d, 最早 Wayback +204d）；",
            "    2. `d1_gold_AIS-9eeffb9ddbd71b_02`（AMZN `2023-05-31`, `11alive.com`, AIID +33d, 无 Wayback 存档）；",
            "    3. `d1_gold_AIS-a62aea8cc85999_03`（MCD `2025-08-04`, `gotrust.nl`, AIID +11d, 最早 Wayback `2025-09-12` +39d）。",
            f"- **池内日级推导边界说明（`23:59:59Z` 保留 `date_only` 精度）**：池内全部 3 篇 `AIID lag == 0d` 记录中，`arstechnica.com`（2023-05-16）已有精确秒级 0d Wayback 存档；其余 **{day_boundary_aiid}** 条 AIID 同日归档记录（`news_50b8a614fa29` / `theguardian.com` `2022-12-22T23:59:59Z`，`news_9a3622d5ce66` / `windowscentral.com` `2024-10-12T23:59:59Z`）与 **{day_boundary_pubmed}** 条 PubMed 官方摘要记录（`news_74aee9aa2f1e` / BMJ `2024-10-01T23:59:59Z`）的 `verified_evidence_utc` 末尾 `23:59:59Z` 均为**日级推导边界**（非真实秒级发布时间），在输入表与成员 A 解析器中均严格保留 **`date_only`** 日期精度（次交易日才可用）。",
            "- **清洗规模**：共对 **{0}** 篇事件候选执行清洗/替换，**{1}** 篇正文哈希发生变更，直接剥离网页噪声 **{2:,}** 字符，清理 36 处假缺失 `'nan'` 与 3 处空串。".format(ev_cleaned_articles, ev_text_changed, ev_total_chars_removed),
            "",
            "### 3.3 全部 91 篇事件候选逐条时间、存档证据与处置明细表",
            "",
            "<details>",
            "<summary>展开查看全部 91 篇事件候选的证据链接、存档 UTC、双向匹配分、核验摘录与最终处置</summary>",
            "",
            "| # | 匿名 ID | 原 D1 ID | 标的 | 池内 | `known_at`（原→新） | 可用日 | 评级 | 存档/证据 UTC | `cont` / `d1_in_snap` | 处置动作 | 证据链接 | 可核片段摘录（节选） |",
            "|---:|---|---|---|:---:|---|---|---|---|---|---|---|---|",
        ]
    )

    for i, x in enumerate(sorted(event_audit_summary_rows, key=lambda z: (not z["in_u30"], z["ticker"], z["orig_known_at"], z["orig_id"])), 1):
        ka_disp = f"`{x['known_at']}`" if x["orig_known_at"] == x["known_at"] else f"`{x['orig_known_at']}`→**`{x['known_at']}`**"
        ev_link = f"[archive]({x['verified_ev_url']})" if x["verified_ev_url"] else "—"
        ev_utc = f"`{x['verified_ev_utc']}`" if x["verified_ev_utc"] else "—"
        sc_str = f"`{x['wb_cont']}` / `{x['wb_d1in']}`" if x["wb_cont"] is not None else "—"
        ex_clean = re.sub(r"[\r\n|]+", " ", x["verified_ev_excerpt"] or "").strip()[:110]
        report_lines.append(
            f"| {i} | `{x['anon_id']}` | `{x['orig_id']}` | `{x['ticker']}` | {'是' if x['in_u30'] else '否'} | {ka_disp} | `{x['elig_td'] or '—'}` | **{x['q_d1_1']}** | {ev_utc} | {sc_str} | `{x['verification_action']}` | {ev_link} | {ex_clean} |"
        )

    report_lines.extend(
        [
            "",
            "</details>",
            "",
            "---",
            "",
            "## 四、普通新闻对照粒度分层与去重重叠窗口关联",
            "",
            "### 4.1 对照文本粒度分层（1,005 条入库对照全量标注，保留于 `news_audit_metadata.parquet`）",
            "",
            "| 文本粒度分层（`text_granularity`） | 细分类型（`granularity_subtype`） | 入库条数 | 说明与 D2 评估建议 |",
            "|---|---|---:|---|",
            f"| `media_summary`（实质媒体摘要） | `substantive_media_summary` | **{ctrl_stats['by_subtype_accepted']['substantive_media_summary']}** | 推荐作为 D2 主对照切片（或配合 `matched_lead` 统一正负样本粒度） |",
            f"| `headline_only`（标题级，正文=标题，合计 **{ctrl_stats['by_granularity_accepted']['headline_only']}** 条） | `sec_edgar_headline_only` | **{ctrl_stats['by_subtype_accepted']['sec_edgar_headline_only']}** | 2016–2025 历史 SEC 公告（支撑历史事件窗口覆盖），建议单列分层报告 |",
            f"| `headline_only` | `finnhub_headline_only` | **{ctrl_stats['by_subtype_accepted']['finnhub_headline_only']}** | Finnhub 无独立摘要的纯标题记录，建议与 SEC 标题级一同分层报告 |",
            f"| `template_or_stub`（模板与极短桩，合计 **{ctrl_stats['by_granularity_accepted']['template_or_stub']}** 条） | `cnbc_morning_squawk_generic_lead` | **{ctrl_stats['by_subtype_accepted']['cnbc_morning_squawk_generic_lead']}** | 复审指出的 3 条 CNBC 通用晨报导语（`Here are five key things...`） |",
            f"| `template_or_stub` | `cnbc_midday_generic_lead` | **{ctrl_stats['by_subtype_accepted']['cnbc_midday_generic_lead']}** | 额外检出的 1 条 CNBC 午盘通用导语 |",
            f"| `template_or_stub` | `benzinga_bare_url_only` | **{ctrl_stats['by_subtype_accepted']['benzinga_bare_url_only']}** | 额外检出的 11 条正文仅为裸 URL 的 Benzinga 记录 |",
            f"| `template_or_stub` | `short_attribution_stub` | **{ctrl_stats['by_subtype_accepted']['short_attribution_stub']}** | 额外检出的 3 条仅含来源后缀（`- Reuters` / `- 13F Filing`）的短桩 |",
            f"| **合格对照合计（按 `anon_news_id` 严格去重）** | - | **{sum(ctrl_stats['by_stream_accepted'].values())}** | 原 1,013 条剔除 8 条（AI 误混 3 + 超 Tiingo 区间 4 + 同公司重复正文 1） |",
            "",
            "### 4.2 单事件匹配（21）与重叠窗口匹配（23）去重关联",
            f"- `trading_news_inputs.parquet` 中每条对照按 `anon_news_id` **严格唯一去重**（绝不因重叠事件窗口重复入表）。",
            f"- `news_id_mapping.parquet` 同时保留单事件排他列 `event_cluster_id`（覆盖 **{len(ctrl_stats['matched_events_d1_single_col_accepted'])} / 25** 事件）与多事件重叠窗口关联列 `matched_event_cluster_ids_json` / `matched_event_window_count`（事件流覆盖 **{len(ctrl_stats['matched_events_from_event_stream_only_overlap'])} / 25**，全量对照覆盖 **{len(ctrl_stats['matched_events_overlap_window_accepted'])} / 25**；其中 **{ctrl_stats['multi_event_overlap_control_count']}** 条去重对照同时关联 ≥2 个重叠事件窗口）。",
            "- 2018 年 TSLA 两个事件窗口（`2018-01-22`、`2018-03-30`）在本地 `primary_news_d1_windows.parquet` 中确为 0 条，保持缺口并附 SEC EDGAR 免费 8-K 线索于 `historical_evidence_index.json`。",
            "",
            "### 4.3 正文原长事后诊断与 D2 实验汇报口径",
            f"- **正文原长分布差异**：入库事件原长中位数为 **{ev_len_median:,}** 字符（最短 **{ev_len_min}** 字符），对照原长中位数为 **{ctrl_len_median:,}** 字符。以本批事件最短长度 **{ev_len_min}** 字符作事后阈值诊断，可识别出全部 **{len(ev_ab_u30)}** 篇事件，同时误判 **{ctrl_ge_ev_min}** 条对照。",
            "- **D2 推荐主比较与分层口径**：",
            f"  1. 建议将**统一导语（`matched_lead`）**与**实质媒体摘要对照（`media_summary`，{ctrl_stats['by_granularity_accepted']['media_summary']} 条）**作为主要比较，原长（`native`）结果另列；",
            f"  2. 将**事件窗口对照（{ctrl_stats['by_stream_accepted']['event_window_matched_ordinary_control']} 条）**与**均匀抽样对照（{ctrl_stats['by_stream_accepted']['natural_continuous_stream_control']} 条）**分开统计；",
            "  3. 按独立事件（`event_cluster_id`）去重统计，并单独报告**剔除 TSLA（Ex-TSLA）**后的结果；",
            "  4. 正式结论须另报事件去重结果、策略 C 相对 B 的实际执行影响与对照误报率，避免把筛选后的事件样本解释为自然连续新闻流。",
            "",
            "---",
            "",
            "## 五、独立事件集中度分析（按 `event_cluster_id` 去重）",
            "",
            f"- **30 股池内 {len(uniq_ev_ab_u30)} 个独立事件**：TSLA 占 **{ev_by_ticker_u30['TSLA']} / {len(uniq_ev_ab_u30)}（{ev_by_ticker_u30['TSLA']/len(uniq_ev_ab_u30)*100:.1f}%）**（对应入库文章 **{art_by_ticker_u30['TSLA']} / {len(ev_ab_u30)}（{art_by_ticker_u30['TSLA']/len(ev_ab_u30)*100:.1f}%）**）。",
            f"- **全部 {len(uniq_ev_ab_all)} 个严格合格独立事件**：TSLA 占 **{ev_by_ticker_all['TSLA']} / {len(uniq_ev_ab_all)}（{ev_by_ticker_all['TSLA']/len(uniq_ev_ab_all)*100:.1f}%）**。",
            f"- **按公司分布（池内 25 事件）**：`{dict(ev_by_ticker_u30.most_common())}`；**按年份分布（池内 25 事件）**：`{dict(sorted(ev_by_year_u30.items()))}`。",
            "",
            "---",
            "",
            "## 六、独立目录从原 D1 交接包到 D1.1 修订输出的完整复算命令",
            "",
            f"- **验证环境**：Python `{py_ver}`，`pandas=={pd_ver}`，`pyarrow=={pa_ver}`，`requests`，`beautifulsoup4`。",
            "- **方式 A：纯离线确定性复算（使用随包交付的 `historical_evidence_index.json`，耗时 <10 秒，0 网络请求）**：",
            "```bash",
            "# 假设已将原 PrimoAgent_D1_Handoff.zip 解压至 <HANDOFF_DIR>，并将本交付包脚本放入 <SCRIPTS_DIR>",
            "python <HANDOFF_DIR>/verify_handoff.py",
            "python <SCRIPTS_DIR>/run_d1_1_pipeline.py \\",
            "  --handoff-dir <HANDOFF_DIR> \\",
            "  --output-dir <CLEAN_OUT_DIR> \\",
            "  --evidence-index <DELIVERED_DATA_DIR>/historical_evidence_index.json \\",
            "  --trading-repo <TRADING_C88532D_DIR> \\",
            "  --member-a-repo <MEMBER_A_EC3F017_DIR>",
            "python <SCRIPTS_DIR>/verify_d1_1_outputs.py \\",
            "  --handoff-dir <HANDOFF_DIR> \\",
            "  --output-dir <CLEAN_OUT_DIR> \\",
            "  --trading-repo <TRADING_C88532D_DIR> \\",
            "  --member-a-repo <MEMBER_A_EC3F017_DIR>",
            "```",
            "- **方式 B：从零在线重建全部 91 篇历史证据索引再跑主流程（免费公开接口，$0 费用）**：",
            "```bash",
            "python <SCRIPTS_DIR>/verify_historical_versions.py \\",
            "  --handoff-dir <HANDOFF_DIR> \\",
            "  --output-dir <CLEAN_OUT_DIR>",
            "# 随后运行上述 run_d1_1_pipeline.py（省略 --evidence-index 将自动读取 <CLEAN_OUT_DIR>/historical_evidence_index.json）与 verify_d1_1_outputs.py",
            "```",
            "",
        ]
    )

    p_report.write_text("\n".join(report_lines), encoding="utf-8")

    # -----------------------------------------------------------------------
    # 步骤 E：写出 manifest.json（纳入全部数据产物、证据索引、样例及全部复算脚本 SHA-256）
    # -----------------------------------------------------------------------
    def _rel_path(fp: Path) -> str:
        try:
            return str(fp.resolve().relative_to(handoff_root)).replace("\\", "/")
        except ValueError:
            try:
                return str(fp.resolve().relative_to(out_root)).replace("\\", "/")
            except ValueError:
                return fp.name

    deliverables_spec = [
        (p_trading, "dataset", "Scheduling/trading news inputs (30-stock universe, canonical company_name, zero labels; filter PIT then pass to d2_input_adapter.build_model_visible_item)"),
        (p_audit, "audit_metadata", "Per-article cleaning audit, SHA-256 hashes, pre-close historical evidence & match scores, control granularity stratification, adapter-verified T6.5.1 + Member A checks"),
        (p_labels, "research_labels_only", "Physically isolated Gold v1 research labels with D1.1 revised event-level coverage summary"),
        (p_mapping, "controlled_id_mapping", "Deduplicated anon_news_id bridge mapping with both exclusive event_cluster_id (21) and overlapping matched_event_cluster_ids_json (23)"),
        (p_rej, "rejected_or_exploratory", "C/D downgraded event articles, out-of-universe exploratory A/B event articles, and rejected control records with explicit reasons"),
        (out_ev_index_path, "evidence_index", "Self-contained $0 historical verification index for all 91 event candidates (archive URLs, UTCs, match metrics, hashes, excerpts, adopted 0d snapshots, PubMed BMJ, SEC TSLA)"),
        (p_sample, "model_input_sample", "Actual serialized leak-free model-visible JSON payload examples (native & matched_lead modes) generated by d2_input_adapter"),
        (p_report, "report", "Comprehensive revised D1.1 report with before/after counts, model payload samples, 91-article evidence table, control stratification, and clean-dir replay commands"),
    ]

    manifest_files = []
    for fp, kind, desc in deliverables_spec:
        rows: Optional[int] = None
        if fp.suffix == ".parquet":
            rows = int(len(pd.read_parquet(fp)))
        elif fp.suffix == ".jsonl":
            rows = sum(1 for ln in fp.open(encoding="utf-8") if ln.strip())
        manifest_files.append(
            {
                "path": _rel_path(fp),
                "filename": fp.name,
                "kind": kind,
                "description": desc,
                "bytes": fp.stat().st_size,
                "rows": rows,
                "sha256": sha256_file(fp),
            }
        )

    scripts_spec = [
        (_THIS_DIR / "d2_input_adapter.py", "Unified D2 PIT adapter (ec3f017/c88532d), canonical 30-stock company_name map, and leak-free model-visible payload constructor"),
        (_THIS_DIR / "verify_historical_versions.py", "Parameterized $0 free-source historical verification script (Wayback CDX/snapshots + PubMed + SEC EDGAR) producing historical_evidence_index.json"),
        (_THIS_DIR / "run_d1_1_pipeline.py", "Parameterized D1.1 cleaning, historical evidence audit, deduplication, and dual-baseline verification pipeline"),
        (_THIS_DIR / "verify_d1_1_outputs.py", "Independent red-team verifier (SHA-256, zero group leakage, adapter precision check, pre-close evidence check, T6.5.1 + ec3f017)"),
    ]
    manifest_scripts = []
    for sp, desc in scripts_spec:
        if sp.exists():
            manifest_scripts.append(
                {
                    "path": f"tools/ai_safety_news_d1_1/{sp.name}",
                    "filename": sp.name,
                    "description": desc,
                    "bytes": sp.stat().st_size,
                    "sha256": sha256_file(sp),
                }
            )

    manifest = {
        "dataset_version": "d1.1-ai-safety-news-cleaned-v2-20261217",
        "generated_at": utc_now_iso(),
        "environment": {
            "python": py_ver,
            "pandas": pd_ver,
            "pyarrow": pa_ver,
        },
        "aligned_baselines": {
            "trading_t651_commit": "c88532df1cfe9299779f6834afe31628448a8d07",
            "member_a_parser_commit": "ec3f017c70bbc7c3ab020a52ea285f79ae0a2335",
            "d1_original_readonly": "data/ai_safety_news_d1/",
            "gold_v1_readonly": "data/ai_safety/gold/",
        },
        "cost_and_compliance": {
            "paid_api_calls": 0,
            "actual_spend_usd": 0.0,
            "modified_d1_or_gold_or_app_code": False,
            "free_verification_sources": [
                "Internet Archive Wayback Machine CDX & Snapshots",
                "NCBI PubMed E-utilities (PMID 39353736)",
                "SEC EDGAR Official Submissions API (CIK 0001318605)",
            ],
        },
        "counts": {
            "d1_baseline_event_articles_reviewed": int(len(event_audit_summary_rows)),
            "d1_original_rejected_readonly_reference": int(len(d1_rejected_lines)),
            "event_quality_distribution_d1_1": dict(sorted(ev_q_counts.items())),
            "event_strict_ab_articles_all": int(len(ev_ab_all)),
            "event_strict_ab_articles_in_universe_30": int(len(ev_ab_u30)),
            "event_strict_ab_articles_out_of_universe": int(len(ev_ab_out)),
            "event_unique_events_strict_ab_all": int(len(uniq_ev_ab_all)),
            "event_unique_events_strict_ab_in_universe_30": int(len(uniq_ev_ab_u30)),
            "event_unique_events_out_of_universe": int(len(uniq_ev_ab_out)),
            "event_deferred_to_first_verified_archive_count": int(len(deferred_rows)),
            "event_t651_status_breakdown": dict(sorted(ev_status_counts.items())),
            "event_on_known_at_best_quality_events": dict(on_day_summary),
            "event_articles_with_cleaning_actions": ev_cleaned_articles,
            "event_articles_text_sha256_changed": ev_text_changed,
            "controls_d1_baseline_reviewed": int(len(ctrl_df)),
            "controls_event_window_input": int(ctrl_stats["by_stream_input"]["event_window_matched_ordinary_control"]),
            "controls_event_window_accepted": int(ctrl_stats["by_stream_accepted"]["event_window_matched_ordinary_control"]),
            "controls_natural_stream_input": int(ctrl_stats["by_stream_input"]["natural_continuous_stream_control"]),
            "controls_natural_stream_accepted": int(ctrl_stats["by_stream_accepted"]["natural_continuous_stream_control"]),
            "controls_total_accepted": int(sum(ctrl_stats["by_stream_accepted"].values())),
            "controls_total_rejected": int(len(ctrl_df) - sum(ctrl_stats["by_stream_accepted"].values())),
            "controls_granularity_accepted": dict(sorted(ctrl_stats["by_granularity_accepted"].items())),
            "controls_granularity_subtype_accepted": dict(sorted(ctrl_stats["by_subtype_accepted"].items())),
            "controls_matched_events_d1_single_col_after_filter": int(len(ctrl_stats["matched_events_d1_single_col_accepted"])),
            "controls_matched_events_event_stream_overlap": int(len(ctrl_stats["matched_events_from_event_stream_only_overlap"])),
            "controls_matched_events_all_controls_overlap": int(len(ctrl_stats["matched_events_overlap_window_accepted"])),
            "controls_multi_event_overlap_unique_news_count": int(ctrl_stats["multi_event_overlap_control_count"]),
            "trading_news_inputs_total_rows": int(len(trading_df)),
            "news_audit_metadata_total_rows": int(len(audit_df)),
            "research_labels_total_rows": int(len(labels_df)),
            "news_id_mapping_total_rows": int(len(mapping_df)),
            "rejected_or_exploratory_jsonl_rows": int(len(rejected_or_exploratory)),
        },
        "concentration": {
            "unique_events_by_ticker_all_31": dict(ev_by_ticker_all.most_common()),
            "unique_events_by_ticker_in_universe_25": dict(ev_by_ticker_u30.most_common()),
            "unique_events_by_year_all_31": dict(sorted(ev_by_year_all.items())),
            "unique_events_by_year_in_universe_25": dict(sorted(ev_by_year_u30.items())),
            "tsla_share_all_unique_events": round(ev_by_ticker_all["TSLA"] / len(uniq_ev_ab_all), 4),
            "tsla_share_in_universe_unique_events": round(ev_by_ticker_u30["TSLA"] / len(uniq_ev_ab_u30), 4),
        },
        "deliverables": manifest_files,
        "scripts": manifest_scripts,
    }
    p_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"counts": manifest["counts"], "concentration": manifest["concentration"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
