"""P7B.6D 故障恢复 — 增量持久化 + 断点恢复 + 故障注入。

验证点：
- 崩溃（模拟 N2 调用抛异常）后，journal 已持久化 N0 槽、N1 call_begin/call_end、N1 槽；
  崩溃点之后的 self_review call_begin 无对应 call_end（响应状态未知，单独记录）。
- ``replay_journal`` 正确识别 completed（input_end）与 orphan_begins（无 call_end 的 call_begin）。
- ``CallRecord.from_record(to_record())`` 类型化往返保持关键字段（含 contract/internal/audit/usage）。
"""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
from pathlib import Path

import pytest

from src.news_agents_v2.adapter import codex_input_from_payload

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "experiments"))
_formal = importlib.import_module("run_p7b5b_formal")

CODEX_FIELDS = (
    "article_subjects",
    "article_event_type",
    "article_risk_category",
    "target_relation",
    "target_impact_direction",
)


def _abstain_field():
    return {
        "value": None, "abstain": True, "abstain_reason": "cannot judge",
        "evidence": [], "claim_status": None, "reasoning_type": None,
        "uncertainty": None, "needs_human_review": None, "reason": "cannot judge",
    }


def _abstain_contract(sample_id, ticker):
    return {
        "sample_id": sample_id,
        "target_ticker": ticker,
        "fields": {f: _abstain_field() for f in CODEX_FIELDS},
    }


def _resp(content_obj):
    return {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
        "model": "deepseek-flash",
    }


def _payload():
    return {
        "sample_id": "v2-" + "b" * 16,
        "target_ticker": "AMZN",
        "title": "Amazon inching up on AWS profits",
        "summary": "AWS has become a $100 billion annual business.",
        "content": "",
        "source": "SiliconANGLE",
        "provider": "alpha_vantage",
        "published_at": "2024-04-30T14:26:53+00:00",
        "available_at": None,
        "quarter": None,
        "speaker": None,
        "speaker_title": None,
        "source_issuer": None,
    }


class _CrashClient:
    """第 2 次 complete（N2 self_review）抛非 DeepSeekUnavailable 异常，模拟崩溃。"""

    model = "deepseek-flash"
    temperature = 0.0

    def __init__(self):
        self.n_calls = 0

    def complete(self, messages):
        self.n_calls += 1
        if self.n_calls == 2:
            raise RuntimeError("simulated mid-input crash")
        return _resp(_abstain_contract("v2-" + "b" * 16, "AMZN")), 5, \
            ({"attempt": 0, "ok": True, "latency_ms": 5, "error": ""},)


def test_journal_persists_partial_state_on_mid_input_crash():
    client = _CrashClient()
    analyst = _formal.DeepSeekAnalyst(client)
    reviewer = _formal.DeepSeekReviewer(client)
    auditor = _formal.DeepSeekAuditor(client)
    budget = _formal.FormalBudgetGuard()
    inp = codex_input_from_payload(_payload())
    spec = {"record_id": "v2-" + "b" * 16, "sample_id": "v2-" + "b" * 16, "input_type": "natural"}

    with tempfile.TemporaryDirectory() as d:
        journal = _formal.FormalJournal(Path(d) / "journal.jsonl")
        with pytest.raises(RuntimeError):
            _formal.run_input(spec, inp, analyst, reviewer, auditor, budget, journal)
        journal.abort("simulated crash")
        journal.flush()
        journal.close()

        replay = _formal.replay_journal(Path(d) / "journal.jsonl")

        # 崩溃点：N1 first_pass 已付费响应已持久化；self_review call_begin 无 call_end → orphan。
        assert replay["n_call_ends"] == 1
        assert replay["completed"] == {}  # 无 input_end → 该输入未完成，不视为可恢复完成单元
        assert len(replay["orphan_begins"]) == 1
        orphan = replay["orphan_begins"][0]
        assert orphan["stage"] == "self_review"
        assert orphan["record_id"] == "v2-" + "b" * 16


def test_callrecord_from_record_roundtrip():
    class _QueueClient:
        model = "deepseek-flash"
        temperature = 0.0

        def __init__(self, responses):
            self._responses = list(responses)
            self.n_calls = 0

        def complete(self, messages):
            self.n_calls += 1
            return self._responses.pop(0), 5, \
                ({"attempt": 0, "ok": True, "latency_ms": 5, "error": ""},)

    responses = [
        _resp(_abstain_contract("v2-" + "b" * 16, "AMZN")),
        _resp({"decision": "confirm", "revision_note": ""}),
        _resp({"verdict": "accept", "reason": "no issues found",
               "citation_valid": True, "fact_support_valid": True,
               "prompt_injection_detected": False, "entity_consistent": True}),
    ]
    client = _QueueClient(responses)
    analyst = _formal.DeepSeekAnalyst(client)
    reviewer = _formal.DeepSeekReviewer(client)
    auditor = _formal.DeepSeekAuditor(client)
    budget = _formal.FormalBudgetGuard()
    inp = codex_input_from_payload(_payload())
    spec = {"record_id": "v2-" + "b" * 16, "sample_id": "v2-" + "b" * 16, "input_type": "natural"}

    result = _formal.run_input(spec, inp, analyst, reviewer, auditor, budget)
    assert len(result["calls"]) == 3

    for c in result["calls"]:
        rec = c.to_record()
        rt = _formal.CallRecord.from_record(rec)
        assert rt.stage == c.stage
        assert rt.status == c.status
        assert rt.request_hash == c.request_hash
        assert rt.decision == c.decision
        assert rt.revision_note == c.revision_note
        if c.usage is not None:
            assert rt.usage.input_tokens == c.usage.input_tokens
            assert rt.usage.output_tokens == c.usage.output_tokens
            assert abs(rt.usage.cost_usd - c.usage.cost_usd) < 1e-9
        if c.contract is not None:
            assert rt.contract.sample_id == c.contract.sample_id
            assert set(rt.contract.fields) == set(CODEX_FIELDS)
        if c.internal is not None:
            assert rt.internal.analysis_id == c.internal.analysis_id
        if c.audit is not None:
            assert rt.audit.verdict == c.audit.verdict
            assert rt.audit.reason == c.audit.reason

    # 3 条调用记录均可 round-trip 且 JSON 序列化一致（按关键字段）。
    assert client.n_calls == 3
