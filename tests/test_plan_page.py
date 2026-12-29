"""The plan-vs-actual page: every number traced, sentences that follow the values, and charts that match them."""
import copy
import json
import re
import subprocess
from html import unescape

import pytest

from pipeline import build_fpa as bf, build_home as bh, fpa_charts as charts, fpa_sentences as words, slots
from pipeline.charts import PHONE, WIDE
from pipeline.fpa_data import in_numbers
from tests.test_home_page import SITE, contrast, palettes
from tests.test_market_page import DEUTAN, JSC, PROTAN, Reader, number_problems, oklab, publishing_problems

PAGE = SITE / "plan-vs-actual.html"
OUT = slots.load()
S = OUT["plan"]
YEARS = [str(y) for y in range(S["meta"]["first_year"], S["meta"]["last_year"] + 1)]
LATEST = str(S["meta"]["last_year"])


def plain(text, s=S):
    return slots.fill_plain(text, {"plan": s})


def changed(**values):
    """The summary with some values changed: plan__a__b=1 sets s["a"]["b"]."""
    s = copy.deepcopy(S)
    for path, value in values.items():
        *way, last = path.split("__")
        at = s
        for key in way:
            at = at[key]
        assert last in at
        at[last] = value
    return s


def text_of(html):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", html)))


# --- numbers ---------------------------------------------------------------------------------------

def test_every_number_on_the_page_comes_from_an_output_file():
    html = PAGE.read_text()
    page = Reader(html)
    assert len(page.slots) > 200 and all(ref.startswith(("plan:", "workbook:")) for ref, _ in page.slots)
    assert number_problems(html) == []


@pytest.mark.parametrize("html", ["<p>inside in two of the last seven years</p>", "<p>6.4% away</p>",
                                  '<p><span data-num="plan:scorecard.adjusted.inside|count">3</span></p>'])
def test_a_typed_or_wrong_number_is_caught(html):
    assert number_problems(html)


def test_the_page_matches_a_fresh_build():
    assert PAGE.read_text() == bf.build(), "run: python -m pipeline.build_fpa"


@pytest.mark.parametrize("fmt, value, text", [
    ("about_plus", 158450000, "+$160M"), ("about_plus", -475350000, "\u2212$480M"), ("about_plus", 3e6, "$0M"),
    ("about_size", -475350000, "$480 million"), ("about_million", -475350000, "\u2212$480 million"),
    ("plus_pct0", 0.03, "+3%"), ("plus_pct0", -0.03, "\u22123%"), ("plus_pct0", 0, "0%")])
def test_formats(fmt, value, text):
    assert slots.FORMATS[fmt](value) == text


def test_the_published_files_follow_the_site_rules():
    for name in ("summary", "workbook"):
        assert publishing_problems(name, json.loads((SITE / "chart-data" / "plan" / f"{name}.json").read_text())) == []


# --- sentences ---------------------------------------------------------------------------------------

def test_the_finding_follows_the_values():
    assert S["finding"] == plain(words.finding(S)) == (
        "Sherwin-Williams landed inside its own January profit range in 2 of the last 7 years, and a typical year "
        "finished 6.4% away from the middle of the range.")
    assert S["finding"] in text_of(PAGE.read_text())


def test_the_score_sentence_names_the_farthest_year():
    assert "farthest was 2023, which finished 24.7% above it" in plain(words.score_sentence(S, "adjusted"))
    s = changed(scorecard__adjusted__years__2021__miss_rate=-0.5)
    assert "farthest was 2021, which finished 50.0% below it" in plain(words.score_sentence(s, "adjusted"), s)


def test_the_width_sentence_compares_the_ranges_with_the_misses():
    assert "missed by more than even the widest range" in plain(words.width_sentence(S))
    s = changed(scorecard__adjusted__typical_miss=0.02)
    assert "the widest range would have covered" in plain(words.width_sentence(s), s)


def test_the_sentence_on_words_follows_the_filings():
    text = plain(words.words_sentence(S))
    assert text.startswith("In 2019 and 2020, the company also gave its sales plan as figures. From 2021 on it used only words")
    assert "low-single digit" in S["sales_plans"][LATEST]["words"]
    mixed = changed(sales_plans__2024__in_numbers=True)
    assert plain(words.words_sentence(mixed), mixed).startswith("Some January releases")


@pytest.mark.parametrize("text, expected", [
    ("increase 2% to 4%", True), ("increase four to seven percent", True), ("up a low-single digit percentage", False),
    ("For the full year 2025, up a mid single digit percentage", False)])
def test_a_plan_in_figures_is_told_from_one_in_words(text, expected):
    assert in_numbers(text) is expected


def test_the_ppg_plan_sentence():
    assert plain(words.ppg_sentence(S)).endswith("$7.58 a share, below the range of $7.75 to $8.05.")
    s = changed(ppg_plan__verdict="inside")
    assert "missed" not in plain(words.ppg_sentence(s), s) and "inside the range" in plain(words.ppg_sentence(s), s)


def test_the_bridge_sentences_follow_the_values():
    assert "barely changed, up 0.2%" in plain(words.bridge_sentence(S, "company"))
    assert "took away roughly $480 million" in plain(words.bridge_sentence(S, "company"))
    assert "PPG listed no figure for currency or businesses bought and sold here" in plain(words.bridge_sentence(S, "performance"))
    s = copy.deepcopy(S)
    x = s["splits"][LATEST]["company"]
    x["change_rate"], x["parts"]["price"]["amount"] = -0.031, 9e8
    text = plain(words.bridge_sentence(s, "company"), s)
    assert "PPG's sales fell 3.1%" in text and "selling prices, which added roughly $900 million" in text


def test_the_forecast_sentences_follow_the_values():
    assert "$16.88 billion, 6.3% more" in plain(words.forecast_sentence(S))
    s = changed(forecast__company__cases__base__full_year_growth=-0.02)
    assert "2.0% less" in plain(words.forecast_sentence(s), s)
    assert "outside all of my cases" in plain(words.past_sentence(S))
    s = changed(forecast__past_largest_miss=1e7)
    assert "inside my cases" in plain(words.past_sentence(s), s)


def test_a_failed_check_would_be_said_on_the_page():
    assert plain(words.checks_sentence(S)).startswith("All ")
    s = changed(meta__checks_passed=S["meta"]["checks_run"] - 1)
    assert "failures are listed below" in plain(words.checks_sentence(s), s)


# --- wording -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "not investment advice", "PPG rounds each percentage to a whole number, so every step is an estimate",
    "Those quarters were already public when I set the rule", "A small sample.", "Data as of", "however the forecast turns out",
    "scoring it would take a judgment call"])
def test_the_limits_are_on_the_page(text):
    assert text in text_of(PAGE.read_text())


def test_no_investment_talk():
    text = text_of(PAGE.read_text()).lower()
    for word in ("share price", "stock price", "price target", "buy ", "undervalued", "overvalued", "rating"):
        assert word not in text, word


def test_every_check_and_every_filing_is_on_the_page():
    html = PAGE.read_text()
    for c in S["checks"]:
        assert c["name"] in text_of(html)
    for x in S["source_list"]:
        assert html.count(f'href="{x["url"]}"') == 1, x["file"]
        assert x["url"].startswith(("https://www.sec.gov/", "https://data.sec.gov/"))


def test_the_sales_plans_are_quoted_exactly():
    text = text_of(PAGE.read_text())
    assert all(re.sub(r"\s+", " ", S["sales_plans"][y]["words"]) in text for y in YEARS)


# --- charts ------------------------------------------------------------------------------------------



@pytest.mark.parametrize("name, options", [("measure", words.MEASURES), ("segment", words.SEGMENTS)])
def test_every_choice_has_its_chart_at_both_sizes(name, options):
    html = PAGE.read_text()
    assert re.findall(rf'data-picker="{name}" data-block="(\w+)"', html) == list(options)
    assert re.findall(rf'data-picker="{name}" data-block="(\w+)" hidden', html) == list(options)[1:]
    for size in (PHONE, WIDE):
        for key in options:
            svg = charts.scorecard(size, key, OUT) if name == "measure" else charts.bridge(size, key, OUT)
            assert svg in html


@pytest.mark.parametrize("size", [PHONE, WIDE])
@pytest.mark.parametrize("measure", words.MEASURES)
def test_the_dots_and_bars_sit_where_the_values_say(measure, size):
    svg = charts.scorecard(size, measure, OUT)
    dots = [(float(x), c) for c, x in re.findall(r'<circle class="bar result (\w+)" cx="([\d.]+)"', svg)]
    bars = [(float(x), float(w)) for x, w in re.findall(r'<rect class="plan" x="([\d.]+)" y="[\d.]+" width="([\d.]+)"', svg)]
    zero = float(re.search(r'class="rule zero" x1="([\d.]+)"', svg).group(1))
    years = S["scorecard"][measure]["years"]
    assert len(dots) == len(bars) == len(years)
    big = max(years, key=lambda y: abs(years[y]["miss_rate"]))
    scale = (dots[list(years).index(big)][0] - zero) / years[big]["miss_rate"]
    for (x, css), (left, wide), y in zip(dots, bars, years.values()):
        assert x == pytest.approx(zero + scale * y["miss_rate"], abs=0.3)
        assert left == pytest.approx(zero + scale * (y["plan_from"] / y["plan_middle"] - 1), abs=0.3)
        assert left + wide == pytest.approx(zero + scale * (y["plan_to"] / y["plan_middle"] - 1), abs=0.3)
        assert css == y["verdict"]


@pytest.mark.parametrize("size", [PHONE, WIDE])
@pytest.mark.parametrize("who", words.SEGMENTS)
def test_the_steps_add_up_to_the_change_in_sales(who, size):
    x = S["splits"][LATEST][who]
    assert sum(p["amount"] or 0 for p in x["parts"].values()) == pytest.approx(x["change"], abs=1)
    assert x["sales"] - x["prior_sales"] == pytest.approx(x["change"], abs=1)
    svg = charts.bridge(size, who, OUT)
    drawn = [k for k, p in x["parts"].items() if p["listed"] != "not listed"]
    assert svg.count('class="hit"') == len(drawn) + 1
    assert svg.count(">not listed<") == len(x["parts"]) - len(drawn)


def test_labels_hold_the_real_numbers():
    label = charts.year_label(S, "adjusted", "2021", OUT)
    assert label.startswith("$8.15 in 2021: below January's range of $8.80 to $9.07. That range is divided by 3 for the stock split.")
    assert "Sales rose 8.6%." in label and S["sales_plans"]["2021"]["words"] in label
    assert all("stock split" not in charts.year_label(S, "adjusted", y, OUT) for y in YEARS if y != S["split"]["year"])


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_the_dot_colors_can_be_told_apart(mode):
    p = palettes()[mode]
    assert min(contrast(p[c], p["background"]) for c in ("under", "over", "text", "fpa", "muted")) >= 3
    apart = lambda a, b, m=None: 100 * sum((x - y) ** 2 for x, y in zip(oklab(p[a], m), oklab(p[b], m))) ** 0.5
    for a, b in (("under", "over"), ("under", "text"), ("over", "text")):
        assert apart(a, b) >= 15 and min(apart(a, b, PROTAN), apart(a, b, DEUTAN)) >= 8, (a, b)


# --- the page's own files -----------------------------------------------------------------------------

def test_nothing_loads_from_outside_and_the_download_exists():
    html = PAGE.read_text()
    loaded = re.findall(r'<(?:script|link|img)[^>]+(?:src|href)="([^"]+)"', html)
    assert sorted(loaded) == ["case-study.css", "change-orders.js", "plan-vs-actual.js", "style.css"]
    file = re.search(r'class="download" href="([^"]+)" download', html).group(1)
    assert (SITE / file).is_file() and file.endswith(OUT["workbook"]["file"])
    assert "http" not in (SITE / "plan-vs-actual.js").read_text()


def test_the_workbook_counts_match_the_workbook():
    from openpyxl import load_workbook
    book = load_workbook(SITE / "downloads" / OUT["workbook"]["file"])
    formulas = sum(isinstance(c.value, str) and c.value.startswith("=") for ws in book for row in ws.iter_rows() for c in row)
    assert (formulas, len(book.sheetnames)) == (OUT["workbook"]["formulas"], OUT["workbook"]["tabs"])


@pytest.mark.skipif(not JSC.exists(), reason="needs macOS's JavaScript engine")
def test_the_two_switches_work_apart_from_each_other():
    code = """
      const el = (data, extra = {}) => ({dataset: data, hidden: false, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(_, f) { this.click = f; }, ...extra});
      const make = (id, keys) => { const b = keys.map((k) => el({pick: k})); return {id, b, querySelectorAll: () => b,
        blocks: keys.map((k, i) => el({block: k}, {hidden: i > 0}))}; };
      const pickers = [make("measure", ["adjusted", "reported"]), make("segment", ["company", "industrial"])];
      globalThis.document = {querySelectorAll: (q) => q === ".picks" ? pickers :
        q.startsWith("[data-picker") ? pickers.find((p) => q.includes(p.id)).blocks : []};
    """
    load = f"load({json.dumps(str(SITE / 'plan-vs-actual.js'))});"
    then = """pickers[0].b[1].click(); print(JSON.stringify([pickers.map((p) => p.blocks.map((b) => b.hidden)),
              pickers[0].b.map((b) => b.attrs["aria-pressed"]), pickers[1].b.map((b) => b.attrs["aria-pressed"] ?? null)]));"""
    run = subprocess.run([JSC, "-e", code + load + then], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr + run.stdout
    assert json.loads(run.stdout) == [[[True, False], [False, True]], ["false", "true"], [None, None]]


# --- the home page and the menus ------------------------------------------------------------------------

def test_the_approved_home_card_is_used_exactly():
    # Approved by Aaron, Dec 28, 2026.
    assert ("How far can you trust a January plan? " + S["finding"] + " See the plans, the forecast and the Excel model "
            "I also looked at how often Texas highway contracts finish on budget, and how much the answer depends on which "
            "budget you use. See the highway budgets") in text_of((SITE / "index.html").read_text())


def test_every_page_has_the_same_menu():
    pages = ["pricing.html", "plan-vs-actual.html", "change-orders.html", "market-data.html"]
    for page in ("index.html", *pages):
        menu = re.search(r'<nav aria-label="Site">(.*?)</nav>', (SITE / page).read_text(), re.S).group(1)
        assert [h for h in re.findall(r'href="([^"]+)"', menu) if h != "index.html"] == pages, page
        assert '<a href="plan-vs-actual.html"' in menu and ">Plan vs actual</a>" in menu


def test_a_home_section_can_also_link_to_a_second_study(tmp_path):
    for page in ("a.html", "b.html"):
        (tmp_path / page).write_text("")
    section = {"id": "fpa", "heading": "FP&A", "on": True, "page": "a.html", "summary": "A finding.", "link_text": "Read it",
               "also": {"page": "b.html", "text": "There's more.", "link_text": "See it"}}
    assert '<p>There\'s more. <a href="b.html">See it</a></p>' in bh.my_work([section], tmp_path)
    (tmp_path / "b.html").unlink()
    with pytest.raises(bh.BuildError, match="b.html"):
        bh.my_work([section], tmp_path)
