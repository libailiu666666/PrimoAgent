"""P3.1 mechanism-failure diagnostics (read-only).

Recomputes derived statistics from the frozen P2/P3 artifacts and writes them to
``output/fusion_experiments/p3_diagnostics_v1/``. Does NOT run new backtests,
tune parameters, or modify any frozen result — it only aggregates the existing
``aligned_evaluation``, ``aligned_pairs``, ``dynamic_weights``, ``results``,
``fold_results``, ``comparison_results``, ``decision_logs`` and ``equity`` CSVs.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
P3 = os.path.join(ROOT, "output", "fusion_experiments", "p3_v1")
EV = os.path.join(ROOT, "output", "aligned_evaluation", "v1")
DW = os.path.join(ROOT, "output", "dynamic_weights", "v1")
RH = os.path.join(ROOT, "output", "regime_history", "v1")
OUT = os.path.join(ROOT, "output", "fusion_experiments", "p3_diagnostics_v1")

STRATEGIES = ["b0", "b1", "b2", "b3", "w0", "w1", "w2", "w3"]
FOLD_ORDER = [0, 1, 2, 3, 4]


def _load():
    ev = pd.read_parquet(os.path.join(EV, "aligned_evaluation.parquet"))
    pairs = pd.read_parquet(os.path.join(EV, "aligned_pairs.parquet"))
    dw = pd.read_parquet(os.path.join(DW, "dynamic_weights.parquet"))
    results = pd.read_csv(os.path.join(P3, "results.csv"))
    fold_results = pd.read_csv(os.path.join(P3, "fold_results.csv"))
    comparison = pd.read_csv(os.path.join(P3, "comparison_results.csv"))
    decision_logs = pd.read_csv(os.path.join(P3, "decision_logs", "decision_logs.csv"))
    regime = pd.read_csv(os.path.join(RH, "regime_history.csv"), parse_dates=["date"])
    return ev, pairs, dw, results, fold_results, comparison, decision_logs, regime


def _pooled_daily_returns(strategy, cost_bps=10.0):
    """Chain per-fold daily returns (mirrors pool_metrics) for a strategy."""
    rets = []
    for f in FOLD_ORDER:
        p = os.path.join(P3, "equity", f"{strategy}_fold{f}_cost{int(cost_bps)}.csv")
        if not os.path.exists(p):
            continue
        eq = pd.read_csv(p, parse_dates=["date"]).set_index("date")["equity"]
        r = eq.pct_change().dropna()
        if len(r):
            rets.append(r)
    if not rets:
        return pd.Series(dtype=float)
    return pd.concat(rets)


def _pooled_metrics(strategy, cost_bps, results):
    """Pooled metrics from chained daily returns + per-fold cost aggregates."""
    r = _pooled_daily_returns(strategy, cost_bps)
    total_return = float(np.prod(1.0 + r) - 1.0)
    n_days = len(r)
    ann_return = (1.0 + total_return) ** (252.0 / n_days) - 1.0 if n_days > 1 else float("nan")
    ann_vol = float(r.std(ddof=1) * np.sqrt(252)) if len(r) > 1 else 0.0
    sharpe = ann_return / ann_vol if ann_vol > 0 else float("nan")
    eq = (1.0 + r).cumprod()
    mdd = float((eq / eq.cummax() - 1.0).min())

    sub = results[(results.strategy == strategy) & (results.cost_bps == cost_bps)]
    total_turnover = float(sub["total_turnover"].sum())
    total_cost = float(sub["total_cost"].sum())
    n_trades = int(sub["n_trades"].sum())
    turnover_rate = total_turnover / 100000.0
    avg_cash = float(sub["avg_cash_ratio"].mean())
    avg_hold = float(sub["avg_holdings_count"].mean())
    return {
        "total_return": total_return,
        "annualized_return": ann_return,
        "annualized_volatility": ann_vol,
        "sharpe_ratio": sharpe,
        "max_drawdown": mdd,
        "turnover_rate": turnover_rate,
        "n_trades": n_trades,
        "total_cost": total_cost,
        "avg_cash_ratio": avg_cash,
        "avg_holdings_count": avg_hold,
    }


def _hhi(weights):
    w = [v for v in weights.values() if v > 0]
    if not w:
        return float("nan"), 0
    return float(sum(x * x for x in w)), int(len(w))


# --------------------------------------------------------------------------- #
# 1. Consolidate headline metrics (authoritative, from CSVs)
# --------------------------------------------------------------------------- #
def section1(results, fold_results, comparison):
    out = {}
    table = {}
    for s in STRATEGIES:
        table[s] = _pooled_metrics(s, 10.0, results)
    out["strategy_table_10bps"] = table

    cost_table = {}
    for s in STRATEGIES:
        cost_table[s] = {
            int(c): _pooled_metrics(s, c, results)["total_return"]
            for c in [0.0, 10.0, 20.0, 50.0]
        }
    out["cost_table"] = cost_table

    w_fold = {}
    fr10 = fold_results[fold_results["cost_bps"] == 10.0]
    for s in ["w0", "w1", "w2", "w3"]:
        sub = fr10[fr10.strategy == s].sort_values("fold")
        w_fold[s] = {int(r.fold): float(r.total_return) for r in sub.itertuples()}
    out["w_fold_table"] = w_fold

    # exact deltas at 10bps
    deltas = {}
    cmp10 = comparison[comparison.cost_bps == 10.0]
    for r in cmp10.itertuples():
        key = f"{r.strategy_a}_vs_{r.strategy_b}"
        deltas[key] = {
            "delta_total_return": r.delta_total_return,
            "delta_annualized_return": r.delta_annualized_return,
            "delta_sharpe": r.delta_sharpe,
            "delta_max_drawdown": r.delta_max_drawdown,
            "delta_turnover_rate": r.delta_turnover_rate,
            "a_wins_folds": r.a_wins_folds,
            "n_folds": r.n_folds,
        }
    out["deltas_10bps"] = deltas
    return out


# --------------------------------------------------------------------------- #
# 3. Expert evaluation diagnostics
# --------------------------------------------------------------------------- #
def section3(ev, pairs):
    out = {}
    ev = ev.copy()
    ev["selected_symbols"] = ev["selected_symbols"].map(
        lambda v: json.loads(v) if isinstance(v, str) else v
    )
    avail = ev[ev["available"] == True]
    rows = []
    for e in ["technical", "fundamental"]:
        c = avail[avail.expert_id == e]["credit"].dropna()
        g = avail[avail.expert_id == e]["expert_gross_return"].dropna()
        h = avail[avail.expert_id == e]["hit"].dropna()
        pos = c[c > 0]
        neg = c[c < 0]
        rows.append({
            "expert_id": e,
            "n": int(len(c)),
            "mean_credit": float(c.mean()),
            "median_credit": float(c.median()),
            "std_credit": float(c.std(ddof=1)),
            "hit_rate": float(h.mean()),
            "mean_positive_credit": float(pos.mean()) if len(pos) else float("nan"),
            "mean_negative_credit": float(neg.mean()) if len(neg) else float("nan"),
            "n_positive": int(len(pos)),
            "n_negative": int(len(neg)),
            "mean_gross_return": float(g.mean()),
            "std_gross_return": float(g.std(ddof=1)),
            "fraction_abs_credit_lt_0p5pct": float((c.abs() < 0.005).mean()),
            "corr_credit_hit": float(c.corr(h)),
        })
    out["expert_credit_stats"] = pd.DataFrame(rows)

    # pair-level correlation
    out["pair_corr_tech_fund_credit"] = float(
        pairs["credit_technical"].corr(pairs["credit_fundamental"])
    )
    out["pair_corr_tech_fund_hit"] = float(
        pairs["hit_technical"].corr(pairs["hit_fundamental"])
    )

    # trailing persistence (PIT): trailing Laplace hit rate & mean credit predict
    # next-window relative performance (tech vs fund).
    tech_fa = ev[ev.expert_id == "technical"][["anchor_id", "feature_as_of"]].set_index("anchor_id")
    p = pairs.merge(tech_fa, on="anchor_id")
    p = p.sort_values("anchor_date").reset_index(drop=True)
    p["feature_as_of"] = pd.to_datetime(p["feature_as_of"], utc=True)
    p["outcome_available_at"] = pd.to_datetime(p["outcome_available_at"], utc=True)

    recs = []
    for i in range(len(p)):
        fa = p.loc[i, "feature_as_of"]
        prior = p[(p["outcome_available_at"] <= fa) & (p.index < i)]
        n = len(prior)
        th = prior["hit_technical"].sum()
        fh = prior["hit_fundamental"].sum()
        lap_tech = (th + 1.0) / (n + 2.0)
        lap_fund = (fh + 1.0) / (n + 2.0)
        mtech = prior["credit_technical"].mean() if n else float("nan")
        mfund = prior["credit_fundamental"].mean() if n else float("nan")
        next_gap = p.loc[i, "credit_technical"] - p.loc[i, "credit_fundamental"]
        recs.append({
            "anchor_id": p.loc[i, "anchor_id"],
            "anchor_date": p.loc[i, "anchor_date"],
            "n_prior": n,
            "trail_hit_tech": lap_tech,
            "trail_hit_fund": lap_fund,
            "trail_hit_gap": lap_tech - lap_fund,
            "trail_mean_credit_tech": mtech,
            "trail_mean_credit_fund": mfund,
            "trail_mean_credit_gap": mtech - mfund,
            "next_credit_tech": p.loc[i, "credit_technical"],
            "next_credit_fund": p.loc[i, "credit_fundamental"],
            "next_credit_gap": next_gap,
            "hit_based_align": int(np.sign(lap_tech - lap_fund) == np.sign(next_gap) and abs(lap_tech - lap_fund) > 0),
            "mean_based_align": int(np.sign(mtech - mfund) == np.sign(next_gap) if (mtech == mtech and mfund == mfund and (mtech - mfund) != 0) else -1),
        })
    pers = pd.DataFrame(recs)
    out["trailing_persistence"] = pers

    valid = pers[pers["n_prior"] >= 12]
    summary = {
        "n_pairs_total": int(len(pers)),
        "n_pairs_prior_ge_12": int(len(valid)),
        "hit_based_alignment_rate": float(valid["hit_based_align"].mean()),
        "mean_based_alignment_rate": float(
            valid[valid["mean_based_align"] >= 0]["mean_based_align"].mean()
        ),
        "corr_trail_hit_gap_next_gap": float(valid["trail_hit_gap"].corr(valid["next_credit_gap"])),
        "corr_trail_mean_gap_next_gap": float(valid["trail_mean_credit_gap"].corr(valid["next_credit_gap"])),
        "hit_rate_tech_overall": float(pairs["hit_technical"].mean()),
        "hit_rate_fund_overall": float(pairs["hit_fundamental"].mean()),
    }
    out["persistence_summary"] = summary
    return out


# --------------------------------------------------------------------------- #
# 4. Dynamic weight failure
# --------------------------------------------------------------------------- #
def section4(dw, pairs, comparison, results):
    out = {}
    test = dw[dw["split"] == "test"].copy()
    p = pairs[["anchor_id", "credit_technical", "credit_fundamental"]]
    m = test.merge(p, on="anchor_id", how="inner")

    rows = []
    for method in ["w0", "w1", "w2", "w3"]:
        sub = m[m.method == method]
        sub = sub.copy()
        sub["winner_tech"] = sub["credit_technical"] > sub["credit_fundamental"]
        sub["tilt_tech"] = sub["w_technical"] > sub["w_fundamental"]
        sub["tilt_neutral"] = np.isclose(sub["w_technical"], sub["w_fundamental"])
        # alignment: tilted toward the winner
        align = ((sub["tilt_tech"] == sub["winner_tech"]) & ~sub["tilt_neutral"]).mean()
        # gross tilting contribution vs equal: (w_tech - 0.5) * (credit_tech - credit_fund)
        sub["tilt_return"] = (sub["w_technical"] - 0.5) * (
            sub["credit_technical"] - sub["credit_fundamental"]
        )
        rows.append({
            "method": method,
            "n_test_anchors": int(len(sub)),
            "mean_w_technical": float(sub["w_technical"].mean()),
            "std_w_technical": float(sub["w_technical"].std(ddof=1)),
            "tilt_winner_alignment": float(align),
            "n_neutral": int(sub["tilt_neutral"].sum()),
            "sum_tilt_return": float(sub["tilt_return"].sum()),
            "compounded_tilt_return": float((1.0 + sub["tilt_return"]).prod() - 1.0),
            "fraction_tilt_against_winner": float(((sub["tilt_tech"] != sub["winner_tech"]) & ~sub["tilt_neutral"]).mean()),
        })
    out["weight_winner_alignment"] = pd.DataFrame(rows)

    # zero-cost still no increment (from comparison_results)
    zc = comparison[comparison.cost_bps == 0.0]
    out["zero_cost_increment_w2_vs_w0"] = float(
        zc[(zc.strategy_a == "w2") & (zc.strategy_b == "w0")]["delta_total_return"].iloc[0]
    )
    out["zero_cost_increment_w3_vs_w0"] = float(
        zc[(zc.strategy_a == "w3") & (zc.strategy_b == "w0")]["delta_total_return"].iloc[0]
    )
    return out


# --------------------------------------------------------------------------- #
# 5. W3 vs W2 increment source
# --------------------------------------------------------------------------- #
def section5(dw, fold_results, decision_logs, regime):
    out = {}
    # per-fold diffs @10bps
    fr = fold_results[fold_results.cost_bps == 10.0]
    w2 = fr[fr.strategy == "w2"].set_index("fold")
    w3 = fr[fr.strategy == "w3"].set_index("fold")
    rows = []
    for f in FOLD_ORDER:
        if f not in w2.index or f not in w3.index:
            continue
        rows.append({
            "fold": f,
            "delta_return": float(w3.loc[f, "total_return"] - w2.loc[f, "total_return"]),
            "delta_sharpe": float(w3.loc[f, "sharpe_ratio"] - w2.loc[f, "sharpe_ratio"]),
            "delta_mdd": float(w3.loc[f, "max_drawdown"] - w2.loc[f, "max_drawdown"]),
            "delta_turnover": float(w3.loc[f, "turnover_rate"] - w2.loc[f, "turnover_rate"]),
        })
    out["w3_vs_w2_by_fold"] = pd.DataFrame(rows)

    # weight diff distribution on test anchors
    test = dw[dw.split == "test"]
    wt = test[test.method.isin(["w2", "w3"])].pivot_table(
        index=["fold_id", "anchor_id"], columns="method", values="w_technical"
    ).reset_index()
    wt["w3_minus_w2"] = wt["w3"] - wt["w2"]
    wt["abs_w3_to_05"] = (wt["w3"] - 0.5).abs()
    wt["abs_w2_to_05"] = (wt["w2"] - 0.5).abs()
    out["w3_vs_w2_weight_diff"] = {
        "mean_w3_minus_w2": float(wt["w3_minus_w2"].mean()),
        "std_w3_minus_w2": float(wt["w3_minus_w2"].std(ddof=1)),
        "mean_abs_w3_to_05": float(wt["abs_w3_to_05"].mean()),
        "mean_abs_w2_to_05": float(wt["abs_w2_to_05"].mean()),
        "fraction_w3_closer_to_05": float((wt["abs_w3_to_05"] < wt["abs_w2_to_05"]).mean()),
        "corr_w3w2": float(wt["w3"].corr(wt["w2"])),
    }

    # fallback dates for W3
    fb = dw[(dw.method == "w3") & (dw.fallback_to != "")]
    out["w3_fallback"] = fb[["fold_id", "anchor_id", "anchor_date", "split", "regime",
                             "fallback_to", "fallback_reason", "n_regime"]].copy()
    out["w3_fallback_counts"] = {
        "n_total": int(len(fb)),
        "by_reason": fb["fallback_reason"].value_counts().to_dict(),
    }

    # per-regime mean daily return diff (w3 vs w2) using equity at 10bps
    rw2 = _pooled_daily_returns("w2", 10.0)
    rw3 = _pooled_daily_returns("w3", 10.0)
    diff = rw3 - rw2
    # align regime labels onto the pooled daily index: fold's test-year regime
    reg_rows = []
    for f in FOLD_ORDER:
        fr2 = _pooled_daily_returns("w2", 10.0)
        eq = pd.read_csv(os.path.join(P3, "equity", f"w2_fold{f}_cost10.csv"),
                         parse_dates=["date"]).set_index("date")
        r = eq["equity"].pct_change().dropna()
        rg = regime[regime.fold_id == f][["date", "regime"]].copy()
        rg["date"] = pd.to_datetime(rg["date"])
        rg = rg.set_index("date")["regime"]
        aligned = rg.reindex(r.index, method="ffill")
        d = pd.DataFrame({"fold": f, "regime": aligned.values, "r_w2": r.values,
                          "r_w3": rw3.reindex(r.index).values})
        reg_rows.append(d)
    regdf = pd.concat(reg_rows)
    regdf["diff"] = regdf["r_w3"] - regdf["r_w2"]
    g = regdf.groupby("regime").agg(
        n_days=("diff", "size"),
        mean_diff_bps=("diff", lambda x: x.mean() * 1e4),
        mean_w2_bps=("r_w2", lambda x: x.mean() * 1e4),
        mean_w3_bps=("r_w3", lambda x: x.mean() * 1e4),
    ).reset_index()
    out["w3_vs_w2_by_regime"] = g
    return out


# --------------------------------------------------------------------------- #
# 2. B1 lead diagnostics
# --------------------------------------------------------------------------- #
def section2(results, decision_logs, ev, regime):
    out = {}
    # cost drag + holdings/turnover from pooled metrics
    rows = []
    for s in ["b1", "b2", "b3", "w0"]:
        m0 = _pooled_metrics(s, 0.0, results)
        m50 = _pooled_metrics(s, 50.0, results)
        m10 = _pooled_metrics(s, 10.0, results)
        rows.append({
            "strategy": s,
            "total_return_0bps": m0["total_return"],
            "total_return_50bps": m50["total_return"],
            "cost_drag_0_to_50": m0["total_return"] - m50["total_return"],
            "turnover_rate_10bps": m10["turnover_rate"],
            "total_cost_10bps": m10["total_cost"],
            "avg_cash_ratio": m10["avg_cash_ratio"],
            "avg_holdings_count": m10["avg_holdings_count"],
        })
    out["cost_drag"] = pd.DataFrame(rows)

    # concentration: reconstruct target weights per test anchor
    from src.fusion.p3_targets import (
        build_expert_target_index, build_weight_index, target_weights_for,
    )
    import src.fusion.weights  # noqa: F401  (registers nothing, just ensure importable)
    dw = pd.read_parquet(os.path.join(DW, "dynamic_weights.parquet"))
    ev2 = ev.copy()
    ev2["selected_symbols"] = ev2["selected_symbols"].map(
        lambda v: json.loads(v) if isinstance(v, str) else v
    )
    expert_idx = build_expert_target_index(ev2)
    weight_idx = build_weight_index(dw)
    bm = json.loads(ev["benchmark_symbols"].iloc[0]) if isinstance(
        ev["benchmark_symbols"].iloc[0], str
    ) else ev["benchmark_symbols"].iloc[0]
    symbols = bm

    # unique test anchors (fold, anchor) from decision_logs
    anchors = decision_logs[["fold_id", "anchor_id"]].drop_duplicates().values.tolist()
    conc_rows = []
    for s in ["b1", "b2", "b3", "w0", "w1", "w2", "w3"]:
        hhis, effs, npos = [], [], []
        for fold_id, anchor_id in anchors:
            w = target_weights_for(s, int(fold_id), int(anchor_id), symbols,
                                   expert_idx, weight_idx)
            h, n = _hhi(w)
            hhis.append(h)
            effs.append(1.0 / h if h and h > 0 else float("nan"))
            npos.append(n)
        hhis = pd.Series(hhis).dropna()
        effs = pd.Series(effs).dropna()
        npos = pd.Series(npos)
        conc_rows.append({
            "strategy": s,
            "mean_hhi": float(hhis.mean()),
            "median_hhi": float(hhis.median()),
            "effective_n": float(effs.mean()),
            "mean_n_positions": float(npos.mean()),
        })
    out["concentration"] = pd.DataFrame(conc_rows)

    # market beta & correlation vs b0 (SPY) @10bps
    rb0 = _pooled_daily_returns("b0", 10.0)
    beta_rows = []
    for s in ["b1", "b2", "b3", "w0"]:
        rs = _pooled_daily_returns(s, 10.0)
        if len(rs) == 0 or len(rb0) == 0:
            continue
        aligned = pd.concat([rs, rb0], axis=1, join="inner").dropna()
        aligned.columns = ["s", "m"]
        var_m = aligned["m"].var(ddof=1)
        beta = aligned["s"].cov(aligned["m"]) / var_m if var_m > 0 else float("nan")
        corr = aligned["s"].corr(aligned["m"])
        beta_rows.append({
            "strategy": s,
            "beta_vs_spy": float(beta),
            "corr_vs_spy": float(corr),
            "ann_vol_10bps": _pooled_metrics(s, 10.0, results)["annualized_volatility"],
        })
    out["market_beta"] = pd.DataFrame(beta_rows)

    # regime-stratified mean daily return bps @10bps (pooled)
    reg_rows = []
    for f in FOLD_ORDER:
        rg = regime[regime.fold_id == f][["date", "regime"]].copy()
        rg["date"] = pd.to_datetime(rg["date"])
        rg = rg.set_index("date")["regime"]
        for s in ["b1", "b2", "b3", "w0", "w1", "w2", "w3"]:
            eq = pd.read_csv(os.path.join(P3, "equity", f"{s}_fold{f}_cost10.csv"),
                             parse_dates=["date"]).set_index("date")
            r = eq["equity"].pct_change().dropna()
            a = rg.reindex(r.index, method="ffill")
            d = pd.DataFrame({"fold": f, "strategy": s, "regime": a.values, "r": r.values})
            reg_rows.append(d)
    regdf = pd.concat(reg_rows)
    out["regime_stratified"] = regdf.groupby(["strategy", "regime"]).agg(
        n_days=("r", "size"),
        mean_bps=("r", lambda x: x.mean() * 1e4),
        vol=("r", lambda x: x.std(ddof=1) * np.sqrt(252)),
    ).reset_index()
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    ev, pairs, dw, results, fold_results, comparison, decision_logs, regime = _load()

    s1 = section1(results, fold_results, comparison)
    s2 = section2(results, decision_logs, ev, regime)
    s3 = section3(ev, pairs)
    s4 = section4(dw, pairs, comparison, results)
    s5 = section5(dw, fold_results, decision_logs, regime)

    # persist
    def _dump_csv(df, name):
        df.to_csv(os.path.join(OUT, name), index=False)

    _dump_csv(pd.DataFrame(s2["cost_drag"]), "b1_cost_drag.csv")
    _dump_csv(s2["concentration"], "concentration.csv")
    _dump_csv(s2["market_beta"], "market_beta.csv")
    _dump_csv(s2["regime_stratified"], "regime_stratified.csv")
    _dump_csv(s3["expert_credit_stats"], "expert_credit_stats.csv")
    _dump_csv(s3["trailing_persistence"], "trailing_persistence.csv")
    _dump_csv(s4["weight_winner_alignment"], "weight_winner_alignment.csv")
    _dump_csv(s5["w3_vs_w2_by_fold"], "w3_vs_w2_by_fold.csv")
    _dump_csv(s5["w3_fallback"], "w3_fallback.csv")
    _dump_csv(s5["w3_vs_w2_by_regime"], "w3_vs_w2_by_regime.csv")

    summary = {
        "strategy_table_10bps": s1["strategy_table_10bps"],
        "cost_table": s1["cost_table"],
        "w_fold_table": s1["w_fold_table"],
        "deltas_10bps": s1["deltas_10bps"],
        "pair_corr_tech_fund_credit": s3["pair_corr_tech_fund_credit"],
        "pair_corr_tech_fund_hit": s3["pair_corr_tech_fund_hit"],
        "persistence_summary": s3["persistence_summary"],
        "zero_cost_increment_w2_vs_w0": s4["zero_cost_increment_w2_vs_w0"],
        "zero_cost_increment_w3_vs_w0": s4["zero_cost_increment_w3_vs_w0"],
        "w3_vs_w2_weight_diff": s5["w3_vs_w2_weight_diff"],
        "w3_fallback_counts": s5["w3_fallback_counts"],
    }
    with open(os.path.join(OUT, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2, default=str)

    # print headline numbers
    print("===== B1 cost drag =====")
    print(s2["cost_drag"].to_string(index=False))
    print("\n===== concentration =====")
    print(s2["concentration"].to_string(index=False))
    print("\n===== market beta =====")
    print(s2["market_beta"].to_string(index=False))
    print("\n===== expert credit stats =====")
    print(s3["expert_credit_stats"].to_string(index=False))
    print("\n===== persistence summary =====")
    print(json.dumps(s3["persistence_summary"], indent=2, default=str))
    print("\n===== weight winner alignment =====")
    print(s4["weight_winner_alignment"].to_string(index=False))
    print("\n===== w3 vs w2 by fold =====")
    print(s5["w3_vs_w2_by_fold"].to_string(index=False))
    print("\n===== w3 vs w2 weight diff =====")
    print(json.dumps(s5["w3_vs_w2_weight_diff"], indent=2))
    print("\n===== w3 fallback counts =====")
    print(json.dumps(s5["w3_fallback_counts"], indent=2, default=str))
    print("\n===== w3 vs w2 by regime =====")
    print(s5["w3_vs_w2_by_regime"].to_string(index=False))
    print("\n===== regime stratified =====")
    print(s2["regime_stratified"].to_string(index=False))
    print("\nWrote outputs to", OUT)


if __name__ == "__main__":
    main()
