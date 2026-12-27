"""Load Tennessee DOT's lettings: preserve, read, check, and write the tables, results and change log.

Run from the repository root:  python -m pipeline.checks_tennessee   (after save_tennessee has brought the PDFs in)

A letting is used only if it passes every check in check_tennessee.py, including the ones that compare TDOT's three
documents. Otherwise the whole letting goes to quarantine with its reasons. Statuses are the same as for the other states:
PASS, FAIL, NOT YET, and HELD, when some lettings fail and all of them are in quarantine. ALERT asks for a look and holds nothing up.
Changing a threshold here needs the owner's OK.
"""
import hashlib
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from pipeline import parse_tennessee as tn
from pipeline import tennessee_log
from pipeline.check_tennessee import DOCUMENTS, ORDER, alternate, blank_project, left_out, pair_names, plain_name, problems, winner
from pipeline.checks import Check, listed, verdict
from pipeline.parse_texas import ParseError, write_tables
from pipeline.preserve_tennessee import RAW, preserve, read_table
from pipeline.save_tennessee import entries, newest

OUT = Path("data/checks/tennessee")
CLEAN = Path("data/clean/tennessee")
GOLDEN = Path("tests/golden/tennessee")
SPOT_CHECK = OUT / "bidtabs_spotcheck.csv"
WORKERS = 4
ENOUGH = 12         # lettings to load before the drift alarm has a usual level to compare with
# The drift alarm's ranges for a year: the lowest and highest of 2021 to 2025, widened by 20%. Approved by Aaron, Dec 27, 2026.
BANDS = {"lettings": (8, 16), "item_rows": (29_238, 58_864), "bids_per_contract": (1.6, 3.1), "rows_per_bid": (36.6, 66.6)}
UNITS = {"ACRE", "BAG", "C.F.", "C.Y.", "CYCL", "DAY", "DOLL", "EACH", "GAL.", "HOUR", "L.F.", "L.M.", "LB.", "LS", "M.G.", "MBFM", "S.F.", "S.Y.", "STA.",
         "TON", "UNIT", "V.F."}
ITEM_COLUMNS = ["contract", "opened", "line", "category_no", "category", "item", "description", "quantity_printed", "quantity_split", "quantity", "unit",
                "bidder", "price_printed", "unit_price", "amount_printed", "amount", "priced", "page", "raw_file"]
COLUMNS = {
    "lettings": ["opened", "contracts", "contracts_with_items", "bids", "rejected_bids", "left_out_bids", "items", "low_total_printed", "awarded_total_printed", "estimate_total_printed",
                 *(f"{d}_{c}" for d in DOCUMENTS for c in ("file", "sha256", "url", "saved_at", "pages"))],
    "contracts": ["contract", "opened", "call", "project", "counties", "description", "length", "completion", "dbe_goal", "status", "bidders", "rejected_bidders", "left_out_bidders", "items",
                  "alternate_sets", "time_bid", "awarded_to", "awarded_to_printed", "award_printed", "award", "award_cost", "estimate_printed", "estimate",
                  "percent_over_estimate", "flag_not_lowest", "flag_name_differs", "flag_left_out_lower", "flag_project_blank", "flag_set_dollar", "left_out_of", "raw_file", "page"],
    "bidders": ["contract", "opened", "bidder", "rank", "total_printed", "total", "cost_printed", "cost", "time_cost_printed", "time_cost", "days_printed", "awarded", "rejected", "left_out", "name_in_results", "flag_name_differs", "raw_file"],
    "bid_items": ITEM_COLUMNS,
    "category_totals": ["contract", "opened", "category_no", "category", "bidder", "subtotal_printed", "subtotal", "page", "raw_file"],
    "quarantine": ["opened", "contracts", "quarantined_because", "files"],
    "quarantine_items": ITEM_COLUMNS}


def pictured(line):
    """Does any page hold marks but no text? A page with neither is only blank."""
    return any(marks and not characters for characters, marks in zip(line["characters"], line["marks"])) or not line["rows"]


def one(job):
    """Read and check one letting. Returns (date, letting, {check: what's wrong})."""
    date, files, lines = job
    paths = {d: RAW / e["file"] for d, e in files.items() if not lines[d].get("error") and not pictured(lines[d])}
    letting = tn.read({d: read_table(lines[d]) for d in DOCUMENTS}) if set(paths) == set(DOCUMENTS) else None
    return date, letting, problems(letting, paths, date)


def item_rows(letting, date, file):
    line = {(i["contract"], i["line"]): i for i in letting.items}
    rows = []
    for p in letting.prices:
        i, priced = line[p["contract"], p["line"]], bool(p["price_printed"])
        rows.append(i | p | dict(opened=date, quantity=tn.number(i["quantity_printed"]) if i["quantity_printed"] else "",
                                 unit_price=tn.number(p["price_printed"]) if priced else "",
                                 amount=tn.number(p["amount_printed"]) if priced else "", priced=priced, raw_file=file))
    return rows


def contract_rows(letting, date, files):
    """One row per contract in any of the documents, and one per bid. TDOT gives only the total of a bid it leaves out of the Summary.

    A left-out bid on a contract the Summary does have is kept with its total, but has no rank and isn't counted in bidders.
    """
    contracts, bidders = [], []
    for c, results in letting.apparent.items():
        k, a = letting.contracts.get(c), letting.awards.get(c, results)
        printed = k["cover"] if k else results["bids"]
        bids = {b: tn.number(v) for b, v in printed.items()}
        names = pair_names(k["cover"], results["bids"])[0] if k else {b: b for b in bids}
        rejected, source = "REJECTED" in a["status"], "summary_of_bids" if k else "apparent_bid_results"
        won = winner(letting, c) if c in letting.awards else None
        parts, extra = k["cover_time"] if k else {}, left_out(c, letting)
        cost = {b: tn.number(parts[b][0]) if b in parts else total for b, total in bids.items()}
        award, estimate = next(iter(a["bids"].values()), "") if won else "", a["estimate_printed"]
        renamed = {b: plain_name(b) != plain_name(o) for b, o in names.items()}
        items = [i for i in letting.items if i["contract"] == c]
        contracts.append(dict(
            contract=c, opened=date, call=a["call"], project=a["project"] or results["project"], counties=k["counties"] if k else results["county"], description=a["description"],
            length=k["length"] if k else "", completion=k["completion"] if k else "", dbe_goal=k["dbe_goal"] if k else "", status=a["status"], bidders=len(bids),
            rejected_bidders=len(bids) if rejected else 0, left_out_bidders=len(extra), items=len(items),
            alternate_sets=len({alternate(i["category"]) for i in items} - {None}), time_bid=bool(parts), awarded_to=won or "",
            awarded_to_printed=next(iter(a["bids"]), "") if won else "", award_printed=award, award=tn.number(award) if award else "", award_cost=cost[won] if won else "", estimate_printed=estimate,
            estimate=tn.number(estimate) if estimate else "",
            percent_over_estimate=round(100 * (bids[won] / tn.number(estimate) - 1), 2) if won and not parts and tn.number(estimate) else "",
            flag_not_lowest=bool(won) and bids[won] > min(bids.values()), flag_name_differs=any(renamed.values()),
            flag_left_out_lower=bool(won) and any(tn.number(v) < bids[won] for v in extra.values()), flag_project_blank=blank_project(c, letting),
            flag_set_dollar=any(i["unit"] == tennessee_log.SET_DOLLAR for i in items),
            left_out_of="Summary of Bids" if bids and not k else "" if c in letting.awards else "Contract Awards", raw_file=files[source]["file"], page=k["page"] if k else results["page"]))
        bidders += [dict(contract=c, opened=date, bidder=b, rank=1 + sum(v < total for v in bids.values()), total_printed=printed[b], total=total, cost=cost[b],
                         **dict(zip(("cost_printed", "time_cost_printed", "days_printed"), parts.get(b, ("", "", "")))),
                         time_cost=tn.number(parts[b][1]) if b in parts else "",
                         awarded=b == won, rejected=rejected, left_out=False, name_in_results=names[b], flag_name_differs=renamed[b], raw_file=files[source]["file"])
                    for b, total in bids.items()]
        bidders += [dict(contract=c, opened=date, bidder=b, rank="", total_printed=v, total=tn.number(v), cost="", cost_printed="", time_cost_printed="",
                         days_printed="", time_cost="", awarded=False, rejected=rejected, left_out=True, name_in_results=b, flag_name_differs=False,
                         raw_file=files["apparent_bid_results"]["file"]) for b, v in extra.items()]
    return contracts, bidders


def build(results, sources, lines):
    rows = {name: [] for name in COLUMNS}
    for date, letting, wrong in results:
        files = sources[date]
        if wrong:
            rows["quarantine"].append(dict(opened=date, contracts=len(letting.apparent) if letting else 0, files="; ".join(e["file"] for e in files.values()),
                                           quarantined_because="; ".join(f"{k}: {v}" for k, v in wrong.items())))
            if letting:
                rows["quarantine_items"] += item_rows(letting, date, files["summary_of_bids"]["file"])
            continue
        contracts, bidders = contract_rows(letting, date, files)
        totals = letting.printed_totals
        rows["lettings"].append(dict(
            opened=date, contracts=len(contracts), contracts_with_items=len(letting.contracts), bids=len(bidders),
            rejected_bids=sum(b["rejected"] for b in bidders), left_out_bids=sum(b["left_out"] for b in bidders), items=len(letting.items),
            low_total_printed=totals["apparent_bid_results"][0], awarded_total_printed=totals["contract_awards"][0],
            estimate_total_printed=totals["contract_awards"][1]) | {f"{d}_{c}": v for d in DOCUMENTS for c, v in dict(
                file=files[d]["file"], sha256=files[d]["sha256"], url=files[d]["url"] or "", saved_at=files[d]["downloaded_at"], pages=lines[date][d]["pages"]).items()})
        rows["contracts"] += contracts
        rows["bidders"] += bidders
        rows["bid_items"] += item_rows(letting, date, files["summary_of_bids"]["file"])
        rows["category_totals"] += [s | dict(opened=date, subtotal=tn.number(s["subtotal_printed"]) if s["subtotal_printed"] else "",
                                             raw_file=files["summary_of_bids"]["file"]) for s in letting.subtotals]
    return {name: pd.DataFrame(rows[name], columns=columns) for name, columns in COLUMNS.items()}


# ---- checks across the load ----

def accounted(sources, t):
    used, held = list(t["lettings"].opened), list(t["quarantine"].opened)
    return Check("Every letting saved is used or quarantined", "PASS" if sorted(used + held) == sorted(sources) else "FAIL",
                 f"{len(sources)} saved = {len(used)} used + {len(held)} quarantined")


def held_checks(results):
    """One line per check in check_tennessee.py. Only quarantined lettings may fail one."""
    out, readable = [], [r for r in results if ORDER[0] not in r[2]]
    for name in ORDER:
        base = results if name == ORDER[0] else readable
        failed = [date for date, _, wrong in results if name in wrong]
        out.append(Check(name, "HELD" if failed else "PASS",
                         f"{len(base) - len(failed)} of {len(base)} lettings" + (f"; quarantined: {listed(failed, 40)}" if failed else "")))
    return out


def notes(t):
    """Things a person should look at. They don't change what's used."""
    c, b = t["contracts"], t["bidders"]
    won = c[c.awarded_to != ""]
    high = won[won.flag_not_lowest.astype(bool)]
    return [verdict("Every award went to the lowest bidder", len(high), f"all {len(won)} awards",
                    f"{len(high)} of {len(won)} didn't, all flagged: {listed(sorted(high.contract), 40)}"),
            Check("Bids TDOT left out of the Summary of Bids", "PASS", f"{int(b.left_out.astype(bool).sum())} of {len(b)} bids, kept with their totals and flagged; "
                  f"{int(c.flag_left_out_lower.astype(bool).sum())} contracts had one below the award"),
            Check("Bidder names differ between documents", "PASS", f"{int(b.flag_name_differs.astype(bool).sum())} of {len(b)} bids, paired on an equal total and flagged")]


def unchanged(t, sources, lines):
    """Every printed number in our tables, counted again in the untouched tables."""
    wrong, numbers = [], 0
    for r in t["lettings"].itertuples():
        source = {d: Counter(w["text"] for w in read_table(lines[r.opened][d])) for d in DOCUMENTS}
        c, b, i, s = (t[n][t[n].opened == r.opened] for n in ("contracts", "bidders", "bid_items", "category_totals"))
        once = i.drop_duplicates(["contract", "line"])
        whole = once[~once.quantity_split.astype(bool)].quantity_printed
        listed_there = b[b.raw_file == r.summary_of_bids_file].total_printed
        won = b[b.awarded.astype(bool)]
        ours = {"summary_of_bids": Counter([*i.price_printed, *i.amount_printed, *whole, *s.subtotal_printed,
                                            *2 * [*listed_there, *b.cost_printed, *b.time_cost_printed]]),
                "apparent_bid_results": Counter([*b.total_printed, r.low_total_printed]),
                "contract_awards": Counter([*c.award_printed, *won.cost_printed, *won.time_cost_printed, *c.estimate_printed, r.awarded_total_printed, r.estimate_total_printed])}
        for d, counted in ours.items():
            counted.pop("", None)
            numbers += sum(counted.values())
            if counted - source[d]:
                wrong.append(f"{r.opened} {d}: {listed(counted - source[d], 3)}")
    return verdict("TDOT's printed numbers are unchanged", wrong, f"all {numbers:,} are in the untouched tables", listed(wrong))


def keys(t):
    i, b, c = t["bid_items"], t["bidders"], t["contracts"]
    repeated = sum(int(table.duplicated(on).sum()) for table, on in (
        (i, ["contract", "opened", "bidder", "line"]), (b, ["contract", "opened", "bidder"]), (c, ["contract", "opened"])))
    again = c[c.contract.duplicated(keep=False)]
    return Check("Contract + letting + bidder + line is unique", "FAIL" if repeated else "PASS",
                 f"{len(i):,} prices, {repeated} repeated; contracts in more than one letting: {listed(sorted(set(again.contract))) or 'none'}")


def schema(t):
    b, i, c = t["bidders"], t["bid_items"], t["contracts"]
    priced, ranked = i[i.priced.astype(bool)], b[~b.left_out.astype(bool)]
    fixed = priced[priced.unit == tennessee_log.SET_DOLLAR].groupby(["contract", "opened", "line"]).amount.nunique()
    wrong = {"bid total not above zero": (b.total <= 0).sum(), "bidder with no name": (b.bidder == "").sum(),
             "quantity not above zero": (i.quantity <= 0).sum(), "negative price": (priced.unit_price < 0).sum(),
             "no unit": (i.unit == "").sum(), "no description": (i.description == "").sum(), "bidders differ on a set-dollar item": (fixed > 1).sum(),
             "awarded with no estimate above zero": sum(e == "" or e <= 0 for e in c[c.awarded_to != ""].estimate),
             "rank outside 1 to the bidder count": ((ranked["rank"] < 1) | (ranked["rank"] > ranked.groupby(["contract", "opened"]).bidder.transform("size"))).sum()}
    wrong = {k: int(v) for k, v in wrong.items() if v}
    return verdict("Required values are present and in range", wrong, f"{len(i):,} item rows, {len(b):,} bids",
                   "; ".join(f"{k}: {v:,}" for k, v in wrong.items()))


def by_year(t):
    """What TDOT's files hold each year. Lettings in quarantine are counted too, so holding one back doesn't look like missing data."""
    used, held = t["bid_items"], t["quarantine_items"]
    keys = ["contract", "opened", "bidder"]
    bids = pd.concat([used[keys], held[keys]]).drop_duplicates()
    out = pd.DataFrame({"lettings": pd.concat([t["lettings"].opened, t["quarantine"].opened]).str[:4].value_counts(),
                        "quarantined": t["quarantine"].opened.str[:4].value_counts(),
                        "contracts": bids.drop_duplicates(["contract", "opened"]).opened.str[:4].value_counts(),
                        "bids": bids.opened.str[:4].value_counts(),
                        "item_rows": pd.concat([used.opened, held.opened]).str[:4].value_counts()})
    out = out.fillna(0).astype(int).rename_axis("year").sort_index()
    return out.assign(bids_per_contract=(out.bids / out.contracts).round(2), rows_per_bid=(out.item_rows / out.bids).round(1)).reset_index()


def proposed(years):
    """The lowest and highest full year, widened by 20%, as for the other states. The newest year may not be over, so it isn't used."""
    full = years[years.year < years.year.max()]
    whole = lambda c: pd.api.types.is_integer_dtype(full[c])
    return {c: tuple(int(v) if whole(c) else round(float(v), 1) for v in (full[c].min() * 0.8, full[c].max() * 1.2))
            for c in ("lettings", "item_rows", "bids_per_contract", "rows_per_bid")}


def drift(t, bands=None):
    """ALERT means a person should look, and holds nothing up. The ranges need the owner's OK before they're used."""
    bands, years = BANDS if bands is None else bands, by_year(t)
    say = lambda ranges: "; ".join(f"{name.replace('_', ' ')} {low:,} to {high:,}" for name, (low, high) in ranges.items())
    odd = [f"new unit {u}" for u in sorted(set(t["bid_items"].unit) - UNITS)]
    odd += [f"{r.year} {name.replace('_', ' ')} {getattr(r, name):,}" for r in years.itertuples() for name, (low, high) in bands.items()
            if getattr(r, name) > high or getattr(r, name) < low and not (name in ("lettings", "item_rows") and r.year == years.year.max())]
    name, n = "Drift alarm: a year far outside the others, or a new unit", len(t["lettings"])
    if odd:
        return Check(name, "ALERT", f"look at: {listed(odd)}")
    if bands:
        return Check(name, "PASS", f"Ranges for a year: {say(bands)}; {len(UNITS)} known units")
    return Check(name, "NOT YET", f"no new units; {n} of {ENOUGH} lettings needed to set a usual row count" if n < ENOUGH else
                 f"no new units; needs the owner's OK on these ranges for a year: {say(proposed(years))}")


def spot_check(t):
    """20 contracts for the owner to look up by hand on BidTabs.us: four with a quirk, then 16 picked by chance, spread over the years."""
    c = t["contracts"][(t["contracts"].awarded_to != "") & (t["contracts"].bidders >= 2)].copy()
    c["order"] = [hashlib.sha256(f"{a} {b}".encode()).hexdigest() for a, b in zip(c.contract, c.opened)]
    c, why = c.sort_values("order"), {}
    for column, reason in (("flag_left_out_lower", "a lower bid is in TDOT's results but not in its Summary of Bids; we don't count it"),
                           ("flag_not_lowest", "TDOT didn't award it to the lowest bidder"),
                           ("time_bid", "cost plus time: our total includes the value of time"), ("flag_set_dollar", "has set-dollar items")):
        fits = c[c[column].astype(bool) & ~c.index.isin(why)]
        if len(fits):
            why[fits.index[0]] = reason
    rest = c[~c.index.isin(why)]
    year = rest.opened.str[:4]
    rest = rest.assign(turn=rest.groupby(year).cumcount(), year=year).sort_values(["turn", "year"], ascending=[True, False])
    why |= {i: "picked by chance" for i in rest.index[:20 - len(why)]}
    return pd.DataFrame([dict(contract=r.contract, let_date=r.opened, call=r.call, counties=r.counties, project=r.description, chosen_because=why[r.Index],
                              our_winner=r.awarded_to, our_winning_total=r.award, our_bidder_count=r.bidders, bidtabs_winning_total="",
                              bidtabs_bidder_count="", matches="", notes="") for r in c.loc[list(why)].itertuples()])


def golden_check(paths):
    waiting = [p.stem for p in paths if json.loads(p.read_text())["confirmed_by_owner"] is None]
    return Check("Two contracts match the owner's hand check", "NOT YET" if waiting or len(paths) < 2 else "PASS",
                 f"waiting for the owner: {listed(waiting) or 'no golden files yet'}" if waiting or len(paths) < 2 else "both confirmed")


def load_status(results):
    """A broken table stops the load. A failed cross-check, or a check that can't run yet, leaves it provisional."""
    failed = {c.name for c in results if c.status == "FAIL"}
    if failed & {"Every letting saved is used or quarantined", "TDOT's printed numbers are unchanged", "Contract + letting + bidder + line is unique"}:
        return "stopped"
    return "provisional" if failed or any(c.status == "NOT YET" for c in results) else "passed"


def main():
    try:
        index, sources = preserve(), dict(sorted(newest().items()))
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    lines = {date: {d: index[e["file"]] for d, e in files.items()} for date, files in sources.items()}
    with ProcessPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, [(date, files, lines[date]) for date, files in sources.items()]))
    t = build(results, sources, lines)
    checks = [accounted(sources, t), *held_checks(results), *notes(t), unchanged(t, sources, lines), keys(t), schema(t), drift(t),
              golden_check(sorted(GOLDEN.glob("*.json")))]
    status = load_status(checks)
    OUT.mkdir(parents=True, exist_ok=True)
    for c in checks:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    t["quarantine"].to_csv(OUT / "quarantine.csv", index=False)
    source = f"{len(sources)} lettings, {len(entries())} PDFs"
    (OUT / "checks.json").write_text(json.dumps({"source": source, "load": status, "checks": [asdict(c) for c in checks]}, indent=2) + "\n")
    years = by_year(t)
    years.to_csv(OUT / "by_year.csv", index=False)
    print(f"\n{years.to_string(index=False)}\n\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    write_tables(t, CLEAN)
    if not SPOT_CHECK.exists():                 # never overwritten: the owner fills it in by hand
        spot_check(t).to_csv(SPOT_CHECK, index=False)
    print(f"\nChanges logged in {tennessee_log.OUT}/:")
    for r in tennessee_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>7,} rows, {r.log_entries:>6,} log entries  {r.rule}")


if __name__ == "__main__":
    main()
