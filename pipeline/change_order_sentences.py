"""Sentences for the change-order page. Every figure is a slot, and every comparison word is chosen here
from the values, using the thresholds below. No comparison is typed into the page."""

DEPENDS = 0.05              # the answer "depends on the budget" if the choice moves it five points or more
SAME_RATE = 0.01            # results within one point count as about the same
MOST = 0.5
LIMIT = "{{changes:meta.limit|pct0}}"
UNDER = "{{changes:meta.under_limit|pct0}}"


def rate(year, budget, field="ok_rate"):
    return f"{{{{changes:years.{year}.budgets.{budget}.{field}|pct1}}}}"


def count(year, budget, field):
    return f"{{{{changes:years.{year}.budgets.{budget}.{field}|count}}}}"


def span(year):
    """The fiscal years a figure covers, as slots."""
    return ("fiscal {{changes:meta.first_year|year}} to {{changes:meta.last_year|year}}" if year == "all"
            else f"fiscal {{{{changes:years.{year}|key}}}}")


def gap(y, a="award", b="all_changes"):
    return y["budgets"][b]["ok_rate"] - y["budgets"][a]["ok_rate"]


def finding(s):
    move = gap(s["years"]["all"])
    opening = "It depends on the budget" if abs(move) >= DEPENDS else "The choice of budget makes little difference"
    joined = ", but" if abs(move) >= DEPENDS else ", and"
    return (f"{opening}: {rate('all', 'award')} of {{{{changes:years.all.contracts|count}}}} Texas highway contracts "
            f"finished no more than {LIMIT} over the original award{joined} {rate('all', 'all_changes')} did once all "
            "change orders were added to it.")


def third_party_sentence(s):
    move = gap(s["years"]["all"], b="third_party")
    verb = ("barely moves the result, to" if abs(move) < SAME_RATE else "raises the result to" if move > 0
            else "lowers the result to")
    return f"Adding only third-party change orders {verb} {rate('all', 'third_party')}."


def moves_sentence(s):
    text = ("{{changes:moves.to_ok|count}} contracts are over against the award but not once all change orders count")
    if s["moves"]["to_over"]:
        text += (". Another {{changes:moves.to_over|count}} go the other way, because their net change orders "
                 "lowered the budget")
    return text + "."


def every_year_sentence(s):
    years = {k: v for k, v in s["years"].items() if k != "all"}
    if all(gap(v) >= DEPENDS for v in years.values()):
        return "The gap shows up in every year."
    if any(gap(v) >= DEPENDS for v in years.values()):
        return "The gap shows up in some years but not all."
    return "No single year shows a clear gap."


def latest_sentence(s):
    """The latest year's result and its change from the year before, for a stat card."""
    last, before = str(s["meta"]["last_year"]), str(s["meta"]["last_year"] - 1)
    now, then = (s["years"][y]["budgets"]["award"]["ok_rate"] for y in (last, before))
    word = "about the same as" if abs(now - then) < SAME_RATE else "up from" if now > then else "down from"
    return f"{rate(last, 'award')} in {span(last)}, {word} {rate(before, 'award')} the year before"


def budgets_sentence(year):
    who = f"contracts finished in {span(year)}"
    return (f"The {{{{changes:years.{year}.contracts|count}}}} {who}, scored against each budget. The bold figure is "
            f"the share that finished no more than {LIMIT} over. That includes the ones that came in more than "
            f"{UNDER} under: {count(year, 'award', 'under')} against the award, and "
            f"{count(year, 'all_changes', 'under')} once all change orders count.")


def bridge_sentence(s, year):
    y, ref = s["years"][year], f"changes:years.{year}"
    more = "more" if y["growth"] > 0 else "less"
    size = "pct1" if y["growth"] > 0 else "fall1"
    text = (f"For the contracts finished in {span(year)}, Texas awarded {{{{{ref}.award|billion2}}}} and paid "
            f"{{{{{ref}.paid|billion2}}}}, {{{{{ref}.growth_rate|{size}}}}} {more}.")
    amounts = [step["amount"] for step in y["steps"].values()]
    if min(amounts) >= 0 and y["growth"] > 0:       # a share only makes sense if no step pulls the other way
        word = "Most" if y["change_order_share"] > MOST else "Less than half"
        text += (f" {word} of the increase, {{{{{ref}.change_order_share|pct0}}}}, was net change orders, "
                 "third-party ones included.")
    return text


def repeats_sentence():
    return ("Adding up every row gives {{changes:repeats.awards_repeated|billion1}} in awards. Counting each contract "
            "once gives {{changes:repeats.awards_once|billion1}}.")


def low_bid_sentence(s):
    main, others = s["low_bid"]["main"], s["low_bid"]["without"]
    opening = {"inconclusive": "The result is inconclusive"}.get(main["reading"], "The test found a link")
    text = (f"{opening}: across {{{{changes:low_bid.main.contracts|count}}}} contracts, the rank correlation is "
            "{{changes:low_bid.main.correlation|num2}}, with a {{changes:low_bid.confidence|pct0}} range from "
            "{{changes:low_bid.main.range_from|num2}} to {{changes:low_bid.main.range_to|num2}} "
            "(p = {{changes:low_bid.main.p|num2}}).")
    same = all(r["reading"] == main["reading"] for r in others)
    return text + (" Leaving out either contract with a known data problem gives the same reading." if same else
                   " Leaving out a contract with a known data problem changes the reading.")


def sample_sentence(s):
    ours, everyone = s["low_bid"]["growth_rate"], s["years"]["all"]["growth_rate"]
    word = ("about as much as" if abs(ours - everyone) < SAME_RATE else "less than" if ours < everyone else "more than")
    return (f"Together they grew {word} the full set: {{{{changes:low_bid.growth_rate|pct1}}}} against "
            "{{changes:years.all.growth_rate|pct1}}.")


def dashboard_sentence(s):
    d = s["dashboard"]
    if d["matching"] == len(d["years"]):
        return "Every year matches, on the number of contracts and on both versions of the result."
    return "Not every year matches: {{changes:dashboard.matching|count}} do."


def award_sentence(s):
    m = s["award_match"]
    text = ("Contracts that appear in both sources should have an award equal to the winning bid. "
            "{{changes:award_match.matching|count}} of {{changes:award_match.contracts|count}} match to the cent")
    return text + ("." if m["matching"] == m["contracts"] else
                   ", and the largest gap is {{changes:award_match.largest_gap|dollars2}}. That check counts as "
                   "failed, and it's listed that way below.")


def failures_sentence(s):
    say = lambda source, data: (f"Of the {{{{changes:{source}.total|count}}}} automatic checks on the {data}, "
                                f"{{{{changes:{source}.failed|count}}}} "
                                f"{'fails' if s[source]['failed'] == 1 else 'fail'}.")
    return say("completed", "completed contracts") + " " + say("bids", "bid data")
