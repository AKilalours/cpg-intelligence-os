"""Prophet as a comparison method in the rolling-origin backtest, on a stratified sample of series.

Prophet fits one Stan model per series, so it runs on a fixed 3,000-series sample stratified by demand
class, not on all 30,490 (docs/decisions.md 132). Weeks an item was not stocked (NaN) are left out of the
fit, never filled with zero; Prophet takes gaps natively. Settings are Prophet's defaults for weekly data
and were fixed before anything was scored.
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

import numpy as np

from cpgos.forecast import metrics

VERSION = "prophet-model-1.0.0"
SAMPLE_SIZE = 3000
SAMPLE_SEED = 132
MIN_WEEKS = 2       # Prophet cannot fit fewer than 2 observed points


def stratified_sample(cls: np.ndarray, n: int = SAMPLE_SIZE, seed: int = SAMPLE_SEED) -> np.ndarray:
    """Sorted indices of n series, allocated to demand classes in proportion to their size (largest
    remainder), drawn without replacement within each class."""
    classes = [c for c in metrics.CLASSES if (cls == c).any()]
    sizes = np.array([(cls == c).sum() for c in classes])
    exact = sizes * n / sizes.sum()
    alloc = np.floor(exact).astype(int)
    for j in np.argsort(-(exact - alloc), kind="stable")[: n - alloc.sum()]:
        alloc[j] += 1
    rng = np.random.default_rng(seed)
    picks = [rng.choice(np.where(cls == c)[0], size=k, replace=False) for c, k in zip(classes, alloc)]
    return np.sort(np.concatenate(picks))


def _quiet():
    # cmdstanpy resets its own logger level when a fit starts, so a level alone does not hold; disable it.
    logging.getLogger("cmdstanpy").disabled = True
    logging.getLogger("prophet").setLevel(logging.ERROR)


def _fit_one(args) -> np.ndarray:
    y, dates, h = args
    ok = ~np.isnan(y)
    if ok.sum() < MIN_WEEKS:
        return np.full(h, np.nan)
    import pandas as pd
    from prophet import Prophet
    _quiet()
    df = pd.DataFrame({"ds": pd.to_datetime(np.asarray(dates)[ok]), "y": y[ok]})
    m = Prophet(growth="linear", changepoint_prior_scale=0.05, yearly_seasonality=True,
                weekly_seasonality=False, daily_seasonality=False)
    m.fit(df)
    last = dates[-1]
    future = pd.DataFrame({"ds": pd.to_datetime([last + timedelta(weeks=k) for k in range(1, h + 1)])})
    return np.maximum(m.predict(future)["yhat"].to_numpy(), 0.0)


def forecast(H: np.ndarray, weeks: list[date], h: int, workers: int | None = None) -> np.ndarray:
    """H: (series, weeks) history up to the origin (NaN where not stocked); weeks: the Monday of each
    column. Returns (series, h); a row is NaN for a series with fewer than MIN_WEEKS stocked weeks."""
    assert H.shape[1] == len(weeks)
    jobs = [(H[i], weeks, h) for i in range(H.shape[0])]
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    if workers == 1 or len(jobs) < 2:
        return np.stack([_fit_one(j) for j in jobs]) if jobs else np.empty((0, h))
    with ProcessPoolExecutor(max_workers=workers, initializer=_quiet) as ex:
        return np.stack(list(ex.map(_fit_one, jobs, chunksize=16)))
