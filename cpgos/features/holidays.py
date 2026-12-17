"""US public holidays from a free public API (Nager.Date, no key), and the features made from them (decision 153).

Example: the API's 2016 list has Memorial Day on 2016-05-30, nationwide, types Public and Bank. For a California
store and the week of 2016-05-30, `public_in_week` counts 1; for the week before, `next week` counts 1.
Christmas 2016 fell on a Sunday, so the API lists Monday 2016-12-26: the observed day, the day shops and banks feel.

Everything here is pure (payload in, numbers out), so serving and training compute features with the same code.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

SOURCE = "nager-public-holidays"
URL = "https://date.nager.at/api/v3/PublicHolidays/{year}/US"


def key(year: int) -> str:
    return f"US-{year}"


def fetch_year(year: int, timeout: float = 5.0, url: str = URL) -> list[dict]:
    """One year from the API. Raises on any failure; the caller decides what to serve instead."""
    import httpx
    r = httpx.get(url.format(year=year), timeout=timeout, headers={"User-Agent": "cpgos-features"})
    r.raise_for_status()
    rows = r.json()
    if not isinstance(rows, list):
        raise ValueError("unexpected holiday payload")
    return rows


def _applies(h: dict, state: str, kind: str) -> bool:
    return kind in (h.get("types") or []) and (h.get("global") or f"US-{state}" in (h.get("counties") or []))


def days(payloads: list[list[dict]], state: str | None, kind: str) -> set[date]:
    """Distinct dates of `kind` ('Public' or 'Bank') that apply in `state` (None: nationwide only)."""
    out = set()
    for rows in payloads:
        for h in rows:
            if kind in (h.get("types") or []) and (h.get("global") or (state and _applies(h, state, kind))):
                out.add(date.fromisoformat(h["date"]))
    return out


def public_in_week(public: set[date], monday: date) -> int:
    return sum((monday + timedelta(days=i)) in public for i in range(7))


def next_business_day(bank: set[date], day: date) -> date:
    d = day + timedelta(days=1)
    while d.weekday() >= 5 or d in bank:
        d += timedelta(days=1)
    return d


def years_for(day: date, before: int = 14, after: int = 70) -> list[int]:
    """API years a request on `day` needs: the 8 weeks ahead plus a week on either side."""
    return sorted({(day - timedelta(days=before)).year, (day + timedelta(days=after)).year})


def forecast_features(payloads: list[list[dict]], state: str, day: date) -> dict:
    """Public holidays in the state for each of the 8 Monday-to-Sunday weeks after `day`."""
    public = days(payloads, state, "Public")
    first = day + timedelta(days=7 - day.weekday())          # the next Monday
    return {f"holidays_week_{h}": public_in_week(public, first + timedelta(weeks=h - 1)) for h in range(1, 9)}


def cashapp_features(payloads: list[list[dict]], day: date) -> dict:
    """Bank holidays in the 7 days before and after `day`, and the next bank business day."""
    bank = days(payloads, None, "Bank")
    return {"bank_holidays_past_7d": sum((day - timedelta(days=i)) in bank for i in range(1, 8)),
            "bank_holidays_next_7d": sum((day + timedelta(days=i)) in bank for i in range(1, 8)),
            "next_business_day": next_business_day(bank, day)}


def weekly_matrix(payloads: list[list[dict]], weeks: list[date], states: np.ndarray) -> np.ndarray:
    """(series, weeks): public holidays in each series' state in each Monday-start week. For the forecaster."""
    per_state = {}
    for s in sorted({str(x)[:2] for x in states}):
        public = days(payloads, s, "Public")
        per_state[s] = np.array([public_in_week(public, w) for w in weeks], dtype=np.float32)
    return np.stack([per_state[str(x)[:2]] for x in states])
