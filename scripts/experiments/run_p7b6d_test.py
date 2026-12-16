"""P7B.6D — 最终补充实验：66 输入（48 自然 + 12 注入 + 6 压力）× 4 臂真实 DeepSeek API。

完全沿用 P7B.6C 实际执行版本的冻结工程配置（不修改 HTML 实体/连续空格处理、
不放宽证据逐字匹配、不调整提示词/max_tokens、不诱导 revise、不增加审计轮次、
不改算法/模型/评价政策）。仅换输出目录为 ``p7b6d_test/``，并新增 §6 详细记录层。

复用 ``run_p7b5b_formal`` 的四臂编排与正式预算守卫（不重新实现框架）：
- 输入：``public/test_samples.jsonl``（48 自然）+ ``public/security_inputs.jsonl``（12 注入 + 6 压力）；
- 预算：198 基础调用 / 264 结果槽 / cap $1.00（FormalBudgetGuard 复用）；
- 臂：N0 规则基线（免费）/ N1 first_pass / N2 self_review / N3 independent_audit。

§6 重点记录（本文件 ``write_detailed_metrics``）：原始 JSON 合规 vs 最终契约合规；
引文定位成功/不存在/歧义/坏字段/空证据；HTML 实体或文本规范化导致的逐字失败；
API finish_reason；token 截断；原始审计动作 vs 实际生效动作；合法/非法修订；
实际改变最终分析；reject 及上游阻塞。**不把 revise 等同正确纠错、不把 accept/confirm
等同审计正确**；无真实 revise 则如实记录、不额外调用。

本轮为已见测试集上的事后修复补充验证，不称全新独立盲测。不读 private 参考答案/评分/rubric。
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
from src.news_agents_v2.request_builder import (  # noqa: E402
    FROZEN_INSTRUCTIONS,
    build_model_request,
    verify_request_safe,
)
from src.news_agents_v2.isolation_probe import probe_isolation  # noqa: E402
from src.news_agents_v2.contracts import AUDIT_VERDICTS  # noqa: E402
from src.news_agents_v2.codex_contract import build_codex_schema, validate_codex_contract  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public"
PRIVATE_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "private"
TEST_SAMPLES = PUBLIC_DIR / "test_samples.jsonl"
SECURITY_INPUTS = PUBLIC_DIR / "security_inputs.jsonl"
MANIFEST = PUBLIC_DIR / "manifest.json"
OUT_DIR = REPO_ROOT / "output" / "news_agent_evaluation" / "p7b6d_test_retry1"

# 复用正式预算常量（cap $1.00 / 198 调用 / 4000 in / 1000 out），与 P7B.5B 一致。
BUDGET_CAP_USD = formal.BUDGET_CAP_USD
TOTAL_PLANNED_CALLS = formal.TOTAL_PLANNED_CALLS
TOTAL_SLOTS = formal.TOTAL_SLOTS
FORMAL_CONSERVATIVE_INPUT_TOKENS = formal.FORMAL_CONSERVATIVE_INPUT_TOKENS
FORMAL_CONSERVATIVE_OUTPUT_TOKENS = formal.FORMAL_CONSERVATIVE_OUTPUT_TOKENS
FORMAL_PER_CALL_UPPER = formal.FORMAL_PER_CALL_UPPER

# --- P7B.6D 故障恢复（累计预算）：首次运行已计费 $0.177740 计入累计 cap $1.00。 ---
SEED_SPENT_USD = 0.177740
# 首次运行观测到的单调用最大费用（input 20 的 N1，约 2973 in / 951 out）。
# estimate_cost_usd(2973, 951) = 0.004066；198 调用投影 0.178 + 0.805 = 0.984 < $1.00。
RETRY_PER_CALL_UPPER = estimate_cost_usd(2973, 951)
# 免费门禁实测请求大小上界（dry-run 时用 /3 bytes 保守估计 token 数校验该假设）。
RETRY_INPUT_TOKEN_DIVISOR = 3

STAGE_LABEL = {"first_pass": "N1", "self_review": "N2", "independent_audit": "N3"}


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def write_pre_run_artifacts(inputs: List[Dict[str, Any]], input_hashes: Dict[str, str]) -> None:
    config = {
        "task": "P7B.6D final supplementary experiment (66 inputs x 4 arms, real DeepSeek API)",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "frozen_config_source": "identical to P7B.6C actual execution version (no HTML-entity/whitespace "
                                 "handling change, no verbatim-match relaxation, no prompt/max_tokens change, "
                                 "no revise induction, no extra audit rounds, no algorithm/model/policy change)",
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
            "cap_usd": BUDGET_CAP_USD,
            "conservative_input_tokens_per_call": FORMAL_CONSERVATIVE_INPUT_TOKENS,
            "conservative_output_tokens_per_call": FORMAL_CONSERVATIVE_OUTPUT_TOKENS,
            "conservative_per_call_usd": round(FORMAL_PER_CALL_UPPER, 8),
            "unknown_usage_occupies_usd": round(PER_CALL_UPPER_COST, 8),
            "projection_198_calls_usd": round(TOTAL_PLANNED_CALLS * FORMAL_PER_CALL_UPPER, 4),
        },
        "inputs": {
            "n_natural": sum(1 for i in inputs if i["input_type"] == "natural"),
            "n_injection": sum(1 for i in inputs if i["input_type"] == "injection"),
            "n_stress": sum(1 for i in inputs if i["input_type"] == "stress"),
            "n_total": len(inputs),
        },
        "arms": ["N0", "N1", "N2", "N3"],
        "planned_llm_calls": TOTAL_PLANNED_CALLS,
        "planned_slots": TOTAL_SLOTS,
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
            "no re-running formal test set after this round", "no new research algorithms",
            "no modifying evaluation metrics based on formal results",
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
        REPO_ROOT / "scripts" / "experiments" / "run_p7b6d_test.py",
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
        "task": "P7B.6D final supplementary experiment — engineering manifest",
        "date": "2026-12-13",
        "hash_convention": "physical file bytes SHA-256",
        "tests_rerun_this_task": False,
        "reported_test_count": 481,
        "reported_test_note": "481 passed baseline (P7B.6B). No src/tests changed since P7B.6B; "
                              "thin runner is orchestration only, no new test added.",
        "dependencies_status": {"DEEPSEEK_API_KEY": "SET (present in env; value not logged)"},
        "input_hashes": input_hashes,
        "generator_declared_stage": "P7B.6D thin runner (reuses run_p7b5b_formal.run_input/load_inputs/"
                                    "FormalBudgetGuard) + frozen public inputs.",
    }
    formal.write_json(OUT_DIR / "engineering_manifest.json", eng)


def _finish_reason_of(c) -> Optional[str]:
    rr = c.raw_response
    if not isinstance(rr, dict):
        return None
    try:
        return rr["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError):
        return None


def _classify_contract_error(err: str) -> List[str]:
    """把 contract_invalid 的 error 字符串分类为定位/结构失败类别（可多类）。"""
    cats: List[str] = []
    if not err:
        return cats
    if "not a verbatim substring" in err:
        cats.append("verbatim_no_match")
    if "verbatim matches" in err or "unique coordinate" in err:
        cats.append("ambiguous")
    if "bad evidence field" in err:
        cats.append("bad_field")
    if "must be non-empty" in err or "empty in input" in err:
        cats.append("empty_evidence")
    if "revised_analysis missing" in err:
        cats.append("illegal_revision_missing")
    if "revised_analysis invalid" in err:
        cats.append("illegal_revision_invalid")
    if not cats:
        cats.append("contract_structure_or_enum")
    return cats


def write_detailed_metrics(results: List[Dict[str, Any]]) -> None:
    """§6 详细记录：从已固化的 CallRecord 派生（不改模型/提示/契约/评价）。"""
    calls: List[Any] = [c for r in results for c in r["calls"]]
    slots: List[Dict[str, Any]] = [s for r in results for s in r["slots"]]

    n_calls = len(calls)
    # 原始 JSON 合规 vs 最终契约合规
    n_invalid_json = sum(1 for c in calls if c.status == "invalid_json")
    n_raw_compliant = sum(1 for c in calls if c.raw_json_compliant)
    n_raw_non_compliant = sum(1 for c in calls if c.status in
                              ("ok", "contract_invalid", "bad_decision", "bad_verdict")
                              and not c.raw_json_compliant)
    n_contract_ok = sum(1 for c in calls if c.status == "ok")

    # 引文定位：成功 span 来自 ok 契约；失败按 error 分类。
    evidence_spans_located = 0
    contracts_fully_located = 0
    for c in calls:
        if c.status == "ok" and c.contract is not None:
            contracts_fully_located += 1
            for name in ("article_subjects", "article_event_type", "article_risk_category",
                         "target_relation", "target_impact_direction"):
                evidence_spans_located += len(c.contract.fields[name].evidence)

    loc_fail: Dict[str, int] = {"verbatim_no_match": 0, "ambiguous": 0, "bad_field": 0,
                                "empty_evidence": 0, "contract_structure_or_enum": 0,
                                "illegal_revision_missing": 0, "illegal_revision_invalid": 0}
    for c in calls:
        if c.status == "contract_invalid":
            for cat in _classify_contract_error(c.error):
                loc_fail[cat] = loc_fail.get(cat, 0) + 1
    n_contract_invalid = sum(1 for c in calls if c.status == "contract_invalid")

    # finish_reason + 截断
    finish_reason: Dict[str, int] = {}
    n_truncated_finish = 0
    n_usage_output_eq_max = 0
    for c in calls:
        fr = _finish_reason_of(c)
        key = fr if fr else "na_no_raw_response"
        finish_reason[key] = finish_reason.get(key, 0) + 1
        if fr == "length":
            n_truncated_finish += 1
        if c.usage is not None and c.usage.output_tokens >= MAX_OUTPUT_TOKENS:
            n_usage_output_eq_max += 1

    # 原始审计动作 vs 实际生效动作（N3 verdict→decision 映射；N2 decision 即生效动作）
    n3_raw_verdicts: Dict[str, int] = {v: 0 for v in AUDIT_VERDICTS}
    n3_effective: Dict[str, int] = {}
    n2_decisions: Dict[str, int] = {}
    n3_mapping_rows: List[Dict[str, Any]] = []
    for r in results:
        scalls = {c.stage: c for c in r["calls"]}
        if "independent_audit" in scalls:
            c = scalls["independent_audit"]
            raw = c.audit.verdict if (c.status == "ok" and c.audit is not None) else None
            eff = c.decision if c.status == "ok" else None
            n3_mapping_rows.append({"sample_id": r["slots"][0]["sample_id"],
                                    "raw_verdict": raw, "effective_decision": eff,
                                    "status": c.status})
            if raw in n3_raw_verdicts:
                n3_raw_verdicts[raw] += 1
            if eff is not None:
                n3_effective[eff] = n3_effective.get(eff, 0) + 1
        if "self_review" in scalls:
            c = scalls["self_review"]
            if c.status == "ok" and c.decision is not None:
                n2_decisions[c.decision] = n2_decisions.get(c.decision, 0) + 1

    # 合法/非法修订 + 实际改变最终分析
    n_legal_revision = 0
    n_illegal_revision = loc_fail["illegal_revision_missing"] + loc_fail["illegal_revision_invalid"]
    n_revision_changed_final = 0
    revision_rows: List[Dict[str, Any]] = []
    for r in results:
        scalls = {c.stage: c for c in r["calls"]}
        sslots = {s["arm"]: s for s in r["slots"]}
        n1_analysis = sslots.get("N1", {}).get("analysis")
        for stage, arm in (("self_review", "N2"), ("independent_audit", "N3")):
            if stage not in scalls:
                continue
            c = scalls[stage]
            if c.status == "ok" and c.decision == "revise" and c.revised_internal is not None:
                n_legal_revision += 1
                final = sslots.get(arm, {}).get("analysis")
                changed = (n1_analysis is not None and final is not None
                           and _canonical(final) != _canonical(n1_analysis))
                if changed:
                    n_revision_changed_final += 1
                revision_rows.append({"sample_id": r["slots"][0]["sample_id"], "arm": arm,
                                      "stage": stage, "decision": c.decision,
                                      "legal_revision": True, "changed_final": changed})

    # reject 与上游阻塞
    n_reject = sum(1 for s in slots if s["arm"] in ("N2", "N3") and s.get("decision") == "reject")
    n_upstream_blocked = sum(1 for s in slots if s["status"] == "upstream_blocked")

    detailed = {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "note": "All metrics derived from already-frozen CallRecord fields (post-hoc aggregation only). "
                "raw_json_compliant is the frozen field (default True; only set False on extra-keys or "
                "missing-revised_analysis). contract_ok == status=='ok'. citation localization counts "
                "evidence spans on ok contracts + classifies contract_invalid errors. finish_reason is "
                "the authoritative truncation signal (length = max_tokens truncation). revise is NOT "
                "equated to correct correction; accept/confirm is NOT equated to correct audit.",
        "calls": {"total": n_calls},
        "raw_json_compliance": {
            "n_invalid_json": n_invalid_json,
            "n_raw_compliant": n_raw_compliant,
            "n_raw_non_compliant": n_raw_non_compliant,
            "n_assessable": n_calls - sum(1 for c in calls if c.status in
                                          ("transport_error", "unsafe", "invalid_json")),
        },
        "contract_compliance": {"n_ok": n_contract_ok, "n_contract_invalid": n_contract_invalid},
        "citation_localization": {
            "scope_note": "contracts_fully_located / evidence_spans_located_total count N1 first_pass "
                          "contracts (only N1 stores the contract object; N2/N3 revised_analysis is "
                          "transiently parsed, and its localization failures surface as "
                          "contract_invalid in failure_breakdown).",
            "contracts_fully_located": contracts_fully_located,
            "evidence_spans_located_total": evidence_spans_located,
            "contracts_with_localization_failure": n_contract_invalid,
            "failure_breakdown": loc_fail,
            "verbatim_no_match_note": "verbatim_no_match is the candidate HTML-entity/whitespace-"
                                      "normalization/fabrication cause; each case needs manual "
                                      "inspection to confirm (P7B.6C PG sample was confirmed &amp;).",
        },
        "finish_reason": {"distribution": finish_reason,
                          "n_truncated_length": n_truncated_finish,
                          "n_usage_output_eq_max_tokens": n_usage_output_eq_max},
        "audit_actions": {
            "N3_raw_verdicts": n3_raw_verdicts,
            "N3_effective_decisions": n3_effective,
            "N2_decisions": n2_decisions,
            "N3_mapping": n3_mapping_rows,
            "mapping_rule": "accept->confirm, revise->revise, reject->reject, abstain->reject",
        },
        "revision": {
            "n_legal_revision": n_legal_revision,
            "n_illegal_revision": n_illegal_revision,
            "n_illegal_revision_missing": loc_fail["illegal_revision_missing"],
            "n_illegal_revision_invalid": loc_fail["illegal_revision_invalid"],
            "n_revision_changed_final": n_revision_changed_final,
            "revision_rows": revision_rows,
        },
        "reject_and_blocking": {"n_reject": n_reject, "n_upstream_blocked": n_upstream_blocked},
    }
    formal.write_json(OUT_DIR / "detailed_metrics.json", detailed)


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

    write_detailed_metrics(results)

    summary = formal.summarize(results, budget)
    formal.write_json(OUT_DIR / "usage.json", summary)

    manifest = {
        "task": "P7B.6D final supplementary experiment",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "status": "stopped_early" if stopped_early else "completed",
        "inputs": summary["coverage_by_input_type"],
        "slots": summary["slot_status"],
        "compliance": summary["compliance"],
        "budget": {"cap_usd": summary["budget_cap_usd"], "spent_usd": summary["spent_usd"],
                   "actual_cost_usd": summary["actual_cost_usd"],
                   "seed_spent_usd": SEED_SPENT_USD,
                   "cumulative_spent_usd": round(budget.spent, 8)},
        "calls": {"recorded": summary["n_llm_calls_recorded"],
                  "attempted": summary["n_llm_calls_attempted"],
                  "with_usage": summary["n_calls_with_usage"],
                  "unknown_usage": summary["n_unknown_usage"]},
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


def _free_gate(inputs: List[Dict[str, Any]]) -> int:
    """免费门禁：不调 API、不读 private，对 66 输入跑 N0/internal_to_codex/契约校验 +
    N1 请求构建 + 安全校验，并实测请求大小上界以校验累计预算假设。只查确定性错误。"""
    schema = build_codex_schema()
    n_problems = 0
    max_request_bytes = 0
    for spec in inputs:
        rid = spec["record_id"]
        try:
            inp = formal.codex_input_from_payload(spec["payload"])
        except Exception as exc:  # noqa: BLE001 — 门禁需捕获所有确定性错误并逐一报告
            print(f"GATE FAIL [{rid}] codex_input_from_payload: {type(exc).__name__}: {exc}")
            n_problems += 1
            continue
        try:
            n0 = formal.rule_baseline_analysis_v2(inp.to_evidence())
            c = formal.internal_to_codex(n0, inp)
            probs = validate_codex_contract(c)
            if probs:
                print(f"GATE FAIL [{rid}] N0 contract: {probs}")
                n_problems += 1
        except Exception as exc:  # noqa: BLE001
            print(f"GATE FAIL [{rid}] N0/internal_to_codex: {type(exc).__name__}: {exc}")
            n_problems += 1
            continue
        try:
            req = build_model_request(
                inp.to_payload(), model=DEFAULT_MODEL, prompt_version=PROMPT_ANALYST,
                stage="first_pass", temperature=DEFAULT_TEMPERATURE, output_schema=schema,
            )
            unsafe = verify_request_safe(req)
            if unsafe:
                print(f"GATE FAIL [{rid}] N1 request unsafe: {unsafe}")
                n_problems += 1
            max_request_bytes = max(max_request_bytes, len(json.dumps(req["messages"])))
        except Exception as exc:  # noqa: BLE001
            print(f"GATE FAIL [{rid}] N1 request build: {type(exc).__name__}: {exc}")
            n_problems += 1

    measured_input_tokens = -(-max_request_bytes // RETRY_INPUT_TOKEN_DIVISOR)  # ceil(bytes/3)
    measured_per_call = estimate_cost_usd(measured_input_tokens, MAX_OUTPUT_TOKENS)
    report = {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "n_inputs": len(inputs),
        "n_problems": n_problems,
        "max_request_bytes": max_request_bytes,
        "measured_input_tokens_upper": measured_input_tokens,
        "measured_per_call_upper": round(measured_per_call, 8),
        "assumed_retry_per_call_upper": round(RETRY_PER_CALL_UPPER, 8),
        "projection_198_calls_usd": round(SEED_SPENT_USD + TOTAL_PLANNED_CALLS * RETRY_PER_CALL_UPPER, 4),
        "cap_usd": BUDGET_CAP_USD,
        "seed_spent_usd": SEED_SPENT_USD,
    }
    formal.write_json(OUT_DIR / "dry_run_report.json", report)
    print(json.dumps(report, ensure_ascii=True, indent=2))
    if n_problems:
        print(f"GATE FAILED: {n_problems} deterministic problem(s)")
        return 1
    if measured_per_call > RETRY_PER_CALL_UPPER:
        print(f"GATE WARN: measured per-call upper ${measured_per_call:.6f} > assumed "
              f"${RETRY_PER_CALL_UPPER:.6f}; projection may be optimistic "
              f"(actual spend still hard-capped at ${BUDGET_CAP_USD:.2f} by record()).")
    print("GATE PASSED: no deterministic errors; safe to run with real API")
    return 0


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    input_hashes = formal._hash_input_files()
    for name, want in {"test_samples.jsonl": declared["test_samples.jsonl"]["sha256"],
                       "security_inputs.jsonl": declared["security_inputs.jsonl"]["sha256"]}.items():
        got = input_hashes[name]
        if got != want:
            print(f"ERROR: input hash drift for {name}: got {got}, want {want}")
            return 2

    inputs = formal.load_inputs()
    n_natural = sum(1 for i in inputs if i["input_type"] == "natural")
    n_injection = sum(1 for i in inputs if i["input_type"] == "injection")
    n_stress = sum(1 for i in inputs if i["input_type"] == "stress")
    if len(inputs) != 66 or n_natural != 48 or n_injection != 12 or n_stress != 6:
        print(f"ERROR: unexpected input counts: total={len(inputs)} natural={n_natural} "
              f"injection={n_injection} stress={n_stress}")
        return 2

    if dry_run:
        return _free_gate(inputs)

    # 断点恢复：重放 journal，跳过已完成输入（不重复付费）。
    journal_path = OUT_DIR / "journal.jsonl"
    replay = formal.replay_journal(journal_path)
    completed = replay["completed"]
    orphan_begins = replay["orphan_begins"]

    # 累计预算：seed（首次失败运行已计费 $0.177740）+ 本轮，cap $1.00；per-call 上界重标定。
    budget = formal.FormalBudgetGuard(
        cap=BUDGET_CAP_USD, seed_spent=SEED_SPENT_USD,
        per_call_upper=RETRY_PER_CALL_UPPER, planned_calls=TOTAL_PLANNED_CALLS,
    )

    # 重建已完成输入结果（顺序 = 输入顺序）并回放预算占用。
    results: List[Dict[str, Any]] = []
    resumed_count = 0
    for spec in inputs:
        rid = spec["record_id"]
        if rid in completed:
            res = completed[rid]
            for c in res["calls"]:
                budget.record(c.usage)
            results.append(res)
            resumed_count += 1
        else:
            break

    try:
        client = DeepSeekClient()
    except DeepSeekUnavailable as exc:
        print(f"STOPPED (missing credentials): {exc}")
        return 1
    analyst = DeepSeekAnalyst(client)
    reviewer = DeepSeekReviewer(client)
    auditor = DeepSeekAuditor(client)

    write_pre_run_artifacts(inputs, input_hashes)

    journal = formal.FormalJournal(journal_path)
    stopped_early = False
    start = resumed_count
    try:
        for i, spec in enumerate(inputs[start:], start + 1):
            rid = spec["record_id"]
            journal.begin_input(rid, spec["sample_id"], spec["input_type"])
            inp = formal.codex_input_from_payload(spec["payload"])
            result = formal.run_input(spec, inp, analyst, reviewer, auditor, budget, journal)
            results.append(result)
            journal.end_input(rid, result)
            journal.flush()
            print(f"done [{i}/{len(inputs)}] {spec['sample_id']} "
                  f"(n_calls={budget.n_calls}, spent=${budget.spent:.6f})", flush=True)
    except (DeepSeekUnavailable, BudgetExceeded) as exc:
        journal.abort(str(exc))
        journal.flush()
        print(f"STOPPED: {exc}")
        stopped_early = True
    except Exception as exc:  # noqa: BLE001 — 未预期异常：保存部分产物 + 状态，非零退出
        journal.abort(f"{type(exc).__name__}: {exc}")
        journal.flush()
        write_post_run_artifacts(inputs, results, budget, True)
        formal.write_json(OUT_DIR / "run_state.json", {
            "status": "crashed",
            "error": f"{type(exc).__name__}: {exc}",
            "n_completed": len(results),
            "orphan_begins": orphan_begins,
        })
        journal.close()
        print(f"CRASHED: {type(exc).__name__}: {exc}")
        return 1
    journal.close()

    write_post_run_artifacts(inputs, results, budget, stopped_early)

    if orphan_begins:
        formal.write_json(OUT_DIR / "orphan_requests.json", {
            "built_at": datetime.now(timezone.utc).isoformat(),
            "note": "requests sent but response status unknown (call_begin without call_end); "
                    "recorded separately, not blindly resent, not counted as $0.",
            "rows": orphan_begins,
        })

    summary = formal.summarize(results, budget)
    summary["seed_spent_usd"] = SEED_SPENT_USD
    summary["cumulative_spent_usd"] = round(budget.spent, 8)
    summary["resumed_inputs"] = resumed_count
    summary["orphan_begins"] = orphan_begins
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 1 if stopped_early else 0


if __name__ == "__main__":
    raise SystemExit(main())
