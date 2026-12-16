"""Append-only Parquet store for expert signals (Gate 3B-1).

Records are keyed by ``(expert_id, symbol, date, signal_version)``. Appending is
idempotent for an identical key, but appending the same ``(expert_id, symbol,
date)`` with a *different* ``signal_version`` is refused rather than silently
overwritten.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

from .signal import SIGNAL_COLUMNS

# Identity key excluding the version (used to detect version conflicts).
IDENTITY_COLUMNS = ["expert_id", "symbol", "date"]


class ExpertSignalStore:
    def __init__(self, path) -> None:
        self.path = Path(path)

    def load(self) -> pd.DataFrame:
        """Return the persisted records (empty frame with schema if none)."""
        if not self.path.exists():
            return pd.DataFrame(columns=SIGNAL_COLUMNS)
        df = pd.read_parquet(self.path)
        if df.empty:
            return pd.DataFrame(columns=SIGNAL_COLUMNS)
        return df[SIGNAL_COLUMNS].reset_index(drop=True)

    def append(self, frame: pd.DataFrame) -> Dict[str, object]:
        """Append new records, refusing version conflicts.

        Returns ``{"appended": int, "skipped": int, "conflicts": int}``.
        """
        new = frame[SIGNAL_COLUMNS].copy().reset_index(drop=True)
        if new.empty:
            return {"appended": 0, "skipped": 0, "conflicts": 0}

        existing = self.load()
        if existing.empty:
            self._write(new)
            return {"appended": len(new), "skipped": 0, "conflicts": 0}

        existing_versions: Dict[Tuple, set] = {}
        for _, r in existing.iterrows():
            key = tuple(r[c] for c in IDENTITY_COLUMNS)
            existing_versions.setdefault(key, set()).add(r["signal_version"])

        append_rows: List[dict] = []
        skipped = 0
        conflicts = 0
        for _, r in new.iterrows():
            key = tuple(r[c] for c in IDENTITY_COLUMNS)
            version = r["signal_version"]
            if key in existing_versions:
                if version in existing_versions[key]:
                    skipped += 1
                    continue
                conflicts += 1
                continue
            append_rows.append(r.to_dict())

        if conflicts:
            raise ValueError(
                f"refusing to overwrite {conflicts} existing signal(s) with a "
                f"different signal_version"
            )

        if append_rows:
            appended = pd.DataFrame(append_rows)[SIGNAL_COLUMNS]
            combined = pd.concat([existing, appended], ignore_index=True)
            self._write(combined)
        else:
            appended = pd.DataFrame(columns=SIGNAL_COLUMNS)

        return {"appended": len(append_rows), "skipped": skipped, "conflicts": 0}

    def _write(self, df: pd.DataFrame) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(self.path, index=False)
