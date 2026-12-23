"""Sentences for the market-data page. Every figure is a slot, and every comparison word is chosen
here from the values, using the thresholds below. No comparison is typed into the page."""

SAME_RETURN = 0.01          # returns within one point a year count as about the same
SAME_SHARPE = 0.05
FLAT_GROWTH = 0.02          # ending within two cents of $1 counts as flat
CLEAR = 2                   # a weekly gap is called only beyond this many standard errors
CORRELATION = [(0.2, "almost no"), (0.4, "a weak"), (0.6, "a moderate"), (1.01, "a strong")]


def direction(gap, same):
    return "about the same" if abs(gap) < same else "higher" if gap > 0 else "lower"


def link(r):
    word = next(w for limit, w in CORRELATION if abs(r) < limit)
    return f"{word} link" if word == "almost no" else \
        f"{word} {'positive' if r > 0 else 'negative'} link"


def names(tickers, stocks):
    found = [next(s["company"] for s in stocks if s["ticker"] == t) for t in tickers]
    return found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]


def finding(s):
    """The answer. It says yes only if the median and the mean agree."""
    risky, calm = s["findings"]["riskier"], s["findings"]["calmer"]
    words = {direction(risky[k] - calm[k], SAME_RETURN) for k in ("median_return", "mean_return")}
    word = words.pop() if len(words) == 1 else "mixed"
    figures = ("the riskier half of these {{summary:meta.stocks|count}} stocks returned a median "
               "{{summary:findings.riskier.median_return|pct1}} a year against "
               "{{summary:findings.calmer.median_return|pct1}} for the calmer half")
    lost = risky["loser_count"]
    if word == "higher":
        opening = "On average, yes, but not reliably" if lost else "On average, yes"
    else:
        opening = {"lower": "No", "about the same": "Not noticeably", "mixed": "It's unclear"}[word]
    ending = (", yet {{summary:findings.riskier.loser_count|count}} of the riskier "
              "{{summary:findings.riskier.count|count}} lost money") if lost else ""
    return f"{opening}: {figures}{ending}."


def link_sentence(s):
    f = s["findings"]
    without, full = f["correlation_without_top_two"], f["correlation"]
    change = {"higher": "rises", "lower": "falls", "about the same": "barely moves"}[
        direction(without - full, 0.05)]
    return (f"Ranked by risk and by return, the stocks show {link(f['rank_correlation'])}, with a "
            "rank correlation of {{summary:findings.rank_correlation|num2}}. "
            f"A few stocks carry much of it: without {names(f['top_two'], s['stocks'])}, the "
            f"best performers, the ordinary correlation {change} from "
            "{{summary:findings.correlation|num2}} to "
            "{{summary:findings.correlation_without_top_two|num2}}." if change == "falls" else
            f"Ranked by risk and by return, the stocks show {link(f['rank_correlation'])}, with a "
            "rank correlation of {{summary:findings.rank_correlation|num2}}.")


def sharpe_sentence(s):
    f = s["findings"]
    word = direction(f["riskier"]["median_sharpe"] - f["calmer"]["median_sharpe"], SAME_SHARPE)
    return ("Return for the risk taken, measured by the Sharpe ratio, was "
            f"{word} for the riskier half: a median {{{{summary:findings.riskier.median_sharpe|num2}}}} "
            "against {{summary:findings.calmer.median_sharpe|num2}}.")


def benchmark_sentence(s):
    return ("{{summary:findings.beat_benchmark|count}} of the {{summary:meta.stocks|count}} stocks "
            "beat SPY's {{summary:stocks.SPY.annual_return|pct1}} a year. Only counting return for "
            "the risk taken, {{summary:findings.beat_benchmark_sharpe|count}} did.")


def scatter_summary(s):
    stocks = sorted((x for x in s["stocks"] if x["ticker"] != "SPY"), key=lambda x: x["volatility"])
    low, high = stocks[0], stocks[-1]
    return (f"Chart summary: {link(s['findings']['rank_correlation'])} between volatility and "
            f"return, from {low['company']}, the calmest at "
            f"{{{{summary:stocks.{low['ticker']}.volatility|pct1}}}} volatility, to "
            f"{high['company']}, the most volatile at "
            f"{{{{summary:stocks.{high['ticker']}.volatility|pct1}}}}.")


def stock_sentence(stock):
    """One stock's panel summary."""
    t = stock["ticker"]
    change = stock["growth_of_1"] - 1
    verb = "ended near where it started, at" if abs(change) < FLAT_GROWTH else \
        "grew to" if change > 0 else "shrank to"
    against = "" if t == "SPY" else ", against {{summary:stocks.SPY.growth_of_1|dollars2}} in SPY"
    return (f"$1 in {stock['company']} {verb} {{{{summary:stocks.{t}.growth_of_1|dollars2}}}}{against}. "
            f"Its deepest fall was {{{{summary:stocks.{t}.max_drawdown|fall1}}}}, reached on "
            f"{{{{summary:stocks.{t}.max_drawdown_date|date}}}}.")


def clear(week):
    return abs(week["gap"]) > CLEAR * week["standard_error"]


def vix_sentence(s):
    same, following = s["rates"]["vix"]["same"], s["rates"]["vix"]["next"]
    pair = lambda w: ("{{summary:rates.vix.%s.top_third|pct2}} against {{summary:rates.vix.%s.bottom_third|pct2}}"
                      % (w, w))
    first = (f"SPY did {'better' if same['gap'] > 0 else 'worse'} in weeks when VIX ended high than "
             "in weeks when it ended low" if clear(same) else
             "SPY did about as well in weeks when VIX ended high as in weeks when it ended low")
    second = (f"The week after, it did {'better' if following['gap'] > 0 else 'worse'}"
              if clear(following) else "The week after, the difference was too small to call")
    return (f"{first}: an average {pair('same')}. {second}: {pair('next')}.")


def yield_sentence(s):
    same = s["rates"]["ten_year"]["same"]
    pair = ("{{summary:rates.ten_year.same.top_third|pct2}} against "
            "{{summary:rates.ten_year.same.bottom_third|pct2}}")
    if clear(same):
        return (f"SPY's average week was {'better' if same['gap'] > 0 else 'worse'} when the "
                f"ten-year yield was high than when it was low: {pair}.")
    return ("For the ten-year yield there was no clear difference between high and low weeks: "
            f"{pair}.")


def rates_summary(s):
    r = s["rates"]
    return ("Chart summary: the ten-year yield ranged from {{summary:rates.ten_year_low|rate2}} to "
            "{{summary:rates.ten_year_high|rate2}} and the fed funds rate from "
            "{{summary:rates.fed_funds_low|rate2}} to {{summary:rates.fed_funds_high|rate2}}, while "
            "VIX's highest week ended at {{summary:rates.vix_peak|rate1}} on "
            "{{summary:rates.vix_peak_date|date}}.")


def tie_out_sentence(s):
    t = s["tie_out"]
    ok = t["gap"] <= t["tolerance"]
    text = ("SPY's {{summary:tie_out.year|year}} return comes to {{summary:tie_out.ours|pct2}} here "
            "and {{summary:tie_out.published|pct2}} in the fund's own prospectus, "
            f"{'inside' if ok else 'outside'} the "
            "{{summary:tie_out.tolerance|points2}}-point tolerance set in advance.")
    if t["years_over"]:
        text += (" Of the {{summary:tie_out.years_compared|count}} years compared, "
                 "{{summary:tie_out.years_over|count}} differ by more than that, by up to "
                 "{{summary:tie_out.largest_gap|points2}} points.")
    return text
