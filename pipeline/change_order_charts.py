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


HEAD, ROW = 32, {PHONE: 46, WIDE: 56}     # heights of the heading line and of each row in a chart drawn as a table


def columns(size, longest, number):
    """Where a chart drawn as a table puts things: the number column's right edge, then the bars' left edge and width.
    longest is the longest name in letters, and number is the width of the number column."""
    end = 8 + longest * (8 if size == WIDE else 7) + number
    left = end + (28 if size == WIDE else 14)
    return end, left, WIDTH[size] - left - 14


def table_rows(size, end, left, titles, rows):
    """The headings, then a name and a number per row with a line under each. The bars go in the third column."""
    row, line = ROW[size], lambda y: f'<line class="rule" x1="0" x2="{WIDTH[size]}" y1="{y}" y2="{y}"/>'
    body = (f'<text class="head" x="0" y="{HEAD - 12}">{titles[0]}</text><text class="head" x="{n(end)}" y="{HEAD - 12}" text-anchor="end">{titles[1]}</text>'
            f'<text class="head" x="{n(left)}" y="{HEAD - 12}">{titles[2]}</text>{line(HEAD)}')
    for i, (name, value) in enumerate(rows):
        y = HEAD + i * row + row // 2 + 6
        body += (f'<text class="name" x="0" y="{y}">{name}</text><text class="value" x="{n(end)}" y="{y}" text-anchor="end">{value}</text>'
                 + line(HEAD + (i + 1) * row))
    return body


def row_top(size, i):
    """The top of row i's bar."""
    return HEAD + i * ROW[size] + (ROW[size] - BAR) // 2


def budget_table(year, out):
    """The desktop chart: a row per budget, with its bar split into contracts well under, near and over it."""
    data = out["changes"]["years"][year]["budgets"]
    end, left, plot = columns(WIDE, max(len(name) for _, name in BUDGETS), 120)
    ref = f"changes:years.{year}.budgets"
    body = table_rows(WIDE, end, left, ("Budget", svg_slots("At most {{changes:meta.limit|pct0}} over", out), "Contracts under, near and over"),
                      [(name, svg_slots(f"{{{{{ref}.{key}.ok_rate|pct1}}}}", out)) for key, name in BUDGETS])
    bottom = HEAD + ROW[WIDE] * len(BUDGETS)
    body += "".join(f'<text class="tick" x="{n(left + plot * t / 100)}" y="{bottom + 18}" text-anchor="middle">{t}%</text>' for t in range(0, 101, 25))
    for i, (key, name) in enumerate(BUDGETS):
        body += budget_parts(f"{ref}.{key}", data[key], name, left, row_top(WIDE, i), plot, out)
    return svg("bars", WIDE, bottom + 26, "Contracts under, near and over each budget", body)


def budget_parts(ref, b, name, x, y, width, out):
    """One budget's bar: its parts side by side, each with its own label."""
    body, shown = "", [(part, words) for part, words in PARTS if b[part]]
    for j, (part, words) in enumerate(shown):
        full, last = width * b[f"{part}_rate"], j == len(shown) - 1
        shape = bar(part, x, y, max(full - (0 if last else SPACE), 1), j == 0, last)
        label = fill_plain(f"{{{{{ref}.{part}|count}}}} contracts ({{{{{ref}.{part}_rate|pct1}}}}): {words}. "
                           f"Budget: {name[0].lower() + name[1:]}", out)
        body += target(shape, label, x, y, full)
        x += full
    return body


def budget_bars(size, year, out):
    """A bar per budget, split into contracts well under, near and over it. On a phone the names sit above the bars."""
    if size == WIDE:
        return budget_table(year, out)
    width, row, body = WIDTH[size], 78, ""
    bottom = row * len(BUDGETS)
    for t in range(0, 101, 25):
        x = 1 + (width - 2) * t / 100
        anchor = "start" if t == 0 else "end" if t == 100 else "middle"
        body += (f'<line class="rule" x1="{n(x)}" x2="{n(x)}" y1="24" y2="{bottom}"/>'
                 f'<text class="tick" x="{n(x)}" y="{bottom + 18}" text-anchor="{anchor}">{t}%</text>')
    for i, (key, name) in enumerate(BUDGETS):
        ref, b, y = f"changes:years.{year}.budgets.{key}", out["changes"]["years"][year]["budgets"][key], i * row
        body += heading(name, svg_slots(f"{{{{{ref}.ok_rate|pct1}}}}", out), y + 19, width)
        body += budget_parts(ref, b, name, 0, y + 30, width, out)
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
    """The steps from the awards to the amount paid. The scale starts at the awards, not at zero dollars.
    On a phone the names sit above the bars."""
    y_data, ref = out["changes"]["years"][year], f"changes:years.{year}"
    amounts = [y_data["steps"][k]["amount"] for k, _ in STEPS]
    ends = [sum(amounts[:i]) for i in range(len(amounts) + 1)]
    low, high = min(ends), max(ends)
    total = "Total paid above the awards" if y_data["growth"] >= 0 else "Total paid below the awards"
    wide, width, body = size == WIDE, WIDTH[size], ""
    end, left, plot = columns(size, len(total), 80) if wide else (0, 1, width - 2)
    px = lambda v: left + plot * (v - low) / ((high - low) * 1.02)
    bottom = HEAD + ROW[size] * (len(STEPS) + 1) if wide else 62 * (len(STEPS) + 1)
    for t in ticks(low, high):
        anchor = "start" if px(t) < 20 else "middle"
        body += "" if wide else f'<line class="rule" x1="{n(px(t))}" x2="{n(px(t))}" y1="0" y2="{bottom}"/>'
        body += f'<text class="tick" x="{n(px(t))}" y="{bottom + 18}" text-anchor="{anchor}">{tick_text(t)}</text>'
    rows = [(name, f"{ref}.steps.{k}.amount", f"{ref}.steps.{k}.rate", ends[i], ends[i + 1], "step")
            for i, (k, name) in enumerate(STEPS)]
    rows.append((total, f"{ref}.growth", f"{ref}.growth_rate", 0, ends[-1], "total"))
    value = lambda amount: svg_slots(f"{{{{{amount}|plus_million}}}}", out)
    if wide:
        body += table_rows(size, end, left, ("Step", "Amount", "From the awards to the amount paid"), [(r[0], value(r[1])) for r in rows])
    for i, (name, amount, share, a, b, css) in enumerate(rows):
        x, long = px(min(a, b)), max(px(max(a, b)) - px(min(a, b)), 2)
        y = row_top(size, i) if wide else i * 62 + 28
        body += "" if wide else heading(name, value(amount), y - 10, width)
        label = fill_plain(f"{{{{{amount}|million0}}}}: {name}, {{{{{share}|pct1}}}} of the awards", out)
        body += target(bar(css, x, y, long, b < a, b >= a), label, x, y, long)
    return svg("bars", size, bottom + 26, "Steps from the original awards to the amount paid", body)
