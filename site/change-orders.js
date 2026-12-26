/* The change-order and pricing pages: the picker, and details on hover, tap or focus. No library.
   Every year's (or group's) charts are already in the page, so nothing is loaded or redrawn here. */
"use strict";

const ChangeOrders = (() => {
  /* A bar's label reads "773 contracts (23.0%): more than 10% over. Budget: ...". */
  function parts(label) {
    const at = label.indexOf(": ");
    const rest = label.slice(at + 2);
    return [label.slice(0, at), rest[0].toUpperCase() + rest.slice(1)];
  }

  /* Center the tip on its bar, but keep it inside the chart. */
  const tipLeft = (center, tip, chart) => Math.max(0, Math.min(center - tip / 2, chart - tip));

  function tips(figure) {
    let tip = null;
    const hide = () => {
      tip?.remove();
      tip = null;
      figure.querySelectorAll(".hit.on").forEach((hit) => hit.classList.remove("on"));
    };
    const show = (hit) => {
      hide();
      hit.classList.add("on");
      const [value, words] = parts(hit.getAttribute("aria-label"));
      const strong = document.createElement("strong");
      strong.textContent = value;
      tip = document.createElement("div");
      tip.className = "tip";
      tip.setAttribute("aria-hidden", "true");          // the bar's own label already says it
      tip.append(strong, words);
      figure.append(tip);
      const bar = hit.getBoundingClientRect(), box = figure.getBoundingClientRect();
      tip.style.left = `${tipLeft(bar.left + bar.width / 2 - box.left, tip.offsetWidth, box.width)}px`;
      tip.style.top = `${bar.bottom - box.top + 4}px`;
    };
    figure.querySelectorAll(".hit").forEach((hit) => {
      hit.addEventListener("pointerenter", () => show(hit));
      hit.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hide(); });
      hit.addEventListener("focus", () => show(hit));
      hit.addEventListener("blur", hide);
      hit.addEventListener("click", () => show(hit));
      hit.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
    });
    return hide;
  }

  function start() {
    const hideAll = [...document.querySelectorAll("figure.chart")].map(tips);
    const buttons = [...document.querySelectorAll(".years button")];
    const blocks = [...document.querySelectorAll("[data-year-block]")];
    buttons.forEach((button) => button.addEventListener("click", () => {
      hideAll.forEach((hide) => hide());
      buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      blocks.forEach((block) => { block.hidden = block.dataset.yearBlock !== button.dataset.year; });
    }));
    document.body.classList.replace("no-script", "live");
  }

  return { parts, tipLeft, start };
})();

if (typeof document !== "undefined") ChangeOrders.start();
