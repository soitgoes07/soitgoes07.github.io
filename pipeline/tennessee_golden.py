"""Draft Tennessee's two golden contracts for the owner to check against TDOT's PDFs.

Run from the repository root:  python -m pipeline.tennessee_golden

The draft is read with a separate PDF library (pypdfium2), one character at a time, and with separate rules: a price or an
amount is told apart by the column it sits in, not by its number of decimals. So a mistake in the pipeline's reader can't
hide here. The draft counts only once the owner has compared all of it with the PDFs and "confirmed_by_owner" is filled in.
A value already in a golden file is never changed. Each contract also gets an Excel sheet laid out like the PDF.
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
from pipeline.save_tennessee import folder_of
from pipeline.washington_golden import pieces, plain

GOLDEN = Path("tests/golden/tennessee")
SHEETS = Path("data/checks/tennessee")
CHOSEN = {"CNZ289": ("2025-12-05", "project numbers and a bidder's name that differ in layout or spelling between the documents"),
          "CNZ317": ("2025-12-05", "three bidders and a set of alternates")}
MIDDLE = 530            # points from the left edge: unit prices end before it, amounts after it
MONEY, PRICE = "#,##0.00", "#,##0.0000"


def rows_of(page):
    """[[text of the row, [(piece, right edge)]]] from the top. This library's own lines tell us where the spaces go."""
    lines = [" ".join(line.split()) for line in page.get_textpage().get_text_range().splitlines()]
    spaced = {line.replace(" ", ""): line for text in lines for line in (text.split(" $")[0], text)}
    out = []
    for row in pieces(page):
        text = " ".join(p[0] for p in row)
        out.append((spaced.get(text.replace(" ", ""), text), [(spaced.get(p[0].replace(" ", ""), p[0]), p[2]) for p in row]))
    return out


def summary(path, contract, stop):
    """The contract's pages in the Summary of Bids: from its cover page to the next contract's."""
    doc = pypdfium2.PdfDocument(path)
    try:
        starts = [n for n in range(len(doc)) if "SUMMARY OF BIDS" in doc[n].get_textpage().get_text_range()]
        first = next(n for n in starts if f"Contract No. {contract} " in " ".join(doc[n].get_textpage().get_text_range().split()))
        last = next((n for n in starts if n > first), len(doc))
        pages = [(n + 1, rows_of(doc[n])) for n in range(first, last)]
    finally:
        doc.close()
    cover = [text for text, _ in pages[0][1]][4:-1]
    at = next(i for i, t in enumerate(cover) if "Contract No." in t)
    end, start = cover.index("TOTAL CONTRACT"), next(i for i, t in enumerate(cover) if i > at and " " in t)
    heading = " ".join(cover[:at + 1])
    about = {"counties": heading.split(" (Contract")[0], "call": re.search(r"Call (\d+)", heading)[1], "project": "".join(cover[at + 1:start])}
    rest = cover[start:end]
    length = next(i for i, t in enumerate(rest) if t.startswith("PROJECT LENGTH"))
    about |= {"description": " ".join(rest[:length]), "length": rest[length].split(" - ", 1)[1], "completion": rest[length + 1].split(" - ", 1)[1]}
    totals = {p[0][0]: plain(p[-1][0]) for _, p in pages[0][1] if len(p) == 2 and p[-1][0].startswith("$")}

    items, subtotals, final, category, item, where = {}, [], {}, None, None, "items"
    for number, rows in pages[1:]:
        for text, parts in rows:
            money = [(p, right) for p, right in parts if p.startswith("$")]
            if text.startswith(("CONTRACT ", "UNIT PRICE", "PAGE ")):
                continue
            if text == "TOTAL CONTRACT":
                where = "final"
            elif text.startswith("SUB-TOTAL "):
                where = "subtotals"
                subtotals.append({"category": text.removeprefix("SUB-TOTAL "), "page": number, "amounts": {}})
            elif text.endswith(" CATEGORY"):
                where, category = "items", text.removesuffix(" CATEGORY")
            elif money and where != "items":
                if len(money) != 1:
                    stop(number, text)
                (final if where == "final" else subtotals[-1]["amounts"])[parts[0][0]] = plain(money[0][0])
            elif money:
                if len(money) != 2 or not money[0][1] < MIDDLE < money[1][1] or parts[0][0] not in totals:
                    stop(number, text)
                item["prices"][parts[0][0]], item["amounts"][parts[0][0]] = plain(money[0][0]), plain(money[1][0])
            elif where == "items" and re.match(r"\d{3}\w*-", text):
                code, name = text.split(" ", 1)
                item = items[str(len(items) + 1)] = {"page": number, "category": category, "item": code, "name": name, "quantity": None,
                                                     "unit": None, "prices": {}, "amounts": {}}
            elif where == "items" and item and item["quantity"] is None and (m := re.fullmatch(r"([\d,]+\.\d{3}) ?(\S+)", text)):
                item["quantity"], item["unit"] = plain(m[1]), m[2]
            elif where == "items" and item and item["quantity"] is None:
                item["name"] += " " + text
            elif text not in totals:                    # a bidder's name alone: an alternate it didn't choose
                stop(number, text)
    if final != totals:
        stop(pages[-1][0], "the last page's totals differ from the cover page's")
    return about | {"pages": [pages[0][0], pages[-1][0]]}, totals, items, subtotals


def call_block(path, contract):
    """(PDF page, [(name, [amounts])]) for one contract in Apparent Bid Results or Contract Awards."""
    doc = pypdfium2.PdfDocument(path)
    try:
        for n, page in enumerate(doc, 1):
            rows = [[p[0] for p in row] for row in pieces(page)]
            at = next((i for i, r in enumerate(rows) if r[0] == "Call" and contract in r), None)
            if at is None:
                continue
            end = next((i for i, r in enumerate(rows) if i > at and (r[0] == "Call" or "Letting" in r[0])), len(rows))     # the last call is followed by the letting's totals
            texts = rows_of(page)
            return n, [(texts[i][1][0][0], [plain(v) for v in rows[i][1:]]) for i in range(at, end) if rows[i][-1].startswith("$") and len(rows[i]) > 1]
    finally:
        doc.close()
    raise SystemExit(f"{contract} isn't in {path.name}")


def draft(contract, letting, why, raw=RAW):
    def stop(page, text):
        raise SystemExit(f"{contract} page {page}: {text}")

    folder = raw / folder_of(letting)
    about, totals, items, subtotals = summary(folder / "summary_of_bids.pdf", contract, stop)
    page, results = call_block(folder / "apparent_bid_results.pdf", contract)
    award_page, award = call_block(folder / "contract_awards.pdf", contract)
    if len(award) != 1 or len(award[0][1]) != 2:
        stop(award_page, "expected one winner with a total and an estimate")
    return {"contract": contract, "letting": letting, "why": why, "source": "drafted with pypdfium2, not the pipeline's reader",
            "confirmed_by_owner": None, "about": about, "totals": totals, "items": items, "subtotals": subtotals,
            "results": {"page": page, "totals": {name: v[0] for name, v in results}},
            "award": {"page": award_page, "name": award[0][0], "total": award[0][1][0], "estimate": award[0][1][1]}}


# ---- the sheet the owner checks ----

HEAD, TOTAL, ASK = (PatternFill("solid", fgColor=c) for c in ("D9E2EC", "EEF2F6", "FFF4CC"))
FIXED = ["PDF page", "Line", "Item", "Item name", "Unit", "matches the PDF? (you fill in)", "Quantity"]


def workbook(golden):
    """One sheet in the PDFs' order. Sums are stored as values, because file previews show formulas as 0."""
    book = Workbook()
    ws = book.active
    ws.title = golden["contract"]
    bidders, a = list(golden["totals"]), golden["about"]
    at = {b: len(FIXED) + 1 + 2 * n for n, b in enumerate(bidders)}

    def row(values, fill=None, bold=False, ask=False):
        ws.append(values)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=bold)
            if fill:
                cell.fill = fill
        if ask:
            ws.cell(ws.max_row, 6).fill = ASK
        return ws.max_row

    def totals(label, values, page=None, ask=False):
        n = row([page, None, None, label], TOTAL, True, ask)
        for b, value in values.items():
            cell = ws.cell(n, at[b] + 1, float(value))
            cell.number_format, cell.fill, cell.font = MONEY, TOTAL, Font(bold=True)

    row([f"Contract {golden['contract']}, letting of {golden['letting']}. Compare with the three PDFs in data/raw/{folder_of(golden['letting'])}/. "
         "Yellow cells are yours to fill in."], bold=True)
    row([f"1. summary_of_bids.pdf, PDF pages {a['pages'][0]} to {a['pages'][1]} (the numbers printed at the bottom of each page restart for every contract)"],
        HEAD, True)
    for label in ("call", "counties", "project", "description", "length", "completion"):
        row([a["pages"][0], None, label, a[label]], ask=True)
    n = row([*FIXED, *(v for b in bidders for v in (f"{b}: unit price", "amount"))], HEAD, True)
    for cell in ws[n]:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    category = None
    for key, i in golden["items"].items():
        if i["category"] != category:
            category = i["category"]
            row([None, None, None, f"{category} CATEGORY"], HEAD, True)
        n = row([i["page"], int(key), i["item"], i["name"], i["unit"], None, float(i["quantity"]),
                 *(float(i[k][b]) if b in i[k] else "not priced" if k == "prices" else None for b in bidders for k in ("prices", "amounts"))], ask=True)
        ws.cell(n, 7).number_format = "#,##0.000"
        for b in bidders:
            ws.cell(n, at[b]).number_format, ws.cell(n, at[b] + 1).number_format = PRICE, MONEY
    for s in golden["subtotals"]:
        totals(f"SUB-TOTAL {s['category']}, printed", s["amounts"], s["page"], ask=True)
    sums = {b: sum(Decimal(i["amounts"].get(b, "0")) for i in golden["items"].values()) for b in bidders}
    totals("TOTAL CONTRACT, printed", golden["totals"], a["pages"][1], ask=True)
    totals("Sum of the lines", sums)
    totals("Difference (should be 0)", {b: Decimal(golden["totals"][b]) - sums[b] for b in bidders})
    r, w = golden["results"], golden["award"]
    row([f"2. apparent_bid_results.pdf, PDF page {r['page']}"], HEAD, True)
    for name, total in r["totals"].items():
        ws.cell(row([r["page"], None, None, name, None, None, float(total)], ask=True), 7).number_format = MONEY
    row([f"3. contract_awards.pdf, PDF page {w['page']}"], HEAD, True)
    for label, value in ((f"Winner: {w['name']}", w["total"]), ("Estimate", w["estimate"])):
        ws.cell(row([w["page"], None, None, label, None, None, float(value)], ask=True), 7).number_format = MONEY
    for column, width in enumerate([9, 6, 13, 62, 8, 16, 16] + [16] * (2 * len(bidders)), 1):
        ws.column_dimensions[letter(column)].width = width
    ws.freeze_panes = "E2"
    return book


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    SHEETS.mkdir(parents=True, exist_ok=True)
    for contract, (letting, why) in CHOSEN.items():
        path, new = GOLDEN / f"{contract}.json", draft(contract, letting, why)
        old = json.loads(path.read_text()) if path.exists() else None
        golden = add_fields(old, new) if old else new
        if golden == old:
            print(f"{path} already has every field; not changed")
        else:
            path.write_text(json.dumps(golden, indent=1) + "\n")
        workbook(golden).save(SHEETS / f"golden_{contract}.xlsx")
        print(f"wrote {SHEETS / f'golden_{contract}.xlsx'}: {len(golden['items'])} items, {len(golden['totals'])} bidders")


if __name__ == "__main__":
    main()
