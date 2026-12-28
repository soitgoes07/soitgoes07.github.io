"""Sentences for the pricing page. Every figure is a slot, and every comparison word is chosen here from the values, using
the thresholds below. States come from the data, so a new one joins these sentences without a change here."""

CLOSE = 0.03                # within three points of the estimate counts as close to it
SAME = 0.01                 # results within one point count as about the same
STEADY = 0.05               # shares within five points across job sizes count as steady
BIG_MISS = 0.10             # an item's estimate counts as off if winners and typical bids both miss it by this much
MANY_STATES = 3             # with more states than this, sentences give a range instead of a list
RAISE = "{{pricing:meta.raise|pct0}}"
MARGIN = "{{pricing:meta.margin|pct0}}"
MANY = "{{pricing:meta.many|count}}"


def slot(path, fmt):
    return f"{{{{pricing:{path}|{fmt}}}}}"


def at(s, increase):
    return round(increase / s["meta"]["step"])


def in_list(parts):
    return parts[0] if len(parts) == 1 else f"{parts[0]} and {parts[1]}" if len(parts) == 2 else ", ".join(parts[:-1]) + f" and {parts[-1]}"


def leads(s):
    """The first group of each state, in the page's order."""
    out = {}
    for key, g in s["groups"].items():
        out.setdefault(g["state"], key)
    return list(out.values())


def side(value, path, fmt="fall1"):
    """'13.0% under', '3.6% over' or 'level with'."""
    if round(value, 3) == 0:
        return "level with"
    return f"{slot(path, fmt)} {'under' if value < 0 else 'over'}"


def raised(s):
    return at(s, s["meta"]["raise"])


def finding(s):
    keys, i = leads(s), raised(s)
    lost = lambda k: slot(f"groups.{k}.curve.{i}.lost", "pct0")
    label = lambda k: s["groups"][k]["label"]
    start = f"A winner who had bid {RAISE} higher would have lost"
    if not keys:
        return "No state has enough jobs yet."
    if len(keys) == 1:
        return f"{start} {lost(keys[0])} of those jobs in {label(keys[0])}."
    if len(keys) <= MANY_STATES:
        first = f"{start} {lost(keys[0])} of those jobs in {label(keys[0])}"
        rest = [f"{lost(k)} in {label(k)}" for k in keys[1:]]
        return f"{first}, and {rest[0]}." if len(rest) == 1 else f"{in_list([first, *rest])}."
    ranked = sorted(keys, key=lambda k: s["groups"][k]["curve"][i]["lost"])
    return (f"{start} between {lost(ranked[0])} ({label(ranked[0])}) and {lost(ranked[-1])} ({label(ranked[-1])}) of those "
            "jobs, depending on the state.")


def break_even_sentence(s):
    i = raised(s)
    keys = [k for k in leads(s) if s["groups"][k]["curve"][i]["break_even"] is not None]
    if not keys:
        return f"None of the winners would have lost a job at {RAISE} more."
    parts = [f"{slot(f'groups.{k}.curve.{i}.break_even', 'pct1')} of the price in {s['groups'][k]['label']}" for k in keys]
    return f"A {RAISE} raise pays off only for a bidder whose profit is below {in_list(parts)}."


# ---- the opening ----

def jobs_opened_sentence(s):
    """When the example jobs' bids were opened, and what was done to them."""
    jobs = s["examples"]
    same = len({(j["state"], j["opened"]) for j in jobs}) == 1
    start = f"{jobs[0]['state']} opened the bids for each of these on {slot('examples.0.opened', 'date')}. " if same else ""
    return f"{start}I added {RAISE} to the winner's price and left everyone else's alone."


def real_jobs_sentence(s):
    parts = []
    for i, j in enumerate(s["examples"]):
        start = f"In {j['place']}, "
        if j["wins"]:
            parts.append(f"{start}they'd still have won, with {slot(f'examples.{i}.extra', 'dollars0')} more for the same work.")
        elif j["over"] > 0:
            parts.append(f"{start}the higher price would have been {slot(f'examples.{i}.over', 'dollars0')} above the next bid, so the winner would have lost the job.")
        else:
            parts.append(f"{start}the higher price would only have matched the next bid, so I count the job as lost.")
    return " ".join(sorted(parts, key=lambda p: "still have won" in p))


def bids_sentence(s):
    return (f"I kept every job where the winner had competition, which gave me {slot('meta.bids', 'count')} public bids from "
            f"{in_list([v['name'] for v in s['states'].values()])}.")


def pictured_sentence(s):
    k = leads(s)[0]
    return (f"Picture a contractor who wins {slot('meta.pictured', 'count')} jobs in {s['groups'][k]['label']}, each worth {slot('meta.price', 'million0')}. "
            f"After a {RAISE} raise, they'd keep about {slot(f'groups.{k}.pictured.kept', 'count')} of them.")


def pictured_result(change):
    return "About the same" if abs(change) < SAME / 2 else "more" if change > 0 else "less"


def balance_sentence(s):
    """Why the same raise can help one contractor and hurt another."""
    k = leads(s)[0]
    g, i = s["groups"][k], raised(s)
    p = f"groups.{k}.pictured"
    thin, thick = (pictured_result(g["pictured"][x]["change"]) for x in ("thin", "thick"))
    if g["curve"][i]["break_even"] is None:
        return "None of the jobs would have been lost, so the raise pays off at any profit."
    point = f"It balances out when profit is {slot(f'groups.{k}.curve.{i}.break_even', 'pct1')} of the price."
    if (thin, thick) != ("more", "less"):
        return f"What matters is how the extra on each job compares with the profit on the jobs that are lost. {point}"
    return (f"The contractor with the thinner profit comes out ahead, because the raise is a big step up from {slot(f'{p}.thin.each', 'dollars0')} a job. "
            f"The other was already making {slot(f'{p}.thick.each', 'dollars0')} a job, so losing about {slot(f'{p}.lost', 'count')} of them hurts more. {point}")


# ---- forecasting ----

def forecast_sentence(s):
    f = s["forecast"]
    if not f["count"]:
        return "No group has enough jobs in back-to-back years to test this yet."
    return (f"I could test that {slot('forecast.count', 'count')} times. The forecast of how many jobs a winner would keep at {RAISE} more was usually off by "
            f"about {slot('forecast.usual', 'points1')} percentage points, and {slot('forecast.largest', 'points1')} at the most.")


def forecast_missing(s):
    """The groups that couldn't be tested."""
    tested = {t["group"] for t in s["forecast"]["tries"]}
    gone = [g["label"] for k, g in s["groups"].items() if k not in tested]
    return f"A year counts only if it has at least {slot('meta.min_jobs', 'count')} jobs" + (f", so I couldn't test {in_list(gone)}." if gone else ".")


def example_sentence(s):
    keys = list(s["groups"])
    up = [s["groups"][k]["label"] for k in keys if s["groups"][k]["example"] > SAME / 2]
    down = [s["groups"][k]["label"] for k in keys if s["groups"][k]["example"] < -SAME / 2]
    flat = [g["label"] for g in s["groups"].values() if g["label"] not in up + down]
    parts = ([f"raises total profit in {in_list(up)}"] if up else []) + ([f"lowers it in {in_list(down)}" if up else f"lowers total profit in {in_list(down)}"] if down else [])
    if flat:
        parts.append(f"makes little difference in {in_list(flat)}")
    return f"At a profit of {MARGIN} of the price, bidding {RAISE} more {', '.join(parts[:-1]) + ' and ' if parts[1:] else ''}{parts[-1]}."


def size_sentence(s):
    small, big = [], []
    for k, g in s["groups"].items():
        z = g["slices"]["size"]
        move = z["largest"]["kept"] - z["smallest"]["kept"]
        if abs(move) >= STEADY:
            text = (f"{g['label']} ({slot(f'groups.{k}.slices.size.largest.kept', 'pct0')} kept on the largest third of jobs, "
                    f"{slot(f'groups.{k}.slices.size.smallest.kept', 'pct0')} on the smallest)")
            (big if move < 0 else small).append(text)
    if not small and not big:
        return "The result is steady across job sizes."
    say = lambda which, items: f"The {which} jobs are the most sensitive to price in {in_list(items)}."
    return " ".join(([say("largest", big)] if big else []) + ([say("smallest", small)] if small else []))


def doubtful_sentence(s):
    i, moved = raised(s), []
    for k, g in s["groups"].items():
        if abs(g["without_doubtful"]["kept"] - g["curve"][i]["kept"]) >= SAME:
            moved.append(f"{g['label']}, from {slot(f'groups.{k}.curve.{i}.kept', 'pct1')} to {slot(f'groups.{k}.without_doubtful.kept', 'pct1')}")
    out = "Without the jobs that have a known problem, such as a bid that doesn't add up, the share of wins kept "
    return out + (f"changes in {in_list(moved)}." if moved else "moves by less than a point in every group.")


def gap_sentence(s):
    keys = sorted(s["groups"], key=lambda k: s["groups"][k]["gap"]["median"])
    parts = [f"{slot(f'groups.{k}.gap.median', 'pct1')} in {s['groups'][k]['label']}" for k in keys]
    if len(keys) > MANY_STATES + 1:
        parts = [parts[0], parts[-1]]
        return f"The usual (median) gap runs from {parts[0]} to {parts[1]}."
    return f"The usual (median) gap is {in_list(parts)}."


def dollars_sentence(s):
    lead = leads(s)[0]
    g = f"groups.{lead}.gap"
    return (f"Added up over {slot(f'groups.{lead}.jobs', 'count')} jobs, winners in {s['groups'][lead]['label']} bid {slot(f'{g}.dollars', 'big')} "
            f"less than the runners-up, or {slot(f'{g}.rate', 'pct1')} of what they bid.")


# ---- against the engineer's estimate ----

def no_estimate_sentence(s):
    with_estimate = {s["groups"][k]["state"] for k in s["estimates"]}
    without = [v["name"] for k, v in s["states"].items() if k not in with_estimate and any(g["state"] == k for g in s["groups"].values())]
    none = all(v["estimates"] == 0 for v in s["states"].values() if v["name"] in without)
    return "" if not without else (f"This part leaves out {in_list(without)}, because the bid records I used "
                                   f"{'have no engineer' if none else 'have too few engineer'}'s estimate{'' if none else 's'}.")


def ends(e):
    """Positions of the first point with competition and the last."""
    first = next(i for i, p in enumerate(e["bidders"]) if p["bids"] >= 2)
    return first, len(e["bidders"]) - 1


def bidders_text(s, k, i):
    last = s["estimates"][k]["bidders"][i]["bids"] == s["meta"]["many"]
    return slot(f"estimates.{k}.bidders.{i}.bids", "count") + (" or more" if last else "")


def bidders_sentence(s, k):
    e, ref = s["estimates"][k], f"estimates.{k}.bidders"
    a, b = ends(e)
    p, q = e["bidders"][a], e["bidders"][b]
    say = lambda field: (f"{side(p[field], f'{ref}.{a}.{field}')} the estimate with {bidders_text(s, k, a)} bidders",
                         f"{side(q[field], f'{ref}.{b}.{field}')} with {bidders_text(s, k, b)}")
    low, typical = say("lowest"), say("typical")
    fall, mid = p["lowest"] - q["lowest"], p["typical"] - q["typical"]
    if fall <= SAME:
        return f"In {s['groups'][k]['label']}, more bidders don't come with a lower winning bid: it's usually {low[0]} and {low[1]}."
    word = "barely moves" if abs(mid) < 0.2 * fall else "moves much less" if abs(mid) < 0.5 * fall else "moves less" if abs(mid) < fall else "moves as much"
    return (f"In {s['groups'][k]['label']}, the lowest bid is usually {low[0]}, and {low[1]}. The typical (median) bid {word}: "
            f"it's {typical[0]}, and {typical[1]}.")


def chance_share(e):
    a, b = ends(e)
    p, q = e["bidders"][a], e["bidders"][b]
    if p["chance"] is None or p["lowest"] - q["lowest"] <= SAME:
        return None
    return (p["chance"] - q["chance"]) / (p["lowest"] - q["lowest"])


def chance_sentence(s, k):
    e, ref = s["estimates"][k], f"estimates.{k}.bidders"
    share = chance_share(e)
    if e["bidders"][ends(e)[1]]["chance"] is None:
        return f"There's no line for bids drawn at random, because too few jobs in {s['groups'][k]['label']} had {MANY} or more bidders to draw from."
    if share is None:
        return ""
    a, b = ends(e)
    word = "nearly all" if share >= 0.9 else "most" if share >= 0.6 else "about half" if share >= 0.4 else "less than half"
    return (f"The lowest of many bids is lower than the lowest of a few by chance alone. To see how much that explains, I drew bids at random "
            f"from jobs with {MANY} or more bidders. The lowest of {slot(f'{ref}.{a}.bids', 'count')} was usually "
            f"{side(e['bidders'][a]['chance'], f'{ref}.{a}.chance')} the estimate, and the lowest of {MANY} was "
            f"{side(e['bidders'][b]['chance'], f'{ref}.{b}.chance')}. That's {word} of the real drop.")


def adjusted_sentence(s, k):
    a = s["estimates"][k]["adjusted"]
    if not a:
        return ""

    def part(field, name):
        v, ref = a[field], f"estimates.{k}.adjusted.{field}"
        if v["from"] < 0 < v["to"]:
            return f"the {name} bid shows no clear difference"
        low, high = ("to", "from") if v["change"] < 0 else ("from", "to")
        return (f"the {name} bid is {slot(f'{ref}.change', 'fall1')} {'lower' if v['change'] < 0 else 'higher'} ({slot('meta.confidence', 'pct0')} range "
                f"{slot(f'{ref}.{low}', 'fall1')} to {slot(f'{ref}.{high}', 'fall1')})")
    alike = "size, work, place and date" if a["lowest"]["by_kind"] else "size, place and date"
    return (f"Comparing jobs of similar {alike}, with {MANY} or more bidders instead of {slot('meta.reference', 'count')}, "
            f"{part('lowest', 'lowest')} and {part('typical', 'typical')}. That's a link, not proof that more bidders cause lower prices.")


def estimate_sentence(s, k):
    e, ref, label = s["estimates"][k], f"estimates.{k}", s["groups"][k]["label"]
    typical, low = side(e["typical"], f"{ref}.typical"), side(e["lowest"], f"{ref}.lowest")
    if abs(e["typical"]) < CLOSE <= abs(e["lowest"]):
        return f"In {label}, the engineer's estimate is a good guide to the typical bid, which is usually {typical} it. It isn't a guide to the winning bid, which is usually {low}."
    if abs(e["typical"]) < CLOSE:
        return f"In {label}, the engineer's estimate is close to both the typical bid, usually {typical} it, and the winning bid, usually {low}."
    return f"In {label}, the engineer's estimate is off for the typical bid, usually {typical} it. The winning bid is usually {low}."


def agree(item):
    """Whether the typical bid misses the estimate the same way as the winners, and by a lot."""
    return item["low_rate"] * item["typical_rate"] > 0 and min(abs(item["low_rate"]), abs(item["typical_rate"])) >= BIG_MISS


def items_sentence(s, k):
    items = s["estimates"][k]["items"]
    if not items or not items["under"]:
        return ""
    top, ref = items["under"][0], f"estimates.{k}.items.under.0"
    text = (f"The largest gap in dollars is {slot(f'{ref}.name', 'text')}, where winners were {slot(f'{ref}.miss', 'size')} under "
            f"the estimate in total, or {slot(f'{ref}.low_rate', 'fall1')}. ")
    text += ("The typical bid was well under too, so the estimate itself looks high." if agree(top) else
             f"The typical bid was {side(top['typical_rate'], f'{ref}.typical_rate')} it, so that gap is mostly about how winners price, not a bad estimate.")
    off = [(kind, i, x) for kind in ("under", "over") for i, x in enumerate(items[kind]) if agree(x) and x is not top]
    if off:
        names = [f"{slot(f'estimates.{k}.items.{kind}.{i}.name', 'text')} (typical bid {side(x['typical_rate'], f'estimates.{k}.items.{kind}.{i}.typical_rate')})"
                 for kind, i, x in off]
        text += f" Where winners and typical bids both miss by a lot, the estimate is the likelier problem: {in_list(names)}."
    return text


def whole_job_sentence(s, k):
    """For a state whose estimate can't be split into items."""
    return f"{s['groups'][k]['label']} publishes its estimate only for the whole job, so its records can't show which items the estimate misses."


def painting_sentence(s, k):
    p, ref, label = s["estimates"][k]["painting"], f"estimates.{k}.painting", s["groups"][k]["label"]
    if s["estimates"][k]["items"] is None:
        return f"I can't compare bridge painting with the estimate in {label}, because the state publishes its estimate only for the whole job."
    if p is None:
        return f"I find bridge painting by the state's item code, never by searching names, and I don't have a code for it in {label}."
    if not p["enough"]:
        return f"{label} has only {slot(f'{ref}.jobs', 'count')} jobs with bridge painting and a usable estimate, too few to judge."
    more = p["spread"] > p["typical_spread"]
    text = (f"{slot(f'{ref}.jobs', 'count')} jobs in {label} included cleaning and painting steel bridges. For the middle half of them, the winner's painting "
            f"price ran from {side(p['from'], f'{ref}.from')} to {side(p['to'], f'{ref}.to')} the estimate, a {'wider' if more else 'narrower'} "
            f"spread than most kinds of work. Of {slot(f'{ref}.kinds', 'count')} kinds, {slot(f'{ref}.wider', 'count')} vary more.")
    crowd = "more than the" if p["bids"] > p["other_bids"] else "fewer than the" if p["bids"] < p["other_bids"] else "the same as the"
    text += f" These jobs usually drew {slot(f'{ref}.bids', 'whole')} bidders, {crowd} {slot(f'{ref}.other_bids', 'whole')} on other jobs"
    text += ", and none had a single bidder." if p["one_bid"] == 0 else f", and {slot(f'{ref}.one_bid', 'count')} had a single bidder."
    if p["share"] < 0.25:
        text += f" Painting is usually a small part of the job: {slot(f'{ref}.share', 'pct0')} of the estimate."
    return text


# ---- checks ----

def failures_sentence(s):
    parts = [f"{slot(f'states.{k}.failed', 'count')} of {slot(f'states.{k}.total', 'count')} for {v['name']}" for k, v in s["states"].items()]
    return f"Automatic checks that fail today: {in_list(parts)}."


def rejected_sentence(s):
    """How many bids were rejected, for the states that say so."""
    say = {k: v for k, v in s["states"].items() if v["rejected"]}
    if not say:
        return "None of these states' records mark rejected bids."
    parts = [f"{slot(f'states.{k}.rejected', 'count')} of {slot(f'states.{k}.bids', 'count')} bids in {v['name']}" for k, v in say.items()]
    silent = [v["name"] for k, v in s["states"].items() if k not in say]
    every = [f"{slot(f'states.{k}.all_rejected', 'count')} in {v['name']}" for k, v in say.items() if v["all_rejected"]]
    return (f"The records mark {in_list(parts)} as rejected. Each still counts as a bidder, because the price was offered, but it can't win or set a gap. "
            + (f"Jobs where every bid was rejected have no winner, so they're left out: {in_list(every)}. " if every else "")
            + (f"The records I used for {in_list(silent)} don't mark rejected bids." if silent else ""))


def waiting_sentence(s):
    if not s["waiting"]:
        return ""
    parts = [f"{w['label']} ({slot(f'waiting.{i}.jobs', 'count')} jobs)" for i, w in enumerate(s["waiting"])]
    return f"Not shown yet, because there are fewer than {slot('meta.min_jobs', 'count')} jobs with competition: {in_list(parts)}."
