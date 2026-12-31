"use strict";

// Each result belongs to one fixed rectangle. Panning or inspecting a marker
// keeps the measured population and its denominator unchanged.
const { initCells, drawCells, cellsTab } = (() => {
  const maxSide = 1536,
    perPage = 6;
  let owner = -1,
    result = null,
    busy = false,
    generation = 0,
    selected = -1,
    group = -1,
    page = 0,
    visible = [],
    press = null,
    failed = false;

  function viewport() {
    const [left, top] = world(0, 0),
      [right, bottom] = world(w, h);
    const x = Math.max(0, Math.floor(left)),
      y = Math.max(0, Math.floor(top));
    return [
      x,
      y,
      Math.min(slide().w, Math.ceil(right)) - x,
      Math.min(slide().h, Math.ceil(bottom)) - y,
    ];
  }

  function button(text, fn, cls = "") {
    const b = el("button", cls, text);
    b.onclick = fn;
    return b;
  }

  function status() {
    const [, , width, height] = viewport();
    const large = Math.max(width, height) > maxSide;
    const small = Math.min(width, height) < 16;
    const crowded = result?.limited;
    const b = $("cellRun");
    const text = busy
      ? "Counting…"
      : large || crowded
        ? "Zoom & count"
        : "Count this view";
    if (text !== b.textContent) b.textContent = text;
    if (b.disabled !== (busy || small)) b.disabled = busy || small;
    const message = busy
      ? "Locating dark profiles in this field…"
      : failed
        ? "Could not analyse this field. Try a smaller region."
        : small
          ? "Zoom out until both sides are at least 16 px."
          : large
            ? "View exceeds 1,536 px per side. Zoom in or count a smaller central field."
            : crowded
              ? "Too many candidates to review. Zoom in to count a smaller region."
              : result
                ? "Counts stay fixed as you move. Recount to analyse a new area."
                : "Count dark, nucleus-like profiles in the current view.";
    if ($("cellStatus").textContent !== message)
      $("cellStatus").textContent = message;
  }

  function reset() {
    generation++;
    owner = sid;
    busy = failed = false;
    result = null;
    selected = group = -1;
    page = 0;
    visible = [];
    $("cellResult").replaceChildren();
    status();
  }

  async function count(allowZoom) {
    if (busy) return;
    let box = viewport();
    if (Math.max(box[2], box[3]) > maxSide || result?.limited) {
      if (!allowZoom) return;
      const [x, y, width, height] = box;
      const factor = Math.min(0.55, 1250 / Math.max(width, height));
      const size = Math.min(width, height) * factor;
      frame([x + (width - size) / 2, y + (height - size) / 2, size, size], 1);
      box = viewport();
      // A wide screen can still exceed the limit after fitting a square.
      if (Math.max(box[2], box[3]) > maxSide) {
        const [a, b] = world(w / 2, h / 2);
        const ratio = 1240 / Math.max(w, h);
        frame(
          [a - (w * ratio) / 2, b - (h * ratio) / 2, w * ratio, h * ratio],
          1,
        );
        box = viewport();
      }
      redraw();
    }
    if (Math.min(box[2], box[3]) < 16 || Math.max(box[2], box[3]) > maxSide)
      return status();
    const seq = ++generation,
      target = sid;
    busy = true;
    failed = false;
    result = null;
    $("cellResult").replaceChildren();
    status();
    redraw();
    try {
      const fresh = await api("cells", { slide: target, box });
      if (generation !== seq || sid !== target) return;
      result = fresh;
      selected = group = -1;
      page = 0;
      render();
    } catch {
      if (generation === seq && sid === target) failed = true;
    } finally {
      if (generation === seq) {
        busy = false;
        status();
        redraw();
      }
    }
  }

  function choose(i) {
    selected = i;
    const obj = result.objects[i];
    page = Math.floor(visible.indexOf(i) / perPage);
    frame([obj.x - 100, obj.y - 100, 200, 200]);
    $("cellMarkers").checked = true;
    $("right").classList.remove("open");
    list();
    redraw();
  }

  function list() {
    const panel = $("cellObjects");
    panel.replaceChildren();
    if (!visible.length) {
      panel.append(el("p", "", "No candidates in this group."));
      return;
    }
    const nav = el("div", "cellNav");
    const from = page * perPage,
      to = Math.min(from + perPage, visible.length);
    nav.append(
      el("b", "", "Inspect"),
      el("span", "", from + 1 + "–" + to + " of " + visible.length),
    );
    for (const dir of [-1, 1]) {
      const b = button("", () => {
        page += dir;
        list();
      });
      b.append(icon(dir < 0 ? "left" : "right"));
      b.title = dir < 0 ? "Previous candidates" : "Next candidates";
      b.setAttribute("aria-label", b.title);
      b.disabled = dir < 0 ? !page : to === visible.length;
      nav.append(b);
    }
    panel.append(nav);
    for (const i of visible.slice(from, to)) {
      const obj = result.objects[i];
      const b = button("", () => choose(i), "cellObject cellType" + obj.group);
      b.classList.toggle("on", i === selected);
      b.append(
        el("i"),
        el("span", "", "#" + (i + 1)),
        el("b", "", result.classes[obj.group].name),
        el("span", "", obj.area + " px²"),
      );
      b.title = "Centre here · axis ratio " + obj.ratio.toFixed(2);
      panel.append(b);
    }
  }

  function filter(k) {
    group = k;
    selected = -1;
    page = 0;
    visible = result.objects.flatMap((o, i) =>
      k === -1 || o.group === k ? [i] : [],
    );
    document.querySelectorAll("#cells [data-group]").forEach((b) => {
      const active = Number(b.dataset.group) === k;
      b.classList.toggle("on", active);
      b.setAttribute("aria-pressed", String(active));
    });
    list();
    redraw();
  }

  function render() {
    const panel = $("cellResult");
    panel.replaceChildren();
    if (result.limited) return;
    const header = el("div", "cellSummary"),
      total = el("b", "", result.total.toLocaleString("en"));
    total.id = "cellTotal";
    header.append(total, el("span", "", "candidates"));
    const region = button("Show area", () => {
      frame(result.box);
      redraw();
    });
    region.id = "cellRegion";
    header.append(region);
    const bar = el("div", "cellShares");
    const line = el("div", "cellControls");
    const all = button("All shapes", () => filter(-1));
    all.dataset.group = "-1";
    const toggle = el("label"),
      input = el("input");
    input.type = "checkbox";
    input.checked = true;
    input.id = "cellMarkers";
    input.onchange = redraw;
    toggle.append(input, document.createTextNode("Markers"));
    line.append(all, toggle);
    panel.append(
      header,
      el(
        "small",
        "",
        result.box[2] + " × " + result.box[3] + " px · counted area",
      ),
      bar,
      line,
    );
    result.classes.forEach((c, k) => {
      const piece = el("i", "cellType" + k);
      piece.style.width = c.share * 100 + "%";
      bar.append(piece);
      const b = button("", () => filter(k), "cellGroup cellType" + k);
      b.dataset.group = String(k);
      b.append(
        el("i"),
        el("b", "", c.name),
        el("span", "", c.count.toLocaleString("en")),
        el("span", "", result.total ? (100 * c.share).toFixed(1) + "%" : "—"),
      );
      panel.append(b);
    });
    const objects = el("div");
    objects.id = "cellObjects";
    panel.append(objects);
    filter(-1);
  }

  function initCells() {
    const panel = $("cells");
    panel.classList.add("inset");
    const title = el("div", "cellTitle");
    title.append(el("b", "", "Nuclear shapes"), el("small", "", "Preview"));
    const run = button("Count this view", () => count(true));
    run.id = "cellRun";
    const note = el("p");
    note.id = "cellStatus";
    note.setAttribute("role", "status");
    const resultPanel = el("div");
    resultPanel.id = "cellResult";
    const help = el("details");
    help.append(
      el("summary", "", "How the counts work"),
      el(
        "p",
        "",
        "Local stain contrast separates dark profiles. Round has an axis ratio up to 1.4. Elongated starts at 2. Other falls between them. Edge profiles and extreme sizes are excluded. Shares use all candidates in the counted box.",
      ),
    );
    panel.append(
      title,
      el(
        "p",
        "",
        "Preliminary estimates by shape only. Stain, debris and touching nuclei can change counts. Cell types are unknown.",
      ),
      run,
      note,
      resultPanel,
      help,
    );
    canvas.addEventListener("pointerdown", (e) => {
      press =
        tab === "cells" && tool === "pan" && e.button === 0 ? cursor(e) : null;
    });
    canvas.addEventListener("click", (e) => {
      if (
        !press ||
        tab !== "cells" ||
        !result ||
        result.limited ||
        !$("cellMarkers").checked
      )
        return;
      const [x, y] = cursor(e);
      if (Math.hypot(x - press[0], y - press[1]) > 4) return;
      let distance = 8,
        nearest = -1;
      for (const i of visible) {
        const obj = result.objects[i],
          [a, b] = pos(obj.x, obj.y);
        const d = Math.hypot(a - x, b - y);
        if (d < distance) {
          distance = d;
          nearest = i;
        }
      }
      if (nearest >= 0) choose(nearest);
    });
  }

  function cellsTab() {
    if (owner !== sid) reset();
    status();
    if (!result && !busy) count(false);
    redraw();
  }

  function drawCells() {
    if (tab !== "cells") return;
    if (owner !== sid) reset();
    status();
    if (!result || result.limited) return;
    ctx.save();
    const [left, top, width, height] = result.box;
    ctx.strokeStyle = "#13212daa";
    ctx.lineWidth = 3;
    ctx.strokeRect(...pos(left, top), width * zoom, height * zoom);
    ctx.strokeStyle = "#f4f9ff";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(...pos(left, top), width * zoom, height * zoom);
    ctx.setLineDash([]);
    if ($("cellMarkers").checked) {
      const colors = result.classes.map((_, i) =>
        getComputedStyle(
          $("cellResult").querySelector(".cellGroup.cellType" + i),
        ).getPropertyValue("--dot"),
      );
      const r = Math.max(2.2, Math.min(4.2, 1.8 + zoom * 0.85));
      for (const i of visible) {
        const obj = result.objects[i],
          [x, y] = pos(obj.x, obj.y);
        if (x < -r || y < -r || x > w + r || y > h + r) continue;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = colors[obj.group];
        ctx.fill();
        ctx.lineWidth = 1.1;
        ctx.strokeStyle = "#09101bea";
        ctx.stroke();
        if (i === selected) {
          ctx.beginPath();
          ctx.arc(x, y, r + 7, 0, Math.PI * 2);
          ctx.lineWidth = 2.5;
          ctx.strokeStyle = "#071821";
          ctx.stroke();
          ctx.lineWidth = 1.5;
          ctx.strokeStyle = "#fff";
          ctx.stroke();
        }
      }
    }
    ctx.restore();
  }

  return { initCells, drawCells, cellsTab };
})();
