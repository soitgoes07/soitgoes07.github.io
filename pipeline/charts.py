"""Draws the static SVG charts. site/charts.js adds hover, tap, keyboard and click to the same
markup, so the charts still show with JavaScript off. Each chart is drawn at a phone and a desktop
size, and the stylesheet shows one of them."""
import math
from html import escape

PHONE, WIDE = "phone", "wide"
SIZES = {"scatter": {PHONE: (343, 400), WIDE: (900, 520)},
         "lines": {PHONE: (343, 210), WIDE: (900, 260)}}
MARGIN = {"left": 44, "right": 14, "top": 14, "bottom": 30}
MINUS = "\u2212"
LOG_TICKS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100]
LOG_TICKS_FINE = [0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1, 1.5, 2, 3, 4, 5, 7, 10, 20, 50, 100]


def n(v):
    """A coordinate with one decimal. Halves round up, as JavaScript's Math.round does."""
    v = math.floor(v * 10 + 0.5) / 10
    return str(int(v)) if v == int(v) else str(v)


def frame(kind, size):
    width, height = SIZES[kind][size]
    m = MARGIN
    return {"width": width, "height": height, "left": m["left"], "top": m["top"],
            "w": width - m["left"] - m["right"], "h": height - m["top"] - m["bottom"]}


# --- line charts -----------------------------------------------------------------------------

def y_axis(kind, low, high):
    """The y scale and its ticks: 'log' for growth of $1, 'fall' for drawdown, 'level' for rates."""
    if kind == "log":
        lo, hi = math.log(low) - 0.06, math.log(high) + 0.06
        ticks = [t for t in LOG_TICKS if lo <= math.log(t) <= hi]
        if len(ticks) < 4:
            ticks = [t for t in LOG_TICKS_FINE if lo <= math.log(t) <= hi]
        return lambda v: (math.log(v) - lo) / (hi - lo), ticks
    if kind == "fall":
        lo = low * 1.18                       # room under the lowest point for its label
        step = 0.2 if low < -0.45 else 0.1
        return lambda v: (v - lo) / -lo, [-step * i for i in range(int(-lo / step) + 1)]
    step = next(s for s in (1, 2, 5, 10, 20, 50) if high / s <= 5)
    hi = step * math.ceil(high / step)
    return lambda v: v / hi, [step * i for i in range(int(hi / step) + 1)]


def tick_text(kind, tick):
    if kind == "log":
        return f"${tick:g}" if tick >= 1 and tick == int(tick) else f"${tick:.2f}"
    if kind == "fall":
        return "0%" if tick == 0 else f"{MINUS}{round(-tick * 100)}%"
    return f"{tick:g}"


def line_path(values, f, scale):
    last = len(values) - 1
    return "M" + "L".join(f"{n(f['left'] + f['w'] * i / last)} {n(f['top'] + f['h'] * (1 - scale(v)))}"
                          for i, v in enumerate(values))


def marker(f, scale, point, label):
    x, y = f["left"] + f["w"] * point["at"], f["top"] + f["h"] * (1 - scale(point["drawdown"]))
    end = point["at"] > 0.5
    return (f'<circle cx="{n(x)}" cy="{n(y)}" r="4.5"/>'
            f'<text x="{n(x - 9 if end else x + 9)}" y="{n(y + 12)}" '
            f'text-anchor="{"end" if end else "start"}">{label}</text>')


def lines(kind, size, dates, series, title, point=None, label="", group=""):
    """series is a list of (css class, values). point is one labeled daily mark."""
    f = frame("lines", size)
    flat = [v for _, values in series for v in values] + ([point["drawdown"]] if point else [])
    scale, ticks = y_axis(kind, min(flat), max(flat))
    grid = "".join(
        f'<line x1="{f["left"]}" x2="{f["left"] + f["w"]}" y1="{n(y)}" y2="{n(y)}"/>'
        f'<text class="tick" x="{f["left"] - 7}" y="{n(y + 4)}" text-anchor="end">{tick_text(kind, t)}</text>'
        for t in ticks for y in [f["top"] + f["h"] * (1 - scale(t))])
    first = {}
    for i, d in enumerate(dates):
        first.setdefault(d[:4], i)
    years = "".join(
        f'<text class="tick" x="{n(f["left"] + f["w"] * i / (len(dates) - 1))}" '
        f'y="{f["top"] + f["h"] + 20}">{year}</text>' for year, i in first.items())
    paths = "".join(f'<path class="line {css}" d="{line_path(values, f, scale)}"/>'
                    for css, values in series)
    dot = f'<g class="point">{marker(f, scale, point, label)}</g>' if point else ""
    return (f'<svg class="lines {size}" viewBox="0 0 {f["width"]} {f["height"]}" role="img" '
            f'aria-label="{escape(title)}" data-kind="{kind}" data-group="{group}">'
            f'<g class="grid">{grid}</g><g class="years">{years}</g>{paths}{dot}</svg>')


# --- scatter ----------------------------------------------------------------------------------

def shape(name, x, y, r):
    """Markers of about equal area: circle, square, diamond, triangle, and a cross for SPY."""
    if name == "circle":
        return f'<circle class="mark" cx="{n(x)}" cy="{n(y)}" r="{n(r)}"/>'
    points = {"square": [(-.89, -.89), (.89, -.89), (.89, .89), (-.89, .89)],
              "diamond": [(0, -1.3), (1.3, 0), (0, 1.3), (-1.3, 0)],
              "triangle": [(0, -1.35), (1.25, .9), (-1.25, .9)],
              "cross": [(-.45, -1.4), (.45, -1.4), (.45, -.45), (1.4, -.45), (1.4, .45), (.45, .45),
                        (.45, 1.4), (-.45, 1.4), (-.45, .45), (-1.4, .45), (-1.4, -.45),
                        (-.45, -.45)]}[name]
    corners = " ".join(f"{n(x + dx * r)},{n(y + dy * r)}" for dx, dy in points)
    return f'<polygon class="mark" points="{corners}"/>'


def place_labels(dots, f, first):
    """Give a dot its name where there's room beside it. The rest show theirs on hover."""
    boxes = [(d["x"] - 7, d["y"] - 7, d["x"] + 7, d["y"] + 7) for d in dots]
    placed = {}
    order = sorted(dots, key=lambda d: (d["ticker"] not in first, d["ticker"]))
    for d in order:
        width, i = 7.4 * len(d["ticker"]) + 2, dots.index(d)
        for dx, dy, anchor in ((10, 4, "start"), (-10, 4, "end"), (0, -11, "middle"), (0, 20, "middle")):
            x, y = d["x"] + dx, d["y"] + dy
            left = {"start": x, "end": x - width, "middle": x - width / 2}[anchor]
            box = (left, y - 10, left + width, y + 2)
            inside = box[0] > f["left"] and box[2] < f["width"] and box[1] > 0 \
                and box[3] < f["top"] + f["h"]
            clash = any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3]
                        for j, b in enumerate(boxes) if j != i)
            if inside and not clash:
                boxes.append(box)
                placed[d["ticker"]] = (x, y, anchor)
                break
    return placed


def scatter(size, points, title, x_title, y_title, reference, first=()):
    """points: ticker, x, y, css, shape and label. reference: a value and text for a dashed line."""
    f = frame("scatter", size)
    f["h"] -= 18                                  # room for the x-axis title
    f["top"] += 18
    f["h"] -= 18
    x_high = 0.1 * math.ceil(max(p["x"] for p in points) * 10 + 0.3)
    y_low = 0.2 * math.floor(min(p["y"] for p in points) / 0.2)
    y_high = 0.2 * math.ceil(max(p["y"] for p in points) / 0.2)
    x_low = 0.1 * math.floor(min(p["x"] for p in points) * 10)
    px = lambda v: f["left"] + f["w"] * (v - x_low) / (x_high - x_low)
    py = lambda v: f["top"] + f["h"] * (1 - (v - y_low) / (y_high - y_low))
    bottom = f["top"] + f["h"]
    grid = ""
    for i in range(round((y_high - y_low) / 0.2) + 1):
        v = y_low + 0.2 * i
        text = f"{round(v * 100)}%".replace("-", MINUS)
        grid += (f'<line x1="{f["left"]}" x2="{f["left"] + f["w"]}" y1="{n(py(v))}" y2="{n(py(v))}"/>'
                 f'<text class="tick" x="{f["left"] - 7}" y="{n(py(v) + 4)}" text-anchor="end">{text}</text>')
    for i in range(round((x_high - x_low) / 0.1) + 1):
        v = x_low + 0.1 * i
        grid += (f'<text class="tick" x="{n(px(v))}" y="{n(bottom + 18)}" '
                 f'text-anchor="middle">{round(v * 100)}%</text>')
    value, text = reference
    line = (f'<g class="reference"><line x1="{f["left"]}" x2="{f["left"] + f["w"]}" '
            f'y1="{n(py(value))}" y2="{n(py(value))}"/><text x="{f["left"] + f["w"]}" '
            f'y="{n(py(value) + 16)}" text-anchor="end">{text}</text></g>')
    dots = [p | {"x": px(p["x"]), "y": py(p["y"])} for p in points]
    labels = place_labels(dots, f, first)
    marks = ""
    for d in sorted(dots, key=lambda d: d["x"]):
        at = labels.get(d["ticker"])
        name = (f'<text x="{n(at[0])}" y="{n(at[1])}" text-anchor="{at[2]}">{d["ticker"]}</text>'
                if at else "")
        marks += (f'<g class="dot {d["css"]}" data-ticker="{d["ticker"]}" data-x="{n(d["x"])}" '
                  f'data-y="{n(d["y"])}" aria-label="{escape(d["label"])}">'
                  f'{shape(d["shape"], d["x"], d["y"], 6)}{name}</g>')
    return (f'<svg class="scatter {size}" viewBox="0 0 {f["width"]} {f["height"]}" role="img" '
            f'aria-label="{escape(title)}"><g class="grid">{grid}</g>'
            f'<text class="axis" x="4" y="14">{y_title}</text>'
            f'<text class="axis" x="{f["left"] + f["w"]}" y="{f["height"] - 6}" text-anchor="end">'
            f'{x_title}</text>{line}{marks}</svg>')
