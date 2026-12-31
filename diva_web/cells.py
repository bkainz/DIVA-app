"""Exploratory counts of dark, nucleus-like regions within a chosen viewport.

This measures connected stain profiles. Touching profiles may merge, pale
ones may be missed and other dark structures can be counted. Shape groups
are descriptive, with no inference of cell identity or diagnostic meaning.
"""

import math

import numpy as np
from scipy import ndimage as ndi

MAX_SIDE = 1536
MIN_SIDE = 16
MAX_OBJECTS = 5000
GROUPS = ("Round", "Elongated", "Other")


def _mask(rgb, scale):
    # Favour dark, blue-purple local contrast over red or pale background.
    r, g, b = np.moveaxis(rgb.astype(np.float32), -1, 0)
    stain = 0.55 * (255 - g) + 0.45 * (255 - r) + 0.4 * (b - r)
    fine = ndi.gaussian_filter(stain, 0.85 * scale)
    background = ndi.gaussian_filter(stain, 10 * scale)
    foreground = (fine > 54) & (fine > background + 19)
    return ndi.binary_opening(foreground)


def _profiles(rgb, scale, left, top):
    labels, count = ndi.label(_mask(rgb, scale), structure=np.ones((3, 3), dtype=bool))
    if count > 60_000:
        return None
    areas = np.bincount(labels.ravel(), minlength=count + 1)
    keep = (areas >= 12 * scale**2) & (areas <= 640 * scale**2)
    keep[0] = False
    # A cropped component has no reliable area or aspect ratio.
    keep[labels[[0, -1], :]] = False
    keep[labels[:, [0, -1]]] = False
    if np.count_nonzero(keep) > MAX_OBJECTS:
        return None
    objects = []
    for k, bounds in enumerate(ndi.find_objects(labels), 1):
        if not keep[k]:
            continue
        rows, cols = bounds
        if max(rows.stop - rows.start, cols.stop - cols.start) > 60 * scale:
            continue
        yy, xx = np.nonzero(labels[bounds] == k)
        cx, cy = xx.mean(), yy.mean()
        dx, dy = xx - cx, yy - cy
        # Central second moments incl. the variance of a unit square pixel.
        a = (dx * dx).mean() + 1 / 12
        b = (dy * dy).mean() + 1 / 12
        diff = math.hypot(a - b, 2 * (dx * dy).mean())
        ratio = math.sqrt((a + b + diff) / (a + b - diff))
        if ratio > 5:
            continue
        group = 0 if ratio <= 1.4 else 1 if ratio >= 2 else 2
        objects.append(
            {
                "x": round(float(left + cols.start + cx + 0.5), 2),
                "y": round(float(top + rows.start + cy + 0.5), 2),
                "group": group,
                "area": int(areas[k]),
                "ratio": round(ratio, 2),
            }
        )
    return objects


def detect(item, box):
    """Count complete candidate profiles only in a bounded level-zero rectangle."""
    if (
        not isinstance(box, list)
        or len(box) != 4
        or any(type(v) is not int for v in box)
    ):
        raise ValueError("Expected integer viewport")
    slide = item.slide
    x, y, w, h = box
    side = max(w, h)
    if (
        x < 0
        or y < 0
        or min(w, h) < MIN_SIDE
        or side > MAX_SIDE
        or x + w > slide.width
        or y + h > slide.height
    ):
        raise ValueError("Viewport outside bounds or too large")
    # Match the size filter to the available pixel spacing within a bounded
    # range. With unknown calibration the same filter uses pixel units only.
    scale = min(2.0, max(0.5, 0.5 / slide.mpp)) if slide.mpp and slide.mpp > 0 else 1.0
    region = slide.region(x, y, side, side).crop((0, 0, w, h))
    objects = _profiles(np.asarray(region.convert("RGB")), scale, x, y)
    if objects is None:
        # Never pass off a truncated list as a count.
        return {"box": box, "limited": True}
    counts = [0] * len(GROUPS)
    for obj in objects:
        counts[obj["group"]] += 1
    total = len(objects)
    return {
        "box": box,
        "limited": False,
        "total": total,
        "classes": [
            {"name": name, "count": n, "share": n / total if total else 0.0}
            for name, n in zip(GROUPS, counts, strict=True)
        ],
        "objects": objects,
    }
