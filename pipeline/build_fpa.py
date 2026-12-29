"""Builds site/plan-vs-actual.html from the file pipeline/fpa_data.py wrote.

Run from the repository root:  python -m pipeline.build_fpa
"""
from html import escape
from pathlib import Path

from pipeline import fpa_charts as charts, fpa_sentences as words
from pipeline.build_change_orders import STATUS, details
from pipeline.build_market import both_sizes, table
from pipeline.slots import add_contacts, fill, load

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "site" / "plan-vs-actual.html"
TEMPLATE = HERE / "templates" / "plan-vs-actual.html"
CASES = ["downside", "base", "upside"]


def switch(name, label, options, draw):
    """Buttons, and one block for each. Only the first shows until the script switches them; without JavaScript, all of them show."""
    buttons = "".join(f'<button type="button" data-pick="{k}" aria-pressed="{"false" if i else "true"}">{text}</button>'
                      for i, (k, text) in enumerate(options.items()))
    blocks = "".join(f'<div data-picker="{name}" data-block="{k}"{" hidden" if i else ""}>{draw(k)}</div>' for i, k in enumerate(options))
    return f'<div class="picks" id="{name}" role="group" aria-label="{label}">{buttons}</div>', blocks


def figure(draw):
    return f'<figure class="chart">{both_sizes(draw)}</figure>'


def score_table(s, measure):
    ref = f"plan:scorecard.{measure}.years"
    return table(f"{words.MEASURES[measure]} per share: January's range and the result",
                 ["Year", "January's range", "Result", "From the middle", "Where it landed"],
                 [[f"{{{{{ref}.{y}|key}}}}", f"{{{{{ref}.{y}.plan_from|dollars2}}}} to {{{{{ref}.{y}.plan_to|dollars2}}}}",
                   f"{{{{{ref}.{y}.result|dollars2}}}}", f"{{{{{ref}.{y}.miss_rate|plus_pct1}}}}", f"{{{{{ref}.{y}.verdict|text}}}}"]
                  for y in s["scorecard"][measure]["years"]], {1, 2, 3})


def sales_table(s):
    ref = "plan:sales_plans"
    return table("The sales plan in the company's words, and what sales did",
                 ["Year", "What the company said in January", "Change in sales"],
                 [[f"{{{{{ref}.{y}|key}}}}", f"{{{{{ref}.{y}.words|text}}}}", f"{{{{{ref}.{y}.growth|plus_pct1}}}}"] for y in s["sales_plans"]], {2})


def bridge_table(s, who):
    ref = f"plan:splits.{s['meta']['last_year']}.{who}"
    rows = []
    for k, name in words.PARTS.items():
        p, at = s["splits"][str(s["meta"]["last_year"])][who]["parts"][k], f"{ref}.parts.{k}"
        if p["listed"] == "not listed":
            rows.append([name, "not listed", "", ""])
        else:
            listed = p["listed"] == "listed"
            rows.append([name, f"{{{{{at}.rate|plus_pct0}}}}" if listed else "", f"{{{{{at}.amount|about_plus}}}}",
                         f"{{{{{at}.amount_from|about_plus}}}} to {{{{{at}.amount_to|about_plus}}}}" if listed else ""])
    rows.append(["Change in sales, as reported", f"{{{{{ref}.change_rate|plus_pct1}}}}", f"{{{{{ref}.change|plus_million}}}}", ""])
    return table(f"{words.SEGMENTS[who]}: from {{{{plan:meta.prior_year|year}}}} sales to {{{{plan:meta.last_year|year}}}} sales",
                 ["Step", "PPG's percentage", "Estimate", "Could be anywhere from"], rows, {1, 2, 3})


def case_table():
    ref = "plan:forecast.company.cases"
    return table("PPG's sales in each case",
                 ["Case", "Fourth quarter", "Change from last year", "Full year {{plan:next_plan.year|text}}", "Change from last year"],
                 [[c.capitalize(), f"{{{{{ref}.{c}.fourth_quarter|million0}}}}", f"{{{{{ref}.{c}.growth|plus_pct1}}}}",
                   f"{{{{{ref}.{c}.full_year|million0}}}}", f"{{{{{ref}.{c}.full_year_growth|plus_pct1}}}}"] for c in CASES], {1, 2, 3, 4})


def driver_table(s):
    rows = []
    for k, x in s["forecast"]["segments"].items():
        ref = f"plan:forecast.segments.{k}"
        rows.append([words.SEGMENTS[k]] + [f"{{{{{ref}.parts.{p}.rate|plus_pct1}}}}" if p in ("price", "units") or x["parts"][p]["listed"] else "none listed"
                                           for p in ("price", "units", "currency", "deals")]
                    + [f"{{{{{ref}.cases.base.fourth_quarter|million0}}}}", f"{{{{{ref}.point_full_year|million0}}}}"])
    return table("What the base case assumes for the fourth quarter, by segment",
                 ["Segment", "Price", "Volume", "Currency", "Bought and sold", "Fourth-quarter sales", "What a point is worth over a year"], rows, {1, 2, 3, 4, 5, 6})


def past_table(s):
    ref = "plan:forecast.past_test"
    return table("The same rule on quarters that have already been reported",
                 ["Quarter", "The rule said", "PPG reported", "Miss", "Miss, %"],
                 [[f"{{{{{ref}.{q}|quarter}}}}", f"{{{{{ref}.{q}.company.forecast|million0}}}}", f"{{{{{ref}.{q}.company.actual|million0}}}}",
                   f"{{{{{ref}.{q}.company.miss|plus_million}}}}", f"{{{{{ref}.{q}.company.miss_rate|plus_pct1}}}}"] for q in s["forecast"]["past_test"]],
                 {1, 2, 3, 4})


def check_list(s):
    return "<ul>" + "".join(
        f"<li><strong>{STATUS[c['status']]}:</strong> {{{{plan:checks.{i}.name|text}}}}. "
        f'<span class="small">{{{{plan:checks.{i}.detail|text}}}}</span></li>' for i, c in enumerate(s["checks"])) + "</ul>"


def source_list(s, company):
    out = []
    for i, x in enumerate(s["source_list"]):
        if x["title"].startswith(company):
            filed = f"filed {{{{plan:source_list.{i}.filed|date}}}}" if x["filed"] else "updated with each filing"
            out.append(f'<li><a href="{escape(x["url"])}">{{{{plan:source_list.{i}.title|text}}}}</a>, {filed}</li>')
    return "<ul>" + "".join(out) + "</ul>"


def build(out=None):
    out = out or load()
    s = out["plan"]
    score_picker, score_blocks = switch("measure", "Profit measure", words.MEASURES, lambda m: (
        f"<p>{words.score_sentence(s, m)}</p>" + figure(lambda size: charts.scorecard(size, m, out)) + details("See these numbers in a table", score_table(s, m))))
    bridge_picker, bridge_blocks = switch("segment", "Part of the business", words.SEGMENTS, lambda w: (
        f"<p>{words.bridge_sentence(s, w)}</p>" + figure(lambda size: charts.bridge(size, w, out)) + details("See these numbers in a table", bridge_table(s, w))))
    blocks = {
        "finding": words.finding(s), "score_picker": score_picker, "score_blocks": score_blocks, "width": words.width_sentence(s),
        "sales_words": words.words_sentence(s), "sales_table": sales_table(s), "ppg_plan": words.ppg_sentence(s), "bridge_picker": bridge_picker,
        "bridge_blocks": bridge_blocks, "forecast": words.forecast_sentence(s), "case_table": case_table(), "driver_table": driver_table(s),
        "past": words.past_sentence(s), "past_table": past_table(s), "point": words.point_sentence(s), "checks": words.checks_sentence(s),
        "check_list": check_list(s), "shw_sources": source_list(s, "Sherwin-Williams"), "ppg_sources": source_list(s, "PPG"),
    }
    page = TEMPLATE.read_text()
    for name, html in blocks.items():
        if "{{" + name + "}}" not in page:
            raise ValueError(f"the template has no place for {name}")
        page = page.replace("{{" + name + "}}", html)
    return fill(add_contacts(page), out)


if __name__ == "__main__":
    PAGE.write_text(build())
    print("Wrote site/plan-vs-actual.html")
