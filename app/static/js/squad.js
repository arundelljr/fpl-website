// Loads a manager's squad the first time its "squad" toggle is opened.
// The server sends the list as ready-made, escaped HTML.
(function () {
  "use strict";

  const showMessage = (body, text) => {
    const p = document.createElement("p");
    p.className = "squad-message muted";
    p.textContent = text;
    body.replaceChildren(p);
  };

  const FAILED = "Couldn't load the squad. Close it and open it again to retry.";

  // The server's explanation, if the error page is one of ours (an inert
  // <template> parses it without running or loading anything).
  const serverMessage = (html) => {
    const template = document.createElement("template");
    template.innerHTML = html;
    const message = template.content.querySelector(".squad-message");
    return message ? message.textContent.trim() : FAILED;
  };

  const load = (details) => {
    const state = details.dataset.state;
    if (state === "loading" || state === "loaded") return;
    const body = details.querySelector(".squad-body");
    details.dataset.state = "loading";
    body.setAttribute("aria-busy", "true");
    showMessage(body, "Loading squad…");

    fetch(details.dataset.squadUrl, { headers: { Accept: "text/html" } })
      .then((response) =>
        response.text().then((html) => {
          if (response.ok) {
            body.innerHTML = html;
            details.dataset.state = "loaded";
          } else {
            showMessage(body, serverMessage(html));
            details.dataset.state = "failed"; // reopening tries again
          }
        })
      )
      .catch(() => {
        showMessage(body, FAILED);
        details.dataset.state = "failed";
      })
      .finally(() => body.removeAttribute("aria-busy"));
  };

  document.querySelectorAll("details.squad[data-squad-url]").forEach((details) => {
    details.addEventListener("toggle", () => {
      if (details.open) load(details);
    });
  });
})();
