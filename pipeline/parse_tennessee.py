"""Read one Tennessee DOT letting from the untouched tables of its three PDFs.

  Summary of Bids       a cover page per contract, then every bidder's price on every item
  Apparent Bid Results  every bidder's total, by call
  Contract Awards       the winner, the winning total and the state's estimate, by call

Nothing is guessed. A line the reader doesn't recognize goes to `unread`, and check_tennessee.py then holds the letting.
Amounts stay as printed text here; number() turns them into decimals. Layouts confirmed on the 2021 to 2026 lettings.

On a "cost plus time" contract TDOT ranks the bids on cost (A) plus a dollar value for the days bid (B). Both parts are kept beside the total.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

MONEY = r"(\$[\d,]+\.\d{2})"
STATUS = re.compile(r"WITHDRAWN|REJECTED|NO BIDS|POSTPONED")
HEADINGS = re.compile(r"PAGE \d+|UNIT PRICE EXTENSION|STATE OF TENNESSEE|DEPARTMENT OF TRANSPORTATION|SUMMARY OF BIDS")
TIME_HEADING = "COST(A) TIME(B) TOTAL CONTRACT"
TIME_BID = r"(.+?) (\$[\d,]+\.\d{2}) (\$[\d,]+\.\d{2}) \((\d+ [A-Z]+)\) (\$[\d,]+\.\d{2})"     # bidder, cost, time, days, total
CALL_HEADINGS = re.compile(r"Page \d+ of \d+|Contractor Total Bid( Estimate)?|Cost\(A\) Time\(B\) Total Bid Estimate|Low Bids|Letting Total -|Total Awarded Total Estimate")
LEFT, PROJECT = 70, 240         # points from the left edge: descriptions start before LEFT, a project's second line after PROJECT


def number(text):
    return Decimal(text.replace("$", "").replace(",", ""))


@dataclass
class Letting:
    dates: dict = field(default_factory=dict)           # {document: [every letting date it prints]}
    contracts: dict = field(default_factory=dict)       # {contract: its cover page and last page}
    items: list = field(default_factory=list)
    prices: list = field(default_factory=list)          # one per item and bidder
    subtotals: list = field(default_factory=list)
    apparent: dict = field(default_factory=dict)        # {contract: its block in Apparent Bid Results}
    awards: dict = field(default_factory=dict)          # {contract: its block in Contract Awards}
    printed_totals: dict = field(default_factory=dict)  # {document: the letting totals on its last page}
    unread: list = field(default_factory=list)


def lines(words):
    """Words of one PDF as lines from the top: (page, left edge, text, top)."""
    pages = {}
    for w in words:
        pages.setdefault(int(w["page"]), []).append((float(w["top"]), float(w["x0"]), w["text"]))
    out = []
    for page, found in sorted(pages.items()):
        rows = []
        for w in sorted(found):
            if rows and abs(rows[-1][0][0] - w[0]) < 3:
                rows[-1].append(w)
            else:
                rows.append([w])
        for r in rows:
            r.sort(key=lambda w: w[1])
            out.append((page, r[0][1], " ".join(w[2] for w in r), r[0][0]))
    return out


def day(text):
    """'DECEMBER 05, 2025' -> '2025-12-05', or the text itself if it isn't a date."""
    try:
        return datetime.strptime(text.title(), "%B %d, %Y").date().isoformat()
    except ValueError:
        return text


def read_cover(out, contract, page, text):
    """The lines between a cover page's heading and its totals: project numbers, description, length, completion."""
    if "$" in text:
        out.unread.append(("summary_of_bids", page, text))
    elif m := re.fullmatch(r"PROJECT LENGTH - (.+)", text):
        contract["length"] = m[1]
    elif m := re.fullmatch(r"COMPLETION TIME - (.+)", text):
        contract["completion"] = m[1]
    elif m := re.fullmatch(r"DBE GOAL (\S+%)", text):
        contract["dbe_goal"] = m[1]
    elif contract["completion"]:
        contract["completion"] += " " + text
    elif contract["length"]:
        out.unread.append(("summary_of_bids", page, text))
    elif " " not in text and not contract["description"]:
        contract["project"] += text                     # project numbers never hold a space, and wrap without one
    else:
        contract["description"] = f"{contract['description']} {text}".strip()


def read_summary(rows, out):
    """A contract's cover page, its items by category, the category subtotals, then the contract total again."""
    contract = category = item = table = None
    heading, block, sub, i = [], 0, 0, 0        # subtotals print in the categories' order, so both are numbered to match them up

    def unread(page, text):
        out.unread.append(("summary_of_bids", page, text))

    while i < len(rows):
        page, x, text, top = rows[i]
        i += 1
        if HEADINGS.fullmatch(text):
            continue
        if m := re.fullmatch(r"LETTING OF (.+)", text):
            for t in heading:
                unread(page, t)
            out.dates.setdefault("summary_of_bids", []).append(day(m[1]))
            contract, table, heading = None, "cover", []
        elif table == "cover" and contract is None and (
                m := re.fullmatch(r"(.*?) ?\(Contract No\. (\w+) Call (\d+)\)", " ".join([*heading, text]))):
            if m[2] in out.contracts:
                unread(page, f"second cover page for {m[2]}")
            contract = out.contracts[m[2]] = {"contract": m[2], "call": m[3], "counties": m[1], "project": "", "description": "", "length": "",
                                              "completion": "", "cover": {}, "final": {}, "cover_time": {}, "final_time": {}, "dbe_goal": "", "award_to": "", "page": page}
            category = item = None
            heading, block, sub = [], 0, 0
        elif table == "cover" and contract is None and "$" not in text and len(heading) < 6:
            heading.append(text)
        elif contract is None:
            unread(page, text)
        elif m := re.fullmatch(r"CONTRACT (\w+)", text):
            if m[1] != contract["contract"]:
                unread(page, text)
            table = "items" if table in ("cover", "cover totals", "stamp") else table
        elif text == TIME_HEADING and table in ("cover", "final totals"):
            table = "cover totals" if table == "cover" else table
        elif text == "TOTAL CONTRACT":
            table = "cover totals" if table == "cover" else "final totals"
        elif m := re.fullmatch(r"SUB-TOTAL (.+)", text):
            table, category, item, sub = "subtotals", m[1], None, sub + 1
        elif table == "cover":
            read_cover(out, contract, page, text)
        elif table in ("cover totals", "final totals") and (m := re.fullmatch(TIME_BID, text)):
            which = "cover" if table == "cover totals" else "final"
            if m[1] in contract[which]:
                unread(page, text)
            contract[which][m[1]], contract[f"{which}_time"][m[1]] = m[5], (m[2], m[3], m[4])
        elif table == "cover totals" and text == "AWARD TO:":
            table = "stamp"                             # some 2026 cover pages carry a signature block
        elif table == "stamp":
            if text in contract["cover"] and not contract["award_to"]:
                contract["award_to"] = text
            elif text not in ("DATE:", "COMMISSIONER"):
                unread(page, text)
        elif table in ("cover totals", "final totals", "subtotals"):
            subtotal = {"contract": contract["contract"], "category_no": sub, "category": category, "page": page}
            if m := re.fullmatch(rf"(.+?) {MONEY}", text):
                if table == "subtotals":
                    out.subtotals.append(subtotal | {"bidder": m[1], "subtotal_printed": m[2]})
                elif m[1] in (where := contract["cover" if table == "cover totals" else "final"]):
                    unread(page, text)
                else:
                    where[m[1]] = m[2]
            elif table == "subtotals" and (m := re.fullmatch(r"(.+) CATEGORY", text)):
                table, category, block = "items", m[1], block + 1
            elif table == "subtotals" and text in contract["cover"]:
                out.subtotals.append(subtotal | {"bidder": text, "subtotal_printed": ""})
            else:
                unread(page, text)
        elif m := re.fullmatch(r"(.+) CATEGORY", text):
            category, item, block = m[1], None, block + 1
        elif x < 40 and (m := re.match(r"(\d{3}[A-Z]*-\S+) (.+)", text)):
            if item and item["quantity_printed"] is None:
                unread(item["page"], f"{item['item']} has no quantity")
            line = 1 + sum(1 for k in reversed(out.items) if k["contract"] == contract["contract"])
            item = {"contract": contract["contract"], "line": line, "category_no": block, "category": category, "item": m[1],
                    "description": m[2], "quantity_printed": None, "quantity_split": False, "unit": None, "page": page}
            out.items.append(item)
        elif item and item["quantity_printed"] is None and (m := re.fullmatch(r"([\d,]+\.\d{3}) (\S+)", text)):
            item["quantity_printed"], item["unit"] = m[1], m[2]
        elif item and item["quantity_printed"] is None and (m := re.fullmatch(r"([\d,]+\.) (\S+)", text)) and i < len(rows) \
                and rows[i][0] == page and re.fullmatch(r"\d{3}", rows[i][2]) and 0 < rows[i][3] - top < 12:
            item["quantity_printed"], item["unit"], item["quantity_split"] = m[1] + rows[i][2], m[2], True      # printed on two lines
            i += 1
        elif item and item["quantity_printed"] is not None and (m := re.fullmatch(rf"(.+?) (\$[\d,]+\.\d{{4}}) {MONEY}", text)):
            out.prices.append({"contract": contract["contract"], "line": item["line"], "bidder": m[1], "price_printed": m[2],
                               "amount_printed": m[3], "page": page})
        elif item and item["quantity_printed"] is not None and text in contract["cover"]:
            out.prices.append({"contract": contract["contract"], "line": item["line"], "bidder": text, "price_printed": "",
                               "amount_printed": "", "page": page})
        elif item and item["quantity_printed"] is None and x >= 40 and "$" not in text:
            item["description"] += " " + text
        else:
            unread(page, text)


def read_calls(rows, document, out):
    """Apparent Bid Results and Contract Awards share a layout: one block per call, then the letting's totals."""
    calls, call, awards = {}, None, document == "contract_awards"

    def unread(page, text):
        out.unread.append((document, page, text))

    skip = False
    for (page, x, text, top), below in zip(rows, [*rows[1:], (0, 0, "", 0)]):
        if skip:
            skip = False
            continue
        if CALL_HEADINGS.fullmatch(text):
            continue
        near = below[0] == page and below[3] - top < 14
        if near and below[3] - top < 6 and "$" not in text and re.fullmatch(MONEY, below[2]):
            text, skip = f"{text} {below[2]}", True                 # a bidder's name and total set slightly apart
        if m := re.fullmatch(r"(?:Apparent Low Bids|Contract Awards) for Letting Of (.+)", text, re.I):
            out.dates.setdefault(document, []).append(day(m[1]))
        elif m := re.fullmatch(r"Call (\d+) Contract (\w+) Project (.*?) ?County ?(.*)", text):
            contract, project = m[2], m[3]
            if near and re.fullmatch(r"CN\d{5}", contract) and (rest := re.fullmatch(r"(\d)(?: (\S+))?", below[2])) and 150 < below[1] < 200:
                contract, project, skip = contract + rest[1], project + (rest[2] or ""), True       # the number's last digit wraps
            if contract in calls:
                unread(page, text)
            call = calls[contract] = {"call": m[1], "project": project, "county": m[4], "description": "", "status": "", "bids": {},
                                      "time": {}, "estimate_printed": "", "page": page}
        elif m := re.fullmatch(rf"(?:Letting Totals - )?{MONEY}(?: {MONEY})?", text):
            if document in out.printed_totals or bool(m[2]) != awards:
                unread(page, text)
            out.printed_totals[document] = [v for v in m.groups() if v]
        elif call is None:
            unread(page, text)
        elif awards and not call["bids"] and (m := re.fullmatch(rf"{TIME_BID} {MONEY}", text)):
            call["bids"][m[1]], call["time"][m[1]], call["estimate_printed"] = m[5], (m[2], m[3], m[4]), m[6]
        elif m := re.fullmatch(rf"(.+?) {MONEY}" + (rf" {MONEY}" if awards else ""), text):
            if m[1] in call["bids"] or call["estimate_printed"]:
                unread(page, text)
            call["bids"][m[1]] = m[2]
            if awards:
                call["estimate_printed"] = m[3]
        elif "$" in text or call["bids"]:
            unread(page, text)
        elif x < LEFT:
            call["description"] = f"{call['description']} {text}".strip()
        elif STATUS.search(text) and not call["status"]:
            call["status"] = text
        elif x > PROJECT and " " not in text and not call["description"]:
            call["project"] += text
        else:
            unread(page, text)
    return calls


def read(tables):
    """tables: {document: rows of its untouched table}, for summary_of_bids, apparent_bid_results and contract_awards."""
    out = Letting()
    read_summary(lines(tables["summary_of_bids"]), out)
    out.apparent = read_calls(lines(tables["apparent_bid_results"]), "apparent_bid_results", out)
    out.awards = read_calls(lines(tables["contract_awards"]), "contract_awards", out)
    return out
