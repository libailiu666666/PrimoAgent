"""PrimoAgent D1 一键可重复执行入口（支持本地缓存与断点续传，0 付费 API）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ai_safety_news_d1.phase1_inventory import run_phase1_inventory
from tools.ai_safety_news_d1.phase2_recover_gold import run_phase2_recover_gold
from tools.ai_safety_news_d1.phase3_uncertain import run_phase3_uncertain
from tools.ai_safety_news_d1.phase4_remine_stage0 import run_phase4_remine_stage0
from tools.ai_safety_news_d1.phase5_external_sources import run_phase5_external_sources
from tools.ai_safety_news_d1.phase6_build_datasets import run_phase6_build_datasets


def main() -> None:
    print("[D1] Phase 1: Data inventory ...")
    run_phase1_inventory()
    print("[D1] Phase 2: Recovering 31 Gold events original news ...")
    run_phase2_recover_gold()
    print("[D1] Phase 3: Re-investigating 53 uncertain candidates ...")
    run_phase3_uncertain()
    print("[D1] Phase 4: Re-mining 22,106 Stage0 raw records ...")
    run_phase4_remine_stage0()
    print("[D1] Phase 5: Probing & collecting free external sources ...")
    run_phase5_external_sources()
    print("[D1] Phase 6-9: Deduplication, T6.5.1 PIT audit, controls, manifest & reports ...")
    manifest = run_phase6_build_datasets()
    print("[D1] Complete! Summary counts:")
    print(json.dumps(manifest["counts"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
