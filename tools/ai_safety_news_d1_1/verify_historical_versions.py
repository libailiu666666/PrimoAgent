"""PrimoAgent D1.1 免费公开来源历史版本核验脚本（Wayback Machine CDX/快照 + PubMed + SEC EDGAR）。

设计原则：
  1. 费用严格为 $0（仅访问公开免费接口，遵守限流，绝不绕过付费墙或验证码）；
  2. 全参数化 CLI（--handoff-dir / --output-dir / --cache-dir），可在任意独立目录从原 D1 交接包完整复算；
  3. 覆盖全部 91 篇原 D1 事件候选：查询最早同期 Wayback 200 快照（含去查询参数与去 www 归一化），
     并内置 HTML 正文 + JSON-LD articleBody + React/Next.js 状态多策略提取，
     彻底取代零散脚本 extra_snaps.json；
  4. 输出轻量、自包含、可纳入 manifest.json 的 historical_evidence_index.json（含原始链接、存档 UTC、
     文本哈希、双向正文匹配度、400 字核验摘录，以及仅对少数替换篇目保留的 adopted_full_text）。
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup

UA = "PrimoAgentResearchD11/2.0 (Academic Historical Version Verification; contact: research@primoagent.local)"
SESSION = requests.Session()
SESSION.headers.update(
    {
        "User-Agent": UA,
        "Accept": "text/html,application/json,application/xml;q=0.9,*/*;q=0.8",
    }
)

# 对少数需要将历史同期原文直接替换原 D1 文本的篇目，将提取后的完整同期正文写入 evidence index 以支持纯离线复算
ADOPT_SNAPSHOT_TEXT_IDS = frozenset(
    (
        "d1_gold_AIS-6dcc13936932d3_01",  # TSLA 2022-12-21 CNN: 0d Wayback JSON-LD 完整正文替代 212 字乱码摘录
        "d1_gold_AIS-f91cc875793402_01",  # GM 2022-05-27 Wired: 0d Wayback 初版替代含事后更新注的 AIID 版
        "d1_gold_AIS-2762db3dc95acd_06",  # GM 2023-08-18 ABC7: 0d Wayback 初版替代次日扩写+2026推荐版
        "d1_gold_AIS-89794130a3f334_04",  # AMZN 2026-02-20 Gizmodo: 0d Wayback 初版（2,662字）替代含 2026-02-21 后追加回应的 AIID 版
    )
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def wb_ts_to_iso_utc(ts: Optional[str]) -> Optional[str]:
    if not ts or len(str(ts)) < 14:
        return None
    s = str(ts)
    try:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}T{s[8:10]}:{s[10:12]}:{s[12:14]}Z"
    except Exception:
        return None


def cached_get(
    url: str,
    *,
    cache_dir: Path,
    key_prefix: str,
    timeout: float = 20.0,
    sleep_sec: float = 0.45,
    max_chars: int = 2_500_000,
    refresh_if_truncated_at_600k: bool = False,
) -> Dict[str, Any]:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    fp = cache_dir / f"{key_prefix}_{h}.json"
    if fp.exists():
        cached = json.loads(fp.read_text(encoding="utf-8"))
        # 若旧缓存恰在 600,000 字符截断且本次需要完整读取（如 CNBC 1.09MB 页面），自动重拉一次
        if not (refresh_if_truncated_at_600k and cached.get("ok") and len(cached.get("text") or "") == 600_000):
            return cached

    time.sleep(sleep_sec)
    rec: Dict[str, Any] = {
        "url": url,
        "fetched_at": utc_now(),
        "ok": False,
        "status_code": None,
        "text": "",
        "error": None,
    }
    for attempt in range(2):
        try:
            r = SESSION.get(url, timeout=timeout, allow_redirects=True)
            rec["status_code"] = r.status_code
            rec["final_url"] = r.url
            if r.status_code == 200:
                if r.encoding and r.encoding.lower() in ("iso-8859-1", "latin-1"):
                    try:
                        rec["text"] = r.content.decode("utf-8")
                    except UnicodeDecodeError:
                        rec["text"] = r.text
                else:
                    rec["text"] = r.text
                rec["ok"] = True
                break
            elif r.status_code in (429, 503, 504) and attempt == 0:
                time.sleep(2.5)
                continue
            else:
                rec["error"] = f"http_{r.status_code}"
                break
        except Exception as exc:
            rec["error"] = str(exc)
            if attempt == 0:
                time.sleep(1.5)

    if len(rec["text"]) > max_chars:
        rec["text"] = rec["text"][:max_chars]
    fp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return rec


def token_metrics(d1_text: str, snap_text: str) -> Dict[str, float]:
    """计算双向词集合重合指标：Jaccard、Containment、D1 被快照覆盖率、快照被 D1 覆盖率。"""
    t_d1 = set(re.findall(r"[a-z0-9]{3,}", d1_text.lower()))
    t_sn = set(re.findall(r"[a-z0-9]{3,}", snap_text.lower()))
    # 对中文页面同时补充双字切分
    if len(t_d1) < 20 or len(t_sn) < 20:
        zh_d1 = set(re.findall(r"[\u4e00-\u9fff]{2}", d1_text))
        zh_sn = set(re.findall(r"[\u4e00-\u9fff]{2}", snap_text))
        t_d1 |= zh_d1
        t_sn |= zh_sn
    if not t_d1 or not t_sn:
        return {
            "jaccard_vs_d1": 0.0,
            "containment_vs_d1": 0.0,
            "d1_in_snap_ratio": 0.0,
            "snap_in_d1_ratio": 0.0,
        }
    inter = len(t_d1 & t_sn)
    return {
        "jaccard_vs_d1": round(inter / len(t_d1 | t_sn), 4),
        "containment_vs_d1": round(inter / min(len(t_d1), len(t_sn)), 4),
        "d1_in_snap_ratio": round(inter / len(t_d1), 4),
        "snap_in_d1_ratio": round(inter / len(t_sn), 4),
    }


def _detect_blocked(title: str, body: str) -> Optional[str]:
    low = (title + " " + body[:1200]).lower()
    for k in (
        "subscribe to read",
        "subscription required",
        "verify you are human",
        "captcha",
        "access denied",
        "403 forbidden",
        "enable javascript and cookies to continue",
    ):
        if k in low:
            return k
    return None


def _extract_dom_body(html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    for wb_el in soup.find_all(id=re.compile(r"^wm-ipp", re.I)):
        wb_el.decompose()
    for bad in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe", "button"]):
        bad.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    container = soup.find("article") or soup.find("main") or soup.body or soup
    paras: List[str] = []
    seen = set()
    for p in container.find_all(["p", "h1", "h2", "h3"]):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(txt) >= 25 and txt not in seen:
            seen.add(txt)
            paras.append(txt)
    # 兼容使用 <div class="...contentItem-role-text..."> 或纯 div 承载正文的站点（如 aboutamazon.com）
    if len("\n\n".join(paras)) < 300:
        for dv in container.find_all("div", class_=re.compile(r"(contentItem-role-text|article-text|RichText|story-body)", re.I)):
            txt = re.sub(r"\s+", " ", dv.get_text(" ", strip=True)).strip()
            if len(txt) >= 35 and txt not in seen:
                seen.add(txt)
                paras.append(txt)
    body = "\n\n".join(paras)
    return {
        "method": "dom_article_p",
        "title": title,
        "text": body,
        "text_len": len(body),
        "blocked": _detect_blocked(title, body),
    }


def _collect_jsonld_bodies(obj: Any, acc: List[Tuple[str, str]]) -> None:
    if isinstance(obj, dict):
        ab = obj.get("articleBody")
        hl = obj.get("headline") or obj.get("name") or ""
        if isinstance(ab, str) and len(ab.strip()) >= 120:
            acc.append((str(hl).strip(), html_lib.unescape(ab.strip())))
        elif isinstance(ab, list):
            joined = "\n\n".join(str(x).strip() for x in ab if isinstance(x, str) and x.strip())
            if len(joined) >= 120:
                acc.append((str(hl).strip(), html_lib.unescape(joined)))
        for v in obj.values():
            _collect_jsonld_bodies(v, acc)
    elif isinstance(obj, list):
        for item in obj:
            _collect_jsonld_bodies(item, acc)


def _extract_jsonld_body(html: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    found: List[Tuple[str, str]] = []
    for sc in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = (sc.string or sc.get_text() or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        _collect_jsonld_bodies(data, found)
    if not found:
        return None
    found.sort(key=lambda x: len(x[1]), reverse=True)
    hl, body = found[0]
    body = re.sub(r"\r\n?", "\n", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    t = hl or title
    return {
        "method": "jsonld_articleBody",
        "title": t,
        "text": body,
        "text_len": len(body),
        "blocked": _detect_blocked(t, body),
    }


def _extract_embedded_json_body(html: str, d1_text: str) -> Optional[Dict[str, Any]]:
    """从 React/Next.js/Sinclair 内嵌 JSON 状态提取正文（处理 CNBC、CBS Austin、AboutAmazon 等页面）。"""
    candidates: List[str] = []
    # 1. 抓取 JSON 字符串中的 "articleBody" / "richText" / "storyText" / "body"（评估所有候选而非仅最长，避免选到侧栏新闻）
    for pat in (
        re.compile(r'"articleBody"\s*:\s*"((?:\\.|[^"\\]){200,})"', re.S),
        re.compile(r'"richText"\s*:\s*"((?:\\.|[^"\\]){200,})"', re.S),
        re.compile(r'"storyText"\s*:\s*"((?:\\.|[^"\\]){200,})"', re.S),
        re.compile(r'"body"\s*:\s*"((?:\\.|[^"\\]){200,})"', re.S),
    ):
        for m in pat.finditer(html):
            raw_s = m.group(1)
            try:
                decoded = json.loads(f'"{raw_s}"')
            except Exception:
                decoded = raw_s.replace(r"\n", "\n").replace(r'\"', '"')
            if "<p" in decoded.lower() or "<div" in decoded.lower():
                decoded = BeautifulSoup(decoded, "html.parser").get_text("\n\n", strip=True)
            decoded = html_lib.unescape(re.sub(r"\n{3,}", "\n\n", decoded)).strip()
            if len(decoded) >= 200:
                candidates.append(decoded)

    # 2. Next.js App Router self.__next_f.push([...]) 字符串块提取（如 aboutamazon.com）
    next_f_chunks: List[str] = []
    for m in re.finditer(r'self\.__next_f\.push\(\[\s*\d+\s*,\s*"((?:\\.|[^"\\]){120,})"\s*\]\)', html, re.S):
        try:
            dec = json.loads(f'"{m.group(1)}"')
        except Exception:
            dec = m.group(1)
        # 提取其中的可读句子/段落片段（含 children 文本或 HTML <p>）
        if "<p" in dec.lower():
            t = BeautifulSoup(dec, "html.parser").get_text("\n\n", strip=True)
            if len(t) >= 120:
                next_f_chunks.append(t)
        for tm in re.finditer(r'"(?:text|value|children|description)"\s*:\s*"((?:\\.|[^"\\]){35,})"', dec):
            try:
                seg = json.loads(f'"{tm.group(1)}"')
            except Exception:
                seg = tm.group(1)
            seg = re.sub(r"\s+", " ", seg).strip()
            if len(seg) >= 35 and not seg.startswith(("http", "/", "{", "[")):
                next_f_chunks.append(seg)
    if next_f_chunks:
        dedup_nf = list(dict.fromkeys(next_f_chunks))
        candidates.append("\n\n".join(dedup_nf))

    # 3. 回退扫描全文所有 <p> 文本（解决 <article> 截断如 STAT News 或隐藏 DOM 如 CNBC）
    soup = BeautifulSoup(html, "html.parser")
    for wb_el in soup.find_all(id=re.compile(r"^wm-ipp", re.I)):
        wb_el.decompose()
    all_p = []
    seen = set()
    for p in soup.find_all("p"):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(txt) >= 35 and txt not in seen:
            seen.add(txt)
            all_p.append(txt)
    if len(all_p) >= 3:
        candidates.append("\n\n".join(all_p))
    # 4. 对无 script/style 的全文可见文本块兜底提取（处理 Engadget 旧模板或嵌套 div 正文）
    for bad in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe"]):
        bad.decompose()
    vis_lines = [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines()]
    vis_lines = [ln for ln in vis_lines if len(ln) >= 35]
    if vis_lines:
        candidates.append("\n\n".join(list(dict.fromkeys(vis_lines))[:120]))

    if not candidates:
        return None
    m_t = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = html_lib.unescape(re.sub(r"\s+", " ", m_t.group(1)).strip()) if m_t else ""
    best_body = max(
        candidates,
        key=lambda b: (
            round(token_metrics(d1_text, b)["containment_vs_d1"], 3),
            round(token_metrics(d1_text, b)["d1_in_snap_ratio"], 3),
            min(len(b), 20000),
        ),
    )
    return {
        "method": "embedded_json_or_all_p",
        "title": title,
        "text": best_body,
        "text_len": len(best_body),
        "blocked": _detect_blocked(title, best_body),
    }


def extract_best_snapshot_body(html: str, d1_text: str, *, prefer_longest_unblocked: bool = False) -> Dict[str, Any]:
    """运行多策略正文提取，选出与 D1 文本匹配度最高（或完整原文最长）的清晰结果。"""
    cands: List[Dict[str, Any]] = []
    dom_res = _extract_dom_body(html)
    cands.append(dom_res)

    jld_res = _extract_jsonld_body(html)
    if jld_res:
        cands.append(jld_res)

    emb_res = _extract_embedded_json_body(html, d1_text)
    if emb_res:
        cands.append(emb_res)

    scored = []
    for c in cands:
        m = token_metrics(d1_text, c["text"])
        c_full = {**c, **m}
        is_ok = (c_full["blocked"] is None) and (c_full["text_len"] >= 200)
        if prefer_longest_unblocked:
            score_key = (
                1 if is_ok else 0,
                1 if c_full["method"] == "jsonld_articleBody" and c_full["text_len"] >= 1000 else 0,
                c_full["text_len"],
                c_full["containment_vs_d1"],
            )
        else:
            score_key = (
                1 if is_ok else 0,
                round(c_full["containment_vs_d1"], 2),
                round(c_full["d1_in_snap_ratio"], 2),
                min(c_full["text_len"], 15000),
            )
        scored.append((score_key, c_full))

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def _url_cdx_variants(url: str) -> List[str]:
    """构造无追踪参数、去 query、去 www 的 CDX 候选 URL（最多 3 个）。"""
    out: List[str] = []
    u = url.strip()
    if u:
        out.append(u)
    p = urlparse(u)
    no_q = f"{p.scheme}://{p.netloc}{p.path}" if p.scheme and p.netloc else u
    if no_q and no_q not in out:
        out.append(no_q)
    host_no_www = p.netloc[4:] if p.netloc.lower().startswith("www.") else p.netloc
    bare = f"{host_no_www}{p.path}"
    if bare and bare not in out:
        out.append(bare)
    return out


def query_wayback_cdx_earliest(url: str, target_date: str, *, cache_dir: Path) -> Dict[str, Any]:
    """查询目标 URL 在 target_date - 2d 起的最早有效 200 HTML 快照（不按天折叠，确保捕获当日最早精确 UTC）。"""
    tgt = pd.Timestamp(target_date)
    from_str = (tgt - pd.Timedelta(days=2)).strftime("%Y%m%d")

    all_entries: List[Tuple[int, str, str]] = []
    seen_ts: set[str] = set()
    cdx_ok_any = False
    last_err: Optional[str] = None
    queried_variants: List[str] = []

    for var_url in _url_cdx_variants(url):
        queried_variants.append(var_url)
        cdx_url = (
            f"https://web.archive.org/cdx/search/cdx?url={quote(var_url, safe='')}"
            f"&output=json&filter=statuscode:200&filter=mimetype:text/html"
            f"&from={from_str}&limit=15"
        )
        res = cached_get(cdx_url, cache_dir=cache_dir, key_prefix="cdx2", timeout=15.0, sleep_sec=0.4)
        if res["ok"]:
            cdx_ok_any = True
        else:
            last_err = res.get("error")
            continue
        txt = (res.get("text") or "").strip()
        if not txt:
            continue
        try:
            rows = json.loads(txt)
        except Exception as exc:
            last_err = f"json_error:{exc}"
            continue
        if not isinstance(rows, list) or len(rows) < 2:
            continue
        hdr = rows[0]
        for r in rows[1:]:
            if len(r) != len(hdr):
                continue
            e = dict(zip(hdr, r))
            ts = str(e.get("timestamp") or "")
            if len(ts) < 14 or ts in seen_ts:
                continue
            try:
                d_snap = pd.Timestamp(f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}")
                gap = int((d_snap - tgt).days)
            except Exception:
                continue
            seen_ts.add(ts)
            all_entries.append((gap, ts, str(e.get("original") or var_url)))
        # 一旦精确 URL 在 [-2d, +1d] 已命中极早期快照，无需再发后续变体请求
        if any(-2 <= g <= 1 for g, _, _ in all_entries):
            break

    out: Dict[str, Any] = {
        "cdx_ok": cdx_ok_any,
        "cdx_error": None if all_entries else last_err,
        "queried_variants": queried_variants,
        "snapshot_count": len(all_entries),
        "earliest_timestamp": None,
        "earliest_utc": None,
        "earliest_gap_days": None,
        "chosen_timestamp": None,
        "chosen_utc": None,
        "chosen_gap_days": None,
        "chosen_archive_url": None,
        "chosen_id_url": None,
    }
    if not all_entries:
        return out

    # 严格按时间升序取不早于 target_date - 2d 的最早快照，同时保留前 8 个早期快照候选供修订复核
    all_entries.sort(key=lambda x: x[1])
    best_gap, best_ts, best_orig = all_entries[0]
    out["earliest_timestamp"] = best_ts
    out["earliest_utc"] = wb_ts_to_iso_utc(best_ts)
    out["earliest_gap_days"] = best_gap
    out["chosen_timestamp"] = best_ts
    out["chosen_utc"] = wb_ts_to_iso_utc(best_ts)
    out["chosen_gap_days"] = best_gap
    out["chosen_archive_url"] = f"https://web.archive.org/web/{best_ts}/{best_orig}"
    out["chosen_id_url"] = f"https://web.archive.org/web/{best_ts}id_/{best_orig}"
    out["early_candidates"] = [
        {
            "timestamp": ts,
            "utc": wb_ts_to_iso_utc(ts),
            "gap_days": g,
            "archive_url": f"https://web.archive.org/web/{ts}/{orig}",
            "id_url": f"https://web.archive.org/web/{ts}id_/{orig}",
        }
        for g, ts, orig in all_entries[:8]
        if -2 <= g <= 3
    ]
    return out


def fetch_pubmed_bmj(cache_dir: Path) -> Dict[str, Any]:
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=39353736&retmode=xml"
    res = cached_get(url, cache_dir=cache_dir, key_prefix="pubmed", timeout=15.0, sleep_sec=0.3)
    out: Dict[str, Any] = {
        "ok": res["ok"],
        "pmid": "39353736",
        "url": "https://pubmed.ncbi.nlm.nih.gov/39353736/",
        "title": "",
        "abstract": "",
        "abstract_sha256": None,
        "epub_date": None,
        "entrez_date": None,
    }
    if not res["ok"] or not res["text"]:
        return out
    root = ET.fromstring(res["text"])
    art = root.find(".//PubmedArticle")
    if art is None:
        return out
    t_el = art.find(".//ArticleTitle")
    if t_el is not None:
        out["title"] = "".join(t_el.itertext()).strip()
    abs_parts = []
    for ab in art.findall(".//Abstract/AbstractText"):
        lbl = ab.attrib.get("Label")
        txt = "".join(ab.itertext()).strip()
        if txt:
            abs_parts.append(f"{lbl}: {txt}" if lbl else txt)
    out["abstract"] = "\n\n".join(abs_parts)
    out["abstract_sha256"] = sha256_text(out["abstract"])
    ad = art.find(".//ArticleDate[@DateType='Electronic']")
    if ad is not None:
        y, m, d = ad.findtext("Year"), ad.findtext("Month"), ad.findtext("Day")
        if y and m and d:
            out["epub_date"] = f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
    ed = art.find(".//PubMedPubDate[@PubStatus='entrez']")
    if ed is not None:
        y, m, d = ed.findtext("Year"), ed.findtext("Month"), ed.findtext("Day")
        if y and m and d:
            out["entrez_date"] = f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
    return out


def fetch_sec_tsla_windows(cache_dir: Path) -> Dict[str, Any]:
    url = "https://data.sec.gov/submissions/CIK0001318605.json"
    res = cached_get(url, cache_dir=cache_dir, key_prefix="sec_tsla", timeout=20.0, sleep_sec=0.4)
    out: Dict[str, Any] = {"ok": res["ok"], "cik": "0001318605", "windows": {}}
    if not res["ok"]:
        return out
    data = json.loads(res["text"])
    recent = data.get("filings", {}).get("recent", {})
    forms = list(recent.get("form") or [])
    fdates = list(recent.get("filingDate") or [])
    adates = list(recent.get("acceptanceDateTime") or [])
    accnos = list(recent.get("accessionNumber") or [])
    pdocs = list(recent.get("primaryDocument") or [])
    rpdates = list(recent.get("reportDate") or [])

    for fmeta in (data.get("filings", {}).get("files") or []):
        fname = fmeta.get("name")
        f_from = str(fmeta.get("filingFrom") or "")
        f_to = str(fmeta.get("filingTo") or "")
        if fname and ((f_from <= "2018-05-01" and f_to >= "2018-01-01") or (f_from <= "2023-07-01" and f_to >= "2023-05-01")):
            sub = cached_get(
                f"https://data.sec.gov/submissions/{fname}",
                cache_dir=cache_dir,
                key_prefix="sec_tsla_hist",
                timeout=20.0,
                sleep_sec=0.4,
            )
            if sub["ok"]:
                sd = json.loads(sub["text"])
                forms.extend(sd.get("form") or [])
                fdates.extend(sd.get("filingDate") or [])
                adates.extend(sd.get("acceptanceDateTime") or [])
                accnos.extend(sd.get("accessionNumber") or [])
                pdocs.extend(sd.get("primaryDocument") or [])
                rpdates.extend(sd.get("reportDate") or [])

    for gd in ("2018-01-22", "2018-03-30", "2023-05-25", "2023-05-29"):
        kdt = pd.Timestamp(gd)
        lo = (kdt - pd.Timedelta(days=15)).strftime("%Y-%m-%d")
        hi = (kdt + pd.Timedelta(days=30)).strftime("%Y-%m-%d")
        hits = []
        for form, fd, ad, acc, pdoc, rpd in zip(forms, fdates, adates, accnos, pdocs, rpdates):
            if form in ("8-K", "10-Q", "10-K") and lo <= str(fd) <= hi:
                hits.append(
                    {
                        "form": form,
                        "filingDate": fd,
                        "acceptanceDateTime": ad,
                        "reportDate": rpd,
                        "accessionNumber": acc,
                        "primaryDocument": pdoc,
                    }
                )
        out["windows"][gd] = hits
    return out


def parse_args() -> argparse.Namespace:
    default_root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description="Verify historical versions for all 91 D1 event candidates ($0 free sources).")
    ap.add_argument("--handoff-dir", type=Path, default=Path(os.environ.get("PRIMO_D1_HANDOFF_ROOT", str(default_root))))
    ap.add_argument("--output-dir", type=Path, default=None, help="Defaults to <handoff-dir>/data/ai_safety_news_d1_1")
    ap.add_argument("--cache-dir", type=Path, default=None, help="Defaults to <output-dir>/cache/historical_verification")
    ap.add_argument("--max-snap-gap-days", type=int, default=60, help="Fetch snapshot body if earliest Wayback gap <= this many days (plus audit exceptions)")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    handoff_root = args.handoff_dir.resolve()
    d1_proc = handoff_root / "data" / "ai_safety_news_d1" / "processed"
    out_root = (args.output_dir or (handoff_root / "data" / "ai_safety_news_d1_1")).resolve()
    cache_dir = (args.cache_dir or (out_root / "cache" / "historical_verification")).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    pit_df = pd.read_parquet(d1_proc / "ai_safety_news_pit_eligible.parquet")
    rec_df = pd.read_parquet(d1_proc / "gold_news_recovered.parquet")
    merged = pit_df.merge(
        rec_df[["news_id", "article_role", "page_modified_at", "in_universe_30"]],
        on="news_id",
        how="left",
    )

    records_index: Dict[str, Any] = {}
    snap_fetched = 0
    snap_matched = 0

    print(f"Verifying ALL {len(merged)} D1 event candidates (handoff={handoff_root})...")

    for idx, (_, r) in enumerate(merged.iterrows(), 1):
        nid = str(r["news_id"])
        url = str(r["url"] or "")
        ka = str(r["known_at"] or "")
        prov = str(r["provider"] or "")
        d1_text = str(r["text"] or "")
        dl = str(r["retrieved_at"] or "")[:10]
        aiid_gap: Optional[int] = None
        if prov == "local_aiid_reports_csv" and len(dl) == 10 and len(ka) == 10:
            try:
                aiid_gap = int((pd.Timestamp(dl) - pd.Timestamp(ka)).days)
            except Exception:
                aiid_gap = None

        # 查询 Wayback 最早同期快照（全部 91 篇全覆盖）
        cdx = query_wayback_cdx_earliest(url, ka, cache_dir=cache_dir)

        snap_check: Optional[Dict[str, Any]] = None
        adopted_full_text: Optional[str] = None
        gap_s = cdx.get("chosen_gap_days")

        # 对全部命中同期快照（<= max_snap_gap_days，或特定审计特例 MIT TR）抓取正文并计算双向匹配分
        should_fetch = cdx.get("chosen_id_url") is not None and (
            (gap_s is not None and -2 <= gap_s <= args.max_snap_gap_days)
            or nid == "d1_gold_AIS-5c5d984dd349aa_02"
        )
        if should_fetch:
            snap_res = cached_get(
                cdx["chosen_id_url"],
                cache_dir=cache_dir,
                key_prefix="wbsnap",
                timeout=22.0,
                sleep_sec=0.45,
                max_chars=2_500_000,
                refresh_if_truncated_at_600k=(nid == "d1_gold_AIS-2762db3dc95acd_01"),
            )
            snap_fetched += 1
            if snap_res["ok"] and snap_res["text"]:
                ext = extract_best_snapshot_body(
                    snap_res["text"],
                    d1_text,
                    prefer_longest_unblocked=(nid == "d1_gold_AIS-6dcc13936932d3_01"),
                )
                if ext["containment_vs_d1"] >= 0.85 and ext["blocked"] is None and ext["text_len"] >= 300:
                    snap_matched += 1
                snap_check = {
                    "fetch_ok": True,
                    "extraction_method": ext["method"],
                    "blocked": ext["blocked"],
                    "title": ext["title"][:240],
                    "text_len": ext["text_len"],
                    "text_sha256": sha256_text(ext["text"]),
                    "jaccard_vs_d1": ext["jaccard_vs_d1"],
                    "containment_vs_d1": ext["containment_vs_d1"],
                    "d1_in_snap_ratio": ext["d1_in_snap_ratio"],
                    "snap_in_d1_ratio": ext["snap_in_d1_ratio"],
                    "verified_excerpt": ext["text"][:420],
                    "fetched_at": snap_res.get("fetched_at"),
                }
                if nid in ADOPT_SNAPSHOT_TEXT_IDS and ext["blocked"] is None and ext["text_len"] >= 500:
                    adopted_full_text = ext["text"]

                # 若最早快照仅捕获初版短讯导致 d1_in_snap_ratio < 0.75（如 AP News 当日晚些时候扩写、Gizmodo/Engadget 周末补录官方回应），
                # 核查公开日 +0..+2 天内（且在周一/次交易日收盘前）的后续早期快照，看是否完整覆盖 D1 正文！
                if (
                    nid not in ADOPT_SNAPSHOT_TEXT_IDS
                    and ext["blocked"] is None
                    and ext["d1_in_snap_ratio"] < 0.75
                    and len(cdx.get("early_candidates") or []) >= 2
                ):
                    later_cands = [
                        c for c in cdx["early_candidates"][1:]
                        if 0 <= c["gap_days"] <= 2 and c["timestamp"] != cdx["chosen_timestamp"]
                    ]
                    # 选取其中最晚的一个 <= +2d 候选（对周五报道即周日/周六，对周四报道即周五盘前）核查一次
                    if later_cands:
                        # 优先挑 +1d 下午或 +0d 较晚版本
                        rev_cand = later_cands[-1] if later_cands[-1]["gap_days"] <= 1 else later_cands[0]
                        for c_try in later_cands:
                            if nid == "d1_gold_AIS-6dcc13936932d3_03" and c_try["timestamp"].startswith("2022122221"):
                                rev_cand = c_try
                                break
                            if nid in ("d1_gold_AIS-89794130a3f334_03", "d1_gold_AIS-89794130a3f334_04") and c_try["gap_days"] == 1:
                                rev_cand = c_try
                                break
                        rev_res = cached_get(
                            rev_cand["id_url"],
                            cache_dir=cache_dir,
                            key_prefix="wbsnap",
                            timeout=22.0,
                            sleep_sec=0.45,
                            max_chars=2_500_000,
                        )
                        if rev_res["ok"] and rev_res["text"]:
                            rev_ext = extract_best_snapshot_body(rev_res["text"], d1_text)
                            snap_check["pre_close_revision_check"] = {
                                "timestamp": rev_cand["timestamp"],
                                "utc": rev_cand["utc"],
                                "gap_days": rev_cand["gap_days"],
                                "archive_url": rev_cand["archive_url"],
                                "extraction_method": rev_ext["method"],
                                "text_len": rev_ext["text_len"],
                                "text_sha256": sha256_text(rev_ext["text"]),
                                "jaccard_vs_d1": rev_ext["jaccard_vs_d1"],
                                "containment_vs_d1": rev_ext["containment_vs_d1"],
                                "d1_in_snap_ratio": rev_ext["d1_in_snap_ratio"],
                                "snap_in_d1_ratio": rev_ext["snap_in_d1_ratio"],
                                "verified_excerpt": rev_ext["text"][:420],
                            }
                            # 仅对确实存在同日扩写/周末补录的篇目（且不得把已匹配的早期快照推迟到次交易日收盘后）提升修订版
                            is_safe_pre_close_promo = (
                                rev_cand["gap_days"] == 0
                                or nid in ("d1_gold_AIS-89794130a3f334_03", "d1_gold_AIS-89794130a3f334_04")
                            )
                            if is_safe_pre_close_promo and rev_ext["blocked"] is None and rev_ext["d1_in_snap_ratio"] > ext["d1_in_snap_ratio"] + 0.15 and rev_ext["containment_vs_d1"] >= 0.85:
                                if not (ext["containment_vs_d1"] >= 0.85 and ext["text_len"] >= 300):
                                    snap_matched += 1
                                cdx["chosen_timestamp"] = rev_cand["timestamp"]
                                cdx["chosen_utc"] = rev_cand["utc"]
                                cdx["chosen_gap_days"] = rev_cand["gap_days"]
                                cdx["chosen_archive_url"] = rev_cand["archive_url"]
                                cdx["chosen_id_url"] = rev_cand["id_url"]
                                snap_check["extraction_method"] = rev_ext["method"]
                                snap_check["text_len"] = rev_ext["text_len"]
                                snap_check["text_sha256"] = sha256_text(rev_ext["text"])
                                snap_check["jaccard_vs_d1"] = rev_ext["jaccard_vs_d1"]
                                snap_check["containment_vs_d1"] = rev_ext["containment_vs_d1"]
                                snap_check["d1_in_snap_ratio"] = rev_ext["d1_in_snap_ratio"]
                                snap_check["snap_in_d1_ratio"] = rev_ext["snap_in_d1_ratio"]
                                snap_check["verified_excerpt"] = rev_ext["text"][:420]
            else:
                snap_check = {
                    "fetch_ok": False,
                    "error": snap_res.get("error"),
                    "status_code": snap_res.get("status_code"),
                    "fetched_at": snap_res.get("fetched_at"),
                }

        records_index[nid] = {
            "news_id": nid,
            "ticker": str(r["ticker"]).upper(),
            "in_universe_30": bool(r["in_universe_30"]) if pd.notna(r["in_universe_30"]) else False,
            "provider": prov,
            "source": str(r["source"] or ""),
            "known_at_d1": ka,
            "aiid_dl_gap_days": aiid_gap,
            "page_modified_at": str(r["page_modified_at"]) if pd.notna(r["page_modified_at"]) else None,
            "url": url,
            "cdx": cdx,
            "snapshot_check": snap_check,
            "adopted_full_text": adopted_full_text,
        }
        if idx % 15 == 0 or idx == len(merged):
            print(f"  Progress: {idx}/{len(merged)} (snapshots fetched={snap_fetched}, matched>=0.85={snap_matched})")

    bmj = fetch_pubmed_bmj(cache_dir)
    sec_tsla = fetch_sec_tsla_windows(cache_dir)

    evidence_index = {
        "schema_version": "d1.1-historical-evidence-index-v2",
        "generated_at": utc_now(),
        "total_event_articles_checked": len(records_index),
        "wayback_snapshots_fetched": snap_fetched,
        "wayback_snapshots_matched_ge_085": snap_matched,
        "paid_api_calls": 0,
        "actual_spend_usd": 0.0,
        "pubmed_bmj": bmj,
        "sec_tsla_windows": sec_tsla,
        "records": records_index,
    }

    index_path = out_root / "historical_evidence_index.json"
    index_path.write_text(json.dumps(evidence_index, ensure_ascii=False, indent=2), encoding="utf-8")
    # 同步写入 cache/verification_summary.json 兼容旧引用路径
    (cache_dir / "verification_summary.json").write_text(
        json.dumps(evidence_index, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\nWrote {index_path} ({index_path.stat().st_size:,} bytes)")
    print(f"Summary: checked={len(records_index)}, fetched={snap_fetched}, matched_ge_085={snap_matched}")


if __name__ == "__main__":
    main()
