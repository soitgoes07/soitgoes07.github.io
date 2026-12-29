"""Write site/chart-data/plan/summary.json, the one file behind both the FP&A page and its workbook.

Run from the repository root:  python -m pipeline.fpa_data      (after python -m pipeline.checks_fpa)

Money is in dollars and percentages are fractions, as in the site's other files, except in "figures", where each
value is in the unit beside it. The filings are company documents, so only the figures used are here, each with its
source. The three PPG parts that move sales are named units, price, currency and deals.
"""
import json
import re
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline import fpa_forecast as ff
from pipeline import parse_fpa as pf
from pipeline.checks_fpa import FACTS, tagged_sales
from pipeline.fetch_fpa import filings
from pipeline.fpa_sentences import finding
from pipeline.preserve_fpa import SOURCE, read
from pipeline.slots import fill_plain

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "chart-data" / "plan" / "summary.json"
CHECKS = ROOT / "data" / "checks" / "sec_fpa" / "checks.json"
SHORT = {"Global Architectural Coatings": "architectural", "Performance Coatings": "performance",
         "Industrial Coatings": "industrial", pf.COMPANY: "company"}
UNITS = "units"             # the site's own rules keep the word volume for stock data


def name(part):
    return {"volume": UNITS, "rounding and other": "leftover"}.get(part, part)


def tables(folder=pf.OUT):
    """The clean tables, with every number exact."""
    exact = {"figures": ["value"], "scorecard": ["split_divisor", "plan_low", "plan_high", "result", "plan_middle", "miss", "miss_percent"],
             "splits": ["sales", "prior_sales", "percent", "dollars", "dollars_low", "dollars_high"]}
    out = {}
    for table, columns in exact.items():
        t = pd.read_csv(folder / f"{table}.csv.gz", dtype=str, keep_default_na=False)
        for c in columns:
            t[c] = pd.Series([Decimal(v) if v else None for v in t[c]], dtype=object)
        out[table] = t
    out["scorecard"]["year"] = out["scorecard"].year.astype(int)
    return out


def used_figures(f):
    """The figures the page and workbook use: no subtotals, repeats in sentences, or older years' adjustments."""
    kept, plan_year = [], {x["file"]: x.get("plan_year") for x in filings()}
    first = min(pf.YEARS)
    for r in f.itertuples(index=False):
        if r.company == "shw":
            year, this = int(r.period), plan_year[r.file]
            if "in words" in r.kind or r.line == "subtotal" or (r.line == "adjustment" and not r.value):
                continue
            if r.kind in ("profit", "sales") and (this is None or this - 1 < first):
                continue
            if r.kind == "profit" and (year < first or (year < this - 1 and r.line == "adjustment")):
                continue
        kept.append(r._asdict())
    return kept


def tagged_figures():
    """The same figures as the companies tagged them for the SEC, to compare with."""
    out, about = [], {x["kind"]: x for x in filings() if x["kind"] in ("facts", "tagged")}
    facts = {}
    for r in read(SOURCE / (Path(about["facts"]["file"]).stem + ".csv.gz")):
        x = json.loads(r["fact"])
        year = x["end"][:4]
        if (x.get("form"), x.get("start"), x["end"]) == ("10-K", f"{year}-01-01", f"{year}-12-31"):
            facts.setdefault((r["tag"], year), []).append(x)
    for kind, scale, line in (("sales", 1_000_000, "net sales, $ millions"), ("profit", 1, "reported")):
        for year in ([min(pf.YEARS) - 1] if kind == "sales" else []) + list(pf.YEARS):       # 2019's growth needs 2018
            found = [x for x in facts[FACTS[kind][0], str(year)]]
            first = min(found, key=lambda x: x["filed"])
            out.append(dict(company="shw", kind=f"tagged {kind}", period=str(year), line=line, label=FACTS[kind][0],
                            as_printed=str(first["val"]), value=Decimal(str(first["val"])) / scale,
                            file=about["facts"]["file"], table="", row="", block=0))
    dollars = tagged_sales(read(SOURCE / (Path(about["tagged"]["file"]).stem + ".csv.gz")))
    for who in (*pf.SEGMENTS, pf.COMPANY):
        for year in ("2025", "2024"):
            (value,) = dollars[who, year]
            out.append(dict(company="ppg", kind="tagged sales", period=year, line=who, label=FACTS["sales"][0],
                            as_printed=str(value), value=value / 1_000_000, file=about["tagged"]["file"], table="", row="", block=0))
    return out


def unit_of(kind):
    if kind.startswith("part: ") or "growth" in kind:
        return "%"
    if kind.endswith("sales"):
        return "$ millions"
    return {"sales plan": "words", "stock split": "shares for one"}.get(kind, "$ per share")


def printed(text):
    """On one line. A filing's table can keep a closing bracket in the next cell, so put it back."""
    text = " ".join(text.split())
    return text + ")" if text.startswith("(") and ")" not in text else text


def figure_list(t):
    """{company: [figure]}, each with its printed text and where to find it."""
    out = {"shw": [], "ppg": []}
    for r in used_figures(t["figures"]) + tagged_figures():
        unit = unit_of(r["kind"])
        value = None if unit == "words" else float(r["value"] / 100 if unit == "%" else r["value"])
        where = (f"Table {r['table']}, row {r['row']}: {r['label']}" if r["table"]
                 else f"Tag {r['label']}" if r["kind"].startswith("tagged") else f"Text: {r['label'][:80]}" if r["label"] != "paragraph" else "Text")
        kind = r["kind"].replace("part: volume", f"part: {UNITS}")
        out[r["company"]].append(dict(kind=kind, period=r["period"], line=r["line"], value=value, unit=unit,
                                      printed=printed(r["as_printed"]), file=r["file"], where=where))
    return out


def million(value):
    return None if value is None else float(value * 1_000_000)


def fraction(value):
    return None if value is None else float(value / 100)


def scorecard(t):
    out = {}
    for measure, g in t["scorecard"].groupby("measure"):
        sizes = sorted(abs(v) for v in g.miss_percent)
        out[measure] = dict(
            years={str(r.year): dict(plan_from=float(r.plan_low), plan_to=float(r.plan_high), plan_middle=float(r.plan_middle),
                                     result=float(r.result), verdict=r.verdict, miss=float(r.miss),
                                     miss_rate=fraction(r.miss_percent)) for r in g.itertuples()},
            count=len(g), **{v: int((g.verdict == v).sum()) for v in ("inside", "above", "below")},
            narrowest=min(float(r.plan_high / r.plan_middle - 1) for r in g.itertuples()),      # the range, either side of its middle
            widest=max(float(r.plan_high / r.plan_middle - 1) for r in g.itertuples()),
            typical_miss=fraction(sizes[len(sizes) // 2]), largest_miss=fraction(sizes[-1]))
    return out


def stock_split(t):
    split = pf.pick(t["figures"], company="shw", kind="stock split")
    return dict(year=split.period, shares=int(split.value))


def next_plan(t):
    f = t["figures"]
    year = str(max(pf.YEARS) + 1)
    return dict(year=year, **{m: {side: float(pf.pick(f, company="shw", kind=f"profit plan {end}", period=year, line=m).value)
                                  for side, end in (("plan_from", "low"), ("plan_to", "high"))} for m in ("adjusted", "reported")})


def ppg_plan(t):
    """PPG's own January 2025 plan and what happened. One year, so it's shown and not scored with the seven."""
    f, year = t["figures"], str(max(pf.YEARS))
    get = lambda **k: pf.pick(f, company="ppg", period=year, **k)
    plan_from, plan_to, result = (get(kind=k, line="adjusted").value for k in ("profit plan low", "profit plan high", "profit"))
    return dict(year=year, plan_from=float(plan_from), plan_to=float(plan_to), result=float(result),
                verdict="above" if result > plan_to else "below" if result < plan_from else "inside",
                sales_words=" ".join(get(kind="sales plan").as_printed.split()), organic_growth=fraction(get(kind="organic sales growth, %").value))


def in_numbers(words):
    """Whether a sales plan gives figures ("2% to 4%", "four to seven percent") or only words ("low-single digit")."""
    words = re.sub(r"\b(19|20)\d\d\b", "", words)
    return bool(re.search(r"\d+(\.\d+)?\s*%|\b(two|three|four|five|six|seven|eight|nine|ten)\b", words))


def sales_plans(t):
    f, out = t["figures"], {}
    for year in pf.YEARS:
        plan, after = (pf.january_file(filings(), y) for y in (year, year + 1))
        words = pf.pick(f, file=plan, kind="sales plan", period=str(year))
        now, before = (pf.pick(f, file=after, kind="sales", period=str(y)).value for y in (year, year - 1))
        out[str(year)] = dict(words=" ".join(words.as_printed.split()), in_numbers=in_numbers(words.as_printed), sales=million(now), growth=fraction(100 * (now / before - 1)))
    return out


def splits(t):
    out = {}
    for (period, who), g in t["splits"].groupby(["period", "segment"], sort=False):
        now, before = g.sales.iloc[0], g.prior_sales.iloc[0]
        out.setdefault(period, {})[SHORT[who]] = dict(
            sales=million(now), prior_sales=million(before), change=million(now - before), change_rate=float(now / before - 1),
            parts={name(r.part): dict(listed=r.listed, rate=fraction(r.percent), amount=million(r.dollars),
                                      amount_from=million(r.dollars_low), amount_to=million(r.dollars_high)) for r in g.itertuples()})
    return out


def forecast(t):
    f, test = ff.forecast(t["splits"]), ff.past_test(t["splits"])

    def cases(x):
        return {c: dict(fourth_quarter=million(v["fourth_quarter"]), full_year=million(v["full_year"]), growth=fraction(v["growth"]),
                        full_year_growth=fraction(v["full_year_growth"])) for c, v in x["cases"].items()}

    def base(x):
        return dict(so_far=million(x["so_far"]), last_fourth_quarter=million(x["last_fourth_quarter"]), last_year=million(x["last_year"]),
                    point_fourth_quarter=million(x["last_fourth_quarter"] / 100), point_full_year=million(x["last_year"] / 100), cases=cases(x))
    total = test[test.segment == pf.COMPANY]
    sizes = [abs(v) for v in total.miss]
    return dict(
        made_on=ff.MADE_ON, quarter=ff.TARGET, company=base(f["total"]),
        segments={SHORT[s]: base(x) | {"parts": {name(p): dict(rate=fraction(v["rate"]), step=fraction(v["step"]), listed=v["listed"])
                                                 for p, v in x["parts"].items()}} for s, x in f["segments"].items()},
        past_test={q: {SHORT[r.segment]: dict(forecast=million(r.forecast), actual=million(r.actual), miss=million(r.miss),
                                              miss_rate=fraction(r.miss_percent)) for r in g.itertuples()} for q, g in test.groupby("period")},
        case_gap=million(f["total"]["cases"]["upside"]["full_year"] - f["total"]["cases"]["base"]["full_year"]),
        past_quarters=len(total), past_largest_miss=million(max(sizes)), past_smallest_miss=million(min(sizes)))


def compute():
    t = tables()
    checks = json.loads(CHECKS.read_text())
    sources = {x["file"]: dict(title=x["title"], filed=x.get("filed"), url=x["url"]) for x in filings()}
    summary = dict(
        meta=dict(first_year=min(pf.YEARS), year_before=min(pf.YEARS) - 1, last_year=max(pf.YEARS), prior_year=max(pf.YEARS) - 1,
                  rounded_to=10_000_000,        # how the page rounds the steps between two years' sales
                  newest_filing=max(x["filed"] for x in sources.values() if x["filed"]),
                  filings=len(sources), load=checks["load"], checks_run=len(checks["checks"]),
                  checks_passed=sum(c["status"] == "PASS" for c in checks["checks"])),
        split=stock_split(t), scorecard=scorecard(t), next_plan=next_plan(t), ppg_plan=ppg_plan(t),
        sales_plans=sales_plans(t), splits=splits(t), forecast=forecast(t),
        checks=checks["checks"], sources=sources,
        source_list=[dict(file=f, **x) for f, x in sources.items()], figures=figure_list(t))
    summary["finding"] = fill_plain(finding(summary), {"plan": summary})            # for the home page
    return summary


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    summary = compute()
    OUT.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1000:.0f} KB, "
          f"{ {k: len(v) for k, v in summary['figures'].items()} } figures")


if __name__ == "__main__":
    main()
