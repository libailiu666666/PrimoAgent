from src.news_agents_v2.vocab import (
    EVENT_PRIORITY,
    EVENT_TYPES,
    RISK_CATEGORIES,
    classify_event_from_text,
    classify_risk_from_event,
    normalize_event_type,
)


def test_risk_categories_frozen_nine():
    assert len(RISK_CATEGORIES) == 9
    assert RISK_CATEGORIES[0] == "cybersecurity"
    assert RISK_CATEGORIES[-1] == "other"


def test_normalize_event_type_canonical_passthrough():
    assert normalize_event_type("earnings") == "earnings"
    assert normalize_event_type("merger_acquisition") == "merger_acquisition"


def test_normalize_event_type_alias_mapping():
    assert normalize_event_type("M&A") == "merger_acquisition"
    assert normalize_event_type("upgrade") == "analyst_rating"
    assert normalize_event_type("dividend") == "dividend_capital_return"


def test_normalize_event_type_unknown_returns_none():
    assert normalize_event_type("totally bogus type") is None
    assert normalize_event_type("") is None
    assert normalize_event_type(None) is None


def test_classify_event_from_text_priority_specific_wins():
    # "merger" 与 "acquisition" 同时命中，但应归入 merger_acquisition 而非 other。
    text = "Company announces merger acquisition of rival for $5B"
    assert classify_event_from_text(text) == "merger_acquisition"


def test_classify_event_from_text_macro_fallback():
    text = "The Fed signals a rate cut as inflation cools"
    assert classify_event_from_text(text) == "macro"


def test_classify_event_from_text_no_hit_none():
    assert classify_event_from_text("") is None


def test_classify_risk_from_event_mapping():
    assert classify_risk_from_event("lawsuit_regulation") == "lawsuit_regulation"
    assert classify_risk_from_event("product") == "operational"
    assert classify_risk_from_event("macro") == "macro"
    assert classify_risk_from_event(None) is None


def test_event_types_cover_all_priority():
    assert set(EVENT_PRIORITY) == set(EVENT_TYPES)
