"use strict";
const $ = (id) => document.getElementById(id);
const paths = {
  help: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20M9 9a3 3 0 1 1 4 2.8c-1 .4-1 1-1 2M12 17v.2",
  export: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  hand: "M6 13V6a1.6 1.6 0 0 1 3.2 0v5-7a1.6 1.6 0 0 1 3.2 0v7-6a1.6 1.6 0 0 1 3.2 0v7-4a1.6 1.6 0 1 1 3.2 0v7a7 7 0 0 1-12 5l-4-6a1.6 1.6 0 0 1 2-2Z",
  search: "M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5M7 10h7m-3.5-3.5v7",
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
  target: "M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0M12 1v5m0 12v5M1 12h5m12 0h5M12 12h.2",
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
document.querySelectorAll("[data-icon]").forEach((b) => b.prepend(icon(b.dataset.icon)));
function el(tag, cls = "", text = "") {
  const e = document.createElement(tag);
  e.className = cls;
  e.textContent = text;
  return e;
}
function selectOptions(element, rows) {
  element.replaceChildren(...rows.map(([text, value]) => new Option(text, value)));
}
const token = location.hash.slice(1) || sessionStorage.getItem("access");
if (location.hash) {
  history.replaceState(null, "", "/");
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
  const response = await fetch("/api/" + url, init);
  if (!response.ok) {
    if (response.status === 401) {
      $("loading").hidden = false;
      $("loadText").textContent = "Open the private link from your server terminal to start this session.";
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
    latestField || (s.fields.length ? "Field " + (field + 1) + " / " + s.fields.length : "Overview");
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
  for (let y = Math.max(0, Math.floor(y0 / side)); y * side < Math.min(y1, slide().h); y++)
    for (let x = Math.max(0, Math.floor(x0 / side)); x * side < Math.min(x1, slide().w); x++) {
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
  if (mode !== "plain" && (mode === "pca" || data)) {
    ctx.save();
    ctx.globalAlpha = Number($("opacity").value) / 100;
    const side = m.stride * zoom;
    for (let i = 0; i < m.xy[sid].length; i++) {
      const [x, y] = pos(...m.xy[sid][i]);
      if (x < -side || y < -side || x > w + side || y > h + side) continue;
      const rgb = mapColour(sid, i);
      ctx.fillStyle = "rgb(" + rgb.join(",") + ")";
      ctx.fillRect(x - side / 2, y - side / 2, side + 0.35, side + 0.35);
    }
    ctx.restore();
  }
  if (!hideAll) {
    for (const layer of s.layers) {
      if (hidden.has(layer.id)) continue;
      for (const obj of layer.objects) overlay(layer, obj);
    }
    if (s.fields.length && s.fields[0].points?.length) {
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
  if (ref && sid === ref.slide) boxMark(ref, "#0e8b73", "Reference");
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
    if (mode !== "plain" && (mode === "pca" || data)) {
      g.globalAlpha = 0.88;
      m.xy[sid].forEach(([x, y], j) => {
        g.fillStyle = "rgb(" + mapColour(sid, j).join(",") + ")";
        g.fillRect(
          (x - m.stride / 2) * a,
          (y - m.stride / 2) * b,
          Math.max(m.stride * a, 1.5),
          Math.max(m.stride * b, 1.5),
        );
      });
      g.globalAlpha = 1;
    }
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
function mapColour(i, j) {
  if (mode === "pca") return model().rgb[i][j];
  const ratio = (data.scores[i][j] - data.lo) / Math.max(0.0001, data.hi - data.lo);
  return lib.palette[clamp(Math.round(ratio * (lib.palette.length - 1)), 0, lib.palette.length - 1)];
}
function distance(px) {
  const m = slide().mpp;
  if (!m) return Math.round(px) + " px";
  const um = px * m;
  return um >= 1000 ? Number((um / 1000).toFixed(2)) + " mm" : Number(um.toFixed(1)) + " µm";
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
    ctx.fill();
  } else if (layer.shape === "cross") {
    ctx.moveTo(x - 8, y);
    ctx.lineTo(x + 8, y);
    ctx.moveTo(x, y - 8);
    ctx.lineTo(x, y + 8);
  } else {
    ctx.arc(x, y, layer.shape === "outer" ? 15 : 9, 0, Math.PI * 2);
  }
  if (obj.unsure || obj.cut) ctx.setLineDash([4, 3]);
  ctx.strokeStyle = "#151c2abb";
  ctx.lineWidth = obj.poly ? 3.5 : 4.8;
  ctx.stroke();
  ctx.strokeStyle = layer.color;
  ctx.lineWidth = obj.poly ? 1.9 : 2.7;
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
    textTag(distance(Math.hypot(u - x, v - y)), (a + c) / 2, (b + e) / 2, "#214fb4");
  }
  ctx.restore();
}
function setTool(t) {
  tool = t;
  drag = null;
  canvas.classList.toggle("cross", t !== "pan");
  document.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("on", b.dataset.tool === t));
  $("category").hidden = t !== "box";
  $("hover").hidden = true;
  redraw();
}
function setMap(t) {
  mode = t;
  document.querySelectorAll("[data-map]").forEach((b) => b.classList.toggle("on", b.dataset.map === t));
  $("blend").hidden = t === "plain";
  $("pcaLabel").hidden = t !== "pca";
  $("legend").hidden = t !== "sim" || !data;
  if (data) {
    $("low").textContent = data.lo.toFixed(2);
    $("high").textContent = data.hi.toFixed(2);
  }
  redraw();
}
function setTab(t) {
  tab = t;
  document.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  $("matches").hidden = t !== "matches";
  $("findings").hidden = t !== "findings";
  $("models").hidden = t !== "models";
  if (t === "findings") findings();
  if (t === "models") compareModels();
}
function switchSlide(i) {
  request++;
  sid = i;
  field = 0;
  latestField = null;
  focus = null;
  layerCursor = {};
  drag = null;
  $("compareView").hidden = true;
  document.querySelectorAll(".slide").forEach((n, j) => n.classList.toggle("on", i === j));
  $("undo").disabled = !marks().length;
  renderLayers();
  caption();
  redraw();
}
function selectSlide(i) {
  switchSlide(i);
  home();
  if (tab === "matches") initial();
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
        s.fields.length ? s.fields.length + " field" + (s.fields.length === 1 ? "" : "s") : "Whole slide",
      ),
    );
    b.append(img, label, el("em", "", String(i + 1).padStart(2, "0")));
    b.onclick = () => selectSlide(i);
    $("slides").append(b);
  });
  $("nSlides").textContent = lib.slides.length;
}
function renderLayers() {
  const rows = $("layers");
  rows.replaceChildren();
  const layers = slide().layers.filter((l) => l.objects.length);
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
    b.append(chip, document.createTextNode(layer.name), el("span", "count", layer.objects.length));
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
  layerCursor[id] = j;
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
  document.querySelectorAll("#findingList .card").forEach((el, i) => el.classList.toggle("chosen", i === j));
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
    l?.detail || "No imported findings on this slide. Draw boxes or measure distances on the slide.";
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
  l.objects.forEach((o, j) => {
    const div = el("div", "card"),
      b = el("button"),
      im = el("img"),
      t = el("b", "", "#" + (j + 1));
    im.alt = "Finding " + (j + 1);
    im.dataset.route = "finding/" + sid + "/" + slide().layers.indexOf(l) + "/" + j;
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
      el("p", "", m.count.toLocaleString("en") + " indexed fields · " + m.dim + " dimensions"),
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
          document.createTextNode(lib.slides[hit.slide].label),
          el("span", "", hit.score.toFixed(3)),
        );
        b.onclick = () => {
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
      if (!strip.children.length) row.append(el("p", "", "No matches for this scope."));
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
    .forEach((el, i) => el.classList.toggle("chosen", data.matches[i] === chosen));
  redraw();
}
function compare(hit) {
  const pair = $("pair");
  pair.replaceChildren();
  $("compareTitle").textContent = "Same field size   ·   cosine " + hit.score.toFixed(3);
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
    block.append(img, el("b", "", t + " · " + lib.slides[r.slide].label), b);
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
  $("refLabel").textContent = source.label;
  $("refSize").textContent =
    model().size + " px" + (source.mpp ? " · " + Math.round(model().size * source.mpp) + " µm" : "");
  $("matchesLabel").textContent = data.matches.length + " closest matches";
  if (!data.matches.length)
    list.append(el("div", "empty", "No non-overlapping matches in this scope. Try All slides."));
  data.matches.forEach((hit, j) => {
    const div = el("div", "card"),
      b = el("button"),
      img = el("img"),
      p = el("button", "pair"),
      label = el("b", "", lib.slides[hit.slide].label);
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
    chosen = null;
    renderResults();
    setMap(mode);
    setTab("matches");
    $("compareView").hidden = true;
    const [a, b] = model().xy[i][ref.point];
    if (Math.hypot(a - x, b - y) > model().stride * 0.35)
      toast("Snapped to the nearest indexed field. The square shows the actual query.");
  } catch {
    if (request === seq)
      toast("No match here. Pick an indexed area in Features, or try switching off Centre features.");
  }
}
function repeat() {
  if (ref) search(ref.slide, ...model().xy[ref.slide][ref.point]);
  else initial();
}
function stats() {
  const m = model();
  $("stats").textContent =
    m.count.toLocaleString("en") + " fields · " + m.dim + " dimensions · " + m.size + " px";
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
  mid = idx;
  const [, d] = nearest(i, ...q);
  if (ref && (d > 0 || model().size !== lib.models[old].size)) {
    mid = old;
    $("model").value = String(old);
    toast("No identical field in that model. Select a shared reference from the starting field first.");
    return;
  }
  data = null;
  ref = null;
  chosen = null;
  stats();
  $("results").replaceChildren();
  $("compareView").hidden = true;
  if (d > 0) await initial();
  else await search(i, ...q);
  redraw();
}
function bindButtons() {
  document.querySelectorAll("[data-tool]").forEach((b) => (b.onclick = () => setTool(b.dataset.tool)));
  document.querySelectorAll("[data-map]").forEach((b) => (b.onclick = () => setMap(b.dataset.map)));
  document.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));
  $("scope").onchange = $("centered").onchange = repeat;
  $("model").onchange = changeModel;
  $("opacity").oninput = redraw;
  $("fit").onclick = () => {
    frame([0, 0, slide().w, slide().h], 0.94);
    latestField = "Whole slide";
    caption();
  };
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
    if (!marks().length) return toast("Draw a region or measure a distance on this slide first.");
    const i = sid;
    try {
      const json = await api("export", { slide: i, drawings: marks() });
      const url = URL.createObjectURL(new Blob([JSON.stringify(json)], { type: "application/geo+json" }));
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
  if (!text && mode === "sim" && data) {
    const [k, dist] = nearest(sid, x, y);
    if (dist < model().stride * 0.7) text = "Cosine " + data.scores[sid][k].toFixed(3);
  }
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
      drag.mark = { kind: tool, label: $("category").value, points: [x, y, x, y] };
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
      search(sid, ...world(u, v));
      setTool("pan");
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
    if (tool === "pan") search(sid, ...world(...cursor(e)));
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
      $("guide").open ||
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
async function start() {
  if (!token) {
    $("loadText").textContent = "Open the private link from your server terminal to start this session.";
    return;
  }
  try {
    lib = await api("library");
    $("study").textContent = lib.label;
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
    slideList();
    resize();
    new ResizeObserver(resize).observe($("stage"));
    bindButtons();
    pointers();
    switchSlide(0);
    home();
    setTool("pan");
    setMap("plain");
    setTab("matches");
    $("loading").hidden = true;
    await initial();
  } catch (e) {
    if (e.message !== "401")
      $("loadText").textContent = "Library unavailable. Check your connection and reopen the access link.";
  }
}
start();
