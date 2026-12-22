"""Replay frozen selection and shadow timing on a local Qlib archive."""
import argparse
import hashlib
import json
import math
from dataclasses import replace
from collections import defaultdict
from pathlib import Path

from dynaloop.learned_factors import QlibBinaryProvider
from dynaloop.orchestrator import SelectionResearch, TimingRule, TwoStageStrategy
from dynaloop.research_engine import (
    FactorEvidence, WeightConfig, WeightScheme, UpdateGateConfig, fingerprint,
)
from dynaloop.research_engine.rolling_timing import rolling_timing
from dynaloop.validation_backtesting_engine import BacktestConfig, StaticFeed, run_backtest


def annual(states, initial):
    years = {}
    prev = initial
    for row in states:
        year = row["timestamp"][:4]
        block = years.setdefault(year, dict(start=prev, peak=prev, drawdown=0., sessions=0))
        prev = row["equity"]
        block["sessions"] += 1
        block["peak"] = max(block["peak"], prev)
        block["drawdown"] = min(block["drawdown"], prev / block["peak"] - 1)
        block["return"] = prev / block["start"] - 1
        block["through"] = row["timestamp"]
    return years


def check_execution(result, grid):
    orders = {o["order_id"]: o for o in result.orders}
    for fill in result.fills:
        if fill["status"] == "rejected":
            continue
        order = orders[fill["order_id"]]
        decision = result.portfolio_state[order["submitted_index"]]["timestamp"][:10]
        if decision not in grid or fill["timestamp"][:10] <= decision:
            raise ValueError("execution clock violation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("certification", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    doc = json.loads(args.predictions.read_bytes())
    cert = json.loads(args.certification.read_bytes())
    if (doc["frozen_model_sha256"] != cert["model_sha256"]
            or doc["freeze_fingerprint"] != cert["freeze_fingerprint"]):
        raise ValueError("prediction and evidence identity mismatch")
    evidence = tuple(FactorEvidence(**e) for e in cert["evidence"]
                     if e["effective"] and e["status"] == "effective")
    if not evidence:
        raise ValueError("no effective selection evidence")
    selection = SelectionResearch(
        evidence, top_k=10, round_id="shadow_replay",
        weight_config=WeightConfig(scheme=WeightScheme.EQUAL, top_k=10, drop=2)).freeze()
    provider = QlibBinaryProvider(args.archive, args.manifest, universe="csi300")
    if doc["provenance"]["digest"] != provider.provenance()["digest"]:
        raise ValueError("prediction and market data archive mismatch")
    dates = list(provider.calendar.strftime("%Y-%m-%d"))
    start, end = doc["consume_window"]
    if start < "2022-01-01" or end > dates[-1] or end <= start:
        raise ValueError("outside supported frozen model replay window")
    step = 21
    grid = {d for d in dates[step::step] if start <= d < end}
    scores = defaultdict(dict)
    for row in doc.pop("predictions"):
        d, s = row["date"], row["symbol"]
        if d in grid:
            if s in scores[d] or not math.isfinite(row["score"]):
                raise ValueError("invalid score or duplicate prediction")
            scores[d][s] = row["score"]
    if not grid or scores.keys() != grid:
        raise ValueError(f"incomplete decision grid: {sorted(grid - scores.keys())}")
    # An entrant is always top ten. The union only bounds feed I/O.
    symbols = sorted({s for cross in scores.values()
                      for s in sorted(cross, key=lambda x: (-cross[x], x))[:10]})
    gate = UpdateGateConfig()
    signals = {k: defaultdict(dict) for k in ("selection", "momentum", "adaptive")}
    records, logs = [], {}
    for s in symbols:
        frame = provider.frame(s)
        fixed, adaptive, logs[s] = rolling_timing(
            dates, frame.open.to_numpy(), frame.close.to_numpy(), horizon=step, gate=gate)
        for d in sorted(grid):
            signals["selection"][d][s] = 1.
            if d in fixed:
                signals["momentum"][d][s] = fixed[d]
                signals["adaptive"][d][s] = adaptive[d]
        for row in frame.loc[start:end].itertuples():
            vals = dict(open=row.open, high=row.high, low=row.low, close=row.close,
                        volume=row.volume)
            if all(math.isfinite(v) and v > 0 for v in vals.values()):
                records.append(dict(date=str(row.Index.date()), symbol=s, **vals))
    records.sort(key=lambda r: (r["date"], r["symbol"]))
    feed = StaticFeed.from_records(records, symbol_col="symbol")
    config = BacktestConfig(benchmark=None, slippage_rate=0.00045)
    cost = 2 * (config.commission_rate + config.slippage_rate)
    events = [event for log in logs.values() for event in log["events"]]
    report = dict(no_new_effectiveness_claim=True, mode="historical_shadow",
                  input_metadata=doc, selection=selection.to_dict(), gate=gate.to_dict(),
                  predictions_sha256=hashlib.sha256(args.predictions.read_bytes()).hexdigest(),
                  horizon=step, warmup=24, decisions=sorted(grid), symbols=len(symbols),
                  comparisons=len(events), promotions=sum(e["verdict"]["promote"] for e in events),
                  history_fingerprint=fingerprint(logs), runs={})
    args.output.mkdir(exist_ok=True, parents=True)

    def save(name, payload):
        dest = args.output / (name + ".json")
        temp = dest.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, allow_nan=False, sort_keys=True), encoding="utf8")
        temp.replace(dest)

    save("updates", logs)
    for name, series in signals.items():
        rule = TimingRule(cost, cost / 2, tuple(symbols), selection.fingerprint,
                          name, "SHADOW_NOT_CERTIFIED")
        def provide(timestamp, view):
            d = timestamp[:10]
            return scores.get(d, {}), series.get(d, {})
        strategy = TwoStageStrategy(selection, rule, provide)
        result = run_backtest(feed, strategy, config)
        check_execution(result, grid)
        stress = {}
        for multiple in (0, 2):
            scenario = replace(config, commission_rate=multiple * config.commission_rate,
                               min_commission=multiple * config.min_commission,
                               slippage_rate=multiple * config.slippage_rate)
            other = run_backtest(feed, TwoStageStrategy(selection, rule, provide), scenario)
            check_execution(other, grid)
            stress[str(multiple)] = dict(metrics=other.metrics,
                                         annual=annual(other.portfolio_state, scenario.initial_cash))
            del other
        audit = dict(metrics=result.metrics, config=result.resolved_config,
                     rule=rule.to_dict(), annual=annual(result.portfolio_state, config.initial_cash),
                     actions=sorted(strategy.actions_seen), warnings=result.warnings,
                     cost_scenarios=stress, clock_violations=0,
                     result_fingerprint=result.fingerprint(), signal_fingerprint=fingerprint(dict(series)))
        report["runs"][name] = audit
        save(name, dict(fills=result.fills, orders=result.orders, states=result.portfolio_state,
                        signals=series))
        print(name, result.metrics["total_return"], result.metrics["max_drawdown"], flush=True)
    report["fingerprint"] = fingerprint(report)
    save("report", report)
    print(report["fingerprint"], flush=True)


if __name__ == "__main__":
    main()
