"""Check one Tennessee letting: is every number read, do the items add up, and do TDOT's three documents agree?

checks_tennessee.py runs these on every letting. A letting that fails any of them is quarantined whole (CLAUDE.md).
Changing a threshold here needs the owner's OK.
"""
import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal

import pypdfium2

from pipeline.check_tabulation import few
from pipeline.parse_tennessee import number

CENT = Decimal("0.01")
DOCUMENTS = ("summary_of_bids", "apparent_bid_results", "contract_awards")
ORDER = ["All three PDFs are there and can be read", "Each PDF is for the letting its file name says", "No unread lines",
         "Every bidder is listed on every item", "A price is blank only in an alternate the bidder didn't choose",
         "Each bidder prices exactly one choice in every set of alternates", "Quantity x unit price = amount, within $0.01",
         "Items add up to every category subtotal", "Items add up to every bidder's total",
         "The cover page and last page show the same totals", "Every contract is in all three PDFs, or TDOT says why not",
         "Every bidder and total matches Apparent Bid Results, or the bid is flagged as left out", "Every winner and total matches Contract Awards",
         "Printed letting totals match", "A second PDF reader finds the same numbers", "Cost plus time = the total bid"]


def plain_name(name):
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def pair_names(ours, theirs):
    """({our name: their name}, what's wrong) for two {bidder: printed total} lists of one contract.

    Names are matched without case or punctuation. A name still left over is paired only by a total no other bidder has.
    """
    pairs, by_name = {}, defaultdict(list)
    for b in theirs:
        by_name[plain_name(b)].append(b)
    for b in ours:
        if len(found := by_name.get(plain_name(b), [])) == 1 and found[0] not in pairs.values():
            pairs[b] = found[0]
    for b in ours.keys() - pairs.keys():
        same = [o for o in theirs if o not in pairs.values() and number(theirs[o]) == number(ours[b])]
        if len(same) == 1 and sum(number(v) == number(ours[b]) for v in ours.values()) == 1:
            pairs[b] = same[0]
    wrong = [f"{b} isn't in the other list" for b in ours if b not in pairs] + [f"{o} isn't in the Summary" for o in theirs if o not in pairs.values()]
    wrong += [f"{b}: {ours[b]} / {theirs[o]}" for b, o in pairs.items() if number(ours[b]) != number(theirs[o])]
    return pairs, wrong


def alternate(category):
    """The set an alternate belongs to: 'ROADWAY ALTERNATE AA' for AA1 and AA2, 'ROADWAY ALTERNATE' for A and B. None for an ordinary category."""
    m = re.fullmatch(r"(.*\bALT(?:ERNATE|\.) [A-Z]+)\d+", category) or re.fullmatch(r"(.*\bALT(?:ERNATE|\.)) [A-Z]", category)
    return m[1] if m else None


def printed_numbers(path, quantities=False):
    """Every dollar amount in a PDF, and every item quantity if asked, found by a different PDF library."""
    doc = pypdfium2.PdfDocument(path)
    try:
        text = "\n".join(page.get_textpage().get_text_range() for page in doc).replace("\r", "")
    finally:
        doc.close()
    found = Counter(("money", number(v)) for v in re.findall(r"\$([\d,]+\.\d+)", text))
    if quantities:
        found += Counter(("quantity", number(a + b)) for a, b in
                         re.findall(r"(?m)^([\d,]+\.)(?: [A-Z.]+)?\s*(\d{3})(?=\s)(?!\s*MILES)", text))
    return found


def second_reader(letting, paths):
    """What one reader finds and the other doesn't, in all three PDFs."""
    ours = {d: Counter() for d in DOCUMENTS}
    summary = ours["summary_of_bids"]
    for p in letting.prices:
        if p["price_printed"]:
            summary.update([("money", number(p["price_printed"])), ("money", number(p["amount_printed"]))])
    summary.update(("money", number(s["subtotal_printed"])) for s in letting.subtotals if s["subtotal_printed"])
    summary.update(("money", number(v)) for k in letting.contracts.values() for t in ("cover", "final") for v in k[t].values())
    summary.update(("money", number(v)) for k in letting.contracts.values() for t in ("cover_time", "final_time") for parts in k[t].values() for v in parts[:2])
    summary.update(("quantity", number(i["quantity_printed"])) for i in letting.items if i["quantity_printed"])
    for document, calls in (("apparent_bid_results", letting.apparent), ("contract_awards", letting.awards)):
        ours[document].update(("money", number(v)) for a in calls.values() for v in [*a["bids"].values(), a["estimate_printed"]] if v)
        ours[document].update(("money", number(v)) for a in calls.values() for parts in a["time"].values() for v in parts[:2])
        ours[document].update(("money", number(v)) for v in letting.printed_totals.get(document, []))
    out = []
    for d in DOCUMENTS:
        theirs = printed_numbers(paths[d], d == "summary_of_bids")
        out += [f"{d}: {kind} {value:,} (ours only)" for kind, value in ours[d] - theirs]
        out += [f"{d}: {kind} {value:,} (theirs only)" for kind, value in theirs - ours[d]]
    return out


def left_out(contract, letting):
    """{bidder: printed total} for bids in Apparent Bid Results that TDOT leaves out of the Summary of Bids (Aaron, Dec 26, 2026).

    Only where the Summary has the contract and every bid it does list matches. The winner is always a bidder in the Summary: see winner().
    """
    ours, theirs = letting.contracts.get(contract, {}).get("cover", {}), letting.apparent.get(contract, {}).get("bids", {})
    pairs, wrong = pair_names(ours, theirs)
    extra = {b: v for b, v in theirs.items() if b not in pairs.values()}
    return extra if ours and len(wrong) == len(extra) else {}


def blank_project(contract, letting):
    """Does Contract Awards leave out the project number of a contract it didn't award? That blank isn't a disagreement (Aaron, Dec 26, 2026)."""
    award = letting.awards.get(contract)
    return bool(award and award["status"] and not award["bids"] and not award["project"])


def agree(contract, letting):
    """Do the call, project and description of one contract read the same in every document that has it?"""
    found = [d[contract] for d in (letting.contracts, letting.apparent, letting.awards) if contract in d]
    if blank_project(contract, letting):
        found[-1] = found[-1] | {"project": found[0]["project"]}
    return all(len({k[f].replace(" ", "") for k in found}) == 1 for f in ("call", "project", "description"))


def missing_contracts(letting):
    """Contracts left out of a document without the one reason that explains it (Aaron, Dec 26, 2026).

    Rejected in Contract Awards: may be missing from the Summary of Bids. Withdrawn, postponed or without bids in Apparent Bid Results, so there was
    nothing to award: may be missing from Contract Awards.
    """
    summary, apparent, awards = letting.contracts, letting.apparent, letting.awards
    odd = [f"{c} is only in Contract Awards" for c in awards if c not in apparent]
    odd += [f"{c} has no bids in Apparent Bid Results" for c in summary if not apparent.get(c, {}).get("bids")]
    odd += [f"{c} isn't in the Summary of Bids" for c, a in apparent.items()
            if a["bids"] and c not in summary and "REJECTED" not in awards.get(c, {}).get("status", "")]
    odd += [f"{c} isn't in Contract Awards" for c, a in apparent.items() if c not in awards and (a["bids"] or not re.search("WITHDRAWN|POSTPONED|NO BIDS", a["status"]))]
    return odd


def cost_of(contract, bidder):
    """The printed total of a bidder's items: its cost (A) on a cost-plus-time contract, its total bid on any other."""
    return contract["cover_time"].get(bidder, (contract["cover"][bidder],))[0]


def time_problems(letting):
    """Cost-plus-time contracts: A + B must equal the total bid, for every bidder, and Contract Awards must print the same parts."""
    odd = []
    for c, k in letting.contracts.items():
        parts, award = k["cover_time"], letting.awards.get(c, {})
        odd += [f"{c} {b}" for b, (cost, time, _) in parts.items() if number(cost) + number(time) != number(k["cover"][b])]
        if parts and set(parts) != set(k["cover"]):
            odd.append(f"{c} has a time bid from some bidders only")
        if award.get("bids") and list(award["time"].values()) != [parts[b] for b in [winner(letting, c)] if b in parts]:
            odd.append(f"{c} has different parts in Contract Awards")
    return odd


def item_problems(letting):
    """The checks inside the Summary of Bids."""
    out, line, by_item, sums = {}, {}, defaultdict(list), defaultdict(Decimal)
    bidders = {c: sorted(k["cover"]) for c, k in letting.contracts.items()}
    for i in letting.items:
        line[i["contract"], i["line"]] = i
    choices, blank, wrong = defaultdict(lambda: defaultdict(list)), [], []
    for p in letting.prices:
        i = line[p["contract"], p["line"]]
        by_item[p["contract"], p["line"]].append(p["bidder"])
        where = f"{p['contract']} {i['item']} {p['bidder']}"
        if group := alternate(i["category"]):
            choices[p["contract"], p["bidder"], group][i["category"]].append(bool(p["price_printed"]))
        elif not p["price_printed"]:
            blank.append(where)
        if not p["price_printed"]:
            continue
        amount = number(p["amount_printed"])
        sums[p["contract"], i["category_no"], i["category"], p["bidder"]] += amount
        if i["quantity_printed"] and abs((number(i["quantity_printed"]) * number(p["price_printed"])).quantize(CENT, ROUND_HALF_UP) - amount) > CENT:
            wrong.append(where)
    missing = [f"{c} {i['item']}" for (c, n), i in line.items() if sorted(by_item[c, n]) != bidders[c]]
    missing += [f"{c} has no items or bidders" for c, k in letting.contracts.items() if not k["cover"] or not any(i["contract"] == c for i in letting.items)]
    if missing:
        out[ORDER[3]] = few(missing)
    if blank:
        out[ORDER[4]] = few(blank)
    if odd := [f"{c} {b}" for (c, b, _), sets in choices.items()
               if sum(all(v) for v in sets.values()) != 1 or sum(any(v) for v in sets.values()) != 1]:
        out[ORDER[5]] = few(odd)
    if wrong:
        out[ORDER[6]] = few(wrong)
    subtotals = {(s["contract"], s["category_no"], s["category"], s["bidder"]): number(s["subtotal_printed"] or "0") for s in letting.subtotals}
    twice = len(letting.subtotals) - len(subtotals)
    off = [f"{k[0]} {k[2]} {k[3]}" for k in sorted(set(sums) | set(subtotals)) if sums.get(k, 0) != subtotals.get(k, 0)]
    if off or twice:
        out[ORDER[7]] = few(off) or f"{twice} subtotals printed twice"
    totals = defaultdict(Decimal)
    for (c, _, _, b), v in sums.items():
        totals[c, b] += v
    if off := [f"{c} {b}: {totals[c, b]:,} / {v}" for c, k in letting.contracts.items() for b in k["cover"]
              if totals[c, b] != number(v := cost_of(k, b))]:
        out[ORDER[8]] = few(off)
    if off := [c for c, k in letting.contracts.items() if k["cover"] != k["final"] or k["cover_time"] != k["final_time"]]:
        out[ORDER[9]] = few(off)
    return out


def problems(letting, paths, date):
    """{check: what's wrong} for one letting; empty if every check passes. letting is None if a PDF is missing or unreadable."""
    if letting is None:
        return {ORDER[0]: "missing or unreadable: " + ", ".join(d for d in DOCUMENTS if d not in paths)}
    if not (letting.contracts and letting.items and letting.prices and letting.apparent and letting.awards):
        return {ORDER[0]: "no contracts, items or bids found"}
    out = {}
    if odd := [f"{d} says {', '.join(sorted(set(letting.dates.get(d, [])))) or 'nothing'}" for d in DOCUMENTS if set(letting.dates.get(d, [])) != {date}]:
        out[ORDER[1]] = "; ".join(odd)
    if letting.unread:
        out[ORDER[2]] = few(f"{d} page {n}: {text!r}" for d, n, text in letting.unread)
    out |= item_problems(letting)
    odd = missing_contracts(letting)
    odd += [f"{c} has a different call, project or description" for c in letting.apparent if not agree(c, letting)]
    odd += [f"{c} has no bids and no reason" for c, a in letting.apparent.items() if not a["bids"] and not a["status"]]
    if odd:
        out[ORDER[10]] = few(odd)
    differ, awarded = [], []
    for c, k in letting.contracts.items():
        if not left_out(c, letting):
            differ += [f"{c} {w}" for w in pair_names(k["cover"], letting.apparent.get(c, {}).get("bids", {}))[1]]
    for c, a in letting.awards.items():
        if len(a["bids"]) > 1 or bool(a["bids"]) == bool(a["status"]) or bool(a["bids"]) != bool(a["estimate_printed"]):
            awarded.append(f"{c}: {len(a['bids'])} winners, status {a['status'] or 'none'}")
        elif a["bids"] and winner(letting, c) is None:
            awarded.append(f"{c}: {a['bids']} isn't one of the bids")
        elif (stamp := letting.contracts.get(c, {}).get("award_to")) and stamp != winner(letting, c):
            awarded.append(f"{c}: the cover page is stamped for {stamp}")
    if differ:
        out[ORDER[11]] = few(differ)
    if awarded:
        out[ORDER[12]] = few(awarded)
    low = sum((min(map(number, a["bids"].values())) for a in letting.apparent.values() if a["bids"]), Decimal(0))
    won = sum((number(v) for a in letting.awards.values() for v in a["bids"].values()), Decimal(0))
    estimate = sum((number(a["estimate_printed"]) for a in letting.awards.values() if a["estimate_printed"]), Decimal(0))
    ours = {"apparent_bid_results": [low], "contract_awards": [won, estimate]}
    if odd := [f"{d}: {', '.join(f'${v:,}' for v in values)} / {letting.printed_totals.get(d)}" for d, values in ours.items()
               if [number(v) for v in letting.printed_totals.get(d, [])] != values]:
        out[ORDER[13]] = "; ".join(odd)
    if odd := second_reader(letting, paths):
        out[ORDER[14]] = few(odd)
    if odd := time_problems(letting):
        out[ORDER[15]] = few(odd)
    return out


def winner(letting, contract):
    """The Summary's name for the bidder in Contract Awards, matched on its name or its total; None if it isn't a bidder."""
    bids = letting.contracts.get(contract, {}).get("cover", {})
    for name, total in letting.awards[contract]["bids"].items():
        found = [b for b, v in bids.items() if number(v) == number(total)]
        named = [b for b in found if plain_name(b) == plain_name(name)]
        return named[0] if len(named) == 1 else found[0] if len(found) == 1 else None
    return None
