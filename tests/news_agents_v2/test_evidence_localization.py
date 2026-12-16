"""P7B.6A §3 — 确定性证据定位（不信任模型坐标）单测。"""
from src.news_agents_v2.adapter import codex_input_from_payload
from src.news_agents_v2.evidence_localization import locate_verbatim

PAYLOAD = {
    "sample_id": "v2-" + "a" * 16,
    "target_ticker": "PG",
    "title": "JP Morgan Maintains Neutral on Procter & Gamble, Raises Price Target to $165",
    "summary": "JP Morgan analyst maintains Procter & Gamble with a Neutral rating.",
    "content": "",
    "source": "Benzinga",
    "provider": "finnhub",
    "published_at": "2025-10-27T10:27:48+00:00",
    "available_at": "2025-10-27T10:27:48+00:00",
    "quarter": None,
    "speaker": None,
    "speaker_title": None,
    "source_issuer": None,
}


def _inp():
    return codex_input_from_payload(PAYLOAD)


def test_locate_verbatim_exact_match():
    res = locate_verbatim(_inp(), "title", "JP Morgan Maintains Neutral")
    assert res.status == "located"
    assert res.span.field == "title"
    assert res.span.start == 0
    assert res.span.end == len("JP Morgan Maintains Neutral")
    assert res.span.text == "JP Morgan Maintains Neutral"


def test_locate_verbatim_no_match():
    res = locate_verbatim(_inp(), "title", "NOT IN THE TITLE")
    assert res.status == "no_match"
    assert res.span is None


def test_locate_verbatim_bad_field():
    res = locate_verbatim(_inp(), "event_type", "x")
    assert res.status == "bad_field"


def test_locate_verbatim_empty_text():
    res = locate_verbatim(_inp(), "title", "")
    assert res.status == "empty_text"


def test_locate_verbatim_ambiguous_multiple_matches():
    # 构造重复子串：content 中出现两次同一短语 → ambiguous。
    payload = dict(PAYLOAD, content="Neutral rating repeated. Neutral rating repeated.")
    res = locate_verbatim(codex_input_from_payload(payload), "content", "Neutral rating")
    assert res.status == "ambiguous"
    assert len(res.matches) == 2
    assert res.span is None


def test_locate_verbatim_ignores_model_coordinates():
    """坐标只由确定性定位派生；调用签名根本不接收模型自报的 start/end。"""
    res = locate_verbatim(_inp(), "summary", "Neutral rating")
    assert res.status == "located"
    assert res.span.end - res.span.start == len("Neutral rating")
