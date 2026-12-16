"""Risk Optimizer v1 frozen constants (P5A).

These are the protocol-fixed research parameters for this round. They are
intentionally module constants (not read from ``config.json``) so the P5B
experiment cannot accidentally drift them without a protocol change.
"""
from __future__ import annotations

# --- Volatility targeting (R1) ---
TARGET_VOL = 0.15          # target annualized volatility (15%)
VOL_WINDOW = 60            # trailing daily-return window (trading days)
MIN_VOL_RETURNS = 30       # minimum valid returns required to estimate vol
TRADING_DAYS = 252         # annualization factor (sqrt(252))

# --- Turnover control (R2) ---
TURNOVER_BUDGET = 0.20     # one-sided turnover budget per rebalance

# --- Weight vector ---
CASH_KEY = "CASH"          # explicit cash key in full weight vectors

# --- Overlay modes ---
R0 = "r0"                        # raw portfolio (no risk control)
R1 = "r1"                        # volatility targeting only
R2 = "r2"                        # turnover control only
R3 = "r3"                        # volatility targeting then turnover control
FIXED_EXPOSURE = "fixed_exposure"  # constant exposure from calibration-mean R1
MODES = (R0, R1, R2, R3, FIXED_EXPOSURE)

# --- Volatility-estimate fallback reasons ---
FALLBACK_INSUFFICIENT = "insufficient_history"
FALLBACK_INVALID = "invalid_volatility"
FALLBACK_MISSING = "missing_data"
