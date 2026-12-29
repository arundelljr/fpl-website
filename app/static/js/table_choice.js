// Dropdowns that pick one of several tables in a card (e.g. which half of the
// season's chips). All the tables are in the page already; this shows the
// chosen one and keeps the choice in the address so a reload keeps it.
(function () {
  "use strict";
  document.querySelectorAll("select[data-table-choice]").forEach((select) => {
    const card = select.closest(".card");
    const show = () => {
      card.querySelectorAll("[data-choice]").forEach((panel) => {
        panel.hidden = panel.dataset.choice !== select.value;
      });
    };
    select.addEventListener("change", () => {
      show();
      const url = new URL(window.location.href);
      url.searchParams.set(select.name, select.value);
      url.hash = "";
      window.history.replaceState(null, "", url);
    });
    // The browser may restore an earlier choice on back/reload; match it.
    show();
  });
})();
