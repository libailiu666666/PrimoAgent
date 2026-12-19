# D1.1 public reproducibility scripts

Source: team D1.1 v2.1 frozen handoff archive. Public copies omit machine-specific default paths; use explicit `--handoff-dir`, `--trading-repo` and `--member-a-repo` or the corresponding environment variables. The team subsequently strengthened the verifier to require actual LLM-method evidence remapping without fallback in the mocked HTTP test; the public copy applies that strict check. These adaptations have not been rerun against the private dataset in this archival sync and do not replace its original manifest.

Scripts: historical-version verification, cleaning pipeline, unified D2 adapter, independent verification. They require the separately authorized input archive, historical prices, external source access for collection, and the stated pinned parsing/risk-validation versions. Never pass research labels to the detector; do not publish recovered full article text or caches. The archived D1.1 dataset is deliberately not part of the dashboard's continuous market-news stream.

See [data and reproduction](../../docs/poster/DATA_REPRODUCTION.md) and [experiment results](../../docs/poster/EXPERIMENT_RESULTS.md).
