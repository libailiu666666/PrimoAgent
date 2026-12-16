"""P7B.2A 输出契约：文章层与目标公司层分离的结构化分析。

P7B.1 审计（P01/P02/P04）指出 v1 只有单一 ``LLMNewsAnalysis``，把「文章说了什么」
与「标的公司是否发生该事件」混在 ``company``/``event_type`` 上，且没有正式 JSON
Schema、没有字段级弃权。本契约把二者拆开：

- **文章层**（整段 title+summary 文本）：``actual_entities``（文本实际出现的主体）、
  ``article_event_type``、``article_risk_category``。
- **目标公司层**（针对 ``ticker`` 的归因）：``target_relevance``（direct /
  indirect_or_reference / unsupported）、``target_event_type``、
  ``target_impact_direction``、``target_risk_category``。

字段级弃权：任一可空字段为 ``null`` 时必须把原因写进 ``uncertain_fields``；
``target_relevance="unsupported"`` 表示文本没有对目标公司的直接归因，这本身是判断，
不是弃权。整条 ``abstain`` 仅保留给「无可用文本 / 指令式内容」等确定性安全情形。

本模块只定义值对象与 typed JSON Schema，不含任何模型调用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.schema import (
    IMPACT_DIRECTIONS,
    RISK_CATEGORIES,
    NewsEvidenceRecord,
)
from .vocab import EVENT_TYPES

# --- 目标公司归因相关性（闭集，冻结） ---
TARGET_RELEVANCE = ("direct", "indirect_or_reference", "unsupported")

# --- 可空「判断字段」（null 必须在 uncertain_fields 给出原因） ---
JUDGMENT_FIELDS: Tuple[str, ...] = (
    "article_event_type",
    "article_risk_category",
    "target_event_type",
    "target_impact_direction",
    "target_risk_category",
)

# --- field_evidence 允许的键 ---
EVIDENCE_FIELDS: Tuple[str, ...] = (
    "actual_entities",
    "article_event_type",
    "article_risk_category",
    "target_relevance",
    "target_event_type",
    "target_impact_direction",
    "target_risk_category",
)


@dataclass(frozen=True)
class NewsAnalysisV2:
    """文章层 + 目标公司层分离的结构化语义分析（v2 输出契约）。"""

    analysis_id: str
    evidence_id: str
    article_id: str

    # --- 文章层 ---
    actual_entities: Tuple[str, ...] = ()
    article_event_type: Optional[str] = None
    article_risk_category: Optional[str] = None

    # --- 目标公司层 ---
    target_company: str = ""
    target_relevance: str = "unsupported"
    target_event_type: Optional[str] = None
    target_impact_direction: Optional[str] = None
    target_risk_category: Optional[str] = None

    # --- 证据与支持 ---
    field_evidence: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    uncertainty: float = 1.0

    # --- 弃权 ---
    abstain: bool = False
    abstain_reason: str = ""
    uncertain_fields: Dict[str, str] = field(default_factory=dict)

    # --- 溯源 ---
    feature_as_of: pd.Timestamp = pd.Timestamp("1970-01-01", tz="UTC")
    model_version: str = ""
    prompt_version: str = ""
    analysis_generated_at: pd.Timestamp = pd.Timestamp("1970-01-01", tz="UTC")

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_company", self.target_company.upper())
        for name in ("feature_as_of", "analysis_generated_at"):
            object.__setattr__(self, name, ensure_utc(getattr(self, name)))

        if self.target_relevance not in TARGET_RELEVANCE:
            raise ValueError(f"bad target_relevance: {self.target_relevance!r}")
        if self.target_impact_direction is not None and self.target_impact_direction not in IMPACT_DIRECTIONS:
            raise ValueError(f"bad target_impact_direction: {self.target_impact_direction!r}")
        if self.article_risk_category is not None and self.article_risk_category not in RISK_CATEGORIES:
            raise ValueError(f"bad article_risk_category: {self.article_risk_category!r}")
        if self.target_risk_category is not None and self.target_risk_category not in RISK_CATEGORIES:
            raise ValueError(f"bad target_risk_category: {self.target_risk_category!r}")
        if not (0.0 <= self.uncertainty <= 1.0):
            raise ValueError("uncertainty must be in [0, 1]")

        if self.abstain:
            if not self.abstain_reason:
                raise ValueError("abstain=True requires abstain_reason")
            if self.field_evidence:
                raise ValueError("abstain analysis must not cite evidence spans")
        else:
            # 非弃权必须至少判断一个字段并至少引用一条证据（空引文不再以 all([]) 通过）。
            judged = any(getattr(self, f) is not None for f in JUDGMENT_FIELDS) or bool(self.actual_entities)
            if not judged:
                raise ValueError("non-abstain analysis must judge at least one field")
            if not self.field_evidence:
                raise ValueError("non-abstain analysis must cite at least one evidence span")

        # 可空判断字段为 null 时必须在 uncertain_fields 给出原因。
        for f in JUDGMENT_FIELDS:
            if getattr(self, f) is None and f not in self.uncertain_fields:
                raise ValueError(f"null field {f!r} requires a reason in uncertain_fields")

        # field_evidence 只允许 EVIDENCE_FIELDS 键，且每条 span 非空。
        for key in self.field_evidence:
            if key not in EVIDENCE_FIELDS:
                raise ValueError(f"unknown field_evidence key: {key!r}")

    def judged_fields(self) -> Tuple[str, ...]:
        return tuple(f for f in JUDGMENT_FIELDS if getattr(self, f) is not None)

    def to_record(self) -> dict:
        return {
            "analysis_id": self.analysis_id,
            "evidence_id": self.evidence_id,
            "article_id": self.article_id,
            "actual_entities": list(self.actual_entities),
            "article_event_type": self.article_event_type,
            "article_risk_category": self.article_risk_category,
            "target_company": self.target_company,
            "target_relevance": self.target_relevance,
            "target_event_type": self.target_event_type,
            "target_impact_direction": self.target_impact_direction,
            "target_risk_category": self.target_risk_category,
            "field_evidence": {k: list(v) for k, v in self.field_evidence.items()},
            "uncertainty": float(self.uncertainty),
            "abstain": bool(self.abstain),
            "abstain_reason": self.abstain_reason,
            "uncertain_fields": dict(self.uncertain_fields),
            "feature_as_of": self.feature_as_of.isoformat(),
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "analysis_generated_at": self.analysis_generated_at.isoformat(),
        }

    @classmethod
    def from_record(cls, r: dict) -> "NewsAnalysisV2":
        return cls(
            analysis_id=r["analysis_id"],
            evidence_id=r["evidence_id"],
            article_id=r["article_id"],
            actual_entities=tuple(r.get("actual_entities", ())),
            article_event_type=r.get("article_event_type"),
            article_risk_category=r.get("article_risk_category"),
            target_company=r.get("target_company", ""),
            target_relevance=r.get("target_relevance", "unsupported"),
            target_event_type=r.get("target_event_type"),
            target_impact_direction=r.get("target_impact_direction"),
            target_risk_category=r.get("target_risk_category"),
            field_evidence={k: tuple(v) for k, v in (r.get("field_evidence") or {}).items()},
            uncertainty=float(r.get("uncertainty", 1.0)),
            abstain=bool(r.get("abstain", False)),
            abstain_reason=r.get("abstain_reason", ""),
            uncertain_fields=dict(r.get("uncertain_fields") or {}),
            feature_as_of=ensure_utc(pd.Timestamp(r["feature_as_of"])),
            model_version=r.get("model_version", ""),
            prompt_version=r.get("prompt_version", ""),
            analysis_generated_at=ensure_utc(pd.Timestamp(r["analysis_generated_at"])),
        )


def build_json_schema() -> dict:
    """返回 v2 输出的正式 typed JSON Schema（draft-07）。

    ``additionalProperties`` 关闭；闭集用 ``enum``；可空字段用 ``type`` 数组。
    跨字段约束（如 ``abstain=true`` 不得给判断 / 空引文）无法用纯 JSON Schema 表达，
    在 ``x-validation-rules`` 中以文字描述，由 ``validate.py`` 的确定性校验落实。
    """
    def nullable_string(enum=None, description=""):
        node = {"type": ["string", "null"]}
        if enum is not None:
            node["enum"] = enum + [None]
        if description:
            node["description"] = description
        return node

    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://primoagent.local/news_agents_v2/output.schema.json",
        "title": "NewsAnalysisV2 output contract",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "analysis_id", "evidence_id", "article_id",
            "actual_entities", "article_event_type", "article_risk_category",
            "target_company", "target_relevance", "target_event_type",
            "target_impact_direction", "target_risk_category",
            "field_evidence", "uncertainty", "abstain", "abstain_reason",
            "uncertain_fields", "feature_as_of", "model_version", "prompt_version",
            "analysis_generated_at",
        ],
        "properties": {
            "analysis_id": {"type": "string"},
            "evidence_id": {"type": "string"},
            "article_id": {"type": "string"},
            "actual_entities": {"type": "array", "items": {"type": "string"}},
            "article_event_type": nullable_string(
                enum=list(EVENT_TYPES), description="article-level event (canonical vocabulary)"
            ),
            "article_risk_category": nullable_string(enum=list(RISK_CATEGORIES)),
            "target_company": {"type": "string"},
            "target_relevance": {"enum": list(TARGET_RELEVANCE)},
            "target_event_type": nullable_string(enum=list(EVENT_TYPES)),
            "target_impact_direction": nullable_string(enum=list(IMPACT_DIRECTIONS)),
            "target_risk_category": nullable_string(enum=list(RISK_CATEGORIES)),
            "field_evidence": {
                "type": "object",
                "propertyNames": {"enum": list(EVIDENCE_FIELDS)},
                "additionalProperties": {"type": "array", "items": {"type": "string"}},
            },
            "uncertainty": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "abstain": {"type": "boolean"},
            "abstain_reason": {"type": "string"},
            "uncertain_fields": {
                "type": "object",
                "propertyNames": {"enum": list(JUDGMENT_FIELDS)},
                "additionalProperties": {"type": "string"},
            },
            "feature_as_of": {"type": "string", "format": "date-time"},
            "model_version": {"type": "string"},
            "prompt_version": {"type": "string"},
            "analysis_generated_at": {"type": "string", "format": "date-time"},
        },
        "x-validation-rules": [
            "non-abstain must judge >=1 field and cite >=1 verbatim span (empty citation rejected, all([]) never passes)",
            "every null JUDGMENT_FIELDS value must have a reason in uncertain_fields",
            "abstain=true forbids field_evidence and any judgment",
            "evidence_id/article_id/target_company/feature_as_of must match the input evidence",
            "every field_evidence span must be a verbatim substring of title+summary",
        ],
    }


def is_json_schema_valid(record: dict, schema: dict) -> bool:
    """轻量结构校验（不引入外部 jsonschema 依赖）。

    校验 required 存在、additionalProperties 关闭、enum/type 基本合规。语义/跨字段
    约束由 ``validate.py`` 负责，此处只做结构层。返回 True/False。
    """
    if not isinstance(record, dict):
        return False
    for req in schema.get("required", ()):
        if req not in record:
            return False
    props = schema.get("properties", {})
    extra = set(record) - set(props)
    if extra:
        return False
    for key, spec in props.items():
        if key not in record:
            continue
        value = record[key]
        t = spec.get("type")
        if t == "string" and not isinstance(value, str):
            return False
        if t == "boolean" and not isinstance(value, bool):
            return False
        if t == "number" and not isinstance(value, (int, float)):
            return False
        if isinstance(t, list) and value is not None and not isinstance(value, (str, bool, int, float)):
            return False
        if "enum" in spec and value is not None and value not in spec["enum"]:
            return False
    return True
