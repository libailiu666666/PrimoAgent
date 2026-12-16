"""P7A trusted news-evidence layer + LLM News Agent contract.

Independent, read-only evidence layer over the frozen ``news_events`` PIT table.
Does not modify any frozen module, does not run portfolio backtests, and does not
call an external LLM (the interface ships a mock for offline contract tests).
"""
from .schema import (
    IMPACT_DIRECTIONS,
    RISK_CATEGORIES,
    EvidenceSpan,
    LLMNewsAnalysis,
    NewsEvidenceRecord,
    make_evidence_id,
)
from .subset import (
    TRACK_A_30,
    TRACK_B_8,
    build_trusted_subset,
    coverage_stats,
    manifest,
    write_subset,
)
from .interface import (
    abstain_reason,
    mock_analysis,
    validate_analysis,
    analyses_to_frame,
)
from .validate import validate

__all__ = [
    "IMPACT_DIRECTIONS",
    "RISK_CATEGORIES",
    "EvidenceSpan",
    "LLMNewsAnalysis",
    "NewsEvidenceRecord",
    "make_evidence_id",
    "TRACK_A_30",
    "TRACK_B_8",
    "build_trusted_subset",
    "coverage_stats",
    "manifest",
    "write_subset",
    "abstain_reason",
    "mock_analysis",
    "validate_analysis",
    "analyses_to_frame",
    "validate",
]
