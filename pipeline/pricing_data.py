"""Turns the wide bid tables into the totals the pricing page shows.

Run from the repository root:  python -m pipeline.pricing_data
Reads data/clean/wide/, data/checks/ and the download manifest for the states in pricing_states.py; writes
site/chart-data/pricing/summary.json. Only totals are published, apart from the example jobs named in pricing_states.py. No
contractor is ever named.
"""
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.pricing_sentences import finding
from pipeline.pricing_states import STATES
from pipeline.slots import fill_plain
from pipeline.wide_tables import COLUMNS

ROOT = Path(__file__).resolve().parent.parent
CLEAN, CHECKS = ROOT / "data" / "clean" / "wide", ROOT / "data" / "checks"
MANIFEST = ROOT / "data" / "raw" / "manifest.jsonl"
OUT = ROOT / "site" / "chart-data" / "pricing" / "summary.json"

STEP, TOP = 0.005, 0.15         # price increases worked out: every half percent, up to 15%
RAISE, MARGIN = 0.03, 0.08      # the page's example: a 3% increase, and the calculator's starting margin
THIN, THICK = 0.05, MARGIN      # the profits compared in the opening's table
PICTURED, PRICE = 100, 1_000_000    # that table pictures this many jobs at this price
MIN_JOBS = 100                  # a group with fewer jobs isn't shown: its 95% range would be about 20 points wide
MIN_ITEM_JOBS = 30              # an item, or a kind of work, is ranked only if this many jobs have it
MIN_ADJUST = 500                # jobs needed for the adjusted comparison
MANY, REFERENCE = 8, 3          # "eight or more bidders", compared with three when adjusting
DRAWS, SEED = 200, 20261226     # the random draws are the same on every run
TOP_ITEMS = 3
PHONE_LINE = 40     # letters of an item name that fit on a phone's line
NOT_AN_ESTIMATE = {"placeholder_estimate"}                                                          # rows
UNSURE_ESTIMATE = {"estimate_sum_differs", "estimate_quantity_differs", "zero_estimate"}            # whole openings
DOUBTFUL = {"rebid_later", "same_bidders_and_items", "sealed_estimates_disagree",                   # whole openings
            "item_number_skipped", "history_differs", "rejections_differ", "pages_left_out", "bid_left_out", "not_lowest"}
UNLIKE_ESTIMATE = {"time_bid"}  # whole openings: the state doesn't say whether its estimate includes the value of time, so the two aren't compared
REJECTED = "rejected_bid"       # a state that lists rejected bids marks them with this flag. They count as bidders, but never set a price
USED = ["state", "opening_id", "opened", "work", "place", "bidder", "rank", "bid_total", "joint_bid", "item", "item_name", "unit",
        "price_covers", "quantity", "amount", "counts_in_total", "estimate_unit_price", "estimate_total", "flags"]


class LayoutError(Exception):
    pass


def rounded(value):
    """Six decimals, so the file is the same on every computer."""
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [rounded(v) for v in value]
    return round(float(value), 6) if isinstance(value, (float, np.floating)) else int(value) if isinstance(value, np.integer) else value


# ---- reading a state ----

def read_state(state, folder=CLEAN):
    path = folder / f"{state.file}.csv.gz"
    if not path.is_file():
        raise LayoutError(f"{state.name}: {path.name} isn't in {folder}")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def read_totals_only(state, folder=CLEAN):
    """Bids the state gives only a total for, so they aren't in its wide table. None for most states."""
    path = folder / f"{state.file}_totals_only.csv.gz"
    return pd.read_csv(path, dtype=str, keep_default_na=False) if path.is_file() else None


def rejected_outside(state, alone, jobs):
    """(rejected bids, jobs where every bid was rejected) among those. They belong in the counts, though they can't set a price."""
    if alone is None:
        return 0, 0
    gone = alone[(alone.why == REJECTED) & (alone.opened >= state.since)]
    return len(gone), len(set(gone.opening_id) - set(jobs.index))


def prepare(state, wide):
    """The state's rows from the dates we use, with numbers as numbers. Stops if the table breaks the shared layout."""
    def stop(why):
        raise LayoutError(f"{state.name}: {why}")

    if list(wide) != list(COLUMNS):
        stop(f"columns aren't the shared layout: {sorted(set(wide) ^ set(COLUMNS)) or 'different order'}")
    if set(wide.state) != {state.code}:
        stop(f"the state column holds {sorted(set(wide.state))}")
    works = {g.work for g in state.groups}
    if set(wide.work) != works:
        stop(f"kinds of work {sorted(set(wide.work))}, but the groups cover {sorted(works)}")
    missing = set(state.leave_out) - set(wide.opening_id)
    if missing:
        stop(f"openings to leave out aren't in the table: {sorted(missing)}")
    rows = wide.loc[~wide.opening_id.isin(set(state.leave_out)), USED]
    if not rows.opened.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all():
        stop("an opening date isn't year-month-day")
    rows = rows[rows.opened >= state.since].copy()
    rows["rejected"] = has_flag(rows, {REJECTED})
    try:
        rows["bid_total"] = pd.to_numeric(rows.bid_total)
        for c in ("quantity", "amount", "estimate_unit_price", "estimate_total"):
            rows[c] = pd.to_numeric(rows[c].where(rows[c] != ""))
    except ValueError as e:
        stop(f"a value isn't a number: {e}")
    rows["estimate_total"] = rows.estimate_total.mask(has_flag(rows, UNLIKE_ESTIMATE))
    if not (rows.bid_total > 0).all():
        stop("a bid total is zero, negative or blank")
    if (rows.groupby(["opening_id", "bidder"]).bid_total.nunique() > 1).any():
        stop("a bidder has two totals in one opening")
    if (rows.groupby("opening_id")[["work", "opened"]].nunique() > 1).any().any():
        stop("an opening has two dates or two kinds of work")
    return rows.reset_index(drop=True)


def has_flag(rows, names):
    """Whether a row's flags include any of these. Each distinct flags text is looked at once."""
    return rows["flags"].map({text: bool(names & set(text.split("; "))) for text in rows["flags"].unique()})


def bids_of(rows):
    """One row per bid. Two contractors sharing a joint bid count as one."""
    who = rows.bidder.where(rows.joint_bid != "True", "joint " + rows["rank"])
    return rows.assign(who=who).drop_duplicates(["opening_id", "who"])[
        ["opening_id", "opened", "work", "place", "bidder", "who", "bid_total", "estimate_total", "rejected"]]


def jobs_of(bids):
    """One row per opening with a bid that stood: bids received (rejected ones included), bids that stood, and of those the
    lowest, the second lowest and the typical (median) one."""
    ordered = bids[~bids.rejected].sort_values(["opening_id", "bid_total"], kind="stable")
    by = ordered.groupby("opening_id")
    jobs = by.agg(opened=("opened", "first"), work=("work", "first"), place=("place", "first"), standing=("bid_total", "size"),
                  low=("bid_total", "first"), typical=("bid_total", "median"), estimate=("estimate_total", "first"))
    jobs["second"] = ordered[by.cumcount() == 1].set_index("opening_id").bid_total
    jobs["gap"] = jobs.second / jobs.low - 1
    jobs["bids"] = bids.groupby("opening_id").size()
    return jobs


# ---- what a higher price costs ----

def share_range(good, n, z=1.959964):
    """Wilson's 95% range for a share."""
    p, d = good / n, 1 + z * z / n
    middle, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, middle - half), min(1.0, middle + half)


def kept(gaps, increase):
    """Share of winners still lowest after raising their price, with every other bid unchanged. Only matching the second bid
    isn't a win. The tiny allowance keeps a gap of exactly 10%, which a computer can store as a hair over 10%, from counting."""
    return 1.0 if increase == 0 else float((gaps > increase + 1e-12).mean())


def break_even(increase, share):
    """The margin, as a share of today's price, at which the increase leaves total profit unchanged."""
    return None if share == 1 else increase * share / (1 - share)


def at(increase):
    return round(increase / STEP)


def curve(gaps):
    out = []
    for i in range(at(TOP) + 1):
        r = i * STEP
        share = kept(gaps, r)
        low, high = share_range(round(share * len(gaps)), len(gaps)) if r else (1.0, 1.0)
        out.append({"increase": r, "kept": share, "lost": 1 - share, "from": low, "to": high, "break_even": break_even(r, share)})
    return out


def example(gaps, margin=MARGIN):
    """What the example increase does to total profit at this margin, if every job is the same size."""
    return (margin + RAISE) * kept(gaps, RAISE) / margin - 1


def pictured(gaps):
    """The same result as dollars, for a set of equal jobs at a thin and a thick margin."""
    before = lambda m: m * PICTURED * PRICE
    return {name: {"margin": m, "each": m * PRICE, "before": before(m), "after": before(m) * (1 + example(gaps, m)), "change": example(gaps, m)}
            for name, m in (("thin", THIN), ("thick", THICK))} | {"kept": round(PICTURED * kept(gaps, RAISE)), "lost": PICTURED - round(PICTURED * kept(gaps, RAISE))}


def real_jobs(state, jobs, doubt):
    """The example jobs, with the winner's price raised and the second-lowest bid left alone."""
    out = []
    for key, name in state.examples.items():
        if key not in jobs.index or key in doubt or not jobs.gap[key] >= 0:
            raise LayoutError(f"{state.name}: example job {key} is missing, has a known problem or had no competition")
        j = jobs.loc[key]
        raised = j.low * (1 + RAISE)
        out.append({"name": name, "place": j.place, "state": state.name, "opened": j.opened, "winning_bid": j.low, "raised": raised, "second": j.second,
                    "wins": bool(j.gap > RAISE + 1e-12), "extra": raised - j.low, "over": raised - j.second})
    return out


def forecasts(groups):
    """Each year's share of wins kept, used as the forecast for the next year. Only years with enough jobs count."""
    tries = []
    for key, g in groups.items():
        years = g["slices"]["years"]
        for y in years:
            if (after := str(int(y) + 1)) in years:
                was, came = years[y]["kept"], years[after]["kept"]
                tries.append({"group": key, "from": int(y), "to": int(after), "forecast": was, "actual": came, "miss": came - was})
    misses = [abs(t["miss"]) for t in tries]
    return {"tries": tries, "count": len(tries), "usual": float(np.median(misses)) if tries else None, "largest": max(misses, default=None)}


def doubtful(rows):
    """Openings with a known problem: a flag above, a bid whose lines don't add up, or ranks out of price order."""
    lines = rows[rows.counts_in_total == "True"].groupby(["opening_id", "bidder"]).agg(lines=("amount", "sum"), total=("bid_total", "first"))
    off = lines.index[(lines.lines - lines.total).abs() > 0.0101].get_level_values(0)
    ranked = rows[rows["rank"] != ""].drop_duplicates(["opening_id", "bidder"])
    ranked = ranked.assign(n=ranked["rank"].astype(int)).sort_values(["opening_id", "n"])
    falls = ranked.groupby("opening_id").bid_total.diff() < 0
    return set(rows.opening_id[has_flag(rows, DOUBTFUL)]) | set(off) | set(ranked.opening_id[falls])


def slices(jobs):
    """The same result by size and by year, to see whether it holds."""
    size = pd.qcut(jobs.low, 3, labels=["smallest", "middle", "largest"])
    years = {y: g for y, g in jobs.groupby(jobs.opened.str[:4]) if len(g) >= MIN_JOBS}
    say = lambda g: {"jobs": len(g), "kept": kept(g.gap, RAISE)}
    return {"size": {k: say(g) for k, g in jobs.groupby(size, observed=True)}, "years": {y: say(g) for y, g in years.items()}}


def group_summary(group, state, jobs, doubt):
    two = jobs[jobs.standing >= 2]
    clean = two[~two.index.isin(doubt)]
    q = two.gap.quantile([.25, .5, .75])
    left = (two.second - two.low).sum()
    return {"label": group.label, "state": state.key, "dashed": group.dashed, "openings": len(jobs), "jobs": len(two), "bids": int(two.bids.sum()), "one_bid": int((jobs.bids == 1).sum()),
            "first_day": jobs.opened.min(), "last_day": jobs.opened.max(), "curve": curve(two.gap), "slices": slices(two),
            "example": example(two.gap), "pictured": pictured(two.gap), "ties": int((two.gap == 0).sum()),
            "without_doubtful": {"left_out": len(two) - len(clean), "kept": kept(clean.gap, RAISE), "gap": clean.gap.median()},
            "gap": {"from": q[.25], "median": q[.5], "to": q[.75], "dollars": left, "won": two.low.sum(), "rate": left / two.low.sum()}}


# ---- against the engineer's estimate ----

def chance_curve(bids, jobs):
    """The low bid's usual place against the estimate when bids are picked at random from the busiest jobs."""
    busy = jobs[jobs.standing >= MANY]
    ratios = (bids[bids.opening_id.isin(busy.index)].bid_total / bids.opening_id.map(busy.estimate)).dropna()
    lists = [g.to_numpy() for _, g in ratios.groupby(bids.opening_id)]
    width = max(map(len, lists))
    grid = np.full((len(lists), width), np.inf)
    for i, r in enumerate(lists):
        grid[i, :len(r)] = r
    rng, results = np.random.default_rng(SEED), []
    for _ in range(DRAWS):
        order = np.where(np.isfinite(grid), rng.random(grid.shape), 2.0).argsort(axis=1)        # real bids first, shuffled
        lowest = np.minimum.accumulate(np.take_along_axis(grid, order, axis=1)[:, :MANY], axis=1)
        results.append(np.median(lowest, axis=0) - 1)
    return np.mean(results, axis=0), *np.percentile(results, [2.5, 97.5], axis=0)


def adjusted(jobs, column):
    """Percent difference between jobs with many bidders and with three, after allowing for size, kind of work, place and quarter."""
    y = np.log(jobs[column] / jobs.estimate)
    y = y.clip(*y.quantile([.01, .99]))
    k = jobs.bids.clip(upper=MANY)
    kinds = jobs.kind.where(jobs.kind.map(jobs.kind.value_counts()) >= 15, "other")
    quarter = pd.PeriodIndex(jobs.opened, freq="Q").astype(str)
    dummies = lambda s, name: pd.get_dummies(pd.Series(np.asarray(s), jobs.index).astype(str), prefix=name, drop_first=True)
    size = pd.get_dummies(k, prefix="bids").drop(columns=f"bids_{REFERENCE}")
    m = pd.concat([size, np.log(jobs.estimate).rename("size"), dummies(kinds, "kind"), dummies(jobs.place, "place"),
                   dummies(quarter, "quarter")], axis=1).assign(one=1).astype(float)
    x, inverse = m.to_numpy(), None
    inverse = np.linalg.pinv(x.T @ x)
    beta = inverse @ x.T @ y.to_numpy()
    left = y.to_numpy() - x @ beta
    spread = np.sqrt(np.diag(inverse @ ((x * left[:, None] ** 2).T @ x) @ inverse))
    i = list(m).index(f"bids_{MANY}")
    b, half = beta[i], 1.959964 * spread[i]
    return {"change": math.exp(b) - 1, "by_kind": bool(kinds.nunique() > 1), "from": math.exp(b - half) - 1, "to": math.exp(b + half) - 1}


def line_items(rows, jobs):
    """One row per item per job: the estimate, the winner's price and the typical price, for jobs whose estimate adds up."""
    unsure = set(rows.opening_id[has_flag(rows, UNSURE_ESTIMATE)])
    use = rows[(rows.counts_in_total == "True") & (rows.estimate_unit_price > 0) & ~has_flag(rows, NOT_AN_ESTIMATE)
               & ~rows.opening_id.isin(unsure) & rows.opening_id.isin(jobs.index)]
    who = use.bidder.where(use.joint_bid != "True", "joint " + use["rank"])
    use = use.assign(who=who, estimate=use.estimate_unit_price * use.quantity.where(use.price_covers == "one unit", 1.0))
    if len(use) == 0:
        return use, 0
    use = use[(use.joint_bid != "True") | (use.bidder == use.groupby(["opening_id", "who"]).bidder.transform("first"))]
    names = ["opening_id", "item", "item_name", "unit"]
    each = use.groupby([*names, "who"], sort=False).agg(estimate=("estimate", "sum"), amount=("amount", "sum"), total=("bid_total", "first")).reset_index()
    each["winner"] = each.total == each.opening_id.map(jobs.low)
    lines = each.groupby(names).agg(estimate=("estimate", "median"), typical=("amount", "median")).reset_index()
    won = each[each.winner].drop_duplicates(names)
    return lines.merge(won[[*names, "amount"]].rename(columns={"amount": "low"}), on=names), len(unsure & set(jobs.index))


def short(name):
    """An item's name, cut off only if it can't fit on a phone's line. The page shows the whole name on tap and in the table."""
    return name if len(name) <= PHONE_LINE else name[:PHONE_LINE - 1].rstrip() + "…"


def item_ranking(state, lines):
    g = lines.groupby(["item", "item_name", "unit"]).agg(jobs=("opening_id", "nunique"), estimate=("estimate", "sum"),
                                                         low=("low", "sum"), typical=("typical", "sum")).reset_index()
    g = g[g.jobs >= MIN_ITEM_JOBS]
    g = g.assign(miss=g.low - g.estimate, low_rate=g.low / g.estimate - 1, typical_rate=g.typical / g.estimate - 1)
    plain = lambda r: state.plain_names.get(r["item"] or r["item_name"], r["item_name"])      # for the page only; item_name stays the state's own
    pick = lambda d: [{"name": plain(r), "short_name": short(plain(r))} | {k: r[k] for k in ("item", "item_name", "unit", "jobs", "estimate", "miss", "low_rate", "typical_rate")}
                      for r in d.head(TOP_ITEMS).to_dict("records")]
    return {"items": len(g), "under": pick(g[g.miss < 0].sort_values("miss")), "over": pick(g[g.miss > 0].sort_values("miss", ascending=False))}


def painting(state, lines, jobs):
    """Bridge painting against the estimate, and how its spread compares with other kinds of work."""
    kind = lines.item.str.split("-").str[0]
    name = kind.where(~kind.isin(state.painting), "painting")
    each = lines.groupby([lines.opening_id, name.rename("kind")])[["estimate", "low"]].sum().reset_index()
    each["ratio"] = each.low / each.estimate - 1
    paint = each[each.kind == "painting"]
    if len(paint) < MIN_ITEM_JOBS:
        return {"enough": False, "jobs": len(paint)}
    q = each.groupby("kind").ratio.quantile([.25, .5, .75]).unstack()
    q = q[each.groupby("kind").size() >= MIN_ITEM_JOBS]
    spread = q[.75] - q[.25]
    here = jobs.loc[paint.opening_id]
    other = jobs[~jobs.index.isin(paint.opening_id)]
    return {"enough": True, "jobs": len(paint), "from": q[.25]["painting"], "median": q[.5]["painting"], "to": q[.75]["painting"],
            "bids": float(here.bids.median()), "other_bids": float(other.bids.median()), "one_bid": int((here.bids == 1).sum()),
            "share": float((paint.set_index("opening_id").estimate / here.estimate).median()), "kinds": len(q),
            "wider": int((spread > spread["painting"]).sum()), "typical_spread": float(spread.median()), "spread": spread["painting"]}


def estimate_summary(state, rows, bids, jobs):
    """Everything that needs an engineer's estimate, or None if the state doesn't publish enough of them."""
    have = jobs[jobs.estimate > 1].copy()
    if len(have) < MIN_JOBS:
        return None
    against = pd.DataFrame({"low": have.low / have.estimate - 1, "typical": have.typical / have.estimate - 1})
    k = have.bids.clip(upper=MANY)
    chance = chance_curve(bids, have) if (have.standing >= MANY).sum() >= MIN_ITEM_JOBS else [[None] * MANY] * 3
    points = [{"bids": int(n), "jobs": len(g), "lowest": g.low.median(), "typical": g.typical.median(), "chance": chance[0][n - 1],
               "chance_from": chance[1][n - 1], "chance_to": chance[2][n - 1]}
              for n, g in against.groupby(k) if len(g) >= MIN_ITEM_JOBS]
    out = {"jobs": len(have), "lowest": against.low.median(), "typical": against.typical.median(), "bidders": points,
           "adjusted": None, "items": None, "painting": None}
    lines, unsure = line_items(rows, have)
    if len(lines):
        money = lines.assign(kind=lines.item.str.split("-").str[0]).groupby(["opening_id", "kind"]).estimate.sum().reset_index()
        have["kind"] = money.sort_values("estimate", kind="stable").drop_duplicates("opening_id", keep="last").set_index("opening_id").kind
        out["items"] = item_ranking(state, lines) | {"jobs": lines.opening_id.nunique(), "unsure": unsure}
        out["painting"] = painting(state, lines, have) if state.painting else None
    ready = have.assign(kind=have.get("kind", pd.Series("", have.index)).fillna("unknown"))
    if len(ready) >= MIN_ADJUST and min((k == REFERENCE).sum(), (k == MANY).sum()) >= MIN_ITEM_JOBS:
        out["adjusted"] = {"lowest": adjusted(ready, "low"), "typical": adjusted(ready, "typical")}
    return out


# ---- the output file ----

def check_results(state):
    result = json.loads((CHECKS / state.file / "checks.json").read_text())
    counts = Counter(c["status"] for c in result["checks"])
    return {"load": result["load"], "total": len(result["checks"]), "failed": counts["FAIL"],
            "checks": [{k: c[k] for k in ("name", "status", "detail")} for c in result["checks"]]}


def downloaded(state):
    dates = [x["downloaded_at"][:10] for x in map(json.loads, MANIFEST.read_text().splitlines()) if x["file"].startswith(state.file + "/")]
    return max(dates)


def one_state(state, wide, alone=None):
    """(facts about the state, {group: summary}, {group: estimate summary}, [groups with too few jobs])"""
    rows = prepare(state, wide)
    bids = bids_of(rows)
    jobs = jobs_of(bids)
    stood = rows[~rows.rejected]
    outside, outside_jobs = rejected_outside(state, alone, jobs)
    doubt = doubtful(stood)
    groups, estimates, waiting = {}, {}, []
    for group in state.groups:
        mine = jobs[jobs.work == group.work]
        if (mine.standing >= 2).sum() < MIN_JOBS:
            waiting.append({"label": group.label, "jobs": int((mine.standing >= 2).sum())})
            continue
        groups[group.key] = group_summary(group, state, mine, doubt)
        found = estimate_summary(state, stood[stood.work == group.work], bids[(bids.work == group.work) & ~bids.rejected], mine)
        if found:
            estimates[group.key] = found
    facts = {"name": state.name, "agency": state.agency, "first_day": jobs.opened.min(), "last_day": jobs.opened.max(),
             "since": state.since, "why_since": state.why_since, "leave_out": [{"contract": k, "why": v} for k, v in state.leave_out.items()],
             "estimates": int((jobs.estimate > 1).sum()), "bids": len(bids) + outside, "rejected": int(bids.rejected.sum()) + outside,
             "all_rejected": rows.opening_id.nunique() - len(jobs) + outside_jobs,
             "examples": real_jobs(state, jobs, doubt),
             "point_out": [{"text": text, "jobs": int(rows.opening_id[has_flag(rows, {flag})].nunique())} for flag, text in state.point_out.items()]}
    return facts, groups, estimates, waiting


def compute(states=STATES, read=read_state, results=check_results, when=downloaded, alone=read_totals_only):
    summary = {"meta": {"raise": RAISE, "margin": MARGIN, "step": STEP, "top": TOP, "min_jobs": MIN_JOBS, "min_item_jobs": MIN_ITEM_JOBS,
                        "many": MANY, "pictured": PICTURED, "price": PRICE, "reference": REFERENCE, "top_items": TOP_ITEMS, "draws": DRAWS, "confidence": 0.95},
               "states": {}, "groups": {}, "estimates": {}, "examples": [], "waiting": []}
    for state in states:
        facts, groups, estimates, waiting = one_state(state, read(state), alone(state))
        summary["examples"] += facts.pop("examples")
        summary["states"][state.key] = facts | {"downloaded": when(state)} | results(state)
        summary["groups"] |= groups
        summary["estimates"] |= estimates
        summary["waiting"] += waiting
    summary["forecast"] = forecasts(summary["groups"])
    summary["meta"] |= {"jobs": sum(g["jobs"] for g in summary["groups"].values()), "bids": sum(g["bids"] for g in summary["groups"].values()),
                        "first_day": min(s["first_day"] for s in summary["states"].values()),
                        "last_day": max(s["last_day"] for s in summary["states"].values())}
    summary = rounded(summary)
    summary["finding"] = fill_plain(finding(summary), {"pricing": summary})         # for the home page
    return summary


def main():
    try:
        summary = compute()
    except LayoutError as e:
        sys.exit(f"FAILED, nothing written: {e}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}: {', '.join(g['label'] for g in summary['groups'].values())}")


if __name__ == "__main__":
    main()
