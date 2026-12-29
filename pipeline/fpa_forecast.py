"""PPG's 2026 sales: nine months as reported plus an estimate of the fourth quarter. Sales only, never profit.

The rule was set in the task 7 plan (approved Dec 28, 2026), before any of its results were seen:
  fourth quarter = last year's fourth quarter x (1 + volume + price + currency + deals)
  base      volume and price are the average of the segment's last three quarters; currency and deals stay at the
            latest quarter's rate, and count as none where PPG didn't list them that quarter
  up, down  volume and price both move by that segment's typical (median) change from one quarter to the next
The four parts are added, not multiplied, because that's how PPG's own percentages add up.
"""
from decimal import Decimal
from statistics import median

import pandas as pd

from pipeline.parse_fpa import PARTS, SEGMENTS

MADE_ON = "2026-12-28"                      # before PPG reports the quarter; never change it afterward
TARGET = "2026Q4"
CASES = {"base": 0, "upside": 1, "downside": -1}
MOVING = ("volume", "price")                # the parts the cases move
LOOKBACK = 3


def quarters(first, last):
    out = [first]
    while out[-1] != last:
        year, q = int(out[-1][:4]), int(out[-1][-1])
        out.append(f"{year + q // 4}Q{q % 4 + 1}")
    return out


def history(splits):
    """{segment: {quarter: sales, a year earlier, and each listed part in points (None if not listed)}}"""
    out = {s: {} for s in SEGMENTS}
    for (period, who), g in splits[splits.period.str.len() == 6].groupby(["period", "segment"]):
        parts = {r.part: r.percent if r.listed == "listed" else None for r in g.itertuples() if r.part in PARTS}
        out[who][period] = dict(sales=g.sales.iloc[0], prior=g.prior_sales.iloc[0], **parts)
    return out


def drivers(quarterly, target, overrides=None):
    """Each part's base rate for the quarter after the last one given, in points, and its typical move."""
    before = [q for q in sorted(quarterly) if q < target]
    last = before[-LOOKBACK:]
    if len(last) < LOOKBACK or quarters(last[0], target)[:-1] != last:
        raise ValueError(f"need the {LOOKBACK} quarters just before {target}, found {last}")
    out = {}
    for part in PARTS:
        if part in MOVING:
            values = [quarterly[q][part] for q in before]
            if None in values:
                raise ValueError(f"PPG didn't list {part} in every quarter")
            rate = sum(values[-LOOKBACK:]) / Decimal(LOOKBACK)
            step = median([abs(b - a) for a, b in zip(values, values[1:])])
        else:
            rate, step = quarterly[before[-1]][part] or Decimal(0), Decimal(0)
        chosen = (overrides or {}).get(part)
        out[part] = dict(rate=rate, used=rate if chosen is None else chosen, step=Decimal(step),
                         listed=quarterly[before[-1]][part] is not None)
    return out


def growth(parts, case="base"):
    return sum(p["used"] + CASES[case] * p["step"] for p in parts.values())


def forecast(splits, overrides=None):
    """Every segment and the total, in $ millions, for the three cases. overrides: {segment: {part: points}}"""
    h = history(splits)
    year = quarters("2026Q1", "2026Q3")
    segments = {}
    for s in SEGMENTS:
        parts = drivers(h[s], TARGET, (overrides or {}).get(s))
        so_far, before = sum(h[s][q]["sales"] for q in year), h[s]["2025Q4"]["sales"]
        last_year = sum(h[s][q]["sales"] for q in quarters("2025Q1", "2025Q4"))
        cases = {}
        for case in CASES:
            fourth = before * (1 + growth(parts, case) / 100)
            cases[case] = dict(growth=growth(parts, case), fourth_quarter=fourth, full_year=so_far + fourth)
        segments[s] = dict(parts=parts, so_far=so_far, last_fourth_quarter=before, last_year=last_year, cases=cases)
    total = {k: sum(x[k] for x in segments.values()) for k in ("so_far", "last_fourth_quarter", "last_year")}
    total["cases"] = {c: {k: sum(x["cases"][c][k] for x in segments.values()) for k in ("fourth_quarter", "full_year")}
                      for c in CASES}
    for x in [total, *segments.values()]:
        for c in x["cases"].values():
            c["growth"] = 100 * (c["fourth_quarter"] / x["last_fourth_quarter"] - 1)
            c["full_year_growth"] = 100 * (c["full_year"] / x["last_year"] - 1)
    return dict(segments=segments, total=total)


def past_test(splits):
    """The same rule on the four quarters it can be run on. They were already known, so this isn't a true test."""
    h = history(splits)
    rows = []
    for q in quarters("2025Q4", "2026Q3"):
        some = []
        for s in SEGMENTS:
            known = {k: v for k, v in h[s].items() if k < q}
            made = h[s][q]["prior"] * (1 + growth(drivers(known, q)) / 100)
            some.append(dict(period=q, segment=s, forecast=made, actual=h[s][q]["sales"]))
        some.append(dict(period=q, segment="PPG total", forecast=sum(r["forecast"] for r in some),
                         actual=sum(r["actual"] for r in some)))
        rows += some
    out = pd.DataFrame(rows)
    out["miss"] = out.actual - out.forecast             # above zero: sales came in higher than the rule said
    out["miss_percent"] = [100 * m / f for m, f in zip(out.miss, out.forecast)]
    return out
