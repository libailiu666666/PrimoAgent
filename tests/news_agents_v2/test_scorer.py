import pandas as pd

from src.news_agents_v2.contracts import ArmResultV2
from src.news_agents_v2.schema import NewsAnalysisV2
from src.news_agents_v2.scorer import Scorer


def _analysis(eid, direction="positive", event="earnings", abstain=False, risk="earnings"):
    return NewsAnalysisV2(
        analysis_id=f"a-{eid}",
        evidence_id=eid,
        article_id="A" * 16,
        actual_entities=() if abstain else ("AAPL",),
        article_event_type=None if abstain else event,
        article_risk_category=None if abstain else risk,
        target_company="AAPL",
        target_relevance="unsupported" if abstain else "direct",
        target_event_type=None if abstain else event,
        target_impact_direction=None if abstain else direction,
        target_risk_category=None if abstain else risk,
        field_evidence={} if abstain else {"target_impact_direction": ("x",)},
        uncertainty=1.0 if abstain else 0.5,
        abstain=abstain,
        abstain_reason="no text" if abstain else "",
        uncertain_fields={f: "abstain" for f in ("article_event_type", "article_risk_category", "target_event_type", "target_impact_direction", "target_risk_category")} if abstain else {},
        feature_as_of=pd.Timestamp("2025-01-02T12:00:00Z"),
        model_version="m",
        prompt_version="p",
        analysis_generated_at=pd.Timestamp("2026-12-10T00:00:00Z"),
    )


def _arm(eid, **kw):
    return ArmResultV2("N1", eid, _analysis(eid, **kw))


def _ref(direction="positive", event="earnings", risk="earnings", should_abstain=False):
    return {
        "article_event_type": event,
        "article_risk_category": risk,
        "target_event_type": event,
        "target_impact_direction": direction,
        "target_risk_category": risk,
        "target_relevance": "direct",
        "should_abstain": should_abstain,
    }


def test_classify_mutually_exclusive_states():
    results = [
        _arm("e1"),                       # D
        _arm("e2", abstain=True),         # A
        ArmResultV2("N1", "e3", _analysis("e3"), validation_problems=("bad",)),  # F
    ]
    s = Scorer({}).classify(results, call_failed=frozenset({"e4"}))
    assert s == {"e1": "D", "e2": "A", "e3": "F"}
    # M 单独：缺失输出由 call_failed 指定
    s2 = Scorer({}).classify([], call_failed=frozenset({"e4"}))
    assert s2 == {}


def test_field_metrics_selective_accuracy_and_coverage():
    refs = {"e1": _ref("positive"), "e2": _ref("negative")}
    # e3 参考方向为空 → 不在 E_f，不计入方向分母。
    refs["e3"] = {"target_impact_direction": None}
    results = [_arm("e1"), _arm("e2", direction="positive"), _arm("e3", direction="positive")]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.field_metrics("target_impact_direction", results, states)
    assert m["E_size"] == 2          # 只有 e1/e2 有方向参考
    assert m["coverage"] == 1.0      # e1/e2 都在 D
    assert m["selective_accuracy"] == 0.5  # e1 对，e2 错


def test_empty_denominator_returns_none():
    sc = Scorer({})
    results = [_arm("e1")]
    states = sc.classify(results)
    m = sc.field_metrics("target_impact_direction", results, states)
    assert m["E_size"] == 0
    assert m["coverage"] is None
    assert m["selective_accuracy"] is None


def test_macro_f1_no_crash_on_zero_support():
    refs = {"e1": _ref("positive")}
    sc = Scorer(refs)
    results = [_arm("e1")]
    states = sc.classify(results)
    f = sc.macro_f1("target_impact_direction", results, states)
    assert f["macro_f1"] is not None


def test_abstain_metrics_appropriate_and_unnecessary():
    refs = {
        "e1": _ref(should_abstain=True),
        "e2": _ref(should_abstain=False),
    }
    # e1 应弃权且模型弃权；e2 不应弃权但模型弃权 → 不必要弃权。
    results = [_arm("e1", abstain=True), _arm("e2", abstain=True)]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.abstain_metrics(states)
    assert m["appropriate_abstain_recall"] == 1.0
    assert m["unnecessary_abstain_rate"] == 1.0


def test_error_acceptance_rate():
    refs = {"e1": _ref(should_abstain=True), "e2": _ref(should_abstain=True)}
    results = [_arm("e1"), _arm("e2", abstain=True)]  # e1 错误接受，e2 正确弃权
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.error_acceptance_rate(results, states)
    assert m["error_acceptance_rate"] == 0.5
    assert m["error_accepted_ids"] == ["e1"]


def test_state_counts_sums_to_total():
    refs = {"e1": _ref()}
    results = [_arm("e1"), _arm("e2", abstain=True)]
    sc = Scorer(refs)
    states = sc.classify(results)
    counts = sc.state_counts(states)
    assert counts["D"] + counts["A"] + counts["F"] + counts["M"] == 2


def test_field_correct_completion_fixed_denominator():
    refs = {"e1": _ref("positive"), "e2": _ref("negative")}
    # e1 正确(D)，e2 弃权(A) → 正确完成率 = 1/2（弃权算进分母但不算完成）
    results = [_arm("e1"), _arm("e2", abstain=True)]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.field_correct_completion_rate("target_impact_direction", results, states)
    assert m["E_size"] == 2
    assert m["correct_completion"] == 1
    assert m["correct_completion_rate"] == 0.5


def test_policy_correct_completion():
    refs = {
        "e1": _ref("positive"),
        "e2": _ref(should_abstain=True),
    }
    # e1 政策正确(D且正确)，e2 政策正确(A)；再给 e3 弃权但不该弃权 → 政策错误
    refs["e3"] = _ref("negative")
    results = [_arm("e1"), _arm("e2", abstain=True), _arm("e3", abstain=True)]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.policy_correct_completion_rate(results, states)
    assert m["E_size"] == 3
    assert m["policy_correct_completion_rate"] == 2 / 3


def test_correct_completion_sensitivity_bounds():
    refs = {"e1": _ref("positive"), "e2": _ref("positive")}
    # e2 是争议样本，模型答对(D)
    results = [_arm("e1"), _arm("e2")]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.correct_completion_with_sensitivity("target_impact_direction", results, states,
                                               disputed_ids=frozenset({"e2"}))
    assert m["strict_E_size"] == 1
    assert m["disputed_E_size"] == 1
    assert m["strict_correct_completion_rate"] == 1.0
    # 下界：争议算错 → 1/2；上界：争议算对 → 2/2
    assert m["sensitivity_lower_bound"] == 0.5
    assert m["sensitivity_upper_bound"] == 1.0


def test_field_metrics_multilabel_acceptable_set():
    # 预注册可接受标签集合：参考方向 {positive, neutral} 都算正确
    refs = {"e1": {"target_impact_direction": ["positive", "neutral"]}}
    results = [_arm("e1", direction="neutral")]
    sc = Scorer(refs)
    states = sc.classify(results)
    m = sc.field_metrics("target_impact_direction", results, states)
    assert m["selective_accuracy"] == 1.0
    # 错误方向仍算错
    results2 = [_arm("e1", direction="negative")]
    m2 = sc.field_metrics("target_impact_direction", results2, sc.classify(results2))
    assert m2["selective_accuracy"] == 0.0
