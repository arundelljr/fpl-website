// Season tracker: a bump chart of league position by gameweek.
//
// Every manager's line is neutral by default, named at its end. Pinned
// managers (up to three, from the chips or by clicking a line) take the next
// free series colour and keep it while pinned; hovering a line, its label or a
// chip highlights it temporarily. A crosshair tooltip shows the whole table at
// the hovered gameweek. The <details> table below the chart has the same data.
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const MAX_PINS = 3;

  const root = document.getElementById("rank-chart");
  const dataEl = document.getElementById("rank-data");
  if (!root || !dataEl) return;

  const data = JSON.parse(dataEl.textContent);
  const gws = data.gameweeks;
  const managers = data.managers;
  const n = managers.length;
  if (!gws.length || !n) return;

  const style = getComputedStyle(root);
  const token = (name) => style.getPropertyValue(name).trim();
  const SLOTS = [token("--series-1"), token("--series-2"), token("--series-3")];
  const HOVER_COLOR = token("--text-primary");

  const pins = new Map(); // entry -> colour slot; Map keeps pin order
  let hovered = null;
  let geom = null;
  let svg, highlightLayer, crosshair, labels;

  const chips = Array.from(document.querySelectorAll(".manager-chip"));
  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.hidden = true;
  root.appendChild(tooltip);

  // ── helpers ────────────────────────────────────────────────────────────────

  function el(tag, attrs, parent) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    if (parent) parent.appendChild(node);
    return node;
  }

  function lastIndex(m) {
    for (let i = m.ranks.length - 1; i >= 0; i--) if (m.ranks[i] !== null) return i;
    return -1;
  }

  function pathFor(m) {
    let d = "";
    let pen = false;
    m.ranks.forEach((rank, i) => {
      if (rank === null) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${geom.x(i).toFixed(1)},${geom.y(rank).toFixed(1)}`;
      pen = true;
    });
    return d;
  }

  function focused() {
    const set = new Set(pins.keys());
    if (hovered !== null) set.add(hovered);
    return set;
  }

  // ── layout & static drawing ────────────────────────────────────────────────

  function layout() {
    const width = root.clientWidth;
    const narrow = width < 560;
    const longest = Math.max(...managers.map((m) => m.name.length));
    const margin = {
      top: 14,
      right: narrow ? 16 : Math.min(190, Math.max(90, longest * 7 + 28)),
      bottom: 46,
      left: 34,
    };
    const plotH = Math.max(200, (n - 1) * (narrow ? 26 : 32));
    const plotW = Math.max(120, width - margin.left - margin.right);
    const x = (i) => margin.left + (gws.length === 1 ? plotW / 2 : (i / (gws.length - 1)) * plotW);
    const y = (rank) => margin.top + (n === 1 ? plotH / 2 : ((rank - 1) / (n - 1)) * plotH);
    return { width, height: margin.top + plotH + margin.bottom, margin, plotW, plotH, x, y, narrow };
  }

  function build() {
    geom = layout();
    const { width, height, margin, plotW, plotH, x, y, narrow } = geom;

    if (svg) svg.remove();
    svg = el("svg", { width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true" });
    root.insertBefore(svg, tooltip);

    // Grid and axes
    const grid = el("g", { class: "grid" }, svg);
    for (let r = 1; r <= n; r++) {
      el("line", { x1: margin.left, x2: margin.left + plotW, y1: y(r), y2: y(r) }, grid);
      el("text", { x: margin.left - 10, y: y(r), class: "tick", "text-anchor": "end", "dominant-baseline": "middle" }, grid)
        .textContent = r;
    }
    const step = Math.max(1, Math.ceil(gws.length / Math.max(1, Math.floor(plotW / 34))));
    gws.forEach((gw, i) => {
      const isLast = i === gws.length - 1;
      const onStep = i % step === 0;
      if (!onStep && !(isLast && i % step >= step * 0.6)) return;
      el("text", { x: x(i), y: margin.top + plotH + 20, class: "tick", "text-anchor": "middle" }, grid).textContent = gw;
    });
    el("text", { x: margin.left + plotW / 2, y: height - 6, class: "axis-title", "text-anchor": "middle" }, grid)
      .textContent = "Gameweek";

    crosshair = el("line", { class: "crosshair", y1: margin.top - 6, y2: margin.top + plotH + 6, visibility: "hidden" }, svg);

    // Neutral lines for everyone
    const base = el("g", { class: "base-lines" }, svg);
    for (const m of managers) el("path", { d: pathFor(m), class: "series-line" }, base);

    // Focused lines are redrawn here on every highlight change
    highlightLayer = el("g", { class: "highlight-layer" }, svg);

    // End labels (wide screens only), nudged apart so ties don't overlap
    labels = new Map();
    if (!narrow) {
      const items = managers
        .map((m) => ({ m, i: lastIndex(m) }))
        .filter((it) => it.i >= 0)
        .map((it) => ({ ...it, x: x(it.i) + 10, y: y(it.m.ranks[it.i]) }))
        .sort((a, b) => a.y - b.y);
      const minGap = 14;
      for (let k = 1; k < items.length; k++) {
        if (items[k].y - items[k - 1].y < minGap) items[k].y = items[k - 1].y + minGap;
      }
      const labelLayer = el("g", { class: "labels" }, svg);
      for (const it of items) {
        const text = el("text", { x: it.x, y: it.y, class: "end-label", "dominant-baseline": "middle", "data-entry": it.m.entry }, labelLayer);
        text.textContent = it.m.name;
        labels.set(it.m.entry, text);
      }
    }

    // Wide transparent strokes make the thin lines easy to hover and tap
    const hits = el("g", { class: "hit-layer" }, svg);
    for (const m of managers) el("path", { d: pathFor(m), class: "series-hit", "data-entry": m.entry }, hits);

    svg.addEventListener("pointermove", onPointerMove);
    svg.addEventListener("pointerdown", onPointerMove);
    svg.addEventListener("pointerleave", onPointerLeave);
    svg.addEventListener("click", onClick);

    restyle();
  }

  // ── highlight state ────────────────────────────────────────────────────────

  function restyle() {
    const focus = focused();
    svg.classList.toggle("has-focus", focus.size > 0);
    highlightLayer.replaceChildren();

    // Hovered-only line first, pinned lines on top
    const ordered = managers.filter((m) => focus.has(m.entry)).sort((a, b) => pins.has(a.entry) - pins.has(b.entry));
    for (const m of ordered) {
      const color = pins.has(m.entry) ? SLOTS[pins.get(m.entry)] : HOVER_COLOR;
      const g = el("g", {}, highlightLayer);
      el("path", { d: pathFor(m), class: "hl-line" }, g).style.stroke = color;
      m.ranks.forEach((rank, i) => {
        if (rank === null) return;
        el("circle", { cx: geom.x(i), cy: geom.y(rank), r: 4, class: "hl-marker" }, g).style.fill = color;
      });
    }

    for (const [entry, label] of labels) label.classList.toggle("is-focused", focus.has(entry));

    for (const chip of chips) {
      const entry = Number(chip.dataset.entry);
      const pinned = pins.has(entry);
      chip.setAttribute("aria-pressed", String(pinned));
      chip.querySelector(".swatch").style.background = pinned ? SLOTS[pins.get(entry)] : "";
    }
  }

  function togglePin(entry) {
    if (pins.has(entry)) {
      pins.delete(entry);
    } else {
      if (pins.size >= MAX_PINS) pins.delete(pins.keys().next().value); // drop the oldest pin
      const used = new Set(pins.values());
      pins.set(entry, [0, 1, 2].find((slot) => !used.has(slot)));
    }
    restyle();
  }

  function setHovered(entry) {
    if (entry === hovered) return;
    hovered = entry;
    restyle();
  }

  // ── tooltip ────────────────────────────────────────────────────────────────

  function showTooltip(i) {
    const { x, margin, plotW } = geom;
    crosshair.setAttribute("x1", x(i));
    crosshair.setAttribute("x2", x(i));
    crosshair.setAttribute("visibility", "visible");

    const rows = managers
      .filter((m) => m.ranks[i] !== null)
      .sort((a, b) => a.ranks[i] - b.ranks[i] || a.name.localeCompare(b.name));

    tooltip.replaceChildren();
    const title = document.createElement("div");
    title.className = "tt-title";
    title.textContent = `Gameweek ${gws[i]}`;
    tooltip.appendChild(title);

    const table = document.createElement("table");
    const head = table.insertRow();
    for (const [text, cls] of [["#", "num"], ["Manager", ""], ["GW", "num"], ["Total", "num"]]) {
      const th = document.createElement("th");
      th.textContent = text;
      if (cls) th.className = cls;
      head.appendChild(th);
    }
    for (const m of rows) {
      const row = table.insertRow();
      if (pins.has(m.entry) || m.entry === hovered) row.className = "is-focused";
      row.insertCell().textContent = m.ranks[i];
      const name = row.insertCell();
      const swatch = document.createElement("span");
      swatch.className = "swatch";
      if (pins.has(m.entry)) swatch.style.background = SLOTS[pins.get(m.entry)];
      name.append(swatch, m.name);
      row.insertCell().textContent = m.points[i];
      row.insertCell().textContent = m.totals[i];
      row.cells[0].className = row.cells[2].className = row.cells[3].className = "num";
    }
    tooltip.appendChild(table);
    tooltip.hidden = false;

    // Sit beside the crosshair, flipping to the left near the right edge
    const tipWidth = tooltip.offsetWidth;
    const px = x(i);
    const left = px + 16 + tipWidth > root.clientWidth ? px - 16 - tipWidth : px + 16;
    tooltip.style.left = `${Math.max(0, left)}px`;
    tooltip.style.top = `${margin.top}px`;
    if (plotW <= 0) tooltip.hidden = true;
  }

  function hideTooltip() {
    tooltip.hidden = true;
    if (crosshair) crosshair.setAttribute("visibility", "hidden");
  }

  // ── events ─────────────────────────────────────────────────────────────────

  function entryFromEvent(event) {
    const target = event.target.closest && event.target.closest("[data-entry]");
    return target ? Number(target.dataset.entry) : null;
  }

  function onPointerMove(event) {
    const { margin, plotW } = geom;
    const px = event.clientX - svg.getBoundingClientRect().left;
    if (px < margin.left - 12 || px > margin.left + plotW + 12) {
      hideTooltip();
    } else {
      const ratio = gws.length === 1 ? 0 : (px - margin.left) / plotW;
      showTooltip(Math.min(gws.length - 1, Math.max(0, Math.round(ratio * (gws.length - 1)))));
    }
    // On touch screens a tap pins instead; a hover highlight would stick
    if (event.pointerType !== "touch") setHovered(entryFromEvent(event));
  }

  function onPointerLeave(event) {
    if (event.pointerType === "touch") return; // keep the tooltip after a tap
    hideTooltip();
    setHovered(null);
  }

  function onClick(event) {
    const entry = entryFromEvent(event);
    if (entry !== null) togglePin(entry);
  }

  for (const chip of chips) {
    const entry = Number(chip.dataset.entry);
    chip.addEventListener("click", () => togglePin(entry));
    chip.addEventListener("pointerenter", () => setHovered(entry));
    chip.addEventListener("pointerleave", () => setHovered(null));
    chip.addEventListener("focus", () => setHovered(entry));
    chip.addEventListener("blur", () => setHovered(null));
  }

  // A tap outside the chart closes a touch tooltip
  document.addEventListener("pointerdown", (event) => {
    if (!root.contains(event.target)) hideTooltip();
  });

  let lastWidth = 0;
  new ResizeObserver(() => {
    if (root.clientWidth !== lastWidth) {
      lastWidth = root.clientWidth;
      build();
    }
  }).observe(root);
})();
