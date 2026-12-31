"""Field-level search, non-overlapping retrieval and shared feature colours."""

from dataclasses import dataclass, field

import numpy as np

from workbench import embed_tools


@dataclass
class Item:
    slide: object
    label: str
    fields: list = field(default_factory=list)
    layers: list = field(default_factory=list)
    coordinate_scale: int = 1
    specimen: str = ""  # optional group, used for exclusion only; never serialised


def checked_int(value, limit):
    if type(value) is not int or not 0 <= value < limit:
        raise ValueError("Invalid index")
    return value


class Index:
    """One encoder, one field size. Slide order is the server's allowlist order."""

    def __init__(self, name, items, xy, features, size, stride):
        if not (len(xy) == len(features) == len(items) and items and size > 0 and stride > 0):
            raise ValueError("Inconsistent index")
        self.name, self.items, self.size, self.stride = name, items, size, stride
        self.xy, self.vectors = [], []
        for item, locations, matrix in zip(items, xy, features):
            coords = np.asarray(locations, np.float32)
            x = np.asarray(matrix, np.float32)
            if (
                not len(x)
                or x.ndim != 2
                or x.shape[1] < 3
                or coords.shape != (len(x), 2)
                or not np.isfinite(x).all()
                or not np.isfinite(coords).all()
                or (coords < 0).any()
                or (coords >= [item.slide.width, item.slide.height]).any()
                or (np.linalg.norm(x, axis=1) < 1e-8).any()
            ):
                raise ValueError("Invalid embeddings or coordinates")
            self.xy.append(coords)
            self.vectors.append(x)
        if len({x.shape[1] for x in self.vectors}) != 1:
            raise ValueError("Incompatible embeddings")
        self.raw = [embed_tools._unit(x) for x in self.vectors]
        self.centered = [
            embed_tools._unit(x - x.mean(0, dtype=np.float64).astype(np.float32)) for x in self.vectors
        ]
        self.rgb = self._pca()
        self.total = sum(map(len, self.xy))

    def _pca(self):
        # Shared axes for all slides, equal sample budget per slide. As in
        # DIVA, fix each axis sign and stretch between robust percentiles.
        xs = [x - x.mean(0, dtype=np.float64).astype(np.float32) for x in self.vectors]
        n = max(1, min(1024, 4096 // len(xs), min(map(len, xs))))
        sample = np.concatenate([x[np.linspace(0, len(x) - 1, n, dtype=int)] for x in xs])
        if len(sample) < 3:
            return [np.full((len(x), 3), 127, dtype=np.uint8) for x in xs]
        _, _, axes = np.linalg.svd(sample, full_matrices=False)
        axes = axes[:3]
        for axis in axes:
            if axis[np.argmax(abs(axis))] < 0:
                axis *= -1
        lo, hi = np.percentile(sample @ axes.T, [1, 99], axis=0)
        return [
            np.clip(255 * (x @ axes.T - lo) / np.maximum(hi - lo, 1e-7), 0, 255).astype(np.uint8) for x in xs
        ]

    def nearest(self, slide, x, y):
        coords = self.xy[checked_int(slide, len(self.xy))]
        if not all(
            type(v) in (float, int) and np.isfinite(v) and 0 <= v < limit
            for v, limit in zip((x, y), (self.items[slide].slide.width, self.items[slide].slide.height))
        ):
            raise ValueError("Out of range")
        d2 = ((coords - (x, y)) ** 2).sum(1)
        p = int(np.argmin(d2))
        if d2[p] > (max(self.stride, self.size) * 0.8) ** 2:
            raise ValueError("No nearby indexed tissue")
        return p

    def search(self, slide, point, centered, scope):
        if type(centered) is not bool or scope not in ("all", "other", "same", "related"):
            raise ValueError("Invalid options")
        bank = self.centered if centered else self.raw
        query = bank[checked_int(slide, len(bank))][checked_int(point, len(bank[slide]))]
        if np.linalg.norm(query) < 1e-7:
            raise ValueError("Constant features")
        # Remove the query and all overlapping windows, including duplicate
        # locations in the result list. Score maps still show all fields.
        lists, scores = [], []
        for i, x in enumerate(bank):
            sim = np.clip(x @ query, -1, 1)
            scores.append(sim)
            if scope == "other" and (
                i == slide or self.items[i].specimen and self.items[i].specimen == self.items[slide].specimen
            ):
                continue
            if scope == "same" and i != slide:
                continue
            if scope == "related" and (
                i == slide or not self.items[slide].specimen
                or self.items[i].specimen != self.items[slide].specimen
            ):
                continue
            selected = []
            for j in np.argsort(-sim, kind="stable"):
                if not x[j].any():
                    continue
                xy = self.xy[i][j]
                if i == slide and np.all(abs(xy - self.xy[slide][point]) < self.size):
                    continue
                if any(np.all(abs(xy - prev) < self.size) for prev in selected):
                    continue
                lists.append(dict(slide=i, point=int(j), score=float(sim[j])))
                selected.append(xy)
                if len(selected) == 12:
                    break
        lists.sort(key=lambda hit: -hit["score"])
        joined = np.concatenate(scores)
        lo, hi = embed_tools.sim_range(joined)
        return dict(
            slide=slide,
            point=point,
            matches=lists[:12],
            lo=lo,
            hi=hi,
            scores=[s.astype(float).round(5).tolist() for s in scores],
        )

    def describe(self):
        return dict(
            name=self.name,
            size=self.size,
            stride=self.stride,
            count=self.total,
            dim=self.vectors[0].shape[1],
            xy=[x.tolist() for x in self.xy],
            rgb=[c.tolist() for c in self.rgb],
        )
