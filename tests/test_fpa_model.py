"""The FP&A forecast, its shared data file and the workbook people download. None of this needs Excel to run."""
import json
import re
from decimal import Decimal as D
from pathlib import Path

import pytest
from openpyxl import load_workbook

from pipeline import fpa_excel, fpa_forecast as ff, fpa_workbook as fw
from pipeline.fpa_data import OUT as SUMMARY, compute, printed

ROOT = Path(__file__).resolve().parent.parent
BOOK = ROOT / "site" / "downloads" / "plan-vs-actual-model.xlsx"


@pytest.fixture(scope="module")
def summary():
    return json.loads(SUMMARY.read_text())


@pytest.fixture(scope="module")
def model():
    return fw.build()


@pytest.fixture(scope="module")
def values():
    return load_workbook(BOOK, data_only=True)


@pytest.fixture(scope="module")
def formulas():
    return load_workbook(BOOK)


def made_up(volume=(1, 3, 2, 4), currency=2):
    """Four quarters that are easy to work out by hand."""
    return {q: dict(sales=D(100), prior=D(100), volume=D(v), price=D(1), currency=None if currency is None else D(currency), deals=None)
            for q, v in zip(ff.quarters("2025Q4", "2026Q3"), volume)}


def test_the_rule_on_numbers_worked_out_by_hand():
    d = ff.drivers(made_up(), "2026Q4")
    assert d["volume"]["rate"] == 3 and d["volume"]["step"] == 2        # (3 + 2 + 4) / 3; the middle of moves of 2, 1 and 2
    assert d["currency"]["rate"] == 2 and d["currency"]["step"] == 0
    assert d["deals"]["rate"] == 0 and not d["deals"]["listed"]
    assert [ff.growth(d, c) for c in ("downside", "base", "upside")] == [4, 6, 8]
    assert ff.growth(ff.drivers(made_up(), "2026Q4", {"price": D(5)})) == 10


def test_the_rule_needs_the_three_quarters_just_before():
    some = made_up()
    del some["2026Q2"]
    with pytest.raises(ValueError, match="just before"):
        ff.drivers(some, "2026Q4")


def test_the_rule_never_sees_the_quarter_it_estimates():
    some = made_up()
    earlier = {q: v for q, v in some.items() if q < "2026Q3"}
    before = ff.drivers(earlier, "2026Q3")
    some["2026Q3"]["volume"] = D(99)
    assert ff.drivers(some, "2026Q3") == before


def test_the_data_file_is_current(summary):
    if not (ROOT / "data" / "clean" / "sec_fpa").exists():
        pytest.skip("needs the clean tables, which aren't in the repository")
    assert json.loads(json.dumps(compute())) == summary


def test_the_forecast_is_frozen(summary):
    f = summary["forecast"]
    assert (f["made_on"], f["quarter"]) == ("2026-12-28", "2026Q4")
    assert summary["meta"]["newest_filing"] < f["made_on"]
    assert f["company"]["cases"]["downside"]["full_year"] < f["company"]["cases"]["base"]["full_year"] < f["company"]["cases"]["upside"]["full_year"]
    assert len(f["past_test"]) == 4


def test_a_closing_bracket_from_the_next_cell_is_put_back():
    assert [printed(x) for x in ("(.36", "(.06)", "2\n%")] == ["(.36)", "(.06)", "2 %"]


def test_the_published_workbook_is_the_one_python_builds(model, formulas):
    for name, ws in model.sheets.items():
        built = {c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None}
        shipped = {c.coordinate: c.value for row in formulas[name].iter_rows() for c in row if c.value is not None}
        assert shipped == built, name


def test_every_stored_result_matches_python(model, values):
    odd, _ = fpa_excel.compare({k: (values[k[0]][k[1]].value, None) for k in model.expected}, model)
    assert not odd


def test_the_workbook_shows_no_errors_and_every_check_passes(model, values):
    assert not [c.coordinate for ws in values for row in ws.iter_rows() for c in row if c.data_type == "e"]
    assert values["Checks"]["B4"].value == "ALL CHECKS PASS"
    assert values["Read me"]["B11"].value == "ALL CHECKS PASS"


def test_excel_proved_it():
    if not fpa_excel.RESULTS.exists():
        pytest.skip("needs the check results, which aren't in the repository")
    results = json.loads(fpa_excel.RESULTS.read_text())
    assert len(results) == 10 and {r["status"] for r in results} == {"PASS"}


def test_typed_numbers_are_only_on_inputs_and_assumptions(formulas):
    for ws in formulas:
        typed = [c.coordinate for row in ws.iter_rows() for c in row if isinstance(c.value, (int, float))]
        assert bool(typed) == (ws.title in ("Inputs", "Assumptions")), (ws.title, typed[:5])


def test_every_formula_has_a_number_format(model):
    plain = [k for k, v in model.expected.items() if not isinstance(v, str) and model.sheets[k[0]][k[1]].number_format == "General"]
    assert not plain


def test_only_functions_every_excel_has(model):
    used = {f for (t, c) in model.expected for f in re.findall(r"([A-Z.]+)\(", re.sub(r'"[^"]*"', "", model.sheets[t][c].value))}
    assert used <= {"ABS", "AVERAGE", "COUNT", "COUNTIF", "COUNTIFS", "IF", "ISNUMBER", "MAX", "MEDIAN", "ROUND", "ROWS", "SUM", "VALUE"}


def test_a_check_covers_every_input_the_model_uses(model):
    """The Read me says so. Only PPG's own 2025 plan and result have no check, and no formula uses them."""
    checked, used = set(), set()
    for tab, cell in model.expected:
        for a, b in re.findall(r"Inputs!\$F\$(\d+)(?::\$F\$(\d+))?", model.sheets[tab][cell].value):
            rows = set(range(int(a), int(b or a) + 1))
            used |= rows
            checked |= rows if tab == "Checks" else set()
    ws = model.sheets["Inputs"]
    numbers = {r for r in range(5, ws.max_row + 1) if ws[f"F{r}"].value is not None}
    assert used <= checked
    assert {(ws[f"B{r}"].value, ws[f"D{r}"].value) for r in numbers - checked} == {("PPG", "2025")} and len(numbers - checked) == 4


def test_every_input_has_its_text_and_link(formulas):
    ws = formulas["Inputs"]
    for r in range(5, ws.max_row + 1):
        assert ws[f"H{r}"].value and ws[f"K{r}"].value and re.match(r"https://(www|data)\.sec\.gov/", ws[f"L{r}"].value), r


def test_nothing_private_or_hidden_in_the_download():
    assert fpa_excel.private_details(BOOK) == []


def test_a_private_detail_would_be_caught(tmp_path, model):
    model.wb.properties.creator, name = "A Person", model.wb.properties.creator
    model.wb.save(tmp_path / "x.xlsx")
    model.wb.properties.creator = name
    assert fpa_excel.private_details(tmp_path / "x.xlsx")
