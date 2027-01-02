"""The 2027 airfare forecast: the method only, in log changes from the same quarter a year before.

  1. The pandemic is left out: no quarter from 2020Q1 to 2023Q2 is one the fits try to explain.
  2. The two quarters after the last published fare come from the airfare price index, which is out months sooner:
     this quarter's fare change on last quarter's, and the index's change this quarter and last.
  3. The four quarters after those come from jet fuel, the same way.
  4. Back to dollars: the fare a year earlier x e^change.
  5. The range is how far off 8 in 10 practice runs stayed, one run from each quarter since 2011.
  6. A single trip is its usual share of the national fare, with its own error added to the range.

Set on Dec 29 and 30, 2026 and approved Jan 1, 2027, before the forecast was public. Changing any of it changes a
published forecast, which rule 12 forbids. A quarter is a whole number here: year x 4 + quarter - 1.
"""
import math

import numpy as np


def quarter(name):
    return int(name[:4]) * 4 + int(name[5]) - 1


def name(q):
    return f"{q // 4}Q{q % 4 + 1}"


PANDEMIC = range(quarter("2020Q1"), quarter("2023Q2") + 1)
FIRST_INDEX_FIT = quarter("1998Q2")
FIRST_FUEL_FIT = quarter("1997Q3")
FIRST_PRACTICE = quarter("2011Q1")
NEAR, FAR = 2, 4                    # quarters guessed from the price index, then from fuel
SHARE_OF_TRIES = .8
TRIP_ERROR = .172                   # one trip's own error; where it came from is in airfare_data.py
TRIP_YEARS = (2024, 2025)


def growth(levels):
    return {q: math.log(v / levels[q - 4]) for q, v in levels.items() if q - 4 in levels}


def fit(y, x, first, last):
    """Least squares with a constant: y now on y a quarter ago, x now and x a quarter ago."""
    rows = [q for q in range(first, last + 1) if q not in PANDEMIC]
    return np.linalg.lstsq(np.array([[1, y[q - 1], x[q], x[q - 1]] for q in rows]), np.array([y[q] for q in rows]),
                           rcond=None)[0]


def forecast(fares, index, fuel_change, last):
    """{quarter: dollars} for the six quarters after `last`, using no fare after it."""
    level = {q: v for q, v in fares.items() if q <= last}
    y, x = growth(level), growth(index)
    near, far = fit(y, x, FIRST_INDEX_FIT, last), fit(y, fuel_change, FIRST_FUEL_FIT, last)
    for q in range(last + 1, last + NEAR + FAR + 1):
        by, drive = (near, x) if q <= last + NEAR else (far, fuel_change)
        y[q] = float(np.dot([1, y[q - 1], drive[q], drive[q - 1]], by))
        level[q] = level[q - 4] * math.exp(y[q])
    return {q: v for q, v in level.items() if q > last}


def fuel_changes(fuel, outlook, last):
    """Real changes through `last`, then the outlook's own yearly changes."""
    return {q: v for q, v in growth(fuel).items() if q <= last} | {q: v for q, v in growth(outlook).items() if q > last}


def practice(fares, index, fuel, outlook, fuel_known):
    """{quarters ahead: the size of each miss}, standing at each past quarter in turn.

    fuel_known: the guess may use the fuel price that really came. Otherwise fuel stays where it was that day.
    """
    last = max(fares)
    misses = {ahead: [] for ahead in range(1, NEAR + FAR + 1)}
    for stand in range(FIRST_PRACTICE, last):
        if any(q in PANDEMIC for q in range(stand - 3, min(stand + NEAR + FAR, last) + 1)):
            continue
        if fuel_known:
            change = fuel_changes(fuel, outlook, last)
        else:
            known = {q: v for q, v in fuel.items() if q <= stand}
            change = growth(known | {q: fuel[stand] for q in range(stand + 1, stand + NEAR + FAR + 1)})
        for q, guess in forecast(fares, index, change, stand).items():
            if q <= last:
                misses[q - stand].append(abs(guess / fares[q] - 1))
    return misses


def within(misses):
    return float(np.quantile(misses, SHARE_OF_TRIES))


def ends(value, miss):
    return value * (1 - miss), value * (1 + miss)


def trip(trip_fares, fares, national, national_miss, q):
    """(fare, miss) for one trip: its usual share of the national fare in that season, times the national forecast."""
    share = sum(trip_fares[y * 4 + q % 4] / fares[y * 4 + q % 4] for y in TRIP_YEARS) / len(TRIP_YEARS)
    return share * national, math.hypot(TRIP_ERROR, national_miss)
