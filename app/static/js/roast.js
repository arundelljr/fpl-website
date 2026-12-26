// Loads this gameweek's roast. The first visitor after a gameweek finishes
// triggers Claude writing it (a few seconds); after that it's saved.
(function () {
  "use strict";
  const box = document.querySelector(".roast[data-roast-url]");
  if (!box) return;
  const text = box.querySelector(".roast-text");

  const show = (message, muted) => {
    text.textContent = message;
    text.classList.remove("roast-loading");
    text.classList.toggle("muted", Boolean(muted));
  };

  fetch(box.dataset.roastUrl, { headers: { Accept: "application/json" } })
    .then((response) => response.json())
    .then((data) => {
      if (data.status === "ready") show(data.text, false);
      else if (data.status === "waiting") show("The roast lands once this gameweek's final scores are confirmed.", true);
      else if (data.status === "disabled") show("Roasts aren't switched on yet.", true);
      else show("The roast is still in the oven. Try again in a few minutes.", true);
    })
    .catch(() => show("The roast is still in the oven. Try again in a few minutes.", true));
})();
