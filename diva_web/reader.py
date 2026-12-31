"""Read-only web pyramid backed by DIVA's slide decoder.

All public locations are full-resolution pixels. Web levels halve at each
step even if the scanner stored a different set of resolutions. Only the
slide pyramid is exposed, never the label, macro photograph or file metadata.
"""

import math
import random
import threading
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageDraw

from workbench.slides import TILE, RealSlide


class Slide:
    """One reader shared by the tile workers, with a safe shutdown barrier."""

    def __init__(self, path, *, reader=RealSlide):
        self._slide = reader(path)
        self._lock = threading.Condition()
        self._users = 0
        self._closed = False
        self._handle = self._slide.open()
        if self._handle is None or self._slide.error:
            self.close()
            raise ValueError("Cannot open this slide with the installed readers")
        self.width, self.height = self._slide.width, self._slide.height
        self.mpp = self._slide.mpp
        w, h = self.width, self.height
        self.levels = [(w, h)]
        while max(w, h) > TILE:
            w, h = (w + 1) // 2, (h + 1) // 2
            self.levels.append((w, h))

    @contextmanager
    def _reading(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Slide is closed")
            self._users += 1
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                self._lock.notify_all()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._lock.wait_for(lambda: not self._users)
            # Some DIVA adapters own a TiffFile instead of exposing close().
            handle = self._handle
            close = getattr(handle, "close", None) or getattr(getattr(handle, "tf", None), "close", None)
            if close:
                close()
            self._handle = self._slide = None

    def _native(self, level, col, row):
        w, h, raw = self._slide.read_tile_bgrx(level, col, row)
        return Image.frombytes("RGB", (w, h), bytes(raw), "raw", "BGRX")

    def tile(self, level, col, row):
        """One RGB tile with no padding on the lower or right edge."""
        if not all(type(v) is int and v >= 0 for v in (level, col, row)) or level >= len(self.levels):
            raise ValueError("Invalid tile")
        w, h = self.levels[level]
        x, y = col * TILE, row * TILE
        if x >= w or y >= h:
            raise ValueError("Tile outside slide")
        with self._reading():
            # No interpolation if the pyramid already has this exact level.
            if (w, h) in self._slide.level_dims:
                return self._native(self._slide.level_dims.index((w, h)), col, row)
            return self._render(x << level, y << level, 1 << level, min(TILE, w - x), min(TILE, h - y))

    def region(self, x, y, size, out):
        """A square starting at (x, y), padded white outside the slide."""
        if (
            type(out) is not int
            or not 1 <= out <= 2048
            or not all(math.isfinite(v) for v in (x, y, size))
            or size < 1
        ):
            raise ValueError("Invalid region")
        with self._reading():
            return self._render(x, y, size / out, out, out)

    def _render(self, x, y, step, width, height):
        dest = Image.new("RGB", (width, height), "white")
        if x >= self.width or y >= self.height or x + width * step <= 0 or y + height * step <= 0:
            return dest
        # Scanner dimensions often round down by one pixel. Use a small
        # tolerance so we don't decode a whole extra level for that pixel.
        layer = self._slide.level_for(step * 1.01)
        sw, sh = self._slide.level_dims[layer]
        sx, sy = sw / self.width, sh / self.height
        dx, dy = step * sx, step * sy
        x, y = x * sx, y * sy
        # Never turn one overview request into an unbounded native scan
        # of a huge file that lacks a suitable lower resolution.
        if max(width * dx, height * dy) > 16384 or max(dx, dy) > 2048:
            raise ValueError("Image needs a lower-resolution pyramid level")
        # Stitch bounded chunks with a small resampling margin, retaining
        # fractional crop coordinates across non-dyadic scanner levels.
        cw = max(1, int(2048 / dx))
        ch = max(1, int(2048 / dy))
        filter_mode = Image.Resampling.BOX if max(dx, dy) >= 2 else Image.Resampling.BILINEAR
        margin = 2 if filter_mode == Image.Resampling.BILINEAR else 0
        for j in range(0, height, ch):
            for i in range(0, width, cw):
                w, h = min(cw, width - i), min(ch, height - j)
                l, t = x + i * dx, y + j * dy
                r, b = l + w * dx, t + h * dy
                if l >= sw or t >= sh or r <= 0 or b <= 0:
                    continue
                x0, y0 = math.floor(l) - margin, math.floor(t) - margin
                x1, y1 = math.ceil(r) + margin, math.ceil(b) + margin
                src = Image.new("RGB", (x1 - x0, y1 - y0), "white")
                for row in range(max(y0, 0) // TILE, math.ceil(min(sh, y1) / TILE)):
                    for col in range(max(x0, 0) // TILE, math.ceil(min(sw, x1) / TILE)):
                        src.paste(self._native(layer, col, row), (col * TILE - x0, row * TILE - y0))
                box = (l - x0, t - y0, r - x0, b - y0)
                dest.paste(src.resize((w, h), filter_mode, box=box), (i, j))
        return dest


def make_demo(path, *, seed=360):
    """Write a deterministic, entirely invented pattern as a tiled TIFF."""
    import numpy as np
    from tifffile import TiffWriter

    rng = random.Random(seed)
    w, h = 3072, 2048
    img = Image.new("RGB", (w, h), "#fffaf9")
    draw = ImageDraw.Draw(img)

    def loop(cx, cy, rx, ry, phase, size=1, twist=0):
        points = []
        for i in range(80):
            a = math.tau * i / 80
            radius = size * (1 + 0.11 * math.sin(3 * a + phase) + 0.05 * math.cos(5 * a + phase))
            u, v = rx * radius * math.cos(a), ry * radius * math.sin(a)
            points.append(
                (
                    cx + u * math.cos(twist) - v * math.sin(twist),
                    cy + u * math.sin(twist) + v * math.cos(twist),
                )
            )
        return points

    def ring(cx, cy, r, color):
        phase, rotation = rng.random() * math.tau, rng.random() * math.pi
        ratio = rng.uniform(0.58, 0.98)
        for size, fill in ((1, "#b45992"), (0.96, color), (0.63, "#c978a2"), (0.55, "#fff4ed")):
            points = loop(cx, cy, r, r * ratio, phase, size, rotation)
            draw.polygon(points, fill=fill)
        for x, y in loop(cx, cy, r, r * ratio, phase, 0.8, rotation)[::5]:
            d = rng.uniform(2, 5)
            draw.ellipse((x - d, y - d * 0.7, x + d, y + d * 0.7), fill="#753a84")

    # Irregular islands of rose and violet with concentric motifs.
    sites = [(655, 663), (1505, 550), (2330, 705), (1090, 1345), (2160, 1410)]
    for i, (x, y) in enumerate(sites):
        draw.polygon(loop(x, y, 600, 509, i, 1.02), fill="#ecb4cc")
        draw.polygon(loop(x, y, 600, 509, i), fill="#f3c7d7")
    for x, y in sites:
        for _ in range(1750):
            a, d = rng.random() * math.tau, rng.random() ** 0.5
            cx, cy = x + 510 * d * math.cos(a), y + 425 * d * math.sin(a)
            draw.ellipse((cx - 3, cy - 5, cx + 3, cy + 5), fill=rng.choice(("#884f98", "#b367ab", "#e593b1")))
        for i in range(22):
            a = i * math.tau / 22
            ring(
                x + 465 * math.cos(a),
                y + 370 * math.sin(a),
                rng.uniform(48, 77),
                rng.choice(("#e092c0", "#d0a6de", "#f1a4b8")),
            )
        for i in range(11):
            a = i * math.tau / 11
            ring(x + 277 * math.cos(a), y + 241 * math.sin(a), rng.uniform(53, 87), "#db96c6")
        ring(x, y, 215, "#b48ad1")
        for i in range(8):
            a = i * math.tau / 8
            ring(x + 80 * math.cos(a), y + 72 * math.sin(a), 43, "#d693bf")
        ring(x, y, 37, "#f5aaaf")

    # Standard tiled pyramid readable through OpenSlide. Never overwrite a slide.
    with Path(path).open("xb") as stream, TiffWriter(stream) as tif:
        for level in range(4):
            resolution = 20000 / (2**level)
            tif.write(
                np.asarray(img),
                photometric="rgb",
                tile=(256, 256),
                compression="deflate",
                resolution=(resolution, resolution),
                resolutionunit="CENTIMETER",
                subfiletype=int(level > 0),
                metadata=None,
            )
            img = img.resize((img.width // 2, img.height // 2), Image.Resampling.LANCZOS)
