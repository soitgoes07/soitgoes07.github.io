"""Draws the plan-vs-actual page's charts as static SVG, at a phone and a desktop size.

They use the change-order page's rows, bars and targets, so site/change-orders.js gives them the same details on
hover, tap or focus. Every label's first part, up to the colon, is the figure.
"""
from pipeline.change_order_charts import (BAR, HEAD, ROW, WIDTH, bar, columns, heading, row_top, svg, svg_slots, table_rows, target)
from pipeline.charts import PHONE, WIDE, n
from pipeline.fpa_sentences import MEASURES, PARTS
from pipeline.slots import fill_plain

STEP = 0.1                  # a grid line every ten points
VERDICT = {"inside": "inside January's range of", "above": "above January's range of", "below": "below January's range of"}


def span(s):
    """One scale for both measures, so switching between them doesn't move the ruler."""
    ends = [v for m in s["scorecard"].values() for y in m["years"].values()
            for v in (y["miss_rate"], y["plan_from"] / y["plan_middle"] - 1, y["plan_to"] / y["plan_middle"] - 1)]
    return min(ends) - 0.02, max(ends) + 0.02


def percent_tick(t, wide):
    return ("Middle of plan" if wide else "Middle") if t == 0 else f"{'+' if t > 0 else chr(0x2212)}{abs(100 * t):.0f}%"


def scorecard(size, measure, out):
    """A row per year: January's range as a bar, the result as a dot, and a line showing how far outside it landed."""
    s, wide, width = out["plan"], size == WIDE, WIDTH[size]
    years, (low, high) = s["scorecard"][measure]["years"], span(s)
    end, left, plot = columns(size, 12, 70) if wide else (0, 44, width - 112)
    px = lambda v: left + plot * (v - low) / (high - low)
    ref = f"plan:scorecard.{measure}.years"
    bottom, body = HEAD + ROW[size] * len(years), ""
    key = lambda y: svg_slots(f"{{{{{ref}.{y}|key}}}}", out)
    miss = lambda y: svg_slots(f"{{{{{ref}.{y}.miss_rate|plus_pct1}}}}", out)
    if wide:
        body += table_rows(size, end, left, ("Year", "From the middle", "Bar: January's range. Dot: the result"), [(key(y), miss(y)) for y in years])
    else:
        body += f'<text class="head" x="0" y="{HEAD - 14}">Bar: January\'s range. Dot: the result</text>'
    first = int(-(-low // STEP))
    for i in range(first, int(high // STEP) + 1):
        t = i * STEP
        body += (f'<line class="rule{" zero" if i == 0 else ""}" x1="{n(px(t))}" x2="{n(px(t))}" y1="{HEAD}" y2="{bottom}"/>'
                 f'<text class="tick" x="{n(px(t))}" y="{bottom + 18}" text-anchor="middle">{percent_tick(t, wide)}</text>')
    for i, (year, y) in enumerate(years.items()):
        top, middle = row_top(size, i), row_top(size, i) + BAR / 2
        if not wide:
            body += (f'<text class="name" x="0" y="{n(middle + 5)}">{key(year)}</text>'
                     f'<text class="value" x="{width}" y="{n(middle + 5)}" text-anchor="end">{miss(year)}</text>')
        a, b, dot = px(y["plan_from"] / y["plan_middle"] - 1), px(y["plan_to"] / y["plan_middle"] - 1), px(y["miss_rate"])
        shape = (f'<rect class="plan" x="{n(a)}" y="{top + 5}" width="{n(b - a)}" height="{BAR - 10}" rx="4"/>'
                 f'<line class="link" x1="{n(min(max(dot, a), b))}" x2="{n(dot)}" y1="{n(middle)}" y2="{n(middle)}"/>'
                 f'<circle class="bar result {y["verdict"]}" cx="{n(dot)}" cy="{n(middle)}" r="7"/>')
        x0, x1 = min(a, dot) - 8, max(b, dot) + 8
        body += target(shape, year_label(s, measure, year, out), x0, top, x1 - x0)
    return svg("bars", size, bottom + 26, f"{MEASURES[measure]} per share against January's range, by year", body)


def year_label(s, measure, year, out):
    ref, sales = f"plan:scorecard.{measure}.years.{year}", f"plan:sales_plans.{year}"
    y, grew = s["scorecard"][measure]["years"][year], s["sales_plans"][year]["growth"]
    text = (f"{{{{{ref}.result|dollars2}}}} in {{{{{ref}|key}}}}: {VERDICT[y['verdict']]} {{{{{ref}.plan_from|dollars2}}}} to "
            f"{{{{{ref}.plan_to|dollars2}}}}.")
    if year == s["split"]["year"]:
        text += " That range is divided by {{plan:split.shares|count}} for the stock split."
    return fill_plain(f"{text} Sales {'rose' if grew > 0 else 'fell'} {{{{{sales}.growth|fall1}}}}. The sales plan said: \"{{{{{sales}.words|text}}}}.\"", out)


def bridge(size, who, out):
    """The steps from the prior year's sales to the latest. The scale starts at the prior year's sales, not at zero dollars."""
    s, wide, width = out["plan"], size == WIDE, WIDTH[size]
    year = str(s["meta"]["last_year"])
    x, ref = s["splits"][year][who], f"plan:splits.{year}.{who}"
    amounts = [x["parts"][k]["amount"] or 0 for k in PARTS]
    ends = [sum(amounts[:i]) for i in range(len(amounts) + 1)]
    low, high = min(ends), max(ends)
    end, left, plot = columns(size, max(map(len, PARTS.values())), 90) if wide else (0, 1, width - 2)
    px = lambda v: left + plot * (v - low) / ((high - low) * 1.02)
    row = ROW[size] if wide else 62
    bottom = (HEAD if wide else 0) + row * (len(PARTS) + 1)
    rows = [(name, f"{ref}.parts.{k}", "about_plus", ends[i], ends[i + 1], "step", x["parts"][k]["listed"]) for i, (k, name) in enumerate(PARTS.items())]
    rows.append(("Change in sales", ref, "plus_million", 0, ends[-1], "total", "total"))
    shown = lambda r: "not listed" if r[6] == "not listed" else svg_slots(f"{{{{{r[1]}.{'change' if r[6] == 'total' else 'amount'}|{r[2]}}}}}", out)
    if wide:
        body = table_rows(size, end, left, ("Step", "Amount", svg_slots("From {{plan:meta.prior_year|year}} sales to {{plan:meta.last_year|year}} sales", out)),
                          [(r[0], shown(r)) for r in rows])
    else:
        body = ""
    zero = px(0)
    anchor = "start" if zero < left + 40 else "end" if zero > width - 40 else "middle"
    # On a phone the line is drawn beside each bar only, so it doesn't run through the names above them.
    spans = [(HEAD, bottom)] if wide else [(i * 62 + 28, i * 62 + 28 + BAR) for i in range(len(rows))]
    body += "".join(f'<line class="rule zero" x1="{n(zero)}" x2="{n(zero)}" y1="{a}" y2="{b}"/>' for a, b in spans)
    body += (f'<text class="tick" x="{n(zero)}" y="{bottom + 18}" text-anchor="{anchor}">{s["meta"]["prior_year"]} sales</text>')
    for i, r in enumerate(rows):
        name, _, _, a, b, css, listed = r
        y = row_top(size, i) if wide else i * 62 + 28
        body += "" if wide else heading(name, shown(r), y - 10, width)
        if listed != "not listed":
            left_edge, long = px(min(a, b)), max(px(max(a, b)) - px(min(a, b)), 2)
            body += target(bar(css, left_edge, y, long, b < a, b >= a), step_label(r, out), left_edge, y, long)
    return svg("bars", size, bottom + 26, "Steps from the prior year's sales to the latest year's", body)


def step_label(r, out):
    name, ref, _, _, _, _, listed = r
    if listed == "total":
        text = f"{{{{{ref}.change|plus_million}}}}: {name.lower()}, from {{{{{ref}.prior_sales|million0}}}} to {{{{{ref}.sales|million0}}}}, as reported"
    elif listed == "listed":
        text = (f"{{{{{ref}.amount|about_plus}}}}: {name.lower()}. PPG gives this as {{{{{ref}.rate|plus_pct0}}}}, which could mean anywhere from "
                f"{{{{{ref}.amount_from|about_plus}}}} to {{{{{ref}.amount_to|about_plus}}}} before rounding")
    else:
        text = f"{{{{{ref}.amount|about_plus}}}}: {name.lower()}. This is what the rounded percentages leave unexplained"
    return fill_plain(text, out)
