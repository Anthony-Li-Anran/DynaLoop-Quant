"""Build one immutable, locally reproducible shadow snapshot per archive."""
import argparse
from datetime import date
from dynaloop.interaction.evolution_snapshot import digest, verify_snapshot
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from filelock import FileLock

HERE = Path(__file__).resolve().parent
STRATEGIES = ("selection", "momentum", "adaptive")


def read(path):
    return json.loads(path.read_bytes())


def compare_prefix(previous, current):
    """Fail closed on changed historical decisions, executions or model updates."""
    old, new = (read(p / "report.json") for p in (previous, current))
    until = old["input_metadata"]["consume_window"][1]
    if new["input_metadata"]["consume_window"][1] <= until:
        raise ValueError("new archive must advance the historical cutoff")
    for field in ("freeze_fingerprint", "frozen_model_sha256", "feature_library_fingerprint"):
        if old["input_metadata"][field] != new["input_metadata"][field]:
            raise ValueError(f"changed frozen input: {field}")
    for field in ("selection", "gate", "horizon", "warmup"):
        if old[field] != new[field]:
            raise ValueError(f"changed protocol: {field}")
    if old["decisions"] != [d for d in new["decisions"] if d < until]:
        raise ValueError("decision calendar changed")
    for name in STRATEGIES:
        a, b = (read(p / (name + ".json")) for p in (previous, current))
        for field in ("states", "fills"):
            if a[field] != [r for r in b[field] if r["timestamp"][:10] <= until]:
                raise ValueError(f"{name}: historical {field} changed")
        for date, signals in a["signals"].items():
            if any(b["signals"].get(date, {}).get(k) != v for k, v in signals.items()):
                raise ValueError(f"{name}: changed signal on {date}")
    a, b = (read(p / "updates.json") for p in (previous, current))
    for symbol, log in a.items():
        if symbol not in b or log["events"] != [
            e for e in b[symbol]["events"] if e["evaluated"] <= until
        ]:
            raise ValueError(f"{symbol}: changed timing history")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "manifest", "frozen_directory", "store"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--predictions", type=Path, help="reuse a local frozen-model export")
    args = parser.parse_args()
    args.store.mkdir(exist_ok=True, parents=True)
    with FileLock(str(args.store / ".snapshot.lock"), timeout=0):
        cutoff = read(args.manifest)["target_trade_date"]
        target = args.store / date.fromisoformat(cutoff).isoformat()
        prior = sorted(p for p in args.store.glob("????-??-??") if p.is_dir())
        if prior:
            last = prior[-1]
            verified = verify_snapshot(last)
            if target == last:
                provenance = verified["input_metadata"]["provenance"]
                if "sha256:" + digest(args.archive) != provenance["digest"]["archive_sha256"]:
                    raise ValueError("archive changed at same cutoff")
                print("Already verified", last)
                return
            if target < last:
                raise ValueError("archive predates latest snapshot")
        with TemporaryDirectory(dir=args.store) as temp:
            out = Path(temp) / target.name
            pred = out / "real_predictions.json"
            out.mkdir()
            if args.predictions:
                shutil.copyfile(args.predictions, pred)
            else:
                subprocess.run([sys.executable, HERE / "materialise_evolution.py",
                                args.archive, args.manifest, args.frozen_directory, pred], check=True)
            if read(pred)["consume_window"] != ["2022-01-01", cutoff]:
                raise ValueError("unexpected prediction coverage")
            subprocess.run([sys.executable, HERE / "replay_evolution.py", args.archive,
                            args.manifest, args.frozen_directory / "certification.json",
                            pred, out], check=True)
            if prior:
                compare_prefix(prior[-1], out)
            hashes = {f.name: digest(f) for f in out.glob("*.json")}
            (out / "checksums.json").write_text(json.dumps(hashes, sort_keys=True), encoding="utf8")
            verify_snapshot(out)
            out.rename(target)
        print("Verified shadow snapshot", target)


if __name__ == "__main__":
    main()
