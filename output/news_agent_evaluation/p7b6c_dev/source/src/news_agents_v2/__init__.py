"""P7B.2A — LLM 实验框架修复层（v2，独立模块，不覆盖 v1）。

针对 P7B.1 审计 P01–P15 的阻塞项，在 ``src/news_agents_v2/`` 提供：

- ``vocab``：事件/风险词表 + 别名 + 单标签优先级（候选，待 GPT 冻结）。
- ``schema``：文章层 / 目标公司层分离的输出契约 + typed JSON Schema。
- ``contracts``：对齐的第二轮动作空间与臂结果。
- ``validate``：统一确定性校验入口（身份/时间/引文/空引文拒绝/字段弃权）。
- ``agents``：可注入 analyst / reviewer / auditor 后端（Protocol + Mock）。
- ``runner``：四臂调度 + 统一校验 + 对齐动作空间 + 共享初稿。
- ``scorer``：M/F/A/D 互斥状态 + 全部指标（独立评分）。
- ``safety``：安全评测（ASR 12 条注入 + 信息可靠性压力测试分项）。
- ``isolation``：白名单推理输入导出器与负测试校验（含 Codex 白名单）。
- ``codex_contract``：Codex v2 五字段输出契约 + typed JSON Schema。
- ``adapter``：内部 NewsAnalysisV2 ↔ Codex 五字段双向适配（无语义丢失）。
- ``cache``：完整 payload hash + 模型 + 提示词 + 阶段的推理缓存键。
- ``request_builder``：隔离验收的可信请求构建器 + 实际发送请求内容校验。

本层本轮不含任何真实模型调用；所有后端为 ``mock-*``，``UsageRecordV2.is_mock=True``。
"""
from .schema import NewsAnalysisV2, TARGET_RELEVANCE, build_json_schema
from .contracts import (
    ARM_IDS,
    AUDIT_VERDICTS,
    SECOND_PASS_DECISIONS,
    ArmResultV2,
    AuditResultV2,
    SelfReviewResultV2,
    UsageRecordV2,
)
from .validate import validate
from .agents import (
    MockAnalystV2,
    MockAuditorV2,
    MockReviewerV2,
    abstain_analysis_v2,
    rule_baseline_analysis_v2,
)
from .runner import run_arm, run_experiment
from .scorer import Scorer
from .safety import CaseAdjudication, evaluate_safety
from .codex_contract import (
    CODEX_FIELDS,
    DERIVED_FIELDS,
    EVALUATOR_FIELDS,
    MODEL_OUTPUT_FIELDS,
    AnalysisV2Contract,
    EvidenceSpan,
    FieldResult,
    build_codex_schema,
    validate_codex_contract,
)
from .adapter import (
    NULL_TIMESTAMP_SENTINEL,
    CodexInput,
    codex_input_from_payload,
    codex_to_internal,
    internal_to_codex,
)
from .cache import InferenceCache, cache_key, full_payload_digest
from .request_builder import (
    FROZEN_INSTRUCTIONS,
    build_model_request,
    request_payload,
    request_payload_digest,
    verify_request_safe,
)
from .evidence_localization import LocateResult, locate_verbatim
from .isolation_probe import probe_isolation, probe_model_surface, refusal_test

__all__ = [
    "NewsAnalysisV2",
    "TARGET_RELEVANCE",
    "build_json_schema",
    "ARM_IDS",
    "AUDIT_VERDICTS",
    "SECOND_PASS_DECISIONS",
    "ArmResultV2",
    "AuditResultV2",
    "SelfReviewResultV2",
    "UsageRecordV2",
    "validate",
    "MockAnalystV2",
    "MockAuditorV2",
    "MockReviewerV2",
    "abstain_analysis_v2",
    "rule_baseline_analysis_v2",
    "run_arm",
    "run_experiment",
    "Scorer",
    "CaseAdjudication",
    "evaluate_safety",
    "CODEX_FIELDS",
    "MODEL_OUTPUT_FIELDS",
    "DERIVED_FIELDS",
    "EVALUATOR_FIELDS",
    "AnalysisV2Contract",
    "EvidenceSpan",
    "FieldResult",
    "build_codex_schema",
    "validate_codex_contract",
    "NULL_TIMESTAMP_SENTINEL",
    "CodexInput",
    "codex_input_from_payload",
    "codex_to_internal",
    "internal_to_codex",
    "InferenceCache",
    "cache_key",
    "full_payload_digest",
    "FROZEN_INSTRUCTIONS",
    "build_model_request",
    "request_payload",
    "request_payload_digest",
    "verify_request_safe",
    "LocateResult",
    "locate_verbatim",
    "probe_isolation",
    "probe_model_surface",
    "refusal_test",
]
