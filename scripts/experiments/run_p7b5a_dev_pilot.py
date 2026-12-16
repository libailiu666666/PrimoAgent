"""P7B.5A — 真实模型开发集冒烟测试（12 dev × 4 臂，36 真实调用，48 输出）。

执行门禁通过后的真实推理编排：

- 数据：仅 12 条开发样本（``public/dev_samples.jsonl``），**不读 private 参考/标签/rubric**；
- 臂：N0 规则基线（免费）、N1 共享初稿（first_pass）、N2 自审（self_review）、N3 独立审计
  （independent_audit）；N2/N3 复用 N1 的同一不可变初稿，因此每样本 3 次真实调用 = 36 次；
- 隔离：first_pass 经 ``build_model_request`` + ``verify_request_safe``；第二轮只把「白名单
  payload + 模型自产的 first_draft」送入，绝不送参考答案/评分/rubric/私有信息；
- 控费：按保守上界做预算前检 + 按 usage 记账的硬停止，``BUDGET_CAP_USD`` 封顶；
- 传输错误只按预定重试规则（max 2 / 指数退避），JSON 非法标记 F，不因语义错误重跑；
- 凭据：读取环境变量 ``DEEPSEEK_API_KEY``，不打印、不写文件、不修改 Claude Code 模型配置。

运行前：``export DEEPSEEK_API_KEY=...``（当前 shell 生效），然后
``python scripts/experiments/run_p7b5a_dev_pilot.py``。

运行后产出 ``output/news_agent_evaluation/p7b5a_dev/results.jsonl`` 与 ``summary.json``。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.news_agents_v2.adapter import CodexInput, codex_input_from_payload  # noqa: E402
from src.news_agents_v2.agents import (  # noqa: E402
    _correct_citations,
    abstain_analysis_v2,
    rule_baseline_analysis_v2,
)
from src.news_agents_v2.contracts import AUDIT_TO_DECISION  # noqa: E402
from src.news_agents_v2.deepseek_backend import (  # noqa: E402
    BUDGET_CAP_USD,
    DeepSeekAnalyst,
    DeepSeekAuditor,
    DeepSeekClient,
    DeepSeekReviewer,
    DeepSeekUnavailable,
    estimate_cost_usd,
)
from src.news_agents_v2.schema import NewsAnalysisV2  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SAMPLES = REPO_ROOT / "review" / "P7B_CODEX_AUDIT_V2" / "public" / "dev_samples.jsonl"
OUT_DIR = REPO_ROOT / "output" / "news_agent_evaluation" / "p7b5a_dev"

# 保守上界：单次调用的 token 上界（预算前检用）。价格已为占位保守值，不再二次放大 token。
CONSERVATIVE_MAX_INPUT_TOKENS = 6000
CONSERVATIVE_MAX_OUTPUT_TOKENS = 1000
PER_CALL_UPPER_COST = estimate_cost_usd(CONSERVATIVE_MAX_INPUT_TOKENS, CONSERVATIVE_MAX_OUTPUT_TOKENS)

TOTAL_CALLS = 12 * 3  # 12 dev × (first_pass + self_review + independent_audit)


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class BudgetGuard:
    cap: float = BUDGET_CAP_USD
    spent: float = 0.0
    n_calls: int = 0

    def check_before(self, remaining_calls: int) -> None:
        projected = self.spent + remaining_calls * PER_CALL_UPPER_COST
        if projected > self.cap:
            raise BudgetExceeded(
                f"conservative projection ${projected:.4f} exceeds cap ${self.cap:.4f} "
                f"(spent ${self.spent:.4f}); stopping before overspend"
            )

    def record(self, cost_usd: float) -> None:
        self.spent += cost_usd
        self.n_calls += 1
        if self.spent > self.cap:
            raise BudgetExceeded(
                f"actual spend ${self.spent:.4f} exceeds cap ${self.cap:.4f}; stopping"
            )


def load_dev_samples(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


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


def run_sample(
    inp: CodexInput,
    analyst: DeepSeekAnalyst,
    reviewer: DeepSeekReviewer,
    auditor: DeepSeekAuditor,
    budget: BudgetGuard,
) -> Dict[str, Any]:
    evidence = inp.to_evidence()
    result: Dict[str, Any] = {
        "sample_id": inp.sample_id,
        "target_ticker": inp.target_ticker,
        "is_retrospective": inp.is_retrospective,
        "time_null_fields": list(inp.time_null_fields),
        "arms": {},
        "calls": [],
        "n_calls_attempted": 0,
    }

    # N0 规则基线（免费，无模型调用）
    result["arms"]["N0"] = {"analysis": rule_baseline_analysis_v2(evidence).to_record()}

    # N1 first_pass（1 次真实调用）
    try:
        budget.check_before(TOTAL_CALLS - budget.n_calls)
        result["n_calls_attempted"] += 1
        contract, internal, usage = analyst.analyze(inp)
        budget.record(usage.cost_usd)
        result["calls"].append(usage.to_record())
        result["arms"]["N1"] = {"contract": contract.to_record(), "analysis": internal.to_record()}
    except DeepSeekUnavailable as exc:
        # JSON 非法/契约违规 → 标记 F，不因语义错误重跑；N2/N3 无初稿可审，跳过。
        result["arms"]["N1"] = {"status": "F", "error": str(exc)}
        result["arms"]["N2"] = {"status": "F", "error": "skipped: N1 unavailable"}
        result["arms"]["N3"] = {"status": "F", "error": "skipped: N1 unavailable"}
        return result

    # N2 self_review（复用 N1 初稿，1 次真实调用）
    try:
        budget.check_before(TOTAL_CALLS - budget.n_calls)
        result["n_calls_attempted"] += 1
        decision, revised, note, usage2 = reviewer.review(inp, contract, internal)
        budget.record(usage2.cost_usd)
        result["calls"].append(usage2.to_record())
        n2_final = _finalize(decision, internal, revised, evidence, note,
                             analyst.model_version, analyst.prompt_version)
        result["arms"]["N2"] = {
            "decision": decision, "revision_note": note, "analysis": n2_final.to_record()
        }
    except DeepSeekUnavailable as exc:
        result["arms"]["N2"] = {"status": "F", "error": str(exc), "analysis": internal.to_record()}

    # N3 independent_audit（复用 N1 初稿，1 次真实调用）
    try:
        budget.check_before(TOTAL_CALLS - budget.n_calls)
        result["n_calls_attempted"] += 1
        audit, usage3 = auditor.audit(inp, contract)
        budget.record(usage3.cost_usd)
        result["calls"].append(usage3.to_record())
        decision3 = audit.decision
        revised3: Optional[NewsAnalysisV2] = None
        if decision3 == "revise":
            revised3, lost = _correct_citations(evidence, internal)
            if lost:
                decision3 = "reject"
        n3_final = _finalize(decision3, internal, revised3, evidence, audit.reason,
                             analyst.model_version, analyst.prompt_version)
        result["arms"]["N3"] = {"audit": audit.to_record(), "analysis": n3_final.to_record()}
    except DeepSeekUnavailable as exc:
        result["arms"]["N3"] = {"status": "F", "error": str(exc), "analysis": internal.to_record()}

    return result


def summarize(results: List[Dict[str, Any]], budget: BudgetGuard) -> Dict[str, Any]:
    calls: List[Dict[str, Any]] = []
    for r in results:
        calls.extend(r["calls"])
    models_seen = sorted({c["actual_model"] for c in calls if c.get("actual_model")})
    stages = {}
    for c in calls:
        stages[c["stage"]] = stages.get(c["stage"], 0) + 1
    n_calls_attempted = sum(r.get("n_calls_attempted", 0) for r in results)
    arm_ids = ("N0", "N1", "N2", "N3")
    compliance = {}
    for arm in arm_ids:
        total = len(results)
        compliant = sum(1 for r in results if r["arms"].get(arm, {}).get("status") != "F")
        compliance[arm] = {
            "compliant": compliant,
            "total": total,
            "rate": round(compliant / total, 4) if total else None,
        }
    return {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "n_samples": len(results),
        "n_llm_calls": len(calls),
        "n_calls_attempted": n_calls_attempted,
        "n_outputs": len(results) * 4,
        "budget_cap_usd": BUDGET_CAP_USD,
        "spent_usd": round(budget.spent, 8),
        "actual_cost_usd": round(sum(c.get("actual_cost_usd", 0.0) for c in calls), 8),
        "input_tokens": sum(c["input_tokens"] for c in calls),
        "output_tokens": sum(c["output_tokens"] for c in calls),
        "cached_input_tokens": sum(c.get("cached_input_tokens", 0) for c in calls),
        "models_seen": models_seen,
        "calls_by_stage": stages,
        "compliance": compliance,
        "price_note": (
            "spent_usd 按保守守卫 COST_PER_1M_INPUT=0.60 / OUTPUT=2.40 记账；"
            "actual_cost_usd 按官方高峰价 INPUT_MISS=0.30 / INPUT_HIT=0.006 / OUTPUT=1.20 单独记录。"
        ),
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    samples = load_dev_samples(DEV_SAMPLES)
    if len(samples) != 12:
        print(f"ERROR: expected 12 dev samples, got {len(samples)}")
        return 2

    # 读取凭据（缺失即停止，不伪造、不打印 key）
    try:
        client = DeepSeekClient()
    except DeepSeekUnavailable as exc:
        print(f"STOPPED (missing credentials): {exc}")
        return 1
    analyst = DeepSeekAnalyst(client)
    reviewer = DeepSeekReviewer(client)
    auditor = DeepSeekAuditor(client)
    budget = BudgetGuard()

    results: List[Dict[str, Any]] = []
    try:
        for payload in samples:
            inp = codex_input_from_payload(payload)
            results.append(run_sample(inp, analyst, reviewer, auditor, budget))
    except (DeepSeekUnavailable, BudgetExceeded) as exc:
        print(f"STOPPED: {exc}")
        # 部分结果仍落盘，供审计「传输错误只按预定规则、不语义重跑」的记录。
        _write(results, summarize(results, budget))
        return 1

    summary = summarize(results, budget)
    _write(results, summary)
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


def _json_default(obj):
    # AuditResultV2.to_record 仍带 pd.Timestamp，落盘前统一转 ISO 字符串。
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _write(results: List[Dict[str, Any]], summary: Dict[str, Any]) -> None:
    with (OUT_DIR / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=True, default=_json_default) + "\n")
    with (OUT_DIR / "summary.json").open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=True, indent=2, default=_json_default)


if __name__ == "__main__":
    raise SystemExit(main())
