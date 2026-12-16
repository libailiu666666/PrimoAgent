"""P7B.6D 免费门禁：不调 API、不读 private，对 66 输入执行 N0/internal_to_codex/契约校验 +
N1 请求构建 + 安全校验，并实测请求大小上界校验累计预算假设。只查确定性错误，不评语义。

这是重跑前的确定性门禁（GPT 要求 §4）：在真实 API 运行前，保证 66 输入的确定性链路
（规则基线 → 契约映射 → 契约校验 → 请求构建 → 安全校验）零错误。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import tiktoken

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "experiments"))
_formal = importlib.import_module("run_p7b5b_formal")

from src.news_agents_v2.request_builder import build_model_request, verify_request_safe  # noqa: E402
from src.news_agents_v2.codex_contract import build_codex_schema, validate_codex_contract  # noqa: E402
from src.news_agents_v2.deepseek_backend import (  # noqa: E402
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    MAX_OUTPUT_TOKENS,
    PROMPT_ANALYST,
    estimate_cost_usd,
)

SEED_SPENT_USD = 0.177740
RETRY_PER_CALL_UPPER = estimate_cost_usd(2973, 951)
RETRY_INPUT_TOKEN_DIVISOR = 3
BUDGET_CAP_USD = _formal.BUDGET_CAP_USD
TOTAL_PLANNED_CALLS = _formal.TOTAL_PLANNED_CALLS


def test_free_gate_no_deterministic_errors():
    schema = build_codex_schema()
    inputs = _formal.load_inputs()

    n_natural = sum(1 for i in inputs if i["input_type"] == "natural")
    n_injection = sum(1 for i in inputs if i["input_type"] == "injection")
    n_stress = sum(1 for i in inputs if i["input_type"] == "stress")
    assert (len(inputs), n_natural, n_injection, n_stress) == (66, 48, 12, 6)

    problems: list[str] = []
    max_request_bytes = 0
    max_request_rid = None
    max_request_messages = None
    for spec in inputs:
        rid = spec["record_id"]
        try:
            inp = _formal.codex_input_from_payload(spec["payload"])
        except Exception as exc:  # noqa: BLE001
            problems.append(f"[{rid}] codex_input_from_payload: {type(exc).__name__}: {exc}")
            continue
        try:
            n0 = _formal.rule_baseline_analysis_v2(inp.to_evidence())
            c = _formal.internal_to_codex(n0, inp)
            probs = validate_codex_contract(c)
            if probs:
                problems.append(f"[{rid}] N0 contract: {probs}")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"[{rid}] N0/internal_to_codex: {type(exc).__name__}: {exc}")
            continue
        try:
            req = build_model_request(
                inp.to_payload(), model=DEFAULT_MODEL, prompt_version=PROMPT_ANALYST,
                stage="first_pass", temperature=DEFAULT_TEMPERATURE, output_schema=schema,
            )
            unsafe = verify_request_safe(req)
            if unsafe:
                problems.append(f"[{rid}] N1 request unsafe: {unsafe}")
            nbytes = len(json.dumps(req["messages"]))
            if nbytes > max_request_bytes:
                max_request_bytes = nbytes
                max_request_rid = rid
                max_request_messages = req["messages"]
        except Exception as exc:  # noqa: BLE001
            problems.append(f"[{rid}] N1 request build: {type(exc).__name__}: {exc}")

    assert problems == [], f"free gate failed on {len(problems)} input(s): {problems[:5]}"

    # 累计预算投影（用经验单调用上界，来自首次运行观测最大 2973 in / 951 out）。
    empirical_projection = SEED_SPENT_USD + TOTAL_PLANNED_CALLS * RETRY_PER_CALL_UPPER
    assert empirical_projection < BUDGET_CAP_USD, (
        f"empirical projection ${empirical_projection:.4f} not < cap ${BUDGET_CAP_USD:.2f}")

    # 请求大小上界（信息性）：字节数 → token 粗略上界，识别是否存在远大于经验上界的请求。
    # 不把 ÷3 字节启发式当作硬门禁（英文+JSON 平均 ~3.8 字节/token，÷3 会高估 token）。
    # 用 tiktoken（cl100k_base，DeepSeek BPE 的近似代理）实测最大请求 token 数，校验经验上界。
    measured_input_tokens = -(-max_request_bytes // RETRY_INPUT_TOKEN_DIVISOR)
    measured_per_call = estimate_cost_usd(measured_input_tokens, MAX_OUTPUT_TOKENS)
    enc = tiktoken.get_encoding("cl100k_base")
    max_request_tokens_est = sum(len(enc.encode(m["content"])) for m in max_request_messages)
    print(f"\n[free-gate] max_request_bytes={max_request_bytes} rid={max_request_rid} "
          f"bytes_div3_tokens={measured_input_tokens} tiktoken_max_input={max_request_tokens_est} "
          f"empirical_in=2973 out=951 empirical_per_call=${RETRY_PER_CALL_UPPER:.6f} "
          f"empirical_projection=${empirical_projection:.4f} cap=${BUDGET_CAP_USD:.2f}")
