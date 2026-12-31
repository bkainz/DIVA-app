"use strict";
const $ = (id) => document.getElementById(id);
const paths = {
  help: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20M9 9a3 3 0 1 1 4 2.8c-1 .4-1 1-1 2M12 17v.2",
  export: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  hand: "M6 13V6a1.6 1.6 0 0 1 3.2 0v5-7a1.6 1.6 0 0 1 3.2 0v7-6a1.6 1.6 0 0 1 3.2 0v7-4a1.6 1.6 0 1 1 3.2 0v7a7 7 0 0 1-12 5l-4-6a1.6 1.6 0 0 1 2-2Z",
  search:
    "M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5M7 10h7m-3.5-3.5v7",
  ruler: "M2 16 16 2l6 6L8 22ZM6 12l3 3m0-6 2 2m1-5 3 3m0-6 2 2",
  box: "M4 4h16v16H4zM1 4h6M4 1v6m13 13h6m-3-3v6",
  undo: "M8 3 3 8l5 5M4 8h10a6 6 0 1 1 0 12h-4",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  fit: "M9 3H3v6m12-6h6v6M3 15v6h6m6 0h6v-6",
  panel: "M3 4h18v16H3zM9 4v16",
  left: "M15 5l-7 7 7 7",
  right: "M9 5l7 7-7 7",
  close: "M5 5l14 14m0-14L5 19",
  target:
    "M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0M12 1v5m0 12v5M1 12h5m12 0h5M12 12h.2",
  eye: "M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  blind: "M2 2l20 20M2 12Q6 6 7 7m3-2q7-1 12 7l-3 4M2 12q6 9 14 6",
  pair: "M2 4h8v16H2zM14 4h8v16h-8z",
};
function icon(name) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  el.setAttribute("viewBox", "0 0 24 24");
  el.setAttribute("aria-hidden", "true");
  el.innerHTML =
    '<path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="' +
    paths[name] +
    '"/>';
  return el;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((b) => b.prepend(icon(b.dataset.icon)));
function el(tag, cls = "", text = "") {
  const e = document.createElement(tag);
  e.className = cls;
  e.textContent = text;
  return e;
}
function selectOptions(element, rows) {
  element.replaceChildren(
    ...rows.map(([text, value]) => new Option(text, value)),
  );
}
const workspaceKey =
  new URLSearchParams(location.search).get("workspace") || "";
const token = location.hash.slice(1) || sessionStorage.getItem("access");
if (location.hash) {
  history.replaceState(null, "", "/" + location.search);
  sessionStorage.setItem("access", token);
}
async function api(url, data = null, asImage = false) {
  const init = {
    headers: { Authorization: "Bearer " + token },
    cache: "no-store",
    credentials: "omit",
    referrerPolicy: "no-referrer",
  };
  if (data) {
    init.method = "POST";
    init.body = JSON.stringify(data);
    init.headers["Content-Type"] = "application/json";
  }
  const scoped = workspaceKey && url.split("/")[0] !== "intake";
  if (scoped && !/^[a-f0-9]{32}$/.test(workspaceKey))
    throw new Error("Workspace");
  const prefix = scoped ? "/api/workspaces/" + workspaceKey + "/" : "/api/";
  const response = await fetch(prefix + url, init);
  if (!response.ok) {
    if (response.status === 401) {
      $("loading").hidden = false;
      $("loadText").textContent =
        "Open the private link from your server terminal to start this session.";
    }
    throw new Error(String(response.status));
  }
  return asImage ? await response.blob() : await response.json();
}
async function image(node, path) {
  try {
    const blob = await api(path, null, true),
      url = URL.createObjectURL(blob);
    node.onload = node.onerror = () => URL.revokeObjectURL(url);
    node.src = url;
  } catch {
    node.alt = "Unavailable";
  }
}
const canvas = $("canvas"),
  ctx = canvas.getContext("2d"),
  mini = $("mini");
let lib,
  sid = 0,
  mid = 0,
  tool = "pan",
  mode = "plain",
  data = null,
  chosen = null,
  ref = null,
  request = 0,
  field = 0,
  tab = "matches";
let w = 0,
  h = 0,
  dpr = 1,
  cx = 0,
  cy = 0,
  zoom = 1,
  drag = null,
  focus = null,
  layerCursor = {},
  hidden = new Set(),
  hideAll = false;
let tiles = new Map(),
  drawing = {},
  pendingDraw = false,
  toastTimer,
  latestField = null,
  failed = 0;
const slide = () => lib.slides[sid],
  model = () => lib.models[mid],
  marks = () => (drawing[sid] ??= []);
const clamp = (x, a, b) => Math.max(a, Math.min(x, b));
function toast(msg) {
  $("notice").textContent = msg;
  $("notice").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("notice").hidden = true), 3300);
}
function redraw() {
  if (!pendingDraw) {
    pendingDraw = true;
    requestAnimationFrame(() => {
      pendingDraw = false;
      if (lib) paint();
    });
  }
}
function resize() {
  const rect = canvas.getBoundingClientRect();
  w = Math.round(rect.width);
  h = Math.round(rect.height);
  dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = w * dpr;
  canvas.height = h * dpr;
  redraw();
}
function pos(x, y) {
  return [(x - cx) * zoom + w / 2, (y - cy) * zoom + h / 2];
}
function world(x, y) {
  return [(x - w / 2) / zoom + cx, (y - h / 2) / zoom + cy];
}
function cursor(e) {
  const r = canvas.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top];
}
function minZoom() {
  return Math.min(w / slide().w, h / slide().h) * 0.82;
}
function constrain() {
  cx = clamp(cx, 0, slide().w);
  cy = clamp(cy, 0, slide().h);
  zoom = clamp(zoom, minZoom(), 8);
}
function adjust(newZoom, x = w / 2, y = h / 2) {
  const [a, b] = world(x, y);
  zoom = clamp(newZoom, minZoom(), 8);
  cx = a - (x - w / 2) / zoom;
  cy = b - (y - h / 2) / zoom;
  constrain();
  redraw();
}
function frame(box, margin = 0.88) {
  const [x, y, a, b] = box;
  cx = x + a / 2;
  cy = y + b / 2;
  zoom = Math.min(w / a, h / b) * margin;
  focus = null;
  constrain();
  redraw();
}
function home() {
  const s = slide();
  field = 0;
  latestField = null;
  frame(s.fields[0]?.box || [0, 0, s.w, s.h]);
  caption();
}
function caption() {
  const s = slide();
  $("activeSlide").textContent = s.label;
  $("fieldLabel").textContent =
    latestField ||
    (s.fields.length && !s.fields[0].overview
      ? "Review " + (field + 1) + " / " + s.fields.length
      : "Overview");
  $("home").hidden = !s.fields.length || !!s.fields[0].overview;
  $("overview").classList.toggle("on", latestField === "Whole slide");
  $("home").classList.toggle("on", !latestField);
}
function tile(l, x, y) {
  const key = [sid, l, x, y].join("/");
  const entry = tiles.get(key);
  if (entry) {
    tiles.delete(key);
    tiles.set(key, entry);
    return entry.image;
  }
  const obj = {};
  tiles.set(key, obj);
  api("tile/" + key, null, true)
    .then((b) => createImageBitmap(b))
    .then((im) => {
      if (tiles.get(key) !== obj) {
        im.close();
        return;
      }
      obj.image = im;
      redraw();
    })
    .catch(() => {
      tiles.delete(key);
      if (!failed++) toast("A tile did not load. Zoom or pan to retry.");
    });
  while (tiles.size > 190) {
    const k = tiles.keys().next().value;
    tiles.get(k).image?.close();
    tiles.delete(k);
  }
  return null;
}
function drawLevel(l) {
  const step = 2 ** l,
    side = 512 * step;
  const [x0, y0] = world(0, 0),
    [x1, y1] = world(w, h);
  for (
    let y = Math.max(0, Math.floor(y0 / side));
    y * side < Math.min(y1, slide().h);
    y++
  )
    for (
      let x = Math.max(0, Math.floor(x0 / side));
      x * side < Math.min(x1, slide().w);
      x++
    ) {
      const im = tile(l, x, y);
      if (!im) continue;
      const [u, v] = pos(x * side, y * side),
        [a, b] = pos(x * side + im.width * step, y * side + im.height * step);
      ctx.drawImage(
        im,
        Math.floor(u),
        Math.floor(v),
        Math.ceil(a) - Math.floor(u),
        Math.ceil(b) - Math.floor(v),
      );
    }
}
function paint() {
  const s = slide(),
    m = model();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#283036";
  ctx.fillRect(0, 0, w, h);
  const l = clamp(Math.round(Math.log2(1 / (zoom * dpr))), 0, s.levels - 1);
  const [left, top] = pos(0, 0);
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, s.w * zoom, s.h * zoom);
  ctx.clip();
  ctx.fillStyle = "#f6f2f2";
  ctx.fillRect(left, top, s.w * zoom, s.h * zoom);
  const overview = tile(s.levels - 1, 0, 0);
  if (overview) ctx.drawImage(overview, left, top, s.w * zoom, s.h * zoom);
  if (l + 1 < s.levels - 1) drawLevel(l + 1);
  drawLevel(l);
  if (surface) {
    paintHeat(
      ctx,
      surface,
      left * dpr,
      top * dpr,
      zoom * dpr,
      zoom * dpr,
      Number($("opacity").value) / 100,
      smoothMode(),
    );
  }
  if (tab === "cells") drawCells();
  if (!hideAll) {
    for (const layer of s.layers) {
      if (hidden.has(layer.id)) continue;
      for (const obj of layer.objects) overlay(layer, obj);
    }
    if (s.fields.length && !s.fields[0].overview && $("reviewBoxes").checked) {
      ctx.save();
      ctx.setLineDash([6, 6]);
      ctx.strokeStyle = "#185c53b0";
      ctx.lineWidth = 1.5;
      for (const f of s.fields) {
        const [x, y, a, b] = f.box;
        ctx.strokeRect(...pos(x, y), a * zoom, b * zoom);
      }
      ctx.restore();
    }
  }
  if (ref && sid === ref.slide && mode !== "contrast") {
    if (mode === "sim" && useTokens() && anchor) {
      ctx.save();
      ctx.beginPath();
      ctx.arc(
        ...pos(...anchor),
        Math.max(6, 1.5 * m.detailStride * zoom),
        0,
        2 * Math.PI,
      );
      ctx.strokeStyle = "#141421";
      ctx.lineWidth = 5;
      ctx.stroke();
      ctx.strokeStyle = "white";
      ctx.lineWidth = 2.5;
      ctx.stroke();
      ctx.restore();
    } else boxMark(ref, "#0e8b73", "Reference");
  }
  if (chosen && sid === chosen.slide) boxMark(chosen, "#704fdf", "Match");
  if (focus) {
    const [x, y] = pos(...focus);
    ctx.save();
    ctx.strokeStyle = "#171d25";
    ctx.lineWidth = 3.5;
    ctx.beginPath();
    ctx.arc(x, y, 21, 0, 2 * Math.PI);
    ctx.stroke();
    ctx.strokeStyle = "white";
    ctx.lineWidth = 1.7;
    ctx.stroke();
    ctx.restore();
  }
  for (const d of marks()) drawMark(d);
  if (drag?.mark) drawMark(drag.mark);
  ctx.restore();
  $("zoom").textContent = Math.round(zoom * 100) + "%";
  $("mpp").textContent = s.mpp ? s.mpp.toFixed(3) + " µm/px" : "Pixel units";
  const unit = s.mpp || 1,
    ideal = (92 * unit) / zoom,
    base = 10 ** Math.floor(Math.log10(ideal));
  const step = ([1, 2, 5].filter((n) => n * base <= ideal).pop() || 1) * base;
  $("scaleText").textContent = distance(step / unit);
  $("scale").lastElementChild.style.width = (step / unit) * zoom + "px";
  if (!overview) {
    mini.width = 0;
    mini.height = 0;
  }
  if (overview) {
    const scale = Math.min(152 / s.w, 133 / s.h);
    mini.width = Math.round(s.w * scale) * 2;
    mini.height = Math.round(s.h * scale) * 2;
    mini.style.width = mini.width / 2 + "px";
    mini.style.height = mini.height / 2 + "px";
    const g = mini.getContext("2d");
    g.drawImage(overview, 0, 0, mini.width, mini.height);
    const a = mini.width / s.w,
      b = mini.height / s.h;
    if (surface) paintHeat(g, surface, 0, 0, a, b, 0.92, smoothMode());
    const [x, y] = world(0, 0);
    const r = [x * a, y * b, (w * a) / zoom, (h * b) / zoom];
    g.strokeStyle = "#0c2431";
    g.lineWidth = 5;
    g.strokeRect(...r);
    g.strokeStyle = "#31ebce";
    g.lineWidth = 3;
    g.strokeRect(...r);
  }
}
function distance(px) {
  const m = slide().mpp;
  if (!m) return Math.round(px) + " px";
  const um = px * m;
  return um >= 1000
    ? Number((um / 1000).toFixed(2)) + " mm"
    : Number(um.toFixed(1)) + " µm";
}
function textTag(t, x, y, bg) {
  ctx.font = "600 11px system-ui";
  const width = ctx.measureText(t).width + 14;
  x = clamp(x, 0, Math.max(0, w - width));
  ctx.fillStyle = bg;
  ctx.fillRect(x, y - 18, width, 19);
  ctx.fillStyle = "white";
  ctx.fillText(t, x + 7, y - 5);
}
function boxMark(r, col, label) {
  const [x, y] = pos(...model().xy[r.slide][r.point]),
    a = model().size * zoom;
  if (x + a / 2 < 0 || y + a / 2 < 0 || x - a / 2 > w || y - a / 2 > h) return;
  ctx.save();
  ctx.strokeStyle = "#ffffffdf";
  ctx.lineWidth = 4;
  ctx.strokeRect(x - a / 2, y - a / 2, a, a);
  ctx.strokeStyle = col;
  ctx.lineWidth = 2;
  ctx.strokeRect(x - a / 2, y - a / 2, a, a);
  if (a > 75 && a < 1.6 * w) textTag(label, x - a / 2, y - a / 2, col);
  ctx.restore();
}
function overlay(layer, obj) {
  const [x, y] = pos(obj.x, obj.y);
  const r = (obj.extent || 0) * zoom + 22;
  if (x < -r || y < -r || x > w + r || y > h + r) return;
  ctx.save();
  ctx.beginPath();
  if (obj.poly) {
    for (const [a, b] of obj.poly) ctx.lineTo(...pos(a, b));
    ctx.closePath();
    ctx.fillStyle = layer.color + "20";
    if (layer.shape !== "boundary") ctx.fill();
  } else if (layer.shape === "cross") {
    ctx.moveTo(x - 8, y);
    ctx.lineTo(x + 8, y);
    ctx.moveTo(x, y - 8);
    ctx.lineTo(x, y + 8);
  } else {
    ctx.arc(x, y, layer.shape === "outer" ? 15 : 9, 0, Math.PI * 2);
  }
  if (obj.unsure || obj.cut) ctx.setLineDash([4, 3]);
  const compact = obj.poly && zoom < 0.2 && layer.shape !== "boundary";
  if (!compact) {
    ctx.strokeStyle = "#151c2abb";
    ctx.lineWidth = obj.poly ? 3.5 : 4.8;
    ctx.stroke();
  }
  ctx.strokeStyle = layer.color;
  ctx.lineWidth = compact ? Math.max(0.5, 8 * zoom) : obj.poly ? 1.9 : 2.7;
  ctx.stroke();
  ctx.restore();
}
function drawMark(d) {
  const [x, y, u, v] = d.points,
    [a, b] = pos(x, y),
    [c, e] = pos(u, v);
  ctx.save();
  ctx.strokeStyle = "#144bae";
  ctx.lineWidth = 2.2;
  if (d.kind === "box") {
    ctx.strokeRect(a, b, c - a, e - b);
    ctx.fillStyle = "#2e60ff22";
    ctx.fillRect(a, b, c - a, e - b);
    textTag(d.label, Math.min(a, c), Math.min(b, e), "#214fb4");
  } else {
    ctx.beginPath();
    ctx.moveTo(a, b);
    ctx.lineTo(c, e);
    ctx.stroke();
    textTag(
      distance(Math.hypot(u - x, v - y)),
      (a + c) / 2,
      (b + e) / 2,
      "#214fb4",
    );
  }
  ctx.restore();
}
function setTool(t) {
  tool = t;
  drag = null;
  canvas.classList.toggle("cross", t !== "pan");
  document
    .querySelectorAll("[data-tool]")
    .forEach((b) => b.classList.toggle("on", b.dataset.tool === t));
  $("category").hidden = t !== "box";
  $("hover").hidden = true;
  redraw();
}
let mapSeq = 0,
  surface = null,
  values = null,
  fine = true,
  anchor = null;
let prediction = null,
  fitSeq = 0;
const smoothMode = () => $("smooth").checked;
const useTokens = () =>
  mode === "sim" || mode === "pca" ? !!model().detailStride && fine : false;

function contrastPalette() {
  const colours = [];
  for (let i = -64; i <= 64; i++) {
    const t = Math.abs(i / 64),
      end = i < 0 ? [255, 166, 42] : [0, 194, 255];
    colours.push(
      [15, 21, 33].map((c, k) => Math.round(c * (1 - t) + end[k] * t)),
    );
  }
  return colours;
}
function clearFit() {
  fitSeq++;
  prediction = null;
  $("report").replaceChildren();
  if (mode === "contrast") setMap("plain");
}
function setupContrast() {
  lib.slides.forEach((s, i) => {
    const row = el("label"),
      pick = el("select");
    selectOptions(pick, [
      ["Skip", 0],
      ["A", -1],
      ["B", 1],
    ]);
    pick.onchange = clearFit;
    row.append(document.createTextNode(i + 1 + " · " + displaySlide(i)), pick);
    $("assign").append(row);
  });
  $("fitContrast").onclick = async () => {
    clearFit();
    const seq = fitSeq,
      labels = Array.from(document.querySelectorAll("#assign select"), (n) =>
        Number(n.value),
      );
    const report = $("report");
    report.textContent = "Fitting held-out predictions…";
    try {
      const result = await api("contrast", { model: mid, labels });
      if (seq !== fitSeq || tab !== "contrast") return;
      prediction = result;
      report.textContent =
        "Held-out AUC " +
        result.auc.toFixed(2) +
        " · " +
        result.groups +
        " labelled groups";
      report.append(
        el(
          "p",
          "",
          "Orange favours A. Blue favours B. The mean field margin gives the slide margin. Select a result to inspect it.",
        ),
      );
      result.slides.forEach(({ margin }, i) => {
        const b = el(
          "button",
          margin < 0 ? "a" : "b",
          i + 1 + " · " + displaySlide(i),
        );
        b.append(
          el(
            "strong",
            "",
            (margin === 0 ? "Tie" : margin < 0 ? "A" : "B") +
              "  " +
              margin.toPrecision(3),
          ),
        );
        b.onclick = () => {
          switchSlide(i);
          $("fit").click();
          setMap("contrast");
        };
        report.append(b);
      });
      setMap("contrast");
      $("fit").click();
      report.scrollIntoView({ block: "nearest" });
    } catch {
      if (seq === fitSeq)
        report.textContent =
          "Assign at least two independent examples per class. Keep related slides in the same class.";
    }
  };
}
function fieldRange(scores) {
  const a = Float64Array.from(scores).sort();
  const lo = a[Math.floor((a.length - 1) * 0.05)],
    hi = a[Math.ceil((a.length - 1) * 0.99)];
  return hi > lo ? { lo, hi } : { lo: -1, hi: 1 };
}
async function refreshHeat() {
  const seq = ++mapSeq,
    m = model(),
    detail = useTokens();
  surface = values = null;
  $("legend").hidden = $("mapKey").hidden = true;
  $("resolution").hidden = mode === "plain" || mode === "contrast";
  selectOptions($("resolution"), [
    ...(m.detailStride
      ? [["Tokens · " + Number(m.detailStride.toFixed(1)) + " px", "token"]]
      : []),
    ["Fields · " + m.stride + " px", "field"],
  ]);
  $("resolution").value = detail ? "token" : "field";
  $("resolution").disabled = !m.detailStride;
  $("smoothWrap").hidden = mode === "plain";
  redraw();
  if (
    mode === "plain" ||
    (mode === "sim" && !data) ||
    (mode === "contrast" && !prediction)
  )
    return;
  $("mapKey").hidden = false;
  $("mapKey").textContent = "Preparing map…";
  const layer = { xy: m.xy[sid], stride: m.stride, palette: lib.palette };
  if (mode === "contrast") {
    Object.assign(layer, {
      scores: prediction.slides[sid].scores,
      lo: -prediction.limit,
      hi: prediction.limit,
      palette: contrastPalette(),
    });
  } else if (detail) {
    try {
      const loc = anchor || (ref && m.xy[ref.slide][ref.point]);
      const input = { model: mid, target: sid };
      if (mode === "sim")
        Object.assign(input, {
          slide: ref.slide,
          x: loc[0],
          y: loc[1],
          centered: $("centered").checked,
        });
      const result = await api(mode === "sim" ? "detail" : "features", input);
      if (seq !== mapSeq) return;
      Object.assign(layer, result);
    } catch {
      if (seq !== mapSeq) return;
      $("mapKey").textContent =
        "No token map here. Pick tissue or switch to Fields.";
      return;
    }
  } else if (mode === "pca") layer.rgb = m.rgb[sid];
  else {
    layer.scores = data.scores[sid];
    Object.assign(layer, fieldRange(layer.scores));
  }
  if (seq !== mapSeq) return;
  if (mode === "sim") {
    $("legend").hidden = false;
    $("low").textContent = "≤ " + layer.lo.toFixed(2);
    $("high").textContent = "≥ " + layer.hi.toFixed(2);
    $("legend").title = "Cosine similarity · slide percentiles 5 to 99";
  }
  $("mapKey").textContent =
    mode === "contrast"
      ? "Orange · A     |     Blue · B    ·    field margin"
      : layer.xy.length.toLocaleString("en") +
        (detail ? " tokens" : " fields") +
        " on slide · " +
        (mode === "sim" ? "less → more similar" : "shared PCA · RGB");
  values = layer;
  surface = heatSurface(layer, smoothMode());
  redraw();
}
function setMap(t) {
  mode = t;
  document
    .querySelectorAll("[data-map]")
    .forEach((b) => b.classList.toggle("on", b.dataset.map === t));
  $("blend").hidden = t === "plain";
  $("pcaLabel").hidden = t !== "pca";
  refreshHeat();
}
function pickHeat(i, x, y) {
  if (mode !== "sim") setMap("sim");
  search(i, x, y);
}
function nearestScore(x, y) {
  if (!values?.scores) return "";
  let j = -1,
    best = (values.stride * 0.8) ** 2;
  for (let i = 0; i < values.xy.length; i++) {
    const p = values.xy[i],
      d = (x - p[0]) ** 2 + (y - p[1]) ** 2;
    if (d < best) {
      best = d;
      j = i;
    }
  }
  if (j < 0) return "";
  return (
    (mode === "contrast"
      ? "Field margin "
      : useTokens()
        ? "Token cosine "
        : "Field cosine ") + values.scores[j].toFixed(3)
  );
}
function setTab(t) {
  if (t !== "contrast" && mode === "contrast") setMap("plain");
  tab = t;
  $("cells").hidden = t !== "cells";
  $("contrast").hidden = t !== "contrast";
  if (t === "cells") cellsTab();
  if (t === "contrast" && prediction) setMap("contrast");
  redraw();
  document
    .querySelectorAll("[data-tab]")
    .forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  $("matches").hidden = t !== "matches";
  $("findings").hidden = t !== "findings";
  $("models").hidden = t !== "models";
  if (t === "findings") findings();
  if (t === "models") compareModels();
}
// A host can replace a complete overlay set in the background. Keep camera,
// annotations and query intact. Never show an old ordinal as a new finding.
async function loadOverlays(i) {
  const s = lib.slides[i];
  if (s.loading) return;
  s.loading = true;
  try {
    const result = await api("overlays/" + i);
    if (result.revision < s.revision) return;
    const updated = !s.deferred;
    for (const layer of result.layers) {
      if (layer.defaultHidden && !knownLayers.has(layer.id))
        hidden.add(layer.id);
      knownLayers.add(layer.id);
    }
    Object.assign(s, result, { deferred: false });
    if (i !== sid) return;
    if (updated) {
      if (focus) {
        focus = null;
        latestField = "Updated overlays";
        caption();
      }
      toast("New overlay coverage available.");
    }
    layerCursor = {};
    renderLayers();
    redraw();
  } catch {
    if (i === sid) toast("Could not load overlays. Retrying shortly.");
  } finally {
    s.loading = false;
  }
}
let checking = false;
async function checkUpdates() {
  if (document.hidden || checking) return;
  checking = true;
  try {
    const info = await api("changes");
    for (const [i, revision] of info.revisions.entries()) {
      const s = lib.slides[i];
      if (s.revision !== revision || s.deferred) {
        if (i === sid) loadOverlays(i);
        else s.deferred = true;
      }
    }
    while (lib.models.length < info.strides.length) {
      const i = lib.models.length;
      const next = await api("models/" + i);
      lib.models.push(next);
      $("model").add(new Option(next.name, i));
      toast(next.name + " is ready.");
      if (tab === "models") compareModels();
    }
    info.strides.forEach((value, i) => {
      if (lib.models[i].detailStride === value) return;
      lib.models[i].detailStride = value;
      if (i === mid) {
        refreshHeat();
        toast("Fine token maps are ready for this model.");
      }
    });
  } catch {
    /* Retry on the next tick. The last verified view stays available. */
  } finally {
    checking = false;
  }
}
const groupMembers = (i) =>
  lib.cases
    ?.map((name, j) => (name === lib.cases[i] ? j : -1))
    .filter((j) => j >= 0) || [];
const grouped = (i) => !!lib.cases?.[i] && groupMembers(i).length > 1;
const displaySlide = (i) =>
  (lib.cases?.[i] ? lib.cases[i] + " · " : "") + lib.slides[i].label;
function showCase(i) {
  if (!lib.cases?.length) return;
  const members = groupMembers(i),
    isPanel = grouped(i);
  $("cases").value = String(members[0]);
  document
    .querySelectorAll(".slide")
    .forEach((node, j) => (node.hidden = !members.includes(j)));
  $("nSlides").textContent = members.length;
  $("caseInfo").hidden = false;
  $("caseInfo").textContent = isPanel
    ? "One biopsy · " +
      new Set(members.map((j) => lib.slides[j].label.split(" · ")[0])).size +
      " stains"
    : lib.cases[i]
      ? workspaceKey
        ? "One biopsy · 1 slide"
        : "Single example"
      : "Separate review examples";
}
function setScopeFor(i, reset = false) {
  const choice = $("scope").querySelector("[value=related]");
  choice.disabled = choice.hidden = !grouped(i);
  if (grouped(i) && reset) $("scope").value = "related";
  if (!grouped(i) && $("scope").value === "related") $("scope").value = "other";
}
function switchSlide(i) {
  request++;
  sid = i;
  showCase(i);
  if (lib.slides.length) refreshHeat();
  field = 0;
  latestField = null;
  focus = null;
  layerCursor = {};
  drag = null;
  $("compareView").hidden = true;
  document
    .querySelectorAll(".slide")
    .forEach((n, j) => n.classList.toggle("on", i === j));
  $("undo").disabled = !marks().length;
  if (slide().deferred) loadOverlays(i);
  renderLayers();
  caption();
  redraw();
}
function selectSlide(i) {
  switchSlide(i);
  home();
  if (tab === "matches" && mode !== "sim") initial();
  if (tab === "cells") cellsTab();
  $("left").classList.remove("open");
  $("right").classList.remove("open");
}
function slideList() {
  lib.slides.forEach((s, i) => {
    const b = el("button", "slide"),
      img = el("img");
    img.alt = "";
    image(img, "preview/" + i);
    const label = el("span");
    label.append(
      el("b", "", s.label),
      el(
        "small",
        "",
        s.fields.length && !s.fields[0].overview
          ? s.fields.length + " bookmark" + (s.fields.length === 1 ? "" : "s")
          : "Whole slide",
      ),
    );
    const number = lib.cases?.length ? groupMembers(i).indexOf(i) + 1 : i + 1;
    b.append(img, label, el("em", "", String(number).padStart(2, "0")));
    b.onclick = () => selectSlide(i);
    $("slides").append(b);
  });
  $("nSlides").textContent = lib.slides.length;
}
function renderLayers() {
  const rows = $("layers");
  rows.replaceChildren();
  const layers = slide().layers.filter((l) => l.objects.length);
  $("bookmarks").hidden =
    !slide().fields.length || !!slide().fields[0].overview;
  const coverage = $("coverage"),
    source = layers.find((l) => l.coverage)?.coverage;
  coverage.replaceChildren();
  coverage.hidden = !source && !slide().deferred;
  coverage.classList.toggle("complete", source?.scope === "slide");
  if (slide().deferred) coverage.textContent = "Loading overlays…";
  else if (source) {
    const label = {
      centre: "Local preview",
      field: "Review field only",
      slide: "Whole slide",
    }[source.scope];
    coverage.append(
      el("strong", "", source.label + " · " + label),
      document.createTextNode(source.detail),
    );
  }
  $("layerNote").textContent = layers.length
    ? "Contours and markers show separate sources. Dashed marks indicate uncertain or clipped findings."
    : "No reference overlays for this slide.";
  $("hide").hidden = $("hint").hidden = !layers.length;
  for (const layer of layers) {
    const off = hideAll || hidden.has(layer.id);
    const row = el("div", "layer" + (off ? " off" : "")),
      eye = el("button"),
      b = el("button"),
      chip = el("i", "chip");
    eye.append(icon(off ? "blind" : "eye"));
    eye.title = (off ? "Show " : "Hide ") + layer.name;
    eye.ariaLabel = eye.title;
    eye.onclick = () => {
      if (hideAll) {
        hidden = new Set(layers.map((l) => l.id));
        hideAll = false;
      }
      hidden.has(layer.id) ? hidden.delete(layer.id) : hidden.add(layer.id);
      renderLayers();
      redraw();
    };
    chip.style.borderColor = layer.color;
    b.append(
      chip,
      document.createTextNode(layer.name),
      el("span", "count", layer.objects.length),
    );
    b.title = layer.detail;
    b.onclick = () => {
      hidden.delete(layer.id);
      hideAll = false;
      renderLayers();
      $("findingType").value = layer.id;
      setTab("findings");
      jump(layer.id, 0);
      $("left").classList.remove("open");
    };
    row.append(eye, b);
    rows.append(row);
  }
  $("hide").textContent = hideAll ? "Show all" : "Hide all";
  const old = $("findingType").value;
  selectOptions(
    $("findingType"),
    layers.map((t) => [t.name + " · " + t.objects.length, t.id]),
  );
  if (layers.some((t) => t.id === old)) $("findingType").value = old;
  if (tab === "findings") findings();
}
function jump(id, j) {
  const layer = slide().layers.find((l) => l.id === id);
  if (!layer?.objects.length) return;
  const n = layer.objects.length;
  j = (j + n) % n;
  const previous = layerCursor[id] || 0;
  layerCursor[id] = j;
  if (Math.floor(previous / 100) !== Math.floor(j / 100)) findings();
  const o = layer.objects[j];
  hidden.delete(id);
  hideAll = false;
  const size = Math.max(o.extent * 3 || 0, model().size * 1.35);
  frame([o.x - size / 2, o.y - size / 2, size, size]);
  focus = [o.x, o.y];
  latestField = layer.name + " " + (j + 1) + " / " + n;
  caption();
  $("right").classList.remove("open");
  $("compareView").hidden = true;
  document
    .querySelectorAll("#findingList .card")
    .forEach((el, i) => el.classList.toggle("chosen", i === j % 100));
  redraw();
}
function step(n) {
  if (tab === "findings" && $("findingType").value) {
    const id = $("findingType").value;
    jump(id, (layerCursor[id] ?? 0) + n);
    return;
  }
  const s = slide();
  if (!s.fields.length) return home();
  field = (field + n + s.fields.length) % s.fields.length;
  frame(s.fields[field].box);
  latestField = null;
  caption();
  initial();
}
function findings() {
  const l = slide().layers.find((l) => l.id === $("findingType").value);
  $("findingList").replaceChildren();
  $("findingDesc").textContent =
    l?.detail ||
    "No imported findings on this slide. Draw boxes or measure distances on the slide.";
  if (!l) return;
  const obs = new IntersectionObserver(
    (entries) => {
      for (const e of entries)
        if (e.isIntersecting) {
          obs.unobserve(e.target);
          image(e.target, e.target.dataset.route);
        }
    },
    { root: $("right"), rootMargin: "100px" },
  );
  window.findingObserver?.disconnect();
  window.findingObserver = obs;
  const selected = layerCursor[l.id] || 0;
  const offset = Math.floor(selected / 100) * 100;
  const page = l.objects.slice(offset, offset + 100);
  if (l.objects.length > 100) {
    const pageButton = (title, index) => {
      const b = el("button", "", title);
      b.onclick = () => jump(l.id, index);
      $("findingList").append(b);
    };
    if (offset > 0) pageButton("Previous 100", offset - 100);
    if (offset + 100 < l.objects.length) pageButton("Next 100", offset + 100);
  }
  page.forEach((o, n) => {
    const j = offset + n;
    const div = el("div", "card"),
      b = el("button"),
      im = el("img"),
      t = el("b", "", "#" + (j + 1));
    im.alt = "Finding " + (j + 1);
    im.dataset.route =
      "finding/" +
      sid +
      "/" +
      slide().layers.indexOf(l) +
      "/" +
      j +
      "?revision=" +
      slide().revision;
    if (o.score != null) t.append(el("span", "", Number(o.score).toFixed(2)));
    else if (o.cut || o.unsure) t.append(el("span", "", "Check"));
    b.append(im, t);
    b.onclick = () => jump(l.id, j);
    div.append(b);
    $("findingList").append(div);
    obs.observe(im);
  });
}
let modelRequest = 0;
async function compareModels() {
  const seq = ++modelRequest,
    rows = $("rows");
  rows.replaceChildren();
  if (!ref) {
    rows.append(el("p", "empty", "Pick a reference field first."));
    return;
  }
  const src = ref.slide,
    [x, y] = model().xy[src][ref.point],
    size = model().size;
  for (const [k, m] of lib.models.entries()) {
    const row = el("div", "modelRow"),
      title = el("button", "", m.name),
      strip = el("div");
    row.append(
      title,
      el(
        "p",
        "",
        m.count.toLocaleString("en") +
          " indexed fields · " +
          m.dim +
          " dimensions",
      ),
    );
    rows.append(row);
    if (size !== m.size || !m.xy[src].some(([a, b]) => a === x && b === y)) {
      title.disabled = true;
      row.append(el("p", "", "No identical field. Pick a shared reference."));
      continue;
    }
    title.onclick = () => {
      $("model").value = String(k);
      changeModel();
    };
    try {
      const fresh = await api("search", {
        model: k,
        slide: src,
        x,
        y,
        centered: $("centered").checked,
        scope: $("scope").value,
      });
      if (seq !== modelRequest || tab !== "models") return;
      for (const hit of fresh.matches.slice(0, 3)) {
        const b = el("button"),
          img = el("img");
        img.alt = "Match";
        image(img, "patch/" + k + "/" + hit.slide + "/" + hit.point);
        b.append(
          img,
          document.createTextNode(displaySlide(hit.slide)),
          el("span", "", hit.score.toFixed(3)),
        );
        b.onclick = () => {
          clearFit();
          mid = k;
          $("model").value = String(k);
          data = fresh;
          ref = { slide: src, point: data.point };
          stats();
          renderResults();
          setTab("matches");
          setMap(mode);
          focusMatch(hit);
        };
        strip.append(b);
      }
      if (!strip.children.length)
        row.append(el("p", "", "No matches for this scope."));
      row.append(strip);
    } catch {
      row.append(el("p", "", "Search unavailable."));
    }
  }
}
function route(r) {
  return "patch/" + mid + "/" + r.slide + "/" + r.point;
}
function focusMatch(r) {
  const a = model().size * 1.95,
    [x, y] = model().xy[r.slide][r.point];
  switchSlide(r.slide);
  frame([x - a / 2, y - a / 2, a, a]);
  latestField = r === ref ? "Reference" : "Similar field";
  caption();
  chosen = r === ref ? null : r;
  $("right").classList.remove("open");
  document
    .querySelectorAll("#results .card")
    .forEach((el, i) =>
      el.classList.toggle("chosen", data.matches[i] === chosen),
    );
  redraw();
}
function compare(hit) {
  const pair = $("pair");
  pair.replaceChildren();
  $("compareTitle").textContent =
    "Same field size   ·   cosine " + hit.score.toFixed(3);
  for (const [r, t] of [
    [ref, "Reference"],
    [hit, "Match"],
  ]) {
    const block = el("div"),
      img = el("img"),
      b = el("button", "", "Open on slide");
    img.alt = t;
    image(img, route(r));
    b.onclick = () => focusMatch(r);
    block.append(img, el("b", "", t + " · " + displaySlide(r.slide)), b);
    pair.append(block);
  }
  $("compareView").hidden = false;
  $("right").classList.remove("open");
}
function renderResults() {
  const list = $("results");
  list.replaceChildren();
  const source = lib.slides[ref.slide],
    im = el("img");
  im.alt = "Reference field";
  image(im, route(ref));
  $("referenceImg").replaceChildren(im);
  $("refLabel").textContent = displaySlide(ref.slide);
  $("refSize").textContent =
    model().size +
    " px" +
    (source.mpp ? " · " + Math.round(model().size * source.mpp) + " µm" : "");
  $("matchesLabel").textContent = data.matches.length + " closest matches";
  if (!data.matches.length)
    list.append(
      el(
        "div",
        "empty",
        "No non-overlapping matches in this scope. Try All slides.",
      ),
    );
  data.matches.forEach((hit, j) => {
    const div = el("div", "card"),
      b = el("button"),
      img = el("img"),
      p = el("button", "pair"),
      label = el("b", "", displaySlide(hit.slide));
    img.alt = "Match " + (j + 1);
    image(img, route(hit));
    label.append(el("span", "", hit.score.toFixed(3)));
    b.append(img, el("span", "rank", String(j + 1).padStart(2, "0")), label);
    b.onclick = () => focusMatch(hit);
    p.title = "Compare side by side";
    p.ariaLabel = "Compare match " + (j + 1);
    p.append(icon("pair"));
    p.onclick = () => compare(hit);
    div.append(b, p);
    list.append(div);
  });
}
async function search(i, x, y) {
  setScopeFor(i);
  const seq = ++request;
  try {
    const fresh = await api("search", {
      model: mid,
      slide: i,
      x,
      y,
      centered: $("centered").checked,
      scope: $("scope").value,
    });
    if (request !== seq) return;
    data = fresh;
    ref = { slide: i, point: data.point };
    anchor = [x, y];
    chosen = null;
    renderResults();
    setMap(mode);
    setTab("matches");
    $("compareView").hidden = true;
    const [a, b] = model().xy[i][ref.point];
    if (!useTokens() && Math.hypot(a - x, b - y) > model().stride * 0.35)
      toast(
        "Snapped to the nearest indexed field. The square shows the actual query.",
      );
  } catch {
    if (request === seq)
      toast(
        "No match here. Pick an indexed area in Features, or try switching off Centre features.",
      );
  }
}
function repeat() {
  if (ref) search(ref.slide, ...(anchor || model().xy[ref.slide][ref.point]));
  else initial();
}
function stats() {
  const m = model();
  $("stats").textContent =
    m.count.toLocaleString("en") +
    " fields in library · " +
    m.dim +
    " dimensions · " +
    m.size +
    " px";
}
function nearest(i, x, y) {
  let d = Infinity,
    p = 0;
  model().xy[i].forEach(([a, b], k) => {
    const dd = (a - x) ** 2 + (b - y) ** 2;
    if (dd < d) {
      d = dd;
      p = k;
    }
  });
  return [p, Math.sqrt(d)];
}
function initial() {
  const s = slide(),
    f = s.fields[field],
    pt = f?.points?.find((p) => !p[2]);
  const [x, y] = pt || [cx, cy],
    p = nearest(sid, x, y)[0];
  return search(sid, ...model().xy[sid][p]);
}
async function changeModel() {
  const old = mid,
    idx = Number($("model").value),
    i = ref?.slide ?? sid;
  const q = ref ? model().xy[i][ref.point] : [cx, cy];
  clearFit();
  mid = idx;
  const [, d] = nearest(i, ...q);
  if (ref && (d > 0 || model().size !== lib.models[old].size)) {
    mid = old;
    $("model").value = String(old);
    toast(
      "No identical field in that model. Select a shared reference from the starting field first.",
    );
    return;
  }
  data = null;
  ref = null;
  chosen = null;
  stats();
  $("results").replaceChildren();
  $("compareView").hidden = true;
  if (d > 0) await initial();
  else await search(i, ...(anchor || q));
  redraw();
}
function bindButtons() {
  document
    .querySelectorAll("[data-tool]")
    .forEach((b) => (b.onclick = () => setTool(b.dataset.tool)));
  document
    .querySelectorAll("[data-map]")
    .forEach((b) => (b.onclick = () => setMap(b.dataset.map)));
  document
    .querySelectorAll("[data-tab]")
    .forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));
  $("scope").onchange = $("centered").onchange = repeat;
  $("model").onchange = changeModel;
  $("opacity").oninput = redraw;
  $("align").disabled = lib.slides.length < 2;
  $("align").onclick = () => openAlignment();
  $("smooth").onchange = () => {
    if (values) surface = heatSurface(values, smoothMode());
    redraw();
  };
  $("resolution").onchange = () => {
    fine = $("resolution").value === "token";
    refreshHeat();
  };
  $("mapFinding").onclick = () => {
    const id = $("findingType").value;
    const o = slide().layers.find((l) => l.id === id)?.objects[
      layerCursor[id] || 0
    ];
    if (o) pickHeat(sid, o.x, o.y);
  };
  $("cases").onchange = () => {
    setScopeFor(Number($("cases").value), true);
    setMap("plain");
    setTab("matches");
    selectSlide(Number($("cases").value));
    setMap("sim");
  };
  setupContrast();
  $("fit").onclick = () => {
    frame([0, 0, slide().w, slide().h], 0.94);
    latestField = "Whole slide";
    caption();
  };
  $("overview").onclick = $("fit").onclick;
  $("reviewBoxes").onchange = redraw;
  $("plus").onclick = () => adjust(zoom * 1.5);
  $("minus").onclick = () => adjust(zoom / 1.5);
  $("zoom").onclick = () => adjust(1);
  $("hide").onclick = () => {
    hideAll = !hideAll;
    renderLayers();
    redraw();
  };
  $("home").onclick = () => {
    home();
    initial();
  };
  $("previous").onclick = () => step(-1);
  $("next").onclick = () => step(1);
  $("referenceImg").onclick = () => {
    if (ref) focusMatch(ref);
  };
  $("change").onclick = () => {
    setTool("pick");
    $("right").classList.remove("open");
    toast("Click a tile on the slide to change the reference.");
  };
  $("closeCompare").onclick = () => {
    $("compareView").hidden = true;
  };
  $("findingType").onchange = () => {
    findings();
    jump($("findingType").value, 0);
  };
  $("showSlides").onclick = () => {
    $("right").classList.remove("open");
    $("left").classList.toggle("open");
  };
  $("showInspector").onclick = () => {
    $("left").classList.remove("open");
    $("right").classList.toggle("open");
  };
  $("closeInspector").onclick = () => $("right").classList.remove("open");
  $("info").onclick = () => $("guide").showModal();
  $("done").onclick = () => $("guide").close();
  $("undo").onclick = () => {
    marks().pop();
    $("undo").disabled = !marks().length;
    redraw();
  };
  $("export").onclick = async () => {
    if (!marks().length)
      return toast("Draw a region or measure a distance on this slide first.");
    const i = sid;
    try {
      const json = await api("export", { slide: i, drawings: marks() });
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(json)], { type: "application/geo+json" }),
      );
      const a = el("a");
      a.href = url;
      a.download = "regions-" + (i + 1) + ".geojson";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch {
      toast("Could not export these annotations.");
    }
  };
}
function inspect(x, y, u, v) {
  let text = "",
    d = 19;
  if (!hideAll)
    for (const l of slide().layers)
      if (!hidden.has(l.id))
        for (const o of l.objects) {
          const dist = Math.hypot(x - o.x, y - o.y) * zoom;
          if (dist < d) {
            text =
              l.name +
              (o.score != null ? " · " + Number(o.score).toFixed(2) : "") +
              (o.unsure ? " · unsure" : "");
            d = dist;
          }
        }
  if (!text) text = nearestScore(x, y);
  $("hover").hidden = !text;
  if (text) {
    $("hover").textContent = text;
    $("hover").style.left = clamp(u + 15, 2, w - 190) + "px";
    $("hover").style.top = clamp(v - 42, 2, h - 40) + "px";
  }
}
function inside(x, y) {
  return [clamp(x, 0, slide().w), clamp(y, 0, slide().h)];
}
function pointers() {
  canvas.onwheel = (e) => {
    e.preventDefault();
    adjust(zoom * Math.exp(-clamp(e.deltaY, -240, 240) * 0.003), ...cursor(e));
  };
  canvas.onpointerdown = (e) => {
    if (e.button !== 0 || drag) return;
    const [u, v] = cursor(e),
      [x, y] = inside(...world(u, v));
    drag = { id: e.pointerId, u, v, cx, cy, tool };
    canvas.setPointerCapture(e.pointerId);
    canvas.classList.add("active");
    $("hover").hidden = true;
    if (tool === "ruler" || tool === "box")
      drag.mark = {
        kind: tool,
        label: $("category").value,
        points: [x, y, x, y],
      };
    $("left").classList.remove("open");
    $("right").classList.remove("open");
  };
  canvas.onpointermove = (e) => {
    const [u, v] = cursor(e),
      [x, y] = world(u, v);
    if (!drag) {
      inspect(x, y, u, v);
      return;
    }
    if (e.pointerId !== drag.id) return;
    if (drag.mark) {
      drag.mark.points.splice(2, 2, ...inside(x, y));
    } else if (drag.tool === "pan") {
      cx = drag.cx - (u - drag.u) / zoom;
      cy = drag.cy - (v - drag.v) / zoom;
      constrain();
    }
    redraw();
  };
  canvas.onpointerleave = () => ($("hover").hidden = true);
  canvas.onpointerup = (e) => {
    if (!drag || drag.id !== e.pointerId) return;
    const [u, v] = cursor(e);
    canvas.classList.remove("active");
    if (drag.tool === "pick") {
      pickHeat(sid, ...world(u, v));
      setTool("pan");
    } else if (
      drag.tool === "pan" &&
      mode === "sim" &&
      tab !== "cells" &&
      Math.hypot(u - drag.u, v - drag.v) < 3
    ) {
      pickHeat(sid, ...world(u, v));
    } else if (drag.mark) {
      const m = drag.mark;
      const [x, y, a, b] = m.points;
      if (
        Math.hypot(x - a, y - b) * zoom > 4 &&
        (m.kind !== "box" || (a !== x && b !== y)) &&
        marks().length < 1000
      ) {
        marks().push(m);
        $("undo").disabled = false;
      }
    }
    drag = null;
    redraw();
  };
  canvas.onpointercancel = () => {
    drag = null;
    canvas.classList.remove("active");
    redraw();
  };
  canvas.ondblclick = (e) => {
    if (tool === "pan" && mode !== "sim") pickHeat(sid, ...world(...cursor(e)));
  };
  mini.onclick = (e) => {
    const r = mini.getBoundingClientRect();
    cx = (slide().w * (e.clientX - r.left)) / r.width;
    cy = (slide().h * (e.clientY - r.top)) / r.height;
    redraw();
  };
  document.onkeydown = (e) => {
    if (
      e.altKey ||
      e.ctrlKey ||
      e.metaKey ||
      document.querySelector("dialog[open]") ||
      ["INPUT", "SELECT"].includes(e.target.tagName)
    )
      return;
    const key = e.key.toLowerCase(),
      id = {
        s: "pick",
        m: "measure",
        b: "draw",
        v: "pan",
        h: "hide",
        f: "fit",
        arrowleft: "previous",
        arrowright: "next",
        "+": "plus",
        "-": "minus",
      }[key];
    if (key === "escape") {
      setTool("pan");
      $("compareView").hidden = true;
      $("left").classList.remove("open");
      $("right").classList.remove("open");
    }
    if (id) {
      $(id).click();
      e.preventDefault();
    }
  };
}
const knownLayers = new Set();
async function start() {
  if (!token) {
    $("loadText").textContent =
      "Open the private link from your server terminal to start this session.";
    return;
  }
  try {
    lib = await api("library?view=1");
    if (lib.intake) {
      $("intakeOpen").hidden = false;
      window.setupIntake({
        api,
        token,
        workspace: workspaceKey,
        dirty: () => Object.values(drawing).some((a) => a.length),
      });
    }
    if (workspaceKey) {
      $("casePanel").firstChild.textContent = "Current biopsy";
      $("cases").ariaLabel = "Current biopsy";
      $("scope").querySelector("[value=other]").hidden = true;
      $("scope").querySelector("[value=other]").disabled = true;
    }
    // Case libraries use the short study title as a product prefix.
    const [study, ...parts] = lib.label.split(" · ");
    const named = lib.cases?.length && parts.length && study.length <= 16;
    const brand = $("brandName").textContent;
    $("brandName").textContent = brand;
    document.title = brand + " · Tissue explorer";
    $("study").textContent = named ? parts.join(" · ") : lib.label;
    $("disclaimer").textContent = lib.notice;
    $("provenance").textContent = lib.notice;
    selectOptions(
      $("model"),
      lib.models.map((m, i) => [m.name, i]),
    );
    selectOptions(
      $("category"),
      lib.classes.map((n) => [n, n]),
    );
    if (lib.slides.length === 1) {
      $("scope").value = "same";
      $("scope").querySelector("[value=other]").disabled = true;
    }
    stats();
    if (lib.cases?.length) {
      $("casePanel").hidden = false;
      selectOptions(
        $("cases"),
        lib.cases.flatMap((s, i) => {
          if (lib.cases.indexOf(s) !== i) return [];
          const n = groupMembers(i).length;
          return [
            [
              s
                ? n > 1
                  ? s + " · " + n + " slides"
                  : displaySlide(i)
                : "Review examples",
              i,
            ],
          ];
        }),
      );
      setScopeFor(0, true);
      if (lib.cases.some((_, i) => grouped(i)))
        $("scope").querySelector("[value=other]").textContent =
          "Other patients";
    }
    for (const s of lib.slides) {
      for (const l of s.layers) knownLayers.add(l.id);
      for (const id of s.defaultOff || []) knownLayers.add(id);
    }
    hidden = new Set(
      lib.slides.flatMap(
        (s) =>
          s.defaultOff ||
          s.layers.filter((l) => l.defaultHidden).map((l) => l.id),
      ),
    );
    slideList();
    initCells();
    resize();
    new ResizeObserver(resize).observe($("stage"));
    bindButtons();
    pointers();
    switchSlide(0);
    home();
    setTool("pan");
    setMap(lib.models.some((m) => m.detailStride) ? "sim" : "plain");
    setTab("matches");
    $("loading").hidden = true;
    await initial();
    if (lib.liveLayers) {
      setInterval(checkUpdates, 30000);
      document.addEventListener("visibilitychange", checkUpdates);
    }
  } catch (e) {
    if (e.message !== "401")
      $("loadText").textContent =
        "Library unavailable. Check your connection and reopen the access link.";
  }
}
start();
