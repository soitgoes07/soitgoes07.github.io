"""Check one Oregon tabulation: is every number read, and does it agree with ODOT's own printed totals?

checks_oregon.py runs these on every PDF. A contract that fails any of them is quarantined whole.
Changing a threshold here needs the owner's OK.
"""
import re
from collections import Counter, defaultdict
from decimal import Decimal

import pypdfium2

from pipeline.parse_oregon import CENT, number

ORDER = ["The PDF can be read", "It's the contract ODOT's list says it is", "No unread lines", "Every bidder is priced on every item",
         "Quantity x unit price = amount, within $0.01", "Items add up to each section total",
         "Items add up to each bidder's printed total", "Ranks run from the lowest total up",
         "A second PDF reader finds the same numbers"]
UNREADABLE = {"no text": "a page is a picture, with no text in it", "scrambled": "its text can't be decoded",
              "unknown": "layout not recognized"}
NUMBER = re.compile(r"(?<![\d.,])((?:\d[\d,]*)?\.(?:\d{5}|\d{3}|\d{2}))(?![\d%])(?! ?%)")


def numbers_in(text):
    return Counter(number(t).as_tuple() for t in NUMBER.findall(text))


def second_reader(path, tab):
    """Prices, quantities and totals that a different PDF library finds and we didn't store, or the reverse."""
    doc = pypdfium2.PdfDocument(path)
    try:
        text = "\n".join(page.get_textpage().get_text_range() for page in doc)
    finally:
        doc.close()
    theirs = numbers_in(re.sub(r"(\d,\d{3}\.)\s*\n\s*(\d{5})(?!\d)", r"\1\2", text))      # a price split over two lines
    ours = Counter()
    for printed, count in tab.printed.items():
        ours[abs(number(printed)).as_tuple()] += count
    # A description such as "SIGN, 12.50 FT" also holds numbers. Those aren't prices, so they don't count as missed.
    words = [tab.facts.get("project", ""), *tab.sections.values(), *{r["description"] for r in tab.rows}]
    described = numbers_in("\n".join(words))
    missed = {k: n for k, n in (theirs - ours).items() if k not in described}
    wrong = [f"{Decimal(k)} (ours only)" for k in ours - theirs] + [f"{Decimal(k)} (theirs only)" for k in missed]
    return wrong


def few(items, n=3):
    items = list(items)
    return ", ".join(map(str, items[:n])) + (f" and {len(items) - n:,} more" if len(items) > n else "")


def problems(tab, contract, path):
    """{check: what's wrong} for one tabulation; empty if every check passes."""
    if tab.layout in UNREADABLE:
        return {ORDER[0]: UNREADABLE[tab.layout]}
    if not (tab.rows and tab.bidders and tab.section_totals and tab.contract_totals):
        return {ORDER[0]: "no items, bidders or totals found"}
    out = {}
    printed = re.sub(r"\D", "", tab.facts.get("contract_printed", ""))
    if printed != contract:
        out[ORDER[1]] = f"the PDF says {printed or 'nothing'}"
    if tab.unread:
        out[ORDER[2]] = f"{len(tab.unread)} lines, first on page {tab.unread[0][0]}: {tab.unread[0][1][:80]}"

    items, facts = defaultdict(Counter), defaultdict(set)
    by_bidder, by_section, bad = defaultdict(Decimal), defaultdict(Decimal), []
    for r in tab.rows:
        key = r["section"], r["line"]
        items[r["rank"]][key] += 1
        facts[key].add((r["item"], r["description"], r["unit"], r["quantity_printed"]))
        by_bidder[r["rank"]] += r["amount"]
        by_section[r["section"], r["rank"]] += r["amount"]
        expected = r["unit_price"] if r["lump_sum"] else r["unit_price"] * r["quantity"]
        if abs(expected - r["amount"]) > CENT:
            bad.append(f"rank {r['rank']} line {r['line']}: {r['quantity']} x {r['unit_price']} is not {r['amount']}")
    lists = list(items.values())
    if set(items) != set(tab.bidders):
        out[ORDER[3]] = f"page 1 lists ranks {sorted(tab.bidders)}, the items {sorted(items)}"
    elif any(x != lists[0] for x in lists) or max(max(x.values()) for x in lists) > 1:
        out[ORDER[3]] = f"items per bidder: {[sum(x.values()) for _, x in sorted(items.items())]}, or a repeated line"
    elif odd := [k for k, v in facts.items() if len(v) > 1]:
        out[ORDER[3]] = f"an item is printed differently for different bidders: {few(odd)}"
    if bad:
        out[ORDER[4]] = f"{len(bad)} lines: {few(bad)}"

    sections = Counter((s, r) for s, r, _ in tab.section_totals)
    off = [f"section {s} rank {r}: items {by_section[s, r]:,}, printed {v}" for s, r, v in tab.section_totals
           if by_section[s, r] != number(v)]
    off += [f"section {s} rank {r}: no single total" for s, r in by_section if sections[s, r] != 1]
    if off:
        out[ORDER[5]] = few(off)
    ends = defaultdict(list)
    for rank, v in tab.contract_totals:
        ends[rank].append(number(v))
    off = [f"rank {r}: items {by_bidder[r]:,}, page 1 {b['total_printed']}, last page {few(ends[r])}" for r, b in tab.bidders.items()
           if [by_bidder[r]] != ends[r] or by_bidder[r] != number(b["total_printed"])]
    if off:
        out[ORDER[6]] = few(off)
    totals = [number(tab.bidders[r]["total_printed"]) for r in sorted(tab.bidders)]
    if sorted(tab.bidders) != list(range(1, len(totals) + 1)) or totals != sorted(totals):
        out[ORDER[7]] = f"ranks {sorted(tab.bidders)}, totals {few([f'{t:,}' for t in totals], 5)}"
    if wrong := second_reader(path, tab):
        out[ORDER[8]] = f"{len(wrong)} differences: {few(wrong)}"
    return out
