"""Materialise REAL predictions from the frozen learned factor for the demo.

This CONSUMES an already-certified factor (frozen model bytes, unchanged). It
does NOT recompute the 58-period cross-sectional certification in
preregistered_learned_20261115/certification.json -- that window is consumed
and its family p-value is never touched. The predictions here are only used to
drive the two-stage engineering closed loop on real market bars.

The frozen model input is the 158-feature Alpha158 library, so ALL in-universe
symbols must be materialised; restricting symbols would change model inputs.
We narrow the TIME window to bound runtime while keeping every feature and
every model parameter byte-identical to the freeze.
"""
from __future__ import annotations

import hashlib
import json
import argparse
import time
from pathlib import Path

from dynaloop.learned_factors import (
    QlibBinaryProvider, HandlerConfig, DatasetConfig,
    WorkflowConfig, LGBConfig, DatasetH, LGBModel, feature_config, label_config,
)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("frozen_directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    freeze = json.loads((args.frozen_directory / "preregistration.json").read_bytes())
    consume_start = "2022-01-01"
    consume_end = json.loads(args.manifest.read_bytes())["target_trade_date"]
    t0 = time.time()
    provider = QlibBinaryProvider(args.archive, args.manifest, universe="csi300")
    print(f"provider init {time.time()-t0:.1f}s", flush=True)

    wf = freeze["workflow"]
    hcfg = dict(wf["dataset"]["handler"])
    hcfg.update({
        "start_time": "2008-01-01",
        "end_time": consume_end,
        "materialise_until": consume_end,
        "features": feature_config(),
        "labels": label_config(),
    })
    handler_cfg = HandlerConfig(**hcfg)
    # DatasetH requires a train key; the frozen model is restored (never fit),
    # so the train segment is only a structural placeholder and is not scored.
    segments = {
        "train": ("2008-01-01", "2008-01-31"),
        "consume": (consume_start, consume_end),
    }
    wconfig = WorkflowConfig(
        dataset=DatasetConfig(handler=handler_cfg, segments=segments),
        model=LGBConfig(**{k: wf["model"][k] for k in
                           ("loss", "early_stopping_rounds", "num_boost_round",
                            "seed", "num_threads")}),
    )
    if wconfig.library_fingerprint != freeze["feature_library"]["fingerprint"]:
        raise SystemExit("feature library differs from frozen library")

    # DatasetH materialises the handler exactly once (all 948 symbols x 158 features).
    dataset = DatasetH(provider, wconfig.dataset)
    handler = dataset.handler
    print(f"handler rows {len(handler.frame)} features {len(handler.feature_names)} "
          f"in {time.time()-t0:.1f}s", flush=True)
    model_bytes = (args.frozen_directory / "frozen_model.txt").read_bytes()
    model_text = model_bytes.decode("utf-8").replace("\r\n", "\n")
    declared = freeze["frozen_model"]["sha256"]
    if declared not in (hashlib.sha256(model_bytes).hexdigest(),
                        hashlib.sha256(model_text.encode("utf-8")).hexdigest()):
        raise SystemExit("frozen model bytes differ from freeze")

    model = LGBModel.from_string(model_text, wconfig.model)
    predictions = model.predict(dataset, segment="consume")
    print(f"predictions {len(predictions)} in {time.time()-t0:.1f}s", flush=True)
    if len(predictions) == 0:
        raise SystemExit("empty predictions")

    # Persist as plain records: date, instrument, score. Labels come from real bars.
    rows = []
    for (ts, inst), score in predictions.items():
        if not isinstance(score, (int, float)) or score != score:
            continue
        rows.append({"date": str(ts)[:10], "symbol": str(inst), "score": float(score)})
    out = {
        "purpose": "engineering_closed_loop_demo",
        "no_new_effectiveness_claim": True,
        "frozen_model_sha256": declared,
        "freeze_fingerprint": freeze["fingerprint"],
        "feature_library_fingerprint": freeze["feature_library"]["fingerprint"],
        "consume_window": [consume_start, consume_end],
        "provenance": provider.provenance(),
        "n_predictions": len(rows),
        "predictions": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {args.output} rows={len(rows)} total={time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
