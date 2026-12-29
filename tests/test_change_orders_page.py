"""The change-order page: where every number comes from, the wording, and the charts."""
import copy
import json
import re
import subprocess
from decimal import Decimal

import pytest

from pipeline import build_change_orders as bc, change_order_charts as charts
from pipeline import change_order_data as cd, change_order_sentences as words, slots
from tests.test_home_page import SITE, contrast, palettes
from tests.test_market_page import DEUTAN, JSC, PROTAN, Reader, number_problems, oklab

PAGE = SITE / "change-orders.html"
SCRIPT = SITE / "change-orders.js"
OUT = slots.load()
S = OUT["changes"]
YEARS = ["all", "2023", "2024", "2025", "2026"]


def plain(text):
    return slots.fill_plain(text, OUT)


def changed(**paths):
    s = copy.deepcopy(S)
    for path, value in paths.items():
        *parents, last = path.split("__")
        target = s
        for key in parents:
            target = target[int(key) if isinstance(target, list) else key]
        target[last] = value
    return s


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", re.sub(r"<svg.*?</svg>", "", html, flags=re.S)))


# --- numbers ---------------------------------------------------------------------------------------

def test_every_number_on_the_page_comes_from_the_output_file():
    html = PAGE.read_text()
    page = Reader(html)
    assert len(page.slots) > 200 and all(ref.startswith("changes:") for ref, _ in page.slots)
    assert number_problems(html) == []


@pytest.mark.parametrize("html", [
    "<p>77% of contracts</p>", "<p>two contracts</p>",
    '<p><span data-num="changes:years.all.contracts|count">3,355</span></p>',
])
def test_a_typed_or_wrong_number_is_caught(html):
    assert number_problems(html)


def test_the_page_matches_a_fresh_build():
    assert PAGE.read_text() == bc.build(), "run: python -m pipeline.build_change_orders"


@pytest.mark.parametrize("fmt, value, text", [
    ("billion1", 47338302170.72, "$47.3 billion"), ("billion2", 24739079883.0, "$24.74 billion"),
    ("million0", -40129624.0, "\u2212$40 million"), ("plus_million", 1404736748.0, "+$1,405M"),
    ("plus_million", -5e6, "\u2212$5M"), ("plus_pct1", 0.0708, "+7.1%"), ("plus_pct1", -0.0708, "\u22127.1%"),
])
def test_formats(fmt, value, text):
    assert slots.FORMATS[fmt](value) == text


def test_the_totals_agree_with_each_other():
    assert list(S["years"]) == YEARS
    years = [S["years"][y] for y in YEARS[1:]]
    everything = S["years"]["all"]
    assert sum(y["contracts"] for y in years) == everything["contracts"]
    for y in [everything, *years]:
        assert y["award"] + sum(s["amount"] for s in y["steps"].values()) == pytest.approx(y["paid"], abs=0.01)
        for b in y["budgets"].values():
            assert b["ok"] + b["over"] == b["under"] + b["near"] + b["over"] == y["contracts"]
    for key in cd.BUDGETS:
        assert sum(y["budgets"][key]["ok"] for y in years) == everything["budgets"][key]["ok"]
    swing = everything["budgets"]["all_changes"]["ok"] - everything["budgets"]["award"]["ok"]
    assert S["moves"]["to_ok"] - S["moves"]["to_over"] == swing
    m = S["meta"]
    assert m["all_contracts"] + m["superseded"] + m["held_out"] == m["rows"]


def test_only_totals_are_published():
    """No contract's own figures. The one contract named is in a failed check's own description."""
    assert [p.name for p in cd.OUT.parent.iterdir()] == ["summary.json"]
    without_checks = {k: v for k, v in S.items() if k not in ("completed", "bids")}
    assert not re.search(r"\d{4}-\d{2}-\d{3}\b", json.dumps(without_checks))


# --- wording -----------------------------------------------------------------------------------------

def test_the_finding_follows_the_values():
    assert plain(words.finding(S)) == (
        "It depends on the budget: 77.0% of 3,354 Texas highway contracts finished no more than 10% over the "
        "original award, but 94.1% did once all change orders were added to it.")
    same = changed(years__all__budgets__all_changes__ok_rate=0.78)
    assert words.finding(same).startswith("The choice of budget makes little difference")
    assert ", and " in words.finding(same) and ", but " not in words.finding(same)


def test_the_saved_finding_is_the_page_finding_and_the_home_page_links_here():
    # The home page leads with the plan-vs-actual finding instead (approved by Aaron, Dec 28, 2026).
    assert S["finding"] == plain(words.finding(S))
    assert S["finding"] in text_of(PAGE.read_text())
    assert '<a href="change-orders.html">See the highway budgets</a>' in (SITE / "index.html").read_text()


@pytest.mark.parametrize("rate, text", [(0.774, "barely moves"), (0.85, "raises"), (0.70, "lowers")])
def test_the_third_party_sentence(rate, text):
    assert text in words.third_party_sentence(changed(years__all__budgets__third_party__ok_rate=rate))


@pytest.mark.parametrize("rate, text", [(0.752, "down from"), (0.780, "about the same as"), (0.9, "up from")])
def test_the_latest_year_sentence(rate, text):
    assert text in words.latest_sentence(changed(years__2026__budgets__award__ok_rate=rate))


def test_the_other_sentences_follow_the_values():
    assert "every year" in words.every_year_sentence(S)
    assert "some years" in words.every_year_sentence(changed(years__2024__budgets__all_changes__ok_rate=0.77))
    assert "Another" not in words.moves_sentence(changed(moves__to_over=0))
    assert "Every year matches" in words.dashboard_sentence(S)
    assert "Not every year" in words.dashboard_sentence(changed(dashboard__matching=3))
    assert "failed" in words.award_sentence(S)
    assert "failed" not in words.award_sentence(changed(award_match__matching=185))
    assert "less than the full set" in words.sample_sentence(S)
    assert "more than the full set" in words.sample_sentence(changed(low_bid__growth_rate=0.2))
    assert "1 fails. " in plain(words.failures_sentence(S)) and "9 fail." in plain(words.failures_sentence(S))


def test_the_bridge_sentence_follows_the_values():
    assert "7.1% more. Most of the increase, 82%," in plain(words.bridge_sentence(S, "all"))
    assert "Less than half" in words.bridge_sentence(changed(years__all__change_order_share=0.4), "all")
    mixed = changed(years__all__steps__everything_else__amount=-1.0)      # a share would mislead here
    assert "increase" not in words.bridge_sentence(mixed, "all")
    assert "} less." in words.bridge_sentence(changed(years__all__growth=-1.0), "all")


def test_the_low_bidder_result_is_reported_as_saved():
    run = json.loads((cd.HERE / "low_bid_test_runs.json").read_text())[0]
    assert run["results"][0]["reading"] == "inconclusive"
    assert words.low_bid_sentence(S).startswith("The result is inconclusive")
    assert "gives the same reading" in words.low_bid_sentence(S)
    assert "changes the reading" in words.low_bid_sentence(changed(low_bid__without__0__reading="link"))
    assert words.low_bid_sentence(changed(low_bid__main__reading="link")).startswith("The test found a link")


@pytest.mark.parametrize("text", [
    "Contracts finished Sep 1, 2022 to Aug 31, 2026", "Data downloaded Dec 23, 2026", "Data as of Aug 31, 2026",
    "Change orders are net", "this page doesn't say why costs grew", "The analysis is mine, not TxDOT's.",
    "Amounts aren't adjusted for inflation", "I treat the result as exploratory",
    "The dashboard shows the result with third-party change orders only, and with all of them.",
])
def test_the_limits_are_on_the_page(text):
    assert text in text_of(PAGE.read_text())


@pytest.mark.parametrize("word", ["within 10%", "wasteful", "waste", "hidden", "legislature", "{{", "}}"])
def test_wording_the_page_must_not_use(word):
    assert word not in text_of(PAGE.read_text())


def test_every_failed_check_is_on_the_page():
    text = text_of(slots.fill_plain(PAGE.read_text(), OUT))
    for source in ("completed", "bids"):
        failed = [c for c in S[source]["checks"] if c["status"] == "FAIL"]
        assert len(failed) == S[source]["failed"] > 0
        for c in failed:
            assert f"FAILED: {c['name']}" in text.replace("&amp;", "&").replace("&#x27;", "'"), c["name"]
    assert S["completed"]["load"] == S["bids"]["load"] == "provisional"


# --- charts -------------------------------------------------------------------------------------------

def test_every_year_has_both_charts_at_both_sizes():
    html = PAGE.read_text()
    blocks = re.findall(r'<div data-year-block="(\w+)"( hidden)?>', html)
    assert [y for y, _ in blocks] == YEARS * 2
    assert all((y == "all") != bool(hidden) for y, hidden in blocks)
    assert html.count('<svg class="bars phone"') == html.count('<svg class="bars wide"') == len(blocks)


def bars(svg, css):
    """Left edge and width of each bar, read back from its path."""
    out = []
    for d in re.findall(rf'<path class="bar {css}" d="([^"]+)"', svg):
        xs = [float(p.split()[0]) for p in re.findall(r"Q[\d.]+ [\d.]+ ([\d.]+ [\d.]+)", d)]
        start = float(re.match(r"M([\d.]+)", d)[1])
        out.append((min(xs + [start]), max(xs) - min(xs + [start])))
    return out


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("size", [charts.PHONE, charts.WIDE])
def test_bar_lengths_match_the_values(year, size):
    y, start, width = S["years"][year], 0, charts.WIDTH[size]
    if size == charts.WIDE:                                              # the bars start after the name and number columns
        _, start, width = charts.columns(size, max(len(name) for _, name in charts.BUDGETS), 120)
    svg = charts.budget_bars(size, year, OUT)
    over = bars(svg, "over")
    for (key, _), (left, length) in zip(charts.BUDGETS, over, strict=True):
        assert length == pytest.approx(width * y["budgets"][key]["over_rate"], abs=0.2)
        assert left + length == pytest.approx(start + width, abs=0.2)
    steps = bars(charts.bridge(size, year, OUT), "step")
    total = bars(charts.bridge(size, year, OUT), "total")[0][1]
    for (key, _), (_, length) in zip(charts.STEPS, steps, strict=True):
        assert length == pytest.approx(total * y["steps"][key]["amount"] / y["growth"], abs=2.1)   # 2px at least


def test_a_step_that_lowers_the_total_still_draws():
    out = OUT | {"changes": changed(years__all__steps__everything_else__amount=-3e8)}
    svg = charts.bridge(charts.PHONE, "all", out)
    assert "\u2212$300M" in re.sub(r"<[^>]+>", "", svg)
    for left, length in bars(svg, "step"):
        assert 0 <= left and left + length <= charts.WIDTH[charts.PHONE] + 0.1


def test_bar_labels_hold_the_real_numbers():
    for label in re.findall(r'class="hit" tabindex="0" role="img" aria-label="([^"]+)"', PAGE.read_text()):
        assert re.match(r"[\d,]+ contracts \([\d.]+%\): |\u2212?\$[\d,]+ million: ", label), label
    y = S["years"]["all"]["budgets"]["award"]
    assert f'aria-label="{y["over"]:,} contracts ({100 * y["over_rate"]:.1f}%): more than 10% over.' in PAGE.read_text()


@pytest.mark.skipif(not JSC.exists(), reason="needs macOS's JavaScript engine")
def test_the_script_splits_labels_and_keeps_the_tip_inside():
    code = """print(JSON.stringify([ChangeOrders.parts("773 contracts (23.0%): more than 10% over. Budget: award"),
      ChangeOrders.tipLeft(10, 100, 343), ChangeOrders.tipLeft(170, 100, 343), ChangeOrders.tipLeft(340, 100, 343)]))"""
    run = subprocess.run([JSC, SCRIPT, "-e", code], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr + run.stdout
    assert json.loads(run.stdout) == [["773 contracts (23.0%)", "More than 10% over. Budget: award"], 0, 120, 243]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_bar_colors_can_be_told_apart(mode):
    p = palettes()[mode]
    assert min(contrast(p[c], p["background"]) for c in ("under", "over", "fpa", "muted")) >= 3
    apart = lambda a, b, m=None: 100 * sum((x - y) ** 2 for x, y in zip(oklab(p[a], m), oklab(p[b], m))) ** 0.5
    for a, b in (("under", "near"), ("near", "over"), ("under", "over")):
        assert apart(a, b) >= 15 and min(apart(a, b, PROTAN), apart(a, b, DEUTAN)) >= 8, (a, b)


def test_nothing_loads_from_outside_the_site():
    for tag, attrs in Reader(PAGE.read_text()).tags:
        assert tag != "iframe"
        if tag != "a":
            for name in ("src", "srcset", "href", "poster", "data"):
                assert "//" not in (attrs.get(name) or ""), attrs
        elif "//" not in attrs["href"] and attrs["href"] != slots.email_link():
            assert (SITE / attrs["href"]).is_file(), attrs["href"]
    assert not re.search(r"https?://|fetch\(|import ", SCRIPT.read_text())


# --- against the clean tables, where they exist -----------------------------------------------------------

@pytest.mark.skipif(not (cd.CLEAN / "txdot_completed" / "contracts.csv.gz").is_file(),
                    reason="the data isn't on this computer")
def test_the_published_file_matches_a_fresh_run():
    assert json.loads(cd.OUT.read_text()) == json.loads(json.dumps(cd.compute()))
    rows = cd.table("txdot_completed/contracts.csv.gz")
    rows = rows[rows.third_party != ""]
    # The award score again, straight from the amounts rather than the stored flag.
    good = sum(Decimal(p) <= Decimal(a) * Decimal("1.1") for p, a in zip(rows.paid, rows.award))
    assert good == S["years"]["all"]["budgets"]["award"]["ok"]
