/* The plan-vs-actual page's switches. Each one shows a single set of its charts, and they work apart from each other.
   Every chart is already in the page. The details on hover, tap or focus come from change-orders.js. */
"use strict";

document.querySelectorAll(".picks").forEach((picker) => {
  const buttons = [...picker.querySelectorAll("button")];
  const blocks = [...document.querySelectorAll(`[data-picker="${picker.id}"]`)];
  buttons.forEach((button) => button.addEventListener("click", () => {
    document.querySelectorAll(".tip").forEach((tip) => tip.remove());
    document.querySelectorAll(".hit.on").forEach((hit) => hit.classList.remove("on"));
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    blocks.forEach((block) => { block.hidden = block.dataset.block !== button.dataset.pick; });
  }));
});
