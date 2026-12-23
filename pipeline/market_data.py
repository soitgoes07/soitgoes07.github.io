"""Compute the market-data case study: summary statistics, weekly derived series and data checks.

Run from the repository root:  python -m pipeline.market_data

Reads the owner's private markets.db (read-only) and writes small JSON files to
site/chart-data/market/. Only derived figures are written: never a price, a volume or a daily
series. The page itself is built from those files by pipeline/build_market.py.
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

import pandas as pd

from pipeline.market_sentences import finding, stock_sentence
from pipeline.slots import fill_plain

HERE = Path(__file__).resolve().parent
DB = Path(os.environ.get("MARKETS_DB", "~/JobSearch/coding/markets/data/markets.db")).expanduser()
OUT = HERE.parent / "site" / "chart-data" / "market"
SQL = HERE / "sql" / "market"

START, END = "2019-01-01", "2025-12-31"
RETRIEVED = "2026-12-08"        # when the owner downloaded the prices and the FRED series
BENCHMARK = "SPY"
DAYS_PER_YEAR = 252
MACRO = {"DGS10": "ten_year", "DFF": "fed_funds", "VIXCLS": "vix"}     # never SP500

# Tie-out: SPY's calendar-year total return in its own prospectus. The tolerance was set before
# the filing was read. The fund reports on net asset value, this page on market price.
TIE_OUT = json.loads((HERE / "market_tieout.json").read_text())


class CheckFailed(Exception):
    pass


def connect(path=DB):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def query(con, sql, **params):
    return pd.read_sql(sql, con, params=params)


# --- loading -------------------------------------------------------------------------------

def load_adjusted(con):
    """Adjusted closes, one column per ticker, inside the study window."""
    rows = query(con, "SELECT ticker, date, adj_close FROM prices WHERE date BETWEEN :a AND :b",
                 a=START, b=END)
    return rows.pivot(index="date", columns="ticker", values="adj_close").rename(
        index=pd.Timestamp).sort_index()


def load_macro(con, days):
    """Yields and VIX on trading days. A missing day takes the last published value."""
    marks = ",".join(f"'{s}'" for s in MACRO)
    rows = query(con, f"SELECT series_id, date, value FROM macro WHERE series_id IN ({marks}) "
                      "AND date <= :b", b=END)
    wide = rows.pivot(index="date", columns="series_id", values="value").rename(
        index=pd.Timestamp).sort_index()
    missing = wide.reindex(days).isna().sum()
    filled = wide.ffill().reindex(days)
    return filled.rename(columns=MACRO), missing.rename(MACRO)


# --- statistics (all from daily data) --------------------------------------------------------

def annual_return(prices):
    days = len(prices) - 1
    return (prices.iloc[-1] / prices.iloc[0]) ** (DAYS_PER_YEAR / days) - 1


def volatility(prices):
    return prices.pct_change().iloc[1:].std() * DAYS_PER_YEAR ** 0.5


def drawdown(prices):
    return prices / prices.cummax() - 1


def sharpe(prices, fed_funds):
    """Average daily return above the previous day's fed funds rate, over its spread, per year."""
    daily_rate = fed_funds.shift().iloc[1:] / 100 / DAYS_PER_YEAR
    excess = prices.pct_change().iloc[1:].sub(daily_rate, axis=0)
    return excess.mean() / excess.std() * DAYS_PER_YEAR ** 0.5


def yearly_returns(prices):
    """Calendar-year returns. The first year starts from the first close in the data."""
    ends = prices.groupby(prices.index.year).last()
    starts = ends.shift()
    starts.iloc[0] = prices.iloc[0]
    return ends / starts - 1


def week_ends(days):
    """The last trading day of each Monday-to-Friday week."""
    days = pd.DatetimeIndex(days)
    return pd.DatetimeIndex(days.to_series().groupby(days.to_period("W-FRI")).last())


def place_in_weeks(day, ends):
    """Where a day falls on the weekly axis, from 0 (first week's end) to 1 (last)."""
    i = ends.searchsorted(day)
    return max(0, i - (ends[i] - day).days / 7) / (len(ends) - 1)


def rank_correlation(x, y):
    return x.rank().corr(y.rank())


# --- findings --------------------------------------------------------------------------------

def findings(stats):
    """Compare the riskier and calmer halves of the stocks, benchmark excluded."""
    s = stats.drop(BENCHMARK).sort_values("volatility")
    half = len(s) // 2
    calmer, riskier = s.iloc[:half], s.iloc[-half:]
    top = s.sort_values("annual_return", ascending=False).index[:2]
    rest = s.drop(top)
    spy = stats.loc[BENCHMARK]
    side = lambda d: {"count": len(d), "median_return": d.annual_return.median(),
                      "mean_return": d.annual_return.mean(),
                      "median_sharpe": d.sharpe.median(),
                      "losers": sorted(d.index[d.annual_return < 0]),
                      "loser_count": int((d.annual_return < 0).sum())}
    return {
        "calmer": side(calmer), "riskier": side(riskier),
        "rank_correlation": rank_correlation(s.volatility, s.annual_return),
        "correlation": s.volatility.corr(s.annual_return),
        "top_two": list(top),
        "top_two_count": len(top),
        "correlation_without_top_two": rest.volatility.corr(rest.annual_return),
        "beat_benchmark": int((s.annual_return > spy.annual_return).sum()),
        "beat_benchmark_sharpe": int((s.sharpe > spy.sharpe).sum()),
        "loser_count": int((s.annual_return < 0).sum()),
    }


def top_lists(stats):
    s = stats.drop(BENCHMARK)
    spy = stats.loc[BENCHMARK]
    pick = lambda d, field: [{"ticker": t, "value": v} for t, v in d[field].iloc[:3].items()]
    return {
        "sharpe": pick(s.sort_values("sharpe", ascending=False), "sharpe"),
        "drawdown": pick(s.sort_values("max_drawdown"), "max_drawdown"),
        "calm_winners": pick(s[s.annual_return > spy.annual_return].sort_values("volatility"),
                             "volatility"),
    }


def weeks_by_level(spy_weekly, level):
    """Split weeks into thirds by a level, then average SPY's return that week and the next."""
    weekly = spy_weekly.pct_change()
    out = {}
    for name, r in (("same", weekly), ("next", weekly.shift(-1))):
        d = pd.DataFrame({"level": level, "r": r}).dropna().sort_values("level", kind="stable")
        size, extra = divmod(len(d), 3)     # like SQL's NTILE: earlier thirds take any extra week
        low, high = d.iloc[:size + (extra > 0)], d.iloc[-size:]
        error = (low.r.var() / len(low) + high.r.var() / len(high)) ** 0.5
        out[name] = {"bottom_third": low.r.mean(), "top_third": high.r.mean(), "gap": high.r.mean() - low.r.mean(),
                     "standard_error": error, "bottom_weeks": len(low), "top_weeks": len(high),
                     "bottom_ends_at": low.level.max(), "top_starts_at": high.level.min()}
    return out


# --- data quality ----------------------------------------------------------------------------

def quality(con, adjusted, macro_missing):
    prices = query(con, "SELECT * FROM prices")
    window = prices[prices.date.between(START, END)]
    dividends = query(con, "SELECT ticker, ex_date AS date, amount FROM dividends")
    splits = query(con, "SELECT ticker, split_date AS date, ratio FROM splits")
    per_ticker = window.groupby("ticker").size()

    # If prices were not adjusted for a split, the close would jump by 1/ratio that day.
    p = prices.sort_values(["ticker", "date"]).merge(dividends, on=["ticker", "date"], how="left")
    previous = p.groupby("ticker").close.shift()
    p["close_move"] = p.close / previous - 1
    on_split = splits.merge(p[["ticker", "date", "close_move"]], on=["ticker", "date"])
    on_split["jump_if_unadjusted"] = 1 / on_split.ratio - 1
    unadjusted = on_split[(on_split.close_move - on_split.jump_if_unadjusted).abs() < 0.04]

    # Total return: adjusted moves should equal close / (previous close - dividend) - 1.
    expected = p.close / (previous - p.amount.fillna(0)) - 1
    actual = p.groupby("ticker").adj_close.pct_change()
    largest_gap = (actual - expected).abs().max()

    low, high = p.low - 1e-9, p.high + 1e-9
    outside = p[(p.open < low) | (p.open > high) | (p.close < low) | (p.close > high)]
    pfe_split = splits[splits.ticker == "PFE"].iloc[0]
    return {
        "rows_total": len(prices), "rows_window": len(window),
        "tickers": int(per_ticker.size), "trading_days": int(adjusted.shape[0]),
        "days_per_ticker_min": int(per_ticker.min()), "days_per_ticker_max": int(per_ticker.max()),
        "missing_prices": int(adjusted.isna().sum().sum()),
        "duplicate_days": int(prices.duplicated(["ticker", "date"]).sum()),
        "nonpositive_prices": int((window[["open", "high", "low", "close", "adj_close"]] <= 0)
                                  .sum().sum()),
        "first_day": adjusted.index[0], "last_day": adjusted.index[-1],
        "splits": len(splits), "splits_still_jumping": len(unadjusted),
        "dividends_window": int(dividends.date.between(START, END).sum()),
        "largest_adjustment_gap": largest_gap,
        "range_rows": [{"ticker": r.ticker, "date": pd.Timestamp(r.date),
                        "in_window": START <= r.date <= END} for r in outside.itertuples()],
        "range_row_count": len(outside),
        "range_rows_in_window": int(outside.date.between(START, END).sum()),
        "ten_year_missing": int(macro_missing["ten_year"]),
        "vix_missing": int(macro_missing["vix"]),
        "fed_funds_missing": int(macro_missing["fed_funds"]),
        # Share of Pfizer's value that Yahoo's ratio treats as leaving with the spin-off.
        "pfizer": {"date": pd.Timestamp(pfe_split.date), "ratio": pfe_split.ratio,
                   "value_removed_share": 1 - 1 / pfe_split.ratio},
    }


# --- query gallery -----------------------------------------------------------------------------

def run_queries(con):
    out = []
    for path in sorted(SQL.glob("*.sql")):
        text = path.read_text().strip()
        head, sql = text.split("\n", 1)
        rows = query(con, sql)
        out.append({"id": path.stem, "question": head.removeprefix("-- "), "sql": sql.strip(),
                    "columns": list(rows.columns), "rows": rows.astype(object).values.tolist(),
                    "row_count": len(rows)})
    return out


# --- writing -----------------------------------------------------------------------------------

def plain(value):
    """Turn pandas values into JSON ones, keeping figures at six decimals."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    if hasattr(value, "item"):
        value = value.item()
    return round(value, 6) if isinstance(value, float) else value


def shorten(series):
    """A weekly file for the charts: growth to a tenth of a cent, drawdown to 0.01 points."""
    return series | {"growth": [round(float(v), 3) for v in series["growth"]],
                     "drawdown": [round(float(v), 4) for v in series["drawdown"]]}


def write(name, value, out=OUT):
    path = out / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plain(value), indent=None if "weekly" in name else 1,
                               separators=(",", ":") if "weekly" in name else None) + "\n")


def compute(con):
    adjusted = load_adjusted(con)
    macro, macro_missing = load_macro(con, adjusted.index)
    companies = query(con, "SELECT ticker, company, sector FROM companies").set_index("ticker")
    falls = drawdown(adjusted)
    stats = companies.join(pd.DataFrame({
        "volatility": volatility(adjusted), "annual_return": annual_return(adjusted),
        "sharpe": sharpe(adjusted, macro.fed_funds), "max_drawdown": falls.min(),
        "max_drawdown_date": falls.idxmin(),
        "growth_of_1": adjusted.iloc[-1] / adjusted.iloc[0]}))
    by_year = yearly_returns(adjusted)
    ends = week_ends(adjusted.index)
    growth = (adjusted / adjusted.iloc[0]).loc[ends]
    spy_weekly = adjusted.loc[ends, BENCHMARK]
    weekly_macro = macro.loc[ends]
    q = quality(con, adjusted, macro_missing)
    # Weeks whose last trading day had no 10-year yield, so the chart shows the day before's.
    ten = query(con, "SELECT date FROM macro WHERE series_id = 'DGS10' AND value IS NULL")
    q["ten_year_missing_weekly"] = int(ends.isin(pd.to_datetime(ten.date)).sum())

    stocks = [{"ticker": t, **row} for t, row in stats.to_dict("index").items()]
    for s in stocks:
        s["by_year"] = {str(y): v for y, v in by_year[s["ticker"]].items()}
    ours = by_year[BENCHMARK]
    tie_rows = [{"year": int(y), "ours": ours[int(y)], "published": v,
                 "gap": abs(ours[int(y)] - v)} for y, v in TIE_OUT["published_by_year"].items()]
    over = [r for r in tie_rows if r["gap"] > TIE_OUT["tolerance"]]
    summary = {
        "meta": {
            "stocks": len(stats) - 1, "sectors": stats.sector.nunique() - 1,
            "years": len(by_year), "first_year": int(by_year.index[0]),
            "last_year": int(by_year.index[-1]), "trading_days": len(adjusted),
            "weeks": len(ends), "days_per_year": DAYS_PER_YEAR,
            "first_day": adjusted.index[0], "last_day": adjusted.index[-1],
            "retrieved": RETRIEVED, "first_week": ends[0]},
        "findings": findings(stats), "top": top_lists(stats), "stocks": stocks,
        "rates": {"vix": weeks_by_level(spy_weekly, weekly_macro.vix),
                  "ten_year": weeks_by_level(spy_weekly, weekly_macro.ten_year),
                  "vix_peak": weekly_macro.vix.max(), "vix_peak_date": weekly_macro.vix.idxmax(),
                  "ten_year_low": weekly_macro.ten_year.min(),
                  "ten_year_high": weekly_macro.ten_year.max(),
                  "fed_funds_low": weekly_macro.fed_funds.min(),
                  "fed_funds_high": weekly_macro.fed_funds.max()},
        "tie_out": {k: v for k, v in TIE_OUT.items() if k != "published_by_year"} | {
            "ours": ours[TIE_OUT["year"]], "gap": abs(ours[TIE_OUT["year"]] - TIE_OUT["published"]),
            "rows": tie_rows, "years_compared": len(tie_rows), "years_over": len(over),
            "largest_gap": max(r["gap"] for r in tie_rows)},
    }
    as_published = {"summary": plain(summary)}      # the checks still see unrounded values
    for s in stocks:
        s["sentence"] = fill_plain(stock_sentence(s), as_published)
    summary["finding"] = fill_plain(finding(as_published["summary"]), as_published)
    dates = list(ends)
    weekly = {t: {"ticker": t, "dates": dates, "growth": list(growth[t]),
                  "drawdown": list(falls.loc[ends, t]),
                  "max_drawdown_daily": {"date": falls[t].idxmin(), "drawdown": falls[t].min(),
                                     "at": place_in_weeks(falls[t].idxmin(), ends)}}
              for t in adjusted.columns}
    rates = {"dates": dates, **{c: list(weekly_macro[c]) for c in MACRO.values()}}
    return summary, weekly, rates, q


def check(summary, weekly, q, queries):
    """Every check must pass before anything is written."""
    stocks = {s["ticker"]: s for s in summary["stocks"]}
    rows = {x["id"][2:]: {r[0]: r for r in x["rows"]} for x in queries}
    f, near = summary["findings"], lambda a, b: abs(a - b) < 1e-6
    checks = {
        "every ticker has every trading day":
            q["days_per_ticker_min"] == q["days_per_ticker_max"] == q["trading_days"],
        "no missing price": q["missing_prices"] == 0,
        "no duplicate day": q["duplicate_days"] == 0,
        "no zero or negative price": q["nonpositive_prices"] == 0,
        "prices are adjusted for splits": q["splits_still_jumping"] == 0,
        "prices are adjusted for dividends": q["largest_adjustment_gap"] < 1e-4,
        "no row in the window has a price outside its day's range": q["range_rows_in_window"] == 0,
        "yearly returns compound to the full-period growth": all(
            abs(pd.Series(s["by_year"]).add(1).prod() - s["growth_of_1"]) < 1e-6
            for s in stocks.values()),
        "weekly drawdowns are never deeper than the daily maximum": all(
            min(w["drawdown"]) >= w["max_drawdown_daily"]["drawdown"] - 1e-12
            for w in weekly.values()),
        f"SPY's {TIE_OUT['year']} return ties to its prospectus": summary["tie_out"]["gap"] <= TIE_OUT["tolerance"],
        "SQL and Python agree on returns": all(
            abs(r[2] - stocks[t]["annual_return"] * 100) < 0.051
            for t, r in rows["beat_spy"].items())
            and len(rows["beat_spy"]) == f["beat_benchmark"],
        "SQL and Python agree on losers by year": all(
            r[1] == sum(s["by_year"][str(y)] < 0 for t, s in stocks.items() if t != BENCHMARK)
            for y, r in rows["losers_by_year"].items()),
        "SQL and Python agree on drawdowns": all(
            abs(r[2] - stocks[t]["max_drawdown"] * 100) < 0.051
            for t, r in rows["deepest_falls"].items()),
        "SQL and Python agree on high-VIX weeks": all(
            abs(rows["high_vix"][label][3] - summary["rates"]["vix"]["next"][k] * 100) < 0.0051
            for label, k in (("Calmest third", "bottom_third"), ("Highest third", "top_third"))),
        "SQL and Python agree on total growth": all(
            abs(r[3] - (stocks[t]["growth_of_1"] - 1) * 100) < 0.051
            for t, r in rows["dividend_share"].items()),
    }
    return checks


def main():
    if not DB.is_file():
        sys.exit(f"{DB} not found")
    con = connect()
    summary, weekly, rates, q = compute(con)
    queries = run_queries(con)
    checks = check(summary, weekly, q, queries)
    for name, passed in checks.items():
        print("PASS" if passed else "FAIL", "", name)
    if not all(checks.values()):
        raise CheckFailed("nothing was written")
    q["checks"] = [{"name": n, "passed": bool(p)} for n, p in checks.items()]
    q["checks_passed"], q["checks_total"] = sum(checks.values()), len(checks)
    write("summary.json", summary)
    write("quality.json", q)
    write("queries.json", queries)
    write("rates.json", rates)
    for ticker, series in weekly.items():
        write(f"weekly/{ticker}.json", shorten(series))
    print(f"wrote {OUT.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
