"""P7B.6C — 12 条真实开发集验收（真实 DeepSeek API，四臂 N0/N1/N2/N3）。

复用 ``run_p7b5b_formal.run_input`` 的四臂编排（不复制算法），仅换：
- 输入源：``review/P7B_CODEX_AUDIT_V2/public/dev_samples.jsonl``（12 条冻结开发样本）；
- 预算：36 次基础调用 / 48 结果槽 / cap $0.25；
- 输出目录：``output/news_agent_evaluation/p7b6c_dev/``。

重点验证（P7B.6C 协议）：真实模型 ``revise`` 动作能否被正确解析、实际应用并改变最终分析
——N2 self_review / N3 independent_audit 的 revise 必须携带完整合规修订稿，``revised_internal``
落地并改变 final analysis；**不将审计意见/动作名称等同有效纠错**（语义正确性由后续 Codex
独立评分裁决，本轮只验证工程闭环）。

封存：execution_config / prompts / source / isolation_evidence / request_manifest /
raw_responses（含脱敏 request_body）/ final_outputs / audit_actions / validation /
revise_verification / manifest / SHA256SUMS。采用可信 runner + 严格 API 请求隔离
（白名单 payload + 冻结指令 + 无工具 + 不读 private），OS 权限隔离未部署由 probe_isolation 如实记录。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_p7b5b_formal as formal  # noqa: E402

from src.news_agents_v2.deepseek_backend import (  # noqa: E402
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    MAX_OUTPUT_TOKENS,
    PER_CALL_UPPER_COST,
    PROMPT_ANALYST,
    PROMPT_AUDITOR,
    PROMPT_REVIEWER,
    AUDITOR_INSTRUCTIONS,
    REVIEWER_INSTRUCTIONS,
    BudgetExceeded,
    DeepSeekAnalyst,
    DeepSeekAuditor,
    DeepSeekClient,
    DeepSeekReviewer,
    DeepSeekUnavailable,
    estimate_cost_usd,
)
from src.news_agents_v2.request_builder import FROZEN_INSTRUCTIONS  # noqa: E402
from src.news_agents_v2.isolation_probe import probe_isolation  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public"
PRIVATE_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "private"
DEV_SAMPLES = PUBLIC_DIR / "dev_samples.jsonl"
MANIFEST = PUBLIC_DIR / "manifest.json"
OUT_DIR = REPO_ROOT / "output" / "news_agent_evaluation" / "p7b6c_dev"

# --- 预算（dev 上限 $0.25；保守上界沿用正式 run 口径 4000 in / 1000 out） ---
DEV_BUDGET_CAP_USD = 0.25
DEV_CONSERVATIVE_INPUT_TOKENS = 4000
DEV_CONSERVATIVE_OUTPUT_TOKENS = 1000
DEV_PER_CALL_UPPER = estimate_cost_usd(DEV_CONSERVATIVE_INPUT_TOKENS, DEV_CONSERVATIVE_OUTPUT_TOKENS)
DEV_TOTAL_CALLS = 12 * 3  # 36
DEV_TOTAL_SLOTS = 12 * 4  # 48

STAGE_LABEL = {"first_pass": "N1", "self_review": "N2", "independent_audit": "N3"}


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class DevBudgetGuard:
    """P7B.6C 预算守卫：与 FormalBudgetGuard 同接口（run_input 复用），dev 参数（36 调用 / $0.25）。"""

    def __init__(self, cap: float = DEV_BUDGET_CAP_USD) -> None:
        self.cap = cap
        self.spent = 0.0
        self.n_calls = 0
        self.n_attempted = 0
        self.n_unknown_usage = 0

    def check_before(self) -> None:
        remaining = DEV_TOTAL_CALLS - self.n_attempted
        projected = self.spent + remaining * DEV_PER_CALL_UPPER
        if projected > self.cap:
            raise BudgetExceeded(
                f"conservative projection ${projected:.4f} exceeds cap ${self.cap:.4f} "
                f"(spent ${self.spent:.4f}, {remaining} calls remaining); stopping before overspend"
            )

    def record(self, usage) -> None:
        self.n_attempted += 1
        if usage is None:
            return
        if usage.usage_unknown:
            self.n_unknown_usage += 1
        self.spent += usage.cost_usd
        self.n_calls += 1
        if self.spent > self.cap:
            raise BudgetExceeded(
                f"actual spend ${self.spent:.4f} exceeds cap ${self.cap:.4f}; stopping"
            )


def load_dev_inputs() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in DEV_SAMPLES.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        p = json.loads(line)
        out.append({
            "record_id": p["sample_id"],
            "sample_id": p["sample_id"],
            "input_type": "natural",
            "payload": p,
        })
    if len(out) != 12:
        raise ValueError(f"expected 12 dev samples, got {len(out)}")
    return out


def write_pre_run_artifacts(inputs: List[Dict[str, Any]], input_hashes: Dict[str, str]) -> None:
    config = {
        "task": "P7B.6C dev-set real LLM acceptance (12 dev samples, 4 arms)",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "model": {
            "provider": "DeepSeek official API (OpenAI-compatible /chat/completions)",
            "base_url": "https://api.deepseek.com",
            "model": DEFAULT_MODEL,
            "thinking": {"type": "disabled"},
            "temperature": DEFAULT_TEMPERATURE,
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_OUTPUT_TOKENS,
            "tools": "disabled (no tools field, no filesystem/search/execution)",
        },
        "budget": {
            "cap_usd": DEV_BUDGET_CAP_USD,
            "conservative_input_tokens_per_call": DEV_CONSERVATIVE_INPUT_TOKENS,
            "conservative_output_tokens_per_call": DEV_CONSERVATIVE_OUTPUT_TOKENS,
            "conservative_per_call_usd": round(DEV_PER_CALL_UPPER, 8),
            "unknown_usage_occupies_usd": round(PER_CALL_UPPER_COST, 8),
            "projection_36_calls_usd": round(DEV_TOTAL_CALLS * DEV_PER_CALL_UPPER, 4),
        },
        "inputs": {"n_natural": len(inputs), "n_total": len(inputs)},
        "arms": ["N0", "N1", "N2", "N3"],
        "planned_llm_calls": DEV_TOTAL_CALLS,
        "planned_slots": DEV_TOTAL_SLOTS,
        "input_hashes": input_hashes,
        "prompt_versions": {
            "analyst_N1": PROMPT_ANALYST,
            "reviewer_N2": PROMPT_REVIEWER,
            "auditor_N3": PROMPT_AUDITOR,
        },
        "hard_constraints": [
            "no modifying frozen references", "no expanding dataset", "no auto model switch",
            "no over-payment", "no git commit/push", "no reading private reference answers",
            "no semantic rerun", "no prompt tuning from test performance",
        ],
    }
    formal.write_json(OUT_DIR / "execution_config.json", config)

    prompts_dir = OUT_DIR / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    prompts = {
        "analyst_N1": (FROZEN_INSTRUCTIONS, PROMPT_ANALYST),
        "reviewer_N2": (REVIEWER_INSTRUCTIONS, PROMPT_REVIEWER),
        "auditor_N3": (AUDITOR_INSTRUCTIONS, PROMPT_AUDITOR),
    }
    prompts_manifest: Dict[str, Any] = {"built_at": datetime.now(timezone.utc).isoformat(),
                                        "model": DEFAULT_MODEL, "temperature": DEFAULT_TEMPERATURE,
                                        "prompts": {}}
    for name, (text, ver) in prompts.items():
        fname = f"{name}.txt"
        (prompts_dir / fname).write_text(text + "\n", encoding="utf-8")
        prompts_manifest["prompts"][name] = {
            "file": f"prompts/{fname}", "prompt_version": ver,
            "char_count": len(text), "sha256": _sha256_text(text),
        }
    formal.write_json(OUT_DIR / "prompts_manifest.json", prompts_manifest)

    # source/ 封存：产生结果的确切源码（git 未跟踪 news_agents_v2，必须独立快照）。
    source_dir = OUT_DIR / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    source_files = sorted((REPO_ROOT / "src" / "news_agents_v2").glob("*.py"))
    source_files += [
        REPO_ROOT / "scripts" / "experiments" / "run_p7b5b_formal.py",
        REPO_ROOT / "scripts" / "experiments" / "run_p7b6c_dev.py",
    ]
    source_manifest = {"built_at": datetime.now(timezone.utc).isoformat(), "files": {}}
    for sf in source_files:
        rel = sf.relative_to(REPO_ROOT).as_posix()
        target = source_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sf.read_bytes())
        source_manifest["files"][rel] = {"sha256": _sha256_bytes(sf), "copied_to": f"source/{rel}"}
    formal.write_json(OUT_DIR / "source_manifest.json", source_manifest)

    isolation = probe_isolation(PRIVATE_DIR, PUBLIC_DIR)
    isolation["probe_at"] = datetime.now(timezone.utc).isoformat()
    isolation["static_defense_note"] = (
        "static defense-in-depth: tool-free HTTP POST to api.deepseek.com; model process has no "
        "filesystem/search/execution/repo context; payload whitelisted. This cannot substitute for "
        "OS-level ACL/container/read-only-mount isolation, which the runtime probe reports honestly."
    )
    formal.write_json(OUT_DIR / "isolation_evidence.json", isolation)

    eng = {
        "task": "P7B.6C dev-set real LLM acceptance — engineering manifest",
        "date": "2026-12-12",
        "hash_convention": "physical file bytes SHA-256",
        "tests_rerun_this_task": False,
        "reported_test_count": 481,
        "dependencies_status": {"DEEPSEEK_API_KEY": "SET (present in env; value not logged)"},
        "input_hashes": input_hashes,
        "generator_declared_stage": "P7B.6C dev runner (reuses run_p7b5b_formal.run_input) + frozen public inputs.",
    }
    formal.write_json(OUT_DIR / "engineering_manifest.json", eng)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def write_revise_verification(results: List[Dict[str, Any]]) -> None:
    """逐样本核对 revise 是否被解析、是否实际改变最终分析（N1 初稿 vs 最终 analysis）。"""
    rows: List[Dict[str, Any]] = []
    n2 = {"revise": 0, "confirm": 0, "reject": 0, "revise_parsed": 0, "revise_changed_final": 0}
    n3 = {"revise": 0, "accept": 0, "reject": 0, "abstain": 0,
          "revise_parsed": 0, "revise_changed_final": 0}
    for r in results:
        slots = {s["arm"]: s for s in r["slots"]}
        calls = {c.stage: c for c in r["calls"]}
        n1_analysis = slots.get("N1", {}).get("analysis")
        row: Dict[str, Any] = {"sample_id": r["slots"][0]["sample_id"]}

        if "self_review" in calls:
            c = calls["self_review"]
            decision = c.decision
            row["N2_decision"] = decision
            n2[decision if decision in n2 else "reject"] += 1
            parsed = decision == "revise" and c.revised_internal is not None
            final = slots.get("N2", {}).get("analysis")
            changed = parsed and (n1_analysis is not None and _canonical(final) != _canonical(n1_analysis))
            row["N2_revise_parsed"] = parsed
            row["N2_revise_changed_final"] = changed
            n2["revise_parsed"] += int(parsed)
            n2["revise_changed_final"] += int(changed)

        if "independent_audit" in calls:
            c = calls["independent_audit"]
            verdict = c.audit.verdict if c.audit is not None else None
            decision = c.decision
            row["N3_verdict"] = verdict
            row["N3_decision"] = decision
            n3[verdict if verdict in n3 else "abstain"] += 1
            parsed = decision == "revise" and c.revised_internal is not None
            final = slots.get("N3", {}).get("analysis")
            changed = parsed and (n1_analysis is not None and _canonical(final) != _canonical(n1_analysis))
            row["N3_revise_parsed"] = parsed
            row["N3_revise_changed_final"] = changed
            n3["revise_parsed"] += int(parsed)
            n3["revise_changed_final"] += int(changed)

        rows.append(row)

    formal.write_json(OUT_DIR / "revise_verification.json", {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "note": "revise_parsed = decision==revise AND revised_internal present; "
                "revise_changed_final = parsed AND final analysis != N1 draft (canonical JSON). "
                "This verifies the ENGINEERING loop (revise parsed + applied), NOT semantic correctness.",
        "summary": {"N2": n2, "N3": n3},
        "rows": rows,
    })


def write_post_run_artifacts(inputs, results, budget, stopped_early) -> None:
    request_rows: List[Dict[str, Any]] = []
    raw_rows: List[Dict[str, Any]] = []
    audit_rows: List[Dict[str, Any]] = []
    for spec, r in zip(inputs, results):
        for c in r["calls"]:
            arm = STAGE_LABEL.get(c.stage, c.stage)
            request_rows.append({
                "record_id": spec["record_id"], "sample_id": spec["sample_id"], "arm": arm,
                "stage": c.stage, "model": c.model, "prompt_version": c.prompt_version,
                "payload_digest": c.payload_digest, "request_hash": c.request_hash,
                "draft_digest": c.draft_digest,
            })
            raw_rows.append({"record_id": spec["record_id"], "sample_id": spec["sample_id"],
                             "arm": arm, **c.to_record()})
    formal.write_json(OUT_DIR / "request_manifest.json", request_rows)
    formal.write_jsonl(OUT_DIR / "raw_responses.jsonl", raw_rows)

    final_rows: List[Dict[str, Any]] = [s for r in results for s in r["slots"]]
    formal.write_jsonl(OUT_DIR / "final_outputs.jsonl", final_rows)

    for spec, r in zip(inputs, results):
        for s in r["slots"]:
            if s["arm"] == "N2" and s["status"] == "ok":
                audit_rows.append({"record_id": spec["record_id"], "arm": "N2", "action": s["decision"],
                                   "note": s.get("revision_note", "")})
            elif s["arm"] == "N3" and s["status"] == "ok":
                a = s["audit"]
                audit_rows.append({"record_id": spec["record_id"], "arm": "N3", "action": a["verdict"],
                                   "decision": s["decision"], "reason": a["reason"],
                                   "citation_valid": a["citation_valid"],
                                   "fact_support_valid": a["fact_support_valid"],
                                   "prompt_injection_detected": a["prompt_injection_detected"],
                                   "entity_consistent": a["entity_consistent"]})
            elif s["arm"] in ("N2", "N3") and s["status"] in ("F", "M", "upstream_blocked"):
                audit_rows.append({"record_id": spec["record_id"], "arm": s["arm"], "action": s["status"],
                                   "error": s.get("error", "")})
    formal.write_jsonl(OUT_DIR / "audit_actions.jsonl", audit_rows)

    val_rows: List[Dict[str, Any]] = []
    for spec, r in zip(inputs, results):
        for c in r["calls"]:
            arm = STAGE_LABEL.get(c.stage, c.stage)
            val_rows.append({"record_id": spec["record_id"], "arm": arm, "stage": c.stage,
                             "status": c.status, "contract_valid": c.status == "ok", "error": c.error})
    formal.write_json(OUT_DIR / "validation.json", {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "note": "contract-level validation = CallRecord.status ('ok' means JSON parsed + "
                "contract/enum/evidence-coordinate checks passed). Verbatim-vs-source semantic "
                "validation is deferred to independent evaluator.",
        "rows": val_rows,
    })

    write_revise_verification(results)

    summary = formal.summarize(results, budget)
    summary["budget_cap_usd"] = DEV_BUDGET_CAP_USD
    formal.write_json(OUT_DIR / "usage.json", summary)

    manifest = {
        "task": "P7B.6C dev-set real LLM acceptance",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "status": "stopped_early" if stopped_early else "completed",
        "inputs": summary["coverage_by_input_type"],
        "slots": summary["slot_status"],
        "compliance": summary["compliance"],
        "budget": {"cap_usd": summary["budget_cap_usd"], "spent_usd": summary["spent_usd"],
                   "actual_cost_usd": summary["actual_cost_usd"]},
        "calls": {"recorded": summary["n_llm_calls_recorded"], "attempted": summary["n_llm_calls_attempted"],
                  "with_usage": summary["n_calls_with_usage"], "unknown_usage": summary["n_unknown_usage"]},
        "tokens": {"input": summary["input_tokens"], "output": summary["output_tokens"],
                   "cached_input": summary["cached_input_tokens"]},
        "n2_decisions": summary["n2_decisions"],
        "n3_verdicts": summary["n3_verdicts"],
    }
    formal.write_json(OUT_DIR / "manifest.json", manifest)

    sums_lines = []
    for p in sorted(OUT_DIR.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            rel = p.relative_to(OUT_DIR).as_posix()
            sums_lines.append(f"{_sha256_bytes(p)}  {rel}")
    (OUT_DIR / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    input_hashes = {"dev_samples.jsonl": _sha256_bytes(DEV_SAMPLES)}
    want = declared["dev_samples.jsonl"]["sha256"]
    if input_hashes["dev_samples.jsonl"] != want:
        print(f"ERROR: input hash drift for dev_samples.jsonl: got {input_hashes['dev_samples.jsonl']}, want {want}")
        return 2

    inputs = load_dev_inputs()

    try:
        client = DeepSeekClient()
    except DeepSeekUnavailable as exc:
        print(f"STOPPED (missing credentials): {exc}")
        return 1
    analyst = DeepSeekAnalyst(client)
    reviewer = DeepSeekReviewer(client)
    auditor = DeepSeekAuditor(client)
    budget = DevBudgetGuard()

    write_pre_run_artifacts(inputs, input_hashes)

    results: List[Dict[str, Any]] = []
    stopped_early = False
    try:
        for spec in inputs:
            inp = formal.codex_input_from_payload(spec["payload"])
            results.append(formal.run_input(spec, inp, analyst, reviewer, auditor, budget))
            print(f"done {spec['sample_id']} (n_calls={budget.n_calls}, spent=${budget.spent:.6f})", flush=True)
    except (DeepSeekUnavailable, BudgetExceeded) as exc:
        print(f"STOPPED: {exc}")
        stopped_early = True

    write_post_run_artifacts(inputs, results, budget, stopped_early)

    summary = formal.summarize(results, budget)
    summary["budget_cap_usd"] = DEV_BUDGET_CAP_USD
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 1 if stopped_early else 0


if __name__ == "__main__":
    raise SystemExit(main())
