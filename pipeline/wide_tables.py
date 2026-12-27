"""Build one wide table per state: one row for each bidder's price on each item, with the same columns in every state.

Run from the repository root, after the state loads:  python -m pipeline.wide_tables

The state tables in data/clean/<state>/ stay as they are and keep every column. These are copies in a
shared layout, written to data/clean/wide/. Values are copied as text, never reformatted. Blank means the state doesn't
publish it. There's one file per state because together they have more rows than an Excel sheet can hold.

Before a table replaces the old one, it's read back from disk and three things are checked:
  1. it has exactly the state table's rows, each once
  2. every copied value is the same text as in the state table
  3. each bidder's items add up to the total the state printed; any that don't must already be on the state's list
A failure of 1 or 2, or a new failure of 3, stops the build and leaves the old file alone.
"""
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.parse_texas import ParseError, write_table

CLEAN = Path("data/clean")
OUT = CLEAN / "wide"
GUIDE = Path("data/changes/wide")
CENT = Decimal("0.01")

# column: (what it holds, Texas column, Oregon column, Washington column, Tennessee column). A name in brackets is ours, worked out here.
COLUMNS = {
    "state": ("TX, OR, WA or TN", "[state]", "[state]", "[state]", "[state]"),
    "opening_id": ("one bid opening; a Texas or Tennessee contract can be opened twice", "letting_id", "contract", "contract", "[contract, opened]"),
    "contract": ("the state's contract number", "contract", "contract", "contract", "contract"),
    "opened": ("date bids were opened", "let_date", "contracts.listed_opened", "contracts.opened", "opened"),
    "work": ("Construction or Maintenance; blank where the state doesn't say", "work", "", "", ""),
    "place": ("Texas district or division; county or counties elsewhere", "district_division", "contracts.counties", "contracts.counties", "contracts.counties"),
    "project": ("project name", "project_name", "contracts.project", "contracts.title", "contracts.description"),
    "bidder_id": ("the state's number for the bidder", "", "bidders.vendor_id", "bidders.vendor_id", ""),
    "bidder": ("contractor's name", "vendor", "bidders.bidder", "bidders.bidder", "bidder"),
    "rank": ("1 is the lowest bid; blank for a rejected bidder Washington doesn't rank", "bid_rank_sequence_number", "rank", "bidders.rank", "bidders.rank"),
    "bid_total": ("the bidder's total as the state gives it, without the value of time on a Tennessee cost plus time job; repeats on every row, so never add it up", "bid_total_amount", "bidders.total", "bidders.total", "bidders.cost"),
    "joint_bid": ("True when two contractors share this bid, so its prices appear once under each name; blank where the state doesn't say", "[bids.flag_joint]", "", "", ""),
    "section": ("section of the bid form", "", "section", "section", "category"),
    "line": ("line on the bid form", "item_sequence", "line", "line", "line"),
    "alternate": ("the state's code for an alternate item; Washington prints BASE for the main job", "alternative_bid_code", "alt", "part", ""),
    "item": ("the state's item code; codes don't match between states; blank where the state prints none", "bid_code", "item", "", "item"),
    "item_name": ("the state's name for the item", "bid_item_description", "description", "description", "description"),
    "unit": ("unit of measure as the state writes it", "measurement_unit", "unit", "unit", "unit"),
    "standard_unit": ("the same unit in plain words; blank where we haven't confirmed the meaning", "[UNITS]", "[UNITS]", "[UNITS]", "[UNITS]"),
    "price_covers": ("one unit, or the whole line when the state prints a lump sum", "[always one unit]", "[lump_sum]", "[lump_sum]", "[always one unit]"),
    "quantity": ("quantity", "bid_item_quantity", "quantity", "quantity", "quantity"),
    "unit_price": ("price; see price_covers", "bid_item_unit_price_amount", "unit_price", "unit_price", "unit_price"),
    "amount": ("price for the line; Texas is quantity x price, rounded to the cent by us", "extension_rounded", "amount", "amount", "amount"),
    "counts_in_total": ("False for Texas time lines and for alternates not chosen or not priced", "[flag_time_line, flag_unselected_alternate]", "[always True]", "[part, bidders.total_covers]", "priced"),
    "estimate_unit_price": ("engineer's estimate for one unit, or for the whole line; see price_covers", "engineer_s_estimate_unit", "", "estimate_items.unit_price", ""),
    "estimate_total": ("engineer's estimate for the whole job; repeats on every row, so never add it up", "lettings.sealed_estimate", "", "contracts.estimate", "contracts.estimate"),
    "flags": ("our warnings about the row or its contract; rejected_bid marks a bid the state rejected", "[flag_ columns]", "[flag_ columns]", "[flag_ columns, rejected]", "[flag_ columns, time_bid, left_out_bidders, rejected]"),
    "raw_file": ("file it came from", "raw_file", "raw_file", "raw_file", "raw_file"),
    "raw_place": ("Texas: line in that file. Elsewhere: page of the PDF", "raw_line", "page", "page", "page")}
# Only units whose meaning is plain. The rest stay blank until their definitions are looked up.
UNITS = {"EA": "each", "EACH": "each", "LF": "foot", "FOOT": "foot", "SY": "square yard", "SQYD": "square yard", "SF": "square foot",
         "SQFT": "square foot", "CY": "cubic yard", "CUYD": "cubic yard", "CF": "cubic foot", "CUFT": "cubic foot", "TON": "ton",
         "LB": "pound", "GAL": "gallon", "HR": "hour", "HOUR": "hour", "DAY": "day", "AC": "acre", "ACRE": "acre", "MI": "mile",
         "MILE": "mile", "LS": "lump sum", "LUMP": "lump sum", "L.F.": "foot", "S.Y.": "square yard", "S.F.": "square foot",
         "C.Y.": "cubic yard", "C.F.": "cubic foot", "LB.": "pound", "GAL.": "gallon", "MI.": "mile", "L.S.": "lump sum", "WEEK": "week",
         "PAIR": "pair", "V.F.": "vertical foot", "STA.": "station (100 feet)", "MBFM": "thousand board feet", "DOLL": "dollar"}
UNCONFIRMED = {"MO", "STA", "TGL", "CYC", "BAG", "LMI", "$/D", "VF", "TF", "SQ", "MG", "MBF", "DOL", "FBM", "MFBM", "MGAL",
               "CALC", "CM", "CRHR", "EST.", "HUND", "L.M.", "MBM", "MO.", "T.F.", "UNIT",
               "CYCL", "M.G."}
KEYS = {"lettings": ["letting_id"], "contracts": ["contract"], "bidders": ["contract", "rank"]}       # what each table has once
WASHINGTON_KEYS = KEYS | {"bidders": ["contract", "bid_no"], "estimate_items": ["contract", "line"]}         # some rejected bidders have no rank
TENNESSEE_KEYS = {"contracts": ["contract", "opened"], "bidders": ["contract", "opened", "bidder"]}
STATES = {"texas": dict(code="TX", tables=["bid_items", "lettings", "bids"], source=1, row=["raw_file", "raw_line"], place=["raw_file", "raw_place"]),
          "oregon": dict(code="OR", tables=["bid_items", "bidders", "contracts"], source=2, row=["contract", "rank", "section", "line"],
                         place=["contract", "rank", "section", "line"]),
          "washington": dict(code="WA", tables=["bid_items", "bidders", "contracts", "estimate_items", "part_totals"], source=3, keys=WASHINGTON_KEYS,
                             row=["contract", "bid_no", "line"], place=["contract", "bidder_id", "line"],
                             id=(["contract", "bid_no"], "bidders", "vendor_id")),
          "tennessee": dict(code="TN", tables=["bid_items", "bidders", "contracts"], source=4, keys=TENNESSEE_KEYS,
                            row=["contract", "opened", "bidder", "line"], place=["contract", "opened", "bidder", "line"])}
TOTALS_ONLY = ["opening_id", "contract", "opened", "place", "bidder", "bid_total", "why", "raw_file"]


def read(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def look_up(rows, table, keys, column):
    """The column's value for each row, from a table that has each key once."""
    index = pd.MultiIndex.from_frame(table[keys]) if len(keys) > 1 else pd.Index(table[keys[0]])
    if not index.is_unique:
        raise ParseError(f"{keys} repeats, so {column} can't be looked up")
    wanted = pd.MultiIndex.from_frame(rows[keys]) if len(keys) > 1 else rows[keys[0]]
    found = pd.Series(table[column].values, index).reindex(wanted)
    if found.isna().any():
        raise ParseError(f"{found.isna().sum():,} rows have no match for {column}")
    return found.values


def flags(rows, contracts, keys, skip=()):
    """Names of the flags that are True, contract's first, joined with semicolons."""
    out = pd.Series("", rows.index)
    columns = [(c, look_up(rows, contracts, keys, c)) for c in contracts if c.startswith("flag_")]
    columns += [(c, rows[c].values) for c in rows if c.startswith("flag_")]
    for name, values in columns:
        if name not in skip:
            out = out.where(values != "True", out + "; " + name.removeprefix("flag_"))
    return out.str.removeprefix("; ")


def layout(code, rows, source, tables, extra, keys=KEYS):
    """The shared columns: copied where the guide names a column of the item table, otherwise from another table, otherwise from extra, otherwise blank."""
    out = {}
    for name, spec in COLUMNS.items():
        column = spec[source]
        if "." in column and not column.startswith("["):
            table, column = column.split(".")
            extra = extra | {name: look_up(rows, tables[table], keys[table], column)}
        out[name] = extra[name] if name in extra else rows[column].values if column in rows else ""
    wide = pd.DataFrame(out, index=range(len(rows)))
    wide["state"] = code
    wide["standard_unit"] = wide.unit.map(UNITS).fillna("")
    return wide.astype(object)


def texas(t):
    rows = t["bid_items"].reset_index(drop=True)
    joint = t["bids"].rename(columns={"rank": "bid_rank_sequence_number"})
    outside = (rows.flag_time_line == "True") | (rows.flag_unselected_alternate == "True")
    return layout("TX", rows, 1, t, {
        "joint_bid": look_up(rows, joint, ["letting_id", "bid_rank_sequence_number"], "flag_joint"), "price_covers": "one unit",
        "counts_in_total": outside.map({True: "False", False: "True"}), "flags": flags(rows, t["lettings"], ["letting_id"])})


def oregon(t):
    rows = t["bid_items"].reset_index(drop=True)
    return layout("OR", rows, 2, t, {
        "price_covers": rows.lump_sum.map({"True": "whole line", "False": "one unit"}), "counts_in_total": "True",
        "flags": flags(rows, t["contracts"], ["contract"])})


def washington(t):
    """The estimate's price for each line comes from estimate_items. Rejected bids keep their rows, marked rejected_bid."""
    rows = t["bid_items"].reset_index(drop=True)
    bidder = lambda column: look_up(rows, t["bidders"], WASHINGTON_KEYS["bidders"], column)
    covered = {text: set(text.split(" + ")) for text in t["bidders"].total_covers.unique()}
    counts = [covers == "ALL" or part in covered[covers] for part, covers in zip(rows.part, bidder("total_covers"))]
    notes = flags(rows, t["contracts"], ["contract"])
    rejected = pd.Series(bidder("rejected") == "True", rows.index)
    return layout("WA", rows, 3, t, {
        "price_covers": rows.lump_sum.map({"True": "whole line", "False": "one unit"}), "counts_in_total": pd.Series(counts).map({True: "True", False: "False"}),
        "flags": notes.where(~rejected, (notes + "; rejected_bid").str.removeprefix("; "))}, WASHINGTON_KEYS)


def opening(table):
    return table.contract + "_" + table.opened


def tennessee(t):
    """bid_total is the price of the items, so on a cost plus time job it leaves out the value of time. rank is still TDOT's order, on both."""
    rows, contracts = t["bid_items"].reset_index(drop=True), t["contracts"]
    contracts = contracts.assign(flag_time_bid=contracts.time_bid, flag_bid_left_out=(contracts.left_out_bidders != "0").map(str))
    notes = flags(rows, contracts, TENNESSEE_KEYS["contracts"])
    rejected = pd.Series(look_up(rows, t["bidders"], TENNESSEE_KEYS["bidders"], "rejected") == "True", rows.index)
    return layout("TN", rows, 4, t, {"opening_id": opening(rows).values, "price_covers": "one unit",
                                     "flags": notes.where(~rejected, (notes + "; rejected_bid").str.removeprefix("; "))}, TENNESSEE_KEYS)


def totals_only(t):
    """Tennessee's bids that have a total but no item prices, so they can't be in the wide table: rejected ones, and ones TDOT leaves out
    of its Summary of Bids. They go in a file of their own, so nothing is lost and the page can count them."""
    bids, priced = t["bidders"], pd.MultiIndex.from_frame(t["bid_items"][TENNESSEE_KEYS["bidders"]].drop_duplicates())
    alone = bids[~pd.MultiIndex.from_frame(bids[TENNESSEE_KEYS["bidders"]]).isin(priced)].reset_index(drop=True)
    why = alone.rejected.map({"True": "rejected_bid", "False": ""}).where(alone.left_out != "True", "bid_left_out")
    if (why == "").any():
        raise ParseError(f"tennessee: {(why == '').sum()} bids have no item prices and no reason")
    return alone.assign(opening_id=opening(alone), place=look_up(alone, t["contracts"], TENNESSEE_KEYS["contracts"], "counties"), bid_total=alone.total, why=why)[TOTALS_ONLY]


def bid_totals(wide):
    """[(opening, bidder, difference)] for bids whose items don't add up to the state's total, to the cent."""
    counted = wide[wide.counts_in_total == "True"]
    sums = counted.amount.map(Decimal).groupby([counted.opening_id, counted.bidder, counted.bid_total]).sum()
    return [(o, b, str(s - Decimal(total))) for (o, b, total), s in sums.items() if abs(s - Decimal(total)) > CENT]


def problems(state, wide, tables):
    """([reasons the copy is wrong], [bids that miss their total]). Lines rows up by where they came from, not by order."""
    spec, items = STATES[state], tables["bid_items"]
    ours = pd.MultiIndex.from_frame(wide[spec["place"]])
    if "id" in spec:                # the wide row names the bidder, the state row numbers it
        keys, table, column = spec["id"]
        items = items.assign(**{spec["place"][1]: look_up(items, tables[table], keys, column)})
    theirs = pd.MultiIndex.from_frame(items[spec["place"] if "id" in spec else spec["row"]])
    if len(wide) != len(items) or not ours.is_unique or not theirs.is_unique or len(ours.difference(theirs)):
        return [f"rows: {len(wide):,} here, {len(items):,} in the state table, {ours.duplicated().sum():,} repeated"], []
    copy = wide.set_axis(ours).reindex(theirs)
    bad = []
    for name, columns in COLUMNS.items():
        column = columns[spec["source"]]
        if column.startswith("["):
            continue
        if "." in column:
            table, column = column.split(".")
            keys = spec.get("keys", KEYS)[table]
            want = items[keys].merge(tables[table][keys + [column]], on=keys, how="left")[column].values
        else:
            want = items[column].values if column else ""
        differ = (copy[name].values != want).sum()
        if differ:
            bad.append(f"{name}: {differ:,} values differ from the state table")
    unknown = sorted(set(wide.unit) - set(UNITS) - UNCONFIRMED)
    if unknown:
        bad.append(f"units nobody has looked at: {', '.join(unknown)}")
    if bad:
        return bad, []
    return [], bid_totals(wide)


def known_misses(state, tables):
    """{(opening, bidder)} the state's own load already reports as missing a printed total."""
    if state == "washington":       # totals Washington rounded once, accepted at up to 2 cents
        bids, totals = tables["bidders"], tables["part_totals"]
        off = {(c, n) for c, n, d in zip(totals.contract, totals.bid_no, totals.total_minus_lines) if Decimal(d) != 0}
        return {(c, name) for c, n, name in zip(bids.contract, bids.bid_no, bids.bidder) if (c, n) in off}
    bids = tables.get("bids")
    if state != "texas" or "flag_misses_total_rounded" not in bids:
        return set()
    missed = bids[bids.flag_misses_total_rounded == "True"]
    return {(opening, name) for opening, names in zip(missed.letting_id, missed.bidder) for name in names.split(" / ")}


def save(state, wide, tables, out=OUT):
    """Write to a temporary file, check what's on disk, then put it in place."""
    out.mkdir(parents=True, exist_ok=True)
    temporary, final = out / f"{state}.checking", out / f"{state}.csv.gz"
    try:
        write_table((temporary, wide))
        back = pd.read_csv(temporary, dtype=str, keep_default_na=False, compression="gzip")
        bad, misses = problems(state, back, tables)
        if list(back) != list(wide) or not (back.values == wide.values).all():
            bad.append("the saved file isn't what was built")
        known = known_misses(state, tables)
        new = [m for m in misses if m[:2] not in known]
        if bad or new:
            raise ParseError(f"{state}: " + "; ".join(bad + [f"{o} {b} misses its total by {d}" for o, b, d in new[:5]]))
        temporary.replace(final)
    finally:
        temporary.unlink(missing_ok=True)
    return back, misses


def main():
    counts = []
    for state, spec in STATES.items():
        tables = {name: read(CLEAN / state / f"{name}.csv.gz") for name in spec["tables"]}
        try:
            wide, misses = save(state, globals()[state](tables), tables)
        except ParseError as e:
            sys.exit(f"FAILED, nothing replaced: {e}")
        if state == "tennessee":
            alone = totals_only(tables)
            write_table((OUT / f"{state}_totals_only.csv.gz", alone))
            print(f"{state}: {len(alone)} more bids have only a total: " + ", ".join(f"{n} {why}" for why, n in alone.why.value_counts().items()))
        copied = sum(not c[spec["source"]].startswith("[") for c in COLUMNS.values())
        bids = wide[["opening_id", "bidder"]].drop_duplicates().shape[0]
        print(f"{state}: {len(wide):,} rows, {wide.opening_id.nunique():,} openings, {bids:,} bids; {copied * len(wide):,} copied values "
              f"checked, 0 differ; {bids - len(misses):,} of {bids:,} bids add up to the printed total, {len(misses)} already reported")
        counts.append(wide.groupby(["state", "unit", "standard_unit"]).size().rename("rows").reset_index())
    GUIDE.mkdir(parents=True, exist_ok=True)
    guide = pd.DataFrame([(n, *c) for n, c in COLUMNS.items()], columns=["column", "meaning", "texas_source", "oregon_source", "washington_source", "tennessee_source"])
    guide.to_csv(GUIDE / "column_guide.csv", index=False)
    pd.concat(counts).sort_values(["standard_unit", "state", "unit"]).to_csv(GUIDE / "units.csv", index=False)


if __name__ == "__main__":
    main()
