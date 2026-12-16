"""P7B.4 词表冻结验收：Claude 与 Codex 公开契约闭集完全一致。

本测试直接解析 ``review/P7B_CODEX_AUDIT_V2/public/`` 下的公开 ``task_schema.json`` /
``input_schema.json`` / ``manifest.json``（不含任何 private 参考/争议标签/rubric），
断言 Claude 侧 ``vocab.py`` / ``codex_contract.py`` / ``isolation.py`` 的闭集与
Codex 公开契约的 enum/required 完全一致（集合与顺序均一致）。

这是冻结门禁：任何一侧改动词表都会在此失败。
"""
from __future__ import annotations

import json
from pathlib import Path

from src.news_agents_v2.vocab import (
    CLAIM_STATUSES,
    EVENT_TYPES,
    REASONING_TYPES,
    RISK_CATEGORIES,
    UNCERTAINTY_LEVELS,
)
from src.news_agents_v2.codex_contract import (
    CODEX_FIELDS,
    EVIDENCE_SOURCE_FIELDS,
    IMPACT_DIRECTIONS,
    TARGET_RELATION,
)
from src.news_agents_v2.isolation import CODEX_ALLOWED_FIELDS

PUBLIC = Path(__file__).resolve().parents[2] / "review" / "P7B_CODEX_AUDIT_V2" / "public"


def _load(name: str) -> dict:
    with open(PUBLIC / name, encoding="utf-8") as f:
        return json.load(f)


def test_closed_sets_identical_to_codex_task_schema():
    task = _load("task_schema.json")
    fp = task["properties"]["fields"]["properties"]

    def enum_of(field: str, prop: str) -> tuple:
        return tuple(v for v in fp[field]["properties"][prop]["enum"] if v is not None)

    event_enum = enum_of("article_event_type", "value")
    risk_enum = enum_of("article_risk_category", "value")
    relation_enum = enum_of("target_relation", "value")
    direction_enum = enum_of("target_impact_direction", "value")
    claim_enum = tuple(fp["article_event_type"]["properties"]["claim_status"]["enum"])
    reasoning_enum = tuple(fp["article_event_type"]["properties"]["reasoning_type"]["enum"])
    uncertainty_enum = tuple(fp["article_event_type"]["properties"]["uncertainty"]["enum"])
    evidence_enum = tuple(
        fp["article_event_type"]["properties"]["evidence"]["items"]["properties"]["field"]["enum"]
    )
    field_names = tuple(task["properties"]["fields"]["required"])

    # 闭集（集合 + 顺序）完全一致。
    assert event_enum == EVENT_TYPES
    assert risk_enum == RISK_CATEGORIES
    assert relation_enum == TARGET_RELATION
    assert direction_enum == IMPACT_DIRECTIONS
    assert claim_enum == CLAIM_STATUSES
    assert reasoning_enum == REASONING_TYPES
    assert uncertainty_enum == UNCERTAINTY_LEVELS
    assert evidence_enum == EVIDENCE_SOURCE_FIELDS
    assert field_names == CODEX_FIELDS


def test_payload_keys_identical_to_codex_input_schema():
    input_schema = _load("input_schema.json")
    manifest = _load("manifest.json")
    required = tuple(input_schema["required"])
    payload_keys = tuple(manifest["model_payload_keys"])
    assert len(required) == 13
    assert required == CODEX_ALLOWED_FIELDS
    assert payload_keys == CODEX_ALLOWED_FIELDS
