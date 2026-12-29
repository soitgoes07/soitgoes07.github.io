"""The FP&A case study's filings: copy, parser, checks and log, on small made-up pages. The last tests use the real files."""
import hashlib
import json
import stat
from decimal import Decimal

import pytest

from pipeline import checks_fpa as cf
from pipeline import fetch_fpa, fpa_golden, fpa_log
from pipeline import parse_fpa as pf
from pipeline import preserve_fpa as pr
from pipeline.parse_texas import ParseError

D = Decimal
QUARTER = {"file": "q.htm", "company": "ppg", "kind": "quarter", "period": "2026Q1"}
JANUARY = {"file": "j.htm", "company": "shw", "kind": "january", "plan_year": 2021}


def row(*cells):
    return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


def segment(name, parts, now="$110", before="$100", split_after=None):
    rows = [row("$ in millions", "1Q 2026", "1Q 2025", "YOY change"), row("Net sales (a)", now, before, "+10%")]
    rows += [row(label, "", "", value) for label, value in parts] + [row("Segment income", "$9", "$8", "+1%")]
    if split_after:                                 # a page break cuts the table in two
        rows.insert(split_after, "</table><p>12</p><table>")
    return f"<p>{name} Segment</p><table>{''.join(rows)}</table>"


PARTS = [("Sales volumes", "—%"), ("Selling prices", "+12%"), ("Foreign currency translation", "(2)%")]


def release(first=PARTS, total="$330", **options):
    top = f"<table>{row('$ in millions, except EPS', '1Q 2026', '1Q 2025', 'x')}{row('Net sales', total, '$300', '+10%')}</table>"
    return (top + segment("Global Architectural Coatings", first, **options) + segment("Performance Coatings", PARTS)
            + segment("Industrial Coatings", PARTS) + "<p>Outlook</p>")


def filing(tmp_path, page, about):
    path = tmp_path / about["file"]
    path.write_text(page, encoding="utf-8")
    out = tmp_path / "source"
    out.mkdir(exist_ok=True)
    return pf.Filing(pr.preserve_file((path, out)), about)


def january(low="26.40", text="$26.40 to $27.20", extra="2.53"):
    head = "<td></td><td colspan=2>Year Ended<br>December 31, 2020</td><td></td><td colspan=2>Year Ended<br>December 31, 2021</td>"
    return (f"<p>For\nthe full year 2021, we expect net sales to increase mid-to-high single digits compared to 2020. We expect "
            f"adjusted diluted net income per share guidance to be in the range</p><p>of {text} per share.</p><table><tr>{head}"
            "<td></td></tr><tr><td></td><td>Pre-Tax</td><td>After-<br>Tax</td><td></td><td>Low</td><td>High</td></tr>"
            + row("Diluted net income per share", "", "22.08", "", "23.87", "24.67")
            + row("Amortization", "3.31", "2.50", "", extra, "2.53")
            + row("Adjusted diluted net income per share", "", "24.58", "", low, "27.20") + "</table>")


# ---- the untouched copy ----

def test_the_copy_keeps_every_character_and_place(tmp_path):
    page = "<p>A&nbsp;b</p><table><tr><td colspan=3>x</td><td style='display: none'>y</td></tr><tr><td>1<td>2</tr></table><script>no</script>"
    path = tmp_path / "a.htm"
    path.write_text(page)
    assert pr.page_rows(path) == [
        [1, "", "", "", "", "", "", "A\xa0b"], [2, 1, 1, 1, 1, 3, "", "x"], [3, 1, 1, 2, 4, 1, "yes", "y"],
        [4, 1, 2, 1, 1, 1, "", "1"], [5, 1, 2, 2, 2, 1, "", "2"]]


def test_the_copy_is_read_only_and_never_overwritten(tmp_path):
    path = tmp_path / "a.htm"
    path.write_text("<p>one</p>")
    table = pr.preserve_file((path, tmp_path))
    assert stat.S_IMODE(table.stat().st_mode) == 0o444
    path.write_text("<p>two</p>")
    with pytest.raises(ParseError, match="not overwritten"):
        pr.preserve_file((path, tmp_path))


def test_stops_on_a_changed_or_unlisted_raw_file(tmp_path):
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec/a.htm").write_text("x")
    about = {"file": "a.htm", "url": "https://www.sec.gov/a"}
    entry = {"file": "sec/a.htm", "url": about["url"], "sha256": hashlib.sha256(b"x").hexdigest()}
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps(entry) + "\n")
    assert len(pr.files(tmp_path, [about])) == 1
    with pytest.raises(ParseError, match="came from"):
        pr.files(tmp_path, [about | {"url": "https://www.sec.gov/b"}])
    with pytest.raises(ParseError, match="isn't in the manifest"):
        pr.files(tmp_path, [about | {"file": "b.htm"}])
    (tmp_path / "sec/a.htm").write_text("changed")
    with pytest.raises(ParseError, match="SHA-256"):
        pr.files(tmp_path, [about])


def test_only_filings_not_yet_saved_are_downloaded(tmp_path):
    first, *rest = fetch_fpa.filings()
    (tmp_path / "manifest.jsonl").write_text(json.dumps({"file": f"sec/{first['file']}"}) + "\n")
    assert fetch_fpa.missing(tmp_path) == rest
    assert len({f["file"] for f in [first, *rest]}) == 20
    assert all(f["url"].startswith(("https://www.sec.gov/Archives/edgar/data/", "https://data.sec.gov/")) for f in [first, *rest])


# ---- the parser ----

@pytest.mark.parametrize("text, value", [("(3)%", "-3"), ("+2%", "2"), ("—%", "0"), ("$3,838", "3838"), (".48", "0.48"),
                                         ("(.54", "-0.54"), ("-1%", "-1")])
def test_printed_numbers(text, value):
    assert pf.number(text) == D(value)


def test_words_are_not_numbers():
    with pytest.raises(ParseError):
        pf.number("n/a")


def test_a_quarter_keeps_a_table_that_a_page_break_cut_in_two(tmp_path):
    whole = pf.quarter(filing(tmp_path, release(), QUARTER))
    (tmp_path / "two").mkdir()
    cut = pf.quarter(filing(tmp_path / "two", release(split_after=4), QUARTER))
    values = [[(f["kind"], f["period"], f["line"], f["value"]) for f in some] for some in (whole, cut)]
    assert values[0] == values[1]
    assert ("part: volume", "2026Q1", "Global Architectural Coatings", D(0)) in values[0]
    assert sum(f["kind"] == "sales" for f in whole) == 8


def test_an_unknown_part_stops_the_load(tmp_path):
    with pytest.raises(ParseError, match="don't know"):
        pf.quarter(filing(tmp_path, release(first=[("Product mix", "+1%")]), QUARTER))


def test_a_release_for_another_quarter_stops_the_load(tmp_path):
    with pytest.raises(ParseError, match="table starts"):
        pf.quarter(filing(tmp_path, release(), QUARTER | {"period": "2026Q2"}))


def test_january_reads_the_table_and_a_sentence_cut_by_a_page_break(tmp_path):
    page = filing(tmp_path, january(), JANUARY)
    found = {(f["kind"], f["period"], f["line"]): f["value"] for f in pf.profit(page) + pf.range_in_text(page)}
    assert found["profit", "2020", "adjusted"] == D("24.58")
    assert found["profit", "2020", "adjustment"] == D("2.50")               # after tax, not before
    assert found["profit plan low", "2021", "adjusted"] == found["profit plan low, in words", "2021", "adjusted"] == D("26.40")
    assert pf.sales_plan(page)[0]["as_printed"].endswith("increase mid-to-high single digits")


# ---- the checks catch planted errors ----

def frame(figures):
    return pf.pd.DataFrame(figures, columns=pf.FIGURES)


def test_adjustments_and_text_ranges_are_checked(tmp_path):
    def results(name, **change):
        (tmp_path / name).mkdir()
        page = filing(tmp_path / name, january(**change), JANUARY)
        f = frame(pf.profit(page) + pf.range_in_text(page))
        return cf.adjustments_add_up(f).status, cf.text_matches_table(f).status
    assert results("good") == ("PASS", "PASS")
    assert results("adjustment", extra="2.55") == ("FAIL", "PASS")
    assert results("text", text="$26.50 to $27.20") == ("PASS", "FAIL")


def test_parts_and_segments_are_checked(tmp_path):
    def results(name, **change):
        (tmp_path / name).mkdir()
        f = frame(pf.quarter(filing(tmp_path / name, release(**change), QUARTER)))
        return cf.parts_add_up(pf.splits(f)).status, cf.segments_sum(f).status
    assert results("good") == ("PASS", "PASS")
    assert results("part", first=[("Selling prices", "+12%")]) == ("FAIL", "PASS")
    assert results("total", total="$333") == ("PASS", "FAIL")


def test_the_leftover_and_the_dollar_range(tmp_path):
    s = pf.splits(frame(pf.quarter(filing(tmp_path, release(first=[("Selling prices", "+9%")]), QUARTER))))
    s = s[s.segment == "Global Architectural Coatings"].set_index("part")
    assert (s.dollars["price"], s.dollars_low["price"], s.dollars_high["price"]) == (D(9), D("8.5"), D("9.5"))
    assert s.dollars["rounding and other"] == 1
    assert s.listed["volume"] == "not listed" and s.dollars["volume"] is None


def test_a_moved_or_changed_figure_is_caught(tmp_path):
    page = filing(tmp_path, release(), QUARTER)
    f = frame(pf.quarter(page))
    preserved = [(tmp_path / "source/q.csv.gz", None, QUARTER)]
    assert cf.in_place(f, preserved).status == "PASS"
    for column, value in (("value", D(1)), ("as_printed", "9"), ("block", 1)):
        broken = f.copy()
        broken.at[5, column] = value
        assert cf.in_place(broken, preserved).status == "FAIL", column


def test_what_stops_a_load_and_what_leaves_it_provisional():
    good, copy = cf.Check("anything", "PASS", ""), cf.Check("Every figure is where we say it is", "FAIL", "")
    assert cf.load_status([good]) == "passed"
    assert cf.load_status([good, cf.Check("PPG's parts add up to its sales change", "FAIL", "")]) == "provisional"
    assert cf.load_status([good, copy]) == "stopped"


# ---- the real filings ----

real = pytest.mark.skipif(not (pr.RAW / "sec/fpa_ppg_10k_2025.htm").exists(), reason="the filings are only on the owner's Mac")


@pytest.fixture(scope="module")
def loaded():
    preserved = pr.preserve()
    return preserved, pf.clean(preserved)


@real
def test_every_check_passes(loaded):
    results = cf.run(*loaded)
    assert {c.name: c.detail for c in results if c.status != "PASS"} == {}
    assert len(results) == 15


@real
def test_real_errors_are_caught(loaded):
    """Change one real figure at a time; the check that should notice must fail."""
    preserved, t = loaded
    f, tables = t["figures"], {x["kind"]: table for table, _, x in preserved}
    filings = [x for _, _, x in preserved]

    def changed(by, **where):
        g = f.copy()
        some = g[[all(getattr(r, k) == v for k, v in where.items()) for r in g.itertuples()]]
        assert len(some) == 1
        g.at[some.index[0], "value"] += D(by)
        return g
    tenK = dict(file="fpa_ppg_10k_2025.htm", kind="sales", period="2025", line="Industrial Coatings")
    assert cf.tagged_match(changed(1, **tenK), pr.read(tables["tagged"])).status == "FAIL"
    assert cf.quarters_sum(changed(3, **tenK)).status == "FAIL"
    quarter = dict(file="fpa_ppg_1q2026.htm", kind="sales", period="2025Q1", line="Industrial Coatings")
    assert cf.restated(changed(1, **quarter)).status == "FAIL"
    result = dict(file="fpa_shw_2021-01-28.htm", kind="profit", period="2020", line="reported")
    assert cf.next_release(changed("0.05", **result), filings).status == "FAIL"
    assert cf.company_facts(changed("0.01", **result), pr.read(tables["facts"]), "2021-04-27").status == "FAIL"
    part = dict(file="fpa_ppg_10k_2025.htm", kind="part: price", period="2025", line="PPG total")
    assert cf.segments_agree_with_company(pf.splits(changed(3, **part))).status == "FAIL"
    assert cf.direction_words(changed(-3, **part)).status == "FAIL"


@real
def test_the_split_and_the_scoring_rule(loaded):
    card = loaded[1]["scorecard"].set_index(["measure", "year"])
    assert card.plan_low["adjusted", 2021] == D("26.40") / 3
    assert set(card.split_divisor.drop([("adjusted", 2021), ("reported", 2021)])) == {1}
    assert card.verdict["reported", 2024] == "inside"           # exactly at the top of its range
    for r in card.itertuples():
        assert r.verdict == ("inside" if r.plan_low <= r.result <= r.plan_high else "above" if r.result > r.plan_high else "below")


@real
def test_every_column_is_labeled_and_every_rule_is_used(loaded):
    t = loaded[1]
    guide = fpa_log.column_guide(t)
    assert set(guide.origin) == {"The filing, unchanged", "Calculated by us"}
    assert (fpa_log.rules_table(fpa_log.change_log(t)).rows_affected > 0).all()
    with pytest.raises(KeyError):
        fpa_log.column_guide({"figures": t["figures"].assign(new=1)})


PPG, SHW = (json.loads((fpa_golden.GOLDEN / n).read_text()) for n in ("ppg_10k_2025.json", "shw_2025-01-30.json"))


@real
def test_parser_reproduces_the_golden_10k(loaded):
    f = loaded[1]["figures"]
    f = f[f.file == PPG["filing"]]
    for s in PPG["segments"]:
        mine = f[f.line == s["segment"]]
        assert mine[mine.kind == "sales"].value.tolist() == [pf.number(s["sales_2025"]), pf.number(s["sales_2024"])]
        parts = mine[mine.kind != "sales"]
        assert list(zip(parts.label, parts.as_printed)) == [(p["line"], p["percent"]) for p in s["parts"]]


@real
def test_parser_reproduces_the_golden_release(loaded):
    f = loaded[1]["figures"]
    f = f[f.file == SHW["filing"]]

    def values(kind, period, line, label=""):
        return f[(f.kind == kind) & (f.period == period) & (f.line == line) & f.label.str.contains(label)].value.tolist()
    result, plan = SHW["result_2024"], SHW["plan_2025"]
    for line in ("reported", "adjusted"):
        assert values("profit", "2024", line) == [D(result[line])]
        assert plan[line] == SHW["guidance_table"][line]
    assert values("profit", "2024", "adjustment") == [D(result["amortization, after tax"])]
    for i, end in enumerate(("low", "high")):
        for line in ("reported", "adjusted"):
            assert values(f"profit plan {end}", "2025", line) == [D(plan[line][i])]
        for line, label in (("amortization", "amortization"), ("severance", "Severance")):
            assert values(f"profit plan {end}", "2025", "adjustment", label) == [D(plan[line][i])]


@pytest.mark.parametrize("golden", [PPG, SHW], ids=["ppg", "shw"])
def test_the_owner_confirmed_the_golden_files(golden):
    if golden["confirmed_by_owner"] is None:
        pytest.skip("a draft until the owner compares it with the filing")
