"""Turn the untouched words of Oregon DOT's "Tabulation of Bids" PDFs into tables. Reads data/source/oregon/ only.

The checks in checks_oregon.py decide which contracts are used. This module only reads, and it never guesses: each
number's position on the page says whose column it's in, and a line that fits no rule is kept in `unread`, which fails
that contract. Two layouts:
  older    2016 to 2018: fixed-width text with '|' between bidders and no commas in the numbers
  current  2019 on: each bidder has a "Unit Price" and an "Ext Amount" heading, with numbers right-aligned under them
Columns ending in _printed are ODOT's text exactly as printed. The numbers beside them are ours.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pipeline.parse_texas import ParseError

CENT = Decimal("0.01")
SAME_LINE = 4                   # points: words this close in height are on one line
COLUMN_REACH = 25               # points: a number must end this close to its column's heading
QUANTITY_LEFT = 228             # points: the unit under a quantity starts right of here, a description left of here
TITLE_LEFT = 170                # points: a wrapped section title starts right of here
WIDE_GAP = 20                   # points: the older layout's next field starts at least this far away
MIN_CHARACTERS = 50             # every real page carries at least its headings
MONEY = re.compile(r"\$?-?(\d[\d,]*)?\.\d+")
WRAPPED = re.compile(r"\d{1,3}(,\d{3})+\.")     # a price of $10 million or more, cut off at its decimal point
WRAP_BELOW, WRAP_SHIFT = 12, 1  # points: its five decimals are on the next line, with the same right edge
LINE_NO = re.compile(r"\d{4}")


def number(text):
    """A printed number, or 0 for a blank one."""
    return Decimal(re.sub(r"[$,()]", "", text) or 0)


@dataclass
class Tabulation:
    """What one PDF says."""
    layout: str
    pages: int
    facts: dict = field(default_factory=dict)       # contract, call, opened, region, project
    bidders: dict = field(default_factory=dict)     # rank: {vendor_id, bidder, total_printed, percent_printed}
    rows: list = field(default_factory=list)        # one dict per bidder per item
    sections: dict = field(default_factory=dict)    # section: title
    section_totals: list = field(default_factory=list)      # (section, rank, printed)
    contract_totals: list = field(default_factory=list)     # (rank, printed)
    repeated: list = field(default_factory=list)    # (page, rank, printed): bidder totals ODOT printed a second time
    printed: Counter = field(default_factory=Counter)       # every number read in the item pages and page 1's totals
    unread: list = field(default_factory=list)      # (page, line)


def lines(words):
    """Group words into lines, top to bottom, each left to right."""
    out = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if out and w["top"] - out[-1][0]["top"] <= SAME_LINE:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w["x0"]) for line in out]


def join_wrapped(words):
    """Put a price that ODOT's form split over two lines back together: '11,000,000.' with '00000' right below it."""
    gone = []
    for w in words:
        if WRAPPED.fullmatch(w["text"]):
            below = [v for v in words if re.fullmatch(r"\d{5}", v["text"]) and 0 < v["top"] - w["top"] <= WRAP_BELOW
                     and abs(v["x1"] - w["x1"]) <= WRAP_SHIFT]
            if len(below) == 1:
                w |= {"text": w["text"] + below[0]["text"], "wrapped": True}
                gone.append(id(below[0]))
    return [w for w in words if id(w) not in gone]


def pages_of(words, count):
    pages = [[] for _ in range(count)]
    for w in words:
        pages[int(w["page"]) - 1].append(dict(text=w["text"], x0=float(w["x0"]), x1=float(w["x1"]), top=float(w["top"])))
    return [lines(join_wrapped(p)) for p in pages]


def texts(line):
    return [w["text"] for w in line]


def join(line):
    return " ".join(texts(line))


def read(words, index):
    """One PDF's words, as saved, to a Tabulation. Its layout is 'no text', 'scrambled' or 'unknown' if it can't."""
    if not index["characters"] or min(index["characters"]) < MIN_CHARACTERS:
        return Tabulation("no text", index["pages"])
    pages = pages_of(words, index["pages"])
    first = [join(x) for x in pages[0]]
    layout = ("older" if any("TABULATION OF BIDS" in x for x in first)
              else "current" if any("Tabulation of Bids" in x for x in first) else "unknown")
    if layout == "unknown" and any("(cid:" in x for x in first):
        layout = "scrambled"                    # the PDF doesn't say which letters its font's codes stand for
    out = Tabulation(layout, index["pages"])
    if layout == "older":
        read_older(pages, out)
    elif layout == "current":
        read_current(pages, out)
    return out


def add_row(out, item, rank, price, amount, page, wrapped=False):
    out.rows.append(item | {"rank": rank, "price_printed": price, "amount_printed": amount, "page": page, "flag_price_wrapped": wrapped})


# ---- 2019 on ----

COVER = re.compile(r"(\d+) (\S*\d{5,}\S*) (.+?) (\$[\d,]+\.\d\d) ([\d.,]+%)")
FOOTER = r"\( ?\) indicates item is bid as Lump Sum Page \d+ "
FURNITURE = re.compile(r"Oregon Department of Transportation|Tabulation of Bids|\( ?\) indicates item is bid as Lump Sum( Page \d+)?|Page \d+")


def current_cover(page, out):
    """Page 1's heading and bidders. Returns the page's remaining lines: some 2018 and 2019 covers have items below."""
    joined = [join(x) for x in page]
    start = next((i for i, x in enumerate(joined) if re.match(r"Rank Vendor ID", x)), None)
    if start is None:
        return page
    end = next((i for i, x in enumerate(joined) if i > start and x.startswith("Line No")), len(page))
    head = joined[:start]
    for i, text in enumerate(head):
        if m := re.search(r"Call Order: ?(\d+)", text):
            out.facts["call"] = m[1]
        if m := re.search(r"Contract ID: ?(\S+)", text):
            out.facts["contract_printed"] = m[1]
        if m := re.search(r"Region: ?(\d+)", text):
            out.facts["region"] = m[1]
        if m := re.search(r"Letting Date: ?([A-Z][a-z]+ \d+,)( \d{4})?", text):
            year = m[2] or next((" " + y[0] for x in head[i + 1:i + 3] if (y := re.match(r"\d{4}\b", x))), "")
            out.facts["opened_printed"] = m[1] + year
        if text.startswith("Project:"):
            rest = [x for x in head[i + 1:] if not re.match(r"Percent Of|Completion Date", x)]
            out.facts["project"] = " ".join([text[8:].strip(), *rest]).strip()
    last = None
    for line, text in zip(page[start + 1:end], joined[start + 1:end]):
        if m := COVER.fullmatch(text):
            last = int(m[1])
            if last in out.bidders:
                out.unread.append((1, text))
            out.bidders[last] = dict(vendor_id=m[2], bidder=m[3], total_printed=m[4], percent_printed=m[5])
            out.printed[m[4]] += 1
        elif FURNITURE.fullmatch(text) or text == "Bid":
            continue
        elif last and not any(MONEY.fullmatch(t) for t in texts(line)):
            out.bidders[last]["bidder"] += " " + text       # a long name wrapped onto another line
        else:
            out.unread.append((1, text))
    return page[end:]


def read_current(pages, out):
    section = item = columns = None
    stray = []                  # lone amounts at the foot of a page: (page, rank, printed, line)
    for page_no, page in enumerate(pages, 1):
        page = current_cover(page, out)
        heading = any(x[0]["text"] == "Quantity" for x in page)
        if heading:
            columns = None                      # otherwise a totals-only page keeps the previous page's columns
        ranks, in_title, in_heading = [], False, False
        for line in page:
            text, joined = texts(line), join(line)
            if FURNITURE.fullmatch(joined):
                continue
            if text[:2] == ["Line", "No"]:
                ranks, in_heading = [int(t.strip("()")) for t in text if re.fullmatch(r"\(\d+\)", t)], True
                continue
            if text[:3] == ["Quantity", "and", "Units"]:
                price = [w["x1"] for w in line if w["text"] == "Price"]
                amount = [w["x1"] for w in line if w["text"] == "Amount"]
                columns = [(r, "price", x) for r, x in zip(ranks, price)] + [(r, "amount", x) for r, x in zip(ranks, amount)]
                in_heading = False
                continue
            if in_heading and not any(MONEY.fullmatch(t) for t in text):
                continue                        # bidder names above the columns; page 1 has them in full
            if not columns:
                out.unread.append((page_no, joined))
                continue
            left_edge = min(x for _, _, x in columns) - 55
            left = [w for w in line if w["x1"] < left_edge]
            if re.fullmatch(rf"({FOOTER})?\$[\d,]+\.\d\d", joined):
                rank, kind, x = min(columns, key=lambda c: abs(c[2] - line[-1]["x1"]))
                stray.append((page_no, rank if kind == "amount" and abs(x - line[-1]["x1"]) <= COLUMN_REACH else None, text[-1], joined))
                continue
            if text[0] == "SECTION:":
                section, item, in_title = text[1], None, True
                out.sections.setdefault(section, " ".join(text[2:]))
                titled = out.sections[section] == " ".join(text[2:])
                continue
            if in_title and line[0]["x0"] > TITLE_LEFT and not LINE_NO.fullmatch(text[0]):
                if titled:
                    out.sections[section] += " " + joined       # a section title wrapped onto another line
                continue
            in_title = False
            values, wrapped = {}, set()
            for w in line:
                if w in left:
                    continue
                rank, kind, x = min(columns, key=lambda c: abs(c[2] - w["x1"]))
                if not MONEY.fullmatch(w["text"]) or abs(x - w["x1"]) > COLUMN_REACH or (rank, kind) in values:
                    out.unread.append((page_no, joined))
                    break
                values[rank, kind] = w["text"]
                if w.get("wrapped"):
                    wrapped.add((rank, kind))
            else:
                if joined.startswith("Section Totals"):
                    out.section_totals += [(section, rank, v) for (rank, _), v in values.items()]
                    out.printed.update(values.values())
                    item = None
                elif joined.startswith("Contract Item Totals"):
                    out.contract_totals += [(rank, v) for (rank, _), v in values.items()]
                    out.printed.update(values.values())
                    item = None
                    totals = {(page_no - 1, rank, v) for (rank, _), v in values.items()}
                    out.repeated += [x[:3] for x in stray if x[:3] in totals]
                    stray = [x for x in stray if x[:3] not in totals]
                elif values and len(left) >= 3 and LINE_NO.fullmatch(text[0]) and re.fullmatch(r"\(?-?[\d,]*\.\d+\)?", left[-1]["text"]):
                    item = {"section": section, "line": text[0], "item": text[1], "alt": " ".join(texts(left[2:-1])),
                            "description": "", "unit": "", "quantity_printed": left[-1]["text"],
                            "lump_sum": left[-1]["text"].startswith("(")}
                    out.printed[left[-1]["text"].strip("()")] += 1
                    out.printed.update(values.values())
                    first = len(out.rows)
                    for rank in sorted({r for r, _ in values}):
                        if (rank, "price") in values and (rank, "amount") in values:
                            add_row(out, item, rank, values[rank, "price"], values[rank, "amount"], page_no, (rank, "price") in wrapped)
                        else:
                            out.unread.append((page_no, joined))
                elif item and left and not values:
                    if not item["unit"] and left[-1]["x0"] >= QUANTITY_LEFT:
                        item["unit"] = left.pop()["text"]
                    item["description"] = " ".join([item["description"], *texts(left)]).strip()
                    for row in out.rows[first:]:
                        row |= {"unit": item["unit"], "description": item["description"]}
                else:
                    out.unread.append((page_no, joined))
    # Only a bidder's own total, in its own column, on the page right before the totals, is a repeat. The rest is unread.
    out.unread += [(page, joined) for page, _, _, joined in stray]
    out.printed.update(v for _, _, v in out.repeated)


# ---- 2016 to 2018 ----

OLDER_COVER = re.compile(r"(\d+) (.+?) \$ ?([\d,]+\.\d\d) ([\d.]+%)")
RULE = set("-=+| ")


def older_cover(page, out):
    """The heading and bidders above the first '=====' line of page 1."""
    in_bidders, last = False, None
    for line in page:
        joined = join(line)
        if m := re.search(r"CALL ORDER : (\d+)", joined):
            out.facts["call"] = m[1]
        if m := re.search(r"CONTRACT ID : (\S+)", joined):
            out.facts["contract_printed"] = m[1]
        if m := re.search(r"LETTING DATE : (\S+)", joined):
            out.facts["opened_printed"] = m[1]
        if m := re.search(r"REGION : (\d+)", joined):
            out.facts["region"] = m[1]
        if joined.startswith("CONTRACT DESCRIPTION :"):
            words = line[next(i for i, w in enumerate(line) if w["text"] == ":") + 1:]
            end = next((i for i in range(1, len(words)) if words[i]["x0"] - words[i - 1]["x1"] > WIDE_GAP), len(words))
            out.facts["project"] = join(words[:end])        # "RURAL" or "URBAN" is printed further right
        if joined.startswith("RANK VENDOR"):
            in_bidders = True
        elif in_bidders and set(joined) <= RULE:
            if "=" in joined:
                return
        elif in_bidders and (m := OLDER_COVER.fullmatch(joined)):
            last = int(m[1])
            if last in out.bidders:
                out.unread.append((1, joined))
            out.bidders[last] = dict(vendor_id="", bidder=m[2], total_printed=m[3], percent_printed=m[4])
            out.printed[m[3]] += 1
        elif in_bidders and last and not re.search(r"\d\.\d\d", joined):
            out.bidders[last]["bidder"] += " " + joined
        elif in_bidders:
            out.unread.append((1, joined))


def read_older(pages, out):
    section = item = None
    ranks, in_table = [], False
    older_cover(pages[0], out)
    for page_no, page in enumerate(pages, 1):
        for line in page:
            text, joined = texts(line), join(line)
            if "OREGON DEPARTMENT OF TRANSPORTATION" in joined:
                ranks, in_table, item = [], False, None     # a new report page, which can start partway down a PDF page
            if page_no == 1 and OLDER_COVER.fullmatch(joined):
                continue
            cells = [[]]
            for t in text:
                if t == "|":
                    cells.append([])
                else:
                    cells[-1].append(t)
            if not ranks and len(cells) > 1 and re.search(r"\( *\d* *\)", joined) and not re.match(r"\d{4} ", joined):
                digits = [re.sub(r"\D", "", "".join(c)) for c in cells[1:]]
                ranks = [int(d) if d else None for d in digits]
                continue
            if re.match(r"SECTION \d{4}\b", joined):
                section, item, in_table = text[1], None, True
                out.sections.setdefault(section, " ".join(t for t in text[2:] if t != "|"))
                continue
            if joined.startswith("ITEM DESCRIPTION"):
                in_table = True
                continue
            if set(joined) <= RULE or joined.startswith("LINE NO / ITEM CODE"):
                continue
            values = [[t for t in c if MONEY.fullmatch(t)] for c in cells[1:]]
            if not in_table:
                if any(re.search(r"\.\d{5}$", t) for v in values for t in v):
                    out.unread.append((page_no, joined))
                continue
            left = cells[0]
            if len(left) >= 3 and LINE_NO.fullmatch(left[0]):
                lump = left[-1] in ("LUMP", "LS")
                printed = "" if left[-1] == "LUMP" and not re.fullmatch(r"-?[\d,]*\.\d+", left[-2]) else left[-2]
                extra = left[2:-1] if not printed else left[2:-2]
                if printed and not re.fullmatch(r"-?[\d,]*\.\d+", printed):
                    out.unread.append((page_no, joined))
                    continue
                item = {"section": section, "line": left[0], "item": left[1], "alt": " ".join(extra), "description": "",
                        "unit": left[-1], "quantity_printed": printed, "lump_sum": lump}
                if printed:
                    out.printed[printed] += 1
                first = len(out.rows)
                for rank, v in zip(ranks, values):
                    if rank and len(v) == 2:
                        out.printed.update(v)
                        add_row(out, item, rank, v[0], v[1], page_no)
                    elif rank or v:
                        out.unread.append((page_no, joined))
            elif "TOTALS" in left:
                for rank, v in zip(ranks, values):
                    if rank and v and left[0] == "SECTION":
                        out.section_totals.append((section, rank, v[-1]))
                        out.printed[v[-1]] += 1
                    elif rank and left[0] == "SECTION":
                        out.section_totals.append((section, rank, ""))      # ODOT leaves a zero total blank
                    elif rank and v:
                        out.contract_totals.append((rank, v[-1]))
                        out.printed[v[-1]] += 1
                    elif v and set(v) == {"0.00"}:
                        out.printed["0.00"] += 1            # an empty bidder column can carry a zero total
                    elif v:
                        out.unread.append((page_no, joined))
                item = None
            elif any(values):
                out.unread.append((page_no, joined))
            elif item and left:
                item["description"] = " ".join([item["description"], *left]).strip()
                for row in out.rows[first:]:
                    row["description"] = item["description"]
            elif left:
                out.unread.append((page_no, joined))


# ---- our numbers, beside ODOT's text ----

def opened(tab):
    """The bid opening printed on page 1, as a date, or None."""
    text = tab.facts.get("opened_printed", "")
    for form in ("%B %d, %Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            pass
    return None


def with_numbers(tab):
    """Add quantity, unit_price and amount to every row. A lump sum with no printed quantity counts as 1."""
    for r in tab.rows:
        r["quantity"] = number(r["quantity_printed"]) if r["quantity_printed"] else Decimal(1)
        r["unit_price"], r["amount"] = number(r["price_printed"]), number(r["amount_printed"])
    return tab.rows


# ---- the yearly spreadsheets ----

SHEET = {"BID DATE": "opened", "CONTRACT NO.": "contract", "REGION": "region", "PROJECT NAME": "project", "ITEM NO.": "item",
         "ITEM DESCRIPTION": "description", "UNITS": "unit", "QUANTITY": "quantity",
         "CALCULATED UNIT PRICE": "unit_price", "EXTENDED AMT.": "amount", "VENDOR RANKING": "rank"}


def excel_day(text):
    return date.fromordinal(date(1899, 12, 30).toordinal() + int(float(text)))


def read_sheet(cells, index):
    """[{column: stored text}] for every row of the named table, with ODOT's own headings as keys, plus its row number."""
    first, last = (re.fullmatch(r"([A-Z]+)(\d+)", x) for x in index["range"].split(":"))
    rows, sheets = {}, set()
    heads = {c["sheet"] for c in cells if c["row"] == first[2] and c["stored"].strip() == "VENDOR RANKING"}
    if len(heads) != 1:
        raise ParseError(f"{index['file']}: the table's sheet isn't clear: {sorted(heads)}")
    sheet = heads.pop()
    for c in cells:
        if c["sheet"] == sheet and int(first[2]) <= int(c["row"]) <= int(last[2]):
            rows.setdefault(int(c["row"]), {})[c["column"]] = c["stored"]
    names = {column: text.strip() for column, text in rows.pop(int(first[2])).items()}
    missing = set(SHEET) - set(names.values())
    if missing:
        raise ParseError(f"{index['file']} has no column {sorted(missing)}")
    return [{name: row.get(column, "") for column, name in names.items()} | {"row": n} for n, row in sorted(rows.items())]


def sheet_row(raw, file):
    """One spreadsheet row with our types. Excel's tiny errors are rounded off: quantity to 3 places, money to the cent."""
    r = {ours: raw[theirs].strip() for theirs, ours in SHEET.items()}
    received = {f"{k}_received": r[k] for k in ("opened", "quantity", "amount")} | {"unit_price_received": r.pop("unit_price")}
    return r | received | dict(opened=excel_day(r["opened"]), contract=re.sub(r"\.0$", "", r["contract"]), raw_file=file,
                    raw_row=raw["row"], quantity=Decimal(r["quantity"]).quantize(Decimal("0.001")),
                    amount=Decimal(r["amount"]).quantize(CENT), rank=int(float(r["rank"])) if r["rank"] else None)


def stem(file):
    return Path(file).stem.split("__")[0]
