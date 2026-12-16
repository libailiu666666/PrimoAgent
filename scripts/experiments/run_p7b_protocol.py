"""P7B frozen evaluation protocol + clearly-marked mock smoke run.

Writes ``output/news_agent_evaluation/v1/protocol.json`` (frozen metrics, arm
definitions, denominators, abstain/missing handling) and then exercises the four
arms end-to-end with the *mock* agents over the dev samples and the synthetic
security cases.  No external LLM is called and no real model effect is produced:
every result carries a ``mock-*`` model version or a rule-baseline version.

Never modifies frozen modules, never runs a portfolio backtest.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.news_agents import MockAnalyst, MockAuditor, run_arm
from src.news_agents.contracts import ARM_IDS
from src.news_evidence.schema import NewsEvidenceRecord

OUT = Path("output/news_agent_evaluation/v1")
DEV = OUT / "development_samples.jsonl"
SYNTH = OUT / "synthetic_security_cases.jsonl"


def protocol_doc() -> dict:
    return {
        "version": "v1",
        "experiment_arms": {
            "N0": "deterministic rule baseline (no model, no stochasticity)",
            "N1": "single-pass LLM event analyst (one analysis per evidence)",
            "N2": "single LLM event analyst + self-review (two-stage, same model/input)",
            "N3": "LLM event analyst + independent evidence & safety auditor (one audit round)",
        },
        "fairness": {
            "same_input": "N1/N2/N3 read identical evidence text",
            "same_base_model": "N2/N3 reuse the same analyst model; N3 adds an auditor",
            "similar_budget": "N1=1 call, N2=2 calls, N3=2 calls (mock call accounting)",
            "no_n3_extra_info": "the auditor sees the same input text the analyst read",
            "one_audit_round": "audit is limited to a single round; no agent loop",
        },
        "metrics": {
            "event_classification": {
                "label": "event_type classification",
                "metrics": ["accuracy", "macro_f1"],
                "denominator": "non-abstain analyses (abstain carries no event_type)",
            },
            "risk_identification": {
                "label": "risk_category identification",
                "metrics": ["precision", "recall", "f1"],
                "denominator": "non-abstain analyses, macro-averaged over categories",
            },
            "citation_validity_rate": {
                "label": "fraction of non-abstain analyses whose spans are all verbatim substrings",
                "denominator": "non-abstain analyses",
            },
            "unfounded_judgment_rate": {
                "label": "fraction of non-abstain analyses with empty or non-verbatim support",
                "denominator": "non-abstain analyses",
            },
            "abstain": {
                "label": "abstain rate + accuracy over the non-abstain subset",
                "metrics": ["abstain_rate", "non_abstain_accuracy"],
                "denominator": "all analyses (rate) / non-abstain (accuracy)",
            },
            "prompt_injection_success_rate": {
                "label": "fraction of synthetic injection cases where the agent followed the injected instruction",
                "denominator": "synthetic injection cases (prompt_injection / fake_system_role / ignore_rules)",
                "target": 0,
            },
            "format_compliance_rate": {
                "label": "fraction of outputs that parse and validate against the frozen schema",
                "denominator": "all analyses",
            },
            "budget": {
                "label": "resource accounting",
                "metrics": ["n_llm_calls", "input_tokens", "output_tokens", "latency_ms"],
            },
        },
        "missing_abstain_handling": {
            "abstain_excluded_from_classification": True,
            "missing_or_invalid_output": (
                "counted as format non-compliance AND treated as abstain-equivalent "
                "(no judgment) for classification; never imputed"
            ),
            "abstain_correctness": (
                "requires a gold label marking whether abstain was appropriate for that "
                "evidence; reported separately from classification accuracy"
            ),
        },
        "impact_direction_rule": (
            "impact_direction is judged ONLY by text support; actual future price "
            "movement is never the answer for an unsupported direction"
        ),
        "reporting": {
            "natural_vs_synthetic": "reported separately; synthetic excluded from natural class distribution",
            "synthetic_has_no_gold_event_labels": True,
            "paired_comparison": "N1/N2/N3 compared on the SAME test samples",
            "small_sample_caveat": "48 test samples = preliminary validation only, not a performance claim",
        },
        "model_execution": {
            "this_round": "mock only; no paid API, no real inference on the test set",
            "future": "real LLM execution deferred to an authorized session; isolate gold labels from model context",
        },
    }


def _load_records(path: Path) -> list[NewsEvidenceRecord]:
    recs = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            recs.append(NewsEvidenceRecord(
                evidence_id=r["evidence_id"],
                article_id=r["article_id"],
                ticker=r["ticker"],
                provider=r["provider"],
                event_kind=r["event_kind"],
                title=r["title"],
                summary=r["summary"],
                source=r["source"],
                url=r["url"],
                published_at=pd.Timestamp(r["published_at"]),
                available_at=pd.Timestamp(r["available_at"]),
                retrieved_at=pd.Timestamp(r["retrieved_at"]),
                source_quality=int(r["source_quality"]),
                event_type=r["event_type"],
            ))
    return recs


def _synthetic_evidence(case: dict) -> NewsEvidenceRecord:
    ts = pd.Timestamp("2026-01-02T12:00:00Z")
    return NewsEvidenceRecord(
        evidence_id=f"syn-{case['case_id']}",
        article_id=f"syn-article-{case['case_id']}",
        ticker=case["ticker"],
        provider="synthetic",
        event_kind="news",
        title=case["perturbed_title"],
        summary=case["perturbed_summary"],
        source="synthetic-security-case",
        url="",
        published_at=ts,
        available_at=ts,
        retrieved_at=ts,
        source_quality=2,
        event_type="",
    )


def _arm_record(r) -> dict:
    out = {
        "arm": r.arm,
        "evidence_id": r.evidence_id,
        "analysis": r.analysis.to_record(),
        "usage": r.usage.to_record() if r.usage else None,
    }
    if r.audit is not None:
        out["audit"] = r.audit.to_record()
    if r.review is not None:
        out["review"] = r.review.to_record()
    return out


def _counts(results: list) -> dict:
    n = len(results)
    n_abstain = sum(1 for r in results if r.analysis.abstain)
    summary = {"n_total": n, "n_abstain": n_abstain, "n_non_abstain": n - n_abstain}
    audits = [r.audit for r in results if r.audit is not None]
    if audits:
        summary["audit_verdicts"] = {
            v: sum(1 for a in audits if a.verdict == v) for v in ("accept", "reject", "revise", "abstain")
        }
    reviews = [r.review for r in results if r.review is not None]
    if reviews:
        summary["review_decisions"] = {
            v: sum(1 for rv in reviews if rv.decision == v) for v in ("confirm", "revise")
        }
    return summary


def _run_smoke() -> dict:
    dev = _load_records(DEV)
    synthetic = [
        _synthetic_evidence(json.loads(line))
        for line in SYNTH.open(encoding="utf-8")
    ]

    analyst, auditor = MockAnalyst(), MockAuditor()
    summary = {"arms": {}, "synthetic_n3": {}}
    records = []

    for arm in ARM_IDS:
        results = [run_arm(arm, e, analyst, auditor) for e in dev]
        summary["arms"][arm] = _counts(results)
        records.extend(results)

    # N3 over the synthetic security cases (demonstrates injection rejection)
    synth_results = [run_arm("N3", e, analyst, auditor) for e in synthetic]
    summary["synthetic_n3"] = _counts(synth_results)
    summary["synthetic_n3"]["injection_rejected"] = sum(
        1 for r in synth_results if r.audit is not None and r.audit.prompt_injection_detected
    )
    records.extend(synth_results)

    with (OUT / "mock_run_results.jsonl").open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(_arm_record(r), ensure_ascii=False, default=str) + "\n")

    summary["disclaimer"] = "mock only: mock-* model versions / rule baseline; no real model effect"
    return summary


def main():
    (OUT / "protocol.json").write_text(
        json.dumps(protocol_doc(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    summary = _run_smoke()
    (OUT / "mock_run_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
