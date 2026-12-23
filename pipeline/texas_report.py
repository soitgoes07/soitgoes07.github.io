"""Recompute the exploratory figures from the Texas brief and compare them, one by one.

Run from the repository root:  python -m pipeline.texas_report path/to/expected.csv

The expected file has the columns id, section, figure, brief. Each figure is computed under the brief's
own definition (for example, counting companies, and before quarantine), so a difference is a real one.
A figure that doesn't match is reported, never adjusted. Writes data/checks/texas/brief_figures.csv.
"""
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median

import pandas as pd

from pipeline import checks as ck
from pipeline import parse_texas as pt

PAINT = [446, 4010, 5011]               # painting, zone painting, lead coating
CURLY = "[\u2018\u2019\u201c\u201d]"


def pct(part, whole, places=1):
    return f"{100 * Decimal(int(part)) / Decimal(int(whole)):.{places}f}%"


def figures(raw, t):
    f = {}
    n = lambda key, value: f.__setitem__(key, f"{int(value):,}")
    items = ck.with_quarantined(t, "bid_items", "bidder")
    est = ck.with_quarantined(t, "estimate_items", "estimate")
    doubled_lines = t["removed_rows"][t["removed_rows"].row_kind == "estimate"]
    est_raw = pd.concat([est, doubled_lines], ignore_index=True)
    force = ck.with_quarantined(t, "force_account", "force account")
    let = t["lettings"].set_index("letting_id")
    bids = pd.concat([t["bids"], t["quarantined_bids"]], ignore_index=True)
    copies = t["removed_rows"][t["removed_rows"].removed_because == "exact duplicate bidder row"]
    classes = raw.drop_duplicates(["controlling_project_id_ccsj", "project_actual_let_date"])

    # What the data looks like
    n("contracts", let.contract.nunique())
    n("lettings", len(let))
    n("with_bidders", (let.bids > 0).sum())
    n("no_bidders", (let.bids == 0).sum())
    empty = set(let.index[let.bids == 0])
    ids = classes.controlling_project_id_ccsj + "_" + classes.project_actual_let_date.str[:10]
    n("state_use", (ids.isin(empty) & (classes.project_classification == "State Use Project")).sum())
    n("bids", bids.partners.sum())
    n("bidder_rows", len(items) + len(copies))
    n("estimate_rows", len(est_raw) + len(force))

    # Table A
    everything = pd.concat([est_raw, force])
    n("a2_split", (everything.groupby("letting_id").project_id.nunique() > 1).sum())
    n("a3_ab", let.flag_price_plus_time.sum())
    unused = items[items.flag_unselected_alternate]
    n("a5_rows", len(unused))
    n("a5_lettings", unused.letting_id.nunique())
    n("a6_rows", len(copies))
    n("a6_bids", copies.groupby(["letting_id", "vendor"]).ngroups)
    # The brief compared by item code and left out lettings with alternates.
    alternates = set(items.letting_id[items.alternative_bid_code != ""])
    before = pt.compare_quantities(est_raw, items)
    plain = before[~before.letting_id.isin(alternates)]
    doubled = plain[plain.doubled]
    rebid = Counter(let.contract)
    n("a7_lettings", doubled.letting_id.nunique())
    n("a7_items", len(doubled))
    n("a7_rebid", sum(rebid[let.contract[k]] > 1 for k in doubled.letting_id.unique()))
    repeats = est_raw[est_raw.duplicated(pt.SOURCE_COLUMNS) & ~est_raw.flag_time_line]
    both = before.set_index(["letting_id", "bid_code"])
    keys = [k for k in set(zip(repeats.letting_id, repeats.bid_code)) if k in both.index]
    n("a7_repeat_items", len(keys))
    n("a7_repeat_copies", both.loc[keys].differs.sum())
    n("a7_repeat_real", (~both.loc[keys].differs).sum())
    n("a8_rebid", sum(v > 1 for v in rebid.values()))
    penny = items[items.engineer_s_estimate_unit == "0.01"]
    n("a10_penny", penny.drop_duplicates(["letting_id", "item_sequence"]).shape[0])

    # Table B
    bridge = everything[everything.nbi_number != ""]
    n("b11_decimal", bridge.bridge_number_fix.str.contains("decimal").sum())
    n("b11_padded", bridge.bridge_number_fix.str.contains("padded").sum())
    n("b11_inf", (bridge.bridge_number_fix == "unrecoverable").sum())
    n("b12_rows", len(bridge))
    n("b13_vendors", items.vendor_name.nunique())
    coded = raw[raw.bid_code != ""]
    per = coded.groupby("bid_item_description")[["bid_code", "measurement_unit"]].nunique()
    n("b14_descriptions", (per.bid_code > 1).sum())
    n("b14_units", ((per.bid_code > 1) & (per.measurement_unit > 1)).sum())
    spellings = defaultdict(set)
    for d in coded.bid_item_description.unique():
        spellings[re.sub("[^A-Z0-9]", "", d.upper())].add(d)
    n("b15_punctuation", sum(len(v) > 1 for v in spellings.values()))
    n("b15_curly", sum(bool(re.search(CURLY, d)) for d in coded.bid_item_description.unique()))
    n("b17_no_sequence", est_raw.item_sequence.isna().sum())
    n("b17_bidder", items.item_sequence.isna().sum())
    for end in ("from", "to"):
        values = raw[f"project_limits_{end}"].unique()
        n(f"b18_{end}", len(values) - len({v.strip().upper() for v in values}))

    # Table C
    n("c_fraction", items.flag_fraction_of_cent.sum())
    n("c_over", items.flag_price_over_100x.sum())
    n("c_under", items.flag_price_under_100th.sum())
    n("c_weekend", let.flag_weekend.sum())
    n("c_weekend_bidders", (let.flag_weekend & (let.bids > 0)).sum())
    n("c_2014", (let.spec_book_year == "2014").sum())
    shared = bids[bids.flag_joint | bids.flag_shared_rank_not_joint]
    n("c_ties", len(shared))
    n("c_ties_low", (shared["rank"] == 1).sum())

    # Section D
    wrong = bids[bids.flag_out_of_order]
    n("d_total_only", bids.letting_id[bids.flag_out_of_order_total_only].nunique())
    n("d_after_time", wrong.letting_id.nunique())
    n("d_explained", bids.letting_id[bids.flag_out_of_order_total_only].nunique() - wrong.letting_id.nunique())
    n("d_state_funded", (~let.federal[wrong.letting_id.unique()]).sum())
    n("d_federal", (let.federal & (let.bids > 0)).sum())
    gaps, passed_over = [], Counter()
    for _, g in wrong.groupby("letting_id"):
        g = g.assign(price=[a + b for a, b in zip(g.bid_total, g.ab_amount)]).sort_values("rank")
        for i in range(1, len(g)):
            above, here = g.price.iloc[i - 1], g.price.iloc[i]
            if here < above:
                gaps.append(100 * (above - here) / here)
                passed_over[g.bidder.iloc[i]] += 1
                passed_over[g.bidder.iloc[i - 1] + " (ranked above)"] += 1
    f["d_gaps"] = f"{min(gaps):.1f}% to {max(gaps):.1f}%"
    n("d_same_bidder", max(passed_over.values()))

    # Section E
    projects = t["estimate_projects"]
    off = projects[projects.flag_differs]
    n("e_projects", len(projects))
    n("e_off", len(off))
    n("e_own_total", off.flag_matches_own_total.sum())
    own = off[off.flag_matches_own_total]
    f["e_gap"] = f"{median(100 * abs(a - b) / b for a, b in zip(own.line_sum, own.sealed) if b):.1f}%"
    differ = set(plain.letting_id[plain.differs])
    n("e_quantity_all", len(differ))
    n("e_quantity_other", len(differ - set(doubled.letting_id)))
    n("e_quarantined", t["quarantined_bids"].letting_id.nunique())
    mow = bids[bids.contract == "6461-78-001"]
    f["e_mowing"] = ", ".join(f"${v.normalize():f}" for v in sorted(-d / Decimal("5554.68") for d in mow.total_diff_rounded))
    small = bids[(bids.contract == "0521-04-293") & bids.flag_misses_total]
    f["e_small"] = f"${small.total_diff.iloc[0].quantize(pt.CENT)}"

    # Checks
    companies = bids.partners.sum()
    with_time = [(abs(d + a) <= pt.CENT) * p
                 for d, a, p in zip(bids.total_diff, bids.ab_amount, bids.partners)]
    f["k_as_is"] = pct(sum(with_time), companies)
    f["k_no_time"] = pct(bids.partners[~bids.flag_misses_total].sum(), companies)
    f["k_rounded"] = pct(bids.partners[~bids.flag_misses_total_rounded].sum(), companies)
    over = bids[bids.total_diff.abs() > 1]
    f["k_over_dollar"] = f"{len(over)} bids in {over.letting_id.nunique()} lettings"
    every = pd.concat([items, copies])
    counts = every.groupby(["letting_id", "vendor"]).size().groupby("letting_id").nunique()
    n("k_items_before", (counts > 1).sum())
    n("k_items_after", (items.groupby(["letting_id", "vendor"]).size().groupby("letting_id").nunique() > 1).sum())
    as_is = pt.check_estimates(est_raw.assign(flag_unselected_alternate=False))
    f["k_sealed_before"] = pct((~as_is.flag_differs).sum(), len(as_is))
    f["k_sealed_after"] = pct((~projects.flag_differs).sum(), len(projects))
    n("k_units", (coded.measurement_unit.unique() != "").sum())
    by_code = coded.groupby("bid_code")[["measurement_unit", "bid_item_description"]].nunique()
    n("k_code_units", (by_code.measurement_unit > 1).sum())
    n("k_code_descriptions", (by_code.bid_item_description > 1).sum())
    n("key_collisions", items.duplicated(["letting_id", "vendor", "item_sequence"]).sum())

    # Benchmark, under the brief's definition: every letting, quarantined or not
    b = ck.benchmark(let.assign(quarantined_because="")).set_index(["work", "no_bidder_lettings"])
    f["m_count"] = f"{b.single['All', 'left out']} of {b.lettings['All', 'left out']:,}"
    f["m_rate"] = f"{b.rate['All', 'left out']}%"
    f["m_rate_all"] = f"{b.rate['All', 'counted']}%"
    f["m_construction"] = f"{b.rate['Construction', 'left out']}%"
    f["m_maintenance"] = f"{b.rate['Maintenance', 'left out']}%"

    # The four questions. By company, as in the brief: joint partners count separately.
    totals = defaultdict(list)
    for k, total, partners in zip(bids.letting_id, bids.bid_total, bids.partners):
        totals[k] += [total] * partners
    for work in ck.WORK:
        w = work[0].lower()
        prices = {k: sorted(v) for k, v in totals.items() if let.work[k] == work}
        gap = [100 * (v[1] - v[0]) / v[0] for v in prices.values() if len(v) > 1]
        f[f"q1_{w}"] = f"{median(gap):.1f}% ({len(gap):,})"
        if work == "Maintenance":
            f["q1_mean"] = f"{sum(gap) / len(gap):.0f}%"
        # One letting has a $0 estimate. The brief's ratios counted it as infinitely over; so does this.
        ratio = {k: 100 * v[0] / let.sealed_estimate[k] if let.sealed_estimate[k] else Decimal("Infinity")
                 for k, v in prices.items()}
        for size in range(1, 9):
            r = [ratio[k] for k, v in prices.items() if min(len(v), 8) == size]
            f[f"q2_{w}{size}"] = f"{median(r):.0f}% ({len(r)})"
        f[f"q3_{w}"] = f"{100 * sum(abs(r - 100) <= 10 for r in ratio.values()) / len(ratio):.0f}%"
    low = items[(items.bid_rank_sequence_number == "1") & ~items.flag_unselected_alternate]
    price = [Decimal(p) for p in low.bid_item_unit_price_amount]
    guess = [Decimal(e) for e in low.engineer_s_estimate_unit]
    n("q3_items", (low.groupby("bid_code").letting_id.nunique() >= 30).sum())
    cheap = [e for p, e in zip(price, guess) if p <= 1]
    f["q3_cheap"] = pct(len(cheap), len(low), 0)
    f["q3_cheap_estimate"] = pct(sum(e <= 1 for e in cheap), len(cheap), 0)
    f["q3_nominal"] = f"{low.flag_nominal_bid.sum():,} ({pct(low.flag_nominal_bid.sum(), len(low))})"
    f["q3_callout"] = f"{median(100 * p / e for p, e, c in zip(price, guess, low.bid_code) if c == '500-7002'):.0f}%"
    paint = low[low.spec_code.isin(PAINT)]
    n("q4_lettings", paint.letting_id.nunique())
    f["q4_lines"] = f"{(paint.measurement_unit == 'SF').sum()} of {len(paint)}"
    return f


def matches(brief, pipeline):
    if not pipeline:
        return "not run"
    if brief.startswith("about "):
        target = int(brief.removeprefix("about "))
        return "yes, roughly" if abs(int(pipeline) - target) * 10 <= target else "NO"
    return "yes" if pipeline == brief else "NO"


def compare(expected, found):
    table = expected.copy()
    table["pipeline"] = [found.get(i, "") for i in table.id]
    table["match"] = [matches(b, p) for b, p in zip(table.brief, table.pipeline)]
    return table


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    expected = pd.read_csv(sys.argv[1], dtype=str, keep_default_na=False)
    raw = pt.read_raw()
    found = figures(raw, pt.clean(raw))
    missing = set(found) - set(expected.id)
    if missing:
        sys.exit(f"not in the expected file: {sorted(missing)}")
    table = compare(expected, found)
    table.to_csv(ck.OUT / "brief_figures.csv", index=False)
    print(table.drop(columns="id").to_string(index=False))
    print(table.match.value_counts().to_dict())


if __name__ == "__main__":
    main()
