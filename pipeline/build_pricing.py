"""Builds site/pricing.html from the totals pipeline/pricing_data.py wrote.

Run from the repository root:  python -m pipeline.build_pricing
Every part loops over the states and groups in the output file. To add a state, see pipeline/pricing_states.py.
"""
import json
import re
from html import escape
from pathlib import Path

from pipeline import pricing_charts as charts, pricing_sentences as words
from pipeline.build_change_orders import STATUS, details
from pipeline.build_market import both_sizes, table
from pipeline.pricing_states import STATES
from pipeline.slots import add_contacts, fill, load

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "site" / "pricing.html"
CSS = HERE.parent / "site" / "style.css"
TEMPLATE = HERE / "templates" / "pricing.html"
STATUSES = STATUS | {"HELD": "Some held back", "ALERT": "Worth a look"}
slot = words.slot


class BuildError(Exception):
    pass


def paragraph(text, css=""):
    return f"<p{css}>{text}</p>" if text else ""


def legend(s):
    return '<ul class="legend" role="list">' + "".join(
        f'<li class="key"><span class="swatch {charts.look(s, k)}"></span>{escape(g["label"], quote=False)}</li>' for k, g in s["groups"].items()) + "</ul>"


def calculator(s):
    """The starting figures, from the output file. site/pricing.js recalculates them as the reader moves a slider."""
    i = words.raised(s)
    even = lambda k, g: slot(f"groups.{k}.curve.{i}.break_even", "pct1") if g["curve"][i]["break_even"] is not None else "Any"
    rows = "".join(f'<tr data-group="{k}"><td><span class="swatch {charts.look(s, k)}"></span>{escape(g["label"], quote=False)}</td>'
                   f'<td class="figure" data-out="kept">{slot(f"groups.{k}.curve.{i}.kept", "pct1")}</td>'
                   f'<td class="figure" data-out="profit">{slot(f"groups.{k}.example", "plus_pct1")}</td>'
                   f'<td class="figure" data-out="even">{even(k, g)}</td></tr>' for k, g in s["groups"].items())
    slider = lambda name, label, value, low, high: (
        f'<label for="{name}">{label} <output id="{name}-out" for="{name}">{slot(f"meta.{value}", "pct1")}</output></label>'
        f'<input type="range" id="{name}" min="{low}" max="{high:g}" step="0.5" value="{100 * s["meta"][value]:g}"/>')
    return ('<div class="calculator"><div class="sliders"><div>' + slider("increase", "Price increase", "raise", 0.5, 100 * s["meta"]["top"]) + "</div><div>"
            + slider("margin", "Profit today, as a share of the price", "margin", 1, 25) + "</div></div>"
            '<div class="scroll" tabindex="0" role="region" aria-label="Results"><table aria-live="polite"><thead><tr><th>Jobs</th><th class="figure">Wins kept</th>'
            f'<th class="figure">Change in total profit</th><th class="figure">Pays off below this profit</th></tr></thead><tbody>{rows}</tbody></table></div></div>')


def calculator_data(s):
    """The same curves for the script, inside the page so nothing has to load."""
    data = {"step": s["meta"]["step"], "top": s["meta"]["top"],
            "groups": {k: {"label": g["label"], "kept": [p["kept"] for p in g["curve"]]} for k, g in s["groups"].items()}}
    return escape(json.dumps(data, ensure_ascii=False))


def real_jobs_table(s):
    """A column for each job, so the table fits a phone."""
    jobs = range(len(s["examples"]))
    rows = [[label] + [slot(f"examples.{i}.{field}", "dollars0") for i in jobs]
            for label, field in (("Winning bid", "winning_bid"), (f"With {words.RAISE} added", "raised"), ("Second-lowest bid", "second"))]
    rows.append(["Result"] + [f"<strong>{'Still wins' if j['wins'] else 'Loses the job'}</strong>" for j in s["examples"]])
    return table("Real bids, before and after the raise", [""] + [f"{slot(f'examples.{i}.name', 'text')}, {s['examples'][i]['place']}" for i in jobs], rows, {i + 1 for i in jobs})


def pictured_table(s):
    rows, k = [], words.leads(s)[0]
    for x in ("thin", "thick"):
        p, change = f"groups.{k}.pictured.{x}", s["groups"][k]["pictured"][x]["change"]
        result = words.pictured_result(change)
        rows.append([f"{slot(f'{p}.margin', 'pct0')} of the price", slot(f"{p}.before", "million1"), slot(f"{p}.after", "million1"),
                     f"<strong>{result if result == 'About the same' else f'Earns {slot(f'{p}.change', 'fall0')} {result}'}</strong>"])
    return table("Total profit on those jobs", ["Profit today", "Before the raise", "After the raise", "Result"], rows, {1, 2})


def forecast_table(s):
    rows = [[f"{s['groups'][t['group']]['label']}, {slot(f'forecast.tries.{i}.to', 'year')}", slot(f"forecast.tries.{i}.forecast", "pct1"),
             slot(f"forecast.tries.{i}.actual", "pct1"), slot(f"forecast.tries.{i}.miss", "points1")] for i, t in enumerate(s["forecast"]["tries"])]
    return details("See every forecast", table(f"Share of wins kept at {words.RAISE} more, forecast from the year before", ["Jobs and year", "Forecast", "Actual", "Off by (points)"], rows, {1, 2, 3}) +
                   '<p class="small">The last column is worked out before rounding, so it can differ slightly from the figures shown.</p>') if rows else ""


def curve_table(s):
    steps = [words.at(s, v / 100) for v in (1, 2, 3, 5, 10, 15) if v / 100 <= s["meta"]["top"] + 1e-9]
    first = next(iter(s["groups"]))
    rows = [[slot(f"groups.{first}.curve.{i}.increase", "pct0")] + [f"{slot(f'groups.{k}.curve.{i}.kept', 'pct1')} "
            f"({slot(f'groups.{k}.curve.{i}.from', 'pct0')} to {slot(f'groups.{k}.curve.{i}.to', 'pct0')})" for k in s["groups"]] for i in steps]
    return table(f"Share of wins kept, with {slot('meta.confidence', 'pct0')} range", ["Price increase"] + [g["label"] for g in s["groups"].values()], rows,
                 set(range(1, len(s["groups"]) + 1)))


def slice_table(s):
    rows = []
    for k, g in s["groups"].items():
        years = "<br>".join(f"{slot(f'groups.{k}.slices.years.{y}', 'key')}: {slot(f'groups.{k}.slices.years.{y}.kept', 'pct1')}" for y in g["slices"]["years"])
        rows.append([g["label"]] + [slot(f"groups.{k}.slices.size.{z}.kept", "pct1") for z in ("smallest", "middle", "largest")] + [years or "Too few jobs in any year"])
    return table(f"Share of wins kept at {words.RAISE} more, by job size and year", ["Jobs", "Smallest third", "Middle third", "Largest third", "By year"], rows, {1, 2, 3})


def gap_table(s):
    rows = [[g["label"], slot(f"groups.{k}.jobs", "count"), slot(f"groups.{k}.gap.median", "pct1"), slot(f"groups.{k}.gap.dollars", "big"),
             slot(f"groups.{k}.gap.rate", "pct1"), slot(f"groups.{k}.one_bid", "count")] for k, g in s["groups"].items()]
    return table("Lowest bid against the second-lowest", ["Jobs", "With competition", "Usual gap", "Added up", "Share of winning bids", "Single bidder"], rows, {1, 2, 3, 4, 5})


# ---- against the engineer's estimate ----

def picker(s, keys):
    return ('<div class="years" role="group" aria-label="Jobs">' + "".join(
        f'<button type="button" data-year="{k}" aria-pressed="{"true" if i == 0 else "false"}">{escape(s["groups"][k]["label"], quote=False)}</button>'
        for i, k in enumerate(keys)) + "</div>") if len(keys) > 1 else ""


def by_group(keys, draw):
    """One block per group. Only the first shows until the script switches them; with JavaScript off, all of them show."""
    return "".join(f'<div data-year-block="{k}"{"" if i == 0 else " hidden"}>{draw(k)}</div>' for i, k in enumerate(keys))


def figure(draw):
    return f'<figure class="chart">{both_sizes(draw)}</figure>'


def bidder_table(s, k):
    rows, ref = [], f"estimates.{k}.bidders"
    for i, p in enumerate(s["estimates"][k]["bidders"]):
        drawn = "" if p["chance"] is None else f"{slot(f'{ref}.{i}.chance', 'plus_pct1')} ({slot(f'{ref}.{i}.chance_from', 'plus_pct1')} to {slot(f'{ref}.{i}.chance_to', 'plus_pct1')})"
        rows.append([words.bidders_text(s, k, i), slot(f"{ref}.{i}.jobs", "count"), slot(f"{ref}.{i}.lowest", "plus_pct1"), slot(f"{ref}.{i}.typical", "plus_pct1"), drawn])
    return table(f"{s['groups'][k]['label']}: bids against the estimate (medians)", ["Bidders", "Jobs", "Lowest bid", "Typical bid", "Drawn at random (range over the draws)"], rows, {1, 2, 3, 4})


def item_table(s, k):
    rows = []
    for kind in ("under", "over"):
        for i in range(len(s["estimates"][k]["items"][kind])):
            ref = f"estimates.{k}.items.{kind}.{i}"
            rows.append([f"{slot(f'{ref}.name', 'text')}<br><span class=\"small\">{slot(f'{ref}.item', 'text')} {slot(f'{ref}.item_name', 'text')}</span>", slot(f"{ref}.jobs", "count"),
                         slot(f"{ref}.estimate", "big"), slot(f"{ref}.miss", "big"), slot(f"{ref}.low_rate", "plus_pct1"), slot(f"{ref}.typical_rate", "plus_pct1")])
    return table(f"{s['groups'][k]['label']}: largest gaps, under and then over", ["Item", "Jobs", "Estimate", "Winners' gap", "Winners", "Typical bid"], rows, {1, 2, 3, 4, 5})


def estimate_sections(s, out):
    """The sections that need an engineer's estimate, for the groups that have one. Nothing at all if none do."""
    keys = list(s["estimates"])
    if not keys:
        return ""
    series = '<ul class="legend" role="list">' + "".join(f'<li class="key"><span class="swatch series-{css}"></span>{name}</li>' for _, css, name in charts.SERIES) + "</ul>"
    crowd = lambda k: (paragraph(words.bidders_sentence(s, k)) + figure(lambda size: charts.bidders(size, k, out)) + details("See these numbers in a table", bidder_table(s, k))
                       + paragraph(words.chance_sentence(s, k)) + paragraph(words.adjusted_sentence(s, k)))

    def misses(k):
        found = s["estimates"][k]["items"]
        if not found or not found["under"] + found["over"]:
            return paragraph(words.estimate_sentence(s, k)) + (paragraph(words.whole_job_sentence(s, k)) if found is None else "")
        left = (f"Based on {slot(f'estimates.{k}.items.jobs', 'count')} jobs. "
                + (f"Another {slot(f'estimates.{k}.items.unsure', 'count')} are left out because their estimate doesn't add up. " if found["unsure"] else "")
                + f"Only items found in at least {slot('meta.min_item_jobs', 'count')} jobs are ranked.")
        return (paragraph(words.estimate_sentence(s, k)) + paragraph(words.items_sentence(s, k))
                + paragraph("Winners' prices minus the estimate, added up over all jobs: the largest gaps on each side", ' class="chart-title"') + figure(lambda size: charts.items(size, k, out))
                + details("See these numbers in a table", item_table(s, k)) + paragraph(left, ' class="small"'))

    painted = keys if any(s["estimates"][k]["painting"] for k in keys) else []         # a group without it says so
    html = f"""
    <section id="bidders">
      <h2>What more bidders really do</h2>
      <p>Before bids open, the state's engineers estimate what each job should cost. {words.no_estimate_sentence(s)}</p>
      {paragraph("Pick a group to update this chart and the ones below it. Point to, tap or tab to a mark for its numbers.", ' class="hint"')}
      {picker(s, keys)}
      {series}
      {by_group(keys, crowd)}
    </section>

    <section id="estimate">
      <h2>Where the engineer's estimate misses</h2>
      {by_group(keys, misses)}
    </section>
"""
    return html + (f"""
    <section id="painting">
      <h2>Bridge painting</h2>
      {by_group(painted, lambda k: paragraph(words.painting_sentence(s, k)))}
    </section>
""" if painted else "")


# ---- checks and sources ----

def state_checks(s, k):
    v = s["states"][k]
    lines = "".join(f"<li><strong>{STATUSES[c['status']]}:</strong> {slot(f'states.{k}.checks.{i}.name', 'text')}."
                    + ("" if c["status"] == "NOT YET" else f' <span class="small">{slot(f"states.{k}.checks.{i}.detail", "text")}</span>') + "</li>"
                    for i, c in enumerate(v["checks"]))
    return details(f"All checks on the {v['name']} data", f"<ul>{lines}</ul>")


def coverage(s):
    rows, notes = [], ""
    for k, v in s["states"].items():
        mine = [g for g in s["groups"] if s["groups"][g]["state"] == k]
        note = f"From {slot(f'states.{k}.since', 'date')} on, {v['why_since']}. " if v["why_since"] else ""
        note += " ".join(f"Contract {slot(f'states.{k}.leave_out.{i}.contract', 'text')} is left out: {escape(x['why'], quote=False)}." for i, x in enumerate(v["leave_out"]))
        note += "".join(f" {slot(f'states.{k}.point_out.{i}.jobs', 'count')} jobs {escape(x['text'], quote=False)}" for i, x in enumerate(v["point_out"]) if x["jobs"])
        notes += f"<li><strong>{v['name']}.</strong> {note}</li>" if note else ""
        rows.append([v["name"], f"{slot(f'states.{k}.first_day', 'date')} to {slot(f'states.{k}.last_day', 'date')}",
                     "<br>".join(f"{s['groups'][g]['label']}: {slot(f'groups.{g}.jobs', 'count')}" for g in mine), slot(f"states.{k}.downloaded", "date")])
    return table("What each state's data covers", ["State", "Bids opened", "Jobs with competition", "Downloaded"], rows, set()) + (f'<ul class="issues">{notes}</ul>' if notes else "")


def sources(states):
    return "Sources: " + "; ".join(f'{escape(x.agency, quote=False)}, <a href="{escape(x.url)}">{escape(x.source, quote=False)}</a>' for x in states) + "."


def cards(s):
    lead, i = words.leads(s), words.raised(s)
    out = [f"<li><strong>{slot(f'groups.{k}.curve.{i}.lost', 'pct0')}</strong> of wins lost at {words.RAISE} more, {escape(s['groups'][k]['label'], quote=False)}</li>" for k in lead[:2]]
    out.append(f"<li><strong>{slot(f'groups.{lead[0]}.gap.dollars', 'big')}</strong> between winners and runners-up, {escape(s['groups'][lead[0]]['label'], quote=False)}</li>")
    out.append(f"<li><strong>{slot('meta.jobs', 'count')}</strong> jobs with competing bids, all states together</li>")
    return "".join(out)


def build(out=None, states=None, css=None):
    out, states = out or load(), states or STATES
    s = out["pricing"]
    if [x.key for x in states] != list(s["states"]):
        raise BuildError("the state list has changed since the figures were made: run python -m pipeline.pricing_data")
    css = CSS.read_text() if css is None else css
    for x in states:
        if len(re.findall(rf"--state-{x.key}:", css)) != 2:
            raise BuildError(f"{x.name} needs a color: add --state-{x.key} to site/style.css, for light and dark")
    blocks = {
        "finding": words.finding(s), "jobs_opened": words.jobs_opened_sentence(s), "real_jobs_table": real_jobs_table(s), "real_jobs": words.real_jobs_sentence(s),
        "bids": words.bids_sentence(s), "pictured": words.pictured_sentence(s), "pictured_table": pictured_table(s), "balance": words.balance_sentence(s),
        "forecast": words.forecast_sentence(s), "forecast_missing": words.forecast_missing(s), "forecast_table": forecast_table(s),
        "break_even": words.break_even_sentence(s), "cards": cards(s), "legend": legend(s), "calculator": calculator(s),
        "calculator_data": calculator_data(s), "curve_chart": figure(lambda size: charts.curves(size, out)), "example": words.example_sentence(s),
        "curve_table": curve_table(s), "size": words.size_sentence(s), "slice_table": slice_table(s), "gap": words.gap_sentence(s), "dollars": words.dollars_sentence(s),
        "gap_chart": figure(lambda size: charts.gaps(size, out)), "gap_table": gap_table(s), "estimate_sections": estimate_sections(s, out),
        "failures": words.failures_sentence(s), "doubtful": words.doubtful_sentence(s), "checks": "".join(state_checks(s, k) for k in s["states"]),
        "rejected": words.rejected_sentence(s), "coverage": coverage(s), "waiting": paragraph(words.waiting_sentence(s)), "sources": sources(states),
        "state_styles": "".join(f".state-{x.key} {{ --state: var(--state-{x.key}); }} " for x in states).strip(),
    }
    page = TEMPLATE.read_text()
    for name, html in blocks.items():
        if "{{" + name + "}}" not in page:
            raise BuildError(f"the template has no place for {name}")
        page = page.replace("{{" + name + "}}", html)
    return fill(add_contacts(page), out)


if __name__ == "__main__":
    PAGE.write_text(build())
    print("Wrote site/pricing.html")
