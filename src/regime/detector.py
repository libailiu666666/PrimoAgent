"""Deterministic point-in-time market regime detector (Gate 3A).

Frozen inputs (PIT_FROZEN_SPEC-aligned): SPY close / SMA50 / SMA200, SPY
252-day rolling drawdown, and VIX. Every input at day ``T`` is drawn from data
with ``known_at <= feature_as_of`` where ``feature_as_of = close_time_utc(T)``.

Signals (each in {-1, 0, +1})::

    trend       +1  close > SMA200 and SMA50 > SMA200
                -1  close < SMA200 and SMA50 < SMA200
                 0  otherwise

    drawdown    +1  dd >  -5%
                 0  -15% < dd <= -5%
                -1  dd <= -15%

    volatility  +1  VIX <= train_q40
                 0  train_q40 < VIX < train_q70
                -1  VIX >= train_q70

    regime_score = trend + drawdown + volatility        (in {-3 .. +3})
    score >= +2 -> Bull ;  score <= -2 -> Bear ;  else Neutral

Persistence: a new regime must be observed for 3 consecutive trading days
before the reported state switches (a causal lag filter; it only reads current
and past raw states). The VIX quantiles are frozen from the fold's train period
only and never re-fit on calibration/test data.
"""
from __future__ import annotations

import hashlib
from typing import List, Optional, Sequence

import pandas as pd

from ..data.contracts import close_time_utc

BULL = "Bull"
BEAR = "Bear"
NEUTRAL = "Neutral"

DD_POSITIVE_PCT = -5.0
DD_NEGATIVE_PCT = -15.0
V_POS_QUANTILE = 0.40
V_NEG_QUANTILE = 0.70
SCORE_BULL = 2
SCORE_BEAR = -2

OUTPUT_COLUMNS = [
    "feature_as_of",
    "regime",
    "regime_score",
    "trend_signal",
    "drawdown_signal",
    "volatility_signal",
    "spy_close",
    "sma50",
    "sma200",
    "drawdown",
    "vix",
    "train_vix_q40",
    "train_vix_q70",
    "threshold_version",
]


def _trend_signal(close: float, sma50, sma200) -> int:
    if pd.isna(close) or pd.isna(sma50) or pd.isna(sma200):
        return 0
    if close > sma200 and sma50 > sma200:
        return 1
    if close < sma200 and sma50 < sma200:
        return -1
    return 0


def _drawdown_pct(close: float, rolling_max) -> float:
    if pd.isna(close) or pd.isna(rolling_max) or rolling_max <= 0:
        return float("nan")
    return (close / rolling_max - 1.0) * 100.0


def _drawdown_signal(dd_pct: float) -> int:
    if pd.isna(dd_pct):
        return 0
    if dd_pct > DD_POSITIVE_PCT:
        return 1
    if dd_pct <= DD_NEGATIVE_PCT:
        return -1
    return 0


def _volatility_signal(vix: float, q40: float, q70: float) -> int:
    if pd.isna(vix):
        return 0
    if vix <= q40:
        return 1
    if vix >= q70:
        return -1
    return 0


def _classify(score: int) -> str:
    if score >= SCORE_BULL:
        return BULL
    if score <= SCORE_BEAR:
        return BEAR
    return NEUTRAL


def _persist(raw_regimes: Sequence[str], persistence: int) -> List[str]:
    """Apply the 3-day persistence filter to a raw regime sequence.

    A new state becomes the reported state only after it has been the raw state
    for ``persistence`` consecutive days. Causal: each output depends only on the
    current and earlier raw states.
    """
    reported: List[str] = []
    current: Optional[str] = None
    candidate: Optional[str] = None
    cand_count = 0
    for raw in raw_regimes:
        if current is None:
            current = raw
        elif raw == current:
            candidate = None
            cand_count = 0
        else:
            if raw == candidate:
                cand_count += 1
            else:
                candidate = raw
                cand_count = 1
            if cand_count >= persistence:
                current = candidate
                candidate = None
                cand_count = 0
        reported.append(current)
    return reported


class RegimeDetector:
    """PIT-safe, deterministic market regime detector.

    ``fit`` freezes the VIX q40/q70 from a train-period VIX series; ``detect_series``
    then labels an ordered list of trading dates using only trailing data.
    """

    def __init__(
        self,
        enabled: bool = True,
        dd_window: int = 252,
        sma_fast: int = 50,
        sma_slow: int = 200,
        persistence: int = 3,
    ) -> None:
        self.enabled = bool(enabled)
        self.dd_window = int(dd_window)
        self.sma_fast = int(sma_fast)
        self.sma_slow = int(sma_slow)
        self.persistence = int(persistence)
        if self.persistence < 1:
            raise ValueError("persistence must be >= 1")

        self._q40: Optional[float] = None
        self._q70: Optional[float] = None
        self._threshold_version: Optional[str] = None
        self._train_start: Optional[pd.Timestamp] = None
        self._train_end: Optional[pd.Timestamp] = None

    # ------------------------------------------------------------------ fit

    def fit(self, vix_train: pd.Series, train_start, train_end) -> str:
        """Freeze VIX q40/q70 from the train-period VIX series.

        ``vix_train`` must contain only the fold's train window. Calibration and
        test data must never be passed here.
        """
        if not self.enabled:
            self._threshold_version = "disabled"
            return self._threshold_version

        vix = pd.to_numeric(vix_train, errors="coerce").dropna()
        if vix.empty:
            raise ValueError("RegimeDetector.fit: empty VIX train series")

        self._q40 = float(vix.quantile(V_POS_QUANTILE))
        self._q70 = float(vix.quantile(V_NEG_QUANTILE))
        self._train_start = pd.Timestamp(train_start).normalize()
        self._train_end = pd.Timestamp(train_end).normalize()
        self._threshold_version = self._compute_version()
        return self._threshold_version

    def _compute_version(self) -> str:
        payload = "|".join(
            [
                self._train_start.date().isoformat(),
                self._train_end.date().isoformat(),
                f"{self._q40:.8f}",
                f"{self._q70:.8f}",
            ]
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @property
    def threshold_version(self) -> Optional[str]:
        return self._threshold_version

    @property
    def thresholds(self) -> dict:
        """Frozen thresholds for manifest/diagnostics traceability."""
        return {
            "q40": self._q40,
            "q70": self._q70,
            "train_start": self._train_start.date().isoformat()
            if self._train_start is not None
            else None,
            "train_end": self._train_end.date().isoformat()
            if self._train_end is not None
            else None,
            "threshold_version": self._threshold_version,
        }

    # -------------------------------------------------------------- detection

    def detect_series(
        self, spy_close: pd.Series, vix: pd.Series, dates: Sequence[pd.Timestamp]
    ) -> pd.DataFrame:
        """Label ``dates`` in ascending order with the persisted regime.

        ``spy_close`` / ``vix`` are series indexed by trading date. Each output row
        for day ``T`` is computed from data at indices <= ``T`` only (trailing
        rolling windows + a causal persistence state machine), so no future bar can
        influence an earlier label.
        """
        dates = sorted(pd.Timestamp(d).normalize() for d in dates)
        if not dates:
            return pd.DataFrame(columns=["date", *OUTPUT_COLUMNS])

        if not self.enabled:
            return self._disabled_frame(spy_close, vix, dates)

        if self._q40 is None or self._q70 is None:
            raise RuntimeError("RegimeDetector.fit() must be called before detect_series()")

        # Rolling indicators must be computed on the FULL series so that a
        # trailing window at a test date can draw on pre-test history. Slicing
        # first would silently reset the window and starve early test days.
        spy = pd.to_numeric(spy_close, errors="coerce")
        vx_full = pd.to_numeric(vix, errors="coerce")
        sma50_full = spy.rolling(self.sma_fast).mean()
        sma200_full = spy.rolling(self.sma_slow).mean()
        dd_full = (spy / spy.rolling(self.dd_window).max() - 1.0) * 100.0

        close = spy.reindex(dates)
        sma50 = sma50_full.reindex(dates)
        sma200 = sma200_full.reindex(dates)
        dd = dd_full.reindex(dates)
        vx = vx_full.reindex(dates)

        raw_signals = []
        for i in range(len(dates)):
            c = float(close.iloc[i])
            s50 = float(sma50.iloc[i])
            s200 = float(sma200.iloc[i])
            dd_i = float(dd.iloc[i])
            v = float(vx.iloc[i])

            t = _trend_signal(c, s50, s200)
            ds = _drawdown_signal(dd_i)
            vs = _volatility_signal(v, self._q40, self._q70)
            score = t + ds + vs
            raw_signals.append((t, dd_i, ds, vs, score, _classify(score)))

        persisted = _persist([r[5] for r in raw_signals], self.persistence)

        rows = []
        for i, d in enumerate(dates):
            t, dd, ds, vs, score, _raw = raw_signals[i]
            rows.append(
                {
                    "date": d,
                    "feature_as_of": close_time_utc(d).isoformat(),
                    "regime": persisted[i],
                    "regime_score": score,
                    "trend_signal": t,
                    "drawdown_signal": ds,
                    "volatility_signal": vs,
                    "spy_close": float(close.iloc[i]),
                    "sma50": float(sma50.iloc[i]),
                    "sma200": float(sma200.iloc[i]),
                    "drawdown": dd,
                    "vix": float(vx.iloc[i]),
                    "train_vix_q40": self._q40,
                    "train_vix_q70": self._q70,
                    "threshold_version": self._threshold_version,
                }
            )

        out = pd.DataFrame(rows)
        return out.set_index("date")[OUTPUT_COLUMNS]

    def _disabled_frame(
        self, spy_close: pd.Series, vix: pd.Series, dates: Sequence[pd.Timestamp]
    ) -> pd.DataFrame:
        """Uniform Neutral output when the detector is disabled."""
        close = pd.to_numeric(spy_close.reindex(dates), errors="coerce")
        vx = pd.to_numeric(vix.reindex(dates), errors="coerce")
        rows = []
        for i, d in enumerate(dates):
            rows.append(
                {
                    "date": d,
                    "feature_as_of": close_time_utc(d).isoformat(),
                    "regime": NEUTRAL,
                    "regime_score": 0,
                    "trend_signal": 0,
                    "drawdown_signal": 0,
                    "volatility_signal": 0,
                    "spy_close": float(close.iloc[i]),
                    "sma50": float("nan"),
                    "sma200": float("nan"),
                    "drawdown": float("nan"),
                    "vix": float(vx.iloc[i]),
                    "train_vix_q40": float("nan"),
                    "train_vix_q70": float("nan"),
                    "threshold_version": "disabled",
                }
            )
        out = pd.DataFrame(rows)
        return out.set_index("date")[OUTPUT_COLUMNS]
