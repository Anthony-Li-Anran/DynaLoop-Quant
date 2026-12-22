"""Read-only checks shared by the local workspace and snapshot runner."""
from datetime import date
import hashlib
import json
from pathlib import Path

FILES = {"report.json", "selection.json", "adaptive.json", "momentum.json",
         "real_predictions.json", "updates.json"}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_snapshot(folder: Path) -> dict:
    hashes = json.loads((folder / "checksums.json").read_bytes())
    if not isinstance(hashes, dict) or hashes.keys() != FILES:
        raise ValueError("incomplete snapshot manifest")
    for name, expected in hashes.items():
        if digest(folder / name) != expected:
            raise ValueError("snapshot checksum mismatch")
    report = json.loads((folder / "report.json").read_bytes())
    if (report["input_metadata"]["consume_window"][1] != folder.name
            or report["predictions_sha256"] != hashes["real_predictions.json"]
            or report["mode"] != "historical_shadow"
            or report["no_new_effectiveness_claim"] is not True):
        raise ValueError("invalid snapshot identity")
    return report


def latest_snapshot(store: Path):
    folders = sorted(p for p in store.glob("????-??-??") if p.is_dir())
    if not folders:
        return None
    folder = folders[-1]
    date.fromisoformat(folder.name)
    report = verify_snapshot(folder)
    rows = []
    for key in ("selection", "momentum", "adaptive"):
        run = report["runs"][key]
        metrics = run["metrics"]
        rows.append(dict(strategy=key, net=metrics["total_return"],
                         drawdown=metrics["max_drawdown"], fills=metrics["fill_count"],
                         rejected=metrics["rejected_count"],
                         stress=run["cost_scenarios"]["2"]["metrics"]["total_return"],
                         annual={year: block["return"] for year, block in run["annual"].items()}))
    return dict(window=report["input_metadata"]["consume_window"],
                decisions=len(report["decisions"]), rows=rows)
