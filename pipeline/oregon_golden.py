"""Draft Oregon's two golden contracts for the owner to check against ODOT's PDFs.

Run from the repository root:  python -m pipeline.oregon_golden

The draft is read with a separate PDF library (pypdfium2) and separate rules, not with the pipeline's own reader, so a
mistake there can't hide in it. It counts only once the owner has compared all of it with the PDF and "confirmed_by_owner"
is filled in. A value already in a golden file is never changed: a new draft may only add fields the file doesn't have.
Each contract also gets an Excel sheet laid out like the PDF, with each contractor's totals under their own column.
"""
import json
import re
from decimal import Decimal
from pathlib import Path

import pypdfium2
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as letter

from pipeline.preserve_oregon import RAW

GOLDEN = Path("tests/golden/oregon")
SHEETS = Path("data/checks/oregon")
CHOSEN = {"15602": "2025, current layout; one of the disputed contracts", "14906": "2016, older layout"}
PRICES = r"(-?[\d,]*\.\d{5}) *(-?[\d,]*\.\d{2})(?!\d)"
ABOUT = {"confirmed_by_owner", "checked_by_owner", "source"}        # notes about the file, not values from the PDF
TO_CHECK = "name and unit match the PDF? (you fill in)"
MONEY = "#,##0.00"


def text_lines(path):
    doc = pypdfium2.PdfDocument(path)
    try:
        return [(n, " ".join(line.split())) for n, page in enumerate(doc, 1)
                for line in page.get_textpage().get_text_range().splitlines()]
    finally:
        doc.close()


def plain(text):
    return str(Decimal(text.replace(",", "")))


def draft(contract, why, raw=RAW):
    """In this library's text an item's code, quantity and prices follow each other, on one line or on several.

    2016 layout: the unit follows the quantity, and the name comes on the lines after the prices.
    Current layout: the name comes before the quantity, and the unit is on the line after it.
    """
    bidders, items, sections, contract_totals = {}, {}, {}, {}
    ranks, item, seen, last_page, section, title, words = [], None, None, 0, None, None, []

    def stop(page, why):
        raise SystemExit(f"{contract} page {page}: {why}")

    def once(where, key, value, page):
        if where.setdefault(key, value) != value:
            stop(page, f"two values for {key}: {where[key]!r} and {value!r}")

    def totals(where, line, page):
        found = re.findall(r"\$ *([\d,]+\.\d\d)", line)
        if len(found) != len(ranks):
            stop(page, f"{len(found)} totals for ranks {ranks}")
        for rank, value in zip(ranks, found):
            once(where, rank, plain(value), page)

    named = None                                            # the 2016 item whose name is being read
    for page, line in text_lines(raw / f"oregon/tabulations/{contract}.pdf"):
        if named and not re.fullmatch(r"[^|]*[^| ][^|]* \|[ |]*", line):
            once(named, "name", " ".join(words), page)
            named = None
        if page != last_page:
            ranks, item, last_page, title = [], None, page, None
        if named:
            words.append(line.split(" |")[0])
            continue
        if m := re.match(r"(\d+) (?:(\S*\d{5,}) )?(.+?) \$ *([\d,]+\.\d\d) ?[\d.,]+%", line):
            bidders[m[1]] = {"bidder_id": m[2] or "", "name": m[3], "total": plain(m[4])}
            continue
        if found := re.findall(r"^\((\d+)\) \S|\|\( *(\d+) *\)", line):
            ranks += [a or b for a, b in found]
            continue
        if re.match(r"section totals", line, re.I):
            totals(sections[section]["totals"], line, page)
            continue
        if re.match(r"contract (item )?totals", line, re.I):
            totals(contract_totals, line, page)
            continue
        if m := re.match(r"(\d{4}) (\d{4}-[0-9A-Z]{7}[A-Z])\b", line):
            item = items.setdefault(m[1], {"item": m[2], "quantity": None, "page": page, "bids": {}})
            once(item, "section", section, page)
            line, seen, words = line[m.end():].strip(), None, []
        elif item is None:
            if m := re.match(r"SECTION:? (\d{4}) (.+)", line):
                section, title = m[1], None
                once(sections.setdefault(section, {"totals": {}}), "title", m[2], page)
            elif m := re.match(r"(\d{4}) (\D.+)", line):     # a title over several lines, closed by "SECTION:"
                section, title = m[1], [m[2]]
            elif title and line == "SECTION:":
                once(sections.setdefault(section, {"totals": {}}), "title", " ".join(title), page)
                title = None
            elif title:
                title.append(line)
        if item is None:
            continue
        if m := re.match(r"LUMP\b|\(?[\d,]*\.\d{3}\)?(?!\d)", line):
            seen = m[0]
            if item["quantity"] not in (None, seen):
                stop(page, f"two quantities for one line, {seen} and {item['quantity']}")
            item["quantity"] = seen
            if words:
                once(item, "name", " ".join(words), page)
            if seen == "LUMP":
                once(item, "unit", "LUMP", page)
            elif unit := re.match(r" ([A-Z]+)\b", line[m.end():]):
                once(item, "unit", unit[1], page)
        elif seen and re.fullmatch(r"[A-Z]+", line):
            once(item, "unit", line, page)
        elif line and not seen:
            words.append(line)
        if pairs := re.findall(PRICES, line):
            if len(pairs) != len(ranks) or not seen or set(ranks) & set(item["bids"]):
                stop(page, f"can't draft from {line!r} with ranks {ranks}")
            item["bids"] |= {rank: [plain(p), plain(a)] for rank, (p, a) in zip(ranks, pairs)}
            if "name" not in item:
                named, words = item, []
            item = None
    unnamed = [key for key, i in items.items() if not i.get("name") or not i.get("unit")]
    if unnamed or set(contract_totals) != set(bidders):
        stop("any", f"no name or unit for lines {unnamed}; contract totals for ranks {list(contract_totals)}")
    return {"contract": contract, "file": f"{contract}.pdf", "chosen_because": why, "confirmed_by_owner": None,
            "source": "drafted from ODOT's PDF with a second reader", "bidders": bidders, "items": items,
            "sections": sections, "contract_totals": contract_totals}


def add_fields(old, new, where=""):
    """The old file with the new draft's extra fields. Stops if a value already in the file would change or go."""
    out = dict(old)
    for key in old.keys() - new.keys() - ABOUT:
        raise SystemExit(f"{where}{key} is in the golden file but not in the new draft")
    for key, value in new.items():
        if key not in old:
            out[key] = value
        elif key in ABOUT:
            continue
        elif isinstance(value, dict) and isinstance(old[key], dict):
            out[key] = add_fields(old[key], value, f"{where}{key}: ")
        elif value != old[key]:
            raise SystemExit(f"{where}{key} would change from {old[key]!r} to {value!r}")
    return out


# ---- the sheet the owner checks ----

HEAD, TOTAL, ASK = (PatternFill("solid", fgColor=c) for c in ("D9E2EC", "EEF2F6", "FFF4CC"))
FIXED = ["PDF page", "Line", "Item", "Item name", "Unit", TO_CHECK, "Quantity"]


def workbook(golden):
    """One sheet in the PDF's order. Sums are stored as values, because file previews show formulas as 0."""
    book = Workbook()
    ws = book.active
    ws.title = golden["contract"]
    ranks = list(golden["bidders"])
    price = {rank: len(FIXED) + 1 + 2 * n for n, rank in enumerate(ranks)}

    def row(values, fill=None, bold=False):
        ws.append(values)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=bold)
            if fill:
                cell.fill = fill
        return ws.max_row

    def totals(label, cells, ask=False):
        n = row([None, None, None, label], TOTAL, True)
        for rank, value in cells.items():
            cell = ws.cell(n, price[rank] + 1, value)
            cell.number_format, cell.fill, cell.font = MONEY, TOTAL, Font(bold=True)
        if ask:
            ws.cell(n, 6).fill = ASK
        return n

    def block(name, printed, lines):
        """ODOT's printed total, our sum of the lines, and the difference, under each contractor's amounts."""
        sums = {r: sum(Decimal(i["bids"][r][1]) for i in lines) for r in ranks}
        totals(f"{name}: total printed by ODOT", {r: float(v) for r, v in printed.items()}, ask=True)
        totals(f"{name}: sum of the lines", {r: float(v) for r, v in sums.items()})
        totals(f"{name}: difference (should be 0)", {r: float(Decimal(printed[r]) - v) for r, v in sums.items()})

    row([f"Contract {golden['contract']}: compare with {golden['file']}. Yellow cells are yours to fill in; you've already checked the prices, quantities and total bids."], bold=True)
    head = [*FIXED, *(v for r in ranks for v in (f"({r}) {golden['bidders'][r]['name']}: unit price", "amount"))]
    n = row(head, HEAD, True)
    for cell in ws[n]:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for key, section in golden["sections"].items():
        row([f"Section {key}: {section['title']}"], HEAD, True)
        lines = {line: i for line, i in golden["items"].items() if i["section"] == key}
        for line, i in lines.items():
            n = row([i["page"], line, i["item"], i["name"], i["unit"], None, i["quantity"],
                     *(float(v) for r in ranks for v in i["bids"][r])])
            ws.cell(n, 6).fill = ASK
            for r in ranks:
                ws.cell(n, price[r]).number_format, ws.cell(n, price[r] + 1).number_format = "#,##0.00###", MONEY
        block(f"Section {key}", section["totals"], lines.values())
    row([])
    block("Whole contract", golden["contract_totals"], golden["items"].values())
    totals("Total bid on the PDF's first page", {r: float(b["total"]) for r, b in golden["bidders"].items()})
    for column, width in enumerate([7, 7, 16, 62, 8, 18, 12] + [15] * (2 * len(ranks)), 1):
        ws.column_dimensions[letter(column)].width = width
    ws.freeze_panes = "E3"
    return book


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)
    for contract, why in CHOSEN.items():
        path, new = GOLDEN / f"{contract}.json", draft(contract, why)
        old = json.loads(path.read_text()) if path.exists() else None
        golden = add_fields(old, new) if old else new
        if golden == old:
            print(f"{path} already has every field; not changed")
        else:
            path.write_text(json.dumps(golden, indent=1) + "\n")
        workbook(golden).save(SHEETS / f"golden_{contract}.xlsx")
        print(f"wrote {SHEETS / f'golden_{contract}.xlsx'}: {len(golden['items'])} lines, {len(golden['sections'])} sections, "
              f"{len(golden['bidders'])} bidders")


if __name__ == "__main__":
    main()
