/* Adds hover, tap, keyboard and click to charts drawn by pipeline/charts.py. No library.
   A scatter chart is <figure data-chart="scatter">; a line chart is an svg.lines, and line charts
   that share a data-group move together. Pages without a stock panel can reuse both. */
"use strict";

const Charts = (() => {
  const MARGIN = { left: 44, right: 14, top: 14, bottom: 30 };
  const MINUS = "\u2212";
  const LOG_TICKS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100];
  const LOG_TICKS_FINE = [0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1, 1.5, 2, 3, 4, 5, 7, 10, 20, 50, 100];
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // --- the same drawing rules as pipeline/charts.py (a test compares the two) ---
  const n = (v) => String(Math.round(v * 10) / 10);
  const percent = (v, digits = 1) => `${(100 * v).toFixed(digits)}%`.replace("-", MINUS);
  const longDate = (d) => `${MONTHS[d.slice(5, 7) - 1]} ${Number(d.slice(8))}, ${d.slice(0, 4)}`;

  function yAxis(kind, low, high) {
    if (kind === "log") {
      const lo = Math.log(low) - 0.06, hi = Math.log(high) + 0.06;
      const inside = (t) => lo <= Math.log(t) && Math.log(t) <= hi;
      let ticks = LOG_TICKS.filter(inside);
      if (ticks.length < 4) ticks = LOG_TICKS_FINE.filter(inside);
      return { scale: (v) => (Math.log(v) - lo) / (hi - lo), ticks };
    }
    const lo = low * 1.18, step = low < -0.45 ? 0.2 : 0.1;
    const ticks = Array.from({ length: Math.floor(-lo / step) + 1 }, (_, i) => -step * i);
    return { scale: (v) => (v - lo) / -lo, ticks };
  }

  function tickText(kind, tick) {
    if (kind === "log") return tick >= 1 && Number.isInteger(tick) ? `$${tick}` : `$${tick.toFixed(2)}`;
    return Math.round(-tick * 100) === 0 ? "0%" : `${MINUS}${Math.round(-tick * 100)}%`;
  }

  function linePath(values, f, scale) {
    const last = values.length - 1;
    return "M" + values.map((v, i) =>
      `${n(f.left + (f.w * i) / last)} ${n(f.top + f.h * (1 - scale(v)))}`).join("L");
  }

  function frame(width, height) {
    return { left: MARGIN.left, top: MARGIN.top, w: width - MARGIN.left - MARGIN.right,
             h: height - MARGIN.top - MARGIN.bottom };
  }

  // --- helpers for the page ---
  const make = (name, attributes, text) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v);
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const svgFrame = (svg) => frame(svg.viewBox.baseVal.width, svg.viewBox.baseVal.height);
  const visible = (el) => el.getClientRects().length > 0;

  function pointerIn(svg, event) {
    const box = svg.getBoundingClientRect(), view = svg.viewBox.baseVal;
    return { x: ((event.clientX - box.left) * view.width) / box.width,
             y: ((event.clientY - box.top) * view.height) / box.height };
  }

  /* Scatter: the nearest marker answers the pointer, so small ones are easy to hit.
     describe(ticker) returns lines for the tip, and choose(ticker) opens it. */
  function scatter(figure, { describe, choose }) {
    const tip = document.createElement("div");
    tip.className = "tip";
    tip.hidden = true;
    figure.append(tip);
    const dotsIn = (svg) => [...svg.querySelectorAll(".dot")];

    function show(svg, dot) {
      svg.querySelectorAll(".near").forEach((d) => d.classList.remove("near"));
      tip.hidden = !dot;
      if (!dot) return;
      dot.classList.add("near");
      const [first, ...rest] = describe(dot.dataset.ticker);
      const title = document.createElement("strong");
      title.textContent = first;
      tip.replaceChildren(title, ...rest.map((text) => {
        const line = document.createElement("span");
        line.textContent = text;
        return line;
      }).flatMap((line) => [line, document.createElement("br")]));
      const scale = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
      const x = dot.dataset.x * scale, y = dot.dataset.y * scale;
      const left = Math.min(Math.max(x - tip.offsetWidth / 2, 0), figure.clientWidth - tip.offsetWidth);
      const above = y - tip.offsetHeight - 14;
      tip.style.left = `${left}px`;
      tip.style.top = `${above >= -40 ? above : y + 16}px`;
    }

    function nearest(svg, event) {
      const p = pointerIn(svg, event);
      let best = null, distance = 40;
      for (const dot of dotsIn(svg)) {
        if (dot.classList.contains("faded")) continue;
        const d = Math.hypot(dot.dataset.x - p.x, dot.dataset.y - p.y);
        if (d < distance) [best, distance] = [dot, d];
      }
      return best;
    }

    figure.querySelectorAll("svg.scatter").forEach((svg) => {
      const dots = dotsIn(svg);
      svg.setAttribute("role", "group");
      dots.forEach((dot, i) => {
        dot.setAttribute("role", "button");
        dot.setAttribute("tabindex", i === 0 ? "0" : "-1");
        dot.addEventListener("focus", () => { if (dot.matches(":focus-visible")) show(svg, dot); });
        dot.addEventListener("blur", () => show(svg, null));
      });
      svg.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") show(svg, nearest(svg, e)); });
      svg.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") show(svg, null); });
      svg.addEventListener("click", (e) => {
        const dot = e.detail === 0 ? e.target.closest(".dot") : nearest(svg, e);
        show(svg, dot);
        if (dot) choose(dot.dataset.ticker);
      });
      svg.addEventListener("keydown", (e) => {
        const at = dots.indexOf(document.activeElement);
        if (at < 0) return;
        const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
        const to = e.key === "Home" ? 0 : e.key === "End" ? dots.length - 1
          : step ? (at + step + dots.length) % dots.length : null;
        if (to !== null) {
          dots[at].setAttribute("tabindex", "-1");
          dots[to].setAttribute("tabindex", "0");
          dots[to].focus();
        } else if (e.key === "Enter" || e.key === " ") {
          choose(dots[at].dataset.ticker);
        } else if (e.key === "Escape") {
          show(svg, null);
        } else return;
        e.preventDefault();
      });
    });
    return {
      mark(ticker) {
        figure.querySelectorAll(".dot").forEach((d) =>
          d.classList.toggle("chosen", d.dataset.ticker === ticker));
      },
      highlight(css) {
        figure.querySelectorAll(".dot").forEach((d) =>
          d.classList.toggle("faded", Boolean(css) && !d.classList.contains(css) &&
            !d.classList.contains("sector-benchmark")));
      },
    };
  }

  /* Line charts: one cross-hair for a group. read(i) returns the text for week i, count() the weeks. */
  function crosshair(svgs, { count, read, readout }) {
    let at = null;
    svgs.forEach((svg) => {
      const f = svgFrame(svg);
      svg.append(make("line", { class: "cross", y1: f.top, y2: f.top + f.h, visibility: "hidden" }));
      svg.setAttribute("tabindex", "0");
      svg.setAttribute("role", "slider");
      svg.setAttribute("aria-valuemin", "1");
      svg.setAttribute("aria-valuemax", String(count()));
      const fromPointer = (e) => {
        const p = (pointerIn(svg, e).x - f.left) / f.w;
        move(Math.round(Math.min(Math.max(p, 0), 1) * (count() - 1)));
      };
      svg.addEventListener("pointermove", fromPointer);
      svg.addEventListener("pointerdown", fromPointer);
      svg.addEventListener("focus", () => { if (at === null) move(count() - 1); });
      svg.addEventListener("keydown", (e) => {
        const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 13, PageDown: -13 }[e.key];
        if (e.key === "Home") move(0);
        else if (e.key === "End") move(count() - 1);
        else if (step) move(Math.min(Math.max((at ?? count() - 1) + step, 0), count() - 1));
        else return;
        e.preventDefault();
      });
    });
    function move(i) {
      at = i;
      const text = read(i);
      readout.textContent = text;
      svgs.forEach((svg) => {
        const f = svgFrame(svg), line = svg.querySelector(".cross"), x = n(f.left + (f.w * i) / (count() - 1));
        line.setAttribute("x1", x);
        line.setAttribute("x2", x);
        line.setAttribute("visibility", "visible");
        svg.setAttribute("aria-valuenow", String(i + 1));
        svg.setAttribute("aria-valuetext", text);
      });
    }
    return { refresh() { if (at !== null) move(at); } };
  }

  /* Redraw a two-line chart for another stock, in place. */
  function redraw(svg, stockValues, spyValues, point, label) {
    const f = svgFrame(svg), kind = svg.dataset.kind;
    const all = [...stockValues, ...spyValues, ...(point ? [point.drawdown] : [])];
    const { scale, ticks } = yAxis(kind, Math.min(...all), Math.max(...all));
    svg.querySelector(".grid").replaceChildren(...ticks.flatMap((t) => {
      const y = f.top + f.h * (1 - scale(t));
      return [make("line", { x1: f.left, x2: f.left + f.w, y1: n(y), y2: n(y) }),
              make("text", { class: "tick", x: f.left - 7, y: n(y + 4), "text-anchor": "end" }, tickText(kind, t))];
    }));
    svg.querySelector(".line-stock").setAttribute("d", linePath(stockValues, f, scale));
    svg.querySelector(".line-spy").setAttribute("d", linePath(spyValues, f, scale));
    if (point) {
      const x = f.left + f.w * point.at, y = f.top + f.h * (1 - scale(point.drawdown)), end = point.at > 0.5;
      svg.querySelector(".point").replaceChildren(
        make("circle", { cx: n(x), cy: n(y), r: 4.5 }),
        make("text", { x: n(end ? x - 9 : x + 9), y: n(y + 12), "text-anchor": end ? "end" : "start" }, label));
    }
  }

  return { n, percent, longDate, yAxis, tickText, linePath, frame, visible, scatter, crosshair, redraw };
})();

/* The market-data page. */
async function marketPage() {
  const load = async (path) => {
    const response = await fetch(`chart-data/market/${path}`);
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.json();
  };
  const panel = document.getElementById("stock-panel");
  const [summary, rates, spy, first] = await Promise.all([
    load("summary.json"), load("rates.json"), load("weekly/SPY.json"),
    load(`weekly/${panel.dataset.ticker}.json`)]);
  const stocks = new Map(summary.stocks.map((s) => [s.ticker, s]));
  const { percent, longDate } = Charts;
  const dollars = (v) => `$${v.toFixed(2)}`;
  let current = first, wanted = panel.dataset.ticker;

  const chart = Charts.scatter(document.querySelector('[data-chart="scatter"]'), {
    describe(ticker) {
      const s = stocks.get(ticker);
      return [s.company, s.sector, `${percent(s.annual_return)} a year`, `${percent(s.volatility)} volatility`,
              `Sharpe ratio ${s.sharpe.toFixed(2).replace("-", "\u2212")}`,
              `Deepest fall ${percent(s.max_drawdown)}`];
    },
    choose: (ticker) => open(ticker),
  });
  chart.mark(wanted);

  const group = (name) => [...document.querySelectorAll(`svg.lines[data-group="${name}"]`)];
  const readout = (name) => document.querySelector(`[data-readout="${name}"]`);
  const panelCross = Charts.crosshair(group("panel"), {
    count: () => spy.dates.length, readout: readout("panel"),
    read(i) {
      const name = stocks.get(current.ticker).company;
      const line = (label, s) => `${label} ${dollars(s.growth[i])}, ` +
        (s.drawdown[i] < 0 ? `${percent(-s.drawdown[i])} below its peak` : "at its peak");
      return `Week ending ${longDate(spy.dates[i])}: ${line(name, current)}` +
        (current.ticker === "SPY" ? "." : `; ${line("SPY", spy)}.`);
    },
  });
  Charts.crosshair(group("rates"), {
    count: () => rates.dates.length, readout: readout("rates"),
    read: (i) => `Week ending ${longDate(rates.dates[i])}: ten-year yield ${rates.ten_year[i].toFixed(2)}%, ` +
      `fed funds ${rates.fed_funds[i].toFixed(2)}%, VIX ${rates.vix[i].toFixed(1)}.`,
  });

  async function open(ticker) {
    wanted = ticker;
    const series = ticker === "SPY" ? spy : await load(`weekly/${ticker}.json`);
    if (wanted !== ticker) return;                 // a later choice finished first
    current = series;
    const s = stocks.get(ticker);
    const set = (name, text) => panel.querySelectorAll(`[data-panel="${name}"]`)
      .forEach((el) => { el.textContent = text; });
    set("company", s.company);
    set("sentence", s.sentence);
    set("annual_return", percent(s.annual_return));
    set("volatility", percent(s.volatility));
    set("sharpe", s.sharpe.toFixed(2).replace("-", "\u2212"));
    set("max_drawdown", percent(s.max_drawdown));
    panel.querySelectorAll('[data-panel="years"] tbody tr').forEach((row) => {
      row.children[1].textContent = percent(s.by_year[row.children[0].textContent]);
    });
    const css = [...document.querySelector(`.dot[data-ticker="${ticker}"]`).classList]
      .find((c) => c.startsWith("sector-"));
    panel.className = `panel ${css}`;
    panel.dataset.ticker = ticker;
    panel.querySelector("select").value = ticker;
    const low = series.max_drawdown_daily;
    group("panel").forEach((svg) => (svg.dataset.kind === "log"
      ? Charts.redraw(svg, series.growth, spy.growth)
      : Charts.redraw(svg, series.drawdown, spy.drawdown, low,
                      `Daily low ${percent(low.drawdown)}, ${longDate(low.date)}`)));
    panelCross.refresh();
    chart.mark(ticker);
  }

  panel.querySelector("select").addEventListener("change", (e) => open(e.target.value));
  const buttons = [...document.querySelectorAll("button[data-sector]")];
  buttons.forEach((button) => button.addEventListener("click", () => {
    const on = button.getAttribute("aria-pressed") !== "true";
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(on && b === button)));
    chart.highlight(on ? button.dataset.sector : null);
  }));
  document.body.classList.replace("no-script", "live");
}

if (typeof document !== "undefined" && document.getElementById("stock-panel")) {
  marketPage().catch((error) => console.error("The charts stay static:", error));
}
