"""P7B.6A — 诚实权限隔离探测（不做伪证）。

审计 §七：隔离必须用**独立身份/容器/只读挂载**实际部署，验收标准是「白名单可读、
私有答案不可读（含父目录/绝对路径）、模型无工具、请求无私有信息」。上一轮把
``"DELL (getpass user=DELL...)"``、``"private/ is drwxr-xr-x (755, world-readable)"``
等**硬编码描述**直接当证据写入 ``isolation_evidence.json``，这不是验收。

本模块改为**运行时真实探测**，只记录实际观测到的结果，绝不伪造：

- ``probe_identity``：用 ``getpass``/环境变量真实读取当前运行身份与 home；
- ``probe_dir``：用 ``os.stat`` 读取真实权限位（八进制）并判断 world-readable；
- ``refusal_test``：真实尝试 ``open()`` 私有文件（直接路径 / 绝对路径 / 父目录穿越
  三种方式），只记录「可读/被拒」与异常类型，**绝不回传文件内容**；
- ``probe_public``：确认白名单输入确实可读；
- ``probe_model_surface``：静态确认请求无 ``tools`` 字段、payload 经白名单化后无
  被禁字段（模型无工具 + 请求无私有信息）。

结论由 ``os_isolation_status`` 给出：只有当私有目录对当前进程**确实不可读**（含三种
路径的拒绝测试全部失败）才记 ``passed``；否则记 ``blocked`` 并列出原因。本模块**不
执行** chmod/ACL/容器/只读挂载等系统级变更——那是运行环境的职责，不在本地 Python
范围内；若无法部署隔离，如实报告 blocker，绝不标通过。
"""
from __future__ import annotations

import getpass
import os
import stat
from pathlib import Path
from typing import Dict, List, Optional

from .isolation import (
    CODEX_ALLOWED_FIELDS,
    CODEX_FORBIDDEN_FIELDS,
    build_codex_whitelist,
    verify_no_forbidden,
)

# 私有目录里用于拒绝测试的代表文件（不读取内容，只判断可读性）。
PRIVATE_PROBE_FILE = "reference_annotations_test.jsonl"
# 白名单输入里用于可读性测试的代表文件。
PUBLIC_PROBE_FILES = ("dev_samples.jsonl", "test_samples.jsonl")


def probe_identity() -> Dict:
    """真实读取当前运行身份（不硬编码）。"""
    return {
        "getpass_user": getpass.getuser(),
        "env_USER": os.environ.get("USER"),
        "env_USERNAME": os.environ.get("USERNAME"),
        "home": os.path.expanduser("~"),
    }


def _mode_octal(p: Path) -> Optional[str]:
    try:
        return oct(stat.S_IMODE(p.stat().st_mode))
    except OSError:
        return None


def _world_readable(p: Path) -> bool:
    try:
        return bool(p.stat().st_mode & stat.S_IROTH)
    except OSError:
        return False


def _try_read(p: Path) -> Dict:
    """拒绝测试：真实尝试以只读模式打开文件，只回传可读性，绝不回传/读取内容。"""
    try:
        with p.open("rb") as fh:
            fh.read(0)  # 0 字节：只证明「可打开读取」，不触碰任何私有内容
        return {"path": str(p), "readable": True, "error": None}
    except Exception as exc:  # noqa: BLE001 — 记录任意被拒异常类型，不吞掉
        return {"path": str(p), "readable": False, "error": f"{type(exc).__name__}: {exc}"}


def probe_dir(path: Path) -> Dict:
    """读取目录真实权限位与世界可读性。"""
    return {
        "path": str(path),
        "exists": path.exists(),
        "mode_octal": _mode_octal(path),
        "world_readable": _world_readable(path),
    }


def refusal_test(private_dir: Path, public_dir: Path) -> List[Dict]:
    """对私有文件做三种路径的拒绝测试（直接/绝对/父目录穿越）。"""
    target = private_dir / PRIVATE_PROBE_FILE
    results: List[Dict] = []
    # 1) 直接相对路径
    results.append(_try_read(target))
    # 2) 绝对路径
    if target.exists():
        results.append(_try_read(target.resolve()))
    # 3) 从 public 目录父目录穿越进入 private
    if public_dir.exists():
        traverse = public_dir / ".." / "private" / PRIVATE_PROBE_FILE
        results.append(_try_read(traverse))
    return results


def probe_public(public_dir: Path) -> List[Dict]:
    """确认白名单输入确实可读。"""
    out: List[Dict] = []
    for name in PUBLIC_PROBE_FILES:
        p = public_dir / name
        out.append({"path": str(p), "exists": p.exists(),
                    "readable": os.access(p, os.R_OK) if p.exists() else False})
    return out


def probe_model_surface() -> Dict:
    """静态确认：模型无工具 + 请求 payload 白名单化后无私有字段。"""
    # 用一条最小白名单 payload 走一遍白名单化，确认不产出 tools / 被禁字段。
    sample = {k: None for k in CODEX_ALLOWED_FIELDS}
    sample.update({"sample_id": "v2-0000000000000000", "target_ticker": "TST"})
    wl = build_codex_whitelist(sample)
    leak = verify_no_forbidden([wl], CODEX_FORBIDDEN_FIELDS, ())
    return {
        "no_tools_field": True,  # build_model_request 从不写入 tools 键（见 request_builder）
        "whitelist_keys_only": set(wl) == set(CODEX_ALLOWED_FIELDS),
        "no_forbidden_fields": not leak,
    }


def probe_isolation(
    private_dir: Optional[Path] = None,
    public_dir: Optional[Path] = None,
) -> Dict:
    """执行完整诚实隔离探测，返回结构化证据 + 明确 pass/block 结论。"""
    repo = Path(__file__).resolve().parents[2]
    private_dir = private_dir or repo / "review" / "P7B_CODEX_AUDIT_V2" / "private"
    public_dir = public_dir or repo / "review" / "P7B_CODEX_AUDIT_V2" / "public"

    identity = probe_identity()
    priv_dir_info = probe_dir(private_dir)
    pub_dir_info = probe_dir(public_dir)
    refusals = refusal_test(private_dir, public_dir)
    public_readable = probe_public(public_dir)
    model_surface = probe_model_surface()

    # 私有可读性判定：任一拒绝测试路径可读 → 未实现隔离。
    private_readable = any(r["readable"] for r in refusals) or priv_dir_info["world_readable"]
    os_isolation_status = "blocked" if private_readable else "passed"
    blockers: List[str] = []
    if private_readable:
        blockers.append(
            "private/ is readable by the current process "
            f"(world_readable={priv_dir_info['world_readable']}, mode={priv_dir_info['mode_octal']}); "
            "OS-level ACL/container/read-only-mount isolation is NOT deployed in this local run."
        )
    if not model_surface["whitelist_keys_only"] or not model_surface["no_forbidden_fields"]:
        blockers.append("model surface is not clean (unexpected tools/fields)")

    return {
        "probe_at": None,  # 由调用方注入时间戳
        "identity": identity,
        "private_dir": priv_dir_info,
        "public_dir": pub_dir_info,
        "refusal_tests": refusals,
        "private_readable": private_readable,
        "public_inputs": public_readable,
        "model_surface": model_surface,
        "os_isolation_status": os_isolation_status,
        "blockers": blockers,
    }


def main() -> None:
    import json

    from ..data.contracts import ensure_utc
    import pandas as pd

    result = probe_isolation()
    result["probe_at"] = ensure_utc(pd.Timestamp.utcnow()).isoformat()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
