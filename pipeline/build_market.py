"""Builds site/market-data.html from the JSON files pipeline/market_data.py wrote.

Run from the repository root:  python -m pipeline.build_market
"""
import json
from html import escape
from pathlib import Path

from pipeline import charts, market_sentences as words
from pipeline.slots import DATA, add_contacts, fill, fill_plain, load

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "site" / "market-data.html"
TEMPLATE = HERE / "templates" / "market-data.html"
SPY = "SPY"

# Sector name in the data: (CSS name, marker shape). Colors are in style.css.
SECTORS = {
    "Communication Services": ("communication", "triangle"),
    "Consumer Discretionary": ("discretionary", "square"),
    "Consumer Staples": ("staples", "circle"),
    "Energy": ("energy", "diamond"),
    "Financials": ("financials", "triangle"),
    "Health Care": ("health", "circle"),
    "Industrials": ("industrials", "square"),
    "Information Technology": ("technology", "circle"),
    "Materials": ("materials", "square"),
    "Real Estate": ("real-estate", "diamond"),
    "Utilities": ("utilities", "diamond"),
    "Benchmark": ("benchmark", "cross"),
}


def weekly(ticker):
    return json.loads((DATA / "weekly" / f"{ticker}.json").read_text())


def both_sizes(draw):
    return draw(charts.PHONE) + draw(charts.WIDE)


def risk_chart(out):
    stocks = out["summary"]["stocks"]
    points = []
    for s in stocks:
        css, mark = SECTORS[s["sector"]]
        ref = f"summary:stocks.{s['ticker']}"
        points.append({"ticker": s["ticker"], "x": s["volatility"], "y": s["annual_return"],
                       "css": f"sector-{css}", "shape": mark, "label": fill_plain(
                           f"{s['company']}: {{{{{ref}.annual_return|pct1}}}} a year, "
                           f"{{{{{ref}.volatility|pct1}}}} volatility", out)})
    spy = next(s for s in stocks if s["ticker"] == SPY)
    # SPY, the extremes and the losers get their labels first; the rest where there's room.
    by = lambda field: sorted(stocks, key=lambda s: s[field])
    first = {SPY, by("volatility")[0]["ticker"]} | {s["ticker"] for s in by("volatility")[-3:]} \
        | {s["ticker"] for s in by("annual_return")[-3:]} \
        | {s["ticker"] for s in stocks if s["annual_return"] < 0}
    reference = (spy["annual_return"], svg_slots("SPY {{summary:stocks.SPY.annual_return|pct1}}", out))
    title = fill_plain(words.scatter_summary(out["summary"]), out)
    return both_sizes(lambda size: charts.scatter(
        size, points, title, "Volatility per year (risk)", "Return per year", reference, first))


def svg_slots(text, out):
    """SVG text can't hold a <span>, so its slots are <tspan>."""
    return fill(text, out).replace("<span", "<tspan").replace("</span>", "</tspan>")


def growth_chart(ticker, out):
    a, b = weekly(ticker), weekly(SPY)
    return both_sizes(lambda size: charts.lines(
        "log", size, a["dates"], [("line-spy", b["growth"]), ("line-stock", a["growth"])],
        "Growth of $1, weekly, against SPY", group="panel"))


def fall_chart(ticker, out):
    a, b = weekly(ticker), weekly(SPY)
    ref = f"summary:stocks.{ticker}"
    label = svg_slots(f"Daily low {{{{{ref}.max_drawdown|pct1}}}}, "
                      f"{{{{{ref}.max_drawdown_date|date}}}}", out)
    return both_sizes(lambda size: charts.lines(
        "fall", size, a["dates"], [("line-spy", b["drawdown"]), ("line-stock", a["drawdown"])],
        "Fall from the last peak, weekly, against SPY", a["max_drawdown_daily"], label, "panel"))


def rate_charts():
    r = json.loads((DATA / "rates.json").read_text())
    draw = lambda series, title: both_sizes(
        lambda size: charts.lines("level", size, r["dates"], series, title, group="rates"))
    return (draw([("line-fed-funds", r["fed_funds"]), ("line-ten-year", r["ten_year"])],
                 "Ten-year Treasury yield and fed funds rate, weekly"),
            draw([("line-vix", r["vix"])], "VIX, weekly"))


def legend():
    items = []
    for name, (css, mark) in SECTORS.items():
        icon = f'<svg viewBox="0 0 20 20" aria-hidden="true">{charts.shape(mark, 10, 10, 6.5)}</svg>'
        label = "SPY (benchmark)" if css == "benchmark" else name
        inside = f'<span class="dot sector-{css}">{icon}</span>{label}'
        items.append(f'<li><span class="key">{inside}</span></li>' if css == "benchmark" else
                     f'<li><button class="key" type="button" data-sector="sector-{css}" '
                     f'aria-pressed="false">{inside}</button></li>')
    return '<ul class="legend" role="list">' + "".join(items) + "</ul>"


def row(cells, tag="td", figures=()):
    return "<tr>" + "".join(
        f'<{tag}{" class=\"figure\"" if i in figures else ""}{" scope=\"col\"" if tag == "th" else ""}>'
        f"{c}</{tag}>" for i, c in enumerate(cells)) + "</tr>"


def table(caption, head, rows, figures):
    return ('<div class="scroll" tabindex="0" role="region" aria-label="Table">'
            f"<table><caption>{caption}</caption><thead>{row(head, 'th', figures)}</thead><tbody>"
            + "".join(row(r, "td", figures) for r in rows) + "</tbody></table></div>")


def stock_table(out):
    fields = [("annual_return", "pct1"), ("volatility", "pct1"), ("sharpe", "num2"),
              ("max_drawdown", "pct1")]
    stocks = sorted(out["summary"]["stocks"], key=lambda s: s["volatility"])
    return table("All stocks and SPY, from calmest to most volatile",
                 ["Stock", "Sector", "Return per year", "Volatility", "Sharpe", "Deepest fall"],
                 [[escape(s["company"], quote=False) if s["ticker"] != SPY else "SPY (benchmark)",
                   s["sector"]] + [f"{{{{summary:stocks.{s['ticker']}.{f}|{fmt}}}}}"
                                   for f, fmt in fields] for s in stocks], {2, 3, 4, 5})


def year_table(ticker, out):
    years = next(s for s in out["summary"]["stocks"] if s["ticker"] == ticker)["by_year"]
    rows = [[f"{{{{summary:stocks.{ticker}.by_year.{y}|key}}}}",
             f"{{{{summary:stocks.{ticker}.by_year.{y}|pct1}}}}",
             f"{{{{summary:stocks.SPY.by_year.{y}|pct1}}}}"] for y in years]
    return table("Return by calendar year", ["Year", '<span data-panel="company">'
                 f"{{{{summary:stocks.{ticker}.company|text}}}}</span>", "SPY"], rows, {1, 2})


def top_list(out, name, fmt):
    items = "".join(
        f"<li>{{{{summary:stocks.{r['ticker']}.company|text}}}}, "
        f"{{{{summary:top.{name}.{i}.value|{fmt}}}}}</li>"
        for i, r in enumerate(out["summary"]["top"][name]))
    return f"<ol>{items}</ol>"


def gallery(out):
    parts = []
    for i, q in enumerate(out["queries"]):
        figures = {c for c in range(len(q["columns"]))
                   if all(isinstance(r[c], (int, float)) for r in q["rows"])} - {0}
        rows = [[f"{{{{queries:{i}.rows.{r}.{c}|raw}}}}" for c in range(len(q["columns"]))]
                for r in range(len(q["rows"]))]
        parts.append(f"<h3>{q['question']}</h3>"
                     + table("Result", [escape(c, quote=False) for c in q["columns"]], rows, figures)
                     + f"<details{' open' if i == 0 else ''}><summary>The SQL</summary>"
                     f'<pre class="sql" tabindex="0"><code>{escape(q["sql"], quote=False)}</code></pre>'
                     "</details>")
    return "".join(parts)


def tie_table(out):
    rows = [[f"{{{{summary:tie_out.rows.{i}.year|year}}}}",
             f"{{{{summary:tie_out.rows.{i}.ours|pct2}}}}",
             f"{{{{summary:tie_out.rows.{i}.published|pct2}}}}",
             f"{{{{summary:tie_out.rows.{i}.gap|points3}}}}"]
            for i in range(len(out["summary"]["tie_out"]["rows"]))]
    return table("SPY's return: this page and the fund's prospectus",
                 ["Year", "This page", "Prospectus", "Gap, points"], rows, {1, 2, 3})


def check_list(out):
    return "<ul>" + "".join(f"<li>{'Passed' if c['passed'] else 'FAILED'}: "
                            f"{{{{quality:checks.{i}.name|text}}}}</li>"
                            for i, c in enumerate(out["quality"]["checks"])) + "</ul>"


def picker(out, chosen):
    stocks = sorted(out["summary"]["stocks"], key=lambda s: s["company"])
    return "".join(f'<option value="{s["ticker"]}"{" selected" if s["ticker"] == chosen else ""}>'
                   f"{escape(s['company'], quote=False) if s['ticker'] != SPY else 'SPY (benchmark)'}"
                   "</option>" for s in stocks)


def build(out=None):
    out = out or load()
    s = out["summary"]
    chosen = s["top"]["sharpe"][0]["ticker"]          # the panel opens on the best Sharpe ratio
    sector = next(x["sector"] for x in s["stocks"] if x["ticker"] == chosen)
    rates, vix = rate_charts()
    blocks = {
        "finding": words.finding(s), "link": words.link_sentence(s),
        "sharpe": words.sharpe_sentence(s), "benchmark": words.benchmark_sentence(s),
        "scatter_summary": words.scatter_summary(s), "vix_sentence": words.vix_sentence(s),
        "yield_sentence": words.yield_sentence(s), "rates_summary": words.rates_summary(s),
        "tie_out": words.tie_out_sentence(s),
        "legend": legend(), "risk_chart": risk_chart(out), "stock_table": stock_table(out),
        "picker": picker(out, chosen), "chosen": chosen, "chosen_css": "sector-" + SECTORS[sector][0],
        "growth_chart": growth_chart(chosen, out), "fall_chart": fall_chart(chosen, out),
        "year_table": year_table(chosen, out), "top_sharpe": top_list(out, "sharpe", "num2"),
        "top_drawdown": top_list(out, "drawdown", "fall1"),
        "top_calm": top_list(out, "calm_winners", "pct1"),
        "rates_chart": rates, "vix_chart": vix, "gallery": gallery(out),
        "tie_table": tie_table(out), "checks": check_list(out),
    }
    blocks |= {"prospectus_url": s["tie_out"]["url"],
               "spin_off_url": s["tie_out"]["spin_off"]["url"]}
    page = TEMPLATE.read_text()
    for name, html in blocks.items():
        page = page.replace("{{" + name + "}}", html)
    return fill(add_contacts(page), out)


if __name__ == "__main__":
    PAGE.write_text(build())
    print("Wrote site/market-data.html")
