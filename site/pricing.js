/* The pricing page's calculator, and the curve chart's details. No library, and nothing is loaded: the curves are in the page.
   The other charts' details and the group picker come from change-orders.js. */
"use strict";

const Pricing = (() => {
  const MINUS = "\u2212";
  const percent = (v) => `${(100 * v).toFixed(1)}%`.replace("-", MINUS);
  const signed = (v) => (v > 0 ? "+" : "") + percent(v);

  /* One group at one increase and one margin. Every job counts the same. */
  function result(kept, increase, margin) {
    return {
      kept,
      profit: ((margin + increase) * kept) / margin - 1,
      even: kept < 1 ? (increase * kept) / (1 - kept) : null,
    };
  }

  /* The nearest step to a place on the chart, in the chart's own units. */
  function stepAt(x, left, width, steps) {
    return Math.max(1, Math.min(steps, Math.round((steps * (x - left)) / width)));
  }

  function start() {
    const data = JSON.parse(document.getElementById("curves").dataset.curves);
    const steps = Math.round(data.top / data.step);
    const increase = document.getElementById("increase"), margin = document.getElementById("margin");
    const charts = [...document.querySelectorAll("svg.curves")];

    function update() {
      const r = increase.value / 100, m = margin.value / 100, i = Math.round(r / data.step);
      document.getElementById("increase-out").textContent = percent(r);
      document.getElementById("margin-out").textContent = percent(m);
      document.querySelectorAll("tr[data-group]").forEach((row) => {
        const found = result(data.groups[row.dataset.group].kept[i], r, m);
        const put = (name, text) => { row.querySelector(`[data-out="${name}"]`).textContent = text; };
        put("kept", percent(found.kept));
        put("profit", signed(found.profit));
        put("even", found.even === null ? "Any" : percent(found.even));
      });
      charts.forEach((svg) => {
        const x = Number(svg.dataset.left) + (Number(svg.dataset.width) * r) / data.top;
        const line = svg.querySelector(".marker");
        line.setAttribute("x1", x);
        line.setAttribute("x2", x);
      });
    }

    increase.addEventListener("input", update);
    margin.addEventListener("input", update);

    /* Pointing at the chart shows every group at that increase. A click or tap sets the calculator to it. */
    charts.forEach((svg) => {
      const figure = svg.closest("figure");
      let tip = null;
      const hide = () => { tip?.remove(); tip = null; };
      const place = (e) => {
        const box = svg.getBoundingClientRect(), scale = svg.viewBox.baseVal.width / box.width;
        return stepAt((e.clientX - box.left) * scale, Number(svg.dataset.left), Number(svg.dataset.width), steps);
      };
      const show = (e) => {
        hide();
        const i = place(e), box = figure.getBoundingClientRect();
        tip = document.createElement("div");
        tip.className = "tip";
        tip.setAttribute("aria-hidden", "true");              // the calculator's table says the same
        const title = document.createElement("strong");
        title.textContent = `${percent(i * data.step)} higher, wins kept`;
        tip.append(title);
        Object.values(data.groups).forEach((g) => {
          const line = document.createElement("div");
          line.textContent = `${g.label}: ${percent(g.kept[i])}`;
          tip.append(line);
        });
        figure.append(tip);
        const x = e.clientX - box.left, wide = tip.offsetWidth;
        tip.style.left = `${Math.max(0, x + 14 + wide > box.width ? x - wide - 14 : x + 14)}px`;
        tip.style.top = "8px";
      };
      svg.addEventListener("pointermove", show);
      svg.addEventListener("pointerleave", hide);
      svg.addEventListener("click", (e) => {
        increase.value = 100 * data.step * place(e);
        update();
        show(e);
      });
    });
    update();
  }

  return { result, stepAt, percent, signed, start };
})();

if (typeof document !== "undefined") Pricing.start();
