"""The log of everything we do to Tennessee's files after preserving them, on every load.

data/changes/tennessee/ holds change_log.csv.gz, rules.csv, column_guide.csv and history.jsonl, laid out like the other
sources'. A change made the same way to every row of a contract is one entry with a row count.
"""
from pathlib import Path

import pandas as pd

from pipeline.check_tennessee import DOCUMENTS
from pipeline.texas_log import code_version, write_history

OUT = Path("data/changes/tennessee")
SET_DOLLAR = "DOLL"         # TDOT fixes the amount, and every bidder enters the same figure
NEW = "Aaron, Dec 27, 2026"
SAME = f"{NEW}; the same rule approved for Oregon and Washington"
RULES = {
    "Printed text turned into numbers": (
        "new column", "quantity, unit_price, amount, subtotal, total, award and estimate hold the printed number without $ signs or commas.",
        "The PDF holds text. TDOT's text stays beside each number in a column ending in _printed.", SAME),
    "Quantity printed on two lines joined": (
        "kept and flagged", "A quantity whose three decimals wrapped to the next line is read as one number. quantity_split is True.",
        "TDOT's column is too narrow for long quantities. Every price on the item still multiplies out.", NEW),
    "Unchosen alternate left blank": (
        "kept and flagged", "Where TDOT lets bidders choose between alternates, the ones a bidder didn't choose have no price, and priced is False.",
        "A blank isn't a price of zero, so it must not be counted as one.", NEW),
    "Bidder name differs between documents": (
        "kept and flagged", "The Summary of Bids name is used. The other is kept in name_in_results. They're paired only when their totals are equal and no "
        "other bidder has that total.", "TDOT shortens some names in one document.", NEW),
    "Rank worked out from the totals": (
        "new column", "rank is 1 for the lowest total, and equal totals share a rank.", "TDOT lists bidders without numbering them.", NEW),
    "Contract with no bids kept": (
        "kept and flagged", "A withdrawn contract, or one with no bids, stays in contracts with TDOT's words in status. It has no rows in bidders or bid_items.",
        "Leaving it out would hide that it was advertised.", NEW),
    "Contract left out of one document": (
        "kept and flagged", "A contract may be missing from the Summary of Bids only if Contract Awards says its bids were rejected, and from Contract Awards only if "
        "Apparent Bid Results says it was withdrawn, postponed or had no bids. Anything else holds the whole letting. left_out_of names the document.", "TDOT leaves these out and says why in another document.",
        "Aaron, Dec 26, 2026"),
    "Rejected bid kept and marked": (
        "kept and flagged", "rejected is True for every bid on a contract TDOT marks ALL BIDS REJECTED. Where TDOT leaves the contract out of the Summary of Bids, "
        "only the total is known: there are no item prices and no estimate.", "It's a real offer, so it's kept, but it couldn't win.", "Aaron, Dec 26, 2026"),
    "Bid left out of the Summary kept": (
        "kept and flagged", "A bid in Apparent Bid Results that TDOT leaves out of the Summary of Bids is kept with its total, and left_out is True. It has no item prices "
        "or rank, and isn't counted in bidders; left_out_bidders counts it. Allowed only if every bid in the Summary matches.",
        "TDOT gives no reason. Dropping it would hide a real offer, sometimes the lowest.", "Aaron, Dec 26, 2026"),
    "Project number blank in Contract Awards": (
        "kept and flagged", "On a contract with no award, a blank project number in Contract Awards isn't treated as a disagreement. The one in Apparent Bid Results is used.",
        "TDOT often leaves it blank when nothing was awarded.", "Aaron, Dec 26, 2026"),
    "Cost plus time contract": (
        "new column", "TDOT adds a dollar value for the days bid to the price, and ranks bidders on the sum. total is that sum and sets the rank. cost is the price of the "
        "items alone; use it to compare prices. On any other contract, cost equals total. percent_over_estimate is blank, because TDOT doesn't say whether its estimate includes time.",
        "The value of time isn't money TDOT pays, and Texas's time lines are left out of its totals the same way.", NEW),
    "Award not to the lowest bidder": (
        "kept and flagged", "The contract is used, and flag_not_lowest is True.", "TDOT can reject the lowest bid. The documents don't say why.", NEW),
    "Set-dollar items kept in the total": (
        "kept and flagged", "Where TDOT fixes a dollar amount and every bidder enters it (unit DOLL), the item stays in every total, and flag_set_dollar is True. Leave these items out when comparing item prices.",
        "TDOT's totals include them. They make the bids look closer together than the work the bidders priced.", NEW),
    "Letting held in quarantine": (
        "row moved", "The whole letting goes to quarantine if any check fails or TDOT's three documents disagree.",
        "CLAUDE.md: a letting loads only if it passes every cross-document check.", "Aaron (CLAUDE.md)")}
COLUMNS = ["rule", "action", "opened", "contract", "rows", "raw_file", "tdot_column", "as_received", "our_column", "used", "now_in"]


def change_log(t):
    entries = []

    def add(rule, opened, contract, rows, file, **more):
        entries.append(dict(rule=rule, action=RULES[rule][0], opened=opened, contract=contract, rows=int(rows), raw_file=file) | more)

    for name in ("bid_items", "quarantine_items"):
        for (contract, opened, file), g in t[name].groupby(["contract", "opened", "raw_file"]):
            add("Printed text turned into numbers", opened, contract, len(g), file, tdot_column="quantity, unit price, extension",
                our_column="quantity, unit_price, amount", now_in=name)
            for r in g[g.quantity_split.astype(bool)].drop_duplicates("line").itertuples():
                add("Quantity printed on two lines joined", opened, contract, (g.line == r.line).sum(), file, tdot_column=f"quantity of {r.item}",
                    as_received=f"{r.quantity_printed[:-3]} / {r.quantity_printed[-3:]}", our_column="quantity", used=str(r.quantity), now_in=name)
            if blank := int((~g.priced.astype(bool)).sum()):
                add("Unchosen alternate left blank", opened, contract, blank, file, tdot_column="unit price, extension", as_received="blank",
                    our_column="priced", used="False", now_in=name)
    for r in t["bidders"][t["bidders"].left_out.astype(bool)].itertuples():
        add("Bid left out of the Summary kept", r.opened, r.contract, 1, r.raw_file, tdot_column="total bid", as_received=f"{r.bidder}: {r.total_printed}",
            our_column="left_out", used="True", now_in="bidders")
    for (contract, opened, file), g in t["bidders"][~t["bidders"].left_out.astype(bool)].groupby(["contract", "opened", "raw_file"]):
        add("Rank worked out from the totals", opened, contract, len(g), file, tdot_column="total bid", our_column="rank", now_in="bidders")
        for r in g[g.flag_name_differs.astype(bool)].itertuples():
            add("Bidder name differs between documents", opened, contract, 1, file, tdot_column="contractor", as_received=r.name_in_results,
                our_column="bidder", used=r.bidder, now_in="bidders")
        if n := int((g.days_printed != "").sum()):
            add("Cost plus time contract", opened, contract, n, file, tdot_column="COST(A), TIME(B), TOTAL CONTRACT", our_column="cost, time_cost, total", now_in="bidders")
    c = t["contracts"]
    for r in c[c.left_out_of != ""].itertuples():
        add("Contract left out of one document", r.opened, r.contract, 1, r.raw_file, as_received=f"{r.status}; not in {r.left_out_of}",
            our_column="left_out_of", used=r.left_out_of, now_in="contracts")
    for r in c[c.flag_project_blank.astype(bool)].itertuples():
        add("Project number blank in Contract Awards", r.opened, r.contract, 1, r.raw_file, tdot_column="project", as_received="blank",
            our_column="project", used=r.project, now_in="contracts")
    b = t["bidders"]
    for r in b[b.rejected.astype(bool)].itertuples():
        add("Rejected bid kept and marked", r.opened, r.contract, 1, r.raw_file, tdot_column="total bid", as_received=f"{r.bidder}: {r.total_printed}",
            our_column="rejected", used="True", now_in="bidders")
    for r in c[(c.status != "") & (c.bidders == 0)].itertuples():
        add("Contract with no bids kept", r.opened, r.contract, 1, r.raw_file, as_received=r.status, our_column="status", used=r.status, now_in="contracts")
    for r in c[c.flag_not_lowest.astype(bool)].itertuples():
        add("Award not to the lowest bidder", r.opened, r.contract, 1, r.raw_file, tdot_column="contractor", as_received=r.awarded_to_printed,
            our_column="flag_not_lowest", used="True", now_in="contracts")
    for r in c[c.flag_set_dollar.astype(bool)].itertuples():
        i = t["bid_items"]
        add("Set-dollar items kept in the total", r.opened, r.contract, ((i.contract == r.contract) & (i.opened == r.opened) & (i.unit == SET_DOLLAR)).sum(), r.raw_file,
            tdot_column="unit", as_received=SET_DOLLAR, our_column="flag_set_dollar", used="True", now_in="contracts")
    for r in t["quarantine"].itertuples():
        add("Letting held in quarantine", r.opened, "", (t["quarantine_items"].opened == r.opened).sum(), r.files, as_received=r.quarantined_because,
            used="not used", now_in="quarantine, quarantine_items")
    return pd.DataFrame(entries, columns=COLUMNS)


def rules_table(log):
    rows, entries = log.groupby("rule")["rows"].sum(), log.rule.value_counts()
    return pd.DataFrame([dict(rule=rule, action=action, what_we_do=what, why=why, approved_by=who,
                              rows_affected=int(rows.get(rule, 0)), log_entries=int(entries.get(rule, 0)))
                         for rule, (action, what, why, who) in RULES.items()])


TDOT = {"contract", "call", "project", "counties", "description", "length", "completion", "dbe_goal", "cost_printed", "time_cost_printed", "days_printed", "status", "category", "item", "quantity_printed", "unit",
        "bidder", "price_printed", "amount_printed", "subtotal_printed", "total_printed", "name_in_results", "awarded_to_printed", "award_printed",
        "estimate_printed", "low_total_printed", "awarded_total_printed", "estimate_total_printed"}
CALCULATED = {
    "opened": "the letting date, as a date", "contracts": "contracts in the letting", "contracts_with_items": "contracts in the Summary of Bids",
    "rejected_bids": "bids in the letting that TDOT rejected", "rejected_bidders": "bids on the contract that TDOT rejected",
    "left_out_bids": "bids in the letting that TDOT left out of the Summary of Bids", "left_out_bidders": "bids on the contract left out of the Summary; not in bidders",
    "left_out": "the bid is in Apparent Bid Results but not in the Summary of Bids", "flag_left_out_lower": "a left-out bid was below the award",
    "flag_project_blank": "Contract Awards leaves out the project number", "rejected": "TDOT marks the contract ALL BIDS REJECTED", "left_out_of": "the document TDOT leaves this contract out of; blank if none",
    "bids": "bids in the letting", "items": "item lines in the contract or letting", "bidders": "bids on the contract",
    "alternate_sets": "sets of alternates the bidders chose from", "awarded_to": "the winner, under its Summary of Bids name; blank if there was no award",
    "time_bid": "TDOT ranks this contract's bids on cost plus time", "cost": "the price of the items, without the value of time; equals total on most contracts",
    "time_cost": "time_cost_printed as a number: TDOT's dollar value for the days bid", "award_cost": "the winner's cost",
    "award": "award_printed as a number", "estimate": "estimate_printed as a number; the whole contract, not each item",
    "percent_over_estimate": "the award compared with the estimate, in percent; blank on a cost plus time contract", "flag_set_dollar": "has items whose dollar amount TDOT fixed", "flag_not_lowest": "the award didn't go to the lowest bid",
    "flag_name_differs": "a bidder is named differently in Apparent Bid Results", "rank": "1 for the lowest total; equal totals share a rank; blank for a left-out bid",
    "total": "total_printed as a number", "awarded": "this bid won", "line": "the item's place in the contract, counted by us",
    "category_no": "the category's place in the contract, counted by us", "quantity_split": "the quantity was printed on two lines",
    "quantity": "quantity_printed as a number", "unit_price": "price_printed as a number; blank in an alternate the bidder didn't choose",
    "amount": "amount_printed as a number; blank in an alternate the bidder didn't choose", "priced": "the bidder priced this line",
    "subtotal": "subtotal_printed as a number", "page": "its page in the PDF", "raw_file": "the file it came from",
    "files": "the letting's files", "quarantined_because": "the checks it failed"} | {
    f"{d}_{c}": f"{d.replace('_', ' ')}: {what}" for d in DOCUMENTS for c, what in dict(
        file="the file", sha256="its SHA-256", url="the address it was saved from", saved_at="when it was saved", pages="its page count").items()}


def column_guide(t):
    """Label every column. A new column without a label stops the load (KeyError)."""
    return pd.DataFrame([(name, c, "TDOT, text as printed" if c in TDOT else "Calculated by us", "" if c in TDOT else CALCULATED[c])
                         for name, table in t.items() for c in table], columns=["table", "column", "origin", "how"])


def write(t, source, status, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    log = change_log(t)
    rules = rules_table(log)
    log.to_csv(out / "change_log.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    rules.to_csv(out / "rules.csv", index=False)
    column_guide(t).to_csv(out / "column_guide.csv", index=False)
    write_history(out / "history.jsonl", log, source, code_version(), status)
    return rules
