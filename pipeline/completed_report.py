"""Compare the exploratory change-order figures in the notes with what the pipeline gets.

Run from the repository root:  python -m pipeline.completed_report      (after python -m pipeline.checks_completed)

The old figures are typed in below as they were written. Nothing here adjusts either side: a difference is reported.
"""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

from pipeline import parse_completed as pc
from pipeline.checks_completed import OUT, award_match, budget_column, read_bids
from pipeline.preserve_completed import preserve, read_cells

D = Decimal
# fiscal year: contracts, paid vs award %, net change orders %, no more than 10% over award + changes, and over award
YEARS = {2017: (414, "4.8", "4.4", "95.2", "81.9"), 2018: (810, "4.3", "4.0", "96.0", "83.1"),
         2019: (685, "6.5", "5.7", "95.2", "78.2"), 2020: (733, "7.4", "6.7", "96.6", "76.5"),
         2021: (800, "5.3", "4.8", "96.6", "79.8"), 2022: (754, "6.9", "5.6", "95.1", "79.4"),
         2023: (678, "8.0", "6.9", "94.7", "78.3"), 2024: (774, "5.8", "4.8", "94.3", "77.1"),
         2025: (955, "6.2", "4.9", "94.9", "77.6"), 2026: (947, "8.0", "6.6", "92.8", "75.2")}


def percent(part, whole):
    return D(100) * part / whole


def figures(t, preserved, bids):
    """(what, old figure, pipeline's value). The pipeline's value is rounded to the old figure's decimals."""
    c, older = t["contracts"].copy(), t["superseded_rows"]
    rows = pc.every_row(t)
    over = ~c.ok_award.astype(bool)
    out = [("rows in the 19 files", "9768", len(rows)), ("separate contracts", "7550", len(c)),
           ("contract IDs without dashes", "1743", int((rows.txdot_ccsj != rows.contract).sum())),
           ("awards with every row added, $ billion", "63.6", rows.award.sum() / D(10**9)),
           ("awards, one row per contract, $ billion", "47.3", c.award.sum() / D(10**9)),
           ("net change orders, $ billion", "2.64", c.change_orders.sum() / D(10**9)),
           ("everything else, $ billion", "0.47", c.everything_else.sum() / D(10**9)),
           ("typical (median) growth, %", "2.1", percent(c.growth, c.award).astype(float).median()),
           ("all years: paid vs award, %", "6.6", percent(c.growth.sum(), c.award.sum())),
           ("all years: net change orders, %", "5.6", percent(c.change_orders.sum(), c.award.sum())),
           ("all years: no more than 10% over award + changes, %", "95.1", percent(*pc.score(c, "all_changes"))),
           ("all years: no more than 10% over award, %", "78.5", percent(*pc.score(c, "award")))]
    for year, old in YEARS.items():
        g = c[c.fiscal_year == year]
        names = ("contracts", "paid vs award, %", "net change orders, %", "no more than 10% over award + changes, %",
                 "no more than 10% over award, %")
        new = (len(g), percent(g.growth.sum(), g.award.sum()), percent(g.change_orders.sum(), g.award.sum()),
               percent(*pc.score(g, "all_changes")), percent(*pc.score(g, "award")))
        out += [(f"fiscal {year}: {n}", str(a), b) for n, a, b in zip(names, old, new)]

    three = c[c.fiscal_year.isin(range(2023, 2027))]
    out += [("fiscal 2023-2026: no more than 10% over award + third-party changes, %", "77.4",
             percent(*pc.score(three, "third_party"))),
            ("fiscal 2023-2026: no more than 10% over award, %", "77.0", percent(*pc.score(three, "award")))]

    passed = c[c.ok_all_changes.astype(bool)]
    both = passed[~passed.ok_award.astype(bool)]
    growth = c.growth[c.growth > 0]
    out += [("contracts passing with all change orders", "7179", len(passed)),
            ("of those, more than 10% over the award", "1300", len(both)),
            ("... as a share, %", "18", percent(len(both), len(passed))),
            ("... their growth, $ billion", "2.33", both.growth.sum() / D(10**9)),
            ("... their share of all overruns, %", "63", percent(both.growth.sum(), growth.sum()))]
    for year, old in ((2018, "14"), (2026, "20")):
        out.append((f"... as a share in fiscal {year}, %", old, percent(
            int((both.fiscal_year == year).sum()), int((passed.fiscal_year == year).sum()))))
    top = growth.sort_values(ascending=False)
    for share, old in ((1, "33"), (5, "63")):
        out.append((f"overruns from the top {share}% of contracts, %", old,
                    percent(top.iloc[:len(c) * share // 100].sum(), growth.sum())))

    def rate(which):
        return percent(int((over & which).sum()), int(which.sum()))

    late = c.days_charged > c.days_allowed
    out += [("contracts of $100 million or more", "41", int((c.award >= 10**8).sum())),
            ("over 10%: awards of $100 million or more, %", "37", rate(c.award >= 10**8)),
            ("over 10%: awards under $1 million, %", "20", rate(c.award < 10**6))]
    out += [(f"over 10%: {d}, %", old, rate(c.district == d.upper())) for d, old in (
        ("Houston", "39"), ("Dallas", "13"), ("Yoakum", "10"))]
    out += [("over 10%: interstates (IH), %", "31", rate(c.highway.str.startswith("IH"))),
            ("over 10%: farm-to-market roads (FM), %", "18", rate(c.highway.str.startswith("FM"))),
            ("over 10%: fiscal 2018, %", "17", rate(c.fiscal_year == 2018)),
            ("over 10%: fiscal 2026, %", "25", rate(c.fiscal_year == 2026)),
            ("over 10%: jobs past the original days, %", "28", rate(late)),
            ("over 10%: other jobs, %", "16", rate(~late))]
    allowed = c.days_allowed + c.days_added
    on_time = c.days_charged * 10 <= allowed * 11
    longer = c.days_charged * 10 > c.days_allowed * 11
    out += [("no more than 10% over the days allowed once added days count, %", "86",
             percent(int(on_time.sum()), len(c))),
            ("... of those, more than 10% over the original days, %", "23",
             percent(int((on_time & longer).sum()), int(on_time.sum()))),
            ("change orders are the bigger driver, among contracts over 10%, %", "73",
             percent(int((c.change_orders > c.everything_else)[over].sum()), int(over.sum())))]
    near = c.growth.abs() * 50 <= c.award
    out.append(("finished within 2% of award but change orders were over 5%, %", "8", percent(
        int((near & (c.change_orders.abs() * 20 > c.award)).sum()), int(near.sum()))))

    # Rows that came back. The second file of a fiscal year repeats the first; anything else is a later return.
    where = {(r.contract, r.raw_file): r for r in rows.itertuples()}
    repeats, returns = 0, defaultdict(list)
    for contract, group in rows.groupby("contract"):
        files = sorted(group.raw_file, key=lambda f: pc.period(f)[0])
        for a, b in zip(files, files[1:]):
            first, second = pc.period(a)[0], pc.period(b)[0]
            if second.year >= 2022 and second.month == 3 and first == second.replace(year=second.year - 1, month=9):
                repeats += 1
        by_date = {where[contract, f].finished: where[contract, f] for f in files}
        if len(by_date) > 1:
            returns[contract] = [by_date[d] for d in sorted(by_date)]
    pairs = [(v[0], v[-1]) for v in returns.values()]
    out += [("rows repeated by full-year files", "2049", repeats),
            ("contracts that return with a later final date", "164", len(returns)),
            ("... in a different fiscal year", "108", sum(a.fiscal_year != b.fiscal_year for a, b in pairs)),
            ("... with a different amount paid", "51", sum(a.paid != b.paid for a, b in pairs)),
            ("... with different change orders", "36", sum(a.change_orders != b.change_orders for a, b in pairs)),
            ("... net change in amount paid, $ million", "1.9", sum((b.paid - a.paid for a, b in pairs), D(0)) / 10**6)]

    out.append(("files with hidden sheets", "8", sum(
        any(x["sheet_state"] != "visible" for x in read_cells(table)) for table, _ in preserved)))
    b = budget_column(rows)
    b = b[[pc.date(2019, 9, 1) <= p < pc.THIRD_PARTY_FROM for p in b.period_start]]
    out.append(("2019-2022 rows where the budget column isn't paid minus award, %", "5", percent(
        int((b.rows - b.paid_minus_award_minus_third_party).sum()), int(b.rows.sum()))))
    match = award_match(c, bids)
    out += [("contracts also in the bid data", "185", len(match)),
            ("awards equal to the rank-1 bid", "185", int((match.difference == 0).sum()))]
    return out


def compare(items):
    out = []
    for what, old, new in items:
        new = D(str(new))
        shown = new.quantize(D(1).scaleb(D(old).as_tuple().exponent), ROUND_HALF_UP)
        out.append(dict(figure=what, notes=old, pipeline=str(shown), exact=f"{new:.6f}".rstrip("0").rstrip("."),
                        result="matches" if shown == D(old) else "DIFFERS"))
    return pd.DataFrame(out)


NOT_RUN = [("Houston 1.8 times and Dallas 0.6 times the expected rate, adjusted for size", "the method wasn't recorded"),
           ("district rankings steady over time, correlation 0.81", "the method wasn't recorded"),
           ("overruns more common after adjusting for size", "the method wasn't recorded"),
           ("31% against 17% for bids furthest below the estimate", "a second low-bidder test; only one is approved"),
           ("26% of final payments passed the second bidder's price (8% for wide wins)",
            "a second low-bidder test; only one is approved")]


def main():
    preserved = preserve()
    t = pc.clean(pc.read_all(preserved))
    table = compare(figures(t, preserved, read_bids()))
    table = pd.concat([table, pd.DataFrame([dict(figure=f, result=f"not run: {why}") for f, why in NOT_RUN])])
    table.to_csv(OUT / "notes_figures.csv", index=False)
    print(table.result.value_counts().to_string(), "\n")
    print(table[table.result == "DIFFERS"].to_string(index=False))


if __name__ == "__main__":
    main()
