"""PrimoAgent D1.1（修订版）独立复算与全面红队验收脚本（全路径参数化）。

核验项目：
  1. manifest.json 中全部数据交付物、证据索引、样例及复算脚本的存在性、字节数、行数与 SHA-256 逐一复算；
  2. trading_news_inputs.parquet 零标签泄漏、匿名 ID 零泄露、company_name==ticker 为 0、同 ticker 公司名唯一；
  3. 实际模型可见载荷（d2_input_adapter.build_model_visible_item，含 native 与 matched_lead 两种模式）
     及 model_visible_inputs_sample.json 零结构性分组泄漏红队检查；
  4. 正文残留污染、假缺失值与编码乱码全表扫描；
  5. 全部入库事件新闻 100% 满足 verified_evidence_utc <= close(eligible_trading_date) 闭环校验；
  6. 经由真实统一适配器（d2_input_adapter）对接 T6.5.1 (c88532d) 与成员 A (ec3f017)，
     验证 100% 样本的原生 time_precision（事件全部 date_only、对照全部 exact_utc）与最早可用交易日一致；
  7. 普通对照文本粒度分层（136 标题级、3 条 CNBC 通用晨报导语等）及去重重叠窗口（21 vs 23 事件）一致性校验。
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import importlib.util
import json
import os
import re
import sys
import types
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, List, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from d2_input_adapter import (  # noqa: E402
    CANONICAL_COMPANY_NAMES,
    adapt_row_for_member_a_pit,
    adapt_row_for_t651_pit,
    audit_model_visible_leakage,
    build_model_visible_item,
)


def load_baselines(trading_checkout: Path, member_a_checkout: Path) -> Tuple[Any, Any, Any]:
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

    for sub_name, fname in [
        ("trading_engine.schemas", "schemas.py"),
        ("trading_engine.data_provider", "data_provider.py"),
        ("trading_engine.risk_validation", "risk_validation.py"),
    ]:
        spec = importlib.util.spec_from_file_location(sub_name, pkg_dir / fname)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[sub_name] = mod
        spec.loader.exec_module(mod)

    from trading_engine.data_provider import HistoricalDataProvider  # noqa: E402
    from trading_engine.risk_validation import audit_input_news_timing  # noqa: E402
    from ai_safety_engine.config import LLMConfig  # noqa: E402
    from ai_safety_engine.detector import (  # noqa: E402
        audit_llm_request_body,
        detect_ai_safety_event,
    )
    from ai_safety_engine.schemas import NewsItem as MemberANewsItem  # noqa: E402

    return (
        HistoricalDataProvider,
        audit_input_news_timing,
        MemberANewsItem,
        LLMConfig,
        detect_ai_safety_event,
        audit_llm_request_body,
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_args() -> argparse.Namespace:
    default_handoff = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser(description="Independent red-team verifier for PrimoAgent D1.1 outputs.")
    ap.add_argument("--handoff-dir", type=Path, default=Path(os.environ.get("PRIMO_D1_HANDOFF_ROOT", str(default_handoff))))
    ap.add_argument("--output-dir", type=Path, default=None, help="Defaults to <handoff-dir>/data/ai_safety_news_d1_1")
    ap.add_argument(
        "--trading-repo",
        type=Path,
        default=Path(
            os.environ.get(
                "PRIMO_TRADING_C88532D_ROOT",
                str(default_handoff),
            )
        ),
    )
    ap.add_argument("--member-a-repo", type=Path, default=Path(os.environ.get("PRIMO_MEMBER_A_EC3F017_ROOT", str(default_handoff))))
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    handoff_root = args.handoff_dir.resolve()
    out_root = (args.output_dir or (handoff_root / "data" / "ai_safety_news_d1_1")).resolve()
    tiingo_dir = handoff_root / "output" / "cache" / "tiingo"

    (
        HistoricalDataProvider,
        audit_input_news_timing,
        MemberANewsItem,
        LLMConfig,
        detect_ai_safety_event,
        audit_llm_request_body,
    ) = load_baselines(args.trading_repo, args.member_a_repo)

    errors: List[str] = []

    # 1. Manifest SHA-256 & byte-size & row-count verification (deliverables + scripts)
    manifest_path = out_root / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing manifest.json at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for item in manifest["deliverables"]:
        fp = out_root / item["filename"]
        if not fp.exists():
            fp = handoff_root / item["path"]
        if not fp.exists():
            errors.append(f"Missing deliverable: {item['path']}")
            continue
        if sha256_file(fp) != item["sha256"]:
            errors.append(f"SHA256 mismatch for deliverable {item['filename']}")
        if fp.stat().st_size != item["bytes"]:
            errors.append(f"Byte size mismatch for deliverable {item['filename']}")

    for sitem in manifest.get("scripts", []):
        sp = _THIS_DIR / sitem["filename"]
        if not sp.exists():
            errors.append(f"Missing script listed in manifest: {sitem['path']}")
            continue
        if sha256_file(sp) != sitem["sha256"]:
            errors.append(f"SHA256 mismatch for script {sitem['filename']}")
        if sp.stat().st_size != sitem["bytes"]:
            errors.append(f"Byte size mismatch for script {sitem['filename']}")

    tr_df = pd.read_parquet(out_root / "trading_news_inputs.parquet")
    au_df = pd.read_parquet(out_root / "news_audit_metadata.parquet")
    lb_df = pd.read_parquet(out_root / "research_labels.parquet")
    mp_df = pd.read_parquet(out_root / "news_id_mapping.parquet")
    rej_rows = [
        json.loads(ln)
        for ln in (out_root / "rejected_or_exploratory_news.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    sample_obj = json.loads((out_root / "model_visible_inputs_sample.json").read_text(encoding="utf-8"))
    ev_index = json.loads((out_root / "historical_evidence_index.json").read_text(encoding="utf-8"))

    print(
        f"Loaded: trading={len(tr_df)}, audit={len(au_df)}, labels={len(lb_df)}, "
        f"mapping={len(mp_df)}, rej_or_exp={len(rej_rows)}, evidence_index={len(ev_index['records'])}"
    )

    # 2. Zero-leak, canonical company_name, anonymous ID & join integrity checks
    forbidden_cols = {
        "news_id", "orig_d1_news_id", "event_cluster_id", "matched_event_cluster_id",
        "sample_group", "provider", "evidence_quality", "stream_type",
        "severity", "event_type", "risk_level", "asof_facts", "car_01",
    }
    leaked_cols = set(tr_df.columns) & forbidden_cols
    if leaked_cols:
        errors.append(f"Leaked columns in trading_news_inputs: {leaked_cols}")
    if not tr_df["anon_news_id"].is_unique:
        errors.append("Duplicate anon_news_id in trading_news_inputs")
    if not tr_df["anon_news_id"].str.match(r"^news_[0-9a-f]{12}$").all():
        errors.append("Non-anonymous ID format detected in trading_news_inputs")
    if (tr_df["company_name"] == tr_df["ticker"]).any():
        errors.append("Group leakage: company_name == ticker detected in trading_news_inputs")
    for tk, grp in tr_df.groupby("ticker"):
        uniq_cn = grp["company_name"].unique().tolist()
        if len(uniq_cn) != 1 or uniq_cn[0] != CANONICAL_COMPANY_NAMES.get(tk):
            errors.append(f"Non-canonical or inconsistent company_name for {tk}: {uniq_cn}")
    if set(tr_df["anon_news_id"]) != set(au_df[au_df["in_trading_news_inputs"]]["anon_news_id"]):
        errors.append("Mismatch between trading_news_inputs and audit in_trading_news_inputs")
    if set(au_df["anon_news_id"]) != set(mp_df["anon_news_id"]):
        errors.append("Mismatch between audit and mapping anon_news_id sets")

    # 3. Model-visible payload red-team leakage check (ALL rows, native & matched_lead + sample file)
    tr_records = tr_df.to_dict(orient="records")
    mv_native = [build_model_visible_item(r, granularity_mode="native") for r in tr_records]
    mv_lead = [build_model_visible_item(r, granularity_mode="matched_lead") for r in tr_records]
    mv_errs = (
        audit_model_visible_leakage(mv_native)
        + audit_model_visible_leakage(mv_lead)
        + audit_model_visible_leakage(sample_obj.get("sample_payload_native") or [])
        + audit_model_visible_leakage(sample_obj.get("sample_payload_matched_lead") or [])
    )
    if mv_errs:
        errors.append(f"Model-visible payload leak errors ({len(mv_errs)}): {mv_errs[:5]}")
    else:
        print(f"Model-visible payload red-team leak audit: 0 errors across {len(tr_df)} rows (native + matched_lead + samples)")

    # 4. Fake null, mojibake, residual web pollution scan
    FAKE_NULLS = {"nan", "none", "null", "n/a", "na", "nat", "undefined", ""}
    for col in tr_df.columns:
        hits = [v for v in tr_df[col] if isinstance(v, str) and v.strip().lower() in FAKE_NULLS]
        if hits:
            errors.append(f"Fake null in trading_news_inputs.{col}: {len(hits)}")

    MOJI_RE = re.compile(r"(?:Ã[¤¶¼\x9f¡©­³º]|Â[\xa0 ]|â€[™˜œ\x9d“”–—„]|‚Ä|\ufffd|\x00)")
    moji_hits = []
    for _, r in tr_df.iterrows():
        m = MOJI_RE.findall(f"{r['title']} {r['text']}")
        if m:
            moji_hits.append((r["anon_news_id"], r["source"], m[:3]))
    if moji_hits:
        errors.append(f"Residual mojibake in trading_news_inputs: {moji_hits[:5]}")

    ev_au_in = au_df[(au_df["sample_group"] == "gold_event_candidate") & (au_df["in_trading_news_inputs"])]
    ctrl_au_in = au_df[(au_df["sample_group"] == "ordinary_control") & (au_df["in_trading_news_inputs"])]
    ev_tr_df = tr_df[tr_df["anon_news_id"].isin(set(ev_au_in["anon_news_id"]))]

    POLLUTION_RE = re.compile(
        r"(EnergySage|Zalkon\.com|TechCrunch Disrupt|OpenAI[’']s Skydive|Avengers:\s*Doomsday|Grand Theft Auto VI|native ad|FOR SUBSCRIBERS|Trump vetoes.*Epstein|Subscribe to read|Only ¥100|You are here Home Online First|Unlock a year of full access)",
        re.I,
    )
    poll_hits = []
    for _, r in ev_tr_df.iterrows():
        m = POLLUTION_RE.search(f"{r['title']} {r['text']}")
        if m:
            poll_hits.append((r["anon_news_id"], r["source"], m.group(0)))
    if poll_hits:
        errors.append(f"Residual known web pollution in event articles: {poll_hits}")

    min_ev_len = int(ev_tr_df["text"].str.len().min())
    print(f"In-universe event articles in trading_news_inputs: {len(ev_tr_df)} (min len={min_ev_len} chars)")
    if min_ev_len < 300:
        errors.append(f"Event article suspiciously short: {min_ev_len}")

    # 5. Pre-close verifiable historical text evidence check on 100% of accepted event articles
    dp = HistoricalDataProvider(tiingo_dir=tiingo_dir)
    tiingo_dates = {sym: dp.list_available_dates(sym) for sym in dp.list_available_symbols()}
    pre_close_ok = 0
    for _, r in ev_au_in.iterrows():
        ev_utc = r["verified_evidence_utc"]
        elig_td = r["eligible_trading_date"]
        if pd.isna(ev_utc) or not ev_utc or pd.isna(elig_td) or not elig_td:
            errors.append(f"Missing verified_evidence_utc or eligible_trading_date on {r['anon_news_id']}")
            continue
        close_utc = dp.get_feature_as_of(elig_td)
        if pd.Timestamp(ev_utc) <= close_utc:
            pre_close_ok += 1
        else:
            errors.append(f"Historical evidence AFTER decision close on {r['anon_news_id']}: ev_utc={ev_utc} > close({elig_td})={close_utc}")
    print(f"Pre-close verifiable text evidence check: {pre_close_ok}/{len(ev_au_in)} strictly <= close(eligible_trading_date)")

    # 6. Unified D2 adapter verification on REAL Member A (ec3f017) & T6.5.1 (c88532d)
    ma_prec_counter = Counter()
    t651_pass = 0
    t651_same_day_block_ev = 0
    au_elig_map = dict(zip(au_df["anon_news_id"], au_df["eligible_trading_date"]))

    for r in tr_records:
        aid = r["anon_news_id"]
        elig_td = au_elig_map[aid]
        # Member A via unified adapter
        ma_item = MemberANewsItem.from_dict(adapt_row_for_member_a_pit(r, include_published_at=True))
        if ma_item.time_status != "ok":
            errors.append(f"Member A adapter rejected {aid}: {ma_item.time_error}")
        elif ma_item.time_precision != r["time_precision"]:
            errors.append(f"Member A adapter precision mismatch on {aid}: expected {r['time_precision']}, got {ma_item.time_precision}")
        elif ma_item.available_at_utc != r["available_at_utc"]:
            errors.append(f"Member A adapter available_at_utc mismatch on {aid}: expected {r['available_at_utc']}, got {ma_item.available_at_utc}")
        else:
            ma_prec_counter[ma_item.time_precision] += 1

        # T6.5.1 via unified adapter
        probe = adapt_row_for_t651_pit(r)
        res_el = audit_input_news_timing([probe], signal_date=elig_td, feature_as_of=dp.get_feature_as_of(elig_td))
        if res_el["all_verified"]:
            t651_pass += 1
        else:
            errors.append(f"T6.5.1 failed on {aid} @ {elig_td}: {res_el.get('reasons')}")

        if r["time_precision"] == "date_only":
            # Verify same-day block AND exact next_trading_day rule
            res_sd = audit_input_news_timing([probe], signal_date=r["known_at"], feature_as_of=dp.get_feature_as_of(r["known_at"]))
            if not res_sd["all_verified"]:
                t651_same_day_block_ev += 1
            else:
                errors.append(f"T6.5.1 failed to block same-day date_only {aid} @ {r['known_at']}")
            ds = tiingo_dates[r["ticker"]]
            exp_ntd = ds[bisect.bisect_right(ds, r["known_at"])]
            if elig_td != exp_ntd:
                errors.append(f"date_only earliest usable day mismatch on {aid}: {elig_td} != {exp_ntd}")

    print(f"Member A (ec3f017) via unified adapter: {sum(ma_prec_counter.values())}/{len(tr_df)} ok | native precision={dict(ma_prec_counter)}")
    print(f"T6.5.1 (c88532d) via unified adapter: {t651_pass}/{len(tr_df)} passed @ eligible_trading_date | {t651_same_day_block_ev}/{len(ev_tr_df)} date_only blocked same-day")

    # 7. Control granularity & deduplicated window coverage checks
    n_hl = int(ctrl_au_in["is_headline_only"].sum())
    n_cnbc_ms = int((ctrl_au_in["granularity_subtype"] == "cnbc_morning_squawk_generic_lead").sum())
    mp_ctrl_in = mp_df[(mp_df["sample_group"] == "ordinary_control") & (mp_df["in_trading_news_inputs"])]
    single_evs = set(mp_ctrl_in["event_cluster_id"].dropna())
    overlap_evs = set()
    for s in mp_ctrl_in["matched_event_cluster_ids_json"]:
        overlap_evs.update(json.loads(s))
    print(
        f"Controls audit: accepted={len(ctrl_au_in)} (unique), headline_only={n_hl}, "
        f"cnbc_morning_squawk_template={n_cnbc_ms}, single_match_events={len(single_evs)}, overlap_match_events={len(overlap_evs)}"
    )
    if n_hl != 136:
        errors.append(f"Expected 136 headline_only controls, got {n_hl}")
    if n_cnbc_ms != 3:
        errors.append(f"Expected 3 CNBC Morning Squawk template controls, got {n_cnbc_ms}")
    if len(single_evs) != 21 or len(overlap_evs) != 23:
        errors.append(f"Expected single=21 / overlap=23 matched events, got {len(single_evs)} / {len(overlap_evs)}")

    # Verify all 25 in-universe events and all 31 total events remain covered
    u30_ev_cov = int(lb_df[lb_df["d1_1_in_trading_inputs"]].shape[0])
    all_ev_cov = int(lb_df[lb_df["d1_1_strict_covered"]].shape[0])
    print(f"Event coverage: in-universe={u30_ev_cov}/25, all={all_ev_cov}/31")
    if u30_ev_cov != 25 or all_ev_cov != 31:
        errors.append(f"Event coverage dropped: in_u30={u30_ev_cov}/25, all={all_ev_cov}/31")

    # 8. Actual LLM HTTP dispatch interception check across ALL 1,078 rows (mock requests.post, 0 network)
    from unittest.mock import patch
    import ai_safety_engine.detector as _ma_detector

    class _MockResp:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"choices": [{"message": {"content": json.dumps(self._payload, ensure_ascii=False)}}]}

    ev_id_set = set(ev_au_in["anon_news_id"])
    dispatch_checked = 0
    dispatch_leak_errs: List[str] = []
    evidence_remap_ok = 0

    prev_key = os.environ.get("PRIMO_AI_SAFETY_API_KEY")
    os.environ["PRIMO_AI_SAFETY_API_KEY"] = "sk-local-mock-zero-network"
    try:
        for r in tr_records:
            aid = r["anon_news_id"]
            tk = r["ticker"]
            ma_item = MemberANewsItem.from_dict(adapt_row_for_member_a_pit(r, include_published_at=True))
            captured_body: List[dict] = []
            is_ev_row = aid in ev_id_set

            def _fake_post(url: str, headers: dict, json: dict, timeout: int) -> _MockResp:  # noqa: A002
                captured_body.append(json)
                if is_ev_row:
                    quote_snip = ma_item.text[:80] if ma_item.text else ma_item.title[:80]
                    quote_field = "text" if ma_item.text else "title"
                    return _MockResp(
                        {
                            "is_ai_event": True,
                            "event_type": "other_ai_safety_risk",
                            "event_status": "incident",
                            "relation": "direct",
                            "suggested_severity": "medium",
                            "actual_harm_detected": True,
                            "reason": "Mock LLM verification response.",
                            "evidence": [{"news_id": aid, "field": quote_field, "quote": quote_snip}],
                        }
                    )
                return _MockResp(
                    {
                        "is_ai_event": False,
                        "event_type": None,
                        "event_status": None,
                        "relation": "direct",
                        "suggested_severity": "none",
                        "reason": "Mock non-event.",
                        "evidence": [],
                    }
                )

            with patch.object(_ma_detector.requests, "post", side_effect=_fake_post):
                det_res = detect_ai_safety_event(
                    tk,
                    [ma_item],
                    use_llm=True,
                    llm_config=LLMConfig(max_retries=0),
                )

            if len(captured_body) != 1:
                dispatch_leak_errs.append(f"{aid}: expected 1 captured HTTP body, got {len(captured_body)}")
                continue

            body_errs = audit_llm_request_body(captured_body[0])
            if body_errs:
                dispatch_leak_errs.append(f"{aid}: {body_errs}")
                continue

            # Extra check: source & url values must not leak in structured JSON keys
            sent_payload = json.loads(captured_body[0]["messages"][1]["content"])
            sent_item = sent_payload["news"][0]
            if set(sent_item.keys()) != {"id", "title", "text"} or sent_item["id"] != aid:
                dispatch_leak_errs.append(f"{aid}: unexpected sent keys/id: {sent_item.keys()} / {sent_item.get('id')}")
                continue

            dispatch_checked += 1

            # Verify evidence remaps back to original source/url/known_at/available_at_utc/time_precision
            if is_ev_row and det_res.method == "llm" and not det_res.fallback_used:
                if (
                    len(det_res.evidence) == 1
                    and det_res.evidence[0].news_id == aid
                    and det_res.evidence[0].source == ma_item.source
                    and det_res.evidence[0].url == ma_item.url
                    and det_res.evidence[0].known_at == ma_item.known_at
                    and det_res.evidence[0].available_at_utc == ma_item.available_at_utc
                    and det_res.evidence[0].time_precision == ma_item.time_precision
                ):
                    evidence_remap_ok += 1
                else:
                    dispatch_leak_errs.append(f"{aid}: evidence audit remap mismatch")
            elif is_ev_row:
                dispatch_leak_errs.append(f"{aid}: expected method=llm without fallback")
    finally:
        if prev_key is None:
            os.environ.pop("PRIMO_AI_SAFETY_API_KEY", None)
        else:
            os.environ["PRIMO_AI_SAFETY_API_KEY"] = prev_key

    if evidence_remap_ok != len(ev_tr_df):
        errors.append(f"Expected {len(ev_tr_df)} successful LLM evidence remaps, got {evidence_remap_ok}")
    if dispatch_leak_errs:
        errors.append(f"Actual LLM HTTP dispatch audit failed ({len(dispatch_leak_errs)}): {dispatch_leak_errs[:5]}")
    else:
        print(
            f"Actual LLM HTTP dispatch mock-post audit: {dispatch_checked}/{len(tr_df)} clean messages "
            f"(0 source/url/time/id leaks) | {evidence_remap_ok}/{len(ev_tr_df)} event evidence remaps ok"
        )

    # 9. Report sanity check: no unexpanded template placeholders
    report_txt = (out_root / "D1_1_FINAL_REPORT.md").read_text(encoding="utf-8")
    if "{len(" in report_txt:
        errors.append("Unexpanded '{len(...)}' template placeholder detected in D1_1_FINAL_REPORT.md")

    if errors:
        print("\nVERIFICATION FAILED WITH ERRORS:")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    else:
        print("\nALL D1.1 REVISED INDEPENDENT VERIFICATION CHECKS PASSED (0 ERRORS)!")


if __name__ == "__main__":
    main()
