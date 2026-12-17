"""Import selected display artifacts from the two local ZIP files."""
import argparse
import shutil
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

TARGET = Path(__file__).resolve().parent / "handoff"
TRADING_FILES = {
    "ohlcv_manifest.json", "regime_daily.csv", "SPY_daily.csv",
    "frontend_ready_nav_series_10bps.json", "paired_risk_decisions_10bps.csv",
}
SAFETY_FILES = {
    "defense_cases.json", "gold_events.json", "gold_features.json",
    "event_level_results.csv", "case_study_results.json",
}


def import_archive(path, *, trading):
    required = TRADING_FILES if trading else SAFETY_FILES
    with ZipFile(path) as archive:
        selections = {}
        for entry in archive.infolist():
            name = PurePosixPath(entry.filename)
            if entry.is_dir():
                continue
            if name.name in required:
                destination = ("trading" if trading else "safety", name.name)
            elif trading and name.parent.name == "tiingo_30_stocks_csv" and name.name.endswith("_ohlcv.csv"):
                destination = ("prices", name.name)
            elif trading and name.parent.name == "api1_replay_cases" and name.suffix == ".json":
                destination = ("replays", name.name)
            elif trading and str(name).endswith("group2_p5b_risk_10strategies/results.csv"):
                destination = ("trading", "p5b_results.csv")
            else:
                continue
            if destination in selections:
                raise ValueError(f"重复文件 {destination[1]}")
            selections[destination] = entry
        missing = required - {entry[1] for entry in selections}
        if missing:
            raise ValueError(f"{path.name} 缺少 {', '.join(sorted(missing))}")
        for destination, entry in selections.items():
            target = TARGET.joinpath(*destination)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
    print(f"{path.name} → {len(selections)} 个文件")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trading_zip", type=Path)
    parser.add_argument("safety_zip", type=Path)
    args = parser.parse_args()
    import_archive(args.trading_zip, trading=True)
    import_archive(args.safety_zip, trading=False)


if __name__ == "__main__":
    main()
