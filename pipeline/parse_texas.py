"""Turn the raw Texas DOT download into clean tables. Reads only data/raw/, downloads nothing.

Run from the repository root:  python -m pipeline.parse_texas

Raw values are never changed: every fix is a new column, usually with a flag. Every row keeps the raw
file and line it came from. Quantities, prices and totals are exact decimals, never floats.
"""
import csv
import gzip
import hashlib
import io
import json
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

import pandas as pd

from pipeline.texas_update import letting_hashes

RAW = Path("data/raw/texas/backfill-2026-12-18")
OUT = Path("data/clean/texas")
ALIASES = Path(__file__).resolve().parent / "texas_vendor_aliases.json"     # only pairs the owner approved
ESTIMATOR = "Txdot Engineer's Estimate"

SYSTEM_COLUMNS = [":id", ":created_at", ":updated_at", ":version"]
NUMBERS = ["a_b_engineer_s_estimate_amount", "bid_item_quantity", "bid_item_sequence_number",
           "bid_item_unit_price_amount", "bid_total_amount", "dbe_goal_percent",
           "engineer_s_estimate_unit", "force_account_amount", "maximum_number_of_working",
           "sealed_engineer_s_estimate", "sealed_engineer_s_estimate_1", "specification_code"]
SOURCE_COLUMNS = [
    "a_b_engineer_s_estimate_amount", "alternative_bid_code", "bid_code", "bid_item_description",
    "bid_item_quantity", "bid_item_sequence_number", "bid_item_unit_price_amount",
    "bid_rank_sequence_number", "bid_submit_sequence_number", "bid_total_amount",
    "control_section_job_csj", "controlling_project_id_ccsj", "county", "dbe_goal_percent",
    "district_division", "engineer_s_estimate_unit", "federal_project_number",
    "force_account_amount", "force_account_description", "highway", "low_bidder_flag",
    "maximum_number_of_working", "measurement_unit", "nbi_number", "project_actual_let_date",
    "project_classification", "project_estimated_let_date", "project_id", "project_limits_from",
    "project_limits_to", "project_name", "project_number", "project_type",
    "sealed_engineer_s_estimate", "sealed_engineer_s_estimate_1", "short_description",
    "spec_book_year", "specification_code", "state_project_number", "specification_description",
    "utility_id", "vendor_name"]
REQUIRED_AMOUNTS = ["bid_total_amount", "engineer_s_estimate_unit", "sealed_engineer_s_estimate",
                    "sealed_engineer_s_estimate_1"]
ROW_TABLES = ["bid_items", "estimate_items", "force_account", "removed_rows", "quarantine"]

TIME_UNIT = "$/D"                       # price-plus-time (A+B) lines; TxDOT leaves them out of the bid total
CENT = Decimal("0.01")
ROUNDS_FROM = "2025-01-01"              # bids let earlier have fractions of a cent cut off, not rounded
TOTAL_TOLERANCE = CENT                  # a bid's lines may differ from its total by this much
ESTIMATE_TOLERANCE = Decimal("1.00")    # estimate lines against the sealed estimate, per project
QUARANTINE_OVER = Decimal("1.00")       # a miss larger than this quarantines the whole letting
EXTREME = 100                           # flag prices this many times above or below the line's median
MIN_FOR_MEDIAN = 4                      # bidders needed on a line before its median means much
NOMINAL_PRICE, NOMINAL_ESTIMATE = Decimal(1), Decimal(10)
PLACEHOLDER_LOCATIONS = {".", "0", "-"}


class ParseError(Exception):
    pass


# ---- reading ----

def read_page(path):
    page = pd.read_csv(path, dtype=str, keep_default_na=False)
    lines = path.read_bytes().count(b"\n")
    if lines != len(page) + 1:
        raise ParseError(f"{path.name}: {lines} lines for {len(page)} rows; a value may contain a line break")
    return page.assign(raw_line=range(2, len(page) + 2))


def read_raw(folder=RAW):
    """Every raw row as text, after checking the files against the manifest."""
    base = folder.parents[1]
    entries = [json.loads(x) for x in (base / "manifest.jsonl").read_text().splitlines()]
    listed = {e["file"]: e for e in entries}
    paths = sorted(folder.glob("page_*.csv"))
    names = [str(p.relative_to(base)) for p in paths]
    expected = {n for n in listed if Path(n).parent == folder.relative_to(base) and "/page_" in n}
    if not paths or set(names) != expected:
        raise ParseError(f"pages in {folder} don't match the manifest")
    for path, name in zip(paths, names):
        if hashlib.sha256(path.read_bytes()).hexdigest() != listed[name]["sha256"]:
            raise ParseError(f"{name} doesn't match its SHA-256 in the manifest")
    pages = []
    for path, name in zip(paths, names):
        page = read_page(path).assign(raw_file=name)
        if set(page.columns) - {"raw_file", "raw_line"} != set(SYSTEM_COLUMNS + SOURCE_COLUMNS):
            odd = set(page.columns) ^ set(SYSTEM_COLUMNS + SOURCE_COLUMNS + ["raw_file", "raw_line"])
            raise ParseError(f"{name}: unexpected or missing columns: {sorted(odd)}")
        pages.append(page)
    raw = pd.concat(pages, ignore_index=True)
    for c in NUMBERS:
        odd = raw.loc[~raw[c].str.fullmatch(r"-?\d+(\.\d+)?|"), c]
        if len(odd):
            raise ParseError(f"{c}: {len(odd)} values aren't plain numbers, for example {odd.iloc[0]!r}")
    return raw


# ---- single-value fixes ----

def fix_bridge_number(value):
    """Return (bridge number as 15 characters, what was wrong)."""
    if not value:
        return "", ""
    if value.lower() == "inf":
        return "", "unrecoverable"
    fixed, why = value, []
    if fixed.endswith(".0"):
        fixed = fixed[:-2]
        why.append("decimal")
    if len(fixed) < 15:
        fixed = fixed.zfill(15)
        why.append("padded")
    return fixed, ", ".join(why)


def fix_location(value):
    value = " ".join(value.split()).upper()
    return "" if value in PLACEHOLDER_LOCATIONS else value


def whole_number(value):
    """'2.0' to 2; blank stays blank. Anything with a real fraction stops the load."""
    if value == "":
        return pd.NA
    n = Decimal(value)
    if n != n.to_integral_value():
        raise ParseError(f"expected a whole number, found {value}")
    return int(n)


def mapped(series, fix):
    """Apply a fix once per distinct value."""
    table = {v: fix(v) for v in series.unique()}
    return [table[v] for v in series]


# ---- cleaning ----

def add_columns(raw, aliases):
    """New columns that depend on one row only."""
    r = raw.copy()
    r["contract"] = r.controlling_project_id_ccsj
    r["let_date"] = r.project_actual_let_date.str[:10]
    r["letting_id"] = r.contract + "_" + r.let_date
    r["work"] = r.project_type
    r["row_kind"] = "bidder"
    r.loc[r.bid_rank_sequence_number == "EE", "row_kind"] = "estimate"
    r.loc[r.force_account_amount != "", "row_kind"] = "force account"
    r["vendor"] = [aliases.get(v, v) for v in r.vendor_name]
    r["flag_alias"] = r.vendor != r.vendor_name
    r["item_sequence"] = pd.array(mapped(r.bid_item_sequence_number, whole_number), dtype="Int64")
    r["spec_code"] = pd.array(mapped(r.specification_code, whole_number), dtype="Int64")
    bridge = mapped(r.nbi_number, fix_bridge_number)
    r["bridge_number"] = [b[0] for b in bridge]
    r["bridge_number_fix"] = [b[1] for b in bridge]
    for end in ("from", "to"):
        r[f"limits_{end}"] = mapped(r[f"project_limits_{end}"], fix_location)
        r[f"flag_placeholder_{end}"] = r[f"project_limits_{end}"].str.strip().isin(PLACEHOLDER_LOCATIONS)
    r["flag_curly_quotes"] = r.bid_item_description.str.contains("[\u2018\u2019\u201c\u201d]")
    r["flag_time_line"] = r.measurement_unit == TIME_UNIT
    r["flag_fraction_of_cent"] = r.bid_item_unit_price_amount.str.contains(r"\.\d\d0*[1-9]")
    unit_estimate = r.engineer_s_estimate_unit
    r["flag_placeholder_estimate"] = (r.row_kind != "force account") & (unit_estimate.isin(["0.01"]) | (
        unit_estimate.isin(["1", "1.0", "1.00"]) & (r.measurement_unit == "LS")))
    r["flag_exact_duplicate"] = r.duplicated(SOURCE_COLUMNS)
    return r


def item_keys(rows):
    return list(zip(rows.letting_id, rows.item_sequence.fillna(-1), rows.bid_code, rows.measurement_unit))


def flag_bidder_items(items):
    """Columns that compare a bidder's line with the other bidders on the same line."""
    items = items.copy()
    prices = [Decimal(p) for p in items.bid_item_unit_price_amount]
    quantity = [Decimal(q) for q in items.bid_item_quantity]
    items["flag_unselected_alternate"] = [p == 0 and q == 0 for p, q in zip(prices, quantity)]
    items["extension"] = [q * p for q, p in zip(quantity, prices)]
    items["extension_rounded"] = [e.quantize(CENT, ROUND_DOWN if day < ROUNDS_FROM else ROUND_HALF_UP)
                                  for e, day in zip(items.extension, items.let_date)]
    lines = defaultdict(list)
    keys = item_keys(items)
    for key, price, unused in zip(keys, prices, items.flag_unselected_alternate):
        if not unused:
            lines[key].append(price)
    median = {k: statistics.median(v) for k, v in lines.items() if len(v) >= MIN_FOR_MEDIAN}
    middle = [None if unused else median.get(k) for k, unused in zip(keys, items.flag_unselected_alternate)]
    items["flag_price_over_100x"] = [m is not None and p > EXTREME * m for p, m in zip(prices, middle)]
    items["flag_price_under_100th"] = [m is not None and p * EXTREME < m for p, m in zip(prices, middle)]
    items["flag_nominal_bid"] = [
        not unused and p <= NOMINAL_PRICE and Decimal(e) >= NOMINAL_ESTIMATE
        for p, unused, e in zip(prices, items.flag_unselected_alternate, items.engineer_s_estimate_unit)]
    return items


def match_estimates(estimates, items):
    """Match estimate lines to bidder lines and drop doubled lines. Returns (kept, removed)."""
    est = estimates.copy()
    keys = item_keys(est)
    # Every bidder has the same quantity, except zero on an alternate they didn't choose. So the largest
    # is the real one, and it's zero only if nobody chose the line. checks.py tests this.
    bid_quantity, sequences = {}, set()
    for key, q in zip(item_keys(items), items.bid_item_quantity):
        bid_quantity[key] = max(Decimal(q), bid_quantity.get(key, Decimal(0)))
        sequences.add(key[:2])
    lettings = set(items.letting_id)

    def status(key):
        if key[0] not in lettings:
            return "no bidders"
        if key in bid_quantity:
            return "matched"
        if key[1] == -1:
            return "no sequence number"
        return "code or unit differs" if key[:2] in sequences else "no bidder line"

    est["match_status"] = [status(k) for k in keys]
    est["flag_unselected_alternate"] = [bid_quantity.get(k) == 0 for k in keys]

    # Identical copies of a line, by item. They go only if that gives exactly the bidders' quantity:
    # half of each when every line was doubled, otherwise all but one of each.
    source = list(zip(*(est[c] for c in SOURCE_COLUMNS)))
    by_item = defaultdict(list)
    for i, k in enumerate(keys):
        by_item[k].append(i)
    quantity = [Decimal(q or 0) for q in est.bid_item_quantity]
    remove, differs = set(), set()
    for key, rows in by_item.items():
        wanted = bid_quantity.get(key)
        if not wanted or key[3] == TIME_UNIT:       # A+B lines swap quantity and price
            continue
        total = sum(quantity[i] for i in rows)
        if total == wanted:
            continue
        copies = Counter(source[i] for i in rows)
        once = sum(quantity[i] for i in {source[i]: i for i in rows}.values())
        if total == 2 * wanted and all(n % 2 == 0 for n in copies.values()):
            keep = {line: n // 2 for line, n in copies.items()}
        elif once == wanted:
            keep = dict.fromkeys(copies, 1)
        else:
            differs.update(rows)
            continue
        seen = Counter()
        for i in rows:
            seen[source[i]] += 1
            if seen[source[i]] > keep[source[i]]:
                remove.add(i)
    est["flag_quantity_differs"] = [i in differs for i in range(len(est))]
    gone = pd.Series([i in remove for i in range(len(est))], index=est.index, dtype=bool)
    return est[~gone], est[gone].assign(removed_because="doubled estimate line")


def same_bid(prices, vendors):
    """True if every vendor has the same price on every item."""
    first = prices[vendors[0]]
    return len(vendors) > 1 and all(prices[v] == first for v in vendors[1:])


def falls(amounts):
    """True if any amount is lower than the one ranked before it."""
    return any(a > b for a, b in zip(amounts, amounts[1:]))


def build_bids(items):
    """One row per bid. Vendors sharing a rank and every item price count as one bid.

    TxDOT publishes two totals for a price-plus-time (A+B) contract. The download's leaves the $/D time
    lines out (bid_total); its dashboard's adds them (bid_total_with_time). Elsewhere the two are equal.

    Each line is rounded half up to the cent before adding (line_sum_rounded), which the owner approved on
    Dec 23, 2026 after checking both golden files. Before 2025, fractions of a cent are cut off instead: the
    methods differ on 40 of those 332 bids, and all 40 match TxDOT's total only that way. That's inferred from
    the totals, not documented by TxDOT.
    The unrounded line_sum stays beside it for comparison.
    """
    lettings = defaultdict(dict)
    columns = ["letting_id", "vendor", "item_sequence", "bid_item_unit_price_amount", "extension",
               "extension_rounded", "flag_time_line", "bid_rank_sequence_number", "bid_total_amount",
               "low_bidder_flag", "contract", "let_date", "work"]
    for letting, vendor, seq, price, ext, rounded, is_time, rank, total, low, *where in zip(
            *(items[c] for c in columns)):
        b = lettings[letting].setdefault(vendor, dict(
            prices={}, line_sum=Decimal(0), line_sum_rounded=Decimal(0), ab_amount=Decimal(0),
            rank=int(rank), bid_total=Decimal(total), low=low == "true", where=where))
        b["prices"][seq] = price
        if is_time:
            b["ab_amount"] += ext
        else:
            b["line_sum"] += ext
            b["line_sum_rounded"] += rounded
    out = []
    for letting, vendors in lettings.items():
        ranks = defaultdict(list)
        for v in sorted(vendors):
            ranks[vendors[v]["rank"]].append(v)
        found = []
        for rank in sorted(ranks):
            group = ranks[rank]
            joint = same_bid({v: vendors[v]["prices"] for v in group}, group)
            for n, names in enumerate([group] if joint else [[v] for v in group], 1):
                b = vendors[names[0]]
                found.append(dict(
                    bid_id=f"{letting}_{rank}" + (f"-{n}" if len(group) > 1 and not joint else ""),
                    letting_id=letting, contract=b["where"][0], let_date=b["where"][1], work=b["where"][2],
                    bidder=" / ".join(names), partners=len(names), rank=rank, low_bidder=b["low"],
                    bid_total=b["bid_total"], items=len(b["prices"]), line_sum=b["line_sum"],
                    line_sum_rounded=b["line_sum_rounded"], total_diff=b["line_sum"] - b["bid_total"],
                    total_diff_rounded=b["line_sum_rounded"] - b["bid_total"], ab_amount=b["ab_amount"],
                    bid_total_with_time=b["bid_total"] + b["ab_amount"],
                    flag_joint=joint, flag_shared_rank_not_joint=len(group) > 1 and not joint))
        by_total = falls([b["bid_total"] for b in found])
        by_both = falls([b["bid_total_with_time"] for b in found])
        for b in found:
            b |= dict(flag_out_of_order_total_only=by_total, flag_out_of_order=by_both,
                      flag_misses_total=abs(b["total_diff"]) > TOTAL_TOLERANCE,
                      flag_misses_total_rounded=abs(b["total_diff_rounded"]) > TOTAL_TOLERANCE)
        out += found
    return pd.DataFrame(out, columns=BID_COLUMNS)


BID_COLUMNS = ["bid_id", "letting_id", "contract", "let_date", "work", "bidder", "partners", "rank",
               "low_bidder", "bid_total", "items", "line_sum", "line_sum_rounded", "total_diff",
               "total_diff_rounded", "ab_amount", "bid_total_with_time", "flag_joint", "flag_shared_rank_not_joint",
               "flag_out_of_order_total_only", "flag_out_of_order", "flag_misses_total", "flag_misses_total_rounded"]


def build_lettings(rows, items, bids):
    """One row per letting (contract + let date)."""
    first = rows.drop_duplicates("letting_id").set_index("letting_id")
    let = first[["contract", "let_date", "work", "sealed_engineer_s_estimate", "spec_book_year"]].copy()
    districts = rows[["letting_id", "district_division"]].drop_duplicates().sort_values("district_division")
    let["district_division"] = districts.groupby("letting_id").district_division.agg(" / ".join)
    let["sealed_estimate"] = [Decimal(v) for v in let.pop("sealed_engineer_s_estimate")]
    let["federal"] = (rows.federal_project_number != "").groupby(rows.letting_id).any()
    let["raw_rows"] = rows.groupby("letting_id").size()
    let["bids"] = bids.groupby("letting_id").size()
    let["vendors"] = items.groupby("letting_id").vendor.nunique()
    let[["bids", "vendors"]] = let[["bids", "vendors"]].fillna(0).astype(int)
    let["weekday"] = pd.to_datetime(let.let_date).dt.day_name()
    let["flag_weekend"] = let.weekday.isin(["Saturday", "Sunday"])
    let["flag_no_bidders"] = let.bids == 0
    let["flag_zero_estimate"] = let.sealed_estimate == 0        # leave out of low bid / estimate ratios
    chosen = items.groupby(["letting_id", "item_sequence"]).flag_unselected_alternate.nunique()
    let["flag_alternates_split"] = let.index.isin({k[0] for k in chosen.index[chosen > 1]})
    let["flag_price_plus_time"] = let.index.isin(set(items.letting_id[items.flag_time_line]))
    let["flag_rebid_later"] = let.let_date < let.groupby("contract").let_date.transform("max")
    let["content_hash"] = pd.Series(letting_hashes(rows, SOURCE_COLUMNS))
    let["flag_same_bidders_and_items"] = False
    let["same_prices_too"] = False
    repeated = let[(let.groupby("contract").contract.transform("size") > 1) & (let.bids > 0)]
    lines = items[items.letting_id.isin(repeated.index)]
    offers = {k: (frozenset(g.vendor), frozenset(zip(g.bid_code, g.measurement_unit, g.bid_item_quantity)),
                  frozenset(zip(g.vendor, g.item_sequence, g.bid_item_unit_price_amount)))
              for k, g in lines.groupby("letting_id")}
    for _, group in repeated.groupby("contract"):
        for i, a in enumerate(group.index):
            for b in group.index[i + 1:]:
                if offers[a][:2] == offers[b][:2]:
                    let.loc[[a, b], "flag_same_bidders_and_items"] = True
                    let.loc[[a, b], "same_prices_too"] = offers[a][2] == offers[b][2]
    return let.reset_index()


def check_estimates(estimates):
    """Per project: do its estimate lines add up to its sealed estimate? Returns one row per project."""
    used = estimates[~estimates.flag_time_line & ~estimates.flag_unselected_alternate]
    sums = defaultdict(Decimal)
    for letting, project, q, p in zip(used.letting_id, used.project_id, used.bid_item_quantity,
                                      used.bid_item_unit_price_amount):
        sums[letting, project] += Decimal(q) * Decimal(p)
    projects = estimates.drop_duplicates(["letting_id", "project_id"])[
        ["letting_id", "project_id", "work", "sealed_engineer_s_estimate_1", "bid_total_amount"]].copy()
    projects["sealed"] = [Decimal(v) for v in projects.pop("sealed_engineer_s_estimate_1")]
    projects["own_total"] = [Decimal(v) for v in projects.pop("bid_total_amount")]
    projects["line_sum"] = [sums[k] for k in zip(projects.letting_id, projects.project_id)]
    projects["flag_differs"] = (projects.line_sum - projects.sealed).abs() > ESTIMATE_TOLERANCE
    projects["flag_matches_own_total"] = (projects.line_sum - projects.own_total).abs() <= ESTIMATE_TOLERANCE
    return projects


def quantity_by_code(rows):
    totals = defaultdict(Decimal)
    for letting, code, q in zip(rows.letting_id, rows.bid_code, rows.bid_item_quantity):
        totals[letting, code] += Decimal(q)
    return totals


def compare_quantities(estimates, items):
    """Estimate against bidder quantity by letting and item code, whatever the sequence numbers say.

    Used only to report and flag; estimate lines are never matched or removed on this basis.
    """
    one_bidder = items[~items.flag_unselected_alternate & ~items.flag_time_line].drop_duplicates(
        ["letting_id", "item_sequence"])
    ours, theirs = quantity_by_code(estimates[~estimates.flag_time_line]), quantity_by_code(one_bidder)
    both = [k for k in ours if theirs.get(k)]
    return pd.DataFrame([(*k, ours[k], theirs[k], ours[k] != theirs[k], ours[k] == 2 * theirs[k]) for k in both],
                        columns=["letting_id", "bid_code", "estimate_quantity", "bidder_quantity",
                                 "differs", "doubled"]).astype({"differs": bool, "doubled": bool})


def fill_flags(table):
    """A flag that doesn't apply to a row is False, not blank."""
    flags = [c for c in table if c.startswith("flag_")]
    table[flags] = table[flags].astype("boolean").fillna(False).astype(bool)
    return table


def clean(raw, aliases=None):
    """Raw rows to the clean tables."""
    if aliases is None:
        aliases = {a["from"]: a["to"] for a in json.loads(ALIASES.read_text())}
    for c in REQUIRED_AMOUNTS:
        blank = raw[raw[c] == ""]
        if len(blank):
            raise ParseError(f"{c} is blank on {len(blank)} rows, first at {blank.raw_file.iloc[0]} "
                             f"line {blank.raw_line.iloc[0]}")
    rows = add_columns(raw, aliases)
    is_bid = rows.row_kind == "bidder"
    names = rows[is_bid].groupby("letting_id")[["vendor", "vendor_name"]].nunique()
    if (names.vendor < names.vendor_name).any():
        raise ParseError("an alias merges two bidders in the same letting: "
                         f"{names.index[names.vendor < names.vendor_name].tolist()}")
    copies = rows[is_bid & rows.flag_exact_duplicate]
    items = flag_bidder_items(rows[is_bid & ~rows.flag_exact_duplicate])
    estimates, doubled = match_estimates(rows[rows.row_kind == "estimate"], items)
    removed = fill_flags(pd.concat([copies.assign(removed_because="exact duplicate bidder row"), doubled]))
    force = rows[rows.row_kind == "force account"]
    bids = build_bids(items)
    lettings = build_lettings(rows, items, bids)
    projects = check_estimates(estimates)
    quantities = compare_quantities(estimates, items)
    project_total = projects.groupby("letting_id").sealed.agg(sum)
    lettings["projects_sealed_estimate"] = lettings.letting_id.map(project_total)
    lettings["flag_sealed_estimates_disagree"] = [
        pd.notna(p) and abs(p - s) > ESTIMATE_TOLERANCE
        for p, s in zip(lettings.projects_sealed_estimate, lettings.sealed_estimate)]
    lettings["flag_estimate_sum_differs"] = lettings.letting_id.isin(projects.letting_id[projects.flag_differs])
    lettings["flag_estimate_quantity_differs"] = lettings.letting_id.isin(quantities.letting_id[quantities.differs])

    over = bids[bids.total_diff_rounded.abs() > QUARANTINE_OVER]
    reasons = {k: f"{len(g)} of {(bids.letting_id == k).sum()} bids differ from their lines by more than "
                  f"${QUARANTINE_OVER} (largest ${g.total_diff_rounded.abs().max().quantize(CENT):,})"
               for k, g in over.groupby("letting_id")}
    held = lambda t: t.letting_id.isin(reasons)
    quarantine = fill_flags(pd.concat([t[held(t)] for t in (items, estimates, force)]))
    quarantine["quarantined_because"] = quarantine.letting_id.map(reasons)
    lettings["quarantined_because"] = [reasons.get(x, "") for x in lettings.letting_id]

    estimate = lettings.set_index("letting_id").sealed_estimate
    bids["sealed_estimate"] = bids.letting_id.map(estimate)
    bids["bids_in_letting"] = bids.groupby("letting_id").letting_id.transform("size")
    tables = {"lettings": lettings, "bids": bids[~held(bids)], "bid_items": items[~held(items)],
              "estimate_items": estimates[~held(estimates)], "force_account": force[~held(force)],
              "removed_rows": removed, "quarantine": quarantine, "quarantined_bids": bids[held(bids)],
              "estimate_projects": projects, "estimate_quantities": quantities[quantities.differs],
              "letting_versions": rows.iloc[:0].assign(content_hash="", replaced_by_hash="")}
    return {name: t.reset_index(drop=True) for name, t in tables.items()}


# ---- writing ----

def write_table(job):
    path, table = job
    with open(path, "wb") as f, gzip.GzipFile("", "wb", 5, f, mtime=0) as z:    # same input, same bytes
        table.to_csv(io.TextIOWrapper(z, "utf-8", newline=""), index=False, quoting=csv.QUOTE_MINIMAL)
    return path.name, len(table), path.stat().st_size


def write_tables(tables, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    jobs = [(out / f"{name}.csv.gz", t) for name, t in tables.items()]
    with ProcessPoolExecutor(4) as pool:
        for name, rows, size in pool.map(write_table, jobs):
            print(f"  {name:28} {rows:>9,} rows {size / 1e6:>7.1f} MB")


def main():
    try:
        tables = clean(read_raw())
    except ParseError as e:
        sys.exit(f"FAILED: {e}")
    write_tables(tables)


if __name__ == "__main__":
    main()
