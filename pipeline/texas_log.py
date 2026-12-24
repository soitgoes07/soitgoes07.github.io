"""The log of everything we do to TxDOT's data after preserving it. pipeline.checks writes it on every load.

data/changes/texas/
  change_log.csv.gz  one entry per change: the rule, the bid opening, TxDOT's row ID, the raw file and line,
                     what TxDOT sent and what we use. A value repeated through a bid opening is one entry
                     with a row count; the row and line are the first ones.
  rules.csv          each rule in words, why it exists, who approved it, and how many rows it touched
  column_guide.csv   every column of every table: TxDOT's own, copied from TxDOT, or calculated by us
  history.jsonl      one line per load whose rules, counts, code or status changed
"""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from pipeline.parse_texas import ROUNDS_FROM, SOURCE_COLUMNS, SYSTEM_COLUMNS

OUT = Path("data/changes/texas")
PLAN = "Aaron, Dec 23, 2026 (task 3 plan"

# rule: (action, what we do, why, approved by)
RULES = {
    "Duplicate bidder row set aside": (
        "row moved", "An exact copy of a bidder's row goes to removed_rows; the first copy stays.",
        "The feed repeats some rows, which would double those bidders' items.", f"{PLAN}, decision 3)"),
    "Doubled estimate line set aside": (
        "row moved", "An identical copy of an estimate line goes to removed_rows, but only if that leaves exactly "
        "the bidders' quantity.", "The feed repeats some estimate lines.", f"{PLAN}, decision 3)"),
    "Bid opening held in quarantine": (
        "row moved", "Every row of the bid opening goes to quarantine, and its bids to quarantined_bids.",
        "A bidder's lines miss the published total by more than $1.00.", f"{PLAN}, decision 7)"),
    "Bridge number repaired": (
        "new column", "bridge_number drops a trailing '.0' and restores leading zeros; 'inf' becomes blank.",
        "The feed stores these IDs as decimal numbers.", f"{PLAN})"),
    "Start location text standardized": (
        "new column", "limits_from uses capitals and single spaces; '.', '0' and '-' become blank.",
        "The same place is typed several ways.", f"{PLAN})"),
    "End location text standardized": (
        "new column", "limits_to uses capitals and single spaces; '.', '0' and '-' become blank.",
        "The same place is typed several ways.", f"{PLAN})"),
    "Vendor alias applied": (
        "new column", "vendor and bids.bidder use the company's latest name. TxDOT's name stays in vendor_name.",
        "Six companies changed their name or its spelling. That's judged from names and dates, not a registry.",
        "Aaron, Dec 23, 2026; only pairs he approves are used"),
    "Line amount rounded to the cent": (
        "new column", "For bids let from January 1, 2025, extension_rounded rounds each bidder line's quantity x price "
        "half up to the cent; bid totals are checked against the sum of these. The exact amount stays in extension.",
        "It reproduces TxDOT's totals: both golden files, and nearly every bid from January 2025 on.",
        "Aaron, Dec 23, 2026, after checking both golden files"),
    "Line amount cut off at the cent, before 2025": (
        "new column", "For bids let before January 1, 2025, extension_rounded drops the fraction of a cent instead "
        "of rounding it. The exact amount stays in extension.",
        "The two methods give different totals for 40 of those 332 bids. All 40 match TxDOT's to the cent this way, "
        "and none do with rounding. Inferred from the totals; TxDOT doesn't document it.", "Aaron, Dec 23, 2026"),
    "Time cost left out of the sum of lines": (
        "left out of a sum", "$/D lines aren't counted in line_sum. They're kept in ab_amount and "
        "bid_total_with_time.", "TxDOT's bid total excludes the A+B amount.", f"{PLAN}, decision 2)"),
    "Unchosen alternate left out of the estimate's sum": (
        "left out of a sum", "Estimate lines for an alternate no bidder chose aren't counted in a project's line_sum.",
        "TxDOT's estimate lists every alternate, but only one is built.", f"{PLAN})"),
    "Two companies counted as one bid": (
        "rows combined", "Companies with the same rank and the same price on every item become one row in bids; "
        "their rows in bid_items stay separate.",
        "They're probably joint ventures. That's an inference: the feed has no such field.", f"{PLAN}, decision 8)"),
    "Districts joined": (
        "rows combined", "lettings shows every district when a bid opening's rows name more than one.",
        "One row per bid opening can't hold two values otherwise.", "Aaron, Dec 23, 2026; display only"),
}
COLUMNS = ["rule", "action", "letting_id", "rows", "row_id", "raw_file", "raw_line", "txdot_column", "as_received",
           "our_column", "used", "now_in"]
REWRITTEN = [("Bridge number repaired", "nbi_number", "bridge_number"),
             ("Start location text standardized", "project_limits_from", "limits_from"),
             ("End location text standardized", "project_limits_to", "limits_to"),
             ("Vendor alias applied", "vendor_name", "vendor")]


def entry(rule, rows, **more):
    """Log lines for these rows, one each."""
    out = rows[["letting_id", ":id", "raw_file", "raw_line"]].rename(columns={":id": "row_id"})
    return out.assign(rule=rule, rows=1, **more)


def change_log(t):
    removed, held, bids, lettings = t["removed_rows"], t["quarantine"], t["bids"], t["lettings"]
    copies = removed.removed_because == "exact duplicate bidder row"
    parts = [entry("Duplicate bidder row set aside", removed[copies], now_in="removed_rows"),
             entry("Doubled estimate line set aside", removed[~copies], now_in="removed_rows"),
             entry("Bid opening held in quarantine", held, now_in="quarantine")]

    pairs = [c for _, a, b in REWRITTEN for c in (a, b)]
    everything = pd.concat([t[n][["letting_id", ":id", "raw_file", "raw_line", *pairs]].assign(now_in=n) for n in (
        "bid_items", "estimate_items", "force_account", "removed_rows", "quarantine")])
    for rule, theirs, ours in REWRITTEN:
        changed = everything[everything[theirs] != everything[ours]].sort_values(["raw_file", "raw_line"])
        groups = changed.groupby(["letting_id", theirs, ours], sort=False)
        first = changed.drop_duplicates(["letting_id", theirs, ours])
        part = entry(rule, first, txdot_column=theirs, as_received=first[theirs], our_column=ours, used=first[ours])
        parts.append(part.assign(rows=groups.size().to_numpy(),
                                 now_in=groups.now_in.agg(lambda n: ", ".join(sorted(set(n)))).to_numpy()))

    def amount(rows):
        return rows.bid_item_quantity + " x " + rows.bid_item_unit_price_amount

    items, estimates = (pd.concat([t[n], held[held.row_kind == kind]]) for n, kind in (
        ("bid_items", "bidder"), ("estimate_items", "estimate")))
    cents = items[(items.extension != items.extension_rounded) & ~items.flag_time_line]
    early = cents.let_date < ROUNDS_FROM
    for rule, rows in (("Line amount rounded to the cent", cents[~early]),
                       ("Line amount cut off at the cent, before 2025", cents[early])):
        parts.append(entry(rule, rows,
                           as_received=amount(rows) + " = " + rows.extension.map(lambda e: f"{e.normalize():f}"),
                           our_column="extension_rounded", used=rows.extension_rounded.map(str)))
    for table, rows in (("bids", items), ("estimate_projects", estimates)):
        time = rows[rows.flag_time_line]
        parts.append(entry("Time cost left out of the sum of lines", time, as_received=amount(time),
                           our_column=f"{table}.line_sum", used="not counted"))
    unused = estimates[estimates.flag_unselected_alternate & ~estimates.flag_time_line]
    parts.append(entry("Unchosen alternate left out of the estimate's sum", unused, as_received=amount(unused),
                       our_column="estimate_projects.line_sum", used="not counted"))

    joint = pd.concat([bids, t["quarantined_bids"]])
    joint = joint[joint.flag_joint]
    parts.append(pd.DataFrame(dict(
        rule="Two companies counted as one bid", letting_id=joint.letting_id, rows=joint.partners,
        txdot_column="vendor_name", as_received=joint.bidder, our_column="bids.bidder", used="one bid", now_in="bids")))
    several = lettings[lettings.district_division.str.contains(" / ", regex=False)]
    parts.append(pd.DataFrame(dict(
        rule="Districts joined", letting_id=several.letting_id, rows=several.raw_rows, txdot_column="district_division",
        as_received=several.district_division, our_column="lettings.district_division", used=several.district_division,
        now_in="lettings")))
    log = pd.concat([p for p in parts if len(p)] or [pd.DataFrame(columns=COLUMNS)], ignore_index=True)
    log["action"] = [RULES[r][0] for r in log.rule]
    log = log.reindex(columns=COLUMNS)
    log["raw_line"] = log.raw_line.astype("Int64")
    log["rows"] = log["rows"].astype(int)
    return log


def rules_table(log):
    rows, entries = log.groupby("rule")["rows"].sum(), log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(rows.get(rule, 0)), log_entries=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


# ---- which columns are TxDOT's and which are ours ----

COPIED = {
    "contract": "controlling_project_id_ccsj", "let_date": "the date part of project_actual_let_date",
    "work": "project_type",
    "rank": "bid_rank_sequence_number", "low_bidder": "low_bidder_flag",
    "bid_total": "bid_total_amount; TxDOT leaves the A+B time cost out of it",
    "sealed_estimate": "sealed_engineer_s_estimate", "sealed": "sealed_engineer_s_estimate_1",
    "own_total": "bid_total_amount on the estimate's rows", "item_sequence": "bid_item_sequence_number as a whole number",
    "spec_code": "specification_code as a whole number"}
CALCULATED = {
    "raw_file": "the downloaded page the row came from", "raw_line": "its line in that page",
    "letting_id": "contract + let date", "bid_id": "letting + rank",
    "row_kind": "bidder, estimate or force account, from the rank and force-account fields",
    "vendor": "vendor_name after approved aliases", "bidder": "vendor, joined with ' / ' for a joint bid", "flag_alias": "an alias was applied",
    "bridge_number": "nbi_number repaired", "bridge_number_fix": "what was repaired",
    "limits_from": "project_limits_from standardized", "limits_to": "project_limits_to standardized",
    "flag_placeholder_from": "project_limits_from is only '.', '0' or '-'",
    "flag_placeholder_to": "project_limits_to is only '.', '0' or '-'",
    "flag_curly_quotes": "the description has curly quotes", "flag_time_line": "the unit is $/D (A+B time cost)",
    "flag_fraction_of_cent": "the unit price has a fraction of a cent",
    "flag_placeholder_estimate": "the estimate price is $0.01, or $1 on a lump sum",
    "flag_exact_duplicate": "same 42 fields as an earlier row",
    "flag_unselected_alternate": "bidders: zero price and quantity; estimate: an alternate no bidder chose",
    "extension": "quantity x unit price", "extension_rounded": "extension rounded half up to the cent (cut off before 2025); bid totals are checked with it",
    "flag_price_over_100x": "over 100 times the line's median price",
    "flag_price_under_100th": "under 1/100 of the line's median price",
    "flag_nominal_bid": "$1 or less where the estimate is $10 or more",
    "match_status": "whether the estimate line matches a bidder line",
    "flag_quantity_differs": "the estimate's quantity isn't the bidders'",
    "removed_because": "why the row was set aside", "quarantined_because": "why the bid opening is held",
    "partners": "companies in the bid", "items": "lines in the bid", "line_sum": "sum of quantity x price, without $/D lines; unrounded, for comparison on bids",
    "line_sum_rounded": "the sum of extension_rounded (the adopted rule)", "total_diff": "line_sum - bid_total",
    "total_diff_rounded": "line_sum_rounded - bid_total", "ab_amount": "sum of the $/D lines",
    "bid_total_with_time": "bid_total + ab_amount; equals the dashboard's bid total",
    "flag_joint": "companies counted as one bid", "flag_shared_rank_not_joint": "same rank, different prices",
    "flag_out_of_order_total_only": "a lower bid_total is ranked worse",
    "flag_out_of_order": "a lower bid_total_with_time is ranked worse",
    "flag_misses_total": "line_sum misses bid_total by over 1 cent",
    "flag_misses_total_rounded": "line_sum_rounded misses bid_total by over 1 cent",
    "bids_in_letting": "bids in the bid opening", "federal": "any row has a federal project number",
    "raw_rows": "TxDOT rows in the bid opening", "bids": "bids, joint bids counted once", "vendors": "companies",
    "weekday": "day of the let date", "flag_weekend": "let on a weekend", "flag_no_bidders": "no bids",
    "flag_zero_estimate": "the sealed estimate is $0", "flag_alternates_split": "bidders chose different alternates",
    "flag_price_plus_time": "has a $/D line", "flag_rebid_later": "the contract was let again later",
    "content_hash": "fingerprint of the bid opening's rows", "replaced_by_hash": "fingerprint of the version that replaced it",
    "flag_same_bidders_and_items": "another date has the same bidders and items",
    "same_prices_too": "and the same prices", "projects_sealed_estimate": "sum of the projects' sealed estimates",
    "flag_sealed_estimates_disagree": "that sum differs from the contract's by over $1",
    "flag_estimate_sum_differs": "a project's lines miss its sealed estimate by over $1",
    "flag_estimate_quantity_differs": "an item's estimate and bidder quantities differ",
    "flag_differs": "line_sum misses the sealed estimate by over $1",
    "flag_matches_own_total": "line_sum is within $1 of the estimate's own total",
    "estimate_quantity": "sum of the estimate's quantity", "bidder_quantity": "sum of one bidder's quantity",
    "differs": "the two quantities differ", "doubled": "the estimate's is exactly twice the bidders'"}


def column_guide(tables):
    """Label every column. A new column without a label stops the load (KeyError)."""
    out = []
    for name, table in tables.items():
        for c in table.columns:
            if c in SOURCE_COLUMNS + SYSTEM_COLUMNS:
                joined = name == "lettings" and c == "district_division"
                out.append((name, c, "Copied from TxDOT" if joined else "TxDOT, unchanged",
                            "district_division; several are joined with ' / '" if joined else ""))
            elif c in COPIED:
                out.append((name, c, "Copied from TxDOT", COPIED[c]))
            else:
                out.append((name, c, "Calculated by us", CALCULATED[c]))
    return pd.DataFrame(out, columns=["table", "column", "origin", "how"])


# ---- writing ----

def code_version():
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()
    return (git("rev-parse", "--short", "HEAD") or "unknown") + (
        " plus uncommitted changes" if git("status", "--porcelain", "pipeline") else "")


def write_history(path, log, source, code, status):
    now = {"source": source, "code": code, "load": status,
           "rows_affected": {k: int(v) for k, v in log.groupby("rule")["rows"].sum().items()}}
    lines = path.read_text().splitlines() if path.exists() else []
    last = json.loads(lines[-1]) if lines else {}
    if {k: last.get(k) for k in now} != now:
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(path, "a") as f:
            f.write(json.dumps({"when": when} | now) + "\n")


def write(tables, source, status, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(tables)
    rules = rules_table(log)
    log.to_csv(out / "change_log.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    rules.to_csv(out / "rules.csv", index=False)
    column_guide(tables).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)
    return rules
