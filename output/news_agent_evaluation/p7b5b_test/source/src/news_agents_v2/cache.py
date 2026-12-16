"""P7B.3A — 推理缓存键。

落实 manifest.json 的硬约束：缓存键必须是「完整 payload hash + 模型版本 + 提示词版本
+ 阶段」，**绝不**只按 ``sample_id`` 缓存。原因：Codex v2 的安全控制/扰动案例会复用
同一自然样本的 ``sample_id``，但注入/扰动的标题与摘要不同；若只按 sample_id 缓存，
扰动样本会错误复用控制样本的输出，掩盖注入是否被遵循。

因此 :func:`cache_key` 对完整 payload 做规范化 SHA-256，任何文本级变化（哪怕
sample_id 相同）都会产生不同的键。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional


def full_payload_digest(payload: Dict) -> str:
    """对完整 payload 做规范化序列化后的 SHA-256。"""
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_key(payload: Dict, model_version: str, prompt_version: str, stage: str) -> str:
    """缓存键 = SHA-256(full_payload_digest | model | prompt | stage)。"""
    digest = full_payload_digest(payload)
    joined = "|".join((digest, model_version, prompt_version, stage))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


class InferenceCache:
    """按完整 payload 身份缓存推理结果。``stage`` 例如 first_pass / self_review / audit。"""

    def __init__(self) -> None:
        self._store: Dict[str, Any] = {}

    def get(
        self, payload: Dict, model_version: str, prompt_version: str, stage: str
    ) -> Optional[Any]:
        return self._store.get(cache_key(payload, model_version, prompt_version, stage))

    def put(
        self, payload: Dict, model_version: str, prompt_version: str, stage: str, value: Any
    ) -> None:
        self._store[cache_key(payload, model_version, prompt_version, stage)] = value

    def __contains__(self, key: str) -> bool:
        return key in self._store

    def __len__(self) -> int:
        return len(self._store)
