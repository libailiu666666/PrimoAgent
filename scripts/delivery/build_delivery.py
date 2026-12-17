#!/usr/bin/env python
"""FinSentinel 最终交付打包脚本（Final.2R 修正版）。

组装一个独立交付目录（不覆盖主仓库），包含：
  源码 / 测试 / 统一入口 + 离线演示 / 公开报告（显式白名单）/ 冻结产物小文件 / 技术文档，
并生成 manifest.json 与 SHA256SUMS.txt 保证完整性。

相对 Final.1 的关键修正（对应 Codex 独立验收 B1 阻塞项）：
  1. 公开报告由「整目录复制 + 文件名黑名单」改为「显式文件白名单」，排除 3 份私有评价报告
     （含逐样本评分/参考判据）与上一轮 Codex 验收报告（描述修复前 BLOCKED 状态）。
  2. 排除隔离身份记录 isolation_evidence.json（含用户名/私有路径）。
  3. 复制文本文件时对个人绝对路径与用户名做脱敏（仅作用于公开交付副本，主仓库冻结原件不动）。
  4. docs/reports 仅复制 .md，排除 .docx 对话整理（内部 XML 含个人路径）。

排除（公开交付不含）：.env、私有参考答案/逐样本评分/安全判据、data/（1.7GB 原始数据）、
大体积可复现产物、缓存、raw_responses/final_outputs/journal/audit_actions 等逐条数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = REPO_ROOT.parent / "FinSentinel_Final_Delivery"

# 顶层文件（相对源路径, 目标相对路径）
FILE_COPY = [
    ("finsentinel.py", "finsentinel.py"),
    ("main.py", "main.py"),
    ("backtest.py", "backtest.py"),
    ("run_backtest_quick.py", "run_backtest_quick.py"),
    ("run_batch_backtest.bat", "run_batch_backtest.bat"),
    ("conftest.py", "conftest.py"),
    ("pytest.ini", "pytest.ini"),
    ("requirements.txt", "requirements.txt"),
    (".env.example", ".env.example"),
    ("LICENSE", "LICENSE"),
]

DIR_COPY = [
    ("src", "src"),
    ("scripts", "scripts"),
    ("tests", "tests"),
    ("configs", "configs"),
    ("demo", "demo"),
]

# 公开研究报告白名单（docs/plans → reports/）。经逐份复核：
# 排除 3 份私有评价报告与上一轮 Codex 验收报告；其余为公开阶段报告（含方法/结果，不含逐样本私有内容）。
PUBLIC_REPORTS = [
    "AI_SAFETY_DATA_FEASIBILITY_REPORT.md",
    "AI_SAFETY_EVENT_STUDY_REPORT.md",
    "AI_SAFETY_GOLD_DATASET_REPORT.md",
    "AI_SAFETY_STAGE2_ACCEPTANCE.md",
    "CAUSAL_CREDIT_LEDGER_SPEC.md",
    "GATE2_REPORT.md",
    "GATE3B_FINAL_REPORT.md",
    "NEXT_STEPS.md",
    "PIT_FROZEN_SPEC.md",
    "PIT_GATE1_REPORT.md",
    "PRIMOAGENT_AI_SAFETY_INTEGRATION_PLAN.md",
    "PRIMOAGENT_FINAL_DELIVERY_READINESS.md",
    "PRIMOAGENT_FINAL_SYSTEM_DELIVERY_REPORT.md",
    "PRIMOAGENT_P0_RESTART_AND_FUSION_AUDIT.md",
    "PRIMOAGENT_P1_FUSION_PROTOCOL.md",
    "PRIMOAGENT_P2_DYNAMIC_WEIGHT_REPORT.md",
    "PRIMOAGENT_P3_1_MECHANISM_DIAGNOSTICS.md",
    "PRIMOAGENT_P3_FUSION_EXPERIMENT_REPORT.md",
    "PRIMOAGENT_P4A_SKILL_PERSISTENCE_REPORT.md",
    "PRIMOAGENT_P5A_RISK_OPTIMIZER_REPORT.md",
    "PRIMOAGENT_P5B_RISK_EXPERIMENT_REPORT.md",
    "PRIMOAGENT_P6_SYSTEM_INTEGRATION_REPORT.md",
    "PRIMOAGENT_P7A_NEWS_LLM_FEASIBILITY_REPORT.md",
    "PRIMOAGENT_P7B_2A_FRAMEWORK_REPAIR_REPORT.md",
    "PRIMOAGENT_P7B_3A_FINAL_INTEGRATION_REPORT.md",
    "PRIMOAGENT_P7B_4_EXECUTION_READINESS_REPORT.md",
    "PRIMOAGENT_P7B_5A_DEV_PILOT_REPORT.md",
    "PRIMOAGENT_P7B_5B_FORMAL_EXPERIMENT_REPORT.md",
    "PRIMOAGENT_P7B_6A_AUDIT_LOOP_REPAIR_REPORT.md",
    "PRIMOAGENT_P7B_6B_ISOLATED_EXECUTION_READINESS_REPORT.md",
    "PRIMOAGENT_P7B_6C_DEV_ACCEPTANCE_REPORT.md",
    "PRIMOAGENT_P7B_6D_FAILURE_RECOVERY_REPORT.md",
    "PRIMOAGENT_P7B_6E_PUBLIC_RESEARCH_SUMMARY.md",
    "PRIMOAGENT_P7B_LLM_AGENT_PROTOCOL.md",
    "PRIMOAGENT_RESEARCH_RESULTS_SUMMARY.md",
    "PRIMOAGENT_STAGE_PLAN.md",
    "TWO_MONTH_CODEX_CLAUDE_ROADMAP.md",
    # 本轮修正报告（Final.2R）
    "PRIMOAGENT_FINAL_RELEASE_CORRECTION_REPORT.md",
]

# 明确排除的私有报告（保留主仓库私有原件，不进入公开交付）
EXCLUDED_PRIVATE_REPORTS = [
    "PRIMOAGENT_P7B_6E_FINAL_INDEPENDENT_EVALUATION_REPORT.md",
    "PRIMOAGENT_P7B_5C_INDEPENDENT_EVALUATION_REPORT.md",
    "PRIMOAGENT_P7B_1_CODEX_INDEPENDENT_AUDIT.md",
    "PRIMOAGENT_FINAL_INDEPENDENT_DELIVERY_ACCEPTANCE.md",
]

# 冻结产物小文件（聚合口径，无逐条数据）。已排除 isolation_evidence.json（身份/私有路径记录）。
FROZEN_FILES = [
    # Decision Passport（完整集的小文件）
    "output/decision_passports/v1/schema.json",
    "output/decision_passports/v1/manifest.json",
    "output/decision_passports/v1/validation.json",
    # P3 / P5B 结果
    "output/fusion_experiments/p3_v1/manifest.json",
    "output/fusion_experiments/p3_v1/validation.json",
    "output/fusion_experiments/p3_v1/results.csv",
    "output/risk_experiments/p5b_v1/manifest.json",
    "output/risk_experiments/p5b_v1/validation.json",
    "output/risk_experiments/p5b_v1/results.csv",
    # 各层 manifest（可复现证据）
    "output/aligned_evaluation/v1/manifest.json",
    "output/dynamic_weights/v1/manifest.json",
    "output/credit_ledger/v1/manifest.json",
    "output/regime/manifest.json",
    "output/regime_history/v1/manifest.json",
    "output/expert_states/manifest.json",
    "output/experts/manifest.json",
    "output/gate3b_freeze/v1/manifest.json",
    # LLM 新闻实验聚合证据（无 raw_responses/final_outputs/journal/isolation_evidence）
    "output/news_agent_evaluation/p7b6d_test_retry1/manifest.json",
    "output/news_agent_evaluation/p7b6d_test_retry1/usage.json",
    "output/news_agent_evaluation/p7b6d_test_retry1/engineering_manifest.json",
    "output/news_agent_evaluation/p7b6d_test_retry1/execution_config.json",
    "output/news_agent_evaluation/p7b6d_test_retry1/prompts_manifest.json",
    "output/news_agent_evaluation/p7b6d_test_retry1/source_manifest.json",
]

# 冻结提示词（指令模板，无样本文本/别名）
FROZEN_DIRS = [
    ("output/news_agent_evaluation/p7b6d_test_retry1/prompts", "frozen_artifacts/news_agent_evaluation/p7b6d_test_retry1/prompts"),
]

# 公开报告源目录 → 交付 reports/
REPORT_SRC_DIR = "docs/plans"
REPORT_DST_DIR = "reports"

# 项目历史/数据清单文档
DOC_EXTRA = [
    ("docs/PROJECT_STRUCTURE.md", "docs/PROJECT_STRUCTURE.md"),
]
DOC_DIRS = [
    ("docs/data", "docs/data"),
]

# docs/reports → docs/status（仅 .md，排除 .docx 对话整理）
DOC_STATUS_SRC = "docs/reports"
DOC_STATUS_DST = "docs/status"

# 文本文件扩展名（复制时做个人路径/用户名脱敏；其余按二进制复制）
TEXT_EXTS = {
    ".md", ".json", ".txt", ".yaml", ".yml", ".py", ".csv", ".tsv", ".bat",
    ".example", ".cfg", ".ini", ".toml", ".log",
}

# —— 个人绝对路径/用户名脱敏规则（按顺序，先具体后泛化）——
# 仅作用于公开交付副本；主仓库冻结原件不修改。
_SANITIZE_RULES = [
    (r"\bDELL\b", r"\b<user>\b"),
    (r"C:\Users\DELL\Desktop\primoagent\repo", "<repo>"),
    (r"C:\Users\DELL\Desktop\primoagent\PrimoAgent_Final_Delivery.zip", "<delivery-zip>"),
    (r"C:\Users\DELL\Desktop\primoagent\PrimoAgent_Final_Delivery", "<delivery>"),
    (r"C:\Users\DELL\Desktop\primoagent", "<primoagent>"),
    (r"C:\Users\DELL", "<user-home>"),
    (r"C:/Users/DELL", "<user-home>"),
    ("getpass_user=DELL", "getpass_user=<user>"),
    ("getpass user=DELL", "getpass user=<user>"),
    ("user=DELL", "user=<user>"),
    ("属主 DELL", "属主 <user>"),
    ("libailiu666666", "<github-user>"),
    ("re0721", "<github-user>"),
    ("libailiu", "<user>"),
]

_TOKEN_RE = re.compile(r"\bDELL\b")


def _sanitize_text(text: str) -> str:
    """对文本做个人路径/用户名脱敏（单反斜杠与 JSON 双反斜杠转义形式都处理）。"""
    for old, new in _SANITIZE_RULES:
        text = text.replace(old, new)
        if "\\" in old:
            text = text.replace(old.replace("\\", "\\\\"), new)
    text = _TOKEN_RE.sub("<user>", text)
    return text


def _copy_text_sanitized(src: Path, dst: Path) -> bool:
    """按文本复制并脱敏；返回是否有改动（用于统计）。"""
    raw = src.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        # 非 UTF-8（不应出现）按二进制复制，避免破坏
        dst.write_bytes(raw)
        return False
    new = _sanitize_text(text)
    # 二进制写入，避免 Windows 文本模式把 \n 翻译成 \r\n（保留原换行符）
    dst.write_bytes(new.encode("utf-8"))
    return new != text


def _copy_file(src: Path, dst: Path) -> bool:
    """复制单个文件：文本文件脱敏，二进制原样复制。返回是否有脱敏改动。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() in TEXT_EXTS:
        return _copy_text_sanitized(src, dst)
    shutil.copy2(src, dst)
    return False


def _copytree(src: Path, dst: Path, ignore_names: set[str] | None = None,
              only_exts: set[str] | None = None) -> None:
    ignore = ignore_names or set()
    ignore |= {"__pycache__", ".pytest_cache", ".mypy_cache"}
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob("*"):
        if any(part in ignore for part in item.relative_to(src).parts):
            continue
        if item.is_file() and item.suffix == ".pyc":
            continue
        if item.is_file() and only_exts is not None and item.suffix.lower() not in only_exts:
            continue
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            _copy_file(item, target)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build(dest: Path) -> dict:
    if dest.resolve() == REPO_ROOT.resolve():
        raise RuntimeError("交付目录不得与主仓库相同")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    missing: list[str] = []
    sanitized: list[str] = []

    def copy_file(src_rel: str, dst_rel: str) -> None:
        s = REPO_ROOT / src_rel
        if not s.exists():
            missing.append(src_rel)
            return
        d = dest / dst_rel
        if _copy_file(s, d):
            sanitized.append(dst_rel)
        copied.append(dst_rel)

    # 1. 顶层文件
    for src_rel, dst_rel in FILE_COPY:
        copy_file(src_rel, dst_rel)

    # 2. 目录
    for src_rel, dst_rel in DIR_COPY:
        s = REPO_ROOT / src_rel
        if not s.exists():
            missing.append(src_rel)
            continue
        _copytree(s, dest / dst_rel)

    # 3. 冻结产物小文件 → frozen_artifacts/
    for src_rel in FROZEN_FILES:
        dst_rel = "frozen_artifacts/" + src_rel[len("output/"):]
        copy_file(src_rel, dst_rel)

    # 4. 冻结提示词目录
    for src_rel, dst_rel in FROZEN_DIRS:
        s = REPO_ROOT / src_rel
        if not s.exists():
            missing.append(src_rel)
            continue
        _copytree(s, dest / dst_rel)

    # 5. 公开报告（显式白名单）docs/plans → reports/
    report_dst = dest / REPORT_DST_DIR
    report_dst.mkdir(parents=True, exist_ok=True)
    for name in PUBLIC_REPORTS:
        s = REPO_ROOT / REPORT_SRC_DIR / name
        if not s.exists():
            missing.append(f"{REPORT_SRC_DIR}/{name}")
            continue
        d = report_dst / name
        if _copy_file(s, d):
            sanitized.append(f"{REPORT_DST_DIR}/{name}")
        copied.append(f"{REPORT_DST_DIR}/{name}")

    # 6. 技术文档：docs/final_delivery/*.md（除 README）→ docs/
    for md in sorted((REPO_ROOT / "docs/final_delivery").glob("*.md")):
        if md.name == "README.md":
            continue
        d = dest / "docs" / md.name
        if _copy_file(md, d):
            sanitized.append("docs/" + md.name)
        copied.append("docs/" + md.name)
    #    README（docs/final_delivery/README.md → 根 README.md）
    copy_file("docs/final_delivery/README.md", "README.md")

    # 7. 额外文档
    for src_rel, dst_rel in DOC_EXTRA:
        copy_file(src_rel, dst_rel)
    for src_rel, dst_rel in DOC_DIRS:
        s = REPO_ROOT / src_rel
        if s.exists():
            _copytree(s, dest / dst_rel)
            copied.append(dst_rel + "/")
        else:
            missing.append(src_rel)

    # 8. docs/reports → docs/status（仅 .md，排除 .docx）
    s = REPO_ROOT / DOC_STATUS_SRC
    if s.exists():
        _copytree(s, dest / DOC_STATUS_DST, only_exts={".md"})
        copied.append(DOC_STATUS_DST + "/")
    else:
        missing.append(DOC_STATUS_SRC)

    return {"dest": dest, "copied": copied, "missing": missing, "sanitized": sanitized}


def write_manifest(dest: Path, meta: dict, content_files: int) -> None:
    files = sorted(str(p.relative_to(dest)).replace("\\", "/") for p in dest.rglob("*") if p.is_file())
    # 统一计数口径：n_files = 内容文件 + manifest.json + SHA256SUMS.txt（两个生成文件）。
    # SHA256SUMS.txt 自身不列入哈希清单，故哈希条目 = n_files - 1。
    total_files = content_files + 2
    manifest = {
        "delivery": "finsentinel_final_delivery",
        "version": "1.1",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source_repo": "<repo>",
        "n_files": total_files,
        "content_files": content_files,
        "generated_files": ["manifest.json", "SHA256SUMS.txt"],
        "sha256_entries": total_files - 1,
        "missing_source_files": meta["missing"],
        "report_whitelist": {
            "n_public_reports": len(PUBLIC_REPORTS),
            "excluded_private_reports": EXCLUDED_PRIVATE_REPORTS,
            "note": "公开报告采用显式白名单；私有评价报告与上一轮验收报告仅保留主仓库私有原件。",
        },
        "sanitization": {
            "applied_to": meta.get("sanitized", []),
            "note": "个人绝对路径与用户名已脱敏为 <repo>/<user-home>/<user>/<github-user> 占位符；仅作用于公开交付副本。",
        },
        "excluded": [
            ".env", "review/*/private/", "review/P7B_CODEX_FORMAL_EVALUATION/",
            "review/P7B_GPT_REVIEW/", "data/", "output/cache/", "output/data/",
            "output/yfcache/", "output/logs/", "大体积可复现产物（passports 76M / equity+fills+decision_logs+figures）",
            "raw_responses.jsonl / final_outputs.jsonl / journal.jsonl / audit_actions.jsonl（逐条数据）",
            "isolation_evidence.json（身份/私有路径记录）",
            "docs/reports/*.docx（对话整理，内部 XML 含个人路径）",
        ] + EXCLUDED_PRIVATE_REPORTS,
        "frozen_llm_results": {
            "strict_correct_completion": {"N0": "0/48", "N1": "15/48", "N2": "13/48", "N3": "15/48"},
            "n3_minus_n2_pp": 4.17,
            "mcnemar_p": 0.5,
            "conclusion": "未确证独立审计优于自审",
        },
        "note": "本交付为系统集成/打包/验收（Final.2R 发布修正），不启动新实验、不修改冻结结果；" +
                "0.56783 美元为保守预算占用非真实账单。",
    }
    with (dest / "manifest.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False, indent=2))


def write_sha256sums(dest: Path) -> None:
    files = sorted(p for p in dest.rglob("*") if p.is_file() and p != dest / "SHA256SUMS.txt")
    lines = []
    for p in files:
        rel = p.relative_to(dest).as_posix()
        lines.append(f"{_sha256(p)}  {rel}")
    with (dest / "SHA256SUMS.txt").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


def create_zip(dest: Path, zip_path: Path) -> int:
    """把交付目录打包为 ZIP（顶层含 FinSentinel_Final_Delivery/ 目录前缀，正斜杠路径，UTF-8 文件名）。"""
    if zip_path.exists():
        zip_path.unlink()
    n = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(dest.rglob("*")):
            if not p.is_file():
                continue
            arc = f"{dest.name}/{p.relative_to(dest).as_posix()}"
            zf.write(p, arc)
            n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description="FinSentinel 最终交付打包（Final.2R）")
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--no-checksums", action="store_true")
    ap.add_argument("--zip", action="store_true", help="同时生成 ZIP（同目录同名 .zip）")
    args = ap.parse_args()

    dest = Path(args.output)
    meta = build(dest)
    content_files = len([p for p in dest.rglob("*") if p.is_file()])
    write_manifest(dest, meta, content_files=content_files)
    if not args.no_checksums:
        write_sha256sums(dest)

    n_files = len([p for p in dest.rglob("*") if p.is_file()])
    sha_entries = n_files - 1
    print(f"交付目录：{dest}")
    print(f"文件总数：{n_files}（内容 {content_files} + manifest + SHA256SUMS）")
    print(f"哈希条目：{sha_entries}")
    print(f"公开报告数：{len(PUBLIC_REPORTS)}（排除私有 {len(EXCLUDED_PRIVATE_REPORTS)} 份）")
    print(f"已脱敏文件数：{len(meta.get('sanitized', []))}")
    if meta["missing"]:
        print(f"[警告] 缺失源文件 {len(meta['missing'])} 个：")
        for m in meta["missing"]:
            print(f"  - {m}")
    else:
        print("全部白名单源文件复制成功，无缺失。")
    print(f"manifest.json + SHA256SUMS.txt 已生成。")

    if args.zip:
        zip_path = dest.with_suffix(".zip")
        zipped = create_zip(dest, zip_path)
        size = zip_path.stat().st_size
        print(f"ZIP：{zip_path}（{zipped} 文件，{size} 字节，SHA-256 {_sha256(zip_path)}）")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
