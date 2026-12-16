"""P7B.6B §3 — 开发集离线端到端验收。

用 FakeClient 注入 canned 响应，跑通 ``run_p7b5b_formal.run_input`` 的完整四臂编排
（N0 规则基线 / N1 first_pass / N2 self_review / N3 independent_audit），不发起任何
网络调用、不读 private 参考、不触碰正式测试集（只读 public/dev_samples.jsonl）。

验收点：
- 每样本产出 4 个结果槽，N0 与 N1/N2/N3 均携带五字段 Codex 契约（N0 契约可比性）。
- N1/N2/N3 三臂状态 ok；N2 confirm / N3 accept 正确落地，最终分析一致。
- CallRecord 落盘 sanitized request_body（无 API key）。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

from src.news_agents_v2.adapter import codex_input_from_payload

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SAMPLES = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public" / "dev_samples.jsonl"

# 正式编排脚本（scripts/experiments/run_p7b5b_formal.py）——离线复用同一 run_input 代码路径。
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


def _abstain_contract(sample_id: str, ticker: str) -> dict:
    """对任意样本都合法的全弃权五字段契约（逐字/枚举/JSON 校验均通过）。"""
    return {
        "sample_id": sample_id,
        "target_ticker": ticker,
        "fields": {f: _abstain_field() for f in CODEX_FIELDS},
    }


def _resp(content_obj: dict) -> dict:
    return {
        "choices": [{"message": {"content": json.dumps(content_obj)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
        "model": "deepseek-flash",
    }


class _QueueClient:
    """按序弹出 canned 响应的离线客户端（模拟 DeepSeekClient.complete）。"""

    def __init__(self, responses):
        self.model = "deepseek-flash"
        self.temperature = 0.0
        self._responses = list(responses)
        self.n_calls = 0

    def complete(self, messages):
        self.n_calls += 1
        response = self._responses.pop(0)
        return response, 5, ({"attempt": 0, "ok": True, "latency_ms": 5, "error": ""},)


def _load_dev_samples():
    rows = [json.loads(line) for line in DEV_SAMPLES.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 12, f"expected 12 dev samples, got {len(rows)}"
    return rows


def test_dev_set_offline_e2e_four_arm_pipeline():
    rows = _load_dev_samples()

    # 每个样本 3 个调用（N1 first_pass / N2 self_review / N3 independent_audit）。
    responses = []
    for row in rows:
        responses.append(_resp(_abstain_contract(row["sample_id"], row["target_ticker"])))
        responses.append(_resp({"decision": "confirm", "revision_note": ""}))
        responses.append(_resp({"verdict": "accept", "reason": "no issues found"}))

    client = _QueueClient(responses)
    analyst = _formal.DeepSeekAnalyst(client)
    reviewer = _formal.DeepSeekReviewer(client)
    auditor = _formal.DeepSeekAuditor(client)
    budget = _formal.FormalBudgetGuard()

    for row in rows:
        inp = codex_input_from_payload(row)
        spec = {"record_id": row["sample_id"], "sample_id": row["sample_id"], "input_type": "natural"}
        result = _formal.run_input(spec, inp, analyst, reviewer, auditor, budget)

        slots = {s["arm"]: s for s in result["slots"]}
        assert set(slots) == {"N0", "N1", "N2", "N3"}, slots.keys()

        # N0 与 N1/N2/N3 均带五字段契约（P7B.6B 补齐的可比性）。
        n0 = slots["N0"]
        assert n0["status"] == "ok"
        assert set(n0["contract"]["fields"]) == set(CODEX_FIELDS)
        assert n0["contract"]["sample_id"] == row["sample_id"]
        assert n0["contract"]["target_ticker"] == row["target_ticker"].upper()
        assert "analysis" in n0

        for arm in ("N1", "N2", "N3"):
            s = slots[arm]
            assert s["status"] == "ok", (arm, s.get("error"))
            assert "analysis" in s
        # N1 契约来自 first_pass（全弃权）。
        assert slots["N1"]["contract"]["sample_id"] == row["sample_id"]
        # N2 confirm / N3 accept 落地。
        assert slots["N2"]["decision"] == "confirm"
        assert slots["N3"]["decision"] == "confirm"  # accept → confirm 映射
        assert slots["N3"]["audit"]["verdict"] == "accept"

    # 12 样本 × 3 调用 = 36 次离线调用，零网络。
    assert client.n_calls == 36
    # 每个调用都落盘 sanitized request_body（无 API key）。
    for c in result["calls"]:
        rec = c.to_record()
        assert "request_body" in rec
        assert "Authorization" not in json.dumps(rec["request_body"])
