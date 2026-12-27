"""Builds site/change-orders.html from the totals pipeline/change_order_data.py wrote.

Run from the repository root:  python -m pipeline.build_change_orders
"""
from pathlib import Path

from pipeline import change_order_charts as charts, change_order_sentences as words
from pipeline.build_market import both_sizes, table
from pipeline.slots import add_contacts, fill, load

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "site" / "change-orders.html"
TEMPLATE = HERE / "templates" / "change-orders.html"
STATUS = {"PASS": "Passed", "FAIL": "FAILED", "NOT YET": "Not ready yet", "FIXED": "Fixed", "CAN'T RUN": "Can't be run"}


def picker(years):
    label = lambda y: "All years" if y == "all" else f"{{{{changes:years.{y}|key}}}}"
    return ('<div class="years" role="group" aria-label="Fiscal year">' + "".join(
        f'<button type="button" data-year="{y}" aria-pressed="{"true" if y == "all" else "false"}">{label(y)}</button>'
        for y in years) + "</div>")


def by_year(years, draw):
    """One block per year. Only the first shows until the script switches them."""
    return "".join(f'<div data-year-block="{y}"{"" if y == "all" else " hidden"}>{draw(y)}</div>' for y in years)


def details(summary, inside):
    return f"<details><summary>{summary}</summary>{inside}</details>"


def budget_table(year):
    rows = [[name] + [f"{words.count(year, key, part)} ({words.rate(year, key, part + '_rate')})"
                      for part in ("ok", "over", "under")] for key, name in charts.BUDGETS]
    return table(f"Contracts against each budget, {words.span(year)}",
                 ["Budget", f"No more than {words.LIMIT} over", f"More than {words.LIMIT} over",
                  f"More than {words.UNDER} under"], rows, {1, 2, 3})


def bridge_table(year):
    ref = f"changes:years.{year}"
    rows = [["Original awards", f"{{{{{ref}.award|million0}}}}", ""]]
    rows += [[name, f"{{{{{ref}.steps.{key}.amount|million0}}}}", f"{{{{{ref}.steps.{key}.rate|plus_pct1}}}}"]
             for key, name in charts.STEPS]
    rows.append(["Amount paid", f"{{{{{ref}.paid|million0}}}}", f"{{{{{ref}.growth_rate|plus_pct1}}}}"])
    return table(f"From award to amount paid, {words.span(year)}",
                 ["Step", "Amount", "Compared with the awards"], rows, {1, 2})


def year_table(s):
    rows = []
    for y in s["years"]:
        if y != "all":
            ref = f"changes:years.{y}"
            rows.append([f"{{{{{ref}|key}}}}", f"{{{{{ref}.contracts|count}}}}", f"{{{{{ref}.growth_rate|plus_pct1}}}}"]
                        + [words.rate(y, b) for b, _ in charts.BUDGETS])
    return table(f"Share of contracts no more than {words.LIMIT} over, by fiscal year",
                 ["Fiscal year", "Contracts", "Paid above award"] + [name for _, name in charts.BUDGETS],
                 rows, {1, 2, 3, 4, 5})


def column_table(s):
    rows = [[f"{{{{changes:budget_column.{i}.from|date}}}} to {{{{changes:budget_column.{i}.to|date}}}}",
             f"{{{{changes:budget_column.{i}.definition|text}}}}",
             f"{{{{changes:budget_column.{i}.matching|count}}}} of {{{{changes:budget_column.{i}.rows|count}}}}"]
            for i in range(len(s["budget_column"]))]
    return table("What TxDOT's under/over budget column measured",
                 ["Files covering", "What it measured", "Rows that fit"], rows, {2})


def dashboard_table(s):
    ref = "changes:dashboard.years"
    rows = [[f"{{{{{ref}.{i}.year|year}}}}", f"{{{{{ref}.{i}.contracts|count}}}}",
             f"{{{{{ref}.{i}.third_party|pct2}}}}", f"{{{{{ref}.{i}.their_third_party|pct1}}}}",
             f"{{{{{ref}.{i}.all_changes|pct2}}}}", f"{{{{{ref}.{i}.their_all_changes|pct1}}}}"]
            for i in range(len(s["dashboard"]["years"]))]
    return table("On-budget results: this page and TxDOT's dashboard",
                 ["Fiscal year", "Contracts", "Third-party changes: here", "TxDOT", "All changes: here", "TxDOT"],
                 rows, {1, 2, 3, 4, 5})


def check_list(s, source):
    return "<ul>" + "".join(
        f"<li><strong>{STATUS[c['status']]}:</strong> {{{{changes:{source}.checks.{i}.name|text}}}}. "
        f'<span class="small">{{{{changes:{source}.checks.{i}.detail|text}}}}</span></li>'
        for i, c in enumerate(s[source]["checks"])) + "</ul>"


def build(out=None):
    out = out or load()
    s = out["changes"]
    years = list(s["years"])
    budgets = lambda y: (f"<p>{words.budgets_sentence(y)}</p>"
                         f'<figure class="chart">{both_sizes(lambda size: charts.budget_bars(size, y, out))}</figure>'
                         + details("See these numbers in a table", budget_table(y)))
    bridge = lambda y: (f"<p>{words.bridge_sentence(s, y)}</p>"
                        f'<figure class="chart">{both_sizes(lambda size: charts.bridge(size, y, out))}</figure>'
                        + details("See these numbers in a table", bridge_table(y)))
    blocks = {
        "finding": words.finding(s), "third_party": words.third_party_sentence(s), "moves": words.moves_sentence(s),
        "every_year": words.every_year_sentence(s), "latest": words.latest_sentence(s), "picker": picker(years),
        "budget_blocks": by_year(years, budgets), "bridge_blocks": by_year(years, bridge),
        "year_table": year_table(s), "repeats": words.repeats_sentence(), "column_table": column_table(s),
        "low_bid": words.low_bid_sentence(s), "sample": words.sample_sentence(s),
        "dashboard": words.dashboard_sentence(s), "dashboard_table": dashboard_table(s),
        "award_match": words.award_sentence(s), "failures": words.failures_sentence(s), "completed_checks": check_list(s, "completed"),
        "bid_checks": check_list(s, "bids"), "dashboard_url": s["dashboard"]["url"].replace("&", "&amp;"),
    }
    page = TEMPLATE.read_text()
    for name, html in blocks.items():
        if "{{" + name + "}}" not in page:
            raise ValueError(f"the template has no place for {name}")
        page = page.replace("{{" + name + "}}", html)
    return fill(add_contacts(page), out)


if __name__ == "__main__":
    PAGE.write_text(build())
    print("Wrote site/change-orders.html")
