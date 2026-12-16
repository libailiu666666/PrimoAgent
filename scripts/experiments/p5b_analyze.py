#!/usr/bin/env python
"""Ad-hoc P5B diagnostic summary (read-only, no artifacts written)."""
from __future__ import annotations

import pandas as pd

D = "output/risk_experiments/p5b_v1"


def main() -> None:
    diag = pd.read_csv(f"{D}/risk_diagnostics.csv")
    d10 = diag[diag["cost_bps"] == 10]

    vol = d10[d10["mode"].isin(["r1", "r3"])]
    print("=== vol-target trigger statistics (@10bps, R1+R3) ===")
    print("total vol decisions:", len(vol))
    print(vol["vol_reason"].fillna("(empty=success)").value_counts().to_string())
    k = vol["vol_scale_k"]
    print("k<1 (de-levered):", int((k < 1.0).sum()), " k==1 (no scale):", int((k >= 1.0).sum()))
    print("mean k:", round(k.mean(), 4), " median k:", round(k.median(), 4))

    to = d10[d10["mode"].isin(["r2", "r3"])]
    print("\n=== turnover control statistics (R2+R3, @10bps) ===")
    print("total turnover decisions:", len(to))
    print("controlled (eta<1):", int(to["turnover_controlled"].sum()),
          " first_build:", int(to["first_build"].sum()))
    print("mean eta:", round(to["turnover_eta"].mean(), 4))

    flags = d10[d10["flags"].str.contains("risk_target_not_reached", na=False)]
    print("\nrisk_target_not_reached decisions (R3):", len(flags))


if __name__ == "__main__":
    main()
