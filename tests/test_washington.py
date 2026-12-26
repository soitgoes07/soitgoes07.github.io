"""Reading and checking Washington tabulations, on small PDFs made here. The last tests use the real files, if present."""
import csv
import io
import json
from decimal import Decimal

import pandas as pd
import pytest
from test_oregon import make_pdf

from pipeline import check_washington as cw
from pipeline import checks_washington as co
from pipeline import parse_washington as wa
from pipeline import preserve_washington as keep
from pipeline import washington_golden, washington_log

STARTS, AMOUNTS, DIFFERENCES = (324, 471, 618), (321, 405, 554, 702), (471, 618, 767)
D = Decimal
# number, name lines, quantity, unit, then the estimate's and each bidder's price
ITEMS = [("PREPARATION", [(1, ["MOBILIZATION"], "", "L.S.", ("1,000.00", "900.00", "1,200.00", "2,000.00", "3,000.00"))]),
         ("OTHER ITEMS", [(2, ["TRAFFIC CONTROL", "SUPERVISOR"], "120.5000", "HR", ("10.00", "9.50", "12.00", "13.00", "14.00")),
                          (3, ["ROCK"], "2,000.0000", "TON", ("1.50", "1.25", "2.00", "2.50", "3.00"))])]
NAMES = ["FIRST PAVING INC", "SECOND BUILDERS LLC", "THIRD ROCK INC", "FOURTH CO"]
ORDINAL = ["LOW", "2ND", "3RD", "4TH"]
TITLES = ["Contract XE3685 - 25X091"]
ADDRESS = "/sites/default/files/2026-01/Contracts-bidtabulation-25X091.pdf"


def amount(quantity, price):
    return (wa.number(quantity or "1") * wa.number(price)).quantize(D("0.01"))


def page(bids, layout="current", number=1, of=1):
    """One report page for up to three bids, as (x, y, text, side) cells."""
    money = (lambda v: f"${v:,.2f}" if v >= 0 else f"-${-v:,.2f}") if layout == "current" else (lambda v: f"{v:,.2f}")
    price = (lambda t: f"${t}") if layout == "current" else (lambda t: f"{t}00")
    cells = [(298, 20, "WASHINGTON STATE DEPARTMENT OF TRANSPORTATION", "left"), (339, 30, "* * * BID CHECK REPORT * * *", "left"),
             (14, 40, "PS&E JOB NO :25X091", "left"), (618, 40, "BIDS OPENED ON : JAN 28 2026", "left"),
             (14, 50, "CONTRACT NO :XE3685", "left"), (182, 50, "REGION NO :5", "left"), (618, 50, "AWARDED ON : FEB 13 2026", "left"),
             (14, 70, "HWY :SR 020", "left"), (14, 80, "TITLE :SR 20", "left"), (82, 90, "FERRY TERMINAL", "left"), (82, 100, "25X091", "left"),
             (14, 110, "PROJECT :M00500K", "left"), (14, 120, "COUNTY(S) :ISLAND", "left"),
             (253, 135, "ENGR'S. EST.", "left"), (177, 143, "UNIT", "left"), (17, 151, "NO.", "left"), (73, 151, "EST. QUANTITY", "left"),
             (177, 151, "MEAS", "left"), (311, 151, "TOTAL AMOUNT", "right"), (244, 143, "PRICE PER UNIT/", "left")]
    if layout == "current":
        cells.append((685, 12, f"PAGE: {number} of {of}", "left"))
    for n, bid in enumerate(bids):
        cells += [(STARTS[n], 70, f"------- {ORDINAL[bid - 1]} BIDDER -------", "left"), (STARTS[n], 80, NAMES[bid - 1], "left"),
                  (STARTS[n], 90, "1 MAIN ST", "left"), (STARTS[n], 120, f"CONTRACTOR NUMBER : 10100{bid}", "left"),
                  (STARTS[n] + 4, 143, "PRICE PER UNIT/", "left"), (DIFFERENCES[n] - 14, 143, "% DIFF./", "right"),
                  (AMOUNTS[n + 1] - 10, 151, "TOTAL AMOUNT", "right"), (DIFFERENCES[n] - 12, 151, "AMT.DIFF.", "right")]
    y, sums = 165, [D(0)] * (1 + len(bids))
    for section, rows in ITEMS:
        cells.append((41, y, section, "left"))
        y += 11
        for item, names, quantity, unit, prices in rows:
            picked = [prices[0], *(prices[b] for b in bids)]
            values = [amount(quantity, p) for p in picked]
            sums = [a + b for a, b in zip(sums, values)]
            cells += [(29, y, str(item), "right"), *((41, y + 9 * k, t, "left") for k, t in enumerate(names))]
            y += 9 * len(names)
            if quantity:
                cells.append((123, y, quantity, "right"))
            cells.append((177, y, unit, "left"))
            for n, p in enumerate(picked):
                if quantity or layout == "current":
                    cells.append((AMOUNTS[n], y, price(p) if quantity else "0", "right"))
                cells.append((AMOUNTS[n], y + 9, money(values[n]), "right"))
                if n:
                    cells += [(DIFFERENCES[n - 1], y, "5.00%", "right"), (DIFFERENCES[n - 1], y + 9, money(values[n] - values[0]), "right")]
            y += 20
    for label in ("CONTRACT TOTAL", "BASE TOTAL"):
        cells.append((126, y, label, "left"))
        cells += [(AMOUNTS[n], y, money(v), "right") for n, v in enumerate(sums)]
        y += 12
    return cells


def pages(layout="current", bids=2):
    groups = [list(range(1, bids + 1))[i:i + 3] for i in range(0, bids, 3)]
    return [page(g, layout, n, len(groups)) for n, g in enumerate(groups, 1)]


def load(path):
    table, facts = keep.read_pdf(path)
    return wa.read(list(csv.DictReader(io.StringIO(table.decode()))), facts)


def check(tmp_path, drawn, titles=TITLES, address=ADDRESS):
    path = make_pdf(tmp_path / "a.pdf", drawn)
    tab = load(path)
    return tab, cw.problems(tab, titles, address, path)


def change(old, new, count=1, page_no=0, layout="current", bids=2):
    """The pages with the first `count` cells reading `old` changed to `new`."""
    drawn = pages(layout, bids)
    found = [i for i, cell in enumerate(drawn[page_no]) if cell[2] == old][:count]
    assert len(found) == count, old
    for i in found:
        x, y, _, side = drawn[page_no][i]
        drawn[page_no][i] = (x, y, new, side)
    return drawn


def bottom(text, x, y=330):
    return lambda drawn: drawn[-1].append((x, y, text, "left")) or drawn


# ---- reading ----

@pytest.mark.parametrize("layout", ["current", "older"])
def test_both_layouts_give_the_same_bids(tmp_path, layout):
    tab, wrong = check(tmp_path, pages(layout))
    assert wrong == {} and tab.unread == [] and tab.layout == layout
    assert tab.facts == dict(job="25X091", contract_printed="XE3685", region="5", opened="JAN 28 2026", awarded="FEB 13 2026", highway="SR 020",
                             counties="ISLAND", title="SR 20 FERRY TERMINAL")
    assert tab.bidders == {1: {"vendor_id": "101001", "bidder": NAMES[0]}, 2: {"vendor_id": "101002", "bidder": NAMES[1]}}
    rows = {(r["rank"], r["line"]): r for r in wa.rows(tab)}
    assert len(rows) == 9 and tab.rejected == set()
    a, b = rows[0, 1], rows[2, 2]
    assert (a["lump_sum"], a["quantity"], a["unit_price"], a["amount"], a["quantity_printed"]) == (True, 1, D(1000), D(1000), "")
    assert (b["section"], b["description"], b["unit"], b["quantity"], b["unit_price"], b["amount"]) == (
        "OTHER ITEMS", "TRAFFIC CONTROL SUPERVISOR", "HR", D("120.5"), D(12), D(1446))


@pytest.mark.parametrize("layout", ["current", "older"])
def test_bids_over_two_sets_of_pages_are_joined(tmp_path, layout):
    tab, wrong = check(tmp_path, pages(layout, 4))
    assert wrong == {} and [b["bidder"] for b in tab.bidders.values()] == NAMES
    assert tab.cells[3, 4]["amount_printed"].endswith("6,000.00") and len(tab.items) == 3


def test_a_label_over_unused_columns_doesnt_hide_the_contractor_number(tmp_path):
    drawn = pages("older", 1)
    drawn[0] += [(x, 120, "CONTRACTOR NUMBER :", "left") for x in STARTS[1:]]
    assert check(tmp_path, drawn)[0].bidders[1]["vendor_id"] == "101001"


def test_zeros_printed_where_there_is_no_column_are_ignored_but_other_numbers_arent(tmp_path):
    at = next(c[1] for c in pages(bids=1)[0] if c[2] == "$900.00")
    for text, fine in (("0.00", True), ("-100.00%", True), ("7.00", False)):
        drawn = pages(bids=1)
        drawn[0].append((AMOUNTS[2], at, text, "right"))
        assert (check(tmp_path, drawn)[1] == {}) == fine, text


@pytest.mark.parametrize("text, x, who", [("LOW BIDDER REJECTED", 300, {1}), ("2ND BIDDER REJECTED", 300, {2}), ("NOTE: ALL BIDS REJECTED.", 300, {1, 2}),
                                          ("NOTE : ALL BIDS REJECTED 2ND BIDDER REJECTED", 300, {1, 2}),
                                          ("BID PROPOSAL REJECTED 2/13/2026", 480, {2}), ("BID PROPOSAL REJECTED", 330, {1})])
def test_every_way_wsdot_marks_a_rejection(tmp_path, text, x, who):
    tab, wrong = check(tmp_path, bottom(text, x)(pages()))
    assert tab.rejected == who and wrong == {}


def test_a_date_for_all_bids_rejected_rejects_every_bid(tmp_path):
    tab, wrong = check(tmp_path, change("AWARDED ON : FEB 13 2026", "ALL BIDS REJECTED : FEB 13 2026"))
    assert tab.rejected == {1, 2} and tab.facts["all_rejected"] == "FEB 13 2026" and wrong == {}


def test_a_rejected_bidder_with_no_rank_gets_a_number_of_its_own(tmp_path):
    tab, wrong = check(tmp_path, change("------- 2ND BIDDER -------", "------- REJECTED BIDDER -------"))
    assert list(tab.bidders) == [1, 101] and tab.rejected == {101} and wrong == {}


def test_an_unknown_remark_fails_and_a_known_one_is_kept(tmp_path):
    tab, wrong = check(tmp_path, bottom("Failed to Executed", 330)(pages()))
    assert wrong == {} and tab.rejected == set() and tab.remarks == ["Failed to Executed, under bid 1"]
    assert "No unread lines" in check(tmp_path, bottom("BID WITHDRAWN 7.00", 330)(pages()))[1]


def with_alternate(combined, layout="current"):
    """The same job with an optional part, A1. `combined` is how many totals include it."""
    drawn = pages(layout)[0]
    y = max(c[1] for c in drawn) + 14
    extra = ("500.00", "400.00", "600.00")
    drawn[:] = [c for c in drawn if c[2] != "CONTRACT TOTAL"]
    base = [D("5205.00"), D("4544.75"), D("6646.00")]
    at = next(c[1] for c in drawn if c[2] == "BASE TOTAL") - 12
    drawn[:] = [c for c in drawn if c[1] != at]
    drawn += [(41, y, "ALTERNATE A1", "left"), (41, y + 10, "OTHER ITEMS", "left"), (29, y + 20, "4", "right"), (41, y + 20, "SIGNS", "left"),
              (177, y + 30, "L.S.", "left"), (126, y + 52, "ALTERNATE A1 TOTAL", "left")]
    for n, v in enumerate(extra):
        drawn += [(AMOUNTS[n], y + 39, f"${v}", "right"), (AMOUNTS[n], y + 52, f"${v}", "right")]
        for k, label in enumerate(combined):
            drawn.append((AMOUNTS[n], y + 64 + 12 * k, f"${base[n] + D(v):,}", "right"))
    drawn += [(33, y + 64 + 12 * k, label, "left") for k, label in enumerate(combined)]
    return [drawn]


@pytest.mark.parametrize("label", ["BASE + A1 CONTRACT TOTAL", "BASE + A1 CONTRACT TOTAL (A)", "BASE + A1 CONTRACT TOTAL (A"])
def test_a_job_with_an_alternate_uses_the_one_combined_total(tmp_path, label):
    tab, wrong = check(tmp_path, with_alternate([label]))
    assert wrong == {} and wa.bid_total(tab, 1) == ("BASE + A1", "$4,944.75") and tab.items[4]["part"] == "A1"


def test_several_combined_totals_hold_the_contract(tmp_path):
    drawn = with_alternate(["BASE + A1 CONTRACT TOTAL", "BASE + A1 + A2 CONTRACT TOTAL"])
    assert "nothing says which was compared" in check(tmp_path, drawn)[1][cw.ORDER[6]]


def ranking(rows, heading=True):
    cells = [(12, 30, "PS&E JOB NO: 25X091", "left"), (209, 30, "* * * ALTERNATE COMBINATION BIDS * * *", "left"), (295, 60, "HWY: SR 005", "left")]
    if heading:
        cells += [(12, 75, "Rank Dollar Amount", "left"), (212, 75, "Base + Alternate", "left"), (362, 75, "Contractor", "left")]
    for n, (total, parts, name) in enumerate(rows):
        cells += [(27, 90 + 30 * n, str(n + 1), "left"), (98, 90 + 30 * n, total, "left"), (212, 90 + 30 * n, parts, "left"),
                  (362, 90 + 30 * n, name, "left"), (362, 100 + 30 * n, "1 MAIN ST, SUITE 200 OLYMPIA WA", "left")]
    return cells


@pytest.mark.parametrize("heading", [True, False])
def test_the_ranking_of_alternates_must_match_the_totals(tmp_path, heading):
    drawn = with_alternate(["BASE + A1 CONTRACT TOTAL (A)"])
    good = [("$4,944.75", "BASE + A1", NAMES[0]), ("$7,246.00", "BASE + A1", NAMES[1])]
    tab, wrong = check(tmp_path, [*drawn, ranking(good, heading)])
    assert wrong == {} and [c[2] for c in tab.combinations] == ["BASE + A1"] * 2
    longer = [(good[0][0], good[0][1], NAMES[0] + "ORPORATED"), good[1]]
    assert check(tmp_path, [*drawn, ranking(longer, heading)])[1] == {}         # the older form cuts a long name short
    wrong = check(tmp_path, [*drawn, ranking([("$4,944.76", *good[0][1:]), good[1]], heading)])[1]
    assert "isn't in the tables" in wrong[cw.ORDER[6]]


# ---- checks ----

@pytest.mark.parametrize("old, new, fails", [
    ("120.5000", "120.6000", [4]), ("$9.50", "$9.60", [4]), ("$1,144.75", "$1,144.77", [4, 5, 6]), ("-$60.25", "-$61.75", [5]),
    ("$4,544.75", "$4,544.76", [6]), ("$5,205.00", "$5,205.01", [6]), ("2ND BIDDER", None, None)])
def test_each_changed_number_is_caught(tmp_path, old, new, fails):
    if new is None:
        drawn = change("------- 2ND BIDDER -------", "------- 3RD BIDDER -------")
        fails = [7]
    else:
        drawn = change(old, new)
    assert [cw.ORDER.index(k) for k in check(tmp_path, drawn)[1]] == fails


def test_a_missing_amount_is_caught(tmp_path):
    drawn = [[c for c in pages()[0] if c[2] != "$1,446.00"]]
    assert cw.ORDER[3] in check(tmp_path, drawn)[1]


def test_a_skipped_item_number_is_named(tmp_path):
    drawn = pages()[0]
    drawn = [[(x, y, "5", side) if (x, t) == (29, "3") else (x, y, t, side) for x, y, t, side in drawn]]
    tab, wrong = check(tmp_path, drawn)
    assert wrong == {} and cw.skipped_numbers(tab) == [3, 4]
    t = tables([tab])[2]
    assert t["contracts"].skipped_items[0] == "3, 4" and t["contracts"].flag_item_number_skipped[0]
    assert (washington_log.change_log(t).rule == "Item number skipped").sum() == 1
    odd = next(c for c in co.notes(t, []) if c.name == "Item numbers run without a gap")
    assert odd.status == "FAIL" and "XE3685" in odd.detail


def test_a_skipped_item_that_was_priced_still_holds_the_contract(tmp_path):
    drawn = pages()[0]
    rock = next(c[1] for c in drawn if c[2] == "SUPERVISOR")
    gone = [c for c in drawn if not rock - 12 < c[1] < rock + 20]           # item 2 disappears, but the totals include it
    assert list(check(tmp_path, [gone])[1]) == [cw.ORDER[6]]


def test_the_wrong_contract_is_caught(tmp_path):
    wrong = check(tmp_path, pages(), ["Contract XE3558 - 24B002"], ADDRESS.replace("25X091", "24B002"))[1]
    assert list(wrong) == [cw.ORDER[1]]


def sheet(lines, total):
    """A tabulation with that many lines of 1 x 0.335, each printed as 0.34."""
    n = range(1, lines + 1)
    return wa.Tabulation("older", 1, facts=dict(job="25X091", contract_printed="XE3685"), bidders={1: dict(vendor_id="1", bidder="A")},
                         items={i: dict(part="BASE", section="", description="ROCK", unit="TON", quantity_printed="1.0000", page=1) for i in n},
                         cells={(i, r): dict(price_printed="0.3350", amount_printed="0.34", page=1) for i in n for r in (0, 1)},
                         totals={("ALL", 0): f"{D('0.34') * lines}", ("ALL", 1): total})


@pytest.mark.parametrize("lines, total, accepted", [(2, "0.67", True), (4, "1.34", True), (6, "2.01", False), (40, "13.40", False),
                                                    (2, "0.69", False), (4, "1.35", False), (4, "1.37", False)])
def test_a_total_may_be_a_cent_or_two_off_only_if_rounding_explains_it(lines, total, accepted):
    """Rounding explains 6 lines (3 cents) and 40 lines (20 cents) too, but that's past the limit. The others are close but not explained."""
    tab = sheet(lines, total)
    assert (cw.total_problems(tab, [0, 1]) == []) == accepted
    if accepted:
        t = tables([tab])[2]
        off = t["part_totals"][t["part_totals"].total_minus_lines != 0]
        assert t["contracts"].flag_total_rounded_once[0] and list(off.total) == [D(total)] and t["bidders"].total[0] == D(total)
        assert co.rounding(t).status == "PASS" and (washington_log.change_log(t).rule == "Total rounded once").sum() == 1


def test_the_drift_alarm_asks_for_a_look_and_holds_nothing_up(tab):
    t = tables([tab])[2]
    year = dict(year=2025, files=100, bids_per_contract=3.0, rows_per_bid=50.0)
    status = lambda *years: co.drift(t, pd.DataFrame([year | y for y in years])).status
    t["bid_items"]["unit"] = "TON"
    assert status({}, {"year": 2026, "files": 3}) == "PASS"         # the newest year has just begun
    assert status({"files": 3}, {"year": 2026}) == "ALERT" and status({"rows_per_bid": 90.0}) == "ALERT"
    t["bid_items"].loc[0, "unit"] = "FURLONG"
    assert "FURLONG" in co.drift(t, pd.DataFrame([year])).detail
    assert co.load_status([co.Check("a", "PASS", ""), co.Check("b", "ALERT", "")]) == "passed"


def test_two_lines_rounded_first_or_last():
    """3 x 0.335 and 1 x 0.335: rounded first 1.01 + 0.34 = 1.35, rounded once 1.34."""
    half_up = lambda q, p: (wa.number(q) * wa.number(p)).quantize(D("0.01"), "ROUND_HALF_UP")
    assert half_up("3", "0.335") + half_up("1", "0.335") == D("1.35")
    tab = wa.Tabulation("older", 1, items={1: dict(part="BASE", quantity_printed="3.0000"), 2: dict(part="BASE", quantity_printed="1.0000")},
                        cells={(1, 1): dict(price_printed="0.3350", amount_printed="1.01"), (2, 1): dict(price_printed="0.3350", amount_printed="0.34")})
    for printed, problem in (("1.35", False), ("1.34", False), ("1.33", True), ("1.36", True)):
        tab.totals = {("ALL", 1): printed}
        assert bool(cw.total_problems(tab, [1])) == problem, printed


def test_a_cut_off_difference_must_match_every_printed_digit():
    assert cw.same_difference(D("10831607.84"), "0,831,607.84") and cw.same_difference(D("60.25"), "-$60.25")
    assert not cw.same_difference(D("10831607.84"), "0,831,607.85") and not cw.same_difference(D("9831607.84"), "831,607.84")


def test_unreadable_files_are_reported(tmp_path):
    drawn = pages() + [[]]
    tab, wrong = check(tmp_path, drawn)
    assert wrong == {} and tab.blank_pages == 1                    # an empty last page is skipped
    drawn = pages() + [[(40, 40, "short", "left")]]
    assert check(tmp_path, drawn)[1] == {cw.ORDER[0]: cw.UNREADABLE["no text"]}
    words = [dict(text="(cid:12)", page="1", x0="1", x1="2", top="3")] * 9
    assert wa.read(words, dict(pages=1, characters=[99], marks=[0])).layout == "scrambled"


def test_contract_numbers_ignore_leading_zeros_and_blanks():
    assert [wa.contract_key(t) for t in ("008967", "xe3747", "(-)", "NONE", "")] == ["8967", "XE3747", "", "", ""]


def test_any_letter_that_cant_be_read_holds_the_contract(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", pages())
    table, facts = keep.read_pdf(path)
    words = list(csv.DictReader(io.StringIO(table.decode())))
    next(w for w in words if w["text"] == "AWARDED")["text"] = "(cid:36)(cid:47)(cid:47)"
    assert cw.ORDER[2] in cw.problems(wa.read(words, facts), TITLES, ADDRESS, path)


# ---- the bid histories ----

def history(totals, printed_on="2026-06-01", file="h/BidHistory2026.pdf", codes=("", ""), vendors=("101001", "101002"), estimate="$5,205.00"):
    return dict(contract="XE3685", job="25X091", opened="2026-01-28", awarded="2026-02-13", estimate_printed=estimate, counties="ISLAND", page=7,
                printed_on=printed_on, file=file,
                bids=[dict(rank=n + 1, reject_code=c, vendor_id=v, bidder=NAMES[n], total_printed=t) for n, (t, c, v) in enumerate(zip(totals, codes, vendors))])


SAME = ("$4,544.75", "$6,646.00")


def test_the_latest_printed_history_wins_and_only_real_differences_are_reported():
    old, new = history(SAME, "2025-01-01", "z.pdf"), history(SAME, "2026-01-01", "a.pdf", vendors=("999", "SUB"))
    merged, differ = co.merge_histories([new, old])
    assert differ == [] and merged["XE3685", "25X091"] is new
    empty = history((), "2027-01-01")
    assert co.merge_histories([new, empty])[0]["XE3685", "25X091"] is new
    assert co.merge_histories([old, history(("$4,544.75", "$6,646.01"))])[1] == ["XE3685"]


def test_a_history_for_another_job_with_the_same_number_isnt_used(tmp_path):
    tab = load(make_pdf(tmp_path / "a.pdf", pages()))
    assert co.find_history(tab, "XE3685", {("XE3685", "25X091"): "page"}) == "page"
    assert co.find_history(tab, "XE3685", {("XE3685", "19A001"): "page"}) is None


def test_a_history_with_no_contract_number_is_found_by_its_job():
    merged, _ = co.merge_histories([history(SAME) | {"contract": "NONE"}])
    assert list(merged) == [("25X091", "25X091")]


# ---- the tables and the log ----

@pytest.fixture
def tab(tmp_path):
    return load(make_pdf(tmp_path / "a.pdf", bottom("2ND BIDDER REJECTED", 300)(pages())))


def tables(tabs, wrong=None, page_=None):
    files = {f"w/{n}.pdf": dict(file=f"w/{n}.pdf", sha256=str(n), url="https://wsdot.wa.gov" + ADDRESS, downloaded_at="d") for n in range(len(tabs))}
    places = {f: [dict(title=TITLES[0], year=2026, page="january")] for f in files}
    results = [(f, t, wrong or {}) for f, t in zip(files, tabs)]
    return files, results, co.build(results, files, places, {("XE3685", "25X091"): page_} if page_ else {})


def test_a_good_contract_is_used_with_its_estimate_apart(tab):
    t = tables([tab], page_=history(SAME, codes=("", "D")))[2]
    assert [len(t[k]) for k in ("contracts", "bidders", "bid_items", "estimate_items", "quarantine")] == [1, 2, 6, 3, 0]
    c, b = t["contracts"].iloc[0], t["bidders"]
    assert (c.opened, c.estimate, c.rejected_bidders, c.flag_estimate_differs, c.flag_rejections_differ) == ("2026-01-28", D(5205), 1, False, False)
    assert list(b.total) == [D("4544.75"), D(6646)] and list(b.rejected) == [False, True] and list(b.history_reject_code) == ["", "D"]


@pytest.mark.parametrize("theirs, off", [("$6,646.01", "0.01"), ("$6,645.98", "-0.02")])
def test_a_bid_a_cent_or_two_off_the_history_is_used_and_flagged(tab, theirs, off):
    t = tables([tab], page_=history(("$4,544.75", theirs), codes=("", "D")))[2]
    assert t["contracts"].flag_history_cents_off[0] and not t["contracts"].flag_rejections_differ[0]
    b = t["bidders"]
    assert list(b.total) == [D("4544.75"), D(6646)] and list(b.history_minus_total) == [0, D(off)] and b.history_reject_code[1] == "D"
    assert (washington_log.change_log(t).rule == "Bid a cent or two off the bid history").sum() == 1


def test_a_bigger_difference_is_used_only_with_the_exact_totals_approved(tab):
    yes = {("XE3685", 2, D(6646), D(6664))}
    page_ = history(("$4,544.75", "$6,664.00"), codes=("", "D"))
    files, results, _ = tables([tab])
    places = {f: [dict(title=TITLES[0], year=2026, page="january")] for f in files}
    load = lambda approved: co.build(results, files, places, {("XE3685", "25X091"): page_}, approved)
    t = load(yes)
    c = t["contracts"].iloc[0]
    assert c.flag_history_differs and not c.flag_history_cents_off and t["bidders"].total[1] == D(6646) and t["bidders"].history_minus_total[1] == 18
    assert (washington_log.change_log(t).rule == "Bid history differs, tabulation used").sum() == 1
    for other in (set(), {("XE3685", 2, D(6646), D(6665))}, {("XE3685", 1, D(6646), D(6664))}, {("XE3690", 2, D(6646), D(6664))}):
        assert len(load(other)["contracts"]) == 0


def test_the_approved_list_leaves_out_the_two_contracts_still_held():
    approved = co.reviewed()
    assert len({c for c, *_ in approved}) == 43 and not {"9403", "9803"} & {c for c, *_ in approved}
    assert all(abs(a - b) > co.HISTORY_LIMIT for _, _, a, b in approved)


def test_a_near_total_under_another_rank_isnt_a_match(tab):
    page_ = history(("$6,646.01", "$4,544.76"))
    assert co.pair_bids(tab, page_)[0] == {}
    pairs, more, fewer = co.pair_bids(tab, history(("$4,544.75", "$4,544.76")))
    assert list(pairs) == [1] and more == [D("4544.76")] and fewer == [D(6646)]


@pytest.mark.parametrize("codes, rejected, by, differ", [
    (("", "D"), [False, True], ["", "tabulation and bid history"], False), (("", ""), [False, True], ["", "tabulation"], True),
    (("*", "D"), [False, True], ["", "tabulation and bid history"], False), (("", "*"), [False, True], ["", "tabulation"], True),
    (("D", "E"), [True, True], ["bid history", "tabulation and bid history"], True), (("X", "D"), [False, True], ["", "tabulation and bid history"], True)])
def test_either_document_can_reject_a_bid_and_a_star_cant(tab, codes, rejected, by, differ):
    """The tabulation rejects bid 2."""
    t = tables([tab], page_=history(SAME, codes=codes))[2]
    c = t["contracts"].iloc[0]
    assert list(t["bidders"].rejected) == rejected and list(t["bidders"].rejected_by) == by and c.flag_rejections_differ == differ
    assert (c.bidders, c.rejected_bidders, c.standing_bidders) == (2, sum(rejected), 2 - sum(rejected))
    assert len(t["bid_items"]) == 6                                  # a rejected bid keeps its prices


def test_rejected_bids_are_kept_with_their_context(tab):
    r = tables([tab], page_=history(SAME, codes=("", "D")))[2]["rejected_bids"]
    assert len(r) == 1
    r = r.iloc[0]
    assert (r.bid_no, r.total, r.lowest_standing_total, r.below_lowest_standing, r.all_bids_rejected) == (2, D(6646), D("4544.75"), False, False)
    assert (r.bids_received, r.bids_standing, r.percent_over_estimate) == (2, 1, D("27.68"))         # 6646 / 5205
    r = tables([tab], page_=history(SAME, codes=("D", "D")))[2]["rejected_bids"]
    assert len(r) == 2 and all(r.all_bids_rejected) and list(r.lowest_standing_total) == ["", ""]


def test_history_differences_hold_a_bid_but_only_flag_the_estimate_and_codes(tab):
    t = tables([tab], page_=history(("$4,544.75", "$6,646.03")))[2]
    assert len(t["contracts"]) == 0 and co.HISTORY_CHECK in t["quarantine"].quarantined_because[0] and len(t["quarantine_items"]) == 9
    c = tables([tab], page_=history(SAME, estimate="$5,000.00"))[2]["contracts"].iloc[0]
    assert c.flag_estimate_differs and c.flag_rejections_differ and c.estimate == D(5205)


def test_two_different_files_for_one_contract_are_both_held(tab):
    files, _, t = tables([tab, tab])
    assert len(t["contracts"]) == 0 and len(t["quarantine"]) == 2
    jobs = [("a", f) for f in files] + [("a", "gone.pdf")]
    assert co.accounted(jobs, files, t, {"gone.pdf"}).status == "PASS" and co.accounted(jobs, files, t, set()).status == "FAIL"


def test_every_change_is_logged_and_every_column_labeled(tab, tmp_path):
    t = tables([tab], page_=history(SAME, codes=("", "D")))[2]
    rules = washington_log.write(t, "test", "passed", tmp_path / "log").set_index("rule").rows_affected
    assert rules["Printed text turned into numbers"] == 9 and rules["Rejected bid marked"] == 1 and rules["Contract held in quarantine"] == 0
    guide = pd.read_csv(tmp_path / "log/column_guide.csv")
    assert len(guide) == sum(len(x.columns) for x in t.values())
    with pytest.raises(KeyError):
        washington_log.column_guide({"contracts": t["contracts"].assign(surprise=1)})
    held = washington_log.change_log(tables([tab], {"No unread lines": "1 line"})[2])
    assert list(held[held.rule == "Contract held in quarantine"].rows) == [9]


def test_a_changed_source_number_is_caught(tab, tmp_path, monkeypatch):
    t = tables([tab])[2]
    words = list(csv.DictReader(io.StringIO(keep.read_pdf(tmp_path / "a.pdf")[0].decode())))
    monkeypatch.setattr(co, "read_table", lambda line: words)
    assert co.unchanged(t, {"w/0.pdf": None}).status == "PASS"
    t["bid_items"].loc[0, "amount_printed"] = "$900.01"
    assert co.unchanged(t, {"w/0.pdf": None}).status == "FAIL"


# ---- the golden drafts ----

@pytest.mark.parametrize("layout", ["current", "older"])
def test_the_draft_and_the_reader_agree_without_sharing_code(tmp_path, layout):
    make_pdf(tmp_path / "a.pdf", bottom("4TH BIDDER REJECTED", 300)(pages(layout, 4)))
    compare(washington_golden.draft("XE3685", "a.pdf", "", tmp_path), load(tmp_path / "a.pdf"))


def compare(golden, tab):
    assert {r: (b["name"], b["contractor_number"]) for r, b in golden["bidders"].items()} == {
        str(r): (b["bidder"], b["vendor_id"]) for r, b in tab.bidders.items()}
    assert set(golden["rejected"]) == {str(r) for r in tab.rejected}
    assert {r: D(v) for r, v in golden["totals"].items()} == {str(r): wa.number(wa.bid_total(tab, r)[1]) for r in [0, *tab.bidders]}
    ours, theirs = {}, {}
    for r in wa.rows(tab):
        ours[str(r["line"]), str(r["rank"])] = (r["section"], r["description"], r["unit"], None if r["lump_sum"] else r["quantity"],
                                                None if r["lump_sum"] else r["unit_price"], r["amount"])
    for line, i in golden["items"].items():
        for rank, a in i["amounts"].items():
            theirs[line, rank] = (i["section"], i["name"], i["unit"], D(i["quantity"]) if i["quantity"] else None,
                                  D(i["prices"][rank]) if i["quantity"] else None, D(a))
    assert ours == theirs
    about = golden["about"]
    assert wa.contract_key(tab.facts["contract_printed"]) == about["contract"] and tab.facts["job"] == about["job"]
    assert wa.calendar(tab.facts["opened"]) == wa.calendar(about["opened"]) and tab.facts["counties"] == about["counties"]


# ---- the real files ----

real = pytest.mark.skipif(not (co.CLEAN / "contracts.csv.gz").exists(), reason="the downloads are only on the owner's computer")
GOLDEN = sorted(washington_golden.GOLDEN.glob("*.json"))


@real
@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_parser_reproduces_the_golden_contracts(path):
    golden = json.loads(path.read_text())
    index = {x["file"]: x for x in map(json.loads, (keep.SOURCE / "index.jsonl").read_text().splitlines())}
    line = index[golden["file"]]
    compare(golden, wa.read(keep.read_table(line), line))


@real
def test_the_load_uses_no_contract_twice_and_no_quarantined_one():
    c, q = (pd.read_csv(co.CLEAN / f"{n}.csv.gz", dtype=str, keep_default_na=False) for n in ("contracts", "quarantine"))
    assert not c.contract.duplicated().any() and not set(c.raw_file) & set(q.raw_file)
    items = pd.read_csv(co.CLEAN / "bid_items.csv.gz", dtype=str, keep_default_na=False)
    assert set(items.contract) == set(c.contract)
