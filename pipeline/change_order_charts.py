"""Draws the change-order page's charts as static SVG, at a phone and a desktop size.

Each bar has a wider see-through target over it. Its label holds the full reading, so a screen reader
gets it, and site/change-orders.js shows the same text on hover, tap or focus.
"""
from html import escape

from pipeline.charts import PHONE, WIDE, n
from pipeline.slots import fill, fill_plain

WIDTH = {PHONE: 343, WIDE: 900}
BUDGETS = [("award", "The original award"), ("third_party", "Award + third-party changes"),
           ("all_changes", "Award + all change orders")]
PARTS = [("under", "more than {{changes:meta.under_limit|pct0}} under"),
         ("near", "from {{changes:meta.under_limit|pct0}} under to {{changes:meta.limit|pct0}} over"),
         ("over", "more than {{changes:meta.limit|pct0}} over")]
STEPS = [("third_party", "Third-party change orders"), ("other_change_orders", "Other net change orders"),
         ("everything_else", "Everything else")]
BAR, TARGET, SPACE = 24, 24, 2           # bar height, smallest target width, gap between touching bars


def svg_slots(text, out):
    """SVG text can't hold a <span>, so its slots are <tspan>."""
    return fill(text, out).replace("<span", "<tspan").replace("</span>", "</tspan>")


def bar(css, x, y, width, left, right):
    """A bar with its outer corners rounded: left and right say which ends."""
    r = min(4, width / 2)
    a, b, end, low = (r if left else 0), (r if right else 0), x + width, y + BAR
    d = (f"M{n(x + a)} {y}H{n(end - b)}Q{n(end)} {y} {n(end)} {n(y + b)}V{n(low - b)}Q{n(end)} {low} {n(end - b)} {low}"
         f"H{n(x + a)}Q{n(x)} {low} {n(x)} {n(low - a)}V{n(y + a)}Q{n(x)} {y} {n(x + a)} {y}Z")
    return f'<path class="bar {css}" d="{d}"/>'


def target(shape, label, x, y, width):
    """The bar and its target. The label's first part, up to the colon, is the figure."""
    wide = max(width, TARGET)
    return (f'<g class="hit" tabindex="0" role="img" aria-label="{escape(label)}">{shape}'
            f'<rect x="{n(x + width / 2 - wide / 2)}" y="{y - 4}" width="{n(wide)}" height="{BAR + 8}"/></g>')


def svg(kind, size, height, title, body):
    return (f'<svg class="{kind} {size}" viewBox="0 0 {WIDTH[size]} {height}" role="group" '
            f'aria-label="{escape(title)}">{body}</svg>')


def heading(name, value, y, width):
    return (f'<text class="name" x="0" y="{y}">{name}</text>'
            f'<text class="value" x="{width}" y="{y}" text-anchor="end">{value}</text>')


def budget_bars(size, year, out):
    """A bar per budget, split into contracts well under, near and over it."""
    width, row, body = WIDTH[size], 78, ""
    bottom = row * len(BUDGETS)
    for t in range(0, 101, 25):
        x = 1 + (width - 2) * t / 100
        anchor = "start" if t == 0 else "end" if t == 100 else "middle"
        body += (f'<line class="rule" x1="{n(x)}" x2="{n(x)}" y1="24" y2="{bottom}"/>'
                 f'<text class="tick" x="{n(x)}" y="{bottom + 18}" text-anchor="{anchor}">{t}%</text>')
    for i, (key, name) in enumerate(BUDGETS):
        ref, b, y, x = f"changes:years.{year}.budgets.{key}", out["changes"]["years"][year]["budgets"][key], i * row, 0
        body += heading(name, svg_slots(f"{{{{{ref}.ok_rate|pct1}}}}", out), y + 19, width)
        shown = [(part, words) for part, words in PARTS if b[part]]
        for j, (part, words) in enumerate(shown):
            full, last = width * b[f"{part}_rate"], j == len(shown) - 1
            shape = bar(part, x, y + 30, max(full - (0 if last else SPACE), 1), j == 0, last)
            label = fill_plain(f"{{{{{ref}.{part}|count}}}} contracts ({{{{{ref}.{part}_rate|pct1}}}}): {words}. "
                               f"Budget: {name[0].lower() + name[1:]}", out)
            body += target(shape, label, x, y + 30, full)
            x += full
    return svg("bars", size, bottom + 26, "Contracts under, near and over each budget", body)


def ticks(low, high):
    """Round amounts, at most five of them above zero."""
    step = next(s * 10 ** p for p in range(6, 11) for s in (1, 2, 5) if (high - low) / (s * 10 ** p) <= 4.4)
    first = -int(-low // step)
    return [step * i for i in range(first, int(high // step) + 1)]


def tick_text(t):
    if t == 0:
        return "Award"
    return f"{'+' if t > 0 else MINUS}${abs(t) / 1e6:,.0f}M"


MINUS = "\u2212"


def bridge(size, year, out):
    """The steps from the awards to the amount paid. The scale starts at the awards, not at zero dollars."""
    y_data, ref = out["changes"]["years"][year], f"changes:years.{year}"
    amounts = [y_data["steps"][k]["amount"] for k, _ in STEPS]
    ends = [sum(amounts[:i]) for i in range(len(amounts) + 1)]
    low, high = min(ends), max(ends)
    width, row, body = WIDTH[size], 62, ""
    px = lambda v: 1 + (width - 2) * (v - low) / ((high - low) * 1.02)
    bottom = row * (len(STEPS) + 1)
    for t in ticks(low, high):
        anchor = "start" if px(t) < 20 else "middle"
        body += (f'<line class="rule" x1="{n(px(t))}" x2="{n(px(t))}" y1="0" y2="{bottom}"/>'
                 f'<text class="tick" x="{n(px(t))}" y="{bottom + 18}" text-anchor="{anchor}">{tick_text(t)}</text>')
    rows = [(name, f"{ref}.steps.{k}.amount", f"{ref}.steps.{k}.rate", ends[i], ends[i + 1], "step")
            for i, (k, name) in enumerate(STEPS)]
    rows.append(("Total paid above the awards" if y_data["growth"] >= 0 else "Total paid below the awards",
                 f"{ref}.growth", f"{ref}.growth_rate", 0, ends[-1], "total"))
    for i, (name, amount, share, a, b, css) in enumerate(rows):
        x, long = px(min(a, b)), max(px(max(a, b)) - px(min(a, b)), 2)
        body += heading(name, svg_slots(f"{{{{{amount}|plus_million}}}}", out), i * row + 18, width)
        label = fill_plain(f"{{{{{amount}|million0}}}}: {name}, {{{{{share}|pct1}}}} of the awards", out)
        body += target(bar(css, x, i * row + 28, long, b < a, b >= a), label, x, i * row + 28, long)
    return svg("bars", size, bottom + 26, "Steps from the original awards to the amount paid", body)
