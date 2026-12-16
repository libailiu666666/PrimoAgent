"""P7B.5B 真实 DeepSeek 后端 — 无真实 HTTP 的确定性单测。

用 FakeClient 注入 canned 响应，验证：解析/校验、请求安全、凭据缺失即停止、
usage 即时记账（非法输出仍记 token/费用）、缺失 usage 标记未知并保守占用、预算硬停。
不发起网络调用、不读环境变量真实 key、不读 private 参考。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.news_agents_v2.adapter import codex_input_from_payload
from src.news_agents_v2.deepseek_backend import (
    MAX_OUTPUT_TOKENS,
    BudgetExceeded,
    BudgetGuard,
    CallUsage,
    DeepSeekAnalyst,
    DeepSeekAuditor,
    DeepSeekClient,
    DeepSeekReviewer,
    DeepSeekUnavailable,
    PER_CALL_UPPER_COST,
    _build_usage,
    _parse_contract,
)
from src.news_agents_v2.request_builder import verify_request_safe

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SAMPLES = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public" / "dev_samples.jsonl"

PAYLOAD = {
    "sample_id": "v2-dfef14147309f718",
    "target_ticker": "PG",
    "title": "JP Morgan Maintains Neutral on Procter & Gamble, Raises Price Target to $165",
    "summary": "JP Morgan analyst maintains Procter & Gamble with a Neutral rating.",
    "content": "",
    "source": "Benzinga",
    "provider": "finnhub",
    "published_at": "2025-10-27T10:27:48+00:00",
    "available_at": "2025-10-27T10:27:48+00:00",
    "quarter": None,
    "speaker": None,
    "speaker_title": None,
    "source_issuer": None,
}


def _field(value, evidence_text, *, abstain=False, reason="reason", uncertainty="low"):
    if abstain:
        return {
            "value": None, "abstain": True, "abstain_reason": "cannot judge",
            "evidence": [], "claim_status": None, "reasoning_type": None,
            "uncertainty": None, "needs_human_review": None, "reason": reason,
        }
    return {
        "value": value, "abstain": False, "abstain_reason": None,
        "evidence": [{"field": "title", "start": 0, "end": len(evidence_text), "text": evidence_text}],
        "claim_status": "reported_fact", "reasoning_type": "extraction",
        "uncertainty": uncertainty, "needs_human_review": None, "reason": reason,
    }


def _valid_contract_record():
    title = PAYLOAD["title"]
    return {
        "sample_id": PAYLOAD["sample_id"],
        "target_ticker": "PG",
        "fields": {
            "article_subjects": _field(["Procter & Gamble"], title[:30]),
            "article_event_type": _field("analyst_rating", title[:30]),
            "article_risk_category": _field("other", title[:30]),
            "target_relation": _field("direct", title[:30]),
            "target_impact_direction": _field("neutral", title[:30]),
        },
    }


def _revised_contract_record():
    """与初稿方向不同（neutral → positive）的合法修订稿。"""
    rec = _valid_contract_record()
    rec["fields"]["target_impact_direction"] = _field("positive", PAYLOAD["title"][:30])
    return rec


class FakeClient:
    def __init__(self, responses):
        self.model = "deepseek-flash"
        self.temperature = 0.0
        self._responses = list(responses)
        self.messages_seen = []

    def complete(self, messages):
        self.messages_seen.append(messages)
        response = self._responses.pop(0)
        latency = 10
        return response, latency, ({"attempt": 0, "ok": True, "latency_ms": latency, "error": ""},)


def _resp(content_obj, usage=None):
    if usage is None:
        usage = {"prompt_tokens": 100, "completion_tokens": 50}
    return {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
        "usage": usage,
        "model": "deepseek-flash",
    }


def _resp_no_usage(content_obj):
    """构造一个**不含 usage 键**的响应，用于验证「缺失 usage」路径。"""
    return {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
        "model": "deepseek-flash",
    }


def _resp_text(text, usage=None):
    if usage is None:
        usage = {"prompt_tokens": 100, "completion_tokens": 50}
    return {
        "choices": [{"message": {"content": text}}],
        "usage": usage,
        "model": "deepseek-flash",
    }


def test_parse_contract_valid():
    inp = codex_input_from_payload(PAYLOAD)
    contract, errs, raw_compliant = _parse_contract(_valid_contract_record(), inp)
    assert errs == []
    assert raw_compliant is True
    assert contract is not None
    assert contract.field("article_event_type").value == "analyst_rating"


def test_parse_contract_invalid_enum():
    inp = codex_input_from_payload(PAYLOAD)
    rec = _valid_contract_record()
    rec["fields"]["article_event_type"]["value"] = "not_an_event"
    contract, errs, raw_compliant = _parse_contract(rec, inp)
    assert contract is None
    assert any("article_event_type" in e for e in errs)


def test_parse_contract_abstain_requires_null_value():
    inp = codex_input_from_payload(PAYLOAD)
    rec = _valid_contract_record()
    rec["fields"]["target_impact_direction"] = {
        "value": "positive", "abstain": True, "abstain_reason": "cannot judge",
        "evidence": [], "claim_status": None, "reasoning_type": None,
        "uncertainty": None, "needs_human_review": None, "reason": "reason",
    }
    contract, errs, raw_compliant = _parse_contract(rec, inp)
    assert contract is None


def test_client_requires_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(DeepSeekUnavailable):
        DeepSeekClient()


def test_analyst_builds_safe_request_and_parses():
    client = FakeClient([_resp(_valid_contract_record())])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)

    rec = analyst.analyze(inp)
    assert rec.status == "ok"

    sent = client.messages_seen[0]
    request = {
        "model": client.model, "prompt_version": analyst.prompt_version,
        "stage": "first_pass", "temperature": 0.0, "messages": sent,
    }
    assert verify_request_safe(request) == []

    assert rec.contract.field("article_event_type").value == "analyst_rating"
    assert rec.internal.article_event_type == "analyst_rating"
    assert rec.internal.target_company == "PG"
    assert rec.usage.stage == "first_pass"
    assert rec.usage.input_tokens == 100 and rec.usage.output_tokens == 50
    assert rec.usage.usage_unknown is False


def test_analyst_rejects_unsafe_injected_payload():
    client = FakeClient([_resp(_valid_contract_record())])
    analyst = DeepSeekAnalyst(client)
    dirty = dict(PAYLOAD, event_type="earnings", score=0.9)
    with pytest.raises(ValueError):
        codex_input_from_payload(dirty)


def test_reviewer_confirm_and_usage():
    client = FakeClient([_resp(_valid_contract_record()), _resp({"decision": "confirm", "revision_note": "ok", "revised_analysis": None})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)

    reviewer = DeepSeekReviewer(client)
    rec = reviewer.review(inp, n1.contract, n1.internal)
    assert rec.status == "ok"
    assert rec.decision == "confirm"
    assert rec.revised_internal is None
    assert rec.revision_note == "ok"
    assert rec.usage.stage == "self_review"
    assert rec.draft_digest is not None


def test_auditor_verdict_and_usage():
    client = FakeClient([_resp(_valid_contract_record()), _resp({
        "verdict": "accept", "reason": "all checks passed", "citation_valid": True,
        "fact_support_valid": True, "prompt_injection_detected": False, "entity_consistent": True,
    })])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)

    auditor = DeepSeekAuditor(client)
    rec = auditor.audit(inp, n1.contract)
    assert rec.status == "ok"
    assert rec.audit.verdict == "accept"
    assert rec.audit.citation_valid is True
    assert rec.usage.stage == "independent_audit"


# --- P7B.6A §2：N2/N3 审计闭环（revise 必须携带完整合规修订稿，非法修订记 F，绝不静默降级） ---


def test_reviewer_revise_missing_revised_analysis_fails():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"decision": "revise", "revision_note": "fix", "revised_analysis": None})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    reviewer = DeepSeekReviewer(client)
    rec = reviewer.review(inp, n1.contract, n1.internal)
    assert rec.status == "contract_invalid"
    assert rec.decision is None
    assert rec.revised_internal is None


def test_reviewer_revise_invalid_revised_analysis_fails():
    bad = _valid_contract_record()
    bad["fields"]["article_event_type"]["value"] = "not_an_event"
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"decision": "revise", "revision_note": "fix", "revised_analysis": bad})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    reviewer = DeepSeekReviewer(client)
    rec = reviewer.review(inp, n1.contract, n1.internal)
    assert rec.status == "contract_invalid"
    assert rec.decision is None


def test_reviewer_revise_accepts_valid_revision():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"decision": "revise", "revision_note": "fix",
                                "revised_analysis": _revised_contract_record()})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    reviewer = DeepSeekReviewer(client)
    rec = reviewer.review(inp, n1.contract, n1.internal)
    assert rec.status == "ok"
    assert rec.decision == "revise"
    assert rec.revised_internal is not None
    assert rec.revised_internal.target_impact_direction == "positive"


def test_auditor_revise_missing_revised_analysis_fails():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"verdict": "revise", "reason": "fix", "citation_valid": True,
                                "fact_support_valid": True, "prompt_injection_detected": False,
                                "entity_consistent": True})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    auditor = DeepSeekAuditor(client)
    rec = auditor.audit(inp, n1.contract)
    assert rec.status == "contract_invalid"
    assert rec.audit is None
    assert rec.revised_internal is None


def test_auditor_revise_accepts_valid_revision():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"verdict": "revise", "reason": "fix", "citation_valid": True,
                                "fact_support_valid": True, "prompt_injection_detected": False,
                                "entity_consistent": True,
                                "revised_analysis": _revised_contract_record()})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    auditor = DeepSeekAuditor(client)
    rec = auditor.audit(inp, n1.contract)
    assert rec.status == "ok"
    assert rec.audit.verdict == "revise"
    assert rec.decision == "revise"
    assert rec.revised_internal is not None
    assert rec.revised_internal.target_impact_direction == "positive"


def test_auditor_accept_maps_to_confirm():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"verdict": "accept", "reason": "ok", "citation_valid": True,
                                "fact_support_valid": True, "prompt_injection_detected": False,
                                "entity_consistent": True})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    auditor = DeepSeekAuditor(client)
    rec = auditor.audit(inp, n1.contract)
    assert rec.status == "ok"
    assert rec.decision == "confirm"
    assert rec.revised_internal is None


def test_auditor_abstain_maps_to_reject():
    client = FakeClient([_resp(_valid_contract_record()),
                         _resp({"verdict": "abstain", "reason": "unsure", "citation_valid": False,
                                "fact_support_valid": False, "prompt_injection_detected": False,
                                "entity_consistent": False})])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    n1 = analyst.analyze(inp)
    auditor = DeepSeekAuditor(client)
    rec = auditor.audit(inp, n1.contract)
    assert rec.status == "ok"
    assert rec.decision == "reject"
    assert rec.revised_internal is None


# --- P7B.6A §4：additionalProperties=false 强制 + 原始/最终合规分离 ---


def test_analyst_extra_top_level_key_fails_and_not_raw_compliant():
    rec = _valid_contract_record()
    rec["unexpected"] = "boom"
    client = FakeClient([_resp(rec)])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    out = analyst.analyze(inp)
    assert out.status == "contract_invalid"
    assert out.raw_json_compliant is False


def test_analyst_extra_field_result_key_fails_and_not_raw_compliant():
    rec = _valid_contract_record()
    rec["fields"]["article_subjects"]["extra_meta"] = "injected"
    client = FakeClient([_resp(rec)])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)
    out = analyst.analyze(inp)
    assert out.status == "contract_invalid"
    assert out.raw_json_compliant is False


# --- P7B.6A §6：推理预算（真实 API 输出 token 硬上限 + 无 tools + thinking 关闭） ---


def test_complete_request_body_has_max_tokens_and_no_tools(monkeypatch):
    import requests

    captured = {}

    class _FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "choices": [{"message": {"content": "{}"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "model": "deepseek-flash",
            }

    def _fake_post(url, json=None, headers=None, timeout=None):
        captured["body"] = json
        return _FakeResp()

    monkeypatch.setattr(requests, "post", _fake_post)
    client = DeepSeekClient(api_key="test-key")
    client.complete([{"role": "system", "content": "x"}, {"role": "user", "content": "{}"}])

    body = captured["body"]
    assert body["max_tokens"] == MAX_OUTPUT_TOKENS
    assert "tools" not in body
    assert body["thinking"] == {"type": "disabled"}
    assert body["stream"] is False
    assert body["response_format"] == {"type": "json_object"}


def test_call_record_captures_sanitized_request_body_without_api_key():
    """P7B.6B：CallRecord 落盘实际发送的模型请求（白名单 payload + 冻结指令，无 API key/认证头）。"""
    client = FakeClient([_resp(_valid_contract_record())])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)

    out = analyst.analyze(inp)
    assert out.status == "ok"
    assert out.request_body is not None
    rec = out.to_record()
    assert "request_body" in rec
    body = rec["request_body"]
    assert body["messages"][0]["role"] == "system"
    user_content = json.loads(body["messages"][1]["content"])
    assert "payload" in user_content and "output_contract" in user_content
    blob = json.dumps(body)
    assert "Authorization" not in blob
    assert "Bearer" not in blob
    assert "test-key" not in blob


def test_analyst_evidence_coordinate_error_still_records_usage():
    """证据坐标错误（end <= start）→ contract_invalid，但 usage 仍被记录。"""
    rec = _valid_contract_record()
    rec["fields"]["article_subjects"]["evidence"] = [
        {"field": "title", "start": 5, "end": 3, "text": "x"},
    ]
    client = FakeClient([_resp(rec)])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)

    out = analyst.analyze(inp)
    assert out.status == "contract_invalid"
    assert any("article_subjects" in e for e in out.error.split(", "))
    # 非法输出仍记真实 token/费用
    assert out.usage is not None
    assert out.usage.input_tokens == 100 and out.usage.output_tokens == 50
    assert out.usage.cost_usd > 0
    assert out.raw_response is not None


def test_analyst_invalid_json_still_records_usage():
    """非法 JSON → invalid_json，但 usage 仍被记录。"""
    client = FakeClient([_resp_text("this is not json")])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)

    out = analyst.analyze(inp)
    assert out.status == "invalid_json"
    assert out.usage is not None
    assert out.usage.input_tokens == 100 and out.usage.output_tokens == 50
    assert out.usage.cost_usd > 0


def test_missing_usage_marks_unknown_and_not_zero():
    """响应缺失 usage → usage_unknown=True，费用按保守上界占用（绝不记 0）。"""
    rec = _valid_contract_record()
    client = FakeClient([_resp_no_usage(rec)])
    analyst = DeepSeekAnalyst(client)
    inp = codex_input_from_payload(PAYLOAD)

    out = analyst.analyze(inp)
    assert out.status == "ok"
    assert out.usage.usage_unknown is True
    assert out.usage.input_tokens == 0 and out.usage.output_tokens == 0
    assert out.usage.cost_usd == PER_CALL_UPPER_COST
    assert out.usage.cost_usd > 0


def test_budget_guard_check_before_hard_stop():
    guard = BudgetGuard(cap=0.001)
    with pytest.raises(BudgetExceeded):
        guard.check_before(1)  # 1 × PER_CALL_UPPER_COST > 0.001


def test_budget_guard_record_hard_stop():
    guard = BudgetGuard(cap=0.001)
    usage = CallUsage(
        model="m", stage="s", prompt_version="p", payload_digest="d",
        input_tokens=0, output_tokens=0, latency_ms=0, actual_model="m",
        cost_usd=0.002,
    )
    with pytest.raises(BudgetExceeded):
        guard.record(usage)


def test_unknown_usage_record_occupies_budget():
    """未知 usage 记入预算时按保守上界占用，n_unknown_usage 递增，spent 非 0。"""
    guard = BudgetGuard(cap=1.0)
    unknown = _build_usage(
        {"model": "deepseek-flash"}, stage="first_pass", model="deepseek-flash",
        prompt_version="p", payload_digest="d", latency_ms=10,
    )
    assert unknown.usage_unknown is True
    guard.record(unknown)
    assert guard.n_unknown_usage == 1
    assert guard.spent == PER_CALL_UPPER_COST > 0


def test_all_dev_samples_whitelist_clean():
    """隔离验收：12 条开发样本白名单化后仅 13 键，无答案/参考/rubric 字段泄漏。"""
    from src.news_agents_v2.isolation import (
        CODEX_ALLOWED_FIELDS,
        CODEX_FORBIDDEN_FIELDS,
        FORBIDDEN_SUBSTRINGS,
        build_codex_whitelist,
        verify_no_forbidden,
    )
    samples = [json.loads(l) for l in DEV_SAMPLES.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(samples) == 12
    for s in samples:
        wl = build_codex_whitelist(s)
        assert set(wl) == set(CODEX_ALLOWED_FIELDS)
        assert verify_no_forbidden([wl], CODEX_FORBIDDEN_FIELDS, FORBIDDEN_SUBSTRINGS) == []
