"""P7B read-only check: how much finnhub 'summary' is actual text vs just a URL."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

LIMITED = Path("output/news_evidence/v1/limited/evidence.parquet")


def main():
    df = pd.read_parquet(LIMITED)
    body = df[df["has_body"]].copy()
    s = body["summary"].fillna("").astype(str)

    is_url_only = s.str.strip().str.lower().str.match(r"^https?://").fillna(False)
    has_newline = s.str.contains("\n").fillna(False)
    # text beyond a leading URL: strip leading url then measure remaining length
    stripped = s.str.replace(r"^https?://\S+\s*", "", regex=True)
    remaining_len = stripped.str.len()

    url_only_mask = (remaining_len < 40) & is_url_only
    out = {
        "n_has_body": int(len(body)),
        "summary_starts_with_http": int(is_url_only.sum()),
        "summary_has_newline": int(has_newline.sum()),
        "summary_is_just_url_no_text": int((remaining_len < 40).sum()),
        "summary_is_http_and_no_text": int(url_only_mask.sum()),
        "remaining_len_after_url_p50": round(float(remaining_len.median()), 1),
        "remaining_len_after_url_p90": round(float(remaining_len.quantile(0.9)), 1),
        "examples_url_only": [
            s.loc[i][:160] for i in list(s.index[url_only_mask][:5])
        ],
    }
    print(json.dumps(out, indent=2, ensure_ascii=True))
    dest = Path("output/diagnostics/p7b_summary_quality.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
