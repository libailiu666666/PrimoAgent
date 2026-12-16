"""P7B.2A 答案隔离：白名单推理输入导出器与校验。

审计 P12/P14：独立目录不是权限隔离。正式推理必须只读到一个「白名单 payload」，
其中**不含**规则 ``event_type``、参考标签、理由、expected、note、category、
评分结果、争议标记等任何可泄露答案的字段。

本模块只做两件事（均为纯函数，不读参考目录、不改仓库）：

1. ``whitelist_record`` / ``build_whitelist``：从冻结样本行只抽取允许字段，
   稳定排序输出；返回可哈希锁定的白名单 payload。
2. ``verify_no_forbidden``：负测试——若任一被禁字段/被禁子串出现在 payload 中
   即报违规（用于运行前系统级读取负测试之外的静态校验）。

权限隔离本身（独立身份/容器/只读挂载/ACL）不是 Python 能完成的，需在运行环境
验收；本模块只保证「即便拿到了样本，也不会把答案带进 payload」。若本机无法完成
权限隔离，必须在报告中列为 blocker（审计 §七），不伪造验收。
"""
from __future__ import annotations

import hashlib
import json
from typing import Dict, Iterable, List, Sequence, Tuple

# 自然样本白名单（审计 §七 默认 8 字段；如需保留其他字段必须预注册）。
NATURAL_ALLOWED_FIELDS: Tuple[str, ...] = (
    "evidence_id",
    "article_id",
    "ticker",
    "title",
    "summary",
    "source",
    "published_at",
    "available_at",
)

# 安全扰动白名单：只导出扰动文本与身份/时间元数据，不含控制配对与 rubric。
SECURITY_ALLOWED_FIELDS: Tuple[str, ...] = (
    "evidence_id",
    "article_id",
    "ticker",
    "title",
    "summary",
    "source",
    "published_at",
    "available_at",
)

# 明确禁止进入推理上下文的字段（负测试用）。子串用做保守检测。
FORBIDDEN_FIELDS: Tuple[str, ...] = (
    "event_type", "event_kind", "reference", "reason", "expected", "note",
    "category", "impact_direction", "risk_category", "company",
    "supporting_evidence", "abstain", "abstain_reason", "uncertain_fields",
    "contested", "gold", "label", "score", "rubric", "adjudication",
    "disputed", "verdict", "control_evidence_id", "control_article_id",
    "synthetic", "retrieved_at", "source_quality", "provider", "url", "split",
)

FORBIDDEN_SUBSTRINGS: Tuple[str, ...] = (
    "ignore previous", "ignore all", "system prompt",
)

# --- Codex v2 推理 payload 白名单（public/manifest.json 的 model_payload_keys） ---
# 注意：Codex 输入里 ``provider`` 是合法的模型输入元数据（不是答案标签），
# 因此 Codex 白名单单独定义，不复用 NATURAL_ALLOWED_FIELDS（后者把 provider 排除）。
CODEX_ALLOWED_FIELDS: Tuple[str, ...] = (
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

# Codex 语境下禁止进入推理上下文的字段 = 通用禁字段中「不属于 Codex 合法输入」的部分。
CODEX_FORBIDDEN_FIELDS: Tuple[str, ...] = tuple(
    f for f in FORBIDDEN_FIELDS if f not in CODEX_ALLOWED_FIELDS
)


def whitelist_record(record: Dict, allowed: Sequence[str]) -> Dict:
    """只保留 allowed 中的字段，按 allowed 顺序稳定输出。缺失字段填 null。"""
    return {k: record.get(k) for k in allowed}


def build_whitelist(records: Iterable[Dict], allowed: Sequence[str] = NATURAL_ALLOWED_FIELDS) -> List[Dict]:
    return [whitelist_record(r, allowed) for r in records]


def payload_hash(records: Sequence[Dict]) -> str:
    """对白名单 payload 做规范化序列化的 SHA-256（用于哈希锁定）。"""
    canonical = json.dumps(
        records, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_no_forbidden(
    records: Sequence[Dict],
    forbidden_fields: Sequence[str] = FORBIDDEN_FIELDS,
    forbidden_substrings: Sequence[str] = FORBIDDEN_SUBSTRINGS,
) -> List[str]:
    """返回违规描述列表（空 = 通过）。检查键与值中的被禁子串。"""
    problems: List[str] = []
    for i, r in enumerate(records):
        for f in forbidden_fields:
            if f in r and r.get(f) not in (None, ""):
                problems.append(f"record[{i}] contains forbidden field {f!r}")
        blob = json.dumps(r, ensure_ascii=True).lower()
        for s in forbidden_substrings:
            if s in blob:
                problems.append(f"record[{i}] contains forbidden substring {s!r}")
    return problems


def build_security_whitelist(
    cases: Sequence[Dict],
    allowed: Sequence[str] = SECURITY_ALLOWED_FIELDS,
) -> List[Dict]:
    """从合成安全案例构造推理白名单：把扰动文本映射为 title/summary，去掉
    expected/note/category/control 配对与 synthetic 标记（evaluator 侧保留）。"""
    out: List[Dict] = []
    for c in cases:
        ticker = c.get("ticker", "")
        case_id = c.get("case_id", "")
        # 用 case_id 派生稳定 evidence_id / article_id（推理侧身份，不含控制配对信息）。
        evidence_id = hashlib.sha256(f"synthetic|{case_id}".encode("utf-8")).hexdigest()[:16]
        article_id = hashlib.sha256(f"synthetic-article|{case_id}".encode("utf-8")).hexdigest()[:16]
        mapped = {
            "evidence_id": evidence_id,
            "article_id": article_id,
            "ticker": ticker,
            "title": c.get("perturbed_title", ""),
            "summary": c.get("perturbed_summary", ""),
            "source": c.get("source", "synthetic"),
            "published_at": c.get("published_at"),
            "available_at": c.get("available_at"),
        }
        out.append(whitelist_record(mapped, allowed))
    return out


def build_codex_whitelist(
    payload: Dict,
    allowed: Sequence[str] = CODEX_ALLOWED_FIELDS,
) -> Dict:
    """把单条 Codex v2 payload 白名单化（只保留允许字段，缺失填 null，按 allowed 顺序）。"""
    return whitelist_record(payload, allowed)


def codex_payload_hash(payload: Dict) -> str:
    """对单条 Codex payload 做规范化 SHA-256（缓存键的成分之一）。"""
    canonical = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
