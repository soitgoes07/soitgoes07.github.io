"""Check one Washington bid tabulation: is every number read, and does it agree with WSDOT's own printed totals?

checks_washington.py runs these on every PDF. A contract that fails any of them is quarantined whole.
Changing a threshold here needs the owner's OK.
"""
import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal

import pypdfium2

from pipeline.check_tabulation import few
from pipeline.parse_oregon import CENT
from pipeline.parse_washington import ALL, ESTIMATE, UNRANKED, bid_total, contract_key, decimals, number, parts_of

ORDER = ["The PDF can be read", "It's the contract WSDOT's list says it is", "No unread lines",
         "The estimate and every bidder are priced on every item", "Quantity x unit price = amount, within $0.01",
         "Each bid minus the estimate = the printed difference", "Items add up to each printed total, estimate included",
         "No bidder is missing", "A second PDF reader finds the same numbers"]
UNREADABLE = {"no text": "a page holds shapes or pictures instead of text", "scrambled": "its font doesn't say which letter each shape is"}
ROUNDING_LIMIT = Decimal("0.02")        # Aaron, Dec 26, 2026: a cent or two on one total, and never more
COLUMN_HOLDS = Decimal(10_000_000)
WHOLE_DOLLAR = Decimal(1)       # some differences are printed in whole dollars, so they can be off by up to $1


def second_reader(path, tab):
    """Numbers with cents or four decimals that a different PDF library finds and we didn't, or the reverse."""
    doc = pypdfium2.PdfDocument(path)
    try:
        text = " ".join(page.get_textpage().get_text_range() for page in doc)
    finally:
        doc.close()
    theirs = Counter(t for word in re.sub(r"\s+%", "%", text).split() for t in decimals(word))
    return [f"{k} (ours only)" for k in tab.decimals - theirs] + [f"{k} (theirs only)" for k in theirs - tab.decimals]


def listed_as(titles, address):
    """(contract numbers in the list's titles, job number in the file's name)."""
    numbers = {contract_key(m[1]) for t in titles if (m := re.match(r"C?ONTRACT[ -]+(XE\d{3,4}|\d{3,6})\b", t, re.I))}
    job = re.search(r"\d\d[A-Z]\d{3}[A-Z]?", address.rsplit("/", 1)[-1].upper())
    return numbers, job[0] if job else ""


def sums(tab):
    """{(part, rank): items plus sales tax}. The part ALL holds every item."""
    out = defaultdict(Decimal)
    for printed, key in ((tab.cells, "amount_printed"), (tab.tax, None)):
        for (item, rank), value in printed.items():
            amount = number(value.get(key, "") if key else value)
            out[ALL, rank] += amount
            out[tab.items[item]["part"], rank] += amount
    return out


def rounded_once(tab, parts, rank):
    """The same total added without rounding each line first, then rounded half up to the cent. A few WSDOT totals match only this way."""
    total = Decimal(0)
    for i, item in tab.items.items():
        if parts == ALL or item["part"] in parts.split(" + "):
            cell = tab.cells[i, rank]
            total += number(item["quantity_printed"]) * number(cell["price_printed"]) if item["quantity_printed"] else number(cell["amount_printed"])
            total += number(tab.tax.get((i, rank), ""))
    return total.quantize(CENT, ROUND_HALF_UP)


def lines_exact(tab, rank):
    """Is every printed amount in this column its quantity x price, rounded half up to the cent? If not, rounding isn't the only thing going on."""
    for i, item in tab.items.items():
        cell = tab.cells.get((i, rank), {})
        if "amount_printed" not in cell or item["quantity_printed"] and "price_printed" not in cell:
            return False
        if item["quantity_printed"] and number(cell["amount_printed"]) != (
                number(item["quantity_printed"]) * number(cell["price_printed"])).quantize(CENT, ROUND_HALF_UP):
            return False
    return True


def compare_totals(tab):
    """[(parts, rank, sum of the printed lines, printed total, accepted)] for every total that isn't exactly the sum of its lines.

    Accepted means all three: every line is its own quantity x price to the cent, the total equals the lines added without
    rounding and rounded once, and it's no more than ROUNDING_LIMIT from the printed lines. Every total is compared with its own lines, so differences can't build up."""
    ours, out = sums(tab), []
    for (parts, rank), printed in tab.totals.items():
        expected, total = sum(ours[p, rank] for p in parts.split(" + ")), number(printed)
        if expected != total:
            out.append((parts, rank, expected, total, abs(expected - total) <= ROUNDING_LIMIT and lines_exact(tab, rank)
                        and rounded_once(tab, parts, rank) == total))
    return out


def skipped_numbers(tab):
    """Item numbers WSDOT left out. The contract is still used if every total adds up without them, and it's flagged."""
    return sorted(set(range(1, max(tab.items) + 1)) - set(tab.items))


def total_problems(tab, ranks):
    """Every printed total whose items don't add up to it, and every bid with no single total."""
    wrong = [f"bid {rank} {parts}: items {expected:,}, printed ${total:,}" for parts, rank, expected, total, accepted in compare_totals(tab) if not accepted]
    for rank in ranks:
        if not bid_total(tab, rank):
            several = sorted(p for p, r in tab.totals if r == rank and (p == ALL or "+" in p))
            wrong.append(f"bid {rank}: " + (f"{len(several)} contract totals, {few(several)}, and nothing says which was compared" if several
                                             else "no contract total"))
    for place, printed, parts, name in tab.combinations:    # the ranking gives the full name; the older form can cut it short
        found = [r for r, b in tab.bidders.items() if name.startswith(b["bidder"]) and number(tab.totals.get((parts_of(parts), r), "")) == number(printed)]
        if len(found) != 1:
            wrong.append(f"the ranking's {name} at {printed} isn't in the tables")
    return wrong


def same_difference(ours, printed):
    """Sizes only: where a wide difference touches the amount beside it, the report drops its minus sign.

    The column is also too narrow for $10 million or more, so 10,831,607.84 is printed as 0,831,607.84. That counts as the
    same only if every digit that is printed matches.
    """
    if abs(ours - abs(number(printed))) <= (WHOLE_DOLLAR if "." not in printed else CENT):
        return True
    return ours >= COLUMN_HOLDS and f"{ours:,.2f}".endswith(printed.lstrip("-$"))


def problems(tab, titles, address, path):
    """{check: what's wrong} for one tabulation; empty if every check passes."""
    if tab.layout in UNREADABLE:
        return {ORDER[0]: UNREADABLE[tab.layout]}
    if not (tab.cells and tab.bidders and tab.totals):
        return {ORDER[0]: f"no items, bidders or totals found; first: {tab.unread[:1]}"}
    out = {}
    numbers, job = listed_as(titles, address)
    printed = contract_key(tab.facts.get("contract_printed", ""))
    if not (printed and printed in numbers or job and job == tab.facts.get("job", "").upper()):
        out[ORDER[1]] = f"the PDF says {printed}, job {tab.facts.get('job')}; the list says {few(numbers) or 'no number'}, job {job or 'none'}"
    if tab.unread:
        out[ORDER[2]] = f"{len(tab.unread)} lines, first on page {tab.unread[0][0]}: {tab.unread[0][1][:90]}"

    ranks = [ESTIMATE, *sorted(tab.bidders)]
    blank = [f"item {i} rank {r}" for i in tab.items for r in ranks if "amount_printed" not in tab.cells.get((i, r), {})
             or tab.items[i]["quantity_printed"] and "price_printed" not in tab.cells[i, r]]
    if blank or any(not i["unit"] or not i["description"] for i in tab.items.values()):
        out[ORDER[3]] = f"blank: {few(blank) or 'a unit or a name'}"
    bad, off = [], []
    for (item, rank), cell in tab.cells.items():
        amount, quantity = number(cell.get("amount_printed", "")), tab.items[item]["quantity_printed"]
        if quantity and abs(number(quantity) * number(cell.get("price_printed", "")) - amount) > CENT:
            bad.append(f"rank {rank} item {item}: {quantity} x {cell.get('price_printed')} is not {amount}")
        if rank != ESTIMATE and cell.get("difference_printed"):
            ours = abs(amount - number(tab.cells.get((item, ESTIMATE), {}).get("amount_printed", "")))
            if not same_difference(ours, cell["difference_printed"]):
                off.append(f"rank {rank} item {item}: ours {ours:,}, printed {cell['difference_printed']}")
    if bad:
        out[ORDER[4]] = f"{len(bad)} lines: {few(bad)}"
    if off:
        out[ORDER[5]] = f"{len(off)} lines: {few(off)}"
    if wrong := total_problems(tab, ranks):
        out[ORDER[6]] = few(wrong)
    ranked = [r for r in ranks if r < UNRANKED]
    if ranked != list(range(len(ranked))) or len(ranked) < 2 or any(not b["bidder"] for b in tab.bidders.values()):
        out[ORDER[7]] = f"ranks {ranks[1:]}"
    if wrong := second_reader(path, tab):
        out[ORDER[8]] = f"{len(wrong)} differences: {few(wrong)}"
    return out
