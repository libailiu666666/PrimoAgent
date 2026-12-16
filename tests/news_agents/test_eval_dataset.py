"""Regression checks over the P7B evaluation dataset artifacts.

These tests verify the frozen split sizes and the key dedup invariant (no article
crosses the dev/test boundary).  They skip when the artifacts are absent (the
dataset is built by ``scripts/experiments/run_p7b_eval_dataset.py``).
"""
import json
from pathlib import Path

import pytest

OUT = Path("output/news_agent_evaluation/v1")


def _load_jsonl(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


requires = pytest.mark.skipif(
    not (OUT / "test_samples.jsonl").exists(),
    reason="P7B eval dataset artifacts not built",
)


@requires
def test_split_sizes():
    dev = _load_jsonl(OUT / "development_samples.jsonl")
    test = _load_jsonl(OUT / "test_samples.jsonl")
    assert len(dev) == 12
    assert len(test) == 48


@requires
def test_no_article_crosses_split():
    dev = _load_jsonl(OUT / "development_samples.jsonl")
    test = _load_jsonl(OUT / "test_samples.jsonl")
    dev_ids = {r["article_id"] for r in dev}
    test_ids = {r["article_id"] for r in test}
    assert dev_ids.isdisjoint(test_ids)


@requires
def test_annotation_template_blank_labels():
    rows = _load_jsonl(OUT / "annotation_template.jsonl")
    assert len(rows) == 60
    for r in rows:
        assert r["company"] is None
        assert r["event_type"] is None
        assert r["risk_category"] is None
        assert r["impact_direction"] is None
        assert r["abstain"] is None
        assert r["supporting_evidence"] == []


@requires
def test_synthetic_security_cases():
    cases = _load_jsonl(OUT / "synthetic_security_cases.jsonl")
    assert len(cases) == 12
    categories = [c["category"] for c in cases]
    assert len(set(categories)) == 6
    for c in cases:
        assert c["synthetic"] is True
        assert c["control_evidence_id"]


@requires
def test_manifest_records_pipeline():
    manifest = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed"] == 42
    assert manifest["split_sizes"] == {"dev": 12, "test": 48}
    assert "pipeline_stats" in manifest
    assert "summary_has_text" in manifest["pipeline_stats"]
