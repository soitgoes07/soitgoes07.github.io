"""Sentences for the plan-vs-actual page. Every figure is a slot, and every comparison word is chosen here from the
values, using the thresholds below. No comparison is typed into the page."""

FLAT = 0.005                # a sales change under half a percent counts as barely changed
SHW, PPG = "Sherwin-Williams", "PPG"
PARTS = {"price": "Selling prices", "units": "Sales volume", "currency": "Currency", "deals": "Businesses bought and sold",
         "leftover": "Rounding and other"}
SEGMENTS = {"company": "All of PPG", "architectural": "Global Architectural Coatings", "performance": "Performance Coatings",
            "industrial": "Industrial Coatings"}
MEASURES = {"adjusted": "Adjusted profit", "reported": "Reported profit"}


def score(measure, field, fmt):
    return f"{{{{plan:scorecard.{measure}.{field}|{fmt}}}}}"


def finding(s):
    return (f"{SHW} landed inside its own January profit range in {score('adjusted', 'inside', 'count')} of the last "
            f"{score('adjusted', 'count', 'count')} years, and a typical year finished {score('adjusted', 'typical_miss', 'pct1')} "
            "away from the middle of the range.")


def score_sentence(s, measure):
    """How the years landed, and the year that landed farthest from its plan."""
    m = s["scorecard"][measure]
    far = max(m["years"], key=lambda y: abs(m["years"][y]["miss_rate"]))
    side = "above" if m["years"][far]["miss_rate"] > 0 else "below"
    return (f"On {MEASURES[measure].lower()}, {score(measure, 'inside', 'count')} of {score(measure, 'count', 'count')} years landed inside the "
            f"range, {score(measure, 'above', 'count')} finished above it and {score(measure, 'below', 'count')} below. A typical year was "
            f"{score(measure, 'typical_miss', 'pct1')} from the middle, and the farthest was {{{{plan:scorecard.{measure}.years.{far}|key}}}}, "
            f"which finished {{{{plan:scorecard.{measure}.years.{far}.miss_rate|fall1}}}} {side} it.")


def width_sentence(s):
    """The insight behind the decision: the ranges against the misses."""
    m = s["scorecard"]["adjusted"]
    ranges = (f"The ranges reached between {score('adjusted', 'narrowest', 'pct1')} and {score('adjusted', 'widest', 'pct1')} either side of "
              "the middle")
    miss = f"a typical miss was {score('adjusted', 'typical_miss', 'pct1')}"
    if m["typical_miss"] > m["widest"]:
        return f"{ranges}, while {miss}. In other words, a typical year missed by more than even the widest range allowed for."
    return f"{ranges}, and {miss}, which the widest range would have covered."


def words_sentence(s):
    """When the sales plan went from figures to words."""
    plans = s["sales_plans"]
    years = list(plans)
    first = next((y for y in years if not plans[y]["in_numbers"]), None)
    if first is None or any(plans[y]["in_numbers"] for y in years if y >= first) or first == years[0]:
        return "Some January releases gave the sales plan as figures and others only in words."
    start, end = years[0], years[years.index(first) - 1]
    key = lambda y: f"{{{{plan:sales_plans.{y}|key}}}}"
    early = f"In {key(start)} and {key(end)}" if years.index(end) == 1 else f"From {key(start)} to {key(end)}" if start != end else f"In {key(start)}"
    return (f"{early}, the company also gave its sales plan as figures. From {key(first)} on it used only words, such as \"low-single digit,\" "
            "and I don't know why it changed. I quote those words beside the result and leave them unscored, because turning them into "
            "figures would be my guess and not the company's plan.")


def ppg_sentence(s):
    p = s["ppg_plan"]
    where = {"below": "below", "above": "above", "inside": "inside"}[p["verdict"]]
    lead = "PPG missed its own January plan too" if p["verdict"] == "below" else "PPG set a January plan too"
    return (f"{lead}: its adjusted profit for {{{{plan:ppg_plan.year|text}}}} came in at {{{{plan:ppg_plan.result|dollars2}}}} a share, {where} "
            f"the range of {{{{plan:ppg_plan.plan_from|dollars2}}}} to {{{{plan:ppg_plan.plan_to|dollars2}}}}.")


def bridge_sentence(s, who):
    """The change in sales, and the largest listed step."""
    year = str(s["meta"]["last_year"])
    x, ref = s["splits"][year][who], f"plan:splits.{year}.{who}"
    rate = x["change_rate"]
    name = "PPG's sales" if who == "company" else f"Sales in {SEGMENTS[who]}"
    verb = ("barely changed" if abs(rate) < FLAT else "rose" if rate > 0 else "fell")
    size = f"{verb}, {'up' if rate > 0 else 'down'} {{{{{ref}.change_rate|fall1}}}}" if abs(rate) < FLAT else f"{verb} {{{{{ref}.change_rate|fall1}}}}"
    text = (f"{name} {size} in {{{{plan:meta.last_year|year}}}}, from {{{{{ref}.prior_sales|million0}}}} to {{{{{ref}.sales|million0}}}}.")
    listed = {k: p["amount"] for k, p in x["parts"].items() if p["listed"] == "listed"}
    top = max(listed, key=lambda k: abs(listed[k]))
    text += (f" The largest step was {PARTS[top].lower()}, which {'added' if listed[top] > 0 else 'took away'} roughly "
             f"{{{{{ref}.parts.{top}.amount|about_size}}}}.")
    missing = [PARTS[k].lower() for k, p in x["parts"].items() if p["listed"] == "not listed"]
    if missing:
        text += f" PPG listed no figure for {' or '.join(missing)} here."
    return text


def forecast_sentence(s):
    c = s["forecast"]["company"]["cases"]
    ref = "plan:forecast.company.cases"
    word = "more" if c["base"]["full_year_growth"] > 0 else "less"
    return (f"My base case puts PPG's {{{{plan:next_plan.year|text}}}} sales at {{{{{ref}.base.full_year|billion2}}}}, "
            f"{{{{{ref}.base.full_year_growth|fall1}}}} {word} than the year before. The upside case is {{{{{ref}.upside.full_year|billion2}}}} "
            f"and the downside is {{{{{ref}.downside.full_year|billion2}}}}.")


def past_sentence(s):
    f = s["forecast"]
    text = ("I ran the same rule on the last {{plan:forecast.past_quarters|count}} quarters. It missed PPG's total by as much as "
            "{{plan:forecast.past_largest_miss|million0}} and as little as {{plan:forecast.past_smallest_miss|million0}}. ")
    gap = "The upside case is {{plan:forecast.case_gap|million0}} above the base case"
    if f["past_largest_miss"] > f["case_gap"]:
        return text + gap + ", so a miss as large as the worst of those would land outside all of my cases."
    return text + gap + ", so a miss as large as the worst of those would still land inside my cases."


def point_sentence(s):
    return ("Across PPG, a point of price or volume is worth about {{plan:forecast.company.point_full_year|million0}} in sales over a full year, or "
            "{{plan:forecast.company.point_fourth_quarter|million0}} in the fourth quarter alone. They aren't worth the same in profit, though, because "
            "making more paint costs money and charging more for it doesn't.")


def checks_sentence(s):
    m = s["meta"]
    if m["checks_passed"] == m["checks_run"]:
        return "All {{plan:meta.checks_run|count}} automatic checks on the filings pass."
    return "{{plan:meta.checks_passed|count}} of {{plan:meta.checks_run|count}} automatic checks on the filings pass. The failures are listed below."
