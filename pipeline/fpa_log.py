"""The log of everything we do to the FP&A case study's figures after preserving them, on every load.

data/changes/sec_fpa/ holds change_log.csv.gz, rules.csv, column_guide.csv and history.jsonl, laid out like the bid
data's in texas_log.py. Every entry has the text as printed beside the value we use.
"""
from pathlib import Path

import pandas as pd

from pipeline.parse_fpa import SPLIT_YEAR
from pipeline.texas_log import code_version, write_history

OUT = Path("data/changes/sec_fpa")
PLAN = "Aaron, Dec 28, 2026 (task 7 plan)"
RULES = {
    "Range divided by three for the stock split": (
        "new column", "The January 2021 range is divided by three before it's scored.",
        "The shares split three for one that spring, so the result counts three times as many shares as the plan did.", PLAN),
    "Dash read as zero": (
        "new column", "A printed dash becomes 0.", "The company lists the line and says it's nothing.", PLAN),
    "Part not listed": (
        "kept and flagged", "A part PPG doesn't list stays blank and is marked not listed, never zero.",
        "PPG doesn't say how big it was.", PLAN),
    "Percentage turned into dollars": (
        "new column", "The printed percentage times last year's sales, with the half point it may be off on either side.",
        "PPG gives parts only as whole percentages.", PLAN),
    "Leftover kept apart": (
        "new column", "What the parts don't explain is its own line, rounding and other.",
        "Spreading it over the other parts would make them look more exact than they are.", PLAN),
    "Thousands turned into millions": (
        "new column", "Sales printed in thousands of dollars are divided by 1,000.",
        "The January 2019 release prints thousands; every later one prints millions.", PLAN),
    "Sales plan kept in words": (
        "kept and flagged", "The company's phrase is quoted and never turned into numbers.",
        "Phrases like mid-to-high single digits have no exact range.", PLAN)}
COLUMNS = ["rule", "action", "file", "block", "table", "row", "period", "line", "as_printed", "used"]


def change_log(t):
    f, card, splits = t["figures"], t["scorecard"], t["splits"]
    parts = []

    def add(rule, some, used):
        parts.append(some.assign(rule=rule, used=[str(u) for u in used]))

    for end in ("low", "high"):
        plan = card[card.year == SPLIT_YEAR]
        for r in plan.itertuples():
            some = f[(f.file == r.plan_file) & (f.kind == f"profit plan {end}") & (f.line == r.measure)]
            add("Range divided by three for the stock split", some, [getattr(r, f"plan_{end}")])
    dash = f[f.as_printed.str.contains("[—–]") & (f.kind != "sales plan")]
    add("Dash read as zero", dash, dash.value)
    named = splits.rename(columns={"segment": "line"})
    missing = named[named.listed == "not listed"]
    add("Part not listed", missing.assign(line=missing.line + ": " + missing.part), ["blank"] * len(missing))
    some = named[named.listed == "listed"]
    add("Percentage turned into dollars", some.assign(line=some.line + ": " + some.part),
        [f"${r.dollars}M ({r.dollars_low} to {r.dollars_high})" for r in some.itertuples()])
    rest = named[named.part == "rounding and other"]
    add("Leftover kept apart", rest, [f"${d}M" for d in rest.dollars])
    thousands = f[(f.company == "shw") & (f.kind == "sales") & (f.as_printed.str.count(",") == 2)]
    add("Thousands turned into millions", thousands, thousands.value)
    words = f[f.kind == "sales plan"]
    add("Sales plan kept in words", words, ["quoted"] * len(words))
    log = pd.concat(parts, ignore_index=True)
    log["action"] = [RULES[r][0] for r in log.rule]
    log["rows"] = 1
    return log.reindex(columns=[*COLUMNS, "rows"])


def rules_table(log):
    entries = log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


PRINTED = {"as_printed", "plan_low_printed", "plan_high_printed", "result_printed", "label"}     # the company's own text
CALCULATED = {
    "company": "whose filing it is", "kind": "what the figure is", "period": "the year or quarter it covers",
    "line": "which line of the table, or which segment", "value": "as_printed as a number", "file": "the filing",
    "block": "its place in the untouched table", "table": "the table it's in; blank for a paragraph",
    "row": "the row of that table", "year": "the year planned for", "measure": "profit per share, reported or adjusted",
    "plan_file": "the January release with the plan", "result_file": "the next January's release, with the result",
    "split_divisor": "3 for the 2021 plan, otherwise 1", "plan_low": "plan_low_printed / split_divisor",
    "plan_high": "plan_high_printed / split_divisor", "result": "result_printed as a number",
    "verdict": "inside if the result is at or between the two ends", "plan_middle": "halfway between the two ends",
    "miss": "result - plan_middle", "miss_percent": "100 * miss / plan_middle", "segment": "PPG's segment, or PPG total",
    "sales": "net sales for the period, $ millions", "prior_sales": "the same period a year earlier, from the same filing",
    "part": "volume, price, currency, deals, or what's left over", "listed": "whether the filing lists this part",
    "percent": "as_printed as a number; for the leftover, the sales change minus the listed parts",
    "dollars": "percent of prior_sales, $ millions", "dollars_low": "half a point lower",
    "dollars_high": "half a point higher"}


def column_guide(t):
    """Label every column. A new column without a label stops the load (KeyError)."""
    return pd.DataFrame([(name, c, "The filing, unchanged" if c in PRINTED else "Calculated by us",
                          "" if c in PRINTED else CALCULATED[c]) for name, table in t.items() for c in table],
                        columns=["table", "column", "origin", "how"])


def write(t, source, status, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(t)
    rules = rules_table(log)
    log[COLUMNS].to_csv(out / "change_log.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    rules.to_csv(out / "rules.csv", index=False)
    column_guide(t).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)
    return rules
