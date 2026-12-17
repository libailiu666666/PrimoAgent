"""交付包冒烟测试（轻量，无需大体积冻结输入/API）。

验证离线演示数据包的完整性、冻结 LLM 结果口径、以及统一入口存在性。
可在主仓库或交付目录内运行。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def test_frozen_results_present_and_correct():
    f = ROOT / "demo" / "data" / "frozen_results.json"
    assert f.exists(), "demo/data/frozen_results.json 缺失"
    fr = _load(f)
    llm = fr["llm_news"]
    assert llm["strict_correct_completion"] == {
        "N0": "0/48 (0.00%)",
        "N1": "15/48 (31.25%)",
        "N2": "13/48 (27.08%)",
        "N3": "15/48 (31.25%)",
    }
    assert llm["n3_vs_n2"]["mcnemar_exact_p"] == 0.5
    assert llm["n3_vs_n2"]["point_estimate_pp"] == 4.17
    # 不宣称审计优越的结论必须保留
    assert "未确证" in llm["n3_vs_n2"]["conclusion"]


def test_sample_passport_valid():
    f = ROOT / "demo" / "data" / "passports" / "sample_b1_r0.json"
    assert f.exists(), "样例 Passport 缺失"
    records = _load(f)
    assert isinstance(records, list) and len(records) >= 1
    p = records[0]
    for key in ("passport_id", "decision_body", "execution"):
        assert key in p
    assert "experts" in p["decision_body"]
    assert "constraint_checks" in p["execution"]


def test_replay_cases_present():
    d = ROOT / "demo" / "data" / "replay"
    assert d.exists()
    cases = list(d.glob("*.json"))
    assert len(cases) >= 5, f"回放案例不足，仅 {len(cases)} 个"


def test_results_csv_present():
    for name in ("p3_results.csv", "p5b_results.csv"):
        f = ROOT / "demo" / "data" / name
        assert f.exists(), f"{name} 缺失"
        header = f.read_text(encoding="utf-8").splitlines()[0]
        assert len(header) > 0


def test_figures_present():
    d = ROOT / "demo" / "data" / "figures"
    assert d.exists()
    pngs = list(d.glob("*.png"))
    assert len(pngs) >= 10, f"图表不足，仅 {len(pngs)} 张"


def test_entry_point_present():
    assert (ROOT / "finsentinel.py").exists(), "统一入口 finsentinel.py 缺失"
    assert (ROOT / "demo" / "run_demo.py").exists(), "demo 运行器缺失"
    assert (ROOT / "README.md").exists(), "README 缺失"
    assert (ROOT / "src").exists(), "src/ 缺失"


def test_frozen_results_do_not_fabricate_superiority():
    fr = _load(ROOT / "demo" / "data" / "frozen_results.json")
    # 动态权重无正增量、专家无 alpha 必须保留为负向结果
    items = " ".join(fr["ablation"]["items"])
    assert "无正增量" in items
    assert "alpha" in items
