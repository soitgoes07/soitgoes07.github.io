"""The home page: every number comes from facts.json, and nothing loads from outside the site."""
import json
import re
from html.parser import HTMLParser

import pytest

from pipeline import build_home as bh, slots
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"
PAGE = SITE / "index.html"
CSS = SITE / "style.css"

NUMBER = re.compile(
    r"\d|\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|"
    r"millions?|billions?|dozens?)\b", re.I)
SPOKEN_ATTRIBUTES = {"alt", "title", "aria-label", "placeholder"}


class Reader(HTMLParser):
    """Splits a page into text inside fact and pipeline-figure slots, and all other text a visitor or
    search engine sees."""

    def __init__(self, html):
        super().__init__()
        self.slots, self.other, self.tags = [], [], []
        self._fact = self._hidden = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        self.other += [v for k, v in attrs.items() if k in SPOKEN_ATTRIBUTES and v]
        if tag == "meta" and attrs.get("name") != "viewport":
            self.other.append(attrs.get("content") or "")
        if tag in ("script", "style"):
            self._hidden = tag
        if "data-fact" in attrs:
            self._fact = attrs["data-fact"]
            self.slots.append([self._fact, ""])
        if "data-num" in attrs:
            self._fact = "num " + attrs["data-num"]
            self.slots.append([self._fact, ""])

    def handle_endtag(self, tag):
        if tag == self._hidden:
            self._hidden = None
        self._fact = None

    def handle_data(self, data):
        if self._hidden:
            return
        if self._fact is not None:
            self.slots[-1][1] += data
        else:
            self.other.append(data)


def traced(ref, text):
    """Whether a figure is exactly what its pipeline output file holds."""
    try:
        return text == slots.show(slots.load(), *re.fullmatch(r"(\w+):(.+)\|(\w+)", ref).groups())
    except (AttributeError, KeyError, IndexError, StopIteration, TypeError, ValueError):
        return False


def number_problems(html, facts):
    """Every number on the page that isn't an approved fact or a pipeline figure in its own slot."""
    page = Reader(html)
    problems = [t.strip() for t in page.other if NUMBER.search(t)]
    for fact_id, text in page.slots:
        if fact_id.startswith("num "):
            if not traced(fact_id[4:], text):
                problems.append(f"{fact_id}: {text}")
            continue
        fact = facts.get(fact_id, {})
        if text not in (fact.get("figure"), fact.get("in_words")):
            problems.append(f"{fact_id}: {text}")
    return problems


def visible_text(html):
    page = re.sub(r"<(script|style).*?</\1>", "", html, flags=re.S)
    parser = HTMLParser()
    out = []
    parser.handle_data = out.append
    parser.feed(page)
    return re.sub(r"\s+", " ", "".join(out))


# --- numbers -------------------------------------------------------------------------------

FACTS = {"years": {"id": "years", "figure": "6", "in_words": "six", "approved": "2026-12-19"}}


@pytest.mark.parametrize("html", [
    "<p>I priced 40 bids.</p>",
    "<p>I priced forty bids.</p>",
    "<title>Top 5 analyst</title>",
    '<meta name="description" content="Over 200 bids">',
    '<img src="a.png" alt="7 bids">',
    '<p><span data-fact="years">7</span> years</p>',
    '<p><span data-fact="unknown">6</span> years</p>',
    '<p><span data-fact="years">6</span> years and 6 more</p>',
    '<p><span data-num="summary:meta.stocks|count">35</span> stocks</p>',
    '<p><span data-num="summary:meta.nothing|count">36</span> stocks</p>',
    '<p><span data-num="typed by hand">36</span> stocks</p>',
    '<p><span data-num="summary:meta.stocks|count">36</span> stocks over 7 years</p>',
])
def test_a_number_not_from_the_facts_file_is_caught(html):
    assert number_problems(html, FACTS)


def test_an_approved_number_in_its_slot_is_allowed():
    html = '<p><span data-fact="years">6</span>, or <span data-fact="years">six</span></p>'
    assert number_problems(html, FACTS) == []


def test_every_number_on_the_page_comes_from_the_facts_file():
    html = PAGE.read_text()
    assert Reader(html).slots, "the page shows no facts at all"
    assert number_problems(html, bh.load_facts()) == []


def test_the_page_matches_a_fresh_build():
    assert PAGE.read_text() == bh.build(), "run: python -m pipeline.build_home"


def test_changing_a_fact_changes_the_page():
    facts = json.loads(json.dumps(bh.load_facts()))
    facts["past_estimates"]["figure"] = "99,999+"
    html = bh.build(facts=facts)
    assert "99,999+" in html and "10,000+" not in html


def test_a_fact_without_an_approval_date_stops_the_build():
    facts = json.loads(json.dumps(bh.load_facts()))
    facts["past_estimates"]["approved"] = ""
    with pytest.raises(bh.BuildError, match="past_estimates"):
        bh.build(facts=facts)


# --- approved wording ----------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    # Approved by Aaron, Dec 27, 2026.
    "Pricing and financial analyst I've always been good with numbers, and they've always spoken to me. "
    "In every job I've had, I ended up being the numbers guy, whether that meant pricing bids, checking "
    "contracts or digging through job costs to see where the money was going. What I love most is finding "
    "the bigger trends hiding in the data, and then getting those findings to the people who need them.",
    "My background is pretty diverse, and that's helped me come at problems from more directions. "
    "Bartending made me a better communicator, whether I'm talking with a project manager or a crew out "
    "in the field.",
    "Commercial construction and estimating I started as a project accountant, learned the work quickly "
    "and was soon trusted with more financial responsibility, which led to a promotion to estimator. I "
    "went from reporting on job costs to pricing the work itself, and finding opportunities to price it "
    "better is what motivates me most.",
    "I helped lead a shift in our pricing strategy that used economies of scale to compete for larger jobs, "
    "and my analysis showed that those jobs could bring in much more profit overall, even at a lower gross "
    "profit percentage. I also built cost libraries and my own tracking tools for a commercial coatings "
    "subcontractor I co-founded.",
    "I've handled contract accounting, job-cost reporting and AR/AP forecasting, and I also took care of "
    "ordering and finances at restaurants where I worked.",
    "I organized 10,000+ past estimates and six years of job-cost data to find the staffing level with the "
    "lowest job cost, and I learned along the way that estimators tended to underbid the jobs they won.",
    "I'd love to join a team as a pricing, financial or data analyst and help people make sense of their "
    "numbers, and I'm open to relocating. Thank you for taking the time to look through my work. "
    "If you'd like to talk, please email me at abeaman95@gmail.com or find me on LinkedIn.",
])
def test_the_approved_wording_is_used_exactly(text):
    assert text in visible_text(PAGE.read_text())


# --- "My work" sections ----------------------------------------------------------------------

def sections(**changes):
    first = {"id": "pricing", "heading": "Pricing", "on": True, "page": "pricing.html",
             "summary": "A finding.", "link_text": "Read the case study"} | changes
    return [first, {"id": "fpa", "heading": "FP&A", "on": False}]


def test_the_pricing_fpa_and_data_sections_are_on():
    assert {s["id"]: s["on"] for s in bh.load_sections()} == {
        "pricing": True, "fpa": True, "data": True}
    html = PAGE.read_text()
    assert "work-data" in html and "work-fpa" in html and "work-pricing" in html


def test_my_work_is_absent_while_every_section_is_off():
    assert "My work" not in bh.build(sections=[s | {"on": False} for s in bh.load_sections()])


def test_only_sections_switched_on_appear(tmp_path):
    (tmp_path / "pricing.html").write_text("")
    html = bh.build(sections=sections(), site=tmp_path)
    assert "My work" in html and 'href="pricing.html"' in html
    assert "FP&amp;A" not in html


def test_a_section_without_its_page_stops_the_build(tmp_path):
    with pytest.raises(bh.BuildError, match="pricing.html"):
        bh.build(sections=sections(), site=tmp_path)


@pytest.mark.parametrize("field", ["summary", "link_text", "page"])
def test_a_section_without_its_text_stops_the_build(tmp_path, field):
    (tmp_path / "pricing.html").write_text("")
    with pytest.raises(bh.BuildError, match=field):
        bh.build(sections=sections(**{field: ""}), site=tmp_path)


# --- links, outside requests, colors -----------------------------------------------------------

def test_nothing_loads_from_outside_the_site():
    for tag, attrs in Reader(PAGE.read_text()).tags:
        assert tag not in ("script", "iframe"), tag
        if tag != "a":
            for name in ("src", "srcset", "href", "poster", "data"):
                assert "//" not in (attrs.get(name) or ""), attrs
    assert not re.search(r"@import|url\(|//", CSS.read_text())


def test_links_lead_to_pages_that_exist():
    for tag, attrs in Reader(PAGE.read_text()).tags:
        href = attrs.get("href")
        if href and "//" not in href and not href.startswith("#") and href != slots.email_link():
            assert (SITE / href).is_file(), href


def test_every_page_has_the_approved_contacts_and_no_others():
    """Aaron, Dec 27, 2026. Another email address or profile, on any page, fails here."""
    assert slots.contact("linkedin") == "https://www.linkedin.com/in/aaronbeaman"
    assert slots.email_link() == "mailto:abeaman95@gmail.com"
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) >= 4
    for page in pages:
        html = page.read_text()
        assert set(re.findall(r"mailto:[^\"]*", html)) == {slots.email_link()}, page.name
        assert set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", html)) == {slots.email_link().removeprefix("mailto:")}, page.name
        assert set(re.findall(r"[^\"]*linkedin\.com[^\"]*", html)) == {slots.contact("linkedin")}, page.name


def palettes():
    light, dark = re.findall(r":root\s*\{(.*?)\}", CSS.read_text(), re.S)
    read = lambda block: dict(re.findall(r"--([\w-]+):\s*(#[0-9a-f]{6})", block))
    return {"light": read(light), "dark": read(light) | read(dark)}


def contrast(a, b):
    def luminance(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("color", ["text", "muted", "pricing", "fpa", "data"])
def test_text_colors_are_readable(mode, color):
    palette = palettes()[mode]
    assert contrast(palette[color], palette["background"]) >= 4.5
