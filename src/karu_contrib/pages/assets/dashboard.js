/* What the builder's pages around the editor need: questions before a deletion, and local times. */
(() => {
  "use strict";

  // On a wide screen there is room for what a phone keeps closed.
  if (window.matchMedia("(min-width: 64rem)").matches) {
    for (const fold of document.querySelectorAll("[data-open-wide]")) fold.open = true;
  }

  // Dates are written in UTC by the server and shown in the reader's own time.
  for (const time of document.querySelectorAll("time[data-local]")) {
    time.textContent = new Date(time.dateTime).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
  }

  document.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    const msg = form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) {
      ev.preventDefault();
    }
  });
})();
