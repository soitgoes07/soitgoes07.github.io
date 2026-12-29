"""Check the FP&A case study's figures. Prints every result and writes them to data/checks/sec_fpa/.

Run from the repository root:  python -m pipeline.checks_fpa

It preserves the filings as untouched tables, reads the figures, runs every check, and writes the clean tables, the
results and the change log. Statuses are the same as in checks.py. The limits come from the filings' own rounding, and
the owner approved them on Dec 28, 2026 (task 7 plan, section 4). Changing one needs the owner's OK. A failure in
INTEGRITY stops the load; any other failure is reported and leaves it provisional.
"""
import html
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pandera.pandas as pa

from pipeline import fpa_log
from pipeline import parse_fpa as pf
from pipeline.checks import Check, listed, verdict
from pipeline.parse_texas import ParseError
from pipeline.preserve_fpa import RAW, preserve, read

OUT = Path("data/checks/sec_fpa")
HALF_MILLION = Decimal("0.5")           # every PPG sales figure is rounded to $1 million
HALF_CENT = Decimal("0.005")
CENT = Decimal("0.01")
INTEGRITY = {"Our copy has every character of the filings", "Every figure is where we say it is", "Schema"}
FACTS = {"sales": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"), "profit": ("EarningsPerShareDiluted",)}
AXIS = "us-gaap:StatementBusinessSegmentsAxis"
MEMBER = {"Global Architectural Coatings": "ppg:GlobalArchitecturalCoatingsMember",
          "Performance Coatings": "ppg:PerformanceCoatingsMember", "Industrial Coatings": "ppg:IndustrialCoatingsMember"}


# ---- the files ----

def every_character(preserved, raw=RAW):
    """Strip the tags a second way, straight from the raw page, and compare all the text."""
    odd, total, pages = [], 0, 0
    for table, _, filing in preserved:
        if not filing["file"].endswith(".htm"):
            continue
        page = (raw / "sec" / filing["file"]).read_text(encoding="utf-8")
        page = re.sub(r"(?is)<!--.*?-->|<(script|style|title)\b.*?</\1>|<!doctype[^>]*>|<\?xml.*?\?>", "", page)
        theirs = re.sub(r"\s", "", html.unescape(re.sub(r"(?s)<[^>]+>", "", page)))
        ours = re.sub(r"\s", "", "".join(b["text"] for b in read(table)))
        pages, total = pages + 1, total + len(theirs)
        if ours != theirs:
            odd.append(filing["file"])
    return verdict("Our copy has every character of the filings", odd, f"{total:,} characters on {pages} pages",
                   f"{len(odd)} pages differ: {listed(odd)}")


def in_place(f, preserved):
    """Look every figure up again in the untouched table, and read its number again."""
    odd = []
    pages = {filing["file"]: {int(b["block"]): b for b in read(table)} for table, _, filing in preserved
             if filing["file"] in set(f.file)}
    for r in f.itertuples():
        block = pages[r.file].get(r.block)
        ok = block and r.as_printed in block["text"] and (block["table"], block["row"]) == (r.table, r.row)
        if ok and r.kind not in ("sales plan", "stock split"):
            printed = pf.number(r.as_printed)
            ok = r.value == printed or (r.kind == "sales" and r.company == "shw" and r.value * 1000 == printed)
        if not ok:
            odd.append(f"{r.file} block {r.block}")
    return verdict("Every figure is where we say it is", odd, f"all {len(f):,} figures", f"{len(odd)}: {listed(odd)}")


def schema(t):
    number = pa.Check(lambda v: isinstance(v, Decimal), element_wise=True)
    plans = {
        "figures": pa.DataFrameSchema({
            "company": pa.Column(str, pa.Check.isin(["shw", "ppg"])),
            "period": pa.Column(str, pa.Check.str_matches(r"^20\d\d(Q[1-4])?$")),
            "as_printed": pa.Column(str, pa.Check.str_length(min_value=1)),
            "block": pa.Column(int, pa.Check.ge(1))}),
        "scorecard": pa.DataFrameSchema({
            "year": pa.Column(int, pa.Check.isin(list(pf.YEARS))), "measure": pa.Column(str, pa.Check.isin(["adjusted", "reported"])),
            "plan_low": pa.Column(object, number), "plan_high": pa.Column(object, number), "result": pa.Column(object, number)},
            checks=pa.Check(lambda d: d.plan_low < d.plan_high), unique=["year", "measure"]),
        "splits": pa.DataFrameSchema({
            "segment": pa.Column(str, pa.Check.isin([*pf.SEGMENTS, pf.COMPANY])),
            "part": pa.Column(str, pa.Check.isin([*pf.PARTS, "rounding and other"])),
            "sales": pa.Column(object, number), "prior_sales": pa.Column(object, number)}, unique=["period", "segment", "part"])}
    odd = []
    for name, plan in plans.items():
        try:
            plan.validate(t[name], lazy=True)
        except pa.errors.SchemaErrors as e:
            odd += [f"{name}.{r.column}: {r.check}" for r in e.failure_cases.itertuples()]
    return verdict("Schema", odd, " and ".join(f"{len(t[n]):,} {n} rows" for n in plans), f"{len(odd)} problems: {listed(odd, 5)}")


# ---- PPG ----

def change_range(sold, before):
    """The sales change in percent, and the most it could be off because both figures are rounded to $1 million."""
    change = 100 * (sold / before - 1)
    ends = [100 * ((sold + a) / (before + b) - 1) for a in (-HALF_MILLION, HALF_MILLION) for b in (-HALF_MILLION, HALF_MILLION)]
    return change, max(abs(e - change) for e in ends)


def parts_add_up(splits):
    odd, worst = [], []
    for (period, who), g in splits.groupby(["period", "segment"], sort=False):
        parts = g[g.listed == "listed"]
        change, extra = change_range(g.sales.iloc[0], g.prior_sales.iloc[0])
        gap, limit = abs(change - sum(parts.percent)), pf.HALF * len(parts) + extra
        worst.append((gap, f"{period} {who}"))
        if gap > limit:
            odd.append(f"{period} {who}: {gap:.2f} points, limit {limit:.2f}")
    return verdict("PPG's parts add up to its sales change", odd,
                   f"all {len(worst)}; the widest gap is {max(worst)[0]:.2f} points ({max(worst)[1]})", f"{len(odd)}: {listed(odd)}")


def segments_agree_with_company(splits):
    """Segment dollars and PPG's own whole-company percentages: their rounding ranges must overlap."""
    year = splits[splits.segment == pf.COMPANY].period.iloc[0]
    odd, seen = [], []
    for part in pf.PARTS:
        g = splits[(splits.period == year) & (splits.part == part) & (splits.listed == "listed")]
        ours, theirs = g[g.segment != pf.COMPANY], g[g.segment == pf.COMPANY]
        if len(theirs) != 1:
            odd.append(f"{part}: not listed for the company")
            continue
        low, high = sum(ours.dollars_low), sum(ours.dollars_high)
        a, b = theirs.dollars_low.iloc[0], theirs.dollars_high.iloc[0]
        money = lambda v: f"{'\u2212' if v < 0 else ''}${abs(v):,.0f}M"
        text = f"{part} {money(low)} to {money(high)} against {money(a)} to {money(b)}"
        seen.append(text)
        if high < a or low > b:
            odd.append(text)
    return verdict("Segment dollars agree with PPG's company percentages", odd, "; ".join(seen), "; ".join(odd))


def ppg_sales(f):
    return f[(f.company == "ppg") & (f.kind == "sales")]


def segments_sum(f):
    odd, n = [], 0
    for (file, period), g in ppg_sales(f).groupby(["file", "period"]):
        total = g[g.line == pf.COMPANY].value.iloc[0]
        gap = abs(sum(g[g.line != pf.COMPANY].value) - total)
        n += 1
        if len(g) != 4 or gap > HALF_MILLION * len(g):
            odd.append(f"{file} {period}: ${gap}M")
    return verdict("PPG's segments add up to its total", odd, f"all {n} periods", f"{len(odd)}: {listed(odd)}")


def quarters_sum(f):
    odd, gaps = [], []
    sold = ppg_sales(f)
    yearly = sold[sold.period.str.len() == 4]
    for r in yearly.itertuples():
        quarters = sold[(sold.period.str[:4] == r.period) & (sold.period.str.len() == 6) & (sold.line == r.line)
                        & sold.file.str.contains("2025.htm")]
        gap = abs(sum(quarters.value) - r.value)
        gaps.append(gap)
        if len(quarters) != 4 or gap > HALF_MILLION * (len(quarters) + 1):
            odd.append(f"{r.period} {r.line}: {len(quarters)} quarters, ${gap}M apart")
    return verdict("Four quarters add up to the year", odd, f"all {len(gaps)}, within ${max(gaps, default=0)}M",
                   f"{len(odd)}: {listed(odd)}")


def tagged_sales(rows):
    """{(segment, year): dollars} from the 10-K's tagged data, using only facts for a whole segment or the company."""
    contexts, now, out = {}, None, defaultdict(set)
    for r in rows:
        tag, about = r["tag"].split("}")[1], json.loads(r["attributes"])
        if tag == "context":
            now = contexts[about["id"]] = {"members": [], "start": "", "end": ""}
        elif tag == "explicitMember" and now is not None:
            now["members"].append((about["dimension"], r["text"].strip()))
        elif tag in ("startDate", "endDate") and now is not None:
            now[tag[:-4]] = r["text"].strip()
        elif tag == FACTS["sales"][0]:
            c = contexts[about["contextRef"]]
            year = c["end"][:4]
            if (c["start"], c["end"]) != (f"{year}-01-01", f"{year}-12-31"):
                continue
            who = {(): pf.COMPANY} | {((AXIS, m),): s for s, m in MEMBER.items()}
            if tuple(c["members"]) in who:
                out[who[tuple(c["members"])], year].add(Decimal(r["text"]))
    return out


def tagged_match(f, rows):
    tagged = tagged_sales(rows)
    yearly = ppg_sales(f)
    yearly = yearly[yearly.file.str.contains("10k")]
    odd = [f"{r.line} {r.period}" for r in yearly.itertuples() if tagged.get((r.line, r.period)) != {r.value * 1_000_000}]
    return verdict("PPG's sales match its tagged data", odd or not len(yearly), f"all {len(yearly)} figures", f"{len(odd)}: {listed(odd)}")


def restated(f):
    sold = ppg_sales(f)
    odd, n = [], 0
    for r in sold[sold.file.str.contains("2026.htm") & sold.period.str.startswith("2025Q")].itertuples():
        first = sold[(sold.period == r.period) & (sold.line == r.line) & sold.file.str.contains("2025.htm")].value.tolist()
        n += 1
        if first != [r.value]:
            odd.append(f"{r.period} {r.line}: {listed([str(v) for v in first])} then {r.value}")
    return verdict("2025 quarters are the same in the 2026 releases", odd or n != 12, f"all {n} figures", f"{len(odd)} of {n}: {listed(odd)}")


def direction_words(f):
    """The 10-K's bullets say higher, lower, favorable or unfavorable; the sign must agree."""
    up, down = ("Higher", "Favorable", "Acquisitions"), ("Lower", "Unfavorable", "Divestitures")
    some = f[f.kind.str.startswith("part: ") & f.file.str.contains("10k")]
    odd = [f"{r.line}: {r.label} {r.as_printed}" for r in some.itertuples()
           if not (r.label.startswith(up) and r.value > 0 or r.label.startswith(down) and r.value < 0)]
    return verdict("The 10-K's words match its signs", odd, f"all {len(some)} bullets", listed(odd))


# ---- Sherwin-Williams ----

def adjustments_add_up(f):
    """Reported profit plus every adjustment is adjusted profit. A dash adds nothing, so it earns no tolerance."""
    odd, n, off = [], 0, 0
    some = f[(f.company == "shw") & f.kind.isin(["profit", "profit plan low", "profit plan high"])]
    for (file, period, kind), g in some.groupby(["file", "period", "kind"]):
        lines = [v for v in g[g.line == "adjustment"].value if v]
        ends = [g[g.line == e].value.tolist() for e in ("reported", "adjusted")]
        n += 1
        if [len(e) for e in ends] != [1, 1]:
            odd.append(f"{file} {period}: {len(ends[0])} reported and {len(ends[1])} adjusted figures")
            continue
        gap = abs(ends[0][0] + sum(lines) - ends[1][0])
        off += gap > 0
        if gap > HALF_CENT * len(lines):
            odd.append(f"{file} {period} {kind}: ${gap} apart, limit ${HALF_CENT * len(lines)}")
    return verdict("Sherwin-Williams' adjustments add up", odd, f"all {n}, " + (f"{off} of them within rounding" if off else "to the cent"),
                   f"{len(odd)} of {n}: {listed(odd)}")


def next_release(f, listed_filings):
    odd, n = [], 0
    for measure in ("reported", "adjusted"):
        for year in list(pf.YEARS)[:-1]:
            values = [f[(f.file == pf.january_file(listed_filings, y)) & (f.kind == "profit") & (f.period == str(year))
                        & (f.line == measure)].value.tolist() for y in (year + 1, year + 2)]
            n += 1
            if [len(v) for v in values] != [1, 1]:
                odd.append(f"{year} {measure}: found {[len(v) for v in values]}")
                continue
            first, later = values[0][0], values[1][0]
            after_split = year == pf.SPLIT_YEAR - 1
            gap = abs(first / pf.SPLIT - later) if after_split else abs(first - later)
            if gap > (CENT if after_split else 0):
                odd.append(f"{year} {measure}: {first} then {later}")
    return verdict("Each result matches the next year's release", odd, f"all {n}; 2025 has no next release yet",
                   f"{len(odd)} of {n}: {listed(odd)}")


def company_facts(f, rows, split_filed):
    """Every full-year figure Sherwin-Williams tagged in a 10-K, against ours, rounded the way ours is printed."""
    odd, n, missing = [], 0, []
    facts = defaultdict(list)
    for r in rows:
        fact = json.loads(r["fact"])
        year = fact["end"][:4]
        if fact.get("form") == "10-K" and (fact.get("start"), fact["end"]) == (f"{year}-01-01", f"{year}-12-31"):
            facts[r["tag"], year].append(fact)
    for year in pf.YEARS:
        for kind, tags in FACTS.items():
            mine = f[(f.company == "shw") & (f.kind == kind) & (f.period == str(year))
                     & (f.line == ("reported" if kind == "profit" else "net sales, $ millions"))]
            ours = mine[mine.file == min(mine.file)].iloc[0]
            theirs = [x for t in tags for x in facts[t, str(year)]]
            if not theirs:
                missing.append(f"{year} {kind}")
            for x in theirs:
                value = Decimal(str(x["val"])) / (1_000_000 if kind == "sales" else 1)
                used, step = ours.value, Decimal(1).scaleb(ours.value.as_tuple().exponent)
                if kind == "profit" and year < pf.SPLIT_YEAR and x["filed"] > split_filed:
                    used = (used / pf.SPLIT).quantize(CENT, ROUND_HALF_UP)
                n += 1
                if value.quantize(step, ROUND_HALF_UP) != used:
                    odd.append(f"{year} {kind}: ours {used}, tagged {value} (filed {x['filed']})")
    odd += [f"{m}: not tagged" for m in missing]
    return verdict("Sales and reported profit match the company facts file", odd, f"all {n} tagged figures, 2019 to 2025",
                   f"{len(odd)}: {listed(odd)}")


def text_matches_table(f):
    odd, n, silent = [], 0, []
    plans = f[(f.company == "shw") & f.kind.isin(["profit plan low", "profit plan high"]) & f.line.isin(["reported", "adjusted"])]
    for r in plans.itertuples():
        said = f[(f.file == r.file) & (f.kind == f"{r.kind}, in words") & (f.line == r.line)].value.tolist()
        n += len(said)
        if not said and r.kind == "profit plan low":
            silent.append(f"{r.period} {r.line}")
        if set(said) - {r.value}:
            odd.append(f"{r.period} {r.line} {r.kind[12:]}: table {r.value}, text {listed([str(s) for s in said])}")
    return verdict("January ranges in the text match the table", odd,
                   f"all {n} mentions; the text gives no range for {listed(silent) or 'none'}", listed(odd))


# ---- everything ----

def run(preserved, t):
    f, by_kind = t["figures"], {x["kind"]: table for table, _, x in preserved}
    filings = [x for _, _, x in preserved]
    split_filed = next(x["filed"] for x in filings if x["kind"] == "split")
    return [Check("Raw files match their SHA-256", "PASS", f"all {len(preserved)}, and the untouched tables equal them"),
            every_character(preserved), in_place(f, preserved), schema(t), parts_add_up(t["splits"]),
            segments_agree_with_company(t["splits"]), segments_sum(f), quarters_sum(f), tagged_match(f, read(by_kind["tagged"])),
            restated(f), direction_words(f), adjustments_add_up(f), next_release(f, filings),
            company_facts(f, read(by_kind["facts"]), split_filed), text_matches_table(f)]


def load_status(results):
    failed = {c.name for c in results if c.status == "FAIL"}
    return "stopped" if failed & INTEGRITY else "provisional" if failed else "passed"


def main():
    try:
        preserved = preserve()
        t = pf.clean(preserved)
    except (ParseError, FileNotFoundError) as e:
        sys.exit(f"FAILED: {e}")
    results = run(preserved, t)
    status = load_status(results)
    for c in results:
        print(f"{c.status:9}  {c.name}: {c.detail}")
    OUT.mkdir(parents=True, exist_ok=True)
    source = f"{len(preserved)} filings, newest {max(x['filed'] for _, _, x in preserved if 'filed' in x)}"
    (OUT / "checks.json").write_text(json.dumps({"source": source, "load": status, "checks": [asdict(c) for c in results]},
                                                indent=2) + "\n")
    print(f"\nLoad: {status}")
    if status == "stopped":
        sys.exit("clean tables not written")
    pf.write(t)
    print(f"\nChanges logged in {fpa_log.OUT}/:")
    for r in fpa_log.write(t, source, status).itertuples():
        print(f"  {r.rows_affected:>5,} figures  {r.rule}")


if __name__ == "__main__":
    main()
