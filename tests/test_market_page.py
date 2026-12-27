"""The market-data page: what may be published, where every number comes from, and the wording."""
import copy
import json
import math
import re
import subprocess
from datetime import date
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path

import pandas as pd
import pytest

from pipeline import build_market as bm, charts, market_data as md, market_sentences as words, slots
from tests.test_home_page import NUMBER, contrast, palettes, traced

SITE = Path(__file__).resolve().parents[1] / "site"
PAGE = SITE / "market-data.html"
CHART_DATA = SITE / "chart-data"
OUT = slots.load()
SUMMARY = OUT["summary"]
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc")


# --- what may be published (rule 6) ------------------------------------------------------------

BANNED = {"open", "high", "low", "close", "adj_close", "volume"}
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def publishing_problems(name, value):
    """Price or volume fields, and any series with more than one point in a week."""
    problems = []
    if isinstance(value, dict):
        for key, inner in value.items():
            if key.strip().lower() in BANNED:
                problems.append(f"{name}: field {key}")
            problems += publishing_problems(f"{name}.{key}", inner)
    elif isinstance(value, list):
        texts = [v for v in value if isinstance(v, str)]
        problems += [f"{name}: field {v}" for v in texts if v.strip().lower() in BANNED]
        # Dates may be a plain list, or sit in a list of rows.
        days = [v for v in texts if ISO_DATE.fullmatch(v)] or [
            v["date"] for v in value if isinstance(v, dict) and ISO_DATE.fullmatch(str(v.get("date")))]
        weeks = [date.fromisoformat(d).isocalendar()[:2] for d in days]
        if len(set(weeks)) < len(weeks):
            problems.append(f"{name}: more than one point in a week")
        # 366 weeks in the study. A daily series without dates would be far longer.
        if len(value) > SUMMARY["meta"]["weeks"]:
            problems.append(f"{name}: {len(value)} values, more than one a week")
        for i, inner in enumerate(value):
            problems += publishing_problems(f"{name}[{i}]", inner)
    return problems


def test_chart_data_holds_no_prices_volumes_or_daily_series():
    files = [p for p in CHART_DATA.rglob("*") if p.is_file() and p.name != ".gitkeep"]
    assert len(files) >= SUMMARY["meta"]["stocks"]
    for path in files:
        assert path.suffix == ".json", path
        assert publishing_problems(path.name, json.loads(path.read_text())) == []


@pytest.mark.parametrize("value", [
    {"close": 1.0}, {"stock": {"Adj_Close": [1, 2]}}, [{"volume": 5}], {"columns": ["Ticker", "Open"]},
    {"dates": ["2024-01-04", "2024-01-05"]}, {"growth": [1.0] * 1760},
    {"rows": [{"date": "2024-01-04", "x": 1}, {"date": "2024-01-05", "x": 2}]},
])
def test_a_price_field_or_a_daily_series_is_caught(value):
    assert publishing_problems("bad", value)


def test_each_weekly_file_has_one_point_a_week_and_one_labeled_daily_low():
    stocks = {s["ticker"]: s for s in SUMMARY["stocks"]}
    files = list((CHART_DATA / "market" / "weekly").glob("*.json"))
    assert {p.stem for p in files} == set(stocks)
    for path in files:
        w = json.loads(path.read_text())
        assert set(w) == {"ticker", "dates", "growth", "drawdown", "max_drawdown_daily"}
        assert len(w["dates"]) == len(w["growth"]) == len(w["drawdown"]) == SUMMARY["meta"]["weeks"]
        low, stock = w["max_drawdown_daily"], stocks[path.stem]
        assert (low["date"], low["drawdown"]) == (stock["max_drawdown_date"], stock["max_drawdown"])
        assert min(w["drawdown"]) >= low["drawdown"] - 5e-5      # the weekly file has four decimals


def test_the_sp500_series_appears_nowhere():
    for path in [PAGE, *CHART_DATA.rglob("*.json"), *md.SQL.glob("*.sql")]:
        assert "SP500" not in path.read_text(), path
    assert "SP500" not in md.MACRO


# --- numbers -------------------------------------------------------------------------------------

# Names and fixed phrases that contain a number but aren't figures.
PHRASES = ["S&P 500", "Growth of $1", "Ten-year", "ten-year", "for-one split",
           "not one causing the other"]


class Reader(HTMLParser):
    """Text in number slots, and all other text except SQL and the tick labels charts.py draws."""

    def __init__(self, html):
        super().__init__()
        self.slots, self.other, self.tags, self._stack = [], [], [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag not in ("meta", "link", "br", "line", "path", "circle", "polygon"):
            self._stack.append((tag, attrs))
        if tag == "meta" and attrs.get("name") == "description":
            self.other.append(attrs["content"])
        if "data-num" in attrs:
            self.slots.append([attrs["data-num"], ""])

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        assert self._stack.pop()[0] == tag, f"unclosed tag before </{tag}>"

    def handle_data(self, data):
        open_tags = self._stack
        if any(t == "pre" or a.get("class") == "tick" for t, a in open_tags):
            return
        if open_tags and "data-num" in open_tags[-1][1]:
            self.slots[-1][1] += data
        else:
            self.other.append(data)


def number_problems(html):
    page = Reader(html)
    problems = [f"{ref}: {text}" for ref, text in page.slots if not traced(ref, text)]
    for text in page.other:
        for phrase in PHRASES:
            text = text.replace(phrase, "")
        if NUMBER.search(text):
            problems.append(text.strip())
    return problems


def test_every_number_on_the_page_comes_from_an_output_file():
    html = PAGE.read_text()
    assert len(Reader(html).slots) > 200
    assert number_problems(html) == []


@pytest.mark.parametrize("html", [
    "<p>These 36 stocks</p>", "<p>returned thirty percent</p>",
    '<p><span data-num="summary:meta.stocks|count">37</span></p>',
    '<svg><text>12%</text></svg>',
])
def test_a_typed_or_wrong_number_is_caught(html):
    assert number_problems(html)


def test_chart_labels_for_screen_readers_hold_the_real_numbers():
    stocks = {s["ticker"]: s for s in SUMMARY["stocks"]}
    dots = [a for t, a in Reader(PAGE.read_text()).tags if "data-ticker" in a and t == "g"]
    assert len(dots) == 2 * len(stocks)
    for dot in dots:
        s = stocks[dot["data-ticker"]]
        assert dot["aria-label"] == (f"{s['company']}: {slots.FORMATS['pct1'](s['annual_return'])} a year, "
                                     f"{slots.FORMATS['pct1'](s['volatility'])} volatility")


def test_the_page_matches_a_fresh_build():
    assert PAGE.read_text() == bm.build(), "run: python -m pipeline.build_market"


@pytest.mark.parametrize("fmt, value, text", [
    ("pct1", 0.234370, "23.4%"), ("pct1", -0.0253, "\u22122.5%"), ("fall1", -0.779201, "77.9%"),
    ("pct2", -0.003915, "\u22120.39%"), ("num2", -0.07, "\u22120.07"), ("count", 73815, "73,815"),
    ("date", "2020-03-20", "Mar 20, 2020"), ("dollars2", 55.223907, "$55.22"),
    ("points2", 0.001, "0.10"), ("raw", -77.9, "\u221277.9"),
])
def test_formats(fmt, value, text):
    assert slots.FORMATS[fmt](value) == text


# --- sentences: every comparison word follows the values ---------------------------------------------

def changed(**paths):
    s = copy.deepcopy(SUMMARY)
    for path, value in paths.items():
        *parents, last = path.split("__")
        target = s
        for key in parents:
            target = target[key]
        target[last] = value
    return s


def test_the_finding_follows_the_values():
    risky, calm = SUMMARY["findings"]["riskier"], SUMMARY["findings"]["calmer"]
    assert risky["median_return"] - calm["median_return"] >= words.SAME_RETURN
    assert risky["mean_return"] - calm["mean_return"] >= words.SAME_RETURN and risky["loser_count"] > 0
    assert words.finding(SUMMARY).startswith("On average, yes, but not reliably:")


@pytest.mark.parametrize("median, mean, losers, opening", [
    (0.30, 0.30, 0, "On average, yes: "), (0.05, 0.05, 2, "No: "),
    (0.118, 0.125, 2, "Not noticeably: "), (0.30, 0.05, 2, "It's unclear: "),
])
def test_the_finding_changes_when_the_values_do(median, mean, losers, opening):
    s = changed(findings__riskier__median_return=median, findings__riskier__mean_return=mean,
                findings__riskier__loser_count=losers)
    assert words.finding(s).startswith(opening)
    assert ("lost money" in words.finding(s)) == (losers > 0)


@pytest.mark.parametrize("r, text", [
    (0.1, "almost no link"), (0.38, "a weak positive link"), (-0.38, "a weak negative link"),
    (0.5, "a moderate positive link"), (0.9, "a strong positive link")])
def test_the_strength_of_a_link(r, text):
    assert words.link(r) == text


def test_the_link_sentence_follows_the_values():
    f = SUMMARY["findings"]
    assert f["correlation_without_top_two"] < f["correlation"] - 0.05
    assert "falls from" in words.link_sentence(SUMMARY)
    best = sorted((s for s in SUMMARY["stocks"] if s["ticker"] != "SPY"),
                  key=lambda s: -s["annual_return"])[:2]
    assert f"without {best[0]['company']} and {best[1]['company']}" in words.link_sentence(SUMMARY)
    same = changed(findings__correlation_without_top_two=f["correlation"])
    assert "falls" not in words.link_sentence(same) and "carry" not in words.link_sentence(same)


@pytest.mark.parametrize("sharpe, word", [(0.9, "higher"), (0.2, "lower"), (0.47, "about the same")])
def test_the_sharpe_sentence(sharpe, word):
    assert f"was {word} for" in words.sharpe_sentence(
        changed(findings__riskier__median_sharpe=sharpe, findings__calmer__median_sharpe=0.46))


def test_weekly_comparisons_are_called_only_when_clear():
    for level in ("vix", "ten_year"):
        for week in SUMMARY["rates"][level].values():
            assert week["gap"] == pytest.approx(week["top_third"] - week["bottom_third"], abs=2e-6)
    vix = SUMMARY["rates"]["vix"]
    assert words.clear(vix["same"]) and vix["same"]["gap"] < 0 and not words.clear(vix["next"])
    text = words.vix_sentence(SUMMARY)
    assert "did worse in weeks when VIX ended high" in text and "too small to call" in text
    assert "no clear difference" in words.yield_sentence(SUMMARY)
    flipped = changed(rates__vix__same__gap=0.02, rates__vix__next__gap=-0.02,
                      rates__ten_year__same__gap=0.02)
    assert "did better in weeks when VIX ended high" in words.vix_sentence(flipped)
    assert "The week after, it did worse" in words.vix_sentence(flipped)
    assert "was better when" in words.yield_sentence(flipped)
    assert "about as well" in words.vix_sentence(changed(rates__vix__same__gap=0.0))


def test_each_stock_sentence_matches_its_numbers():
    spy = next(s for s in SUMMARY["stocks"] if s["ticker"] == "SPY")
    for s in SUMMARY["stocks"]:
        change = s["growth_of_1"] - 1
        verb = ("ended near" if abs(change) < words.FLAT_GROWTH else "grew to" if change > 0 else "shrank to")
        for part in (f"$1 in {s['company']} {verb}", f"${s['growth_of_1']:.2f}",
                     f"{-100 * s['max_drawdown']:.1f}%", slots.long_date(s["max_drawdown_date"])):
            assert part in s["sentence"], (s["ticker"], part)
        assert (f"against ${spy['growth_of_1']:.2f} in SPY" in s["sentence"]) == (s is not spy)


def test_the_tie_out_sentence():
    assert "inside the" in words.tie_out_sentence(SUMMARY)
    assert "outside the" in words.tie_out_sentence(changed(tie_out__gap=0.005))
    assert "differ by more" not in words.tie_out_sentence(changed(tie_out__years_over=0))


def test_the_home_page_finding_is_the_page_finding():
    assert SUMMARY["finding"] == slots.fill_plain(words.finding(SUMMARY), OUT)


def test_top_lists():
    stocks = [s for s in SUMMARY["stocks"] if s["ticker"] != "SPY"]
    spy = next(s for s in SUMMARY["stocks"] if s["ticker"] == "SPY")
    three = lambda rows, key: [s["ticker"] for s in sorted(rows, key=key)[:3]]
    top = {k: [r["ticker"] for r in v] for k, v in SUMMARY["top"].items()}
    assert top["sharpe"] == three(stocks, lambda s: -s["sharpe"])
    assert top["drawdown"] == three(stocks, lambda s: s["max_drawdown"])
    assert top["calm_winners"] == three(
        [s for s in stocks if s["annual_return"] > spy["annual_return"]], lambda s: s["volatility"])


# --- required wording -----------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "CBOE Volatility Index: VIX [VIXCLS], retrieved from FRED, Federal Reserve Bank of St. Louis, Dec 8, 2026",
    "Yahoo Finance via yfinance", "This isn't investment advice.",
    "Lines show weekly closes; statistics use daily data.", "Data as of Dec 31, 2025",
])
def test_credits_and_limits_are_on_the_page(text):
    assert text in re.sub(r"<[^>]+>", "", PAGE.read_text())


# --- statistics, against small cases worked by hand -------------------------------------------------------

DAYS = pd.to_datetime(["2020-12-30", "2020-12-31", "2021-01-04", "2021-01-05"])
PRICES = pd.DataFrame({"A": [100.0, 110.0, 88.0, 99.0]}, index=DAYS)      # +10%, -20%, +12.5%


def test_statistics():
    assert md.annual_return(PRICES).A == pytest.approx(0.99 ** (252 / 3) - 1)
    moves = [0.10, -0.20, 0.125]
    mean = sum(moves) / 3
    spread = math.sqrt(sum((m - mean) ** 2 for m in moves) / 2)
    assert md.volatility(PRICES).A == pytest.approx(spread * math.sqrt(252))
    assert md.drawdown(PRICES).A.tolist() == pytest.approx([0, 0, -0.2, -0.1])
    assert md.yearly_returns(PRICES).A.tolist() == pytest.approx([0.10, -0.10])
    assert md.sharpe(PRICES, pd.Series(0.0, DAYS)).A == pytest.approx(mean / spread * math.sqrt(252))


def test_sharpe_uses_the_previous_days_rate():
    rate = pd.Series([2.52, 5.04, 0.0, 999.0], DAYS)
    excess = [0.10 - 0.0001, -0.20 - 0.0002, 0.125]
    mean = sum(excess) / 3
    spread = math.sqrt(sum((e - mean) ** 2 for e in excess) / 2)
    assert md.sharpe(PRICES, rate).A == pytest.approx(mean / spread * math.sqrt(252))


def test_a_week_ends_on_its_last_trading_day():
    days = pd.to_datetime(["2024-03-25", "2024-03-28", "2024-04-01", "2024-04-05"])   # Good Friday off
    assert list(md.week_ends(days)) == list(pd.to_datetime(["2024-03-28", "2024-04-05"]))


# --- charts ---------------------------------------------------------------------------------------------------

def test_static_charts_are_in_the_page_at_both_sizes():
    svgs = [a for t, a in Reader(PAGE.read_text()).tags if t == "svg" and "aria-label" in a]
    kinds = sorted(a["class"] for a in svgs)
    assert kinds == sorted(["scatter phone", "scatter wide"] + ["lines phone", "lines wide"] * 4)
    assert all(a["role"] == "img" for a in svgs)


@pytest.mark.skipif(not JSC.exists(), reason="needs macOS's JavaScript engine")
@pytest.mark.parametrize("ticker", ["NVDA", "PFE", "VZ"])
def test_the_script_draws_the_same_lines_as_python(ticker):
    stock, spy = bm.weekly(ticker), bm.weekly("SPY")
    for kind, field in (("log", "growth"), ("fall", "drawdown")):
        flat = stock[field] + spy[field]
        for size in (charts.PHONE, charts.WIDE):
            f = charts.frame("lines", size)
            scale, ticks = charts.y_axis(kind, min(flat), max(flat))
            ours = [charts.line_path(stock[field], f, scale), [charts.tick_text(kind, t) for t in ticks]]
            code = f"""
              const values = {json.dumps(stock[field])}, all = values.concat({json.dumps(spy[field])});
              const axis = Charts.yAxis("{kind}", Math.min(...all), Math.max(...all));
              print(JSON.stringify([
                Charts.linePath(values, Charts.frame({f["width"]}, {f["height"]}), axis.scale),
                axis.ticks.map((t) => Charts.tickText("{kind}", t))]));"""
            run = subprocess.run([JSC, SITE / "charts.js", "-e", code], capture_output=True, text=True)
            assert run.returncode == 0, run.stderr + run.stdout
            assert json.loads(run.stdout) == ours


def test_nothing_loads_from_outside_the_site():
    for tag, attrs in Reader(PAGE.read_text()).tags:
        assert tag != "iframe"
        if tag != "a":
            for name in ("src", "srcset", "href", "poster", "data"):
                assert "//" not in (attrs.get(name) or ""), attrs
        href = attrs.get("href")
        if tag == "a" and "//" not in href and href != slots.email_link():
            assert (SITE / href).is_file(), href
    assert not re.search(r"@import|url\(|//", (SITE / "case-study.css").read_text())
    links = re.findall(r"https?://[^\"'\s)]+", (SITE / "charts.js").read_text())
    assert links == ["http://www.w3.org/2000/svg"]          # the SVG namespace, not a request


# --- sector colors ----------------------------------------------------------------------------------------------

def oklab(color, matrix=None):
    rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in rgb]
    times = lambda m, v: [sum(a * b for a, b in zip(r, v)) for r in m]
    if matrix:
        rgb = [min(max(v, 0), 1) for v in times(matrix, rgb)]
    lms = times([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566],
                 [.0883024619, .2817188376, .6299787005]], rgb)
    return times([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099],
                  [.0259040371, .7827717662, -.8086757660]], [v ** (1 / 3) for v in lms])


# Severe red-green color blindness, simulated (Machado and others, 2009).
PROTAN = [[.152286, 1.052583, -.204868], [.114503, .786281, .099216], [-.003882, -.048116, 1.051998]]
DEUTAN = [[.367322, .860646, -.227968], [.280085, .672501, .047413], [-.011820, .042940, .968881]]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_sector_markers_can_be_told_apart(mode):
    palette = palettes()[mode]
    sectors = {css: mark for css, mark in bm.SECTORS.values() if css != "benchmark"}
    assert len(sectors) == SUMMARY["meta"]["sectors"]
    apart = lambda a, b, m=None: 100 * math.dist(oklab(palette[a], m), oklab(palette[b], m))
    for css in sectors:
        assert contrast(palette[css], palette["background"]) >= 3, css
    for a, b in combinations(sectors, 2):
        if sectors[a] == sectors[b]:                # same shape, so color must do the work
            assert apart(a, b) >= 15 and min(apart(a, b, PROTAN), apart(a, b, DEUTAN)) >= 8, (a, b)


# --- against the owner's database, where it exists ------------------------------------------------------------------

@pytest.mark.skipif(not md.DB.is_file(), reason="the private market database isn't on this computer")
def test_the_published_files_match_a_fresh_run():
    con = md.connect()
    summary, weekly, rates, quality = md.compute(con)
    queries = md.run_queries(con)
    checks = md.check(summary, weekly, quality, queries)
    assert all(checks.values()), [n for n, ok in checks.items() if not ok]
    read = lambda name: json.loads((md.OUT / name).read_text())
    assert read("summary.json") == md.plain(summary)
    assert read("rates.json") == md.plain(rates)
    assert read("queries.json") == md.plain(queries)
    published = read("quality.json")
    assert {k: published[k] for k in quality} == md.plain(quality)
    for ticker, series in weekly.items():
        assert read(f"weekly/{ticker}.json") == md.plain(md.shorten(series)), ticker
    with pytest.raises(Exception, match="readonly"):
        con.execute("DELETE FROM prices")
