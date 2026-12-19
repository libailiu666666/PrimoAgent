"""D1 公共基础设施：目录管理、合规 HTTP 抓取（robots.txt/限流/退避/缓存）、正文提取、规范化与 PIT 校验。"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib import robotparser
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import pandas as pd
import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# 路径常量（严格只读原始资产，所有写入严格限定在 data/ai_safety_news_d1/）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_AI_SAFETY = REPO_ROOT / "data" / "ai_safety"
GOLD_DIR = DATA_AI_SAFETY / "gold"
STAGE0_DIR = DATA_AI_SAFETY / "audit" / "20261004_stage0"
FINAL_V4_DIR = STAGE0_DIR / "final_v4"
RAW_STAGE0_DIR = STAGE0_DIR / "raw"
TIINGO_DIR = REPO_ROOT / "output" / "cache" / "tiingo"
ORIG_NEWS_DIR = REPO_ROOT / "output" / "data" / "news"

D1_ROOT = REPO_ROOT / "data" / "ai_safety_news_d1"
D1_RAW = D1_ROOT / "raw"
D1_HTTP_CACHE = D1_RAW / "http_cache"
D1_EVIDENCE = D1_ROOT / "evidence"
D1_PROCESSED = D1_ROOT / "processed"
D1_CANDIDATES = D1_ROOT / "candidates"
D1_REJECTED = D1_ROOT / "rejected"
D1_MANIFESTS = D1_ROOT / "manifests"
D1_CHECKPOINTS = D1_ROOT / "checkpoints"
D1_REPORTS = D1_ROOT / "reports"

# SEC Fair Access 合规 User-Agent（声明研究用途与联系标识）
DEFAULT_USER_AGENT = "PrimoAgentResearchD1/1.0 (Academic Historical News Provenance Audit; contact: research@primoagent.local)"
SEC_USER_AGENT = "PrimoAgentResearchD1/1.0 (Academic Research; contact@primoagent.local)"

# 常见追踪参数（canonical URL 去重时剥离）
_TRACKING_QUERY_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref", "src", "igshid", "ocid", "cmpid", "guccounter")

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TZ_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2}|[+-]\d{2})$"
)
_ISO_NAIVE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$"
)


def ensure_d1_dirs() -> None:
    """创建全部 D1 独立工作目录。"""
    for d in (
        D1_ROOT,
        D1_RAW,
        D1_HTTP_CACHE,
        D1_EVIDENCE,
        D1_PROCESSED,
        D1_CANDIDATES,
        D1_REJECTED,
        D1_MANIFESTS,
        D1_CHECKPOINTS,
        D1_REPORTS,
    ):
        d.mkdir(parents=True, exist_ok=True)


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


def canonicalize_url(url: Optional[str]) -> str:
    """规范化 URL 用于跨源去重（小写主机、去除追踪参数、去除锚点与末尾斜杠）。"""
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()
    if not u:
        return ""
    try:
        parsed = urlparse(u)
    except Exception:
        return u
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    kept_q = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not any(k.lower().startswith(p) for p in _TRACKING_QUERY_PREFIXES)
    ]
    kept_q.sort()
    query = urlencode(kept_q)
    return urlunparse((scheme, netloc, path, "", query, ""))


def normalize_title(title: Optional[str]) -> str:
    if not title or not isinstance(title, str):
        return ""
    s = title.lower()
    s = re.sub(r"\s*\|\s*[^|]{1,40}$", "", s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def extract_domain(url: Optional[str]) -> str:
    if not url or not isinstance(url, str):
        return ""
    try:
        host = urlparse(url.strip()).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def load_universe_ohlcv_summary() -> Dict[str, Dict[str, Any]]:
    """动态读取当前股票池全部 Tiingo OHLCV 覆盖范围（绝不硬编码）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for fp in sorted(TIINGO_DIR.glob("*_ohlcv.parquet")):
        ticker = fp.name.replace("_ohlcv.parquet", "").upper()
        df = pd.read_parquet(fp, columns=["date"])
        dates = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d").sort_values().unique().tolist()
        out[ticker] = {
            "ticker": ticker,
            "file": str(fp.relative_to(REPO_ROOT)).replace("\\", "/"),
            "n_sessions": len(dates),
            "start_date": dates[0] if dates else None,
            "end_date": dates[-1] if dates else None,
            "dates_set": set(dates),
            "dates_sorted": dates,
        }
    return out


def next_trading_day(dates_sorted: Sequence[str], after_date: str) -> Optional[str]:
    """返回严格晚于 after_date 的首个真实美股交易日。"""
    import bisect

    idx = bisect.bisect_right(dates_sorted, after_date)
    if 0 <= idx < len(dates_sorted):
        return dates_sorted[idx]
    return None


def parse_timestamp_strict(raw: Any) -> Dict[str, Any]:
    """严格解析新闻时间字段，遵循 T6.5.1 与 Gold v1 协议（拒绝无时区精确时间与伪造时钟）。"""
    if raw is None:
        return {"valid": False, "precision": "missing", "utc_iso": None, "date_et": None, "reason": "missing"}
    if not isinstance(raw, str):
        return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "non_string"}
    text = raw.strip()
    if not text:
        return {"valid": False, "precision": "missing", "utc_iso": None, "date_et": None, "reason": "empty"}

    if _DATE_ONLY_RE.match(text):
        try:
            d = pd.Timestamp(text)
            if pd.isna(d):
                return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "invalid_date"}
            eod_utc = (
                pd.Timestamp(f"{text} 23:59:59")
                .tz_localize("America/New_York")
                .tz_convert("UTC")
            )
            return {
                "valid": True,
                "precision": "date_only",
                "utc_iso": eod_utc.isoformat().replace("+00:00", "Z"),
                "date_et": text,
                "reason": None,
            }
        except Exception:
            return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "invalid_date"}

    if _ISO_NAIVE_RE.match(text):
        return {
            "valid": False,
            "precision": "invalid",
            "utc_iso": None,
            "date_et": None,
            "reason": "naive_datetime_without_timezone",
        }

    if _ISO_TZ_RE.match(text):
        parse_t = text + ":00" if re.search(r"[+-]\d{2}$", text) else text
        try:
            ts = pd.Timestamp(parse_t)
            if pd.isna(ts) or ts.tzinfo is None:
                return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "parse_error"}
            ts_utc = ts.tz_convert("UTC")
            et_date = ts_utc.tz_convert("America/New_York").date().isoformat()
            # 识别常见聚合数据库填补的 00:00:00Z 伪精确时间（保留原字段但提醒核验）
            return {
                "valid": True,
                "precision": "exact_utc",
                "utc_iso": ts_utc.isoformat().replace("+00:00", "Z"),
                "date_et": et_date,
                "is_midnight_utc": (ts_utc.hour == 0 and ts_utc.minute == 0 and ts_utc.second == 0),
                "reason": None,
            }
        except Exception:
            return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "parse_error"}

    return {"valid": False, "precision": "invalid", "utc_iso": None, "date_et": None, "reason": "nonstandard_format"}


def extract_html_article_and_metadata(html: str, url: str = "") -> Dict[str, Any]:
    """使用 BeautifulSoup + lxml 从公开网页提取标题、正文文本与发布/修改元数据。"""
    soup = BeautifulSoup(html, "lxml")

    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()

    meta_pub_dates: List[Dict[str, str]] = []
    meta_mod_dates: List[Dict[str, str]] = []
    meta_desc = ""

    # 1. Meta tags
    for tag in soup.find_all("meta"):
        prop = (tag.get("property") or tag.get("name") or tag.get("itemprop") or "").strip().lower()
        content = (tag.get("content") or "").strip()
        if not content:
            continue
        if prop in ("og:title", "twitter:title") and not title:
            title = content
        if prop in ("description", "og:description", "twitter:description") and not meta_desc:
            meta_desc = content
        if prop in (
            "article:published_time",
            "og:article:published_time",
            "datepublished",
            "publishdate",
            "pubdate",
            "dc.date.issued",
            "parsely-pub-date",
            "sailthru.date",
            "cXenseParse:recs:publishtime".lower(),
        ):
            meta_pub_dates.append({"source": f"meta:{prop}", "value": content})
        if prop in ("article:modified_time", "datemodified", "og:updated_time", "last-modified"):
            meta_mod_dates.append({"source": f"meta:{prop}", "value": content})

    # 2. JSON-LD structured data
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_js = script.string or script.get_text() or ""
        if not raw_js.strip():
            continue
        try:
            obj = json.loads(raw_js)
        except Exception:
            continue
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, dict):
                if cur.get("headline") and not title:
                    title = str(cur["headline"]).strip()
                if cur.get("datePublished"):
                    meta_pub_dates.append({"source": "jsonld:datePublished", "value": str(cur["datePublished"]).strip()})
                if cur.get("dateCreated"):
                    meta_pub_dates.append({"source": "jsonld:dateCreated", "value": str(cur["dateCreated"]).strip()})
                if cur.get("dateModified"):
                    meta_mod_dates.append({"source": "jsonld:dateModified", "value": str(cur["dateModified"]).strip()})
                for v in cur.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)

    # 3. <time datetime="...">
    for t_tag in soup.find_all("time")[:5]:
        dt_attr = (t_tag.get("datetime") or "").strip()
        if dt_attr:
            meta_pub_dates.append({"source": "html:time", "value": dt_attr})

    # 4. 正文提取（优先 <article> / <main>，剔除脚本/样式/导航/页脚）
    for bad in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe"]):
        bad.decompose()

    container = soup.find("article") or soup.find("main") or soup.body or soup
    paragraphs: List[str] = []
    for p in container.find_all(["p", "h1", "h2", "h3", "li"]):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(txt) >= 25:
            paragraphs.append(txt)

    # 去重相邻重复段
    dedup_p: List[str] = []
    seen_p = set()
    for p in paragraphs:
        if p not in seen_p:
            seen_p.add(p)
            dedup_p.append(p)
    body_text = "\n\n".join(dedup_p)

    # 粗略检测反爬/验证码/付费墙提示（绝不绕过，诚实标注）
    lower_sample = (title + " " + body_text[:1500]).lower()
    blocked_indicators = [
        "enable javascript and cookies",
        "verify you are human",
        "checking your browser",
        "captcha",
        "access denied",
        "subscribe to read",
        "subscription required",
        "sign in to continue reading",
        "please log in to view",
        "403 forbidden",
        "attention required! | cloudflare",
    ]
    blocked_reason = next((ind for ind in blocked_indicators if ind in lower_sample), None)

    return {
        "title": title,
        "meta_description": meta_desc,
        "text": body_text,
        "text_length": len(body_text),
        "published_candidates": meta_pub_dates,
        "modified_candidates": meta_mod_dates,
        "blocked_reason": blocked_reason,
    }


class PoliteHttpFetcher:
    """遵守 robots.txt、分域名限流、指数退避、HTTP 429 与本地磁盘缓存的免费 HTTP 客户端。"""

    def __init__(
        self,
        cache_dir: Path = D1_HTTP_CACHE,
        min_domain_interval_sec: float = 0.8,
        timeout_sec: float = 15.0,
        max_retries: int = 2,
        respect_robots: bool = True,
        user_agent: str = DEFAULT_USER_AGENT,
    ):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_domain_interval_sec = min_domain_interval_sec
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.respect_robots = respect_robots
        self.user_agent = user_agent
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self._last_req_by_domain: Dict[str, float] = {}
        self._robots_cache: Dict[str, Optional[robotparser.RobotFileParser]] = {}
        self.stats: Dict[str, int] = {
            "cache_hits": 0,
            "network_requests": 0,
            "http_200": 0,
            "robots_blocked": 0,
            "errors": 0,
        }

    def _cache_path(self, url: str) -> Path:
        h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{h}.json"

    def _throttle(self, domain: str) -> None:
        now = time.monotonic()
        last = self._last_req_by_domain.get(domain, 0.0)
        wait = self.min_domain_interval_sec - (now - last)
        if wait > 0:
            time.sleep(wait)
        self._last_req_by_domain[domain] = time.monotonic()

    def _can_fetch_robots(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        if base in self._robots_cache:
            rp = self._robots_cache[base]
            return True if rp is None else rp.can_fetch(self.user_agent, url)
        rp = robotparser.RobotFileParser()
        robots_url = f"{base}/robots.txt"
        try:
            resp = self.session.get(robots_url, timeout=6.0)
            if resp.status_code == 200 and resp.text:
                rp.parse(resp.text.splitlines())
                self._robots_cache[base] = rp
                return rp.can_fetch(self.user_agent, url)
            self._robots_cache[base] = None
            return True
        except Exception:
            self._robots_cache[base] = None
            return True

    def fetch(
        self,
        url: str,
        *,
        use_cache: bool = True,
        extra_headers: Optional[Dict[str, str]] = None,
        check_robots: bool = True,
        max_bytes: int = 2_000_000,
    ) -> Dict[str, Any]:
        """抓取单个 URL 并落盘缓存（不绕过验证码、付费墙、登录墙或 robots.txt 禁止）。"""
        cp = self._cache_path(url)
        if use_cache and cp.exists():
            try:
                cached = json.loads(cp.read_text(encoding="utf-8"))
                self.stats["cache_hits"] += 1
                return cached
            except Exception:
                pass

        domain = extract_domain(url)
        if check_robots and not self._can_fetch_robots(url):
            self.stats["robots_blocked"] += 1
            res = {
                "url": url,
                "final_url": url,
                "ok": False,
                "status_code": None,
                "error": "disallowed_by_robots_txt",
                "retrieved_at": utc_now_iso(),
                "content_type": "",
                "content_sha256": None,
                "text": "",
                "extracted": None,
            }
            cp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
            return res

        last_err = None
        for attempt in range(self.max_retries + 1):
            self._throttle(domain)
            self.stats["network_requests"] += 1
            try:
                resp = self.session.get(
                    url,
                    headers=extra_headers,
                    timeout=self.timeout_sec,
                    allow_redirects=True,
                )
                status = int(resp.status_code)
                if status == 429 or (500 <= status < 600):
                    last_err = f"http_{status}"
                    if attempt < self.max_retries:
                        retry_after = resp.headers.get("Retry-After")
                        sleep_s = float(retry_after) if (retry_after and retry_after.isdigit()) else (1.5 * (2 ** attempt))
                        time.sleep(min(sleep_s, 10.0))
                        continue
                raw_bytes = resp.content[:max_bytes]
                ctype = resp.headers.get("Content-Type", "")
                enc = resp.encoding or "utf-8"
                body_str = raw_bytes.decode(enc, errors="replace")
                extracted = None
                if status == 200 and ("html" in ctype.lower() or "<html" in body_str[:500].lower()):
                    extracted = extract_html_article_and_metadata(body_str, resp.url)
                if status == 200:
                    self.stats["http_200"] += 1
                res = {
                    "url": url,
                    "final_url": resp.url,
                    "ok": status == 200,
                    "status_code": status,
                    "error": None if status == 200 else f"http_{status}",
                    "retrieved_at": utc_now_iso(),
                    "content_type": ctype,
                    "content_bytes": len(raw_bytes),
                    "content_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                    "raw_text": body_str if ("json" in ctype.lower() or "xml" in ctype.lower() or "text/plain" in ctype.lower()) else "",
                    "extracted": extracted,
                }
                cp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
                return res
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    time.sleep(1.5 * (2 ** attempt))

        self.stats["errors"] += 1
        res = {
            "url": url,
            "final_url": url,
            "ok": False,
            "status_code": None,
            "error": last_err or "request_failed",
            "retrieved_at": utc_now_iso(),
            "content_type": "",
            "content_bytes": 0,
            "content_sha256": None,
            "raw_text": "",
            "extracted": None,
        }
        cp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        return res
