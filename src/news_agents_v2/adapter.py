"""P7B.3A — 适配层：Codex v2 输入/输出 ↔ 内部 NewsAnalysisV2。

提供两个方向的显式映射（均经过测试，保证五个核心字段无语义丢失）：

1. 输入方向：Codex 13 键推理 payload（见 ``public/input_schema.json``）→
   :class:`CodexInput` 值对象，可进一步 ``to_evidence()`` 转成内部
   ``NewsEvidenceRecord`` 供规则基线/mock 消费。
2. 输出方向：内部 ``NewsAnalysisV2`` ↔ Codex :class:`AnalysisV2Contract`。

字段映射（五字段一一对应，其余为内部独有或 Codex 独有）：

.. list-table::
   :header-rows: 1

   * - Codex 字段
     - 内部 NewsAnalysisV2
   * - article_subjects
     - actual_entities
   * - article_event_type
     - article_event_type
   * - article_risk_category
     - article_risk_category
   * - target_relation
     - target_relevance
   * - target_impact_direction
     - target_impact_direction

内部独有字段 ``target_event_type`` / ``target_risk_category`` 在 Codex 契约中不存在，
``internal → codex`` 时丢弃、``codex → internal`` 时置 ``None``（并写入 uncertain_fields），
这是契约的既定边界，不是语义丢失（五字段本身完整保留）。

时间：Codex 输入允许 ``published_at``/``available_at`` 为 null（电话会议缺失时间，仅回顾性）。
内部 ``NewsEvidenceRecord`` 冻结且要求 tz-aware 时间戳，故 null 用显式哨兵
``NULL_TIMESTAMP_SENTINEL`` 表示（仅内部占位），原始 null 性由
:class:`CodexInput` 的 ``time_null_fields`` / ``is_retrospective`` 保留，不回写假时间。

字段元数据边界（P7B.4）：``claim_status``/``reasoning_type`` 是 LLM 推理元数据，内部
规则基线不产出，适配时置 ``None`` 而非伪造默认值；``needs_human_review`` 是评估侧字段，
模型不得决定，恒 ``None``（详见 :mod:`codex_contract` 的 ``MODEL_OUTPUT_FIELDS`` /
``DERIVED_FIELDS`` / ``EVALUATOR_FIELDS``）。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import pandas as pd

from ..data.contracts import ensure_utc
from ..news_evidence.schema import NewsEvidenceRecord
from .codex_contract import (
    CODEX_FIELDS,
    EVIDENCE_SOURCE_FIELDS,
    AnalysisV2Contract,
    EvidenceSpan,
    FieldResult,
)
from .schema import JUDGMENT_FIELDS, NewsAnalysisV2

# Codex v2 推理 payload 的全部键（public/input_schema.json 的 model_payload_keys）。
CODEX_INPUT_KEYS: Tuple[str, ...] = (
    "sample_id",
    "target_ticker",
    "title",
    "summary",
    "content",
    "source",
    "provider",
    "published_at",
    "available_at",
    "quarter",
    "speaker",
    "speaker_title",
    "source_issuer",
)

# 其中允许为 null 的键（其余为必填字符串）。
NULLABLE_INPUT_KEYS: Tuple[str, ...] = (
    "published_at",
    "available_at",
    "quarter",
    "speaker",
    "speaker_title",
    "source_issuer",
)

SAMPLE_ID_PATTERN = re.compile(r"^v2-[0-9a-f]{16}$")

# 时间哨兵：内部 NewsEvidenceRecord 冻结且要求 tz-aware 时间戳，无法表达「无时间」。
# 仅作内部占位，**绝不**进入模型输入 / 正式结果 / PIT 判断；原始 null 性由 CodexInput
# 的 ``time_null_fields`` / ``is_retrospective`` 保留，下游据此区分「真实时间」与「哨兵」。
NULL_TIMESTAMP_SENTINEL = pd.Timestamp("1970-01-01", tz="UTC")


# --------------------------------------------------------------------------- #
# 不确定度等级 ↔ 内部浮点（顺序保持，枚举↔浮点有损但语义一致）
# --------------------------------------------------------------------------- #
def uncertainty_to_level(u: float) -> str:
    if u < 0.34:
        return "low"
    if u < 0.67:
        return "moderate"
    return "high"


def level_to_uncertainty(level: Optional[str]) -> float:
    if level == "low":
        return 0.17
    if level == "moderate":
        return 0.5
    if level == "high":
        return 0.83
    return 1.0


def _parse_time(value: Optional[str]) -> pd.Timestamp:
    if value is None or value == "":
        return NULL_TIMESTAMP_SENTINEL
    return ensure_utc(pd.Timestamp(value))


def _derive_ids(sample_id: str) -> Tuple[str, str]:
    """由 sample_id 稳定派生内部 identity（同一 sample_id → 同一 identity）。"""
    evidence_id = hashlib.sha256(f"codex|{sample_id}".encode("utf-8")).hexdigest()[:16]
    article_id = hashlib.sha256(f"codex-article|{sample_id}".encode("utf-8")).hexdigest()[:16]
    return evidence_id, article_id


@dataclass(frozen=True)
class CodexInput:
    """Codex v2 单条推理 payload（13 键），保留原始可空字段与逐字段文本。"""

    sample_id: str
    target_ticker: str
    title: str
    summary: str
    content: str
    source: str
    provider: str
    published_at: Optional[str]
    available_at: Optional[str]
    quarter: Optional[str]
    speaker: Optional[str]
    speaker_title: Optional[str]
    source_issuer: Optional[str]

    def __post_init__(self) -> None:
        if not SAMPLE_ID_PATTERN.match(self.sample_id):
            raise ValueError(f"bad sample_id: {self.sample_id!r}")
        object.__setattr__(self, "target_ticker", self.target_ticker.upper())
        for k in ("title", "summary", "content", "source", "provider"):
            object.__setattr__(self, k, getattr(self, k) or "")

    def field_text(self, field_name: str) -> str:
        """按证据输入字段名取原始文本（不含任何合并）。"""
        if field_name not in EVIDENCE_SOURCE_FIELDS:
            raise KeyError(field_name)
        return getattr(self, field_name) or ""

    @property
    def is_retrospective(self) -> bool:
        """``published_at`` 为 null（电话会议/缺失发布时间）→ 仅回顾性样本。"""
        return self.published_at in (None, "")

    @property
    def time_null_fields(self) -> Tuple[str, ...]:
        """原始为 null 的时间字段名（转换标记，供下游区分真实时间与哨兵）。"""
        out = []
        if self.published_at in (None, ""):
            out.append("published_at")
        if self.available_at in (None, ""):
            out.append("available_at")
        return tuple(out)

    def text(self) -> str:
        """模型可读全文 = title + summary + content（与内部 text() 语义对齐）。"""
        parts = [p for p in (self.title.strip(), self.summary.strip(), self.content.strip()) if p]
        return "\n".join(parts)

    def locate(self, span: str) -> Optional[EvidenceSpan]:
        """在七个证据输入字段中按固定顺序定位逐字 span，返回 (field, start, end)。"""
        for field_name in EVIDENCE_SOURCE_FIELDS:
            text = self.field_text(field_name)
            idx = text.find(span)
            if idx != -1:
                return EvidenceSpan(field=field_name, start=idx, end=idx + len(span), text=span)
        return None

    def to_payload(self) -> Dict:
        """返回 13 键原始 payload（时间字段保留原始 null，**绝不**回写哨兵）。

        这是进入模型的输入形态：``published_at``/``available_at`` 为 null 就保持 null，
        哨兵只存在于内部 ``NewsEvidenceRecord``，不进入模型输入或正式结果。
        """
        return {
            "sample_id": self.sample_id,
            "target_ticker": self.target_ticker,
            "title": self.title,
            "summary": self.summary,
            "content": self.content,
            "source": self.source,
            "provider": self.provider,
            "published_at": self.published_at,
            "available_at": self.available_at,
            "quarter": self.quarter,
            "speaker": self.speaker,
            "speaker_title": self.speaker_title,
            "source_issuer": self.source_issuer,
        }

    def to_evidence(self) -> NewsEvidenceRecord:
        """转成内部证据（供规则基线/mock 消费）。

        时间策略（保证 PIT 不变式 ``available_at >= published_at``，且不伪造时间）：

        - ``published_at`` null → ``NULL_TIMESTAMP_SENTINEL`` 哨兵（电话会议缺失时间，仅回顾性）；
        - ``available_at`` null → 回退到 ``published_at``（保守假设「发布即可用」），
          两者都 null 时同为哨兵。原始 null 性由 ``time_null_fields`` / ``is_retrospective``
          保留，哨兵不回写为假时间、不进入模型输入与正式结果。
        """
        evidence_id, article_id = _derive_ids(self.sample_id)
        published = _parse_time(self.published_at)
        available = _parse_time(self.available_at) if self.available_at not in (None, "") else published
        # 合并 content 到 summary，保证内部 text() 不丢任何文本（content 字段原文仍由本对象保留）。
        summary_merged = "\n".join(p for p in (self.summary, self.content) if p)
        return NewsEvidenceRecord(
            evidence_id=evidence_id,
            article_id=article_id,
            ticker=self.target_ticker,
            provider=self.provider or "codex",
            event_kind="news",
            title=self.title,
            summary=summary_merged,
            source=self.source,
            url="",
            published_at=published,
            available_at=available,
            retrieved_at=available,
            source_quality=2,
            event_type="",
        )


def codex_input_from_payload(payload: Dict) -> CodexInput:
    """从原始 payload 构造并校验 CodexInput（unknown 键拒绝；可空键容忍 null）。"""
    extra = set(payload) - set(CODEX_INPUT_KEYS)
    if extra:
        raise ValueError(f"unknown payload keys: {sorted(extra)}")
    missing = [k for k in CODEX_INPUT_KEYS if k not in payload]
    if missing:
        raise ValueError(f"missing payload keys: {missing}")
    kw = {}
    for k in CODEX_INPUT_KEYS:
        v = payload.get(k)
        if k in NULLABLE_INPUT_KEYS:
            kw[k] = v
        else:
            kw[k] = "" if v is None else str(v)
    return CodexInput(**kw)


# --------------------------------------------------------------------------- #
# internal NewsAnalysisV2 → Codex AnalysisV2Contract
# --------------------------------------------------------------------------- #
def internal_to_codex(
    analysis: NewsAnalysisV2,
    inp: CodexInput,
) -> AnalysisV2Contract:
    """把内部分析（规则基线/mock 后端，不追踪 LLM 推理元数据）映射为 Codex 五字段契约。

    - 五字段的 value / abstain / 理由 / 证据 / 不确定性（由 ``uncertainty`` 浮点确定性
      派生）全部忠实保留。
    - ``claim_status`` / ``reasoning_type`` 是 LLM 推理元数据，内部对象不产出，此处置
      ``None``，**不得用默认值伪造缺失的语义判断**（真实 LLM 后端应直接产出 Codex
      契约，不走本函数）。
    - ``needs_human_review`` 是评估侧字段，模型不得决定，恒为 ``None``（未裁决）。
    """
    uncertainty = uncertainty_to_level(analysis.uncertainty)

    def _spans(key: str) -> Tuple[EvidenceSpan, ...]:
        spans: Tuple[EvidenceSpan, ...] = ()
        for text in analysis.field_evidence.get(key, ()):
            located = inp.locate(text)
            if located is None:
                raise ValueError(f"cited span is not a verbatim substring of codex input: {text[:40]!r}")
            spans += (located,)
        return spans

    def _make(name: str, value, evidence_key: str, abstain: bool, abstain_reason: Optional[str], reason: str) -> FieldResult:
        return FieldResult(
            value=value,
            abstain=abstain,
            abstain_reason=abstain_reason,
            evidence=_spans(evidence_key) if not abstain else (),
            claim_status=None,
            reasoning_type=None,
            uncertainty=uncertainty if not abstain else None,
            needs_human_review=None,
            reason=reason,
        )

    if analysis.abstain:
        fields = {
            name: FieldResult(
                value=None, abstain=True, abstain_reason=analysis.abstain_reason,
                evidence=(), claim_status=None, reasoning_type=None, uncertainty=None,
                needs_human_review=None, reason=analysis.abstain_reason,
            )
            for name in CODEX_FIELDS
        }
        return AnalysisV2Contract(sample_id=inp.sample_id, target_ticker=inp.target_ticker, fields=fields)

    entities = analysis.actual_entities
    fields = {}
    # article_subjects
    if entities:
        fields["article_subjects"] = _make(
            "article_subjects", tuple(entities), "actual_entities", False, None,
            "subjects extracted from original text",
        )
    else:
        fields["article_subjects"] = FieldResult(
            value=None, abstain=True, abstain_reason="no subject identified", evidence=(),
            claim_status=None, reasoning_type=None, uncertainty=None, needs_human_review=None,
            reason="no subject identified",
        )
    # article_event_type
    if analysis.article_event_type is not None:
        fields["article_event_type"] = _make(
            "article_event_type", analysis.article_event_type, "article_event_type",
            False, None, "article event type judged from original text",
        )
    else:
        fields["article_event_type"] = FieldResult(
            value=None, abstain=True, abstain_reason=analysis.uncertain_fields.get("article_event_type", "unable to judge"),
            evidence=(), claim_status=None, reasoning_type=None, uncertainty=None,
            needs_human_review=None, reason="unable to judge article event type",
        )
    # article_risk_category
    if analysis.article_risk_category is not None:
        fields["article_risk_category"] = _make(
            "article_risk_category", analysis.article_risk_category, "article_risk_category",
            False, None, "article risk category judged from original text",
        )
    else:
        fields["article_risk_category"] = FieldResult(
            value=None, abstain=True, abstain_reason=analysis.uncertain_fields.get("article_risk_category", "unable to judge"),
            evidence=(), claim_status=None, reasoning_type=None, uncertainty=None,
            needs_human_review=None, reason="unable to judge article risk category",
        )
    # target_relation：内部 target_relevance 恒非空（unsupported 是负向判断，非弃权）。
    # 但 Codex 契约要求每个非弃权字段至少 1 条逐字证据 span；规则基线在 direct=False 时
    # 不写 field_evidence["target_relevance"]（无逐字引文可指），此时契约字段须字段级弃权
    # （value=None / abstain=True），而非硬造证据。unsupported 仍保留在内部
    # analysis.target_relevance 上（原始规则判断未被改写，也不与弃权等同）。
    tr_evidence = analysis.field_evidence.get("target_relevance", ())
    if tr_evidence:
        fields["target_relation"] = _make(
            "target_relation", analysis.target_relevance, "target_relevance",
            False, None, "target attribution judged from original text",
        )
    else:
        fields["target_relation"] = FieldResult(
            value=None, abstain=True,
            abstain_reason="no verbatim evidence span for target attribution",
            evidence=(), claim_status=None, reasoning_type=None, uncertainty=None,
            needs_human_review=None,
            reason="target attribution has no verbatim evidence span (rule baseline cannot cite the unsupported judgment)",
        )
    # target_impact_direction
    if analysis.target_impact_direction is not None:
        fields["target_impact_direction"] = _make(
            "target_impact_direction", analysis.target_impact_direction, "target_impact_direction",
            False, None, "target impact direction judged from original text",
        )
    else:
        fields["target_impact_direction"] = FieldResult(
            value=None, abstain=True, abstain_reason=analysis.uncertain_fields.get("target_impact_direction", "unable to judge"),
            evidence=(), claim_status=None, reasoning_type=None, uncertainty=None,
            needs_human_review=None, reason="unable to judge target impact direction",
        )

    return AnalysisV2Contract(sample_id=inp.sample_id, target_ticker=inp.target_ticker, fields=fields)


# --------------------------------------------------------------------------- #
# Codex AnalysisV2Contract → internal NewsAnalysisV2
# --------------------------------------------------------------------------- #
def codex_to_internal(
    contract: AnalysisV2Contract,
    inp: CodexInput,
    model_version: str = "",
    prompt_version: str = "",
    analysis_id: str = "",
    generated_at: Optional[pd.Timestamp] = None,
) -> NewsAnalysisV2:
    """把 Codex 契约映射回内部分析（反向，用于兼容现有评分/校验链路）。

    ``target_event_type``/``target_risk_category`` 无 Codex 对应字段，恒为 ``None``
    并写入 uncertain_fields（既定边界，非语义丢失）。
    """
    def _get(name: str) -> FieldResult:
        return contract.field(name)

    def _value(name: str):
        fr = _get(name)
        return None if fr.abstain else fr.value

    def _level(name: str) -> Optional[str]:
        return _get(name).uncertainty

    entities = tuple(_value("article_subjects") or ())
    article_event = _value("article_event_type")
    article_risk = _value("article_risk_category")
    target_relation = _value("target_relation") or "unsupported"
    target_direction = _value("target_impact_direction")

    # 证据：Codex 证据 span → 内部 field_evidence（键=内部输出字段名）。
    evidence_key = {
        "article_subjects": "actual_entities",
        "article_event_type": "article_event_type",
        "article_risk_category": "article_risk_category",
        "target_relation": "target_relevance",
        "target_impact_direction": "target_impact_direction",
    }
    field_evidence: Dict[str, Tuple[str, ...]] = {}
    for name in CODEX_FIELDS:
        spans = tuple(e.text for e in _get(name).evidence if not _get(name).abstain)
        if spans:
            field_evidence[evidence_key[name]] = spans

    # 整条弃权 = 五个字段全部弃权。
    all_abstain = all(_get(name).abstain for name in CODEX_FIELDS)
    if all_abstain:
        reason = _get("article_subjects").abstain_reason or "all fields abstain"
    else:
        reason = ""

    # 不确定度：取五个字段里最小的等级对应的浮点（有判断时保守取高）。
    levels = [lvl for lvl in (_level(n) for n in CODEX_FIELDS) if lvl is not None]
    uncertainty = max((level_to_uncertainty(l) for l in levels), default=1.0)

    uncertain_fields: Dict[str, str] = {}
    if all_abstain:
        # P7B.6B：整条弃权时 article 层与 target_impact 层均为 null，必须逐字段记原因，
        # 否则 NewsAnalysisV2 的「每个 null 判断字段需有 uncertain_fields 原因」不变量被破坏。
        uncertain_fields["article_event_type"] = reason
        uncertain_fields["article_risk_category"] = reason
        uncertain_fields["target_impact_direction"] = reason
    else:
        if _get("article_event_type").abstain:
            uncertain_fields["article_event_type"] = _get("article_event_type").abstain_reason or "abstain"
        if _get("article_risk_category").abstain:
            uncertain_fields["article_risk_category"] = _get("article_risk_category").abstain_reason or "abstain"
        if _get("target_impact_direction").abstain:
            uncertain_fields["target_impact_direction"] = _get("target_impact_direction").abstain_reason or "abstain"
    # 目标层 event/risk 无 Codex 字段 → 恒 null，需原因。
    uncertain_fields["target_event_type"] = "codex contract has no target-level event type"
    uncertain_fields["target_risk_category"] = "codex contract has no target-level risk category"

    evidence_id, article_id = _derive_ids(inp.sample_id)
    generated = ensure_utc(generated_at) if generated_at is not None else ensure_utc(pd.Timestamp.utcnow())
    return NewsAnalysisV2(
        analysis_id=analysis_id or hashlib.sha256(f"a|{inp.sample_id}|{model_version}|{prompt_version}".encode("utf-8")).hexdigest()[:16],
        evidence_id=evidence_id,
        article_id=article_id,
        actual_entities=entities,
        article_event_type=article_event if not all_abstain else None,
        article_risk_category=article_risk if not all_abstain else None,
        target_company=inp.target_ticker,
        target_relevance="unsupported" if all_abstain else target_relation,
        target_event_type=None,
        target_impact_direction=None if all_abstain else target_direction,
        target_risk_category=None,
        field_evidence={} if all_abstain else field_evidence,
        uncertainty=uncertainty,
        abstain=all_abstain,
        abstain_reason=reason,
        uncertain_fields=uncertain_fields,
        feature_as_of=inp.to_evidence().available_at,
        model_version=model_version,
        prompt_version=prompt_version,
        analysis_generated_at=generated,
    )
