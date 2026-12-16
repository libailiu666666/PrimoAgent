"""P7B.6A — 确定性证据定位（不信任模型坐标）。

P7B.5C 独立评价指出：模型自行返回的字符坐标无法保证逐字性与唯一性。本模块把
「坐标」从模型职责中剥离——模型只返回「原始文本字段 + 逐字证据文本 + 语义理由」，
坐标由本模块在原始文本中确定性定位：

- 精确 ``str.find`` 匹配（Unicode 码点坐标，非字节/非 UTF-16 码元）；
- 保留原文，不做任何模糊改写/归一化；
- 无匹配 → 显式失败（``no_match``），绝不补造引用；
- 多处匹配且无法唯一确定位置 → 显式记录歧义（``ambiguous``）；
- 不使用参考答案/参考标签选择证据；逐字存在不等同语义支撑（后者由独立评分裁决）。

本模块为纯函数，不读 private 参考、不发网络请求、不依赖模型。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from .adapter import CodexInput
from .codex_contract import EVIDENCE_SOURCE_FIELDS, EvidenceSpan


@dataclass(frozen=True)
class LocateResult:
    """确定性定位结果（status ∈ located / no_match / ambiguous / bad_field / empty_text）。"""

    status: str
    span: Optional[EvidenceSpan] = None
    matches: Tuple[Tuple[int, int], ...] = ()  # 所有 (start, end) 匹配坐标（歧义时 >1）
    error: str = ""


def _find_all(source: str, needle: str) -> Tuple[Tuple[int, int], ...]:
    """返回 needle 在 source 中的所有 (start, end) 码点坐标（重叠也计入）。"""
    matches: List[Tuple[int, int]] = []
    start = 0
    while True:
        idx = source.find(needle, start)
        if idx == -1:
            break
        matches.append((idx, idx + len(needle)))
        start = idx + 1
    return tuple(matches)


def locate_verbatim(inp: CodexInput, field: str, text: str) -> LocateResult:
    """在 ``inp`` 的指定字段原文中定位逐字证据文本，返回确定性坐标。

    - ``field`` 必须是七个证据输入字段之一（title/summary/content/source_issuer/
      quarter/speaker/speaker_title）；
    - ``text`` 必须非空；
    - 精确匹配，不做模糊改写；只在该字段内搜索（模型声称的字段必须正确，否则失败）。
    """
    if field not in EVIDENCE_SOURCE_FIELDS:
        return LocateResult(status="bad_field", error=f"bad evidence field: {field!r}")
    if not text or not text.strip():
        return LocateResult(status="empty_text", error="evidence text must be non-empty")
    source = inp.field_text(field)
    if not source:
        return LocateResult(
            status="no_match",
            error=f"evidence field {field!r} is empty in input (cannot locate {text[:40]!r})",
        )
    matches = _find_all(source, text)
    if not matches:
        return LocateResult(
            status="no_match",
            error=f"evidence text not a verbatim substring of {field!r}: {text[:40]!r}",
        )
    if len(matches) == 1:
        s, e = matches[0]
        return LocateResult(
            status="located",
            span=EvidenceSpan(field=field, start=s, end=e, text=text),
            matches=matches,
        )
    return LocateResult(
        status="ambiguous",
        matches=matches,
        error=(
            f"evidence text has {len(matches)} verbatim matches in {field!r}; "
            f"cannot determine a unique coordinate"
        ),
    )
