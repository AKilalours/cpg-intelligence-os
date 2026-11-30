"""AutoARIMA/ETS/Theta (docs/decisions.md 128): a gap anywhere in the required window means no forecast
from these three at all -- NaN, never zero -- and never a negative one either.
"""

from __future__ import annotations

import numpy as np

from cpgos.forecast import stats_models


def test_a_complete_series_gets_a_real_forecast_for_every_method():
    rng = np.random.default_rng(7)
    H = rng.poisson(5, (3, stats_models.WINDOW)).astype(float)
    out = stats_models.forecast_all(H, 8)
    assert set(out) == set(stats_models.NAMES)
    for k in stats_models.NAMES:
        assert out[k].shape == (3, 8)
        assert not np.isnan(out[k]).any()
        assert (out[k] >= 0).all()


def test_a_gap_anywhere_in_the_window_means_no_forecast_not_zero():
    rng = np.random.default_rng(7)
    H = rng.poisson(5, (3, stats_models.WINDOW)).astype(float)
    H[1, 10] = np.nan                     # one gap, mid-window, on series 1 only
    out = stats_models.forecast_all(H, 8)
    for k in stats_models.NAMES:
        assert not np.isnan(out[k][0]).any()      # untouched series: still scored
        assert np.isnan(out[k][1]).all()           # the gappy series: NaN throughout, not 0
        assert not np.isnan(out[k][2]).any()


def test_not_enough_history_at_all_means_no_forecast_for_anyone():
    rng = np.random.default_rng(7)
    H = rng.poisson(5, (4, stats_models.WINDOW - 1)).astype(float)   # one week short
    out = stats_models.forecast_all(H, 8)
    for k in stats_models.NAMES:
        assert np.isnan(out[k]).all()


def test_only_the_most_recent_window_has_to_be_complete():
    """An item that started selling partway through a long history is still eligible, as long as its
    most recent WINDOW weeks have no gap -- the whole point of using a window shorter than gbm.py's
    full history (docs/decisions.md 128)."""
    rng = np.random.default_rng(7)
    H = rng.poisson(5, (2, stats_models.WINDOW + 20)).astype(float)
    H[:, :20] = np.nan                   # not stocked for the first 20 weeks, long before the window
    out = stats_models.forecast_all(H, 8)
    for k in stats_models.NAMES:
        assert not np.isnan(out[k]).any()
