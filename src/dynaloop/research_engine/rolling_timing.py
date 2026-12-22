"""Per-instrument prequential timing for diagnostic simulation only."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence

import numpy as np

from .spec import fingerprint
from .update_gate import PeriodRecord, UpdateGateConfig, decide_update


@dataclass(frozen=True)
class LinearForecast:
    intercept: float = 0.
    slope: float = 1.

    def predict(self, momentum: float) -> float:
        return self.intercept + self.slope * momentum

    def to_dict(self):
        return {"intercept": self.intercept, "slope": self.slope}


def rolling_timing(dates: Sequence[str], opens: Sequence[float], closes: Sequence[float],
                   *, horizon: int = 21, warmup: int = 24,
                   gate: UpdateGateConfig = UpdateGateConfig()):
    """Return fixed and adaptive forecasts plus an ordered single-name audit.

    Decisions occur at closes h, 2h, ... on the exchange calendar. A label
    spans the following open to the open h sessions later. Never compress
    suspended sessions. A candidate can only score decisions after its fit.
    """
    if horizon < 1 or warmup < 2 or not len(dates):
        raise ValueError("invalid calendar or training parameters")
    if len(dates) != len(opens) or len(dates) != len(closes) or any(
        a >= b for a, b in zip(dates, dates[1:])
    ):
        raise ValueError("expected aligned prices and strictly increasing dates")
    incumbent = LinearForecast()
    challenger = None
    train, pairs, events = [], [], []
    fixed, adaptive = {}, {}
    skipped = 0
    for i in range(horizon, len(dates), horizon):
        # The previous period's exit is tomorrow, so only i-2h has matured.
        j = i - 2 * horizon
        if j >= horizon:
            start, end = opens[j + 1], opens[j + horizon + 1]
            x = fixed.get(dates[j])
            if x is None or not all(isfinite(p) and p > 0 for p in (start, end)):
                skipped += 1
            else:
                y = float(end / start - 1)
                if challenger is not None and j >= fitted_at:
                    pairs.append(PeriodRecord(
                        dates[j], (incumbent.predict(x) - y) ** 2,
                        (challenger.predict(x) - y) ** 2))
                    if len(pairs) == gate.min_periods:
                        verdict = decide_update(
                            pairs, gate, incumbent_version=fingerprint(incumbent.to_dict()),
                            candidate_version=fingerprint(challenger.to_dict()))
                        events.append(dict(
                            fitted=dates[fitted_at], evaluated=dates[i],
                            last_label_open=dates[j + horizon + 1],
                            incumbent=incumbent.to_dict(), challenger=challenger.to_dict(),
                            pairs=[p.to_dict() for p in pairs], verdict=verdict.to_dict()))
                        if verdict.promote:
                            incumbent = challenger
                        challenger = None
                        pairs = []
                train.append((x, y))
                if challenger is None and len(train) >= warmup:
                    features, targets = np.asarray(train).T
                    design = np.column_stack((np.ones(len(train)), features))
                    coef, _, rank, _ = np.linalg.lstsq(design, targets, rcond=None)
                    if rank == 2:
                        challenger = LinearForecast(*map(float, coef))
                        fitted_at = i
        if all(isfinite(p) and p > 0 for p in (closes[i], closes[i - horizon])):
            signal = float(closes[i] / closes[i - horizon] - 1)
            fixed[dates[i]] = signal
            adaptive[dates[i]] = incumbent.predict(signal)
    return fixed, adaptive, dict(events=events, skipped_labels=skipped,
                                 mature_samples=len(train), pending_pairs=len(pairs),
                                 incumbent=incumbent.to_dict())
