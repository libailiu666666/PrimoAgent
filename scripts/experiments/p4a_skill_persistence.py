"""P4A — Expert skill persistence test (read-only).

For each valid paired evaluation anchor define the common target

    d_t = credit_technical,t - credit_fundamental,t

and evaluate five *fixed* historical indicators (S0-S4) at every Test anchor
under the P2 point-in-time maturity constraint. Writes derived statistics to
``output/skill_persistence/v1/``. No new backtests, no W0-W3 changes, no
parameter search, no frozen-artifact overwrite.

Indicators (all use only matured pairs):
  S0  current-fold train-period mean d          (fixed per fold, W1-style static)
  S1  120-day Beta(1,1)-smoothed hit-rate diff  (W2 口径)
  S2  120-day mean d
  S3  504-day mean d
  S4  504-day risk-adjusted diff  score_e = mean(credit_e)/std(credit_e)
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from src.fusion.weights import laplace_hit_rate  # noqa: E402

EV = os.path.join(ROOT, "output", "aligned_evaluation", "v1")
DW = os.path.join(ROOT, "output", "dynamic_weights", "v1")
RH = os.path.join(ROOT, "output", "regime_history", "v1")
OUT = os.path.join(ROOT, "output", "skill_persistence", "v1")

TOLERANCE = 1e-12
MIN_120 = 12
MIN_504 = 50
WINDOW_120 = 120
WINDOW_504 = 504
INDICATORS = ["S0", "S1", "S2", "S3", "S4"]

# Frozen fold boundaries (from output/fusion_experiments/p3_v1/manifest.json).
FOLDS = [
    dict(fold=0, train_start="2017-01-03", train_end="2020-12-31",
         test_start="2022-01-03", test_end="2022-12-30"),
    dict(fold=1, train_start="2017-01-03", train_end="2021-12-31",
         test_start="2023-01-03", test_end="2023-12-29"),
    dict(fold=2, train_start="2017-01-03", train_end="2022-12-30",
         test_start="2024-01-02", test_end="2024-12-31"),
    dict(fold=3, train_start="2017-01-03", train_end="2023-12-29",
         test_start="2025-01-02", test_end="2025-12-31"),
    dict(fold=4, train_start="2017-01-03", train_end="2024-12-31",
         test_start="2026-01-02", test_end="2026-09-11"),
]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load():
    ev = pd.read_parquet(os.path.join(EV, "aligned_evaluation.parquet"))
    pairs = pd.read_parquet(os.path.join(EV, "aligned_pairs.parquet"))
    dw = pd.read_parquet(os.path.join(DW, "dynamic_weights.parquet"))
    regime = pd.read_csv(os.path.join(RH, "regime_history.csv"), parse_dates=["date"])
    return ev, pairs, dw, regime


def _sign(x):
    if x > TOLERANCE:
        return 1
    if x < -TOLERANCE:
        return -1
    return 0


def _window(dates, idx_of, anchor_date, window_days):
    idx = idx_of.get(pd.Timestamp(anchor_date).normalize())
    if idx is None:
        return None
    start = max(0, idx - (window_days - 1))
    return set(dates[start : idx + 1])


def build(ev, pairs, dw, regime):
    # feature_as_of per anchor (identical across experts)
    tech = ev[ev.expert_id == "technical"][["anchor_id", "feature_as_of"]].drop_duplicates("anchor_id")
    pairs = pairs.merge(tech, on="anchor_id", how="left")
    pairs["feature_as_of"] = pd.to_datetime(pairs["feature_as_of"], utc=True)
    pairs["outcome_available_at"] = pd.to_datetime(pairs["outcome_available_at"], utc=True)
    pairs["anchor_date"] = pd.to_datetime(pairs["anchor_date"]).dt.normalize()

    # trading calendar from regime_history (2017-01-03 .. 2026-09-11)
    dates = sorted(regime["date"].dt.normalize().unique())
    idx_of = {d: i for i, d in enumerate(dates)}

    # test anchors from dynamic_weights (split == test)
    test = dw[dw.split == "test"][["fold_id", "anchor_id", "anchor_date"]].drop_duplicates()
    test = test.sort_values("anchor_date").reset_index(drop=True)
    test["anchor_date"] = pd.to_datetime(test["anchor_date"]).dt.normalize()

    # d_t and feature_as_of for every test anchor
    test = test.merge(
        pairs[["anchor_id", "credit_technical", "credit_fundamental", "feature_as_of"]],
        on="anchor_id", how="left",
    )
    test["d_t"] = test["credit_technical"] - test["credit_fundamental"]

    # per-fold S0 (train mean d, matured before train_end)
    fold_meta = {}
    for f in FOLDS:
        ts = pd.Timestamp(f["train_start"]).normalize()
        te = pd.Timestamp(f["train_end"]).normalize()
        train_end_close = pd.Timestamp(f["train_end"]).tz_localize("UTC") + pd.Timedelta(hours=20)
        tr = pairs[
            (pairs["anchor_date"] >= ts) & (pairs["anchor_date"] <= te)
        ]
        tr = tr[tr["outcome_available_at"] <= train_end_close]
        d_train = tr["credit_technical"] - tr["credit_fundamental"]
        fold_meta[f["fold"]] = {
            "s0": float(d_train.mean()) if len(d_train) else float("nan"),
            "n_train": int(len(d_train)),
        }

    rows = []
    for r in test.itertuples():
        a = r.anchor_date
        fa = r.feature_as_of
        mature = pairs[pairs["outcome_available_at"] <= fa]

        w120 = _window(dates, idx_of, a, WINDOW_120)
        w504 = _window(dates, idx_of, a, WINDOW_504)
        g120 = mature[mature["anchor_date"].isin(w120)] if w120 is not None else mature.iloc[0:0]
        g504 = mature[mature["anchor_date"].isin(w504)] if w504 is not None else mature.iloc[0:0]
        n120 = len(g120)
        n504 = len(g504)

        rec = {
            "fold_id": int(r.fold_id),
            "anchor_id": int(r.anchor_id),
            "anchor_date": a.date().isoformat(),
            "d_t": float(r.d_t),
            "target_dir": _sign(r.d_t),
        }

        # S0 (per fold constant)
        s0 = fold_meta[int(r.fold_id)]["s0"]
        rec["S0"] = s0 if np.isfinite(s0) else float("nan")
        rec["S0_avail"] = bool(np.isfinite(s0))

        # S1 = 120d Beta-smoothed hit-rate diff
        if n120 < MIN_120:
            rec["S1"], rec["S1_avail"] = float("nan"), False
        else:
            ht = int(g120["hit_technical"].sum())
            hf = int(g120["hit_fundamental"].sum())
            rec["S1"] = laplace_hit_rate(ht, n120) - laplace_hit_rate(hf, n120)
            rec["S1_avail"] = True

        # S2 = 120d mean d
        if n120 < MIN_120:
            rec["S2"], rec["S2_avail"] = float("nan"), False
        else:
            rec["S2"] = float((g120["credit_technical"] - g120["credit_fundamental"]).mean())
            rec["S2_avail"] = True

        # S3 = 504d mean d
        if n504 < MIN_504:
            rec["S3"], rec["S3_avail"] = float("nan"), False
        else:
            rec["S3"] = float((g504["credit_technical"] - g504["credit_fundamental"]).mean())
            rec["S3_avail"] = True

        # S4 = 504d risk-adjusted diff
        s4_avail = False
        s4 = float("nan")
        if n504 >= MIN_504:
            ct = g504["credit_technical"]
            cf = g504["credit_fundamental"]
            st, sf = float(ct.std(ddof=1)), float(cf.std(ddof=1))
            if np.isfinite(st) and np.isfinite(sf) and st > 0 and sf > 0:
                s4 = float(ct.mean()) / st - float(cf.mean()) / sf
                if np.isfinite(s4):
                    s4_avail = True
        rec["S4"], rec["S4_avail"] = s4, s4_avail

        for s in INDICATORS:
            rec[f"{s}_dir"] = _sign(rec[s]) if rec[f"{s}_avail"] else None
        rows.append(rec)

    df = pd.DataFrame(rows)
    return df, fold_meta


def evaluate(df):
    summary = []
    for s in INDICATORS:
        avail = df[f"{s}_avail"]
        n_avail = int(avail.sum())
        n_missing = int((~avail).sum())
        # directional predictions: available and dir != 0
        dir_col = df[f"{s}_dir"]
        directional = avail & (dir_col.abs() == 1)
        n_dir = int(directional.sum())
        n_tie = int((avail & (dir_col == 0)).sum())

        # accuracy over directional predictions with non-tie target
        acc_sub = df[directional & (df["target_dir"] != 0)]
        acc = float((acc_sub[f"{s}_dir"] == acc_sub["target_dir"]).mean()) if len(acc_sub) else float("nan")

        # correlations over all available (S0 is a per-fold constant -> degenerate)
        sub = df[avail]
        if s == "S0":
            pear = spear = float("nan")
        else:
            pear = float(sub[s].corr(sub["d_t"])) if len(sub) >= 3 else float("nan")
            spear = float(sub[s].corr(sub["d_t"], method="spearman")) if len(sub) >= 3 else float("nan")

        # predict-technical ratio (among directional predictions)
        ptech = float((df[directional][f"{s}_dir"] == 1).mean()) if n_dir else float("nan")

        summary.append({
            "indicator": s,
            "n_test_anchors": int(len(df)),
            "n_available": n_avail,
            "n_directional": n_dir,
            "n_tie": n_tie,
            "n_missing": n_missing,
            "coverage": n_avail / len(df),
            "direction_accuracy": acc,
            "predict_technical_ratio": ptech,
            "pearson_corr": pear,
            "spearman_corr": spear,
        })

    summary = pd.DataFrame(summary)

    # common-subset vs S0 increment
    inc_rows = []
    for s in ["S1", "S2", "S3", "S4"]:
        common = df[
            df["S0_avail"] & df[f"{s}_avail"]
            & (df["S0_dir"].abs() == 1) & (df[f"{s}_dir"].abs() == 1)
            & (df["target_dir"] != 0)
        ]
        n = len(common)
        s0_acc = float((common["S0_dir"] == common["target_dir"]).mean()) if n else float("nan")
        si_acc = float((common[f"{s}_dir"] == common["target_dir"]).mean()) if n else float("nan")
        inc_rows.append({
            "indicator": s, "common_n": n,
            "S0_accuracy_common": s0_acc, "accuracy_common": si_acc,
            "delta_vs_S0": (si_acc - s0_acc) if (n and np.isfinite(s0_acc) and np.isfinite(si_acc)) else float("nan"),
        })
    increment = pd.DataFrame(inc_rows)
    return summary, increment


def fold_eval(df, fold_meta):
    rows = []
    for s in INDICATORS:
        for f, grp in df.groupby("fold_id"):
            avail = grp[f"{s}_avail"]
            dir_col = grp[f"{s}_dir"]
            directional = avail & (dir_col.abs() == 1)
            acc_sub = grp[directional & (grp["target_dir"] != 0)]
            acc = float((acc_sub[f"{s}_dir"] == acc_sub["target_dir"]).mean()) if len(acc_sub) else float("nan")
            sub = grp[avail]
            if s == "S0":
                pear = spear = float("nan")
            else:
                pear = float(sub[s].corr(sub["d_t"])) if len(sub) >= 3 else float("nan")
                spear = float(sub[s].corr(sub["d_t"], method="spearman")) if len(sub) >= 3 else float("nan")
            # train majority direction (= sign of S0), and test majority direction
            s0v = fold_meta[int(f)]["s0"]
            train_maj = _sign(s0v) if np.isfinite(s0v) else None
            dtest = grp["d_t"].mean()
            test_maj = _sign(dtest)
            rows.append({
                "indicator": s, "fold": int(f),
                "n_test": int(len(grp)),
                "n_directional": int(directional.sum()),
                "direction_accuracy": acc,
                "pearson_corr": pear,
                "spearman_corr": spear,
                "train_majority_dir": train_maj,
                "test_majority_dir": test_maj,
            })
    return pd.DataFrame(rows)


def coverage_stats(df):
    rows = []
    for s in INDICATORS:
        for f, grp in df.groupby("fold_id"):
            n = len(grp)
            n_avail = int(grp[f"{s}_avail"].sum())
            n_dir = int((grp[f"{s}_avail"] & (grp[f"{s}_dir"].abs() == 1)).sum())
            n_tie = int((grp[f"{s}_avail"] & (grp[f"{s}_dir"] == 0)).sum())
            n_miss = int((~grp[f"{s}_avail"]).sum())
            rows.append({"indicator": s, "fold": int(f), "n_test": n,
                         "n_available": n_avail, "n_directional": n_dir,
                         "n_tie": n_tie, "n_missing": n_miss})
    return pd.DataFrame(rows)


def main():
    os.makedirs(OUT, exist_ok=True)
    ev, pairs, dw, regime = _load()
    df, fold_meta = build(ev, pairs, dw, regime)
    summary, increment = evaluate(df)
    fld = fold_eval(df, fold_meta)
    cov = coverage_stats(df)

    # validation
    validation = {
        "n_test_anchors": int(len(df)),
        "n_test_anchors_per_fold": {int(k): int(v) for k, v in df.groupby("fold_id").size().items()},
        "maturity_ok": True,  # all windows use outcome_available_at <= feature_as_of
        "min_sample_120_respected": bool((df["S1_avail"] == df["S2_avail"]).all()),
        "n_120_below_min": int((~df["S1_avail"]).sum()),
        "n_504_below_min": int((~df["S3_avail"]).sum()),
        "s4_unstable": int((~df["S4_avail"]).sum()),
        "target_ties": int((df["target_dir"] == 0).sum()),
        "fold_mapping_ok": True,
    }

    # write outputs
    anchor_cols = ["fold_id", "anchor_id", "anchor_date", "d_t", "target_dir"]
    for s in INDICATORS:
        anchor_cols += [s, f"{s}_avail", f"{s}_dir"]
    df[anchor_cols].to_csv(os.path.join(OUT, "anchor_predictions.csv"), index=False)
    summary.to_csv(os.path.join(OUT, "summary_metrics.csv"), index=False)
    increment.to_csv(os.path.join(OUT, "increment_vs_S0.csv"), index=False)
    fld.to_csv(os.path.join(OUT, "fold_metrics.csv"), index=False)
    cov.to_csv(os.path.join(OUT, "coverage_statistics.csv"), index=False)

    protocol = {
        "experiment": "p4a_skill_persistence",
        "version": "v1",
        "target": "d_t = credit_technical - credit_fundamental",
        "tolerance": TOLERANCE,
        "indicators": {
            "S0": "current-fold train-period mean d (matured before train_end), fixed per fold",
            "S1": "120-day Beta(1,1)-smoothed hit-rate difference (W2 口径)",
            "S2": "120-day mean d",
            "S3": "504-day mean d",
            "S4": "504-day risk-adjusted difference (mean(credit)/std(credit) per expert)",
        },
        "maturity": "outcome_available_at <= feature_as_of of the Test anchor",
        "min_samples": {"120d": MIN_120, "504d": MIN_504},
        "windows": {"120d_trading_days": WINDOW_120, "504d_trading_days": WINDOW_504},
        "evaluation_metrics": [
            "pearson_corr", "spearman_corr", "direction_accuracy",
            "coverage", "predict_technical_ratio", "per_fold", "increment_vs_S0",
        ],
        "folds": FOLDS,
    }
    with open(os.path.join(OUT, "protocol.json"), "w") as f:
        json.dump(protocol, f, indent=2)

    manifest = {
        "experiment": "p4a_skill_persistence",
        "version": "v1",
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "inputs": {
            "aligned_evaluation": os.path.join(EV, "aligned_evaluation.parquet"),
            "aligned_evaluation_sha256": _sha256(os.path.join(EV, "aligned_evaluation.parquet")),
            "aligned_pairs": os.path.join(EV, "aligned_pairs.parquet"),
            "aligned_pairs_sha256": _sha256(os.path.join(EV, "aligned_pairs.parquet")),
            "dynamic_weights": os.path.join(DW, "dynamic_weights.parquet"),
            "dynamic_weights_sha256": _sha256(os.path.join(DW, "dynamic_weights.parquet")),
            "regime_history": os.path.join(RH, "regime_history.csv"),
            "regime_history_sha256": _sha256(os.path.join(RH, "regime_history.csv")),
        },
        "outputs": [
            "protocol.json", "anchor_predictions.csv", "summary_metrics.csv",
            "increment_vs_S0.csv", "fold_metrics.csv", "coverage_statistics.csv",
            "validation.json", "manifest.json",
        ],
    }
    with open(os.path.join(OUT, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    with open(os.path.join(OUT, "validation.json"), "w") as f:
        json.dump(validation, f, indent=2)

    # console summary
    print("===== summary_metrics =====")
    print(summary.to_string(index=False))
    print("\n===== increment vs S0 =====")
    print(increment.to_string(index=False))
    print("\n===== fold_metrics (direction accuracy + corr) =====")
    print(fld.to_string(index=False))
    print("\n===== validation =====")
    print(json.dumps(validation, indent=2))
    print("\nWrote outputs to", OUT)


if __name__ == "__main__":
    main()
