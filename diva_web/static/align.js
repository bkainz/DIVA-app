"use strict";

// Coordinates never leave this tab. Keys are scoped to one library and one
// ordered pair of slides. Reversing the pair also reverses its landmarks.
window.openAlignment = (() => {
  const sessions = new WeakMap();
  const colors = ["#51ead2", "#ffd16d", "#a9b5ff", "#ff8eac", "#84dcff", "#c5e886"];
  const reverse = ([x, y, u, v]) => [u, v, x, y];
  const within = (s, x, y) => Number.isFinite(x) && Number.isFinite(y) && x >= 0 && y >= 0 && x < s.w && y < s.h;
  const bound = (x, a, b) => Math.min(b, Math.max(a, x));

  // Least-squares, orientation-preserving similarity in slide pixels.
  // Centring before fitting keeps the estimate stable on large scans.
  function fit(points) {
    if (points.length < 2) return null;
    const means = [0, 0, 0, 0];
    for (const p of points) p.forEach((v, i) => (means[i] += v / points.length));
    const [x0, y0, u0, v0] = means;
    let norm = 0, dot = 0, cross = 0;
    for (const [x, y, u, v] of points) {
      norm += (x - x0) ** 2 + (y - y0) ** 2;
      dot += (x - x0) * (u - u0) + (y - y0) * (v - v0);
      cross += (x - x0) * (v - v0) - (y - y0) * (u - u0);
    }
    const a = dot / norm, b = cross / norm, scale = Math.hypot(a, b);
    if (!(norm > 0 && scale >= 0.0001 && scale <= 10000)) return null;
    const forward = (x, y) => [u0 + a * (x - x0) - b * (y - y0), v0 + b * (x - x0) + a * (y - y0)];
    const inverse = (u, v) => [
      x0 + (a * (u - u0) + b * (v - v0)) / (scale * scale),
      y0 + (a * (v - v0) - b * (u - u0)) / (scale * scale),
    ];
    let squared = 0;
    for (const [x, y, u, v] of points) {
      const [i, j] = forward(x, y);
      squared += (u - i) ** 2 + (v - j) ** 2;
    }
    return { forward, inverse, scale, angle: Math.atan2(b, a), rms: Math.sqrt(squared / points.length) };
  }

  return function openAlignment() {
    if (!lib || document.getElementById("alignment")) return;
    if (lib.slides.length < 2) return toast("Open at least two slides to compare sections.");
    const slides = lib.slides;
    if (!sessions.has(lib)) sessions.set(lib, new Map());
    const memory = sessions.get(lib);
    const pairs = (Array.isArray(lib.pairs) ? lib.pairs : []).filter((p) =>
      p && Number.isInteger(p.a) && Number.isInteger(p.b) && p.a !== p.b && slides[p.a] && slides[p.b] &&
      (p.local === undefined || typeof p.local === "boolean") &&
      Array.isArray(p.points) && p.points.length >= (p.local ? 1 : 2) && p.points.length <= (p.local ? 512 : 100) &&
      p.points.every((q) => Array.isArray(q) && q.length === 4 &&
        within(slides[p.a], q[0], q[1]) && within(slides[p.b], q[2], q[3])) &&
      (p.local || fit(p.points)));
    const partner = pairs.find((p) => p.a === sid || p.b === sid);
    const dialog = document.createElement("dialog");
    dialog.id = "alignment";
    dialog.setAttribute("aria-labelledby", "alTitle");
    dialog.innerHTML = [
      '<div class="alTop"><h2 id="alTitle">Compare slides</h2><b id="alStatus"></b>',
      '<span id="alStats"></span><button id="alClose" aria-label="Close comparison" title="Close (Esc)"></button></div>',
      '<div class="alTools"><button id="alAdd">Add pairs</button><button id="alUndo">Undo</button>',
      '<button id="alReset">Reset</button><button id="alRestore">Restore pairs</button>',
      '<span class="alSep"></span><label><input id="alMarks" type="checkbox" checked>Marks</label>',
      '<label><input id="alLines" type="checkbox" checked>Lines</label><span class="grow"></span>',
      '<button id="alFit">Fit both</button><button id="alLink">Link views</button></div>',
      '<div id="alGuide" role="status" aria-live="polite"></div>',
      '<div id="alGrid">',
      ...["A", "B"].map((letter) =>
        '<div class="alPane"><div class="alBar"><strong>' + letter + '</strong>' +
        '<select aria-label="Slide ' + letter + '"></select>' +
        '<button aria-label="Zoom out ' + letter + '"></button><output></output>' +
        '<button aria-label="Zoom in ' + letter + '"></button></div>' +
        '<div class="alView"><canvas tabindex="0" aria-label="Explore slide ' + letter + '"></canvas>' +
        '<button class="alRetry" hidden>Tile unavailable · Retry</button></div></div>'),
      '<canvas id="alOverlay" aria-hidden="true"></canvas></div>',
      '<div class="alFoot"><span id="alJumpLabel" hidden>Jump to paired region</span>',
      '<div id="alPairs" role="group" aria-label="Jump to landmark pair"></div>',
      '<span id="alWarning"></span></div>',
    ].join("");
    const get = (name) => dialog.querySelector("#al" + name);
    for (const [id, glyph] of [["Title", "pair"], ["Close", "close"], ["Add", "target"], ["Undo", "undo"], ["Fit", "fit"]])
      get(id).prepend(icon(glyph));
    document.body.append(dialog);
    dialog.showModal();
    const panes = [...dialog.querySelectorAll(".alPane")].map((node, i) => {
      const select = node.querySelector("select"), canvas = node.querySelector("canvas");
      slides.forEach((s, j) => select.add(new Option((lib.cases?.[j] ? lib.cases[j] + " · " : "") + (s.label || "Slide " + (j + 1)), j)));
      const peer = lib.cases?.[sid] ? lib.cases.findIndex((name,j) => j !== sid && name === lib.cases[sid]) : -1;
      const id = i === 0 ? sid : partner ? (partner.a === sid ? partner.b : partner.a) : peer >= 0 ? peer : (sid + 1) % slides.length;
      return { node, select, canvas, id, i, out: node.querySelector("output"), x: 0, y: 0, z: 1, angle: 0 };
    });
    const [A, B] = panes;
    let points, supplied, transform, key, linked, adding, pending, hover, drag, frameId, active = A;
    // Keep provisional regions out of the fit and out of manual undo history.
    // Even many good local correspondences need not share one transformation.
    let regions, local, selectedRegion;
    const visiblePairs = () => local ? regions : points;
    const cache = new Map(), loading = new Set(), missing = new Set(), queue = new Set();
    const overlay = get("Overlay");
    const show = (msg) => (get("Guide").textContent = msg);
    const isPreset = () => supplied.length > 0 && points.length === supplied.length && points.every((p, i) => p === supplied[i]);
    function save() {
      memory.set(key, { points: A.id < B.id ? points.slice() : points.map(reverse), linked, local, preset: isPreset() });
    }

    // A newly opened dialog can miss its first animation frame after a
    // resize. Without it no tiles are even requested. Keep one coalesced
    // fallback, cancelled on the normal frame and when the dialog closes.
    let frameTimer;
    function redraw() {
      if (frameId || !dialog.open) return;
      frameId = requestAnimationFrame(paint);
      frameTimer = setTimeout(() => {
        cancelAnimationFrame(frameId);
        paint();
      }, 150);
    }
    function sync(p) {
      if (!linked) return;
      if (p === B) {
        [A.x, A.y] = transform.inverse(B.x, B.y);
        A.z = B.z * transform.scale;
      } else {
        [B.x, B.y] = transform.forward(A.x, A.y);
        B.z = A.z / transform.scale;
      }
    }
    function extent(p) {
      const s = slides[p.id];
      if (!linked || p === B) return [0, 0, s.w, s.h];
      // Include B's rotated corners in A's frame. The companion may cover
      // more tissue than the reference or have different scanner margins.
      const t = slides[B.id];
      const corners = [[0, 0], [t.w, 0], [t.w, t.h], [0, t.h]].map((q) => transform.inverse(...q));
      const xs = corners.map((q) => q[0]), ys = corners.map((q) => q[1]);
      return [Math.min(0, ...xs), Math.min(0, ...ys), Math.max(s.w, ...xs), Math.max(s.h, ...ys)];
    }
    function minZoom(p) {
      const [x, y, u, v] = extent(p);
      return Math.min(p.canvas.clientWidth / (u - x), p.canvas.clientHeight / (v - y)) * 0.92;
    }
    function fitBoth() {
      if (local) highlightRegion(null);
      for (const p of panes) {
        const [x, y, u, v] = extent(p);
        p.x = (x + u) / 2;
        p.y = (y + v) / 2;
        p.z = minZoom(p);
      }
      sync(A);
      redraw();
    }
    function highlightRegion(index) {
      selectedRegion = index;
      [...get("Pairs").children].forEach((b, j) => b.setAttribute("aria-pressed", String(j === index)));
    }
    function jumpRegion(index) {
      const pair = regions[index];
      for (const p of panes) {
        p.x = pair[2 * p.i];
        p.y = pair[2 * p.i + 1];
        // Frame about two tile widths in each pane, or zoom into a small
        // slide. No orientation, offset or zoom is inferred from its peer.
        const view = Math.min(p.canvas.clientWidth, p.canvas.clientHeight);
        p.z = Math.min(12, Math.max(minZoom(p) * 2, view / 1024));
      }
      highlightRegion(index);
      redraw();
    }
    function setLinked(value) {
      linked = Boolean(value && !local && transform);
      B.angle = linked ? -transform.angle : 0;
      if (linked) {
        pending = null;
        adding = false;
        sync(A);
      }
      hover = drag = null;
      save();
      update();
    }
    function selectPair() {
      for (const p of panes) {
        p.select.value = String(p.id);
        p.angle = 0;
      }
      key = [A.id, B.id].sort((a, b) => a - b).join("/");
      const pair = pairs.find((p) => (p.a === A.id && p.b === B.id) || (p.a === B.id && p.b === A.id));
      const oriented = !pair ? [] : pair.a === A.id ? pair.points : pair.points.map(reverse);
      regions = pair?.local ? oriented : [];
      supplied = pair?.local ? [] : oriented;
      const entry = memory.get(key);
      local = regions.length > 0 && (!entry || entry.local);
      selectedRegion = null;
      points = !entry || entry.preset ? supplied.slice() : A.id < B.id ? entry.points.slice() : entry.points.map(reverse);
      transform = local ? null : fit(points);
      adding = linked = false;
      pending = null;
      setLinked(entry ? entry.linked : Boolean(supplied.length));
      fitBoth();
    }
    function update() {
      const n = visiblePairs().length, ready = Boolean(transform);
      dialog.dataset.linked = String(linked);
      dialog.dataset.adding = String(adding);
      dialog.dataset.local = String(local);
      get("Status").textContent = local ? "Local · unlinked" : linked ? "Registered · linked" : ready ? "Fit ready · unlinked" : "Unregistered";
      const label = n + (n === 1 ? " pair" : " pairs");
      get("Stats").textContent = local ? n + (n === 1 ? " provisional local match" : " provisional local matches") : ready
        ? (isPreset() ? "Supplied" : "Manual") + " · " + label + " · " +
          (transform.angle * 180 / Math.PI).toFixed(1) + "° · " + transform.scale.toFixed(3) + "× · " +
          (n === 2 ? "Two-point fit" : "RMS " + transform.rms.toFixed(1) + " px in B")
        : label + " · " + (n >= 2 ? "Use distinct positions" : "Two or more needed");
      get("Link").disabled = !ready || Boolean(pending);
      get("Link").textContent = linked ? "Unlink views" : "Link views";
      get("Link").setAttribute("aria-pressed", String(linked));
      get("Add").classList.toggle("on", adding);
      get("Add").setAttribute("aria-pressed", String(adding));
      get("Add").lastChild.textContent = local ? "Mark manually" : adding ? "Finish" : "Add pairs";
      get("Undo").hidden = local;
      get("Undo").disabled = local || (!pending && !n);
      get("Reset").disabled = !pending && !n;
      get("Reset").textContent = local ? "Clear regions" : "Reset";
      get("Restore").textContent = regions.length ? "Restore regions" : "Restore pairs";
      get("Restore").hidden = regions.length ? local : !supplied.length || isPreset();
      get("Marks").disabled = adding || !n;
      get("Lines").disabled = !get("Marks").checked || !n;
      panes.forEach((p) => p.node.classList.toggle("alNext", adding && p === (pending ? B : A)));
      if (local) {
        show("Choose a numbered region to centre both views. Linking is unavailable because local matches cannot align the whole slide.");
      } else if (adding) {
        show(pending ? "Now click the same landmark in B. Press Esc to cancel this point."
          : ready ? "Click another landmark in A or link the fitted views."
          : "Click a landmark in A, then its partner in B. Choose points far apart.");
      } else if (linked) {
        show("Drag or zoom either slide. The crosshair marks the estimated match. Check other structures to verify the fit.");
      } else if (ready) {
        show("Each slide moves independently. Link views to apply the landmark fit.");
      } else {
        show("Drag to pan and scroll to zoom independently. For known serial sections, use Add pairs to mark matching landmarks.");
      }
      get("Warning").textContent = local ? "Provisional matches can be wrong. Check both images." : supplied.length || regions.length
        ? "Landmark fits cannot correct local tissue distortion."
        : "Unrelated slides have no anatomical correspondence. Only align known serial sections.";
      const jumps = get("Pairs");
      get("JumpLabel").hidden = !local;
      jumps.setAttribute("aria-label", local ? "Jump to paired region" : "Jump to landmark pair");
      jumps.replaceChildren();
      visiblePairs().forEach(([x, y, u, v], j) => {
        const b = document.createElement("button");
        b.textContent = j + 1;
        b.title = b.ariaLabel = (local ? "Jump to paired region " : "Centre on pair ") + (j + 1);
        if (local) b.setAttribute("aria-pressed", String(j === selectedRegion));
        b.style.setProperty("--marker", colors[j % colors.length]);
        b.onclick = () => {
          if (local) return jumpRegion(j);
          A.x = x; A.y = y; B.x = u; B.y = v;
          sync(A);
          redraw();
        };
        jumps.append(b);
      });
      redraw();
    }

    // Each camera is expressed in its own slide's pixels. When linked, rotate
    // B into A's axes so corresponding structures track under the same cursor.
    function delta(p, dx, dy) {
      const c = Math.cos(p.angle), s = Math.sin(p.angle);
      return [(dx * c + dy * s) / p.z, (-dx * s + dy * c) / p.z];
    }
    function world(p, u, v) {
      const [x, y] = delta(p, u - p.canvas.clientWidth / 2, v - p.canvas.clientHeight / 2);
      return [p.x + x, p.y + y];
    }
    function screen(p, x, y) {
      const c = Math.cos(p.angle), s = Math.sin(p.angle);
      return [
        p.canvas.clientWidth / 2 + ((x - p.x) * c - (y - p.y) * s) * p.z,
        p.canvas.clientHeight / 2 + ((x - p.x) * s + (y - p.y) * c) * p.z,
      ];
    }
    function move(p, x, y) {
      p.x = x;
      p.y = y;
      if (linked && p === B) sync(B);
      const ref = linked ? A : p;
      const [left, top, right, bottom] = extent(ref);
      ref.x = bound(ref.x, left, right);
      ref.y = bound(ref.y, top, bottom);
      sync(A);
      redraw();
    }
    function magnify(p, factor, u = p.canvas.clientWidth / 2, v = p.canvas.clientHeight / 2) {
      const [x, y] = world(p, u, v), k = linked && p === B ? transform.scale : 1;
      const minimum = minZoom(linked ? A : p) * 0.45;
      p.z = bound(p.z * factor * k, minimum, Math.max(12, minimum)) / k;
      const [a, b] = world(p, u, v);
      move(p, p.x + x - a, p.y + y - b);
      hover = null;
    }
    function place(p, x, y) {
      if (p !== (pending ? B : A)) return show(pending ? "Complete this pair in B." : "Start a new pair in A.");
      if (!within(slides[p.id], x, y)) return show("Choose a landmark inside the slide.");
      if (points.length >= 100) return show("Limit reached. Finish or undo a pair.");
      if (points.some((q) => Math.hypot(x - q[p.i * 2], y - q[p.i * 2 + 1]) < 0.5))
        return show("Choose a different landmark. That location is already marked.");
      if (!pending) pending = [x, y];
      else {
        points.push([...pending, x, y]);
        pending = null;
        transform = fit(points);
        save();
      }
      update();
    }
    function interact(p) {
      const c = p.canvas;
      const cursor = (e) => {
        const r = c.getBoundingClientRect();
        return [e.clientX - r.left, e.clientY - r.top];
      };
      p.select.onchange = () => {
        const other = panes[1 - p.i], id = Number(p.select.value);
        if (id === other.id) other.id = p.id;
        p.id = id;
        selectPair();
      };
      const buttons = p.node.querySelectorAll(".alBar button");
      ["minus", "plus"].forEach((glyph, j) => {
        buttons[j].append(icon(glyph));
        buttons[j].onclick = () => magnify(p, j ? 1.5 : 1 / 1.5);
      });
      p.node.querySelector(".alRetry").onclick = () => { missing.clear(); redraw(); };
      c.onwheel = (e) => {
        e.preventDefault();
        active = p;
        magnify(p, Math.exp(-bound(e.deltaY, -240, 240) * 0.003), ...cursor(e));
      };
      c.onpointerdown = (e) => {
        if (drag || e.button !== 0) return;
        active = p;
        const [u, v] = cursor(e);
        drag = { id: e.pointerId, u, v, x: p.x, y: p.y, moved: false };
        c.setPointerCapture(e.pointerId);
      };
      c.onpointermove = (e) => {
        const [u, v] = cursor(e);
        hover = { p, u, v };
        if (drag?.id === e.pointerId) {
          const du = u - drag.u, dv = v - drag.v;
          if (!drag.moved && Math.hypot(du, dv) < 4) return;
          drag.moved = true;
          const [dx, dy] = delta(p, du, dv);
          move(p, drag.x - dx, drag.y - dy);
        } else if (linked || pending) redraw();
      };
      c.onpointerleave = () => { hover = null; redraw(); };
      c.onpointerup = (e) => {
        if (drag?.id !== e.pointerId) return;
        const [u, v] = cursor(e);
        if (adding && !drag.moved && Math.hypot(u - drag.u, v - drag.v) < 4) place(p, ...world(p, u, v));
        drag = null;
      };
      c.onpointercancel = () => { hover = drag = null; redraw(); };
      c.onfocus = () => (active = p);
    }

    // Keep an overview behind the visible pyramid tiles. Only the six active
    // fetches survive a camera move. Queued work is rebuilt from the new view.
    function fetchTiles() {
      while (queue.size && loading.size < 6 && dialog.open) {
        const path = queue.values().next().value;
        queue.delete(path);
        loading.add(path);
        api("tile/" + path, null, true)
          .then((blob) => createImageBitmap(blob))
          .then((image) => {
            if (!dialog.open) return image.close();
            cache.set(path, image);
            while (cache.size > 144) {
              const old = cache.keys().next().value;
              cache.get(old).close();
              cache.delete(old);
            }
          })
          .catch(() => missing.add(path))
          .finally(() => { loading.delete(path); fetchTiles(); redraw(); });
      }
    }
    function context(c) {
      const d = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.round(d * c.clientWidth), h = Math.round(d * c.clientHeight);
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      const g = c.getContext("2d");
      g.setTransform(d, 0, 0, d, 0, 0);
      g.clearRect(0, 0, c.clientWidth, c.clientHeight);
      return g;
    }
    function render(p) {
      const c = p.canvas, g = context(c), w = c.clientWidth, h = c.clientHeight, s = slides[p.id];
      if (!w || !h) return;
      const corners = [[0, 0], [w, 0], [w, h], [0, h]].map(([u, v]) => world(p, u, v));
      const xs = corners.map((q) => q[0]), ys = corners.map((q) => q[1]);
      const x0 = Math.max(0, Math.min(...xs)), x1 = Math.min(s.w, Math.max(...xs));
      const y0 = Math.max(0, Math.min(...ys)), y1 = Math.min(s.h, Math.max(...ys));
      let bad = false;
      function tile(l, x, y) {
        const path = [p.id, l, x, y].join("/");
        if (missing.has(path)) { bad = true; return; }
        if (loading.has(path)) return;
        const im = cache.get(path);
        if (!im) { queue.add(path); return; }
        cache.delete(path);
        cache.set(path, im);
        const step = 2 ** l;
        g.drawImage(im, x * 512 * step, y * 512 * step, im.width * step + 0.4 / p.z, im.height * step + 0.4 / p.z);
      }
      g.save();
      g.translate(w / 2, h / 2);
      g.rotate(p.angle);
      g.scale(p.z, p.z);
      g.translate(-p.x, -p.y);
      g.beginPath();
      g.rect(0, 0, s.w, s.h);
      g.clip();
      g.fillStyle = "#f4eff1";
      g.fillRect(0, 0, s.w, s.h);
      const last = s.levels - 1;
      tile(last, 0, 0);
      let level = bound(Math.round(Math.log2(w / (p.z * c.width))), 0, last);
      let side = 512 * 2 ** level;
      while (level < last && (Math.ceil((x1 - x0) / side) + 1) * (Math.ceil((y1 - y0) / side) + 1) > 60) {
        level++;
        side *= 2;
      }
      if (level !== last)
        for (let y = Math.floor(y0 / side); y * side < y1; y++)
          for (let x = Math.floor(x0 / side); x * side < x1; x++) tile(level, x, y);
      g.restore();
      p.out.textContent = Number((p.z * 100).toFixed(p.z < 0.1 ? 2 : 0)) + "%";
      p.node.querySelector(".alRetry").hidden = !bad;
    }
    function drawLandmarks() {
      const g = context(overlay), root = overlay.getBoundingClientRect();
      const bounds = panes.map((p) => p.canvas.getBoundingClientRect());
      function locate(p, x, y) {
        const [u, v] = screen(p, x, y), rect = bounds[p.i];
        if (u < 0 || v < 0 || u >= rect.width || v >= rect.height) return null;
        return [rect.left - root.left + u, rect.top - root.top + v];
      }
      function line(q, r, color) {
        if (!q || !r) return;
        g.lineWidth = 1.6;
        g.setLineDash([6, 5]);
        g.strokeStyle = "#15202ab0";
        g.beginPath();
        g.moveTo(...q);
        g.lineTo(...r);
        g.stroke();
        g.lineDashOffset = 5;
        g.strokeStyle = color;
        g.stroke();
        g.lineDashOffset = 0;
        g.setLineDash([]);
      }
      function marker(q, color, index) {
        if (!q) return;
        g.save();
        g.translate(...q);
        g.lineWidth = 3.5;
        g.strokeStyle = "#0e1c29";
        g.beginPath();
        g.arc(0, 0, 7, 0, Math.PI * 2);
        g.stroke();
        g.strokeStyle = color;
        g.lineWidth = 2;
        g.stroke();
        g.fillStyle = "#0e1c29";
        g.beginPath();
        g.arc(12, -12, 10, 0, Math.PI * 2);
        g.fill();
        g.fillStyle = color;
        g.font = "700 11px system-ui";
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillText(String(index + 1), 12, -12);
        g.restore();
      }
      if (get("Marks").checked) {
        const coords = visiblePairs().map(([x, y, u, v]) => [locate(A, x, y), locate(B, u, v)]);
        if (pending) coords.push([locate(A, ...pending), null]);
        if (get("Lines").checked)
          coords.forEach(([q, r], i) => line(q, r, colors[i % colors.length]));
        if (pending && hover?.p === B)
          line(coords.at(-1)[0], locate(B, ...world(B, hover.u, hover.v)), colors[points.length % colors.length]);
        coords.forEach((pair, j) => pair.forEach((q) => marker(q, colors[j % colors.length], j)));
      }
      if (linked && hover) {
        const { p, u, v } = hover, point = world(p, u, v);
        const other = panes[1 - p.i], partner = (p === A ? transform.forward : transform.inverse)(...point);
        if (!within(slides[p.id], ...point) || !within(slides[other.id], ...partner)) return;
        for (const q of [locate(p, ...point), locate(other, ...partner)]) {
          if (!q) continue;
          const [x, y] = q;
          g.beginPath();
          for (const t of [-1, 1]) {
            g.moveTo(x + t * 5, y); g.lineTo(x + t * 17, y);
            g.moveTo(x, y + t * 5); g.lineTo(x, y + t * 17);
          }
          g.strokeStyle = "#122434";
          g.lineWidth = 3.5;
          g.stroke();
          g.strokeStyle = "#fff";
          g.lineWidth = 1.5;
          g.stroke();
        }
      }
    }
    function paint() {
      clearTimeout(frameTimer);
      frameId = 0;
      if (!dialog.open) return;
      queue.clear();
      panes.forEach(render);
      drawLandmarks();
      fetchTiles();
    }

    get("Add").onclick = () => {
      local = false;
      adding = !adding;
      pending = null;
      get("Marks").checked = true;
      setLinked(false);
    };
    get("Link").onclick = () => setLinked(!linked);
    get("Fit").onclick = fitBoth;
    get("Marks").onchange = get("Lines").onchange = update;
    get("Undo").onclick = () => {
      if (pending) pending = null;
      else points.pop();
      transform = fit(points);
      setLinked(linked);
    };
    get("Reset").onclick = () => {
      local = false;
      points = [];
      pending = transform = null;
      adding = false;
      setLinked(false);
      fitBoth();
    };
    get("Restore").onclick = () => {
      local = regions.length > 0;
      adding = false;
      pending = null;
      points = supplied.slice();
      transform = local ? null : fit(points);
      get("Marks").checked = true;
      setLinked(!local);
      fitBoth();
    };
    get("Close").onclick = () => dialog.close();
    dialog.onkeydown = (e) => {
      e.stopPropagation();
      if (e.altKey || e.ctrlKey || e.metaKey || e.target.tagName === "SELECT") return;
      if (e.key.toLowerCase() === "f") fitBoth();
      if (e.key === "+" || e.key === "-") magnify(active, e.key === "+" ? 1.5 : 1 / 1.5);
    };
    dialog.oncancel = (e) => {
      if (pending) { e.preventDefault(); pending = null; update(); }
    };
    const observer = new ResizeObserver(redraw);
    dialog.onclose = () => {
      observer.disconnect();
      clearTimeout(frameTimer);
      cancelAnimationFrame(frameId);
      queue.clear();
      for (const im of cache.values()) im.close();
      cache.clear();
      dialog.remove();
    };
    panes.forEach(interact);
    selectPair();
    // Start from the user's current region during independent comparison.
    // The supplied registration opens at overview scale to show its support.
    if (!linked && !local && within(slides[sid], cx, cy) && zoom > 0) {
      A.x = cx; A.y = cy; A.z = zoom;
    }
    observer.observe(get("Grid"));
    get("Close").focus();
  };
})();
