"""P7B.2A runner 修复点复现测试：P06/P07/P08/P09/P10 + mixed + 共享初稿。"""
import pandas as pd

from src.news_agents_v2.agents import MockReviewerV2
from src.news_agents_v2.runner import run_arm
from src.news_agents_v2.schema import NewsAnalysisV2


class _CustomAnalyst:
    """注入用自定义后端：返回带标记的分析，验证 N2 不再内部重建 MockAnalyst。"""
    model_version = "custom-analyst-v9"
    prompt_version = "custom-prompt-v9"

    def __init__(self, article_id=None):
        self._article_id = article_id

    def analyze(self, evidence):
        return NewsAnalysisV2(
            analysis_id="custom-draft",
            evidence_id=evidence.evidence_id,
            article_id=self._article_id or evidence.article_id,
            actual_entities=(evidence.ticker,),
            article_event_type="earnings",
            article_risk_category="earnings",
            target_company=evidence.ticker,
            target_relevance="direct",
            target_event_type="earnings",
            target_impact_direction="positive",
            target_risk_category="earnings",
            field_evidence={"target_impact_direction": ("Profit rose 20%.",)},
            uncertainty=0.5,
            abstain=False,
            uncertain_fields={},
            feature_as_of=evidence.available_at,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
        )


def test_p06_n2_invalid_citation_no_nameerror(make_evidence, make_draft):
    """v1 在 revise 分支引用未定义 spans_valid → NameError；v2 应正常返回修订/拒绝。"""
    e = make_evidence()
    bad = make_draft(e, spans=("NOT IN TEXT",))
    r = run_arm("N2", e, first_draft=bad)  # 若 NameError 会在此抛出并使测试失败
    assert r.arm == "N2"
    assert r.review is not None
    assert r.review.decision in ("revise", "reject")


def test_p07_n2_uses_injected_analyst_not_forced_mock(make_evidence):
    e = make_evidence()
    r = run_arm("N2", e, analyst=_CustomAnalyst())
    # 最终分析应来自注入的 analyst，而非内部重建的 MockAnalyst。
    assert r.analysis.model_version == "custom-analyst-v9"


def test_p07_n2_uses_injected_reviewer(make_evidence):
    e = make_evidence()

    class _ConfirmReviewer:
        model_version = "custom-reviewer"
        prompt_version = "custom-reviewer-prompt"

        def review(self, evidence, draft):
            return "confirm", None, "ok"

    r = run_arm("N2", e, reviewer=_ConfirmReviewer())
    assert r.review.model_version == "custom-reviewer"
    assert r.review.decision == "confirm"


def test_p08_unified_validation_records_problems(make_evidence):
    e = make_evidence()
    # 注入返回错误 article_id 的 analyst：run_arm 必须把违规记入 validation_problems。
    r = run_arm("N1", e, analyst=_CustomAnalyst(article_id="WRONG" * 4))
    assert r.contract_valid is False
    assert any("article_id" in p for p in r.validation_problems)


def test_p09_n2_n3_aligned_revise_action_space(make_evidence, make_draft):
    """N2 与 N3 在非法引文上都走 revise（返回修订），而非只有 N2 能 revise。"""
    e = make_evidence()
    partial = make_draft(e, spans=("Profit rose 20%.", "NOT IN TEXT"))

    n2 = run_arm("N2", e, first_draft=partial)
    n3 = run_arm("N3", e, first_draft=partial)

    assert n2.review.decision == "revise"
    assert n2.analysis.abstain is False          # N2 revise → 修订结果，非弃权
    assert n3.audit.verdict == "revise"
    assert n3.analysis.abstain is False          # N3 revise → 修订结果（不再一律弃权）


def test_p10_empty_or_nonverbatim_rejected_by_audit(make_evidence, make_draft):
    e = make_evidence()
    bad = make_draft(e, spans=("NOT IN TEXT",))
    n3 = run_arm("N3", e, first_draft=bad)
    # 审计判 revise（可修正），修正后无有效引文 → 最终应 reject 降级弃权。
    assert n3.audit.verdict == "revise"
    assert n3.analysis.abstain is True


def test_legal_mixed_confirmed_through_runner(make_evidence):
    e = make_evidence()
    mixed = NewsAnalysisV2(
        analysis_id="mixed1", evidence_id=e.evidence_id, article_id=e.article_id,
        actual_entities=(e.ticker,), article_event_type="earnings",
        article_risk_category="earnings", target_company=e.ticker,
        target_relevance="direct", target_event_type="earnings",
        target_impact_direction="mixed", target_risk_category="earnings",
        field_evidence={"target_impact_direction": ("Profit rose 20%.",)},
        uncertainty=0.5, abstain=False, uncertain_fields={},
        feature_as_of=e.available_at, model_version="m", prompt_version="p",
        analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
    )
    n2 = run_arm("N2", e, first_draft=mixed)
    assert n2.review.decision == "confirm"
    assert n2.analysis.target_impact_direction == "mixed"


def test_shared_first_draft_between_n2_n3(make_evidence, make_draft):
    e = make_evidence()
    draft = make_draft(e, spans=("Profit rose 20%.",))
    n2 = run_arm("N2", e, first_draft=draft)
    n3 = run_arm("N3", e, first_draft=draft)
    assert n2.analysis.analysis_id == draft.analysis_id
    assert n3.analysis.analysis_id == draft.analysis_id
