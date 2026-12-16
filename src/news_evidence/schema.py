"""P7A trusted news evidence schema + LLM News Agent output contract.

Two distinct value objects live here, mirroring the P6 decision/execution split:

- ``NewsEvidenceRecord`` — an *article-level* evidence item with strict
  point-in-time provenance (published_at / available_at / retrieved_at).  This
  is the ONLY input an LLM News Agent may read.
- ``LLMNewsAnalysis`` — the *structured semantic analysis* the agent returns.
  It references its input evidence by ``evidence_id`` and must cite supporting
  text spans; it never carries positions / risk budget / order decisions.

The two are immutable and versioned so downstream fusion / Decision Passport can
audit "which article, as-of when, judged by which model/prompt".
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd

from ..data.contracts import ensure_utc

# --- evidence provenance tiers (frozen, reuse src/news.schema semantics) ---
TIER_A, TIER_B, TIER_C = 3, 2, 1

# --- closed sets for the LLM analysis contract (fixed BEFORE any experiment) ---
IMPACT_DIRECTIONS = ("positive", "negative", "neutral", "mixed")

RISK_CATEGORIES = (
    "cybersecurity",      # hack / breach / ransomware / data leak
    "lawsuit_regulation", # lawsuit / antitrust / fine / probe / subpoena
    "fraud_accounting",   # restatement / accounting irregularity / SEC action
    "operational",        # product recall / outage / supply chain
    "earnings",           # earnings / guidance / revenue
    "merger_acquisition",
    "management_change",
    "macro",
    "other",
)

EVIDENCE_COLUMNS = [
    "evidence_id",
    "article_id",
    "ticker",
    "provider",
    "event_kind",
    "form_type",
    "title",
    "summary",
    "source",
    "url",
    "published_at",
    "available_at",
    "retrieved_at",
    "source_quality",
    "event_type",
    "has_body",
]

ANALYSIS_COLUMNS = [
    "analysis_id",
    "evidence_id",
    "article_id",
    "company",
    "event_type",
    "impact_direction",
    "risk_category",
    "evidence_spans",
    "uncertainty",
    "abstain",
    "abstain_reason",
    "feature_as_of",
    "model_version",
    "prompt_version",
    "analysis_generated_at",
]


def make_evidence_id(article_id: str, ticker: str) -> str:
    """Stable, deterministic evidence id for one (article, company) mapping.

    The same article can be evidence about multiple tickers (a single Finnhub
    story is tagged to every ticker it mentions), so the record-level id must
    bind both the article and the company it is evidence *for*.
    """
    return hashlib.sha256(f"{article_id}|{ticker}".encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class EvidenceSpan:
    """A verbatim substring of the input evidence that supports the judgment."""

    text: str

    def __post_init__(self) -> None:
        if not self.text or not self.text.strip():
            raise ValueError("evidence span must be a non-empty quoted substring")


@dataclass(frozen=True)
class NewsEvidenceRecord:
    """One article-level news/filing item with strict PIT provenance."""

    evidence_id: str
    article_id: str
    ticker: str
    provider: str
    event_kind: str            # news | filing
    title: str
    summary: str
    source: str
    url: str
    published_at: pd.Timestamp
    available_at: pd.Timestamp
    retrieved_at: pd.Timestamp
    source_quality: int
    event_type: str
    form_type: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "ticker", self.ticker.upper())
        for name in ("published_at", "available_at", "retrieved_at"):
            ts = ensure_utc(getattr(self, name))
            object.__setattr__(self, name, ts)
        if self.available_at < self.published_at:
            raise ValueError("available_at must be >= published_at")
        if self.source_quality not in (TIER_A, TIER_B, TIER_C):
            raise ValueError(f"bad source_quality: {self.source_quality!r}")

    @property
    def has_body(self) -> bool:
        """True when non-trivial semantic text (summary) is present."""
        return bool((self.summary or "").strip())

    def text(self) -> str:
        """The full input text the agent may read: title + summary."""
        parts = [p for p in (self.title.strip(), self.summary.strip()) if p]
        return "\n".join(parts)

    def to_record(self) -> dict:
        return {
            "evidence_id": self.evidence_id,
            "article_id": self.article_id,
            "ticker": self.ticker,
            "provider": self.provider,
            "event_kind": self.event_kind,
            "form_type": self.form_type,
            "title": self.title,
            "summary": self.summary,
            "source": self.source,
            "url": self.url,
            "published_at": self.published_at,
            "available_at": self.available_at,
            "retrieved_at": self.retrieved_at,
            "source_quality": int(self.source_quality),
            "event_type": self.event_type,
            "has_body": self.has_body,
        }


@dataclass(frozen=True)
class LLMNewsAnalysis:
    """Structured semantic analysis of ONE evidence record.

    The LLM may only summarise/classify the input text; it must not emit
    positions, risk budgets, or order decisions, and must not introduce facts
    absent from the cited spans.
    """

    analysis_id: str
    evidence_id: str
    article_id: str
    company: str                # ticker, upper-cased
    event_type: str
    impact_direction: str
    risk_category: str
    evidence_spans: List[EvidenceSpan]
    uncertainty: float
    abstain: bool
    feature_as_of: pd.Timestamp
    model_version: str
    prompt_version: str
    analysis_generated_at: pd.Timestamp
    abstain_reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "company", self.company.upper())
        if self.impact_direction not in IMPACT_DIRECTIONS:
            raise ValueError(f"bad impact_direction: {self.impact_direction!r}")
        if self.risk_category not in RISK_CATEGORIES:
            raise ValueError(f"bad risk_category: {self.risk_category!r}")
        if not (0.0 <= self.uncertainty <= 1.0):
            raise ValueError("uncertainty must be in [0, 1]")
        if self.abstain and not self.abstain_reason:
            raise ValueError("abstain=True requires abstain_reason")
        if self.abstain and self.evidence_spans:
            raise ValueError("abstain analysis must not cite evidence spans")

    def to_record(self) -> dict:
        return {
            "analysis_id": self.analysis_id,
            "evidence_id": self.evidence_id,
            "article_id": self.article_id,
            "company": self.company,
            "event_type": self.event_type,
            "impact_direction": self.impact_direction,
            "risk_category": self.risk_category,
            "evidence_spans": [s.text for s in self.evidence_spans],
            "uncertainty": float(self.uncertainty),
            "abstain": bool(self.abstain),
            "abstain_reason": self.abstain_reason,
            "feature_as_of": self.feature_as_of,
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "analysis_generated_at": self.analysis_generated_at,
        }
