"""Reading and checking Oregon tabulations, on small PDFs made here. The last tests use the real files, if present."""
import csv
import io
import json
import zipfile
from datetime import date, datetime
from decimal import Decimal

import openpyxl
import pandas as pd
import pytest
from openpyxl.worksheet.table import Table

from pipeline import check_tabulation as ct
from pipeline import checks_oregon as co
from pipeline import oregon_golden, oregon_log
from pipeline import parse_oregon as po
from pipeline import preserve_oregon as keep

SIZE, WIDE = 6, 3.6             # Courier: every letter is 0.6 of its size


def make_pdf(path, pages, size=(792, 612)):
    """pages: [[(x, y from the top, text, 'left' or 'right')]] in Courier."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    for i, page in enumerate(pages):
        stream = []
        for x, y, text, side in page:
            x = x - WIDE * len(text) if side == "right" else x
            text = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            stream.append(f"BT /F1 {SIZE} Tf {x:.2f} {size[1] - y:.2f} Td ({text}) Tj ET")
        body = "\n".join(stream)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
    out, where = b"%PDF-1.4\n", []
    for n, o in enumerate(objects, 1):
        where.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n".encode()
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{w:010} 00000 n \n".encode() for w in where)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    path.write_bytes(out)
    return path


PRICE, AMOUNT = (350, 500, 650), (420, 570, 720)
ITEMS = [("0001", "TEMPORARY FEATURES", [("0010", "0210-0100000A", "(1.000)", "LS", ["MOBILIZATION"], ("1,000.00000", "900.00000")),
                                         ("0020", "0222-0102000J", "120.500", "SQFT", ["TEMPORARY", "SIGNS 12.50 FT"], ("10.00000", "20.00000"))]),
         ("0002", "ROADWORK", [("0030", "0305-0100000K", "2,000.000", "CUYD", ["EXCAVATION"], ("1.50000", "2.25500"))])]


def amount(quantity, price):
    q, p = po.number(quantity), po.number(price)
    return (p if quantity.startswith("(") else p * q).quantize(Decimal("0.01"))


def current(change=None):
    """A two-bidder tabulation in the 2019 layout: cover, items, totals. `change` edits the pages before they're drawn."""
    total = [sum(amount(i[2], i[5][b]) for _, _, items in ITEMS for i in items) for b in (0, 1)]
    foot = (60, 540, "( ) indicates item is bid as Lump Sum Page 9", "left")
    top = [(330, 30, "Oregon Department of Transportation", "left"), (360, 40, "Tabulation of Bids", "left")]
    cover = [*top, (60, 60, "Call Order: 002", "left"), (300, 60, "Contract ID:15602", "left"), (500, 60, "Counties:LANE", "left"),
             (60, 72, "Letting Date: May 22,", "left"), (300, 72, "Region:1", "left"), (140, 82, "2025", "left"),
             (60, 94, "Project: OR99: MAIN ST", "left"), (650, 104, "Percent Of Low", "left"),
             (100, 114, "Rank", "left"), (250, 114, "Vendor ID/Name", "left"), (520, 114, "Total Bid", "left"), (670, 114, "Bid", "left")]
    for b, name in enumerate(("FIRST PAVING INC", "SECOND BUILDERS LLC")):
        cover += [(80, 130 + 14 * b, str(b + 1), "left"), (130, 130 + 14 * b, f"CV2000000{b}", "left"), (250, 130 + 14 * b, name, "left"),
                  (570, 130 + 14 * b, f"${total[b]:,}", "right"), (720, 130 + 14 * b, "100.00%", "right")]
    cover.append(foot)
    heads = [*top, (60, 60, "Line No / Item ID", "left"), (300, 60, "(1) FIRST PAVING", "left"), (450, 60, "(2) SECOND", "left"),
             (300, 68, "INC", "left"), (450, 68, "BUILDERS LLC", "left"), (60, 78, "Item Description", "left"),
             (190, 88, "Quantity and Units", "left")]
    for b in (0, 1):
        heads += [(PRICE[b], 88, "Unit Price", "right"), (AMOUNT[b], 88, "Ext Amount", "right")]
    body, y = [*heads], 104
    for section, title, items in ITEMS:
        body += [(60, y, f"SECTION: {section}", "left"), (180, y, title, "left"), (180, y + 8, "AND MORE", "left")]
        y += 20
        for line, item, quantity, unit, words, prices in items:
            body += [(62, y, line, "left"), (100, y, item, "left"), (270, y, quantity, "right")]
            for b in (0, 1):
                body += [(PRICE[b], y, prices[b], "right"), (AMOUNT[b], y, f"{amount(quantity, prices[b]):,}", "right")]
            body.append((245, y + 8, unit, "left"))
            for n, text in enumerate(words):
                body.append((62, y + 8 + 8 * n, text, "left"))
            y += 12 + 8 * len(words)
        body.append((180, y, "Section Totals:", "left"))
        body += [(AMOUNT[b], y, f"${sum(amount(i[2], i[5][b]) for i in items):,}", "right") for b in (0, 1)]
        y += 14
    body.append(foot)
    last = [*heads, (180, 104, "Contract Item Totals", "left"), *[(AMOUNT[b], 104, f"${total[b]:,}", "right") for b in (0, 1)], foot]
    pages = [cover, body, last]
    if change:
        change(pages)
    return pages


def older(change=None):
    """The same bids in the 2016 layout: one page of fixed-width text."""
    total = [sum(amount(i[2], i[5][b]) for _, _, items in ITEMS for i in items) for b in (0, 1)]
    text = ["OREGON DEPARTMENT OF TRANSPORTATION", "CALL ORDER : 001 CONTRACT ID : 15602 COUNTIES : LANE", "TABULATION OF BIDS", "LETTING DATE : 05/22/18 09:00 REGION : 2",
            "CONTRACT DESCRIPTION : OR99: MAIN ST              RURAL", "-" * 60, "RANK VENDOR NAME BID LOW BID", "-" * 60,
            f"1 FIRST PAVING INC $ {total[0]:,} 100.0000%", f"2 SECOND BUILDERS LLC $ {total[1]:,} 120.0000%", "=" * 60,
            "|( 1 ) |( 2 ) |( )", "|FIRST PAVING INC |SECOND BUILDERS LLC |", "LINE NO / ITEM CODE / ALT | | |",
            "ITEM DESCRIPTION QUANTITY | UNIT PRICE AMOUNT| UNIT PRICE AMOUNT| UNIT PRICE AMOUNT", "-" * 60]
    for section, title, items in ITEMS:
        text.append(f"SECTION {section} {title}")
        for line, item, quantity, unit, words, prices in items:
            q = "LUMP" if quantity.startswith("(") else f"{quantity.replace(',', '')} {unit}"
            text.append(f"{line} {item} {q} | " + "| ".join(
                f"{prices[b].replace(',', '')} {amount(quantity, prices[b])}" for b in (0, 1)) + "| ")
            text += [f"{w} | | |" for w in words]
        text.append("SECTION TOTALS | " + "| ".join(f"$ {sum(amount(i[2], i[5][b]) for i in items):,}" for b in (0, 1)) + "| $")
    text.append("CONTRACT TOTALS | " + "| ".join(f"$ {t:,}" for t in total) + "| $")
    if change:
        text = change(text)
    return [[(40, 30 + 9 * n, t, "left") for n, t in enumerate(text)]]


def load(path):
    table, facts = keep.read_pdf(path)
    tab = po.read(list(csv.DictReader(io.StringIO(table.decode()))), facts)
    po.with_numbers(tab)
    return tab


def check(tmp_path, pages, contract="15602"):
    path = make_pdf(tmp_path / "a.pdf", pages)
    tab = load(path)
    return tab, ct.problems(tab, contract, path)


def edit(old, new, page=1, count=1):
    """Change the text of the first `count` cells reading `old`."""
    def change(pages):
        found = [i for i, cell in enumerate(pages[page]) if cell[2] == old][:count]
        assert len(found) == count
        for i in found:
            x, y, _, side = pages[page][i]
            pages[page][i] = (x, y, new, side)
    return change


@pytest.mark.parametrize("make, opened, first", [(current, date(2025, 5, 22), "(1.000)"), (older, date(2018, 5, 22), "")])
def test_both_layouts_give_the_same_bids(tmp_path, make, opened, first):
    tab, wrong = check(tmp_path, make())
    assert wrong == {} and tab.unread == []
    assert po.opened(tab) == opened and tab.facts["project"] == "OR99: MAIN ST"
    assert [b["bidder"] for b in tab.bidders.values()] == ["FIRST PAVING INC", "SECOND BUILDERS LLC"]
    assert len(tab.rows) == 6
    a, b = tab.rows[0], tab.rows[3]
    assert (a["rank"], a["line"], a["item"], a["description"], a["lump_sum"], a["quantity"], a["amount"], a["quantity_printed"]) == (
        1, "0010", "0210-0100000A", "MOBILIZATION", True, Decimal(1), Decimal("1000"), first)
    assert (b["rank"], b["section"], b["description"], b["unit"], b["quantity"], b["unit_price"], b["amount"]) == (
        2, "0001", "TEMPORARY SIGNS 12.50 FT", "SQFT", Decimal("120.5"), Decimal(20), Decimal(2410))
    assert tab.sections["0001"].startswith("TEMPORARY FEATURES")


@pytest.mark.parametrize("change, fails", [
    (edit("120.500", "120.600"), ["Quantity x unit price = amount, within $0.01"]),
    (edit("20.00000", "21.00000"), ["Quantity x unit price = amount, within $0.01"]),
    (edit("1,205.00", "1,205.02"), ["Quantity x unit price = amount, within $0.01", "Items add up to each section total",
                                    "Items add up to each bidder's printed total"]),
    (edit("$2,205.00", "$2,205.01"), ["Items add up to each section total"]),
    (edit("$5,205.00", "$5,205.01", 0), ["Items add up to each bidder's printed total"]),
    (edit("$5,205.00", "$5,205.01", 2), ["Items add up to each bidder's printed total"]),
    (edit("0020", "O020"), None),
    (edit("SQFT", "9.99"), None)])
def test_each_changed_number_is_caught(tmp_path, change, fails):
    _, wrong = check(tmp_path, current(change))
    assert list(wrong) == fails if fails is not None else wrong


def test_the_wrong_contract_is_caught(tmp_path):
    _, wrong = check(tmp_path, current(), contract="15693")
    assert list(wrong) == ["It's the contract ODOT's list says it is"]


def test_a_number_beside_the_footer_is_never_swallowed(tmp_path):
    _, wrong = check(tmp_path, current(lambda pages: pages[1].append((AMOUNT[1], 540, "$7,821.00", "right"))))
    assert set(wrong) == {"No unread lines", "A second PDF reader finds the same numbers"}


def wrapped(right="12,000,000.", below="00000", shift=0, drop=10):
    """The mobilization price of bidder 2 becomes $12 million, printed on two lines as ODOT's form does."""
    def change(pages):
        big = {"900.00000": None, "900.00": "12,000,000.00", "$3,310.00": "$12,002,410.00", "$7,820.00": "$12,006,920.00"}
        for page in pages:
            for i, (x, y, text, side) in enumerate(list(page)):
                if text == "900.00000":
                    page[i] = (x, y, right, side)
                    later = (x + shift, y + drop, below, side)
                elif text in big:
                    page[i] = (x, y, big[text], side)
            if any(c[2] == right for c in page):        # ODOT's form writes the decimals right after the price
                page.insert(1 + next(i for i, c in enumerate(page) if c[2] == right), later)
    return change


def test_a_price_wrapped_onto_a_second_line_is_joined(tmp_path):
    tab, wrong = check(tmp_path, current(wrapped()))
    assert wrong == {}
    row = tab.rows[1]
    assert (row["rank"], row["price_printed"], row["unit_price"], row["flag_price_wrapped"]) == (
        2, "12,000,000.00000", Decimal(12000000), True)
    assert sum(r["flag_price_wrapped"] for r in tab.rows) == 1


@pytest.mark.parametrize("change", [wrapped(below="0000"), wrapped(below="000000"), wrapped(shift=-20), wrapped(drop=40),
                                    wrapped(right="13,000,000."), wrapped(below="10000")])
def test_anything_but_an_exact_wrapped_price_still_fails(tmp_path, change):
    _, wrong = check(tmp_path, current(change))
    assert wrong


def repeat(text, x=None, page=1, y=530):
    return lambda pages: pages[page].append((AMOUNT[1] if x is None else x, y, text, "right"))


@pytest.mark.parametrize("y", [530, 540])
def test_a_total_repeated_before_the_totals_page_is_recognized(tmp_path, y):
    tab, wrong = check(tmp_path, current(repeat("$7,820.00", y=y)))
    assert wrong == {} and tab.repeated == [(2, 2, "$7,820.00")]


@pytest.mark.parametrize("change", [repeat("$7,820.01"), repeat("$7,820.00", AMOUNT[0]), repeat("$7,820.00", 640),
                                    repeat("$7,820.00", page=2), repeat("$5,205.00")])
def test_any_other_stray_amount_still_fails(tmp_path, change):
    """Another amount, another bidder's column, no column, or another page."""
    tab, wrong = check(tmp_path, current(change))
    assert "No unread lines" in wrong and tab.repeated == []


def test_a_missing_price_is_caught(tmp_path):
    def change(pages):
        pages[1] = [c for c in pages[1] if c[2] not in ("20.00000", "2,410.00")]
    _, wrong = check(tmp_path, current(change))
    assert "Every bidder is priced on every item" in wrong


def test_ranks_out_of_order_are_caught(tmp_path):
    def change(pages):
        swap = {"FIRST PAVING INC": "SECOND BUILDERS LLC", "SECOND BUILDERS LLC": "FIRST PAVING INC"}
        for page in pages:
            for i, (x, y, text, side) in enumerate(page):
                if x in (PRICE[0], AMOUNT[0]) or x in (PRICE[1], AMOUNT[1]) or x == 570:
                    continue
                page[i] = (x, y, swap.get(text, text), side)
        for page in pages[1:]:
            for i, (x, y, text, side) in enumerate(page):
                page[i] = (x, y, text.replace("(1)", "(9)").replace("(2)", "(1)").replace("(9)", "(2)"), side)
        a, b = [i for i, c in enumerate(pages[0]) if c[0] == 570]
        pages[0][a], pages[0][b] = ((*pages[0][a][:2], pages[0][b][2], "right"), (*pages[0][b][:2], pages[0][a][2], "right"))
    _, wrong = check(tmp_path, current(change))
    assert list(wrong) == ["Ranks run from the lowest total up"]


def test_the_second_reader_compares_quantities_too(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", current())
    tab = load(path)
    assert ct.second_reader(path, tab) == []
    for kind in ("120.500", "10.00000", "1,205.00", "$2,205.00"):
        tab = load(path)
        tab.printed[kind] -= 1
        tab.printed[kind.replace("5", "6").replace("10.", "16.")] += 1
        assert len(ct.second_reader(path, tab)) == 2, kind


def test_older_layout_problems_are_caught(tmp_path):
    def zero(text):
        return text[:-1] + [text[-1] + " 0.00"]
    assert check(tmp_path, older(zero))[1] == {}            # an empty column's zero total is read, not a problem
    _, wrong = check(tmp_path, older(lambda text: text[:-1] + [text[-1] + " 9.00"]))
    assert "No unread lines" in wrong
    _, wrong = check(tmp_path, older(lambda text: [t.replace("120.500 SQFT", "120.600 SQFT") for t in text]))
    assert list(wrong) == ["Quantity x unit price = amount, within $0.01"]


def test_items_below_the_bidders_on_page_1_are_read(tmp_path):
    def merge(pages):
        cover, body = [c for c in pages[0] if c[1] < 500], [c for c in pages[1] if c[1] >= 60]
        pages[:2] = [cover + [(x, y + 120, text, side) for x, y, text, side in body]]
    tab, wrong = check(tmp_path, current(merge))
    assert wrong == {} and len(tab.rows) == 6 and tab.rows[0]["page"] == 1
    assert tab.bidders[2]["bidder"] == "SECOND BUILDERS LLC"


def test_older_report_pages_need_not_match_pdf_pages(tmp_path):
    """A PDF page can start with no heading, and a report page can start partway down a PDF page."""
    pages = older()
    cells = pages[0]
    cut = next(i for i, c in enumerate(cells) if c[2].startswith("SECTION 0002"))
    head = [(40, 0, t, "left") for t in ("OREGON DEPARTMENT OF TRANSPORTATION DATE : 05/22/18", "TABULATION OF BIDS", "=" * 60,
                                         *[c[2] for c in cells[11:16]])]
    text = [c[2] for c in cells[:cut - 3]], [c[2] for c in cells[cut - 3:cut]] + [c[2] for c in head] + [c[2] for c in cells[cut:]]
    tab, wrong = check(tmp_path, [[(40, 30 + 9 * n, t, "left") for n, t in enumerate(part)] for part in text])
    assert wrong == {} and len(tab.rows) == 6
    assert {r["description"] for r in tab.rows} == {"MOBILIZATION", "TEMPORARY SIGNS 12.50 FT", "EXCAVATION"}


def test_a_description_starting_with_section_is_not_a_section(tmp_path):
    tab, wrong = check(tmp_path, older(lambda text: [t.replace("SIGNS 12.50 FT", "SECTION (WSDOT)") for t in text]))
    assert wrong == {} and tab.rows[2]["description"] == "TEMPORARY SECTION (WSDOT)"


def test_a_blank_section_total_only_passes_when_its_items_are_zero(tmp_path):
    def blank(text):
        at = next(i for i, t in enumerate(text) if t.startswith("SECTION TOTALS"))
        return text[:at] + ["SECTION TOTALS | $| $| $"] + text[at + 1:]
    assert list(check(tmp_path, older(blank))[1]) == ["Items add up to each section total"]
    def deleted(text):
        at = next(i for i, t in enumerate(text) if t.startswith("CONTRACT TOTALS"))
        extra = ["SECTION 0003 ADDED BID ITEMS", "0040 0000-0100000A LUMP | 0.00000 0.00| 0.00000 0.00| ", "DELETED BID ITEM | | |",
                 "SECTION TOTALS | $| $| $"]
        return text[:at] + extra + text[at:]
    assert check(tmp_path, older(deleted))[1] == {}


def test_pictures_and_unknown_layouts_are_reported(tmp_path):
    pages = current()
    assert check(tmp_path, [*pages, []])[1] == {"The PDF can be read": "a page is a picture, with no text in it"}
    text = [(40, 40, "Some other report that is long enough to count as a page of real text", "left")]
    assert check(tmp_path, [text])[1] == {"The PDF can be read": "layout not recognized"}


# ---- the untouched tables ----

def test_untouched_tables_are_written_once_and_compared(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "source"
    (raw / "oregon/tabulations").mkdir(parents=True)
    path = make_pdf(raw / "oregon/tabulations/15602.pdf", current())
    entry = {"file": "oregon/tabulations/15602.pdf", "sha256": keep.hashlib.sha256(path.read_bytes()).hexdigest()}
    (raw / "manifest.jsonl").write_text(json.dumps(entry) + "\n")
    index = keep.preserve(raw, out)
    line = index[entry["file"]]
    assert line["pages"] == 3 and line["rows"] == len(keep.read_table(line, out))
    assert keep.preserve(raw, out) == index == keep.preserve(raw, out, reread=True)
    table = out / line["table"]
    assert not table.stat().st_mode & 0o222
    table.chmod(0o644)
    table.write_bytes(table.read_bytes() + b"x")
    with pytest.raises(po.ParseError, match="changed or is missing"):
        keep.preserve(raw, out)
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(po.ParseError, match="SHA-256"):
        keep.preserve(raw, out)


def test_a_yearly_spreadsheet_is_preserved_and_read(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "source"
    (raw / "oregon/spreadsheets").mkdir(parents=True)
    book = openpyxl.Workbook()
    page = book.active
    page["B2"] = "Bid data"
    page.append([])
    page.append([None, *po.SHEET])
    page.append([None, datetime(2025, 5, 22), "15602", "1", "MAIN ST", "0210-0100000A", "MOBILIZATION", "LS", 1.0, 5.5, 5447354.4000000004, 1])
    page.append([None, datetime(2025, 5, 22), "15602", "1", "MAIN ST", "0210-0100000A", "MOBILIZATION", "LS", 1.0, 6.5, 6.5, None])
    page.add_table(Table(displayName=keep.TABLE, ref="B4:L6"))
    book.save(tmp_path / "book.xlsx")
    path = raw / "oregon/spreadsheets/2025.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.write(tmp_path / "book.xlsx", "2025 - BID DATA PROGRAM.xlsx")
    entry = {"file": "oregon/spreadsheets/2025.zip", "sha256": keep.hashlib.sha256(path.read_bytes()).hexdigest()}
    (raw / "manifest.jsonl").write_text(json.dumps(entry) + "\n")
    line = keep.preserve(raw, out)[entry["file"]]
    assert keep.preserve(raw, out)[entry["file"]] == line and line["range"] == "B4:L6"
    a, b = [po.sheet_row(r, "2025.zip") for r in po.read_sheet(keep.read_table(line, out), line)]
    assert (a["opened"], a["contract"], a["rank"], a["quantity"], a["amount"]) == (
        date(2025, 5, 22), "15602", 1, Decimal("1.000"), Decimal("5447354.40"))
    assert b["rank"] is None and b["raw_row"] == 6 and a["amount_received"].startswith("5447354.4")


# ---- the spreadsheet, the tables and the log ----

def sheet_rows(tab, leave_out=("0210-0100000A",)):
    return [dict(opened=date(2025, 5, 22), contract="15602", region="1", project="", item=r["item"], description="", unit="",
                 quantity=r["quantity"].quantize(Decimal("0.001")), amount=r["amount"], rank=r["rank"], raw_file="2025.zip", raw_row=n,
                 opened_received="45799", quantity_received="", amount_received="", unit_price_received="")
            for n, r in enumerate(tab.rows) if r["item"] not in leave_out]


@pytest.fixture
def tab(tmp_path):
    return load(make_pdf(tmp_path / "a.pdf", current()))


def test_spreadsheet_plus_left_out_items_is_the_official_total(tab):
    rows = sheet_rows(tab)
    assert co.compare_sheet(tab, rows) == (None, ["0210-0100000A"])
    assert [r["in_spreadsheet"] for r in tab.rows] == [False, False, True, True, True, True]
    dropped = rows[0] | {"rank": None}
    assert co.compare_sheet(tab, rows + [dropped])[0] is None


def test_a_spreadsheet_row_that_differs_is_caught(tab):
    for change in ({"quantity": Decimal("9.000")}, {"amount": Decimal("1.00")}, {"item": "9999-0000000A"}, {"rank": 2}):
        rows = sheet_rows(tab)
        rows[0] = rows[0] | change
        assert "not in the PDF" in co.compare_sheet(tab, rows)[0]
    rows = sheet_rows(tab)
    assert "not in the PDF" in co.compare_sheet(tab, rows + rows[:1])[0]


def tables(tab, wrong=None, rows=None):
    listing = {"15602": dict(opened="2025-05-22", counties=["Lane"], links=["x"], page="archive")}
    files = {"15602": dict(file="oregon/tabulations/15602.pdf", sha256="s", url="https://x/C15962_BT.pdf", downloaded_at="d")}
    left = co.compare_sheet(tab, rows)[1] if rows else []
    results = [("15602", tab, wrong or {}, left)]
    return listing, files, results, co.build(listing, files, results, {"15602": rows} if rows else {})


def test_a_failed_contract_is_held_whole_and_counted_once(tab):
    listing, files, results, t = tables(tab, {"No unread lines": "1 line"})
    assert [len(t[k]) for k in ("contracts", "bidders", "bid_items", "quarantine", "quarantine_items")] == [0, 0, 0, 1, 6]
    listing["15603"] = dict(opened="2025-05-22", links=[])
    listing["15604"] = dict(opened="2025-05-22", links=["y"])
    assert co.accounted(listing, files, t, {"15604"}).status == "PASS"
    assert co.accounted(listing, files, t, set()).status == "FAIL"
    assert {c.name: c.status for c in co.held_checks(results)}["No unread lines"] == "HELD"


def test_dropped_bidders_are_kept_flagged_and_not_counted(tab):
    rows = sheet_rows(tab)
    rows += [r | {"rank": None} for r in rows[:2]]
    t = tables(tab, rows=rows)[3]
    c = t["contracts"].iloc[0]
    assert (c.bidders, c.dropped_bidder_rows, len(t["dropped_bidder_items"])) == (2, 2, 2)
    assert c.left_out_of_spreadsheet == "0210-0100000A" and c.flag_file_named_for_another and not c.flag_opened_differs


def test_every_change_is_logged_and_every_column_labeled(tab, tmp_path):
    rows = sheet_rows(tab)
    t = tables(tab, rows=[*rows, rows[0] | {"rank": None}])[3]
    rules = oregon_log.write(t, "test", "passed", tmp_path / "log").set_index("rule").rows_affected
    assert rules["Printed text turned into numbers"] == 6 and rules["Bidder dropped after the opening"] == 1
    assert rules["File named for another contract"] == 1 and rules["Contract held in quarantine"] == 0
    guide = pd.read_csv(tmp_path / "log/column_guide.csv")
    assert len(guide) == sum(len(x.columns) for x in t.values())
    with pytest.raises(KeyError):
        oregon_log.column_guide({"contracts": t["contracts"].assign(surprise=1)})
    held = tables(tab, {"No unread lines": "1 line"})[3]
    log = oregon_log.change_log(held)
    assert list(log[log.rule == "Contract held in quarantine"].rows) == [6]


def test_a_changed_source_number_is_caught(tab, tmp_path, monkeypatch):
    t = tables(tab)[3]
    words = list(csv.DictReader(io.StringIO(keep.read_pdf(tmp_path / "a.pdf")[0].decode())))
    monkeypatch.setattr(co, "read_table", lambda line: words)
    assert co.unchanged(t, {"15602": None}).status == "PASS"
    t["bid_items"].loc[0, "price_printed"] = "1,000.00001"
    assert co.unchanged(t, {"15602": None}).status == "FAIL"
    t = tables(tab)[3]
    t["bid_items"].loc[0, "flag_price_wrapped"] = True      # its two parts aren't on the page
    assert co.unchanged(t, {"15602": None}).status == "FAIL"


# ---- the real files ----

CLEAN = co.CLEAN / "contracts.csv.gz"
real = pytest.mark.skipif(not CLEAN.exists(), reason="the downloads are only on the owner's computer")
GOLDEN = sorted(oregon_golden.GOLDEN.glob("*.json"))


@real
@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_parser_reproduces_the_golden_contracts(path):
    golden = json.loads(path.read_text())
    index = {x["file"]: x for x in map(json.loads, (keep.SOURCE / "index.jsonl").read_text().splitlines())}
    line = index[f"oregon/tabulations/{golden['file']}"]
    tab = po.read(keep.read_table(line), line)
    po.with_numbers(tab)
    assert {str(r): (b["vendor_id"], b["bidder"], po.number(b["total_printed"])) for r, b in tab.bidders.items()} == {
        r: (b["bidder_id"], b["name"], Decimal(b["total"])) for r, b in golden["bidders"].items()}
    ours = {(r["line"], str(r["rank"])): (r["item"], r["quantity_printed"] or "LUMP", r["unit_price"], r["amount"]) for r in tab.rows}
    assert ours == {(line, rank): (i["item"], i["quantity"], Decimal(p), Decimal(a))
                    for line, i in golden["items"].items() for rank, (p, a) in i["bids"].items()}


@real
@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_parser_reproduces_the_golden_names_units_and_totals(path):
    golden = json.loads(path.read_text())
    index = {x["file"]: x for x in map(json.loads, (keep.SOURCE / "index.jsonl").read_text().splitlines())}
    line = index[f"oregon/tabulations/{golden['file']}"]
    tab = po.read(keep.read_table(line), line)
    assert {r["line"]: (r["section"], r["description"], r["unit"]) for r in tab.rows} == {
        line: (i["section"], i["name"], i["unit"]) for line, i in golden["items"].items()}
    assert tab.sections == {key: s["title"] for key, s in golden["sections"].items()}
    assert {(s, str(r)): po.number(v) for s, r, v in tab.section_totals} == {
        (key, r): Decimal(v) for key, s in golden["sections"].items() for r, v in s["totals"].items()}
    assert {str(r): po.number(v) for r, v in tab.contract_totals} == {r: Decimal(v) for r, v in golden["contract_totals"].items()}


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_golden_lines_add_up_to_every_printed_total(path):
    golden = json.loads(path.read_text())
    for rank, bidder in golden["bidders"].items():
        sums = {key: sum(Decimal(i["bids"][rank][1]) for i in golden["items"].values() if i["section"] == key) for key in golden["sections"]}
        assert sums == {key: Decimal(s["totals"][rank]) for key, s in golden["sections"].items()}
        assert sum(sums.values()) == Decimal(golden["contract_totals"][rank]) == Decimal(bidder["total"])


def test_the_drift_alarm_asks_for_a_look_and_holds_nothing_up():
    """The ranges Aaron approved on Dec 27, 2026."""
    assert co.BANDS == {"contracts": (44, 112), "bids_per_contract": (2.6, 6.3), "rows_per_bid": (55.6, 112.3)} and len(co.UNITS) == 18
    year = dict(year="2025", contracts=70, bids_per_contract=4.0, rows_per_bid=80.0)
    alarm = lambda *years, unit="TON": co.drift({"bid_items": pd.DataFrame({"unit": [unit]})}, pd.DataFrame([year | y for y in years]))
    assert alarm({}, {"year": "2026", "contracts": 3}).status == "PASS"             # the newest year has just begun
    assert alarm({"contracts": 3}, {"year": "2026"}).status == alarm({"rows_per_bid": 120.0}).status == alarm({"contracts": 113}).status == "ALERT"
    assert "new unit FURLONG" in alarm({}, unit="FURLONG").detail
    assert co.load_status([alarm({"contracts": 113})]) == "passed"


def test_a_new_draft_can_only_add_fields():
    old = {"confirmed_by_owner": "2026-12-26", "items": {"0010": {"item": "A", "quantity": "1.000"}}}
    new = {"confirmed_by_owner": None, "items": {"0010": {"item": "A", "quantity": "1.000", "unit": "EACH"}}, "sections": {}}
    assert oregon_golden.add_fields(old, new) == {
        "confirmed_by_owner": "2026-12-26", "items": {"0010": {"item": "A", "quantity": "1.000", "unit": "EACH"}}, "sections": {}}
    with pytest.raises(SystemExit, match="would change"):
        oregon_golden.add_fields(old, {"items": {"0010": {"item": "A", "quantity": "2.000"}}})
    with pytest.raises(SystemExit, match="not in the new draft"):
        oregon_golden.add_fields(old, {"items": {"0010": {"item": "A"}}})


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_the_owner_confirmed_the_golden_contracts(path):
    if json.loads(path.read_text())["confirmed_by_owner"] is None:
        pytest.skip("a draft until the owner compares it with ODOT's PDF")
