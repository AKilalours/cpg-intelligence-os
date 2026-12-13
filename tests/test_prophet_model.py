"""Prophet on a stratified sample (docs/decisions.md 132): the sample is proportional and reproducible,
gaps are left out of the fit (never zero-filled), and forecasts are never negative.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from cpgos.forecast import prophet_model


def test_sample_is_proportional_by_class_and_reproducible():
    cls = np.array(["smooth"] * 15796 + ["erratic"] * 1848 + ["intermittent"] * 10353 + ["lumpy"] * 2493)
    a = prophet_model.stratified_sample(cls)
    b = prophet_model.stratified_sample(cls)
    assert len(a) == 3000 and len(set(a)) == 3000
    assert np.array_equal(a, b)
    got = {c: int((cls[a] == c).sum()) for c in ("smooth", "erratic", "intermittent", "lumpy")}
    assert got == {"smooth": 1554, "erratic": 182, "intermittent": 1019, "lumpy": 245}   # decision 132's numbers


def test_forecast_skips_gaps_and_is_never_negative():
    weeks = [date(2014, 1, 6) + timedelta(weeks=k) for k in range(60)]
    rng = np.random.default_rng(3)
    H = rng.poisson(4, (3, 60)).astype(float)
    H[0, 10:20] = np.nan          # not stocked for ten weeks: left out, not treated as zero sales
    H[1, :] = 0.0                 # never sold: a flat forecast, clipped at zero
    H[2, :] = np.nan
    H[2, -1] = 5.0                # one stocked week only: too little to fit
    out = prophet_model.forecast(H, weeks, 8, workers=1)
    assert out.shape == (3, 8)
    assert not np.isnan(out[0]).any() and (out[0] >= 0).all()
    assert not np.isnan(out[1]).any() and (out[1] >= 0).all()
    assert np.isnan(out[2]).all()
