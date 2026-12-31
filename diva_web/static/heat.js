"use strict";
// Sparse, fixed world-space tiles. Interpolate the cosine *before* applying
// the palette. Nothing contributes outside one sample spacing. Non-grid
// positions, missing neighbours and disjoint tissue islands are intentional.
function heatSurface({ xy, stride, scores, rgb, lo, hi, palette }, smooth) {
  const scale = smooth ? (xy.length > 20000 ? 4 : 10) : 2;
  const cells = 32,
    pixels = cells * scale,
    side = cells * stride;
  const groups = new Map(),
    cache = new Map();
  const channels = rgb ? 3 : 1;
  const padding = smooth ? 1 + 1 / scale : 0.5;
  xy.forEach(([x, y], i) => {
    const u = x / stride,
      v = y / stride;
    for (
      let b = Math.floor((v - padding) / cells);
      b <= Math.floor((v + padding) / cells);
      b++
    ) {
      for (
        let a = Math.floor((u - padding) / cells);
        a <= Math.floor((u + padding) / cells);
        a++
      ) {
        const key = a + "/" + b;
        if (!groups.has(key)) groups.set(key, { a, b, points: [] });
        groups.get(key).points.push(i);
      }
    }
  });
  const n = pixels + 2;
  function raster({ a, b, points }) {
    // One texel of shared border for bilinear sampling along tile edges.
    const dest = document.createElement("canvas");
    dest.width = dest.height = n;
    const g = dest.getContext("2d"),
      image = g.createImageData(n, n);
    const weights = new Float32Array(n * n),
      sums = new Float32Array(n * n * channels);
    const r = smooth ? scale : scale / 2;
    for (const i of points) {
      const x = (xy[i][0] / stride - a * cells) * scale + 0.5;
      const y = (xy[i][1] / stride - b * cells) * scale + 0.5;
      for (let j = Math.max(0, Math.ceil(y - r)); j < Math.min(n, y + r); j++) {
        for (
          let k = Math.max(0, Math.ceil(x - r));
          k < Math.min(n, x + r);
          k++
        ) {
          const t = smooth ? 1 - ((k - x) ** 2 + (j - y) ** 2) / (r * r) : 1;
          if (t <= 0) continue;
          const p = j * n + k,
            wt = t * t;
          weights[p] += wt;
          if (rgb) {
            for (let c = 0; c < 3; c++) sums[3 * p + c] += wt * rgb[i][c];
          } else sums[p] += wt * scores[i];
        }
      }
    }
    for (let p = 0; p < n * n; p++) {
      const weight = weights[p];
      if (!weight) continue;
      const q = p * 4;
      if (rgb) {
        for (let c = 0; c < 3; c++)
          image.data[q + c] = sums[p * 3 + c] / weight;
      } else {
        const f = (sums[p] / weight - lo) / Math.max(1e-6, hi - lo);
        const col =
          palette[
            Math.round(Math.max(0, Math.min(1, f)) * (palette.length - 1))
          ];
        for (let c = 0; c < 3; c++) image.data[q + c] = col[c];
      }
      image.data[q + 3] = 255 * Math.min(1, weight * 1.6);
    }
    g.putImageData(image, 0, 0);
    return dest;
  }
  return function draw(g, left, top, sx, sy) {
    g.save();
    g.imageSmoothingEnabled = smooth;
    for (const [key, group] of groups) {
      const x = Math.round(left + group.a * side * sx),
        y = Math.round(top + group.b * side * sy);
      const x1 = Math.round(left + (group.a + 1) * side * sx);
      const y1 = Math.round(top + (group.b + 1) * side * sy);
      if (
        x >= g.canvas.width ||
        y >= g.canvas.height ||
        x1 <= 0 ||
        y1 <= 0 ||
        x1 <= x ||
        y1 <= y
      )
        continue;
      let tile = cache.get(key);
      if (!tile) {
        tile = raster(group);
        cache.set(key, tile);
        if (cache.size * n * n > 12000000)
          cache.delete(cache.keys().next().value);
      }
      g.drawImage(tile, 1, 1, pixels, pixels, x, y, x1 - x, y1 - y);
    }
    g.restore();
  };
}

// A display mask, never an input to the similarity calculation. Sample the
// unannotated brightfield image at reduced resolution to feather near-white glass.
const heatLayer = document.createElement("canvas"),
  glass = document.createElement("canvas");
function paintHeat(target, draw, left, top, sx, sy, alpha, smooth) {
  if (!alpha || !target.canvas.width || !target.canvas.height) return;
  const source = target.canvas;
  const ratio = Math.min(1, 2000 / Math.max(source.width, source.height));
  const dw = Math.max(1, Math.round(source.width * ratio));
  const dh = Math.max(1, Math.round(source.height * ratio));
  if (heatLayer.width !== dw) heatLayer.width = dw;
  if (heatLayer.height !== dh) heatLayer.height = dh;
  const g = heatLayer.getContext("2d");
  g.clearRect(0, 0, dw, dh);
  draw(g, left * ratio, top * ratio, sx * ratio, sy * ratio);
  if (smooth) {
    const mw = Math.ceil(dw / 3),
      mh = Math.ceil(dh / 3);
    if (glass.width !== mw) glass.width = mw;
    if (glass.height !== mh) glass.height = mh;
    const mask = glass.getContext("2d", { willReadFrequently: true });
    mask.drawImage(source, 0, 0, mw, mh);
    const img = mask.getImageData(0, 0, mw, mh),
      px = img.data;
    for (let p = 0; p < px.length; p += 4) {
      const dark = 249 - Math.min(px[p], px[p + 1], px[p + 2]);
      px[p + 3] = dark * 11;
    }
    mask.putImageData(img, 0, 0);
    g.save();
    g.globalCompositeOperation = "destination-in";
    g.drawImage(glass, 0, 0, dw, dh);
    g.restore();
  }
  target.save();
  target.resetTransform();
  target.globalAlpha = alpha;
  target.imageSmoothingEnabled = smooth;
  target.drawImage(heatLayer, 0, 0, source.width, source.height);
  target.restore();
}
