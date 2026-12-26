"""Draft Washington's two golden contracts for the owner to check against WSDOT's PDFs.

Run from the repository root:  python -m pipeline.washington_golden

The draft is read with a separate PDF library (pypdfium2), one character at a time, and with separate rules: a number belongs
to the heading its middle falls under. The pipeline uses another library and the numbers' right edges, so a mistake in one
can't hide in the other. The draft counts only once the owner has compared all of it with the PDF and "confirmed_by_owner" is
filled in. A value already in a golden file is never changed. Each contract also gets an Excel sheet laid out like the PDF.
"""
import json
import re
from decimal import Decimal
from pathlib import Path

import pypdfium2
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as letter

from pipeline.oregon_golden import add_fields
from pipeline.preserve_oregon import RAW

GOLDEN = Path("tests/golden/washington")
SHEETS = Path("data/checks/washington")
CHOSEN = {
    "XE3685": ("washington/tabulations/2026-01/Contracts-bidtabulation-25X091.pdf", "the current report layout; three bidders, one marked rejected"),
    "XE3589": ("washington/tabulations/2025-02/Contracts-bidtabulation-21W031.pdf",
               "the older sideways layout; four bidders over two sets of pages, one marked rejected; also in a bid history")}
ROW, GAP, SPACE = 3, 8, 2.4     # points: characters this close in height share a row; a wider gap starts a new piece, and
                                # so does a space after a number, because an amount and its difference can nearly touch
MONEY, PRICE = "#,##0.00", "#,##0.00##"
AMOUNT = re.compile(r"\(?-?\$?-?(?:\d[\d,]*)?(?:\.\d+)?\)?")


def pieces(page, cuts=()):
    """[[(text, left, right), ...], ...]: the page's text in rows from the top, split where there's a wide gap and at `cuts`."""
    text, turned, rows = page.get_textpage(), page.get_rotation() in (90, 270), []
    for i in range(text.count_chars()):
        c, box = text.get_text_range(i, 1), text.get_charbox(i, loose=True)
        if not c.strip():
            continue
        left, right, height = (box[1], box[3], (box[0] + box[2]) / 2) if turned else (box[0], box[2], -(box[1] + box[3]) / 2)
        row = next((r for r in rows if abs(r[0] - height) <= ROW), None)
        if row is None:
            rows.append(row := [height, []])
        row[1].append((left, right, c))
    out = []
    for _, chars in sorted(rows, key=lambda r: r[0]):
        row, last = [], None
        for left, right, c in sorted(chars):
            if last is None or left - last > GAP or left - last > SPACE and (
                    AMOUNT.fullmatch(row[-1][0]) or any(last <= cut <= left + 5 for cut in cuts)):
                row.append([c, left, right])
            else:
                row[-1] = [row[-1][0] + (" " if left - last > SPACE else "") + c, row[-1][1], right]
            last = right
        out.append(row)
    return out


def plain(text):
    value = Decimal(re.sub(r"[$,()-]", "", text))
    return str(-value if "-" in text or "(" in text else value)


def draft(contract, file, why, raw=RAW):
    bidders, items, about, totals, rejected = {}, {}, {}, {}, set()

    def stop(page, why):
        raise SystemExit(f"{contract} page {page}: {why}")

    def once(where, key, value, page):
        if where.setdefault(key, value) != value:
            stop(page, f"two values for {key}: {where[key]!r} and {value!r}")

    doc = pypdfium2.PdfDocument(raw / file)
    section = None
    for n, page in enumerate(doc, 1):
        rows = pieces(page)
        if not rows:
            continue
        names = next(i for i, r in enumerate(rows) if any("BIDDER" in p[0] for p in r))
        heads = next(i for i, r in enumerate(rows) if sum(p[0].startswith("PRICE PER UNIT/") for p in r) > 1)
        ranks = [1 if m[1] == "LOW" else int(m[1][:-2]) for p in rows[names] for m in re.finditer(r"(LOW|\d+(?:ST|ND|RD|TH)) BIDDER", p[0])]
        price = [p[1] for p in rows[heads] if p[0].startswith("PRICE PER UNIT/")]
        difference = [p[1] for p in rows[heads] if p[0].startswith("% DIFF./")][:len(ranks)]
        columns = [0, *ranks]
        edges = [(price[0], price[1]), *zip(price[1:], difference)][:len(columns)]
        unit = next(p[1] for r in rows[heads - 1:heads + 2] for p in r if p[0] == "UNIT" or p[0].endswith(" UNIT") and p[1] > 100)
        for r in rows[:heads]:
            line = "  ".join(p[0] for p in r)
            for key, pattern in (("contract", r"CONTRACT NO *: *0*(\S+)"), ("job", r"JOB NO *: *(\S+)"), ("opened", r"OPENED ON *: *(\w+ +\d+ +\d+)"),
                                 ("awarded", r"AWARDED ON *: *(\w+ +\d+ +\d+)"), ("counties", r"COUNTY\(S\) *: *(.*?)(?=  |$)")):
                if m := re.search(pattern, line):
                    once(about, key, m[1], n)
        starts = [p[1] for p in rows[names] if p[0].startswith("---")][::1 if any("BIDDER" in p[0] and "---" in p[0] for p in rows[names]) else 2]
        first = next(r for r in pieces(page, starts)[names + 1:heads] if any(p[1] >= starts[0] - 5 for p in r))
        ids = re.findall(r"CONTRACTOR NUMBER ?: *(\d+)", " ".join(p[0] for r in rows[:heads] for p in r))
        firms = [" ".join(p[0] for p in first if a - 5 <= p[1] < b - 5) for a, b in zip(starts, [*starts[1:], 9999])][:len(ranks)]
        if not all(firms) or not len(firms) == len(ids) == len(ranks) or len(edges) != len(columns):
            stop(n, f"names {firms}, numbers {ids}, ranks {ranks}")
        for rank, name, number in zip(ranks, firms, ids):
            once(bidders, str(rank), {"name": name, "contractor_number": number}, n)

        def under(row):
            """{column: number} for the numbers whose middle is under a price heading. Differences and percentages are left out."""
            found = {}
            for text, left, right in row:
                if "%" in text or not AMOUNT.fullmatch(text) or not re.search(r"\d", text):
                    continue
                for column, (a, b) in zip(columns, edges):
                    if a - 5 <= (left + right) / 2 < b - 5:
                        if column in found:
                            stop(n, f"two numbers in one column: {row}")
                        found[column] = plain(text)
            return found

        item, start = None, next(i for i in range(heads, heads + 3) if any("TOTAL AMOUNT" in p[0] for p in rows[i])) + 1
        for row in rows[start:]:
            line = " ".join(p[0] for p in row)
            if m := re.fullmatch(r"(\d{1,3}) (.+)", line) if row[0][1] < unit - 100 and not under(row) else None:
                item = items.setdefault(m[1], {"name": m[2], "page": n, "section": section, "prices": {}, "amounts": {}})
                if not item["name"].startswith(m[2]):
                    stop(n, f"item {m[1]} has two names")
                fresh = not item["amounts"]                 # the item is listed again beside the next three bidders
                priced = False
            elif "TOTAL" in line:
                item = None
                if line.startswith("CONTRACT TOTAL"):
                    for column, value in under(row).items():
                        once(totals, str(column), value, n)
            elif found := re.findall(r"(LOW|\d+)(?:ST|ND|RD|TH)? BIDDER REJECTED", line):
                rejected |= {"1" if f == "LOW" else f for f in found}
            elif re.match(r"NOTE ?: ALL BIDS REJECTED", line):
                rejected |= {str(r) for r in ranks}
            elif line.startswith("BID PROPOSAL REJECTED"):          # printed under the bidder it's about
                rejected.add(str(ranks[min(range(len(ranks)), key=lambda k: abs(starts[k] - row[0][1]))]))
            elif item is not None and not under(row) and row[-1][1] < unit - 15:
                if fresh:
                    item["name"] += " " + line                      # a name over two lines
            elif item is None:
                if under(row) or re.search(r"REJECT", line):
                    stop(n, f"can't place {line!r}")
                section = line
            elif not priced:
                left = [p for p in row if p[1] < unit + 25]
                if not left or not re.fullmatch(r"[A-Z./]+", left[-1][0]) or len(left) > 2:
                    stop(n, f"no unit in {line!r}")
                once(item, "unit", left[-1][0], n)
                once(item, "quantity", plain(left[0][0]) if len(left) == 2 else "", n)
                priced = True
                if item["quantity"]:
                    for column, value in under(row).items():
                        once(item["prices"], str(column), value, n)
            else:
                for column, value in under(row).items():
                    once(item["amounts"], str(column), value, n)
                item = None
    doc.close()
    if missing := {"contract", "job", "opened", "counties"} - set(about):
        stop("any", f"no {sorted(missing)} in the heading")
    every = {"0", *bidders}
    bad = [k for k, i in items.items() if set(i["amounts"]) != every or i["quantity"] and set(i["prices"]) != every]
    if bad or set(totals) != every or list(items) != [str(k) for k in range(1, len(items) + 1)]:
        stop("any", f"incomplete items {bad}, totals {sorted(totals)}, bidders {sorted(bidders)}")
    return {"contract": contract, "file": file, "chosen_because": why, "confirmed_by_owner": None,
            "source": "drafted from WSDOT's PDF with a second reader; column 0 is the engineer's estimate",
            "about": about, "bidders": bidders, "rejected": sorted(rejected), "items": items, "totals": totals}


# ---- the sheet the owner checks ----

HEAD, TOTAL, ASK, REJECTED = (PatternFill("solid", fgColor=c) for c in ("D9E2EC", "EEF2F6", "FFF4CC", "F8D7DA"))
FIXED = ["PDF page", "Item", "Item name", "Unit", "Quantity", "Row matches the PDF? (you fill in)"]


def workbook(golden):
    """One sheet in the PDF's order. Sums are stored as values, because file previews show formulas as 0."""
    book = Workbook()
    ws = book.active
    ws.title = golden["contract"]
    columns = ["0", *golden["bidders"]]                     # in the PDF's order
    at = {c: len(FIXED) + 1 + 2 * n for n, c in enumerate(columns)}

    def row(values, fill=None, bold=False):
        ws.append(values)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=bold)
            if fill:
                cell.fill = fill
        return ws.max_row

    def totals(label, values, ask=False):
        n = row([None, None, label], TOTAL, True)
        for c, value in values.items():
            cell = ws.cell(n, at[c] + 1, float(value))
            cell.number_format, cell.fill, cell.font = MONEY, TOTAL, Font(bold=True)
        if ask:
            ws.cell(n, 6).fill = ASK

    a = golden["about"]
    row([f"Contract {golden['contract']}, job {a['job']}: compare with {Path(golden['file']).name}. Yellow cells are yours to fill in."], bold=True)
    n = row([f"Bids opened {a['opened']}; awarded {a.get('awarded', 'no date printed')}; {a['counties']}. A whole-line price has no quantity or unit "
             "price. Bidders in red are marked REJECTED. A page holds three bidders; for any others the items start again on later pages."])
    ws.cell(n, 6).fill = ASK
    names = {"0": "Engineer's estimate"} | {c: f"Bidder {c}: {b['name']} (no. {b['contractor_number']})" for c, b in golden["bidders"].items()}
    n = row([*FIXED, *(v for c in columns for v in (f"{names[c]}: unit price", "amount"))], HEAD, True)
    for cell in ws[n]:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for c in golden["rejected"]:
        ws.cell(n, at[c]).fill = ws.cell(n, at[c] + 1).fill = REJECTED
    n = row([None, None, "Bidder names, contractor numbers and rejections above"])
    ws.cell(n, 6).fill = ASK
    section = None
    for key, i in golden["items"].items():
        if i["section"] != section:
            section = i["section"]
            row([None, None, section], HEAD, True)
        n = row([i["page"], int(key), i["name"], i["unit"], float(i["quantity"]) if i["quantity"] else None, None,
                 *(float(v) if v else None for c in columns for v in (i["prices"].get(c), i["amounts"][c]))])
        ws.cell(n, 5).number_format, ws.cell(n, 6).fill = "#,##0.00##", ASK
        for c in columns:
            ws.cell(n, at[c]).number_format, ws.cell(n, at[c] + 1).number_format = PRICE, MONEY
    sums = {c: sum(Decimal(i["amounts"][c]) for i in golden["items"].values()) for c in columns}
    totals("Contract total printed by WSDOT", golden["totals"], ask=True)
    totals("Sum of the lines", sums)
    totals("Difference (should be 0)", {c: Decimal(golden["totals"][c]) - sums[c] for c in columns})
    for column, width in enumerate([7, 6, 56, 8, 12, 16] + [16] * (2 * len(columns)), 1):
        ws.column_dimensions[letter(column)].width = width
    ws.freeze_panes = "D4"
    return book


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)
    for contract, (file, why) in CHOSEN.items():
        path, new = GOLDEN / f"{contract}.json", draft(contract, file, why)
        old = json.loads(path.read_text()) if path.exists() else None
        golden = add_fields(old, new) if old else new
        if golden == old:
            print(f"{path} already has every field; not changed")
        else:
            path.write_text(json.dumps(golden, indent=1) + "\n")
        workbook(golden).save(SHEETS / f"golden_{contract}.xlsx")
        print(f"wrote {SHEETS / f'golden_{contract}.xlsx'}: {len(golden['items'])} items, {len(golden['bidders'])} bidders")


if __name__ == "__main__":
    main()
