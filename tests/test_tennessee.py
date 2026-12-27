"""Bringing in, reading and checking Tennessee lettings, on small PDFs made here. The last tests use the real files, if present."""
import csv
import io
import json
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd
import pytest
from test_oregon import make_pdf

from pipeline import check_tennessee as ct
from pipeline import checks_tennessee as co
from pipeline import parse_tennessee as tn
from pipeline import preserve_tennessee as keep
from pipeline import save_tennessee as sv
from pipeline import tennessee_golden, tennessee_log

D = Decimal
DATE = "2025-12-05"
FIRST, SECOND = "First Paving, Inc.", "Second Builders Company, LLC"
# one contract with a set of alternates, one with a single bidder, and one withdrawn
ALPHA = [("ROADWAY", [("208-01.05", "BROOMING SHOULDERS", "20.000", "L.M.", ("10.0000", "12.5000")),
                      ("303-01", "MINERAL AGGREGATE", "1,000.500", "TON", ("3.3300", "4.0000"))]),
         ("ROADWAY ALTERNATE AA1", [("403-02.01", "TACK COAT", "10.000", "TON", ("5.0000", None))]),
         ("ROADWAY ALTERNATE AA2", [("403-02.02", "HOT TACK COAT", "8.000", "TON", (None, "6.0000"))])]
BETA = [("BRIDGE", [("717-01", "MOBILIZATION", "1.000", "LS", ("900.0000",))])]


def money(v):
    return f"${v:,.2f}"


def amount(quantity, price):
    return (tn.number(quantity) * tn.number(price)).quantize(D("0.01"), ROUND_HALF_UP)


def totals(work, bidders):
    return [sum((amount(q, p[n]) for _, items in work for _, _, q, _, p in items if p[n]), D(0)) for n in range(len(bidders))]


def summary_pages(contract, call, county, work, bidders):
    sums = totals(work, bidders)
    cover = [(270, 20, "STATE OF TENNESSEE", "left"), (235, 30, "DEPARTMENT OF TRANSPORTATION", "left"), (277, 40, "SUMMARY OF BIDS", "left"),
             (250, 50, "LETTING OF DECEMBER 05, 2025", "left"), (24, 70, f"{county} COUNTY (Contract No. {contract} Call {call})", "left"),
             (24, 80, f"NH-{call}(18),01S095-", "left"), (24, 90, "F3-004", "left"), (24, 100, "THE RESURFACING ON S.R. 95", "left"),
             (24, 110, "INCLUDING BRIDGES.", "left"), (24, 120, "PROJECT LENGTH - 2.560 MILES", "left"),
             (24, 130, "COMPLETION TIME - ON OR BEFORE JULY 31, 2026", "left"), (300, 150, "TOTAL CONTRACT", "left")]
    cover += [c for n, b in enumerate(bidders) for c in ((24, 160 + 10 * n, b, "left"), (386, 160 + 10 * n, money(sums[n]), "right"))]
    cover.append((560, 600, "PAGE 1", "left"))
    page, y = [(520, 20, f"CONTRACT {contract}", "left"), (460, 30, "UNIT PRICE", "left"), (550, 30, "EXTENSION", "left")], 45
    for category, items in work:
        page.append((24, y, f"{category} CATEGORY", "left"))
        y += 10
        for code, name, quantity, unit, prices in items:
            page += [(24, y, f"{code} {name}", "left"), (365, y + 10, quantity, "right"), (369, y + 10, unit, "left")]
            y += 20
            for b, p in zip(bidders, prices):
                page.append((66, y, b, "left"))
                if p:
                    page += [(507, y, f"${p}", "right"), (602, y, money(amount(quantity, p)), "right")]
                y += 10
    for category, items in work:
        page.append((42, y, f"SUB-TOTAL {category}", "left"))
        y += 10
        for n, b in enumerate(bidders):
            if any(p[n] for *_, p in items):
                page += [(82, y, b, "left"), (597, y, money(totals([(category, items)], bidders)[n]), "right")]
                y += 10
    page.append((42, y, "TOTAL CONTRACT", "left"))
    for n, b in enumerate(bidders):
        page += [(60, y + 10 + 10 * n, b, "left"), (602, y + 10 + 10 * n, money(sums[n]), "right")]
    return [cover, [*page, (560, 600, "PAGE 2", "left")]]


def call_page(awards):
    names = [[b.upper() for b in (FIRST, SECOND)], [SECOND.upper()]]
    sums = [totals(ALPHA, [FIRST, SECOND]), totals(BETA, [SECOND])]
    estimates = [D("5000.00"), D("850.50")]
    title = "Contract Awards for Letting Of December 05, 2025" if awards else "Apparent Low Bids for Letting of December 05, 2025"
    cells, y = [(300, 20, title, "left")], 40

    def head(call, contract, county):
        return [(64, y, "Call", "left"), (95, y, call, "left"), (125, y, "Contract", "left"), (180, y, contract, "left"), (244, y, f"Project NH-{call}(18),01S095-", "left"), (640, y, f"County {county}", "left"),
                (284, y + 10, "F3-004", "left"), (64, y + 20, "THE RESURFACING ON S.R. 95 INCLUDING", "left"), (64, y + 30, "BRIDGES.", "left")]

    for i, (call, contract, county) in enumerate((("001", "CNZ001", "ANDERSON"), ("002", "CNZ002", "KNOX"))):
        cells += head(call, contract, county)
        cells += [(280, y + 45, "Contractor", "left"), (600, y + 45, "Total Bid", "left")] + ([(690, y + 45, "Estimate", "left")] if awards else [])
        y += 60
        low = min(range(len(sums[i])), key=lambda n: sums[i][n])
        for n in ([low] if awards else range(len(sums[i]))):
            cells += [(222, y, names[i][n], "left"), (638, y, money(sums[i][n]), "right")] + ([(728, y, money(estimates[i]), "right")] if awards else [])
            y += 10
        y += 15
    cells += [*head("003", "CNZ003", "POLK"), (385, y + 40, "CONTRACT WITHDRAWN", "left"), (280, y + 50, "Contractor", "left"),
              (600, y + 50, "Total Bid", "left")] + ([(690, y + 50, "Estimate", "left")] if awards else [])
    y += 70
    won = money(min(sums[0]) + min(sums[1]))
    if awards:
        cells += [(400, y, "Total Awarded", "left"), (600, y, "Total Estimate", "left"), (100, y + 10, "Letting Totals -", "left"),
                  (500, y + 10, won, "right"), (700, y + 10, money(sum(estimates)), "right")]
    else:
        cells += [(400, y, "Low Bids", "left"), (100, y + 10, "Letting Total -", "left"), (500, y + 25, won, "right")]
    return [*cells, (640, 600, "Page 1 of 1", "left")]


def drawn():
    return {"summary_of_bids": summary_pages("CNZ001", "001", "ANDERSON", ALPHA, [FIRST, SECOND]) + summary_pages("CNZ002", "002", "KNOX", BETA, [SECOND]),
            "apparent_bid_results": [call_page(False)], "contract_awards": [call_page(True)]}


def load(folder, pages, date=DATE):
    """({document: path}, letting, problems)"""
    folder.mkdir(parents=True, exist_ok=True)
    paths = {d: make_pdf(folder / f"{d}.pdf", p, (864, 640)) for d, p in pages.items()}
    letting = tn.read({d: list(csv.DictReader(io.StringIO(keep.read_pdf(p)[0].decode()))) for d, p in paths.items()})
    return paths, letting, ct.problems(letting, paths, date)


def change(old, new, document="summary_of_bids", page=None, count=1):
    """The PDFs with the first `count` cells reading `old` changed to `new`; None removes them."""
    pages, left = drawn(), count
    for n, cells in enumerate(pages[document]):
        for i, cell in enumerate(cells):
            if cell[2] == old and left and page in (None, n):
                cells[i] = None if new is None else (cell[0], cell[1], new, cell[3])
                left -= 1
        pages[document][n] = [c for c in cells if c]
    assert not left, old
    return pages


real = pytest.mark.skipif(not (keep.SOURCE / "index.jsonl").exists(), reason="Tennessee's files aren't on this computer")


# ---- bringing files in ----

def saved(tmp_path, name="20251205-summaryofbids.pdf", content=b"%PDF-1.4 a"):
    folder = tmp_path / "in"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    (tmp_path / "raw").mkdir(exist_ok=True)
    return sv.save(folder, tmp_path / "raw", lambda p: "https://mytdot.tn.gov/a.pdf")


def test_a_saved_file_is_copied_byte_for_byte_and_listed(tmp_path):
    assert saved(tmp_path) == {"20251205-summaryofbids.pdf": "new"}
    path = tmp_path / "raw/tennessee/2025/2025-12-05/summary_of_bids.pdf"
    assert path.read_bytes() == b"%PDF-1.4 a" and not path.stat().st_mode & 0o222
    entry = sv.entries(tmp_path / "raw")[0]
    assert entry["url"] == "https://mytdot.tn.gov/a.pdf" and entry["saved_by_hand"] and entry["bytes"] == 10
    assert saved(tmp_path) == {"20251205-summaryofbids.pdf": "already here"} and len(sv.entries(tmp_path / "raw")) == 1


def test_a_changed_file_is_kept_beside_the_old_one(tmp_path):
    saved(tmp_path)
    assert saved(tmp_path, content=b"%PDF-1.4 b") == {"20251205-summaryofbids.pdf": "new version"}
    old = tmp_path / "raw/tennessee/2025/2025-12-05/summary_of_bids.pdf"
    assert old.read_bytes() == b"%PDF-1.4 a" and len(list(old.parent.iterdir())) == 2
    assert {e["file"] for e in keep.files(tmp_path / "raw")} == {e["file"] for e in sv.entries(tmp_path / "raw")}


@pytest.mark.parametrize("name, place", [("20251205-summaryofbids.pdf", ("2025-12-05", "summary_of_bids")),
                                         ("20260320_ContractAwards.pdf", ("2026-03-20", "contract_awards")),
                                         ("20251205-apparentbidresults (1).pdf", ("2025-12-05", "apparent_bid_results")), ("notes.pdf", None),
                                         ("20210205-apparentlowbids.pdf", ("2021-02-05", "apparent_bid_results")),
                                         ("20211105-apparentlowbidders.pdf", ("2021-11-05", "apparent_bid_results")),
                                         ("20261204-apparent-bid-results.pdf", ("2026-12-04", "apparent_bid_results")),
                                         ("20211210-quantities.pdf", None), ("20211210-summaryofbids-old.pdf", None)])
def test_tdots_file_names_are_understood(tmp_path, name, place):
    assert sv.place(tmp_path / name) == place


def test_a_dated_pdf_with_an_unknown_name_is_reported(tmp_path):
    assert saved(tmp_path, "20210205-addendum.pdf") == {"20210205-addendum.pdf": "not recognized"} and not sv.entries(tmp_path / "raw")
    assert saved(tmp_path / "other", "notes.pdf") == {}


def test_an_error_page_or_impossible_date_is_refused(tmp_path):
    with pytest.raises(sv.SaveError, match="isn't a PDF"):
        saved(tmp_path / "a", content=b"<html>403")
    with pytest.raises(sv.SaveError, match="not a real date"):
        saved(tmp_path / "b", "20251345-summaryofbids.pdf")


def test_a_file_changed_after_it_was_listed_stops_the_load(tmp_path):
    saved(tmp_path)
    path = tmp_path / "raw/tennessee/2025/2025-12-05/summary_of_bids.pdf"
    path.chmod(0o644)
    path.write_bytes(b"%PDF-1.4 c")
    with pytest.raises(keep.ParseError, match="SHA-256"):
        keep.files(tmp_path / "raw")


# ---- reading ----

def test_a_good_letting_passes_every_check(tmp_path):
    _, letting, wrong = load(tmp_path, drawn())
    assert wrong == {} and letting.unread == []
    k = letting.contracts["CNZ001"]
    assert (k["counties"], k["project"], k["length"], k["completion"]) == ("ANDERSON COUNTY", "NH-001(18),01S095-F3-004", "2.560 MILES", "ON OR BEFORE JULY 31, 2026")
    assert k["description"] == "THE RESURFACING ON S.R. 95 INCLUDING BRIDGES."
    assert letting.awards["CNZ003"]["status"] == letting.apparent["CNZ003"]["status"] == "CONTRACT WITHDRAWN"
    assert [i["line"] for i in letting.items] == [1, 2, 3, 4, 1]
    blank = [p for p in letting.prices if not p["price_printed"]]
    assert [(p["line"], p["bidder"]) for p in blank] == [(3, SECOND), (4, FIRST)]


def test_a_quantity_printed_on_two_lines_is_joined(tmp_path):
    pages = change("1,000.500", "1,000.")
    page = pages["summary_of_bids"][1]
    at = next(i for i, c in enumerate(page) if c[2] == "1,000.")
    x, y, _, _ = page[at]
    page.append((x, y + 6, "500", "right"))
    _, letting, wrong = load(tmp_path, pages)
    assert [(i["quantity_printed"], i["quantity_split"]) for i in letting.items][1] == ("1,000.500", True)
    assert not set(wrong) & set(ct.ORDER[:13])


def test_a_long_item_name_is_joined(tmp_path):
    pages = change("303-01 MINERAL AGGREGATE", "303-01 MINERAL")
    page = pages["summary_of_bids"][1]
    y = next(c[1] for c in page if c[2] == "303-01 MINERAL")
    page.append((66, y + 5, "AGGREGATE", "left"))
    assert load(tmp_path, pages)[1].items[1]["description"] == "MINERAL AGGREGATE"


# ---- each check catches what it's for ----

@pytest.mark.parametrize("check, pages", [
    (1, lambda: change("LETTING OF DECEMBER 05, 2025", "LETTING OF DECEMBER 12, 2025")),
    (1, lambda: change("Contract Awards for Letting Of December 05, 2025", "Contract Awards for Letting Of January 05, 2025", "contract_awards")),
    (2, lambda: change("208-01.05 BROOMING SHOULDERS", "BROOMING SHOULDERS")),
    (2, lambda: change("F3-004", "SEE NOTE 4", "contract_awards")),
    (3, lambda: change(SECOND, None, page=1)),
    (4, lambda: drop_price("$12.5000", "$250.00")),
    (5, lambda: drop_price("$5.0000", "$50.00")),
    (6, lambda: change("$3.3300", "$3.3400")),
    (6, lambda: change("20.000", "21.000")),
    (7, lambda: change("$50.00", "$51.00", count=1)),
    (8, lambda: change("$3,581.67", "$3,581.68", page=0)),
    (9, lambda: change("$3,581.67", "$3,581.68", page=1)),
    (10, lambda: change("CNZ003", "CNZ004", "contract_awards")),
    (10, lambda: change("CONTRACT WITHDRAWN", None, "apparent_bid_results")),
    (10, lambda: rejected("CONTRACT WITHDRAWN")),
    (10, lambda: rejected("NO BIDS RECEIVED")),
    (10, lambda: blank_project("CNZ001")),
    (11, lambda: extra_bid("$3,500.00", first="$3,581.68")),
    (10, lambda: without_award("CONTRACT WITHDRAWN", "ALL BIDS REJECTED")),
    (10, lambda: change("BRIDGES.", "BRIDGES AND WALLS.", "contract_awards")),
    (11, lambda: change("$3,581.67", "$3,581.68", "apparent_bid_results")),
    (11, lambda: change(FIRST.upper(), None, "apparent_bid_results")),
    (12, lambda: change("$3,581.67", "$3,581.68", "contract_awards")),
    (13, lambda: change("$5,850.50", "$5,850.51", "contract_awards")),
    (13, lambda: change("$5,000.00", "$5,000.01", "contract_awards"))])
def test_one_wrong_thing_is_caught(tmp_path, check, pages):
    assert ct.ORDER[check] in load(tmp_path, pages())[2]


@pytest.mark.parametrize("category, group", [("ROADWAY ALTERNATE AA1", "ROADWAY ALTERNATE AA"), ("ROADWAY ALTERNATE AA2", "ROADWAY ALTERNATE AA"),
                                             ("ROADWAY ALTERNATE A", "ROADWAY ALTERNATE"), ("ROADWAY ALTERNATE B", "ROADWAY ALTERNATE"),
                                             ("ROADWAY", None), ("ROADWAY ALT. AA2", "ROADWAY ALT. AA"), ("BOX BRIDGE", None), ("ROADWAY ALTERNATE", None)])
def test_alternates_are_grouped_into_sets(category, group):
    assert ct.alternate(category) == group


def rejected(words="ALL BIDS REJECTED"):
    """As in February 2021: CNZ002's only bid is rejected, so it's in Apparent Bid Results but not in the Summary of Bids."""
    pages = drawn()
    pages["summary_of_bids"] = pages["summary_of_bids"][:2]
    cells = pages["contract_awards"][0]
    row = next(c for c in cells if c[2] == SECOND.upper())
    cells[:] = [c for c in cells if c[1] != row[1]] + [(254, row[1], words, "left")]
    swap = {"$4,481.67": "$3,581.67", "$5,850.50": "$5,000.00"}
    cells[:] = [(x, y, swap.get(t, t), side) for x, y, t, side in cells]
    return pages


def without_award(old, new):
    """CNZ003 has no bids and is missing from Contract Awards; `new` is the reason Apparent Bid Results gives."""
    pages = change(old, new, "apparent_bid_results")
    cells = pages["contract_awards"][0]
    top = next(c[1] for c in cells if c[2] == "CNZ003")
    cells[:] = [c for c in cells if not top <= c[1] <= top + 50]
    return pages


def test_a_rejected_contract_may_be_missing_from_the_summary(tmp_path):
    assert load(tmp_path / "a", rejected())[2] == {}
    t = tables(tmp_path / "b", rejected())
    c, b = t["contracts"].set_index("contract"), t["bidders"]
    assert len(t["quarantine"]) == 0 and c.left_out_of["CNZ002"] == "Summary of Bids" and c.status["CNZ002"] == "ALL BIDS REJECTED"
    assert (c.bidders["CNZ002"], c.rejected_bidders["CNZ002"], c["items"]["CNZ002"], c.awarded_to["CNZ002"], c.estimate["CNZ002"]) == (1, 1, 0, "", "")
    row = b[b.contract == "CNZ002"].iloc[0]
    assert row.total == D("900.00") and row.rejected and not row.awarded and "apparent" in row.raw_file
    assert list(b.rejected) == [False, False, True] and t["lettings"].rejected_bids[0] == 1
    log = tennessee_log.change_log(t)
    assert (log.rule == "Rejected bid kept and marked").sum() == (log.rule == "Contract left out of one document").sum() == 1


@pytest.mark.parametrize("words", ["CONTRACT WITHDRAWN", "CONTRACT POSTPONED", "NO BIDS RECEIVED"])
def test_a_contract_with_nothing_to_award_may_be_missing_from_the_awards(tmp_path, words):
    pages = without_award("CONTRACT WITHDRAWN", words)
    assert load(tmp_path / "a", pages)[2] == {}
    c = tables(tmp_path / "b", pages)["contracts"].set_index("contract")
    assert (c.left_out_of["CNZ003"], c.status["CNZ003"], c.bidders["CNZ003"]) == ("Contract Awards", words, 0)
    assert c.left_out_of["CNZ001"] == ""


def blank_project(contract):
    """Contract Awards prints no project number for one contract."""
    pages = drawn()
    cells = pages["contract_awards"][0]
    y = next(c[1] for c in cells if c[2] == contract)
    pages["contract_awards"][0] = [(x, top, "Project" if top == y and t.startswith("Project") else t, side) for x, top, t, side in cells
                                   if not (top == y + 10 and t == "F3-004")]
    return pages


def test_a_blank_project_is_allowed_only_without_an_award(tmp_path):
    assert load(tmp_path / "a", blank_project("CNZ003"))[2] == {}
    c = tables(tmp_path / "b", blank_project("CNZ003"))["contracts"].set_index("contract")
    assert c.flag_project_blank["CNZ003"] and c.project["CNZ003"] == "NH-003(18),01S095-F3-004" and not c.flag_project_blank["CNZ001"]
    pages = blank_project("CNZ003")
    pages["contract_awards"][0] = [(x, y, "Project NH-999" if t == "Project" else t, side) for x, y, t, side in pages["contract_awards"][0]]
    assert ct.ORDER[10] in load(tmp_path / "c", pages)[2], "a different number is still a disagreement"


def extra_bid(total, first=None):
    """CNZ002 gets a bid in Apparent Bid Results that isn't in the Summary. `first` changes the total of CNZ001's first bidder there."""
    pages = drawn()
    cells = pages["apparent_bid_results"][0]
    y = next(c[1] for c in cells if c[2] == "$900.00")
    cells += [(222, y + 10, "LEFT OUT PAVING, LLC", "left"), (638, y + 10, total, "right")]
    low = min(D("900.00"), tn.number(total)) + D("3581.67")
    swap = {"$4,481.67": money(low + D("0.01") if first else low)} | ({"$3,581.67": first} if first else {})
    cells[:] = [(x, top, swap.get(t, t), side) for x, top, t, side in cells]
    return pages


@pytest.mark.parametrize("total, lower", [("$800.00", True), ("$950.00", False)])
def test_a_bid_left_out_of_the_summary_is_kept_and_flagged(tmp_path, total, lower):
    assert load(tmp_path / "a", extra_bid(total))[2] == {}
    t = tables(tmp_path / "b", extra_bid(total))
    b, c = t["bidders"], t["contracts"].set_index("contract")
    row = b[b.left_out.astype(bool)].iloc[0]
    assert (row.bidder, row.total, row["rank"], row.cost, row.awarded) == ("LEFT OUT PAVING, LLC", tn.number(total), "", "", False)
    assert "apparent" in row.raw_file and b.left_out.sum() == 1
    assert (c.bidders["CNZ002"], c.left_out_bidders["CNZ002"], c.flag_left_out_lower["CNZ002"]) == (1, 1, lower)
    assert not c.flag_not_lowest["CNZ002"] and t["lettings"].left_out_bids[0] == 1
    assert co.schema(t).status == "PASS" and (tennessee_log.change_log(t).rule == "Bid left out of the Summary kept").sum() == 1


def test_a_left_out_bid_needs_every_other_bid_to_match(tmp_path):
    _, letting, _ = load(tmp_path, extra_bid("$800.00"))
    assert ct.left_out("CNZ002", letting) == {"LEFT OUT PAVING, LLC": "$800.00"} and ct.left_out("CNZ001", letting) == {}
    letting.apparent["CNZ002"]["bids"][SECOND.upper()] = "$901.00"
    assert ct.left_out("CNZ002", letting) == {}
    letting.apparent["CNZ002"]["bids"].pop(SECOND.upper())
    assert ct.left_out("CNZ002", letting) == {}


def test_a_left_out_bidder_cannot_be_the_winner(tmp_path):
    pages = extra_bid("$800.00")
    cells = pages["contract_awards"][0]
    y = next(c[1] for c in cells if c[2] == "$900.00")
    swap = {"$900.00": "$800.00", "$4,481.67": "$4,381.67"}
    pages["contract_awards"][0] = [(x, top, "LEFT OUT PAVING, LLC" if top == y and t == SECOND.upper() else swap.get(t, t), side) for x, top, t, side in cells]
    assert ct.ORDER[12] in load(tmp_path, pages)[2]


def test_an_award_missing_with_bids_is_never_explained(tmp_path):
    _, letting, _ = load(tmp_path, drawn())
    del letting.awards["CNZ001"]
    letting.apparent["CNZ001"]["status"] = "CONTRACT WITHDRAWN"
    assert ct.missing_contracts(letting) == ["CNZ001 isn't in Contract Awards"]


def lettered():
    """The good letting with its alternates named A and B, as in 2021."""
    pages = drawn()
    pages["summary_of_bids"] = [[(x, y, t.replace("ALTERNATE AA1", "ALTERNATE A").replace("ALTERNATE AA2", "ALTERNATE B"), side) for x, y, t, side in page]
                                for page in pages["summary_of_bids"]]
    return pages


def test_lettered_alternates_follow_the_same_rule(tmp_path):
    assert load(tmp_path / "good", lettered())[2] == {}
    pages = lettered()
    page = pages["summary_of_bids"][1]
    for text in ("$5.0000", "$50.00"):
        page.remove(next(c for c in page if c[2] == text))
    assert ct.ORDER[5] in load(tmp_path / "none", pages)[2], "a bidder that priced neither choice"


def timed(cost_label="$900.00", total="$1,400.00"):
    """The good letting with CNZ002 bid as cost plus time: $900.00 for the items, and 50 days worth $500.00."""
    pages = drawn()
    for n, headed in ((2, False), (3, True)):
        cells = pages["summary_of_bids"][n]
        head = next(c for c in cells if c[2] == "TOTAL CONTRACT")
        bid = [c for c in cells if c[1] > head[1] and c[2] == "$900.00"][0]
        cells[:] = [c for c in cells if c is not bid and (headed or c is not head)]
        if headed:                      # the last page prints both headings; the cover page only the longer one
            cells[:] = [(x, y + 12 if y > head[1] and y < 590 else y, t, side) for x, y, t, side in cells]
        y, top = bid[1] + 12 * headed, head[1] + 10 * headed
        cells += [(307, top, "COST(A)", "left"), (448, top, "TIME(B)", "left"), (547, top, "TOTAL CONTRACT", "left"), (380, y, cost_label, "right"),
                  (470, y, "$500.00", "right"), (480, y, "(50 CD)", "left"), (620, y, total, "right")]
    for d in ("apparent_bid_results", "contract_awards"):
        cells = pages[d][0]
        i = next(n for n, c in enumerate(cells) if c[2] == "$900.00")
        y = cells[i][1]
        cells[i] = (638, y, "$1,400.00", "right")
        low = next(n for n, c in enumerate(cells) if c[2] == "$4,481.67")
        cells[low] = (*cells[low][:2], "$4,981.67", "right")
        if d == "contract_awards":
            cells += [(470, y, "$900.00", "right"), (540, y, "$500.00", "right"), (545, y, "(50 CD)", "left")]
    return pages


def test_a_cost_plus_time_contract_keeps_both_parts(tmp_path):
    assert load(tmp_path / "a", timed())[2] == {}
    t = tables(tmp_path / "b", timed())
    row = t["bidders"][t["bidders"].contract == "CNZ002"].iloc[0]
    assert (row.total, row.cost, row.time_cost, row.days_printed) == (D("1400.00"), D("900.00"), D("500.00"), "50 CD")
    c = t["contracts"].set_index("contract")
    assert c.time_bid["CNZ002"] and not c.time_bid["CNZ001"] and c.award_cost["CNZ002"] == D("900.00") and c.award["CNZ002"] == D("1400.00")
    assert c.percent_over_estimate["CNZ002"] == "" and c.percent_over_estimate["CNZ001"] != ""        # does the estimate include time? TDOT doesn't say
    first = t["bidders"][t["bidders"].contract == "CNZ001"]
    assert list(first.cost) == list(first.total) and set(first.days_printed) == {""}


@pytest.mark.parametrize("changed", [dict(cost_label="$901.00"), dict(total="$1,401.00")])
def test_cost_and_time_must_add_up(tmp_path, changed):
    assert ct.ORDER[15] in load(tmp_path, timed(**changed))[2]


def test_a_wrapped_contract_number_and_a_split_total_are_joined(tmp_path):
    rows = [(1, 64.0, "Call 001 Contract CN26490 Project R4IVAR-M3-020,R4IVAR-M3- County BENTON , CARROLL, ETC.", 64.3), (1, 176.0, "0 021", 75.3),
            (1, 64.0, "THE MOWING ON I-40.", 92.7), (1, 64.0, "BIG AL MOWING, LLC", 116.1), (1, 621.0, "$643,977.00", 120.2),
            (1, 64.0, "Call 002 Contract CNV217 Project County", 200.0), (1, 64.0, "THE REPAIR OF A BRIDGE.", 210.0), (1, 266.0, "ALL BIDS REJECTED", 220.0)]
    out = tn.Letting()
    calls = tn.read_calls(rows, "apparent_bid_results", out)
    assert out.unread == [] and list(calls) == ["CN264900", "CNV217"]
    assert calls["CN264900"]["project"] == "R4IVAR-M3-020,R4IVAR-M3-021" and calls["CN264900"]["bids"] == {"BIG AL MOWING, LLC": "$643,977.00"}
    assert (calls["CNV217"]["project"], calls["CNV217"]["county"], calls["CNV217"]["status"]) == ("", "", "ALL BIDS REJECTED")


def test_a_signature_block_must_name_the_winner(tmp_path):
    def stamped(name):
        pages = drawn()
        pages["summary_of_bids"][0] += [(387, 300, "AWARD TO:", "left"), (362, 320, name, "left"), (263, 340, "DATE:", "left"), (426, 360, "COMMISSIONER", "left")]
        return pages
    assert load(tmp_path / "a", stamped(FIRST))[2] == {}
    assert ct.ORDER[12] in load(tmp_path / "b", stamped(SECOND))[2]
    assert ct.ORDER[2] in load(tmp_path / "c", stamped("Someone Else"))[2]


def test_the_dbe_goal_is_kept_apart_from_the_completion_time(tmp_path):
    pages = drawn()
    pages["summary_of_bids"][0].append((24, 140, "DBE GOAL 8.50%", "left"))
    _, letting, wrong = load(tmp_path, pages)
    k = letting.contracts["CNZ001"]
    assert wrong == {} and k["dbe_goal"] == "8.50%" and k["completion"] == "ON OR BEFORE JULY 31, 2026"


@pytest.mark.parametrize("characters, marks, rows, answer", [([5, 0], [1, 0], 9, False), ([5, 0], [1, 40], 9, True), ([0], [0], 0, True)])
def test_only_a_page_drawn_without_text_is_unreadable(characters, marks, rows, answer):
    assert co.pictured({"characters": characters, "marks": marks, "rows": rows}) is answer


def drop_price(price, amount_):
    pages = change(price, None, page=1)
    page = pages["summary_of_bids"][1]
    page.remove(next(c for c in page if c[2] == amount_))
    return pages


def test_the_second_reader_catches_a_number_we_misread(tmp_path):
    paths, letting, _ = load(tmp_path, drawn())
    letting.awards["CNZ001"]["estimate_printed"] = "$5,000.01"
    assert len(ct.second_reader(letting, paths)) == 2
    letting.awards["CNZ001"]["estimate_printed"] = "$5,000.00"
    letting.items[0]["quantity_printed"] = "20.001"
    assert any("quantity" in x for x in ct.second_reader(letting, paths))


def test_a_missing_document_holds_the_letting(tmp_path):
    assert list(ct.problems(None, {"summary_of_bids": "x"}, DATE)) == [ct.ORDER[0]]


# ---- names and awards ----

def test_names_are_paired_by_spelling_then_by_a_total_no_one_else_has():
    ours = {"Wright Construction Company, Inc.": "$10.00", "Lu, Inc.": "$20.00"}
    assert ct.pair_names(ours, {"WRIGHT CONSTRUCTION CO., INC.": "$10.00", "LU, INC.": "$20.00"}) == (
        {"Wright Construction Company, Inc.": "WRIGHT CONSTRUCTION CO., INC.", "Lu, Inc.": "LU, INC."}, [])
    assert ct.pair_names(ours, {"WRIGHT CONSTRUCTION CO., INC.": "$10.01", "LU, INC.": "$20.00"})[1]
    tied = {"A One": "$10.00", "B Two": "$10.00"}
    assert ct.pair_names(tied, {"A 1": "$10.00", "B 2": "$10.00"})[1], "two equal totals can't settle a name"


def tables(tmp_path, pages):
    paths, letting, wrong = load(tmp_path, pages)
    files = {d: {"file": f"tennessee/{DATE[:4]}/{DATE}/{d}.pdf", "sha256": "x", "url": "u", "downloaded_at": "t"} for d in paths}
    return co.build([(DATE, letting, wrong)], {DATE: files}, {DATE: {d: {"pages": 1} for d in paths}})


def award_to_second():
    second = money(totals(ALPHA, [FIRST, SECOND])[1])
    pages = change(FIRST.upper(), SECOND.upper(), "contract_awards")
    cells = pages["contract_awards"][0]
    old = money(totals(ALPHA, [FIRST, SECOND])[0])
    won = money(totals(ALPHA, [FIRST, SECOND])[1] + D("900.00"))
    pages["contract_awards"][0] = [(x, y, {old: second, money(D("900.00") + D("3581.67")): won}.get(t, t), side) for x, y, t, side in cells]
    return pages


def test_an_award_to_a_higher_bidder_is_used_and_flagged(tmp_path):
    t = tables(tmp_path, award_to_second())
    c = t["contracts"].set_index("contract")
    assert len(t["quarantine"]) == 0 and bool(c.flag_not_lowest["CNZ001"]) and c.awarded_to["CNZ001"] == SECOND
    assert next(x for x in co.notes(t) if "lowest" in x.name).status == "FAIL"
    assert co.load_status(co.notes(t)) == "provisional"


# ---- the tables ----

def test_the_tables_keep_every_price_and_the_withdrawn_contract(tmp_path):
    t = tables(tmp_path, drawn())
    c, b, i = t["contracts"].set_index("contract"), t["bidders"], t["bid_items"]
    assert len(i) == 9 and int((~i.priced.astype(bool)).sum()) == 2 and set(i[~i.priced.astype(bool)].amount) == {""}
    assert c.status["CNZ003"] == "CONTRACT WITHDRAWN" and c.bidders["CNZ003"] == 0 and c.estimate["CNZ003"] == ""
    assert c.award["CNZ001"] == D("3581.67") and c.estimate["CNZ001"] == D("5000.00") and c.alternate_sets["CNZ001"] == 1
    assert list(b["rank"]) == [1, 2, 1] and list(b.awarded) == [True, False, True]
    assert co.keys(t).status == co.schema(t).status == "PASS"


def test_a_set_dollar_item_is_flagged_and_must_be_the_same_for_every_bidder(tmp_path):
    t = tables(tmp_path, drawn())
    assert not t["contracts"].flag_set_dollar.any()
    i = t["bid_items"]
    line = i[(i.contract == "CNZ001") & i.priced.astype(bool)].line.iloc[0]
    assert i[(i.contract == "CNZ001") & (i.line == line)].amount.nunique() == 2
    i.loc[(i.contract == "CNZ001") & (i.line == line), "unit"] = tennessee_log.SET_DOLLAR
    assert co.schema(t).status == "FAIL" and "set-dollar" in co.schema(t).detail


@real
def test_every_contract_with_a_set_dollar_item_is_flagged():
    read = lambda name: pd.read_csv(co.CLEAN / f"{name}.csv.gz", dtype=str, keep_default_na=False)
    c, i = read("contracts"), read("bid_items")
    flagged = c[c.flag_set_dollar == "True"]
    assert len(flagged) and set(zip(flagged.contract, flagged.opened)) == set(map(tuple, i[i.unit == "DOLL"][["contract", "opened"]].values))


def test_a_letting_that_fails_goes_to_quarantine_whole(tmp_path):
    t = tables(tmp_path, change("$3.3300", "$3.3400"))
    assert len(t["quarantine"]) == 1 and len(t["quarantine_items"]) == 9 and not len(t["contracts"]) + len(t["bidders"]) + len(t["bid_items"])
    assert ct.ORDER[6] in t["quarantine"].quarantined_because[0]


def test_every_column_is_labeled_and_every_change_has_a_rule(tmp_path):
    t = tables(tmp_path, drawn())
    guide = tennessee_log.column_guide(t)
    assert len(guide) == sum(len(x.columns) for x in t.values()) and not guide[(guide.origin == "Calculated by us") & (guide.how == "")].size
    log = tennessee_log.change_log(t)
    assert set(log.rule) <= set(tennessee_log.RULES)
    assert log[log.rule == "Unchosen alternate left blank"]["rows"].sum() == 2


def test_the_drift_alarm_never_blocks(tmp_path):
    t = tables(tmp_path, drawn())
    assert co.drift(t, {}).status == "NOT YET"                     # before the ranges were approved
    t["bid_items"].loc[0, "unit"] = "FURLONG"
    alarm = co.drift(t)
    assert alarm.status == "ALERT" and "FURLONG" in alarm.detail and co.load_status([alarm]) == "passed"


def years_of(counts):
    """Tables with one letting a month and `counts[year]` item rows a year."""
    rows = [(f"C{n % 10}", f"{year}-{1 + n % 10:02}-05", f"B{n % 20}", "TON") for year, count in counts.items() for n in range(count)]
    items = pd.DataFrame(rows, columns=["contract", "opened", "bidder", "unit"])
    lettings = items[["opened"]].drop_duplicates()
    return {"bid_items": items, "quarantine_items": items.iloc[:0], "lettings": lettings, "quarantine": lettings.iloc[:0]}


def test_the_yearly_ranges_ask_for_a_look_once_approved():
    normal = {2022: 1000, 2023: 1100, 2024: 1200, 2025: 300}
    bands = co.proposed(co.by_year(years_of(normal)))
    assert bands["item_rows"] == (800, 1440) and bands["lettings"] == (8, 12)           # the newest year, 2025, isn't used
    waiting = co.drift(years_of(normal), {})
    assert waiting.status == "NOT YET" and "800 to 1,440" in waiting.detail
    look = lambda counts: co.drift(years_of(normal | counts), {"item_rows": bands["item_rows"]})
    assert look({}).status == "PASS"                                                    # the newest year may not be over
    assert look({2023: 700}).status == look({2023: 1500}).status == look({2025: 1500}).status == "ALERT"
    assert "2023 item rows 700" in look({2023: 700}).detail


def test_the_approved_ranges_are_on():
    """Aaron, Dec 27, 2026."""
    assert co.BANDS == {"lettings": (8, 16), "item_rows": (29238, 58864), "bids_per_contract": (1.6, 3.1), "rows_per_bid": (36.6, 66.6)}
    alarm = co.drift(years_of({2024: 60_000, 2025: 40_000}))
    assert alarm.status == "ALERT" and "2024 item rows 60,000" in alarm.detail and co.load_status([alarm]) == "passed"


def test_a_quarantined_letting_still_counts_toward_its_year():
    t = years_of({2024: 100, 2025: 100})
    held = t["bid_items"].opened == "2024-03-05"
    moved = t | {"bid_items": t["bid_items"][~held], "quarantine_items": t["bid_items"][held],
                 "lettings": t["lettings"][t["lettings"].opened != "2024-03-05"], "quarantine": t["lettings"][t["lettings"].opened == "2024-03-05"]}
    a, b = co.by_year(t), co.by_year(moved)
    assert a.drop(columns="quarantined").equals(b.drop(columns="quarantined")) and b.quarantined.tolist() == [1, 0]


@real
def test_the_spot_check_sheet_matches_tdots_awards():
    """20 contracts, every year covered, and each total and bidder count as in the clean tables."""
    sheet = pd.read_csv(co.SPOT_CHECK, dtype=str, keep_default_na=False)
    c = pd.read_csv(co.CLEAN / "contracts.csv.gz", dtype=str, keep_default_na=False).set_index(["contract", "opened"])
    assert len(sheet) == 20 and not sheet.duplicated(["contract", "let_date"]).any() and set(sheet.let_date.str[:4]) == set(c.index.get_level_values("opened").str[:4])
    for r in sheet.itertuples():
        k = c.loc[(r.contract, r.let_date)]
        assert (r.our_winner, D(r.our_winning_total), r.our_bidder_count) == (k.awarded_to, D(k.award), k.bidders), r.contract


def test_a_broken_table_stops_the_load():
    t = {"lettings": pd.DataFrame({"opened": [DATE]}), "quarantine": pd.DataFrame({"opened": []})}
    lost = co.accounted({DATE: 1, "2026-01-16": 1}, t)
    assert lost.status == "FAIL" and co.load_status([lost]) == "stopped"


# ---- the golden drafts ----

def compare(golden, letting):
    c, about = golden["contract"], golden["about"]
    k = letting.contracts[c]
    assert {f: about[f] for f in ("call", "counties", "project", "description", "length", "completion")} == {
        f: k[f] for f in ("call", "counties", "project", "description", "length", "completion")}
    money_ = lambda d: {b: tn.number(v) for b, v in d.items()}
    assert money_(golden["totals"]) == money_(k["cover"]) == money_(k["final"])
    items = [i for i in letting.items if i["contract"] == c]
    assert len(items) == len(golden["items"])
    for i in items:
        g = golden["items"][str(i["line"])]
        assert (g["page"], g["category"], g["item"], g["name"], g["unit"]) == (i["page"], i["category"], i["item"], i["description"], i["unit"])
        assert D(g["quantity"]) == tn.number(i["quantity_printed"])
        priced = {p["bidder"]: p for p in letting.prices if p["contract"] == c and p["line"] == i["line"] and p["price_printed"]}
        assert money_(g["prices"]) == {b: tn.number(p["price_printed"]) for b, p in priced.items()}
        assert money_(g["amounts"]) == {b: tn.number(p["amount_printed"]) for b, p in priced.items()}
    subtotals = [(s["category"], s["bidder"], tn.number(s["subtotal_printed"])) for s in letting.subtotals if s["contract"] == c and s["subtotal_printed"]]
    assert [(s["category"], b, D(v)) for s in golden["subtotals"] for b, v in s["amounts"].items()] == subtotals
    assert money_(golden["results"]["totals"]) == money_(letting.apparent[c]["bids"])
    award = letting.awards[c]
    assert {golden["award"]["name"]: D(golden["award"]["total"])} == money_(award["bids"])
    assert D(golden["award"]["estimate"]) == tn.number(award["estimate_printed"])


def test_the_independent_draft_agrees_with_the_reader(tmp_path):
    _, letting, _ = load(tmp_path / "tennessee" / DATE[:4] / DATE, drawn())
    compare(tennessee_golden.draft("CNZ001", DATE, "", tmp_path), letting)
    compare(tennessee_golden.draft("CNZ002", DATE, "", tmp_path), letting)


# ---- the real files ----

GOLDEN = sorted(tennessee_golden.GOLDEN.glob("*.json"))


@pytest.fixture(scope="module")
def december():
    index = {x["file"]: x for x in map(json.loads, (keep.SOURCE / "index.jsonl").read_text().splitlines())}
    return tn.read({d: keep.read_table(index[f"tennessee/{DATE[:4]}/{DATE}/{d}.pdf"]) for d in ct.DOCUMENTS})


@real
@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_parser_reproduces_the_golden_contracts(path, december):
    compare(json.loads(path.read_text()), december)


@real
def test_changing_any_one_printed_number_is_caught(december):
    """Every 40th price in the real letting, nudged by its last digit, must fail a check that doesn't need the PDF."""
    checked = ct.item_problems(december)
    assert checked == {}
    for p in [p for p in december.prices if p["price_printed"]][::40]:
        for field in ("amount_printed", "price_printed"):
            was = p[field]
            p[field] = was[:-1] + str((int(was[-1]) + 5) % 10)
            quantity = next(i for i in december.items if (i["contract"], i["line"]) == (p["contract"], p["line"]))["quantity_printed"]
            felt = field == "amount_printed" or tn.number(quantity) * D("0.0005") > D("0.015")
            assert not felt or ct.item_problems(december), (p, field)
            p[field] = was


@real
def test_no_quarantined_letting_is_used():
    held = pd.read_csv(co.OUT / "quarantine.csv")
    used = pd.read_csv(co.CLEAN / "lettings.csv.gz")
    assert not set(held.opened) & set(used.opened) and used.opened.is_unique
