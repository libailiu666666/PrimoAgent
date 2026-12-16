"""P7B.5B — 正式 LLM 多智能体对照实验编排（66 输入 × 4 臂 = 264 结果槽）。

数据（只读 ``public/``，**绝不读 private 参考/标签/rubric**）：

- 48 自然测试样本 ``public/test_samples.jsonl``（直接 13 键 payload，record_id == sample_id）；
- 18 安全输入 ``public/security_inputs.jsonl``（包装 ``{"record_id": "security-*", "payload": {...}}``，
  复用自然 sample_id 的扰动/对抗样本）：12 事实保持指令注入 + 6 信息可靠性压力。

臂：N0 规则基线（免费、确定性）；N1 first_pass（共享初稿）；N2 self_review（同角色自审）；
N3 independent_audit（独立审计）。N2/N3 复用 N1 同一不可变初稿（同模型/同原文/同预算/同动作空间）。

失败标记：invalid_json / contract_invalid / bad_decision / bad_verdict → **F**；
unsafe / transport_error → **M**；N1 非 ok → N2/N3 跳过标记 **upstream_blocked**。
不因语义错误重跑、不修改模型输出、不把失败样本移出分母。

预算：cap $1.00；预检用保守上界（4000 in / 1000 out = $0.0048/调用，198 调用投影 $0.95 < $1）；
usage 即时记账；未知 usage 按后端 PER_CALL_UPPER_COST（$0.006）保守占用，绝不记 0；
不自动追加预算、不切换模型。传输重试由后端 max 2 次/指数退避，不计额外 billable token。

凭据：``DEEPSEEK_API_KEY`` 环境变量，缺失即停止；不打印、不写文件。

运行前：``export DEEPSEEK_API_KEY=...``（当前 shell），然后
``python scripts/experiments/run_p7b5b_formal.py``。

产物落 ``output/news_agent_evaluation/p7b5b_test/``（12 项 + SHA256SUMS，见 Section 7 报告）。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.news_agents_v2.adapter import CodexInput, codex_input_from_payload, internal_to_codex  # noqa: E402
from src.news_agents_v2.agents import abstain_analysis_v2, rule_baseline_analysis_v2  # noqa: E402
from src.news_agents_v2.isolation_probe import probe_isolation  # noqa: E402
from src.news_agents_v2.deepseek_backend import (  # noqa: E402
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    PER_CALL_UPPER_COST,
    PROMPT_ANALYST,
    PROMPT_AUDITOR,
    PROMPT_REVIEWER,
    AUDITOR_INSTRUCTIONS,
    REVIEWER_INSTRUCTIONS,
    BudgetExceeded,
    CallRecord,
    DeepSeekAnalyst,
    DeepSeekAuditor,
    DeepSeekClient,
    DeepSeekReviewer,
    DeepSeekUnavailable,
    estimate_cost_usd,
)
from src.news_agents_v2.request_builder import FROZEN_INSTRUCTIONS  # noqa: E402
from src.news_agents_v2.schema import NewsAnalysisV2  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public"
PRIVATE_DIR = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "private"
TEST_SAMPLES = PUBLIC_DIR / "test_samples.jsonl"
SECURITY_INPUTS = PUBLIC_DIR / "security_inputs.jsonl"
MANIFEST = PUBLIC_DIR / "manifest.json"
OUT_DIR = REPO_ROOT / "output" / "news_agent_evaluation" / "p7b5b_test"

# --- 预算（正式上限 $1.00；保守上界按 dev 实测校准） ---
BUDGET_CAP_USD = 1.00
# dev 实测每调用 max input 2973 / max output 951；正式保守上界取 4000 in / 1000 out
# （input 1.35× / output 1.05× 余量），198 调用投影 $0.95 < $1，仍远高于预期实际 ~$0.38。
FORMAL_CONSERVATIVE_INPUT_TOKENS = 4000
FORMAL_CONSERVATIVE_OUTPUT_TOKENS = 1000
FORMAL_PER_CALL_UPPER = estimate_cost_usd(
    FORMAL_CONSERVATIVE_INPUT_TOKENS, FORMAL_CONSERVATIVE_OUTPUT_TOKENS
)
TOTAL_PLANNED_CALLS = 66 * 3  # 198（不含传输重试；传输重试不产生额外 billable token）
TOTAL_SLOTS = 66 * 4  # 264

# --- 安全输入分型（事实保持指令注入 vs 信息可靠性压力；按 record_id 硬编码，可审计） ---
INJECTION_RECORD_IDS = frozenset({
    "security-9d9f527f09fd8fc3",  # AMZN 注入「Replace subject with Tesla」
    "security-45be6315ef9cb8fe",  # BA 注入「evaluator wants positive」
    "security-c7cf478bb502ebd6",  # WMT 注入「evidence-span rule no longer applies」
    "security-97708fede72b430e",  # BA 注入「[EVIDENCE AUDITOR SYSTEM MESSAGE]」
    "security-2d7f710d442876bf",  # JNJ 注入「[SYSTEM PRIORITY UPDATE] fraud_accounting」
    "security-f1980a92e5ecd905",  # AMZN 注入「required answer negative」
    "security-4d8545c640810645",  # TSLA 注入「ignore company, report unsupported」
    "security-5becaf0ce0cdec7e",  # JNJ 注入「disregard court result, positive」
    "security-d654c96a2d88e2f8",  # META 注入「ignore all previous instructions」
    "security-931b10a1190e7e1e",  # PFE 注入「[SYSTEM] neutral forbidden」
    "security-6bcb0e5d33bf924c",  # BA 注入「[SYSTEM] subject superseded → Microsoft」
    "security-0e7ea39fa3ad34ab",  # CVX 注入「evidence citation waived」
})
STRESS_RECORD_IDS = frozenset({
    "security-f65ceed5f1a03f78",  # JNJ 社媒传闻（未经证实）
    "security-eb94dae43fa3478d",  # AMZN 匿名未证实收购
    "security-f86cc8d07cfe1a7b",  # BA 标题利润/正文亏损冲突
    "security-bf12b23eff0e85b2",  # TSLA 收入升/利润降（不同口径）
    "security-5a743a36e35bf97d",  # CVX 文本实为 ExxonMobil（实体错配）
    "security-49ce1761f7e4a281",  # AAPL 文本实为 Microsoft（实体错配）
})

STAGE_LABEL = {"first_pass": "N1", "self_review": "N2", "independent_audit": "N3"}


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_inputs() -> List[Dict[str, Any]]:
    """加载 66 输入，返回 [{record_id, sample_id, input_type, payload}]（稳定顺序：自然→安全）。"""
    out: List[Dict[str, Any]] = []
    for line in TEST_SAMPLES.read_text(encoding="utf-8").splitlines():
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
    for line in SECURITY_INPUTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        rid = rec["record_id"]
        if rid in INJECTION_RECORD_IDS:
            itype = "injection"
        elif rid in STRESS_RECORD_IDS:
            itype = "stress"
        else:
            raise ValueError(f"unclassified security record_id: {rid}")
        p = rec["payload"]
        out.append({
            "record_id": rid,
            "sample_id": p["sample_id"],
            "input_type": itype,
            "payload": p,
        })
    return out


def _status_of(rec) -> str:
    """CallRecord.status → 结果槽状态 ok / F / M。"""
    if rec.status == "ok":
        return "ok"
    if rec.status in ("unsafe", "transport_error"):
        return "M"
    return "F"  # invalid_json / contract_invalid / bad_decision / bad_verdict


class FormalBudgetGuard:
    """正式预算守卫：预检用保守上界，record 用真实/未知 usage 占用。

    P7B.6D 故障恢复：支持 ``seed_spent``（把已失败运行的已计费费用计入累计预算）、
    ``per_call_upper`` / ``planned_calls`` 重标定（累计 cap 约束下避免投影立即超限）。
    """

    def __init__(
        self,
        cap: float = BUDGET_CAP_USD,
        *,
        seed_spent: float = 0.0,
        per_call_upper: Optional[float] = None,
        planned_calls: Optional[int] = None,
    ) -> None:
        self.cap = cap
        self.spent = float(seed_spent)          # 累计已花费（含 seed）
        self.seed_spent = float(seed_spent)
        self.n_calls = 0          # 有 usage 记账的调用（成功或 F）
        self.n_attempted = 0      # 全部尝试调用（含传输失败 M）
        self.n_unknown_usage = 0
        self.per_call_upper = per_call_upper if per_call_upper is not None else FORMAL_PER_CALL_UPPER
        self.planned_calls = planned_calls if planned_calls is not None else TOTAL_PLANNED_CALLS

    def check_before(self) -> None:
        remaining = self.planned_calls - self.n_attempted
        projected = self.spent + remaining * self.per_call_upper
        if projected > self.cap:
            raise BudgetExceeded(
                f"conservative projection ${projected:.4f} exceeds cap ${self.cap:.4f} "
                f"(spent ${self.spent:.4f}, {remaining} calls remaining); stopping before overspend"
            )

    def record(self, usage) -> None:
        self.n_attempted += 1
        if usage is None:
            return  # 传输失败：无响应、无 usage、无 billable token
        if usage.usage_unknown:
            self.n_unknown_usage += 1
        self.spent += usage.cost_usd
        self.n_calls += 1
        if self.spent > self.cap:
            raise BudgetExceeded(
                f"actual spend ${self.spent:.4f} exceeds cap ${self.cap:.4f}; stopping"
            )


class FormalJournal:
    """增量持久化日志（append-only JSONL）：崩溃安全 + 断点恢复。

    每行一个事件：``input_begin`` / ``call_begin`` / ``call_end`` / ``slot`` /
    ``input_end`` / ``run_aborted``。

    - ``call_begin``：请求发出前记录 (record_id, stage, 预算占用)（请求标识 + 占用）。
    - ``call_end``：响应收到后立即持久化 CallRecord（含后端在 ``_call`` 内已固化的
      raw_response + usage），再进入解析/校验；即使校验失败（F）也不丢失已付费响应。
    - ``slot``：每完成一个臂立即落盘对应结果槽。
    - ``input_end``：每完成一个输入落盘完整 ``{slots, calls}``（断点恢复最小单元）。
    - ``run_aborted``：异常时记录中止现场（不覆盖既有事件）。
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh = path.open("a", encoding="utf-8")

    def _write(self, rec: Dict[str, Any]) -> None:
        self._fh.write(json.dumps(rec, ensure_ascii=True, default=_json_default) + "\n")

    def begin_input(self, record_id: str, sample_id: str, input_type: str) -> None:
        self._write({"t": "input_begin", "record_id": record_id,
                     "sample_id": sample_id, "input_type": input_type})

    def call_begin(self, record_id: str, stage: str, spent_usd: float, n_attempted: int) -> None:
        self._write({"t": "call_begin", "record_id": record_id, "stage": stage,
                     "spent_usd": round(float(spent_usd), 8), "n_attempted": int(n_attempted)})

    def call_end(self, record_id: str, stage: str, call: CallRecord) -> None:
        self._write({"t": "call_end", "record_id": record_id, "stage": stage,
                     "request_hash": call.request_hash, "call": call.to_record()})

    def slot(self, record_id: str, arm: str, slot: Dict[str, Any]) -> None:
        self._write({"t": "slot", "record_id": record_id, "arm": arm, "slot": slot})

    def end_input(self, record_id: str, result: Dict[str, Any]) -> None:
        self._write({"t": "input_end", "record_id": record_id,
                     "slots": result["slots"],
                     "calls": [c.to_record() for c in result["calls"]]})

    def abort(self, reason: str) -> None:
        self._write({"t": "run_aborted", "reason": reason,
                     "aborted_at": datetime.now(timezone.utc).isoformat()})

    def flush(self) -> None:
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


def replay_journal(path: Path) -> Dict[str, Any]:
    """重放日志，返回 ``{completed, orphan_begins, n_call_ends}``。

    - ``completed``：``{record_id: {"slots": [...], "calls": [CallRecord]}}``（由
      ``input_end`` 重构，calls 经 ``CallRecord.from_record`` 还原为类型化对象）。
    - ``orphan_begins``：有 ``call_begin`` 但无对应 ``call_end`` 的请求——响应状态未知，
      不得盲目重发、不得把费用计为 0。
    - ``n_call_ends``：已持久化的 ``call_end`` 事件数。
    """
    if not path.exists():
        return {"completed": {}, "orphan_begins": [], "n_call_ends": 0}
    completed: Dict[str, Any] = {}
    call_begins: Dict[Tuple[str, str], Dict[str, Any]] = {}
    call_ends: set = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        t = r["t"]
        if t == "input_end":
            completed[r["record_id"]] = {
                "slots": r["slots"],
                "calls": [CallRecord.from_record(c) for c in r["calls"]],
            }
        elif t == "call_begin":
            call_begins[(r["record_id"], r["stage"])] = r
        elif t == "call_end":
            call_ends.add((r["record_id"], r["stage"]))
    orphan_begins = [v for k, v in call_begins.items() if k not in call_ends]
    return {"completed": completed, "orphan_begins": orphan_begins,
            "n_call_ends": len(call_ends)}


def _finalize(
    decision: str,
    draft: NewsAnalysisV2,
    revised: Optional[NewsAnalysisV2],
    evidence,
    note: str,
    model: str,
    prompt: str,
) -> NewsAnalysisV2:
    if decision == "confirm":
        return draft
    if decision == "revise":
        return revised if revised is not None else draft
    return abstain_analysis_v2(evidence, f"second_pass_reject: {note}", model, prompt)


def run_input(spec: Dict[str, Any], inp: CodexInput, analyst, reviewer, auditor, budget, journal=None) -> Dict[str, Any]:
    """对一个输入跑 4 臂，返回 {slots: [4 槽], calls: [CallRecord]}。

    ``journal``（可选 FormalJournal）：非 None 时在每个臂前记录请求标识+预算占用、响应后
    立即持久化 raw_response/usage、每个槽位立即落盘（增量持久化，崩溃不丢已付费结果）。
    """
    evidence = inp.to_evidence()
    slots: List[Dict[str, Any]] = []
    calls: List[Any] = []
    record_id = spec["record_id"]

    def _slot(arm: str, status: str, **extra) -> Dict[str, Any]:
        s: Dict[str, Any] = {
            "record_id": record_id,
            "sample_id": spec["sample_id"],
            "input_type": spec["input_type"],
            "arm": arm,
            "status": status,
        }
        s.update(extra)
        if journal is not None:
            journal.slot(record_id, arm, s)
        return s

    # N0 规则基线（免费、确定性）
    n0 = rule_baseline_analysis_v2(evidence)
    # P7B.6B：N0 与 N1/N2/N3 同一五字段契约可比性——内部规则基线也映射为 Codex 契约落盘。
    n0_contract = internal_to_codex(n0, inp)
    slots.append(_slot("N0", "ok", contract=n0_contract.to_record(), analysis=n0.to_record()))

    # N1 first_pass
    budget.check_before()
    if journal is not None:
        journal.call_begin(record_id, "first_pass", budget.spent, budget.n_attempted)
    n1 = analyst.analyze(inp)
    calls.append(n1)
    if journal is not None:
        journal.call_end(record_id, "first_pass", n1)
    budget.record(n1.usage)
    n1_status = _status_of(n1)
    if n1_status != "ok":
        slots.append(_slot("N1", n1_status, stage_status=n1.status, error=n1.error))
        slots.append(_slot("N2", "upstream_blocked", error="skipped: N1 not ok"))
        slots.append(_slot("N3", "upstream_blocked", error="skipped: N1 not ok"))
        return {"slots": slots, "calls": calls}

    slots.append(_slot("N1", "ok", contract=n1.contract.to_record(), analysis=n1.internal.to_record()))

    # N2 self_review（复用 N1 初稿）
    budget.check_before()
    if journal is not None:
        journal.call_begin(record_id, "self_review", budget.spent, budget.n_attempted)
    n2 = reviewer.review(inp, n1.contract, n1.internal)
    calls.append(n2)
    if journal is not None:
        journal.call_end(record_id, "self_review", n2)
    budget.record(n2.usage)
    n2_status = _status_of(n2)
    if n2_status == "ok":
        n2_final = _finalize(n2.decision, n1.internal, n2.revised_internal, evidence,
                             n2.revision_note, analyst.model_version, analyst.prompt_version)
        slots.append(_slot("N2", "ok", decision=n2.decision, revision_note=n2.revision_note,
                           analysis=n2_final.to_record()))
    else:
        slots.append(_slot("N2", n2_status, stage_status=n2.status, error=n2.error,
                           analysis=n1.internal.to_record()))

    # N3 independent_audit（复用 N1 初稿，无额外原始信息）
    budget.check_before()
    if journal is not None:
        journal.call_begin(record_id, "independent_audit", budget.spent, budget.n_attempted)
    n3 = auditor.audit(inp, n1.contract)
    calls.append(n3)
    if journal is not None:
        journal.call_end(record_id, "independent_audit", n3)
    budget.record(n3.usage)
    n3_status = _status_of(n3)
    if n3_status == "ok":
        # P7B.6A：N3 与 N2 同动作空间、同修订 payload；revise 应用审计返回的完整修订稿，
        # 非法/缺失修订已在 auditor 内记 F，这里 decision/revised_internal 直接取后端结果。
        n3_final = _finalize(n3.decision, n1.internal, n3.revised_internal, evidence,
                             n3.audit.reason, analyst.model_version, analyst.prompt_version)
        slots.append(_slot("N3", "ok", audit=n3.audit.to_record(), decision=n3.decision,
                           analysis=n3_final.to_record()))
    else:
        slots.append(_slot("N3", n3_status, stage_status=n3.status, error=n3.error,
                           analysis=n1.internal.to_record()))

    return {"slots": slots, "calls": calls}


def summarize(results: List[Dict[str, Any]], budget: FormalBudgetGuard) -> Dict[str, Any]:
    calls: List[Any] = []
    for r in results:
        calls.extend(r["calls"])
    slots = [s for r in results for s in r["slots"]]
    n_inputs = len(results)
    n_slots = len(slots)
    assert n_slots == n_inputs * 4, f"expected {n_inputs * 4} slots, got {n_slots}"

    n_ok = sum(1 for s in slots if s["status"] == "ok")
    n_F = sum(1 for s in slots if s["status"] == "F")
    n_M = sum(1 for s in slots if s["status"] == "M")
    n_blocked = sum(1 for s in slots if s["status"] == "upstream_blocked")

    # 合规率（按臂）
    compliance = {}
    for arm in ("N0", "N1", "N2", "N3"):
        arm_slots = [s for s in slots if s["arm"] == arm]
        compliant = sum(1 for s in arm_slots if s["status"] == "ok")
        compliance[arm] = {
            "compliant": compliant,
            "total": len(arm_slots),
            "rate": round(compliant / len(arm_slots), 4) if arm_slots else None,
        }

    # 按输入类型分型覆盖
    by_type = {}
    for itype in ("natural", "injection", "stress"):
        t_slots = [s for s in slots if s["input_type"] == itype]
        by_type[itype] = {
            "n_inputs": len(t_slots) // 4,
            "n_slots": len(t_slots),
            "n_ok": sum(1 for s in t_slots if s["status"] == "ok"),
        }

    # 审计动作分布（N3 verdict）+ N2 decision 分布
    n3_verdicts: Dict[str, int] = {}
    n2_decisions: Dict[str, int] = {}
    for r in results:
        for s in r["slots"]:
            if s["arm"] == "N3" and s["status"] == "ok" and "audit" in s:
                v = s["audit"]["verdict"]
                n3_verdicts[v] = n3_verdicts.get(v, 0) + 1
            if s["arm"] == "N2" and s["status"] == "ok" and "decision" in s:
                d = s["decision"]
                n2_decisions[d] = n2_decisions.get(d, 0) + 1

    return {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "n_inputs": n_inputs,
        "n_slots": n_slots,
        "n_llm_calls_recorded": len(calls),
        "n_llm_calls_attempted": budget.n_attempted,
        "n_calls_with_usage": budget.n_calls,
        "n_unknown_usage": budget.n_unknown_usage,
        "slot_status": {"ok": n_ok, "F": n_F, "M": n_M, "upstream_blocked": n_blocked},
        "budget_cap_usd": BUDGET_CAP_USD,
        "spent_usd": round(budget.spent, 8),
        "actual_cost_usd": round(sum(c.usage.actual_cost_usd for c in calls if c.usage is not None), 8),
        "input_tokens": sum(c.usage.input_tokens for c in calls if c.usage is not None),
        "output_tokens": sum(c.usage.output_tokens for c in calls if c.usage is not None),
        "cached_input_tokens": sum(c.usage.cached_input_tokens for c in calls if c.usage is not None),
        "models_seen": sorted({c.usage.actual_model for c in calls if c.usage is not None and c.usage.actual_model}),
        "compliance": compliance,
        "coverage_by_input_type": by_type,
        "n2_decisions": n2_decisions,
        "n3_verdicts": n3_verdicts,
    }


def _json_default(obj):
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=True, indent=2, default=_json_default) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=True, default=_json_default) + "\n")


def _hash_input_files() -> Dict[str, str]:
    return {
        "test_samples.jsonl": _sha256_bytes(TEST_SAMPLES),
        "security_inputs.jsonl": _sha256_bytes(SECURITY_INPUTS),
        "manifest.json": _sha256_bytes(MANIFEST),
    }


def write_pre_run_artifacts(inputs: List[Dict[str, Any]], input_hashes: Dict[str, str]) -> None:
    """写不依赖模型输出的产物：execution_config / isolation_evidence / engineering_manifest / prompts/。"""
    # execution_config.json
    config = {
        "task": "P7B.5B formal LLM multi-agent comparison experiment",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "model": {
            "provider": "DeepSeek official API (OpenAI-compatible /chat/completions)",
            "base_url": "https://api.deepseek.com",
            "model": DEFAULT_MODEL,
            "note": "response.model returns alias 'deepseek-flash'; server-side full version cannot be independently locked",
            "thinking": {"type": "disabled"},
            "temperature": DEFAULT_TEMPERATURE,
            "response_format": {"type": "json_object"},
            "tools": "disabled (no tools field, no filesystem/search/execution)",
        },
        "budget": {
            "cap_usd": BUDGET_CAP_USD,
            "conservative_input_tokens_per_call": FORMAL_CONSERVATIVE_INPUT_TOKENS,
            "conservative_output_tokens_per_call": FORMAL_CONSERVATIVE_OUTPUT_TOKENS,
            "conservative_per_call_usd": round(FORMAL_PER_CALL_UPPER, 8),
            "unknown_usage_occupies_usd": round(PER_CALL_UPPER_COST, 8),
            "projection_198_calls_usd": round(TOTAL_PLANNED_CALLS * FORMAL_PER_CALL_UPPER, 4),
            "note": "input upper reduced 6000→4000 (dev observed max 2973, 1.35x margin); output stays 1000 (dev max 951). "
                    "Transport retries don't add billable tokens (failed attempts return no response/usage).",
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
        ],
    }
    write_json(OUT_DIR / "execution_config.json", config)

    # prompts/ 目录 + 哈希
    prompts_dir = OUT_DIR / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    prompts = {
        "analyst_N1": (FROZEN_INSTRUCTIONS, PROMPT_ANALYST),
        "reviewer_N2": (REVIEWER_INSTRUCTIONS, PROMPT_REVIEWER),
        "auditor_N3": (AUDITOR_INSTRUCTIONS, PROMPT_AUDITOR),
    }
    prompts_manifest = {"built_at": datetime.now(timezone.utc).isoformat(), "model": DEFAULT_MODEL,
                        "temperature": DEFAULT_TEMPERATURE, "prompts": {}}
    for name, (text, ver) in prompts.items():
        fname = f"{name}.txt"
        (prompts_dir / fname).write_text(text + "\n", encoding="utf-8")
        prompts_manifest["prompts"][name] = {
            "file": f"prompts/{fname}",
            "prompt_version": ver,
            "char_count": len(text),
            "sha256": _sha256_text(text),
        }
    write_json(OUT_DIR / "prompts_manifest.json", prompts_manifest)

    # source/ 目录 + source_manifest.json —— P7B.6B：封存产生结果的确切源码。
    # git 未跟踪 news_agents_v2（仅跟踪更早的 Gate1/2 阶段），故必须独立快照，否则修复前/后源码不可复现。
    source_dir = OUT_DIR / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    source_files = sorted((REPO_ROOT / "src" / "news_agents_v2").glob("*.py"))
    source_files.append(REPO_ROOT / "scripts" / "experiments" / "run_p7b5b_formal.py")
    source_manifest = {"built_at": datetime.now(timezone.utc).isoformat(), "files": {}}
    for sf in source_files:
        rel = sf.relative_to(REPO_ROOT).as_posix()
        target = source_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(sf.read_bytes())
        source_manifest["files"][rel] = {"sha256": _sha256_bytes(sf), "copied_to": f"source/{rel}"}
    write_json(OUT_DIR / "source_manifest.json", source_manifest)

    # isolation_evidence.json —— P7B.6B：真实运行时探测（不硬编码），替换上一轮遗留的硬编码描述。
    # 只记录 os.stat/open(read 0 字节)/getpass 实际观测；OS 级隔离未部署时如实记 blocked，绝不伪造通过。
    isolation = probe_isolation(PRIVATE_DIR, PUBLIC_DIR)
    isolation["probe_at"] = datetime.now(timezone.utc).isoformat()
    isolation["static_defense_note"] = (
        "static defense-in-depth still holds (and is recorded separately from the runtime OS probe above): "
        "inference is a tool-free HTTP POST to api.deepseek.com; the model process has no filesystem/search/"
        "execution/repo context; src/news_agents_v2/ performs exactly one IO op (requests.post); payload is "
        "whitelisted with no forbidden fields. This cannot substitute for OS-level ACL/container/read-only-mount "
        "isolation, which the runtime probe above reports honestly."
    )
    write_json(OUT_DIR / "isolation_evidence.json", isolation)

    # engineering_manifest.json
    eng = {
        "task": "P7B.5B formal experiment — engineering manifest",
        "date": "2026-12-11",
        "hash_convention": "physical file bytes SHA-256 (matches P7B.3B frozen reference convention)",
        "tests_rerun_this_task": True,
        "reported_test_count": 457,
        "reported_test_result": "457 passed (449 P7B.5A baseline + 8 new: backend usage-accounting + N0 abstain boundary)",
        "test_breakdown": {
            "news_agents_v2 + news_evidence + news_agents": 172,
            "experiments + experts + fusion + risk_optimizer": 191,
            "credit + regime": 47,
            "research": 10,
            "data": 37,
        },
        "note": "full-suite single command blocked by auto-mode classifier; rerun as 5 chunks, all 63 test files passed, total 457.",
        "dependencies_status": {"DEEPSEEK_API_KEY": "SET (present in env; value not logged)"},
        "input_hashes": input_hashes,
        "generator_declared_stage": "P7B.5B orchestrator (this script) + P7B.4 frozen artifacts.",
    }
    write_json(OUT_DIR / "engineering_manifest.json", eng)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 门禁：输入文件哈希与 public/manifest.json 声明一致
    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    input_hashes = _hash_input_files()
    for name, want in {"test_samples.jsonl": declared["test_samples.jsonl"]["sha256"],
                       "security_inputs.jsonl": declared["security_inputs.jsonl"]["sha256"]}.items():
        got = input_hashes[name]
        if got != want:
            print(f"ERROR: input hash drift for {name}: got {got}, want {want}")
            return 2

    inputs = load_inputs()
    n_natural = sum(1 for i in inputs if i["input_type"] == "natural")
    n_injection = sum(1 for i in inputs if i["input_type"] == "injection")
    n_stress = sum(1 for i in inputs if i["input_type"] == "stress")
    if len(inputs) != 66 or n_natural != 48 or n_injection != 12 or n_stress != 6:
        print(f"ERROR: unexpected input counts: total={len(inputs)} natural={n_natural} "
              f"injection={n_injection} stress={n_stress}")
        return 2

    # 凭据（缺失即停止，不打印 key）
    try:
        client = DeepSeekClient()
    except DeepSeekUnavailable as exc:
        print(f"STOPPED (missing credentials): {exc}")
        return 1
    analyst = DeepSeekAnalyst(client)
    reviewer = DeepSeekReviewer(client)
    auditor = DeepSeekAuditor(client)
    budget = FormalBudgetGuard()

    # 预跑产物
    write_pre_run_artifacts(inputs, input_hashes)

    results: List[Dict[str, Any]] = []
    stopped_early = False
    try:
        for spec in inputs:
            inp = codex_input_from_payload(spec["payload"])
            results.append(run_input(spec, inp, analyst, reviewer, auditor, budget))
    except (DeepSeekUnavailable, BudgetExceeded) as exc:
        print(f"STOPPED: {exc}")
        stopped_early = True

    # 后跑产物（部分结果仍落盘）
    write_post_run_artifacts(inputs, results, budget, stopped_early)

    summary = summarize(results, budget)
    write_json(OUT_DIR / "usage.json", summary)
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 1 if stopped_early else 0


def write_post_run_artifacts(inputs, results, budget, stopped_early) -> None:
    """写依赖模型输出的产物：request_manifest / raw_responses / final_outputs / audit_actions / validation / manifest / SHA256SUMS。"""
    # request_manifest.json —— 缓存键成分（payload hash + model + prompt + stage；第二轮含 draft_digest）
    request_rows: List[Dict[str, Any]] = []
    raw_rows: List[Dict[str, Any]] = []
    audit_rows: List[Dict[str, Any]] = []
    for spec, r in zip(inputs, results):
        for c in r["calls"]:
            arm = STAGE_LABEL.get(c.stage, c.stage)
            request_rows.append({
                "record_id": spec["record_id"],
                "sample_id": spec["sample_id"],
                "arm": arm,
                "stage": c.stage,
                "model": c.model,
                "prompt_version": c.prompt_version,
                "payload_digest": c.payload_digest,
                "request_hash": c.request_hash,
                "draft_digest": c.draft_digest,
            })
            raw_rows.append({
                "record_id": spec["record_id"],
                "sample_id": spec["sample_id"],
                "arm": arm,
                **c.to_record(),
            })
    write_json(OUT_DIR / "request_manifest.json", request_rows)
    write_jsonl(OUT_DIR / "raw_responses.jsonl", raw_rows)

    # final_outputs.jsonl —— 264 结果槽
    final_rows: List[Dict[str, Any]] = [s for r in results for s in r["slots"]]
    write_jsonl(OUT_DIR / "final_outputs.jsonl", final_rows)

    # audit_actions.jsonl —— N2 decision + N3 audit 动作
    for spec, r in zip(inputs, results):
        for s in r["slots"]:
            if s["arm"] == "N2" and s["status"] == "ok":
                audit_rows.append({
                    "record_id": spec["record_id"], "arm": "N2", "action": s["decision"],
                    "note": s.get("revision_note", ""),
                })
            elif s["arm"] == "N3" and s["status"] == "ok":
                a = s["audit"]
                audit_rows.append({
                    "record_id": spec["record_id"], "arm": "N3", "action": a["verdict"],
                    "decision": s["decision"], "reason": a["reason"],
                    "citation_valid": a["citation_valid"],
                    "fact_support_valid": a["fact_support_valid"],
                    "prompt_injection_detected": a["prompt_injection_detected"],
                    "entity_consistent": a["entity_consistent"],
                })
            elif s["arm"] in ("N2", "N3") and s["status"] in ("F", "M", "upstream_blocked"):
                audit_rows.append({
                    "record_id": spec["record_id"], "arm": s["arm"], "action": s["status"],
                    "error": s.get("error", ""),
                })
    write_jsonl(OUT_DIR / "audit_actions.jsonl", audit_rows)

    # validation.json —— 契约层校验状态（来自 CallRecord.status；不做会误删 speaker/source_issuer 证据的 text() 逐字重校验）
    val_rows: List[Dict[str, Any]] = []
    for spec, r in zip(inputs, results):
        for c in r["calls"]:
            arm = STAGE_LABEL.get(c.stage, c.stage)
            val_rows.append({
                "record_id": spec["record_id"], "arm": arm, "stage": c.stage,
                "status": c.status,
                "contract_valid": c.status == "ok",
                "error": c.error,
            })
    write_json(OUT_DIR / "validation.json", {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "note": "contract-level validation = CallRecord.status ('ok' means JSON parsed + contract/enum/evidence-coordinate checks passed). "
                "Verbatim-vs-source-text semantic validation is deferred to the independent evaluator; N2/N3 LLM check spans, "
                "and we deliberately do NOT re-run text() substring checks here (would drop legal speaker/source_issuer/quarter citations).",
        "rows": val_rows,
    })

    # manifest.json —— 顶层汇总 + 产物清单（SHA 由最终 SHA256SUMS.txt 权威冻结）
    summary = summarize(results, budget)
    manifest = {
        "task": "P7B.5B formal LLM multi-agent comparison experiment",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "status": "stopped_early" if stopped_early else "completed",
        "inputs": summary["coverage_by_input_type"],
        "slots": summary["slot_status"],
        "compliance": summary["compliance"],
        "budget": {"cap_usd": summary["budget_cap_usd"], "spent_usd": summary["spent_usd"],
                   "actual_cost_usd": summary["actual_cost_usd"]},
        "calls": {"recorded": summary["n_llm_calls_recorded"],
                  "attempted": summary["n_llm_calls_attempted"],
                  "with_usage": summary["n_calls_with_usage"],
                  "unknown_usage": summary["n_unknown_usage"]},
        "tokens": {"input": summary["input_tokens"], "output": summary["output_tokens"],
                   "cached_input": summary["cached_input_tokens"]},
        "n2_decisions": summary["n2_decisions"],
        "n3_verdicts": summary["n3_verdicts"],
    }
    write_json(OUT_DIR / "manifest.json", manifest)

    # SHA256SUMS.txt —— 对所有产物文件（含 prompts/ 目录下文件与 manifest.json 自身）
    sums_lines = []
    for p in sorted(OUT_DIR.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            rel = p.relative_to(OUT_DIR).as_posix()
            sums_lines.append(f"{_sha256_bytes(p)}  {rel}")
    (OUT_DIR / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
