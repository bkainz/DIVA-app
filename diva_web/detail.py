"""Optional, full-resolution token maps for a single displayed slide."""

import math

import numpy as np

from workbench.embed_tools import _unit

from .search import checked_int

_MAX_TOKENS = 500_000  # also bounds the size of one JSON response
_MAX_DIM = 8192
_MAX_BYTES = 8 * 2**30
_BLOCK_ELEMENTS = 2**20  # at most 4 MiB per float32 work array


def _blocks(count, dim):
    rows = max(1, _BLOCK_ELEMENTS // dim)
    for start in range(0, count, rows):
        yield slice(start, start + rows)


class Detail:
    """Attach to index.detail. Supply raw token matrices in the same slide order.

    Coordinates and stride are in viewer pixels. The backing matrices may be
    read-only memory maps and must remain unchanged for the server's lifetime.
    No token features or model-specific identifiers are sent to the browser.
    """

    def __init__(self, items, xy, features, stride):
        if (
            not items
            or len(xy) != len(items)
            or len(features) != len(items)
            or isinstance(stride, bool)
            or not isinstance(stride, (int, float, np.integer, np.floating))
            or not 0 < stride <= 65536
        ):
            raise ValueError("Invalid token index")
        self.items, self.stride = items, float(stride)
        self.xy, self.vectors, self.means = [], [], []
        total = 0
        for item, locations, matrix in zip(items, xy, features):
            a = np.asarray(matrix)
            total += a.nbytes
            if (
                a.ndim != 2
                or not 1 <= len(a) <= _MAX_TOKENS
                or not 1 <= a.shape[1] <= _MAX_DIM
                or a.dtype.kind != "f"
                or total > _MAX_BYTES
                or (self.vectors and a.shape[1] != self.vectors[0].shape[1])
            ):
                raise ValueError("Incompatible or oversized tokens")
            coords = np.asarray(locations)
            if (
                coords.shape != (len(a), 2)
                or coords.dtype.kind not in "iuf"
                or not np.isfinite(coords).all()
                or (coords < 0).any()
                or (coords >= [item.slide.width, item.slide.height]).any()
            ):
                raise ValueError("Invalid token coordinates")
            # Validate and accumulate a stable mean without expanding the whole
            # slide to float32 or retaining a second, centred copy.
            sums = np.zeros(a.shape[1], dtype=np.float64)
            for block in _blocks(*a.shape):
                values = a[block]
                if (
                    not np.isfinite(values).all()
                    or float(np.max(np.abs(values))) > 1e15
                ):
                    raise ValueError("Invalid token features")
                sums += values.sum(0, dtype=np.float64)
            self.xy.append(coords.astype(np.float64, copy=False))
            self.vectors.append(a)
            self.means.append((sums / len(a)).astype(np.float32))

    def _query(self, slide, x, y, centered):
        source = self.items[slide].slide
        if not all(
            type(v) in (float, int) and 0 <= v < limit and math.isfinite(v)
            for v, limit in ((x, source.width), (y, source.height))
        ):
            raise ValueError("Out of range")
        coords = self.xy[slide]
        d2 = (coords[:, 0] - x) ** 2 + (coords[:, 1] - y) ** 2
        nearby = np.flatnonzero(d2 <= (1.5 * self.stride) ** 2)
        if not len(nearby):
            # At tissue edges allow a single nearest token up to two strides.
            nearest = int(d2.argmin())
            if d2[nearest] > (2 * self.stride) ** 2:
                raise ValueError("No nearby indexed tissue")
            nearby = np.array([nearest])
        a = self.vectors[slide]
        # Bound the gather even when a supplied index has duplicate positions.
        query = np.zeros(a.shape[1], dtype=np.float64)
        for block in _blocks(len(nearby), a.shape[1]):
            # Match DIVA's example_vector: each token contributes one
            # direction, independent of the magnitude of its embedding.
            values = np.asarray(a[nearby[block]], dtype=np.float32)
            if centered:
                values -= self.means[slide]
            query += _unit(values).sum(0, dtype=np.float64)
        query /= len(nearby)
        norm = np.linalg.norm(query)
        if norm < 1e-8:
            raise ValueError("Constant query features")
        return (query / norm).astype(np.float32)

    def search(self, slide, x, y, centered, target):
        """Pool around the actual click and compare to every token on one target."""
        checked_int(slide, len(self.items))
        checked_int(target, len(self.items))
        if type(centered) is not bool:
            raise ValueError("Invalid centering option")
        query = self._query(slide, x, y, centered)
        a = self.vectors[target]
        scores = np.empty(len(a), dtype=np.float32)
        for block in _blocks(*a.shape):
            if centered:
                values = np.subtract(a[block], self.means[target], dtype=np.float32)
            else:
                values = np.asarray(a[block], dtype=np.float32)
            norms = np.sqrt(np.einsum("ij,ij->i", values, values))
            # Zero vectors (e.g. exactly the target mean) give neutral scores.
            scores[block] = np.einsum("ij,j->i", values, query) / np.maximum(
                norms, 1e-9
            )
        np.clip(scores, -1, 1, out=scores)
        lo, hi = np.percentile(scores, [5, 99])
        if hi - lo < 1e-6:
            lo, hi = -1.0, 1.0
        return {
            "xy": self.xy[target].tolist(),
            "scores": scores.astype(float).round(6).tolist(),
            "stride": self.stride,
            "lo": float(lo),
            "hi": float(hi),
            "anchor": [x, y],
        }

    def colours(self, target):
        """Use shared axes fitted to the same number of tokens from each slide."""
        checked_int(target, len(self.items))
        if not hasattr(self, "_projection"):
            n = min(1024, 4096 // len(self.items), min(map(len, self.xy)))
            if n * len(self.items) < 3 or self.vectors[0].shape[1] < 3:
                raise ValueError("Insufficient samples for RGB")
            sample = np.concatenate(
                [
                    vec[np.linspace(0, len(vec) - 1, n, dtype=int)].astype(np.float32)
                    - mu
                    for vec, mu in zip(self.vectors, self.means)
                ]
            )
            axes = np.linalg.svd(sample, full_matrices=False)[2][:3]
            for a in axes:
                if a[np.argmax(np.abs(a))] < 0:
                    a *= -1
            lo, hi = np.percentile(sample @ axes.T, (1, 99), axis=0)
            self._projection = axes, lo, hi
        axes, lo, hi = self._projection
        out = np.empty((len(self.xy[target]), 3), np.uint8)
        vec = self.vectors[target]
        for block in _blocks(*vec.shape):
            z = vec[block].astype(np.float32) - self.means[target]
            out[block] = np.clip(
                255 * (z @ axes.T - lo) / np.maximum(hi - lo, 1e-7), 0, 255
            )
        return {
            "xy": self.xy[target].tolist(),
            "rgb": out.tolist(),
            "stride": self.stride,
        }
