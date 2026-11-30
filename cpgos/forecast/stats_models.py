"""AutoARIMA, AutoETS, and AutoTheta (statsforecast) as comparison baselines in the same rolling-origin
backtest everything else is scored in. Fit on each series' most recent WINDOW weeks only, the same
window cpgos/forecast/gbm.py already trains LightGBM on. A series with a gap anywhere in that window
gets no forecast from these three at all -- NaN, never zero -- the same thing every other method's own
gaps already do; metrics.rmsse/summary already exclude a NaN forecast from a method's own score, so
nothing new was needed to keep that honest (docs/decisions.md 128).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

VERSION = "stats-models-1.0.0"
WINDOW = 104       # weeks of required-complete history; matches gbm.py's own training window
SEASON_LENGTH = 52  # annual seasonality, weekly data
NAMES = ("auto_arima", "ets", "theta")


def forecast_all(H: np.ndarray, h: int, window: int = WINDOW) -> dict[str, np.ndarray]:
    """H: (series, weeks) history up to the forecast origin (may contain NaN). Returns one (series, h)
    array per method; a row is NaN throughout for a series whose last `window` weeks are not complete,
    or when there isn't `window` weeks of history to begin with."""
    n = H.shape[0]
    out = {k: np.full((n, h), np.nan) for k in NAMES}
    if H.shape[1] < window:
        return out
    recent = H[:, -window:]
    idx = np.where(~np.isnan(recent).any(axis=1))[0]
    if len(idx) == 0:
        return out

    from statsforecast import StatsForecast
    from statsforecast.models import AutoARIMA, AutoETS, AutoTheta

    df = pd.DataFrame({"unique_id": np.repeat(idx, window), "ds": np.tile(np.arange(window), len(idx)),
                       "y": recent[idx].reshape(-1)})
    sf = StatsForecast(models=[AutoARIMA(season_length=SEASON_LENGTH), AutoETS(season_length=SEASON_LENGTH),
                               AutoTheta(season_length=SEASON_LENGTH)], freq=1, n_jobs=-1)
    sf.fit(df)
    fc = sf.predict(h=h).sort_values(["unique_id", "ds"])
    assert len(fc) == len(idx) * h, "statsforecast did not return exactly h rows for every eligible series"
    out["auto_arima"][idx] = np.maximum(fc["AutoARIMA"].to_numpy().reshape(len(idx), h), 0)
    out["ets"][idx] = np.maximum(fc["AutoETS"].to_numpy().reshape(len(idx), h), 0)
    out["theta"][idx] = np.maximum(fc["AutoTheta"].to_numpy().reshape(len(idx), h), 0)
    return out
