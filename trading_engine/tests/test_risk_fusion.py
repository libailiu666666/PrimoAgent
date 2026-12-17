"""T4 AI 安全风险融合模块单元测试。"""
from __future__ import annotations

import pytest

from trading_engine.risk_fusion import RiskFusionConfig, fuse_ai_safety_risk


@pytest.mark.parametrize(
    "risk_level,base_pos,expected_sig,expected_pos,expected_ai_adj",
    [
        ("none", 60.0, "BUY", 60.0, False),
        ("low", 60.0, "BUY", 60.0, False),
        ("medium", 60.0, "BUY", 42.0, True),
        ("high", 60.0, "BUY", 18.0, True),
        ("critical", 60.0, "HOLD", 0.0, True),
    ],
)
def test_buy_position_scaling_across_risk_levels(
    risk_level, base_pos, expected_sig, expected_pos, expected_ai_adj
):
    res = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=80.0,
        base_position=base_pos,
        risk_level=risk_level,
        enable_ai_safety=True,
    )
    assert res["original_signal"] == "BUY"
    assert res["original_position"] == 80.0
    assert res["base_signal"] == "BUY"
    assert res["base_position"] == base_pos
    assert res["final_signal"] == expected_sig
    assert res["final_position"] == pytest.approx(expected_pos)
    assert res["ai_risk_adjusted"] is expected_ai_adj
    assert res["position_unit"] == "available_cash_pct"
    assert len(res["reason"]) >= 1


def test_buy_zero_position_converts_to_hold():
    res = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=0.0,
        base_position=0.0,
        risk_level="medium",
        enable_ai_safety=True,
    )
    assert res["final_signal"] == "HOLD"
    assert res["final_position"] == 0.0


def test_sell_and_stop_loss_execute_independently():
    for lvl in ("medium", "high", "critical", "unknown"):
        res_sell = fuse_ai_safety_risk(
            original_signal="SELL",
            base_signal="SELL",
            original_position=50.0,
            base_position=50.0,
            risk_level=lvl,
            enable_ai_safety=True,
        )
        assert res_sell["final_signal"] == "SELL"
        assert res_sell["final_position"] == 50.0
        assert res_sell["position_unit"] == "held_position_pct"
        assert res_sell["ai_risk_adjusted"] is False

    res_sl = fuse_ai_safety_risk(
        original_signal="HOLD",
        base_signal="SELL",
        original_position=0.0,
        base_position=100.0,
        risk_level="critical",
        enable_ai_safety=True,
        is_stop_loss=True,
    )
    assert res_sl["final_signal"] == "SELL"
    assert res_sl["final_position"] == 100.0
    assert res_sl["is_stop_loss"] is True


def test_hold_never_becomes_buy():
    for lvl in ("none", "low", "medium", "high", "critical", "unknown"):
        res = fuse_ai_safety_risk(
            original_signal="HOLD",
            base_signal="HOLD",
            original_position=0.0,
            base_position=0.0,
            risk_level=lvl,
            enable_ai_safety=True,
        )
        assert res["final_signal"] == "HOLD"
        assert res["final_position"] == 0.0


def test_disable_ai_safety_preserves_traditional_risk():
    res = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=80.0,
        base_position=30.0,
        risk_level="critical",
        enable_ai_safety=False,
    )
    assert res["final_signal"] == "BUY"
    assert res["final_position"] == 30.0
    assert res["ai_safety_enabled"] is False
    assert res["ai_risk_adjusted"] is False
    assert res["risk_adjusted"] is True  # 保留传统风控引起的 80 -> 30 标记


def test_unknown_risk_keeps_base_decision_with_warning():
    res = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=60.0,
        base_position=60.0,
        risk_level="unknown",
        enable_ai_safety=True,
    )
    assert res["final_signal"] == "BUY"
    assert res["final_position"] == 60.0
    assert res["risk_level"] == "unknown"
    assert len(res["warnings"]) >= 1
    assert "unknown" in res["warnings"][0]


def test_no_double_attenuation_when_already_applied():
    first = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=60.0,
        base_position=60.0,
        risk_level="high",
        enable_ai_safety=True,
    )
    assert first["final_position"] == 18.0
    second = fuse_ai_safety_risk(
        original_signal=first["original_signal"],
        base_signal=first["final_signal"],
        original_position=first["original_position"],
        base_position=first["final_position"],
        risk_level="high",
        enable_ai_safety=True,
        already_applied=first["ai_safety_applied"],
    )
    assert second["final_position"] == 18.0
    assert len(second["warnings"]) >= 1


def test_custom_risk_fusion_config():
    cfg = RiskFusionConfig(multipliers={"none": 1.0, "low": 0.9, "medium": 0.5, "high": 0.2, "critical": 0.0})
    res = fuse_ai_safety_risk(
        original_signal="BUY",
        base_signal="BUY",
        original_position=50.0,
        base_position=50.0,
        risk_level="medium",
        enable_ai_safety=True,
        config=cfg,
    )
    assert res["final_position"] == 25.0
