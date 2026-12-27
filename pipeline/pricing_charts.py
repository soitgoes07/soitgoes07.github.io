"""Draws the pricing page's charts as static SVG, at a phone and a desktop size.

Every chart loops over the groups it's given, so a new state adds a line or a row. A line or bar takes its state's color from
the stylesheet (class state-<key>). A second group in a state has a dashed line. site/pricing.js adds the calculator and the
curve's details; site/change-orders.js shows the bars' labels on hover, tap or focus.
"""
import math
from html import escape

from pipeline.change_order_charts import BAR, HEAD, ROW, WIDTH, bar, columns, row_top, svg, svg_slots, table_rows, target
from pipeline.charts import MINUS, PHONE, WIDE, n
from pipeline.slots import fill_plain

CURVE = {"left": 40, "right": 12, "top": 10, "bottom": 44}


def look(s, key):
    """The color and dash classes for a group."""
    return f"state-{s['groups'][key]['state']}" + (" dashed" if s["groups"][key]["dashed"] else "")


def frame(size, height):
    m = CURVE
    return {"left": m["left"], "top": m["top"], "w": WIDTH[size] - m["left"] - m["right"], "h": height - m["top"] - m["bottom"], "height": height}


def percent(v):
    return f"{round(100 * v)}%".replace("-", MINUS)


def grid(f, across, down, x, y, names=percent):
    out = "".join(f'<line class="rule" x1="{f["left"]}" x2="{n(f["left"] + f["w"])}" y1="{n(y(v))}" y2="{n(y(v))}"/>'
                  f'<text class="tick" x="{f["left"] - 6}" y="{n(y(v) + 4)}" text-anchor="end">{percent(v)}</text>' for v in down)
    return out + "".join(f'<text class="tick" x="{n(x(v))}" y="{n(f["top"] + f["h"] + 18)}" text-anchor="middle">{names(v)}</text>' for v in across)


def path(css, points):
    return f'<path class="line {css}" d="M' + "L".join(f"{n(a)} {n(b)}" for a, b in points) + '"/>'


def axis_title(f, text):
    return f'<text class="axis" x="{n(f["left"] + f["w"] / 2)}" y="{f["height"] - 6}" text-anchor="middle">{text}</text>'


def curves(size, out):
    """Share of wins kept at each price increase, one line per group. The upright line marks the calculator's increase."""
    s = out["pricing"]
    f = frame(size, 300 if size == PHONE else 380)
    top = s["meta"]["top"]
    x, y = lambda v: f["left"] + f["w"] * v / top, lambda v: f["top"] + f["h"] * (1 - v)
    body = grid(f, [top * i / 3 for i in range(4)], [i / 4 for i in range(5)], x, y)
    body += axis_title(f, "Price increase")
    for key, g in s["groups"].items():
        body += path(look(s, key), [(x(p["increase"]), y(p["kept"])) for p in g["curve"]])
    mark = x(s["meta"]["raise"])
    body += f'<line class="marker" x1="{n(mark)}" x2="{n(mark)}" y1="{f["top"]}" y2="{n(f["top"] + f["h"])}"/>'
    return (f'<svg class="curves {size}" viewBox="0 0 {WIDTH[size]} {f["height"]}" role="img" aria-label="Share of wins kept at each price increase" '
            f'data-left="{f["left"]}" data-width="{f["w"]}">{body}</svg>')


def gaps(size, out):
    """The middle half of gaps to the second bid, with the median marked, as a table: name, median, bar."""
    groups, body = out["pricing"]["groups"], ""
    high = 0.05 * math.ceil(max(g["gap"]["to"] for g in groups.values()) / 0.05)
    end, left, plot = columns(size, max(len(g["label"]) for g in groups.values()), 76 if size == WIDE else 50)
    x, bottom = lambda v: left + plot * v / high, HEAD + ROW[size] * len(groups)
    body += table_rows(size, end, left, ("Jobs", "Usual gap", "Middle half of jobs"),
                       [(escape(g["label"], quote=False), svg_slots(f"{{{{pricing:groups.{key}.gap.median|pct1}}}}", out)) for key, g in groups.items()])
    steps = round(high / 0.05)
    for i in range(0, steps + 1, 1 if steps <= 6 and size == WIDE else 2):
        body += f'<text class="tick" x="{n(x(i * 0.05))}" y="{bottom + 18}" text-anchor="middle">{percent(i * 0.05)}</text>'
    for i, (key, g) in enumerate(groups.items()):
        ref, q, top = f"pricing:groups.{key}.gap", g["gap"], row_top(size, i)
        label = fill_plain(f"{{{{{ref}.median|pct1}}}}: usual gap in {g['label']}. The middle half of jobs run from {{{{{ref}.from|pct1}}}} to {{{{{ref}.to|pct1}}}}", out)
        a, b = x(q["from"]), x(q["to"])
        shape = bar(f"range {look(out['pricing'], key)}", a, top, b - a, True, True)
        shape += f'<line class="median" x1="{n(x(q["median"]))}" x2="{n(x(q["median"]))}" y1="{top - 4}" y2="{top + 4 + BAR}"/>'
        body += target(shape, label, a, top, b - a)
    return svg("bars", size, bottom + 26, "Gap between the lowest and second-lowest bid", body)


SERIES = [("lowest", "low", "Lowest bid"), ("typical", "typical", "Typical (median) bid"), ("chance", "chance", "Lowest of bids drawn at random")]


def bidders(size, key, out):
    """The lowest, typical and randomly drawn lowest bid against the estimate, by number of bidders."""
    s = out["pricing"]
    points = [(i, p) for i, p in enumerate(s["estimates"][key]["bidders"]) if p["bids"] >= 2]
    f = frame(size, 300 if size == PHONE else 360)
    values = [p[c] for _, p in points for c, _, _ in SERIES if p[c] is not None] + [0]
    low, high = 0.1 * math.floor(min(values) * 10), 0.1 * math.ceil(max(values) * 10)
    first, last = points[0][1]["bids"], points[-1][1]["bids"]
    x = lambda v: f["left"] + 14 + (f["w"] - 28) * (v - first) / max(last - first, 1)
    y = lambda v: f["top"] + f["h"] * (high - v) / (high - low)
    many = s["meta"]["many"]
    body = grid(f, [p["bids"] for _, p in points], [low + 0.1 * i for i in range(round((high - low) / 0.1) + 1)], x, y, lambda v: f"{v}+" if v == many else str(v))
    body += f'<line class="zero" x1="{f["left"]}" x2="{n(f["left"] + f["w"])}" y1="{n(y(0))}" y2="{n(y(0))}"/>' + axis_title(f, "Number of bidders")
    shown = [(c, css, name) for c, css, name in SERIES if all(p[c] is not None for _, p in points)]
    for column, css, _ in shown:
        body += path(f"series-{css}", [(x(p["bids"]), y(p[column])) for _, p in points])
    for column, css, name in shown:
        for i, p in points:
            ref = f"pricing:estimates.{key}.bidders.{i}"
            count = f"{{{{{ref}.bids|count}}}}" + (" or more" if p["bids"] == many else "")
            tail = "" if column == "chance" else f", {{{{{ref}.jobs|count}}}} jobs"
            label = fill_plain(f"{{{{{ref}.{column}|plus_pct1}}}}: {name.lower()} against the estimate, {count} bidders{tail}", out)
            a, b = x(p["bids"]), y(p[column])
            body += (f'<g class="hit" tabindex="0" role="img" aria-label="{escape(label)}"><circle class="bar series-{css}" cx="{n(a)}" cy="{n(b)}" r="4.5"/>'
                     f'<rect x="{n(a - 12)}" y="{n(b - 12)}" width="24" height="24"/></g>')
    return svg("bars points", size, f["height"], "Bids against the engineer's estimate, by number of bidders", body)


def items(size, key, out):
    """The items with the largest gaps in dollars between the winners' prices and the estimate, on both sides.
    On a phone the dollar figure sits beside its bar, across the zero line, so the name has the whole line."""
    found, wide, body = out["pricing"]["estimates"][key]["items"], size == WIDE, ""
    rows = [(kind, i, x) for kind in ("under", "over") for i, x in enumerate(found[kind])]
    low, high = min([x["miss"] for _, _, x in rows] + [0]), max([x["miss"] for _, _, x in rows] + [0])
    end, left, plot = columns(size, max((len(x["name"]) for _, _, x in rows), default=0), 84) if wide else (0, 1, WIDTH[size] - 2)
    px, bottom = lambda v: left + plot * (v - low) / (high - low), HEAD + ROW[size] * len(rows) if wide else 62 * len(rows)
    zero = px(0)
    if wide:
        body += table_rows(size, end, left, ("Item", "Difference", "Below or above the estimate"),
                           [tuple(svg_slots(f"{{{{pricing:estimates.{key}.items.{kind}.{j}.{field}}}}}", out) for field in ("name|text", "miss|plus_million")) for kind, j, _ in rows])
        body += f'<line class="zero" x1="{n(zero)}" x2="{n(zero)}" y1="{HEAD}" y2="{bottom}"/>'
    for i, (kind, j, item) in enumerate(rows):
        ref, top = f"pricing:estimates.{key}.items.{kind}.{j}", row_top(size, i) if wide else i * 62 + 28
        if not wide:
            value = svg_slots(f"{{{{{ref}.miss|plus_million}}}}", out)
            body += f'<line class="zero" x1="{n(zero)}" x2="{n(zero)}" y1="{top - 4}" y2="{top + 28}"/>'
            x, anchor = (zero + 8, "start") if kind == "under" else (zero - 8, "end")
            body += (f'<text class="name" x="0" y="{top - 10}">{svg_slots(f"{{{{{ref}.short_name|text}}}}", out)}</text>'
                     f'<text class="value" x="{n(x)}" y="{top + 17}" text-anchor="{anchor}">{value}</text>')
        a, b = sorted((zero, px(item["miss"])))
        label = fill_plain(f"{{{{{ref}.miss|big}}}}: {{{{{ref}.name|text}}}}, winners' prices against the estimate ({{{{{ref}.low_rate|plus_pct1}}}}). "
                           f"The typical bid was {{{{{ref}.typical_rate|plus_pct1}}}}, over {{{{{ref}.jobs|count}}}} jobs", out)
        body += target(bar(f"miss-{kind}", a, top, max(b - a, 2), kind == "under", kind == "over"), label, a, top, max(b - a, 2))
    return svg("bars", size, bottom + 4, "Items with the largest gaps between winning prices and the estimate", body)
