"""Check the Texas tables. Prints every result and writes them to data/checks/texas/.

Run from the repository root:  python -m pipeline.checks

It preserves the download as one untouched table (preserve_texas.py), parses it, runs every check, and writes
the clean tables, the results and the log of every change (texas_log.py). Statuses:
  PASS       nothing wrong
  FIXED      found, and repaired by a rule the owner approved; the count is reported
  FAIL       doesn't pass; the detail says how many and which
  CAN'T RUN  the source doesn't publish what the check needs
  NOT YET    needs a second pull
Changing a threshold here needs the owner's OK.
"""
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from pipeline import parse_texas as pt
from pipeline import preserve_texas, texas_log

OUT = Path("data/checks/texas")
WORK = ["Construction", "Maintenance"]

FEED_CHANGE = 20                        # percent, against the previous full pull
# The lowest and highest of the backfill's 23 complete months (Jan 2025 to Nov 2026), widened by 20%.
MONTH_ROWS = (24_630, 83_965)
MONTH_LETTINGS = (122, 366)
WINDOW_MONTHS = 24                      # the feed covers the last 24 months
UNITS = {"EA", "LF", "SY", "CY", "TON", "DAY", "SF", "GAL", "LS", "MO", "STA", "CYC", "HR", "AC", "TGL",
         "MI", "LB", "BAG", "CF", "LMI", "$/D", "VF", "TF", "SQ", "MG", "MBF", "DOL"}
# Shared ranks looked at so far: every item price is identical, so each pair counts as one bid.
REVIEWED_SHARED_RANKS = {
    ("0009-11-254_2025-02-07", 2), ("0015-13-433_2024-12-04", 1), ("0015-13-433_2024-12-04", 3),
    ("0017-10-292_2025-12-03", 5), ("0195-02-081_2025-08-07", 6), ("0276-02-031_2025-03-05", 2),
    ("0365-03-050_2025-02-06", 2)}
APPROVED_QUARANTINE = {"6461-78-001_2025-03-04", "0521-04-293_2025-03-05"}
FILLED = pa.Check.str_length(min_value=1)
# Checks that fail on this backfill for reasons the owner knows about. They leave a load provisional. A
# failure in any other check stops it: the clean tables aren't written.
OPEN_QUESTIONS = {
    "Lines add up to the bid total, each line rounded",
    "Ranks follow price", "No doubled estimate lines are left", "Estimate lines match a bidder line",
    "Every bidder line has an estimate line", "Engineer's price matches the estimate line",
    "Estimate quantities match the bidders'",
    "Estimate lines add up to the sealed estimate", "Sealed estimates agree, contract and projects"}
OUT_OF_STATE = "likely out-of-state bidder rule, not confirmed"

BENCHMARK_END = "2026-06-30"
BENCHMARK_CLOSE = 1                     # percentage points; further apart isn't called consistent
PUBLISHED = {"who": "ConstructionBids.ai", "rate": "8.9", "period": "Sep 2024 to Jun 2026",
             "url": "https://constructionbids.ai/resources/single-bid-rate-public-works"}


@dataclass
class Check:
    name: str
    status: str
    detail: str


def verdict(name, bad, good_detail, bad_detail):
    return Check(name, "FAIL" if bad else "PASS", bad_detail if bad else good_detail)


def share(good, total):
    return f"{good:,} of {total:,} ({100 * good / total:.2f}%)" if total else "none"


def by_work(good, work):
    """'x of y' overall, then for construction and maintenance."""
    parts = [share(int(good.sum()), len(good))]
    parts += [f"{w.lower()} {share(int(good[work == w].sum()), int((work == w).sum()))}" for w in WORK]
    return "; ".join(parts)


def listed(values, most=12):
    values = sorted(values)
    return ", ".join(map(str, values[:most])) + (f" and {len(values) - most:,} more" if len(values) > most else "")


# ---- rows ----

def reconcile(raw, t):
    """raw = bidder + estimate + force account + removed duplicates + quarantined, row for row."""
    counts = {name: len(t[name]) for name in pt.ROW_TABLES}
    places = Counter((f, n) for name in pt.ROW_TABLES for f, n in zip(t[name].raw_file, t[name].raw_line))
    same = set(places) == set(zip(raw.raw_file, raw.raw_line)) and max(places.values(), default=0) <= 1
    text = " + ".join(f"{n:,} {name.replace('_', ' ')}" for name, n in counts.items())
    ok = same and sum(counts.values()) == len(raw)
    return [Check("Every raw row is in exactly one table", "PASS" if ok else "FAIL",
                  f"{len(raw):,} raw {'=' if ok else 'does not match'} {text}"),
            verdict("Every row points at its raw file and line",
                    any((t[n].raw_file == "").any() or t[n].raw_line.isna().any() for n in pt.ROW_TABLES),
                    "every row in every table", "some rows have no raw file or line")]


def unchanged(raw, t):
    """Every TxDOT field in the tables still equals the download, row for row."""
    where, fields = ["raw_file", "raw_line"], pt.SYSTEM_COLUMNS + pt.SOURCE_COLUMNS
    ours = pd.concat([t[n][where + fields] for n in pt.ROW_TABLES]).sort_values(where)
    theirs = raw[where + fields].sort_values(where)
    changed = [c for c in where + fields if len(ours) != len(theirs) or (
        ours[c].astype(object).to_numpy() != theirs[c].astype(object).to_numpy()).any()]
    return verdict("TxDOT's own values are unchanged", changed,
                   f"all {len(fields)} columns of all {len(raw):,} rows equal the download",
                   f"rows are missing or these columns differ: {', '.join(changed[:12])}")


def with_quarantined(t, table, kind):
    """A table plus its quarantined rows, so a held letting still goes through every check."""
    held = t["quarantine"][t["quarantine"].row_kind == kind]
    return pd.concat([t[table], held[[c for c in t[table]]]], ignore_index=True)


def schema(t):
    number = lambda **k: pa.Column(str, pa.Check.str_matches(r"^\d+(\.\d+)?$"), **k)
    items = with_quarantined(t, "bid_items", "bidder")
    items = items.assign(vendors=items.groupby("letting_id").vendor.transform("nunique"),
                         rank_number=items.bid_rank_sequence_number.astype(int))
    units = pa.Check.isin(UNITS)
    tables = {
        "bid_items": (items, pa.DataFrameSchema(
            {"contract": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d{2}-\d{3}$")),
             "let_date": pa.Column(str, pa.Check.str_matches(r"^20\d\d-[01]\d-[0-3]\d$")),
             "work": pa.Column(str, pa.Check.isin(WORK)),
             "vendor": pa.Column(str, FILLED), "bid_code": pa.Column(str, FILLED),
             "measurement_unit": pa.Column(str, units), "item_sequence": pa.Column("Int64", pa.Check.ge(1)),
             "bid_item_quantity": number(), "bid_item_unit_price_amount": number(), "bid_total_amount": number(),
             "low_bidder_flag": pa.Column(str, pa.Check.isin(["true", "false"]))},
            checks=pa.Check(lambda d: d.rank_number.between(1, d.vendors), name="rank from 1 to the bidder count"),
            unique=["letting_id", "vendor", "item_sequence"])),
        "estimate_items": (with_quarantined(t, "estimate_items", "estimate"), pa.DataFrameSchema(
            {"bid_item_quantity": number(), "bid_item_unit_price_amount": number(),
             "bid_code": pa.Column(str, FILLED), "measurement_unit": pa.Column(str, units)},
            unique=["raw_file", "raw_line"])),
        "force_account": (with_quarantined(t, "force_account", "force account"), pa.DataFrameSchema(
            {"force_account_amount": number(), "force_account_description": pa.Column(str, FILLED)}))}
    problems = []
    for name, (table, rules) in tables.items():
        try:
            rules.validate(table, lazy=True)
        except pa.errors.SchemaErrors as e:
            found = e.failure_cases.groupby(["column", "check"], dropna=False).size()
            problems += [f"{name}.{column}: {check} ({n})" for (column, check), n in found.items()]
    return verdict("Schema", problems, "types, ranges, required values, units and the unique key all hold",
                   "; ".join(problems))


def agreement(raw):
    """Values the tables take once per bid or per letting must be the same on every row."""
    letting = raw.controlling_project_id_ccsj + "_" + raw.project_actual_let_date.str[:10]
    once = {"bid": ([letting, raw.vendor_name], ["bid_total_amount", "bid_rank_sequence_number", "low_bidder_flag"],
                    raw.bid_rank_sequence_number != "EE"),
            "letting": ([letting], ["sealed_engineer_s_estimate", "spec_book_year", "maximum_number_of_working"],
                        raw.vendor_name != "")}
    problems = []
    for what, (keys, columns, rows) in once.items():
        varies = raw.loc[rows, columns].groupby([k[rows] for k in keys]).nunique()
        problems += [f"{c} varies within {(varies[c] > 1).sum()} {what}(s)" for c in columns if (varies[c] > 1).any()]
    return verdict("Values that should agree across rows do", problems,
                   "total, rank and low-bidder flag within every bid; sealed estimate, spec book and days "
                   "within every letting", "; ".join(problems))


def work_type(raw):
    """project_type decides construction or maintenance; the contract ID and classification must agree."""
    known = set(raw.project_type) <= set(WORK)
    letting = raw.controlling_project_id_ccsj + raw.project_actual_let_date.str[:10]
    one = (raw.project_type.groupby(letting).nunique() == 1).all()
    prefix = (raw.controlling_project_id_ccsj.str.startswith("6") == (raw.project_type == "Maintenance"))
    classes = raw.project_type.groupby(raw.project_classification).nunique()
    lettings = raw.assign(letting=letting).drop_duplicates("letting").project_type.value_counts()
    return verdict(
        "project_type splits construction from maintenance",
        not (known and one and prefix.all() and (classes == 1).all()),
        f"two values, one per letting ({lettings.get('Construction', 0):,} construction, "
        f"{lettings.get('Maintenance', 0):,} maintenance); every maintenance contract ID starts with 6 and no "
        f"construction ID does; each of {len(classes)} classifications has one type",
        f"known values: {known}; one per letting: {one}; rows whose contract ID disagrees: {(~prefix).sum():,}; "
        f"classifications with both types: {(classes > 1).sum()}")


# ---- bids ----

def bid_checks(t):
    items = with_quarantined(t, "bid_items", "bidder")
    bids = pd.concat([t["bids"], t["quarantined_bids"]], ignore_index=True)
    out = []
    removed = t["removed_rows"]
    copies = removed[removed.removed_because == "exact duplicate bidder row"]
    out.append(Check("No duplicate bidder rows in the raw file", "FIXED" if len(copies) else "PASS",
                     f"{len(copies):,} exact copies removed from {copies.groupby(['letting_id', 'vendor']).ngroups} "
                     f"bids in {copies.letting_id.nunique()} lettings"))

    lines = items.groupby("letting_id")
    whole = lines.size() == lines.vendor.nunique() * lines.item_sequence.nunique()
    per_item = items.groupby(["letting_id", "item_sequence"])[["bid_code", "measurement_unit"]].nunique().max(axis=1)
    used = items[~items.flag_unselected_alternate]
    quantity = used.groupby(["letting_id", "item_sequence"]).bid_item_quantity.nunique()
    bad = set(whole.index[~whole]) | {k[0] for k in per_item.index[per_item > 1]} | {k[0] for k in quantity.index[quantity > 1]}
    out.append(verdict("Every bidder has the same items", bad,
                       f"same item numbers, codes, units and quantities in all {len(whole):,} lettings",
                       f"{len(bad)} lettings differ: {listed(bad)}"))

    miss = bids[bids.flag_misses_total_rounded]
    kept = miss[~miss.letting_id.isin(t["quarantined_bids"].letting_id)]
    out.append(Check(
        "Lines add up to the bid total, each line rounded", "FAIL" if len(miss) else "PASS",
        f"within 1 cent: {by_work(~bids.flag_misses_total_rounded, bids.work)}. " + (
            f"{len(miss)} bids in {miss.letting_id.nunique()} lettings miss; {len(kept)} of them are flagged but not "
            f"quarantined (largest ${kept.total_diff_rounded.abs().max() if len(kept) else 0}). " if len(miss) else "") +
        f"Bids let before 2025 have fractions of a cent cut off instead. For comparison, without rounding: {share(int((~bids.flag_misses_total).sum()), len(bids))}"))
    held = set(t["quarantined_bids"].letting_id)
    out.append(verdict("Quarantined lettings are the ones the owner approved", held - APPROVED_QUARANTINE,
                       f"{len(held)} quarantined: {listed(held) or 'none'}",
                       f"not reviewed yet: {listed(held - APPROVED_QUARANTINE)}"))
    out.append(Check("Quantity x price = extension", "CAN'T RUN",
                     "can't be run, Texas publishes no extension column"))

    low = bids[bids.low_bidder].groupby("letting_id").size().reindex(bids.letting_id.unique(), fill_value=0)
    wrong = set(low.index[low != 1]) | set(bids.letting_id[bids.low_bidder != (bids["rank"] == 1)])
    out.append(verdict("One low bidder per letting, at rank 1", wrong, f"all {len(low):,} lettings with bidders",
                       f"{len(wrong)} lettings: {listed(wrong)}"))
    total_only = bids[bids.flag_out_of_order_total_only].letting_id.nunique()
    disorder = set(bids.letting_id[bids.flag_out_of_order])
    out.append(verdict("Ranks follow price", disorder,
                       f"every letting, once A+B time is added ({total_only} disagree on the total alone)",
                       f"{len(disorder)} lettings out of order once A+B time is added ({total_only} on the total "
                       f"alone): {listed(disorder)}; {OUT_OF_STATE}"))
    shared = {(k, r) for k, r, j, n in zip(bids.letting_id, bids["rank"], bids.flag_joint,
                                           bids.flag_shared_rank_not_joint) if j or n}
    unknown = shared - REVIEWED_SHARED_RANKS
    out.append(verdict("Shared ranks have been reviewed", unknown,
                       f"{len(shared)} shared ranks in {len({k for k, _ in shared})} lettings, all counted as one bid each",
                       f"{len(unknown)} not reviewed: {listed(unknown)}"))
    return out


# ---- estimates ----

def estimate_checks(t):
    est, projects, quantity = with_quarantined(t, "estimate_items", "estimate"), t["estimate_projects"], t["estimate_quantities"]
    out = []
    removed = (t["removed_rows"].removed_because == "doubled estimate line").sum()
    doubled = quantity[quantity.doubled]
    out.append(verdict("No doubled estimate lines are left", len(doubled),
                       f"{removed:,} copies removed",
                       f"{removed:,} copies removed; {len(doubled):,} items in {doubled.letting_id.nunique()} lettings are "
                       f"still at twice the bidders' quantity by item code. Their lines aren't matched on sequence "
                       f"number, code and unit, or aren't identical copies, so the approved rule leaves them"))
    status = est.match_status.value_counts()
    odd = est[est.match_status.isin(["code or unit differs", "no bidder line", "no sequence number"])]
    out.append(verdict("Estimate lines match a bidder line", len(odd),
                       f"{status.get('matched', 0):,} match on sequence number, code and unit",
                       f"{status.get('matched', 0):,} match on sequence number, code and unit; {len(odd):,} in "
                       f"{odd.letting_id.nunique()} lettings don't (" + ", ".join(
                           f"{n:,} {s}" for s, n in odd.match_status.value_counts().items()) + ")"))
    items = with_quarantined(t, "bid_items", "bidder")
    lines = items.assign(key=pt.item_keys(items)).drop_duplicates("key")
    alone = lines[~lines.key.isin(set(pt.item_keys(est)))]
    out.append(verdict("Every bidder line has an estimate line", len(alone), f"all {len(lines):,} lines",
                       f"{len(alone):,} of {len(lines):,} lines, in {alone.letting_id.nunique()} lettings, have no "
                       f"estimate line with the same sequence number, code and unit"))
    # TxDOT puts the engineer's unit price on every bidder's row, so it has to agree across all of them.
    prices = items.groupby(["letting_id", "item_sequence"]).engineer_s_estimate_unit.nunique()
    varies = prices[prices > 1]
    out.append(verdict("Engineer's price is the same for every bidder", len(varies),
                       f"all {len(prices):,} items, for every contractor who bid",
                       f"{len(varies):,} of {len(prices):,} items differ, in "
                       f"{varies.index.get_level_values(0).nunique()} lettings"))
    listed = {}
    for key, price in zip(pt.item_keys(est), est.bid_item_unit_price_amount):
        listed.setdefault(key, set()).add(Decimal(price))
    both = lines[lines.key.isin(set(listed))]
    off = both[[Decimal(p) not in listed[k] for k, p in zip(both.key, both.engineer_s_estimate_unit)]]
    out.append(verdict("Engineer's price matches the estimate line", len(off), f"all {len(both):,} matched items",
                       f"{len(off):,} of {len(both):,} matched items differ: " + "; ".join(
                           f"{r.letting_id} item {r.item_sequence} (bidders' rows ${r.engineer_s_estimate_unit}, estimate "
                           f"${', $'.join(map(str, sorted(listed[r.key])))})" for r in list(off.itertuples())[:12])))
    out.append(verdict("Estimate quantities match the bidders'", len(quantity),
                       "every item, by item code",
                       f"{quantity.letting_id.nunique()} lettings differ on {len(quantity):,} items; flagged"))
    out.append(verdict("Estimate lines add up to the sealed estimate", projects.flag_differs.any(),
                       f"within $1: {by_work(~projects.flag_differs, projects.work)}",
                       f"projects within $1: {by_work(~projects.flag_differs, projects.work)}; the other "
                       f"{projects.flag_differs.sum()} are flagged, and in "
                       f"{(projects.flag_differs & projects.flag_matches_own_total).sum()} of them the lines do match the "
                       f"estimate's own total"))
    apart = t["lettings"][t["lettings"].flag_sealed_estimates_disagree]
    out.append(verdict("Sealed estimates agree, contract and projects", len(apart),
                       f"within $1 in all {len(t['lettings']):,} lettings",
                       f"{len(apart)} of {len(t['lettings']):,} lettings differ: " + ", ".join(
                           f"{k} (contract ${a:,}, projects ${b:,})" for k, a, b in list(zip(
                               apart.letting_id, apart.sealed_estimate, apart.projects_sealed_estimate))[:12])))
    return out


# ---- size and drift ----

def feed_size(rows, previous):
    name = f"Feed size within {FEED_CHANGE}% of the previous pull"
    if previous is None:
        return Check(name, "NOT YET", f"this is the first pull; {rows:,} rows recorded as the baseline")
    before = previous["rows"]
    return Check(name, "FAIL" if abs(rows - before) * 100 > FEED_CHANGE * before else "PASS",
                 f"{rows:,} rows, {before:,} in the previous pull")


def new_codes(codes, previous):
    if previous is None:
        return Check("No new item codes", "NOT YET", f"first pull; {len(codes):,} codes recorded as the baseline")
    new = codes - set(previous["codes"])
    return verdict("No new item codes", new, f"{len(codes):,} codes, none new", f"{len(new)} new: {listed(new)}")


def month_table(raw):
    """Rows and lettings per month over the feed's window. A month with no rows shows as zero."""
    month = raw.project_actual_let_date.str[:7]
    last = pd.Period(month.max(), "M")
    letting = raw.controlling_project_id_ccsj + raw.project_actual_let_date.str[:10]
    table = pd.DataFrame({"rows": raw.groupby(month).size(), "lettings": letting.groupby(month).nunique()})
    for w in WORK:
        table[f"{w.lower()}_rows"] = month[raw.project_type == w].value_counts()
        table[f"{w.lower()}_lettings"] = letting[raw.project_type == w].groupby(month).nunique()
    table = table.fillna(0).astype(int)
    table.index = pd.PeriodIndex(table.index, freq="M")
    start = table.index[table.index >= last - WINDOW_MONTHS].min()
    table = table.reindex(table.index.union(pd.period_range(start, last)), fill_value=0)
    table["complete"] = (table.index > last - WINDOW_MONTHS) & (table.index < last)
    table.index = table.index.astype(str)
    return table.rename_axis("month").reset_index()


def month_bands(months):
    judged = months[months.complete]
    name = "Monthly rows and lettings are in their usual range"
    if judged.empty:
        return Check(name, "NOT YET", "no complete month to judge")
    odd = judged[~judged.rows.between(*MONTH_ROWS) | ~judged.lettings.between(*MONTH_LETTINGS)]
    bands = (f"{MONTH_ROWS[0]:,} to {MONTH_ROWS[1]:,} rows and {MONTH_LETTINGS[0]} to {MONTH_LETTINGS[1]} lettings")
    return verdict(name, len(odd), f"{len(judged)} complete months, all within {bands}",
                   f"{listed(odd.month)} outside {bands}")


# ---- benchmark ----

def benchmark(lettings):
    """Single-bid rate up to the end of the published period. Quarantined lettings are left out."""
    inside = lettings[(lettings.let_date <= BENCHMARK_END) & (lettings.quarantined_because == "")]
    out = []
    for work in ["All"] + WORK:
        group = inside if work == "All" else inside[inside.work == work]
        for how, rows in (("left out", group[group.bids > 0]), ("counted", group)):
            single = int((rows.bids == 1).sum())
            out.append(dict(work=work, no_bidder_lettings=how, single=single, lettings=len(rows),
                            rate=round(100 * single / len(rows), 1) if len(rows) else None,
                            first=rows.let_date.min(), last=rows.let_date.max()))
    return pd.DataFrame(out)


def benchmark_sentence(table):
    ours = table[(table.work == "All") & (table.no_bidder_lettings == "left out")].iloc[0]
    close = abs(round(10 * ours.rate) - round(10 * float(PUBLISHED["rate"]))) <= 10 * BENCHMARK_CLOSE
    return (f"{ours.single:,} of {ours.lettings:,} lettings with bidders drew one bid ({ours.rate}%, let dates "
            f"{ours['first']} to {ours['last']}). That's {'' if close else 'not '}consistent with {PUBLISHED['who']}'s "
            f"published {PUBLISHED['rate']}% for {PUBLISHED['period']}; their method isn't known.")


def weekday_table(lettings):
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    group = lettings.work + ", " + lettings.flag_no_bidders.map({True: "no bidders", False: "with bidders"})
    return pd.crosstab(lettings.weekday, group).reindex(days, fill_value=0).rename_axis("weekday").reset_index()


def flag_counts(t):
    """Every flag in every table, with how many rows it touches, by type of work."""
    out = []
    for name, table in t.items():
        for flag in [c for c in table if c.startswith("flag_")]:
            on = table[table[flag].astype(bool)]
            out.append(dict(table=name, flag=flag, rows=len(on), **{
                w.lower(): int((on.work == w).sum()) if "work" in on else None for w in WORK}))
    for name in ("bid_items", "estimate_items", "quarantine", "removed_rows"):
        fixed = t[name][t[name].bridge_number_fix != ""]
        for why, group in fixed.groupby("bridge_number_fix"):
            out.append(dict(table=name, flag=f"bridge_number_fix: {why}", rows=len(group),
                            **{w.lower(): int((group.work == w).sum()) for w in WORK}))
    for status, group in t["estimate_items"].groupby("match_status"):
        out.append(dict(table="estimate_items", flag=f"match_status: {status}", rows=len(group),
                        **{w.lower(): int((group.work == w).sum()) for w in WORK}))
    return pd.DataFrame(out)


def run_checks(raw, t, previous=None):
    return [*reconcile(raw, t), unchanged(raw, t), schema(t), agreement(raw), work_type(raw), *bid_checks(t), *estimate_checks(t),
            feed_size(len(raw), previous), new_codes(set(raw.bid_code) - {""}, previous),
            month_bands(month_table(raw))]


def baseline_of(raw, source):
    return dict(source=source, rows=len(raw), codes=sorted(set(raw.bid_code) - {""}),
                units=sorted(set(raw.measurement_unit) - {""}))


def previous_pull(saved, source):
    """The latest accepted pull that isn't this one."""
    earlier = [p for p in saved if p["source"] != source]
    return earlier[-1] if earlier else None


def save_pull(saved, pull):
    return [p for p in saved if p["source"] != pull["source"]] + [pull]


def load_status(results):
    failed = {c.name for c in results if c.status == "FAIL"}
    if failed - OPEN_QUESTIONS:
        return "stopped"
    return "provisional" if failed else "passed"


def main():
    try:
        print(f"TxDOT's rows preserved untouched in {preserve_texas.preserve()}\n")
        raw = pt.read_raw()
        t = pt.clean(raw)
    except pt.ParseError as e:
        sys.exit(f"FAILED: {e}")
    OUT.mkdir(parents=True, exist_ok=True)
    source = raw.raw_file[0].rsplit("/", 1)[0]
    history = OUT / "pulls.json"
    saved = json.loads(history.read_text()) if history.exists() else []
    results = run_checks(raw, t, previous_pull(saved, source))
    status = load_status(results)
    for c in results:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    rates = benchmark(t["lettings"])
    print(f"\nBenchmark: {benchmark_sentence(rates)}")

    disorder = t["bids"][t["bids"].flag_out_of_order]
    tables = {"benchmark": rates, "weekdays": weekday_table(t["lettings"]),
              "months": month_table(raw), "flags": flag_counts(t),
              "out_of_order": disorder[["letting_id", "work", "rank", "bidder", "bid_total", "ab_amount"]].assign(
                  reason=OUT_OF_STATE),
              "quarantine_list": t["quarantine"].groupby(["letting_id", "quarantined_because"]).size().rename(
                  "rows").reset_index(),
              "estimate_mismatches": t["estimate_items"][t["estimate_items"].match_status.isin(
                  ["code or unit differs", "no bidder line", "no sequence number"])][
                  ["letting_id", "work", "match_status", "item_sequence", "bid_code", "measurement_unit",
                   "bid_item_quantity", "raw_file", "raw_line"]]}
    for name, table in tables.items():
        table.to_csv(OUT / f"{name}.csv", index=False)
    failed = [c.name for c in results if c.status == "FAIL"]
    (OUT / "checks.json").write_text(json.dumps(
        {"source": source, "load": status, "failed": failed, "benchmark": benchmark_sentence(rates),
         "published_benchmark": PUBLISHED, "checks": [asdict(c) for c in results]}, indent=2) + "\n")
    print(f"\nLoad: {status}" + (", not for release" if status != "passed" else ""))
    if status == "stopped":
        sys.exit(f"clean tables not written; unexpected failures: {sorted(set(failed) - OPEN_QUESTIONS)}")
    pt.write_tables(t)
    print(f"\nChanges logged in {texas_log.OUT}/:")
    for r in texas_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>9,} rows  {r.rule}")
    history.write_text(json.dumps(save_pull(saved, baseline_of(raw, source))) + "\n")


if __name__ == "__main__":
    main()
