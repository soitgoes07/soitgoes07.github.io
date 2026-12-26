"""Turn the untouched words of Washington DOT's PDFs into tables. Reads data/source/washington/ only.

Two kinds of PDF:
  Bid Check Report     one per contract: the engineer's estimate and every bidder's price on every item. read()
  Bid History Report   one page per contract: bidders, totals, reject codes and the estimate. read_history()
The checks in checks_washington.py decide which contracts are used. This module only reads, and it never guesses: each
number's right edge says whose column it's in, and a line that fits no rule is kept in `unread`, which fails the contract.
Up to three bidders share a page, and the items start again for the next three. The estimate is printed every time.
A bid is numbered by its printed rank. In the code below "rank" means that number.
Columns ending in _printed are WSDOT's text exactly as printed. The numbers beside them are ours.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from pipeline.parse_oregon import lines
from pipeline.parse_texas import ParseError

ESTIMATE = 0                    # the engineer's estimate is stored as bid 0
UNRANKED = 100                  # a bidder headed "REJECTED BIDDER" has no rank, so it's stored as bid 101, 102 and so on
REACH = 20                      # points: a number's right edge sits up to 20 points past its heading's right edge
BEFORE = 3                      # points: or up to 3 points before it
UNIT_REACH = 25                 # points: words left of here, counted from the "MEAS" heading, aren't prices
UNIT_SHIFT = 12                 # points: a unit starts this close to the "MEAS" heading
ITEM_LEFT = 100                 # points: an item number ends at least this far left of the units
MIN_CHARACTERS = 50             # every real page carries at least its headings
VALUE = re.compile(r"^-?\(?-?\$?-?(\d[\d,]*)?(\.\d+)?\)?$")
RANK = re.compile(r"LOW|\d+(ST|ND|RD|TH)|REJECTED")
HEADINGS = {"job": r"JOB NO ?:(\S+)", "contract_printed": r"CONTRACT NO ?:(\S+)", "region": r"REGION NO ?: ?(\S+)",
            "opened": r"OPENED ON ?: ?(\w+ +\d+ \d+)", "awarded": r"AWARDED ON ?: ?(\w+ +\d+ \d+)", "all_rejected": r"ALL BIDS REJECTED ?: ?(\w+ +\d+ \d+)",
            "highway": r"HWY ?: ?(.+?)(?: -{3,}|$)", "counties": r"COUNTY\(S\) ?:(.*?)(?: CONTRACTOR NUMBER|$)"}
ADDRESS = re.compile(r"\d|P\.? ?O\.? |POST OFFICE|ONE |PMB ", re.I)     # how an address starts, where a name can take two lines
NO_BID = "NO BID THIS ALTERNATE"
BASE, ALL = "BASE", "ALL"       # the main job, and every item whatever part it's in
PART = re.compile(r"ALTERNATE ?-? ?([A-Z]\d+)")        # optional extra work, priced apart from the main job
TOTAL = re.compile(r"(?:(BASE|ALTERNATE ?-? ?[A-Z]\d+) TOTAL|((?:BASE|\w+)(?: ?\+ ?\w+)*) CONTRACT TOTAL(?: \(A\)?)?|(CONTRACT) TOTAL)")
NOTE = re.compile(r"BID PROPOSAL REJECTED(?: \d+/\d+/\d{4})?")
REMARK = re.compile(r"Failed to Execute[d]?", re.I)      # a remark under a bidder that isn't a rejection. Kept as printed
DATE_ONLY = re.compile(r"\d+/\d+/\d{4}")


def number(text):
    """A printed number: '-1.00', '(1.00)' and '($1.00)' are all minus one. A blank is 0."""
    value = Decimal(re.sub(r"[$,()-]", "", text) or 0)
    return -value if "-" in text or "(" in text else value


def is_value(text):
    return bool(VALUE.match(text)) and any(c.isdigit() for c in text)


def decimals(text):
    """Numbers with cents or four decimals inside one printed word. Percentages are left out."""
    if "%" in text:
        return []
    return [t.replace(",", "") for t in re.findall(r"\d[\d,]*\.\d{4}(?!\d)|\d[\d,]*\.\d{2}", text)]


def rank_of(text):
    return 1 if text == "LOW" else int(re.sub(r"\D", "", text))


def calendar(text):
    """'Oct 5 2016' or 'JUN 17 2026' as a date."""
    return datetime.strptime(" ".join(text.split()).title(), "%b %d %Y").date() if text else None


@dataclass
class Tabulation:
    """What one Bid Check Report says."""
    layout: str                 # older, current, or why it can't be read
    pages: int
    facts: dict = field(default_factory=dict)       # HEADINGS, plus title
    bidders: dict = field(default_factory=dict)     # rank: {vendor_id, bidder}
    items: dict = field(default_factory=dict)       # item number: part, section, description, unit, quantity_printed, page
    cells: dict = field(default_factory=dict)       # (item number, rank): price_printed, amount_printed, difference_printed, page
    totals: dict = field(default_factory=dict)      # (parts it covers, rank): total printed. Parts are ALL, BASE, A1, "BASE + A1"
    combinations: list = field(default_factory=list)        # (place, amount, parts, bidder) where WSDOT ranks bids with alternates
    tax: dict = field(default_factory=dict)         # (last item above it, rank): sales tax printed
    rejected: set = field(default_factory=set)      # ranks marked REJECTED
    remarks: list = field(default_factory=list)     # other words WSDOT printed under a bidder
    unread: list = field(default_factory=list)      # (page, line)
    decimals: Counter = field(default_factory=Counter)      # every number with cents or four decimals seen
    page_numbers: set = field(default_factory=set)  # "PAGE: 8 of 9", where the report prints it
    page_count: int = 0
    blank_pages: int = 0        # pages with nothing on them at all


def words_by_page(words, count):
    pages = [[] for _ in range(count)]
    for w in words:
        pages[int(w["page"]) - 1].append(dict(text=w["text"], x0=float(w["x0"]), x1=float(w["x1"]), top=float(w["top"])))
    return pages


def read_heading(page_lines, tab):
    """([(rank, kind, right edge)], where the units start, index of the first item line, {rank: left edge}), or None."""
    end = next((i for i, l in enumerate(page_lines) if l[0]["text"] == "NO." and any(w["text"] == "AMOUNT" for w in l)), None)
    names = next((i for i, l in enumerate(page_lines) if any(w["text"] == "BIDDER" for w in l)), None)
    if end is None or names is None or names > end:
        return None
    for l in page_lines[:end]:
        joined = " ".join(w["text"] for w in l)
        for key, pattern in HEADINGS.items():
            if m := re.search(pattern, joined):
                tab.facts.setdefault(key, m[1].strip())
        if m := re.search(r"PAGE: ?(\d+) of (\d+)", joined):
            tab.page_numbers.add(int(m[1]))
            tab.page_count = int(m[2])
            tab.layout = "current"
    printed, starts = [], []
    row = page_lines[names]
    for i, w in enumerate(row):
        if w["text"] == "BIDDER":
            if i < 2 or not RANK.fullmatch(row[i - 1]["text"]):
                return None
            printed.append(row[i - 1]["text"])
            starts.append(row[i - 2]["x0"])
    amounts = [w["x1"] for w in page_lines[end] if w["text"] == "AMOUNT"]
    differences = [w["x1"] for w in page_lines[end] if w["text"] == "AMT.DIFF."]
    units = [w["x0"] for w in page_lines[end] if w["text"] == "MEAS"]
    if len(units) != 1 or len(amounts) != len(differences) + 1 or len(printed) > len(differences):
        return None
    ranks = read_bidders(page_lines[names + 1:end], printed, starts, tab)
    if "title" not in tab.facts:
        tab.facts["title"] = title(page_lines[names:end], starts[0], tab.facts.get("job"))
    empty = [f"empty {n}" for n in range(len(differences) - len(ranks))]    # the last page can have unused columns
    columns = [(r, "amount", x) for r, x in zip([ESTIMATE, *ranks, *empty], amounts)]
    columns += [(r, "difference", x) for r, x in zip([*ranks, *empty], differences)]
    return columns, units[0], end + 1, dict(zip(ranks, starts))


def read_bidders(heading, printed, starts, tab):
    """The bid number of each column, after storing its bidder's name and contractor number.

    The older form cuts a long name off; the current one uses a second line. The label is printed over unused columns too."""
    ranks = []
    for text, x0, x1 in zip(printed, starts, [*starts[1:], 9999]):
        texts = [" ".join(w["text"] for w in l if x0 - 5 <= w["x0"] < x1 - 5) for l in heading]
        texts = [t for t in texts if t]
        ids = [m[1] for t in texts if (m := re.fullmatch(r"CONTRACTOR NUMBER : ?((?!CONTRACTOR)\S*)(?: ?CONTRACTOR NUMBER :)*", t))]
        name = texts[:1] if texts and not texts[0].startswith("CONTRACTOR NUMBER") else []
        if tab.layout == "current":
            for t in texts[1:]:
                if ADDRESS.match(t) or t.startswith("CONTRACTOR NUMBER"):
                    break
                name.append(t)
        seen = {"vendor_id": ids[0] if len(ids) == 1 else "", "bidder": " ".join(name)}
        if text == "REJECTED":
            known = [r for r, b in tab.bidders.items() if r > UNRANKED and b == seen]
            rank = known[0] if known else UNRANKED + 1 + sum(r > UNRANKED for r in tab.bidders)
            tab.rejected.add(rank)
        else:
            rank = rank_of(text)
        if tab.bidders.setdefault(rank, seen) != seen or rank in ranks:
            tab.unread.append((0, f"bid {rank} is {tab.bidders[rank]} and also {seen}"))
        ranks.append(rank)
    return ranks


def title(heading, right, job):
    """The job's title: the left column from TITLE down to PROJECT, without the job number printed under it."""
    out, inside = [], False
    for l in heading:
        text = " ".join(w["text"] for w in l if w["x0"] < right - 5)
        if text.startswith("TITLE"):
            inside, text = True, re.sub(r"^TITLE ?:", "", text)
        elif re.match(r"(PROJECT|COUNTY\(S\)) ?:", text):
            break
        if inside and text.strip() and text.strip() != job:
            out.append(text.strip())
    return " ".join(out)


def read(words, line):
    """One Bid Check Report. `words` is its untouched table, `line` its index line."""
    tab = Tabulation("older", line["pages"])
    blank = {n for n, (c, m) in enumerate(zip(line["characters"], line["marks"]), 1) if not c and not m}
    if line.get("error") or not words or any(c < MIN_CHARACTERS for n, c in enumerate(line["characters"], 1) if n not in blank):
        tab.layout = "no text"
        return tab
    if sum("(cid:" in w["text"] for w in words) > len(words) / 2:
        tab.layout = "scrambled"
        return tab
    tab.blank_pages = len(blank)
    place = {"part": BASE, "section": "", "last": 0}
    for page_no, page in enumerate(words_by_page(words, line["pages"]), 1):
        if page_no in blank:
            continue
        page_lines = lines(page)
        tab.decimals.update(t for w in page for t in decimals(w["text"]))
        tab.unread += [(page_no, "letters that can't be read") for l in page_lines if any("(cid:" in w["text"] for w in l)]
        if any("ALTERNATE COMBINATION BIDS" in " ".join(w["text"] for w in l) for l in page_lines[:8]):
            read_combinations(page_lines, page_no, tab)
            continue
        heading = read_heading(page_lines, tab)
        if heading is None:
            tab.unread.append((page_no, "page heading not recognized"))
            continue
        read_items(page_lines[heading[2]:], heading, page_no, place, tab)
    if "all_rejected" in tab.facts:                         # printed where the award date goes
        tab.rejected |= set(tab.bidders)
    return tab


def read_combinations(page_lines, page_no, tab):
    """The page where WSDOT ranks every bid with its alternates: '1  $9,136,758.00  BASE + A1  IMCO GENERAL CONSTRUCTION'."""
    start = next((i for i, l in enumerate(page_lines) if [w["text"] for w in l][:3] == ["Rank", "Dollar", "Amount"]), None)
    contractor = next((w["x0"] for w in page_lines[start] if w["text"] == "Contractor"), None) if start is not None else None
    if start is None:                                       # some reports leave the column headings out: use the first ranked row
        start = next((i for i, l in enumerate(page_lines) if l[0]["text"].startswith("HWY")), None)
        first = page_lines[start + 1] if start is not None and start + 1 < len(page_lines) else []
        if len(first) > 3 and first[0]["text"].isdigit() and is_value(first[1]["text"]) and first[2]["text"] == BASE:
            contractor = next((w["x0"] for w in first[3:] if not re.fullmatch(r"\+|[A-Z]\d+", w["text"])), None)
    if start is None or contractor is None:
        tab.unread.append((page_no, "ranking of alternates not recognized"))
        return
    for l in page_lines[start + 1:]:
        if len(l) > 3 and l[0]["text"].isdigit() and is_value(l[1]["text"]):
            parts = " ".join(w["text"] for w in l[2:] if w["x0"] < contractor - 5)
            tab.combinations.append((int(l[0]["text"]), l[1]["text"], parts, " ".join(w["text"] for w in l if w["x0"] >= contractor - 5)))
        elif l[0]["x0"] < contractor - 5:                # what's left are the bidders' addresses
            tab.unread.append((page_no, " ".join(w["text"] for w in l)))


def bidder_over(words, starts):
    """The bidder whose column holds the middle of these words, or None."""
    middle = (words[0]["x0"] + words[-1]["x1"]) / 2
    ranks = sorted(starts, key=starts.get)
    ends = [starts[r] - 5 for r in ranks[1:]] + [starts[ranks[-1]] + 150]
    return next((r for r, end in zip(ranks, ends) if starts[r] - 5 <= middle < end), None)


def read_items(page_lines, heading, page_no, place, tab):
    """The table on one page. `place` is the section and the last item so far, carried from page to page."""
    columns, unit_x, _, starts = heading
    unused = sum(str(r).startswith("empty") and k == "amount" for r, k, _ in columns)
    ranks = [r for r, k, _ in columns if k == "difference" and not str(r).startswith("empty")]
    right = max(x for *_, x in columns) + REACH
    item = priced = None
    noted = False                                           # the line above was a rejection note
    for line in page_lines:
        joined = " ".join(w["text"] for w in line)
        if unused and joined.endswith(NO_BID) and joined.count(NO_BID) == unused:
            line = line[:-4 * unused]                       # printed under unused columns
        while len(line) > 1 and line[-1]["x1"] > right and (line[-1]["text"].endswith("%") or is_value(line[-1]["text"]) and not number(line[-1]["text"])):
            line = line[:-1]                                # zeros printed where there is no column
        if re.fullmatch(r"\d{1,3}", line[0]["text"]) and line[0]["x1"] < unit_x - ITEM_LEFT and len(line) > 1:
            item, priced = int(line[0]["text"]), False
            place["last"] = item
            tab.items.setdefault(item, dict(page=page_no, part=place["part"], section=place["section"], description="", unit="", quantity_printed=""))
            said = " ".join(w["text"] for w in line[1:])
            wrapped = tab.items[item]["description"] = tab.items[item]["description"] or said
            if not wrapped.startswith(said):
                tab.unread.append((page_no, f"item {item} is also called {said}"))
            continue
        left = [w for w in line if w["x0"] < unit_x + UNIT_REACH]
        if TOTAL.match(joined):                             # a label like BASE + A1 + A2 + A3 runs past the unit column
            left = line[:next((n for n, w in enumerate(line) if is_value(w["text"])), len(line))]
        label = " ".join(w["text"] for w in left)
        if re.fullmatch(r"NOTE ?: ALL BIDS REJECTED\.?( (LOW|\d+(ST|ND|RD|TH)) BIDDER REJECTED)*", joined):
            tab.rejected |= set(ranks)
            continue
        if re.fullmatch(r"((LOW|\d+(ST|ND|RD|TH)) BIDDER REJECTED ?)+", joined):
            tab.rejected |= {rank_of(t) for t in re.findall(r"(\S+) BIDDER REJECTED", joined)}
            continue
        if len(NOTE.findall(joined)) == 1 and NOTE.fullmatch(joined) and (under := bidder_over(line, starts)) is not None:
            tab.rejected.add(under)                         # printed under the bidder it's about
            noted = True
            continue
        if noted and DATE_ONLY.fullmatch(joined):
            continue
        noted = False
        if REMARK.fullmatch(joined):
            tab.remarks.append(f"{joined}, under bid {bidder_over(line, starts)}")
            continue
        values = {}
        for w in line[len(left):]:
            if w["text"].endswith("%") or w["text"] == "NaN":
                continue
            near = [(r, k) for r, k, x in columns if -BEFORE <= w["x1"] - x <= REACH]
            if not is_value(w["text"]) or len(near) != 1 or near[0] in values:
                values = None
                break
            values[near[0]] = w["text"]
        if values is None or any(number(v) for (r, _), v in values.items() if str(r).startswith("empty")):
            tab.unread.append((page_no, joined))
            continue
        amounts = {r: v for (r, k), v in values.items() if k == "amount" and not str(r).startswith("empty")}
        differences = {r: v for (r, k), v in values.items() if k == "difference" and not str(r).startswith("empty")}
        entry = tab.items.get(item)
        if m := TOTAL.fullmatch(label):
            item = None
            parts = ALL if m[3] else parts_of(m[1] or m[2])
            for r, v in amounts.items():
                if number(tab.totals.setdefault((parts, r), v)) != number(v):
                    tab.unread.append((page_no, f"a second {label} for rank {r}: {v}"))
        elif "SALES TAX" in label:
            for r, v in amounts.items():
                if number(tab.tax.setdefault((place["last"], r), v)) != number(v):
                    tab.unread.append((page_no, f"a second sales tax for rank {r}: {v}"))
        elif not values and left and item is None:
            if m := PART.fullmatch(label):
                place |= {"part": m[1], "section": ""}
            else:
                place["section"] = label
        elif item and left and abs(left[-1]["x0"] - unit_x) < UNIT_SHIFT and not priced:
            priced = True
            quantity = left[0]["text"] if len(left) == 2 and is_value(left[0]["text"]) else ""
            if len(left) > 1 and not quantity or (entry["unit"] and (entry["unit"], entry["quantity_printed"]) != (left[-1]["text"], quantity)):
                tab.unread.append((page_no, joined))
                continue
            entry |= {"unit": left[-1]["text"], "quantity_printed": quantity}
            for r, v in amounts.items():
                keep(tab, item, r, "price_printed", v, page_no)
        elif item and values and not left:
            for r, v in amounts.items():
                keep(tab, item, r, "amount_printed", v, page_no)
            for r, v in differences.items():
                keep(tab, item, r, "difference_printed", v, page_no)
            item = None
        elif item and left and not values:
            if label not in entry["description"]:
                entry["description"] += " " + label
        else:
            tab.unread.append((page_no, joined))


def parts_of(text):
    """'BASE+A1' and 'BASE + A1' are the same, and 'ALTERNATE-A1' is A1."""
    return " + ".join(p.strip() for p in re.sub(r"ALTERNATE ?-? ?", "", text).split("+"))


def bid_total(tab, rank):
    """(parts, printed) for the total WSDOT compares bids on, or None if the report doesn't settle it."""
    whole = {parts: v for (parts, r), v in tab.totals.items() if r == rank and (parts == ALL or "+" in parts)}
    if len(whole) == 1:
        return next(iter(whole.items()))
    ranked = [(parts_of(parts), v) for place, v, parts, name in tab.combinations if name == tab.bidders.get(rank, {}).get("bidder")]
    return ranked[0] if len(ranked) == 1 else None


def keep(tab, item, rank, key, value, page_no):
    """Store one printed number. The estimate repeats beside every group of bidders and must say the same each time."""
    cell = tab.cells.setdefault((item, rank), {"page": page_no})
    if cell.setdefault(key, value) != value:
        tab.unread.append((page_no, f"item {item} rank {rank}: {key} is {cell[key]} and also {value}"))


def rows(tab):
    """One dict per item per bidder, the estimate included as rank 0, with our numbers beside WSDOT's text."""
    out = []
    for (item, rank), cell in sorted(tab.cells.items()):
        i = tab.items[item]
        lump = not i["quantity_printed"]
        amount = number(cell.get("amount_printed", ""))
        out.append(dict(rank=rank, line=item, part=i["part"], section=i["section"], description=i["description"], unit=i["unit"],
                        quantity_printed=i["quantity_printed"], price_printed=cell.get("price_printed", ""),
                        amount_printed=cell.get("amount_printed", ""), lump_sum=lump,
                        quantity=Decimal(1) if lump else number(i["quantity_printed"]),
                        unit_price=amount if lump else number(cell.get("price_printed", "")), amount=amount, page=cell["page"]))
    return out


# ---- bid histories ----

SPOTS = {"awarded": r"DATE NUMBER TITLE", "opened": r"DATE$|DATE \d\d[A-Z]|DATE [^N]", "region": r"REGION CODE:", "estimate": r"ESTIMATE:",
         "counties": r"COUNTIES:", "work": r"TYPE OF WORK:", "table": r"RANK CODE NAME"}


def between(words, top, bottom, x0, x1):
    """The words inside a box, as lines of text."""
    inside = [w for w in words if top <= w["top"] < bottom and x0 <= w["x0"] < x1]
    return [" ".join(w["text"] for w in l) for l in lines(inside)]


def read_history(words, line):
    """[one dict per page]: contract, job, awarded, opened, estimate, counties and bids. A page is one contract.

    WSDOT leaves things out: contracts never awarded have no number, and some bidders have no rank or no amount. Those stay
    blank here. A page or bid line laid out in a way we haven't seen stops the run.
    """
    out = []
    for page_no, page in enumerate(words_by_page(words, line["pages"]), 1):
        spot = {}
        for l in lines(page):
            joined = " ".join(w["text"] for w in l)
            for name, pattern in SPOTS.items():
                if name not in spot and re.match(pattern, joined):
                    spot[name] = l[0]["top"]
        if not set(SPOTS) - {"table"} <= set(spot):
            raise ParseError(f"{line['file']} page {page_no}: only found {sorted(spot)}")
        dates = {name: " ".join(between(page, spot[name] + 10, spot[name] + 20, 15, 86)) for name in ("awarded", "opened")}
        numbers = between(page, spot["awarded"] + 10, spot["awarded"] + 20, 86, 140)
        left = between(page, spot["awarded"] + 10, spot["region"] - 5, 140, 380)
        jobs = [m[1] for t in left if (m := re.match(r"(\d\d[A-Z]\d{3}[A-Z]?)\b", t))]
        bids = []
        for l in lines([w for w in page if w["top"] > spot.get("table", 9999) + 5]):
            cells = [" ".join(w["text"] for w in l if a <= w["x0"] < b) for a, b in ((85, 120), (120, 160), (160, 386), (386, 450), (450, 999))]
            if not re.fullmatch(r"\d*", cells[0]) or cells[4] and not is_value(cells[4]) or not (cells[2] or cells[4]):
                raise ParseError(f"{line['file']} page {page_no}: can't read {' '.join(w['text'] for w in l)!r}")
            bids.append(dict(rank=int(cells[0]) if cells[0] else None, reject_code=cells[1], bidder=cells[2], vendor_id=cells[3],
                             total_printed=cells[4]))
        printed = [t for l in lines(page)[:3] for t in (w["text"] for w in l) if re.fullmatch(r"\d+/\d+/\d{4}", t)]
        if len(printed) != 1:
            raise ParseError(f"{line['file']} page {page_no}: no report date")
        out.append(dict(printed_on=as_date(printed[0]).isoformat(), contract=" ".join(numbers), job=jobs[-1] if jobs else "", **dates,
                        title=" ".join(t for t in left if not jobs or not t.startswith(jobs[-1])),
                        estimate_printed=" ".join(between(page, spot["estimate"] - 6, spot["estimate"] + 6, 166, 330)),
                        counties=" ".join(between(page, spot["counties"] - 6, spot["work"] - 6, 166, 500)), bids=bids, page=page_no))
    return out


def as_date(text):
    return datetime.strptime(text, "%m/%d/%Y").date() if text else None


def contract_key(text):
    """'008967' and '8967' are the same contract, and so are 'XE3747' and 'xe3747'. WSDOT prints (-) or NONE when there's no number."""
    return text.upper().lstrip("0") if re.search(r"\w", text) and text.upper() != "NONE" else ""

