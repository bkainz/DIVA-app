"""Build an in-memory field index from allowlisted slides. No database or network."""

import numpy as np

from .search import Index


def colour_demo(images):
    # A lightweight, explicitly non-ML descriptor for the offline demo.
    a = images.astype(np.float32).reshape(-1, 7, 32, 7, 32, 3)
    return np.concatenate([a.mean((2, 4)), a.std((2, 4))], axis=-1).reshape(len(a), -1)


def build(items, encode, name, size=512, stride=256, batch=16, budget=25000):
    """Fixed grid. Skip mostly white glass. Stop before accepting an incomplete index."""
    if not (1 <= batch <= 128 and 32 <= stride <= size <= 4096 and 1 <= budget <= 250000):
        raise ValueError("Invalid field parameters")
    all_xy, all_vectors = [], []
    visited = 0
    for item in items:
        slide = item.slide
        coords, chunks, pending = [], [], []

        def flush(pending=pending, chunks=chunks):
            if pending:
                chunks.append(encode(np.asarray(pending)))
                pending.clear()

        for y in range(min(stride // 2, slide.height // 2), slide.height, stride):
            for x in range(min(stride // 2, slide.width // 2), slide.width, stride):
                visited += 1
                if visited > budget:
                    raise ValueError("Grid budget exceeded. Increase stride or --budget")
                a = np.asarray(slide.region(x - size / 2, y - size / 2, size, 224))
                if (a.min(2) < 218).mean() < 0.08:
                    continue
                coords.append((x, y))
                pending.append(a)
                if len(pending) == batch:
                    flush()
        flush()
        if not coords:
            raise ValueError("No tissue fields on a slide")
        all_xy.append(coords)
        all_vectors.append(np.concatenate(chunks))
    return Index(name, items, all_xy, all_vectors, size, stride)
