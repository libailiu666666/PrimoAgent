"""Build the P7A trusted news-evidence subset + offline mock-analysis artifacts.

Read-only over the frozen ``news_events_primary.parquet``.  Produces independent
version artifacts under ``output/news_evidence/v1/``:

- strict / limited evidence subsets (parquet + manifest + validation)
- schema.json (evidence + analysis contract)
- mock_analysis_sample.json — synthetic, clearly marked ``mock-*``, used only to
  exercise the LLM News Agent contract offline (no external LLM call).

Never modifies frozen modules, never runs a portfolio backtest.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.news_evidence.interface import analyses_to_frame, mock_analysis
from src.news_evidence.schema import (
    ANALYSIS_COLUMNS,
    EVIDENCE_COLUMNS,
    IMPACT_DIRECTIONS,
    RISK_CATEGORIES,
)
from src.news_evidence.subset import build_trusted_subset, write_subset
from src.news_evidence.validate import validate

OUT = Path("output/news_evidence/v1")


def _schema_doc() -> dict:
    return {
        "evidence_columns": EVIDENCE_COLUMNS,
        "analysis_columns": ANALYSIS_COLUMNS,
        "impact_directions": list(IMPACT_DIRECTIONS),
        "risk_categories": list(RISK_CATEGORIES),
        "note": (
            "LLM News Agent contract: article-level evidence in, structured "
            "semantic analysis out. No positions/risk-budget/orders. Mock only "
            "this round — no external LLM called, no real model effect."
        ),
    }


def _mock_sample(evidence: pd.DataFrame, n: int = 24) -> pd.DataFrame:
    if evidence.empty:
        return pd.DataFrame(columns=ANALYSIS_COLUMNS)
    # include a spread of abstain (no-body SEC) + non-abstain (finnhub) cases
    no_body = evidence[~evidence["has_body"]]
    with_body = evidence[evidence["has_body"]]
    picked = pd.concat(
        [no_body.head(max(0, n // 3)), with_body.head(n - max(0, n // 3))]
    )
    records = []
    from src.news_evidence.schema import NewsEvidenceRecord

    for _, r in picked.iterrows():
        rec = NewsEvidenceRecord(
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
            form_type=r["form_type"],
        )
        records.append(mock_analysis(rec))
    return analyses_to_frame(records)


def main():
    for strict in (True, False):
        label = "strict" if strict else "limited"
        ev = build_trusted_subset(strict=strict)
        m = write_subset(ev, strict=strict, out_dir=OUT / label)
        problems = validate(ev)["problems"]
        print(f"[{label}] n_evidence={len(ev)} problems={problems}")
        print(f"  coverage: {json.dumps(m['coverage'], ensure_ascii=False)[:400]}")

    # schema doc
    (OUT / "schema.json").write_text(
        json.dumps(_schema_doc(), indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # mock analysis sample over the limited subset
    ev = build_trusted_subset(strict=False)
    sample = _mock_sample(ev)
    sample.to_parquet(OUT / "mock_analysis_sample.parquet", index=False)
    summary = {
        "n_mock_analyses": int(len(sample)),
        "n_abstain": int(sample["abstain"].sum()) if not sample.empty else 0,
        "mock_model_version": "mock-news-agent-v0",
        "disclaimer": "synthetic output — NOT a real model effect",
    }
    (OUT / "mock_analysis_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"[mock] n={len(sample)} abstain={summary['n_abstain']}")


if __name__ == "__main__":
    main()
