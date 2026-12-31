"""Portable, offline field embeddings. No model code or image data is loaded from an index."""

import math
import os
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

import numpy as np
from numpy.lib import format

from .search import Index

_VERSION = 1
_KEYS = {"version", "name", "size", "stride", "bindings", "geometry", "offsets", "xy", "features"}
_MAX_ROWS = 250_000
_MAX_DIM = 8192
_MAX_MATRIX_BYTES = 2**31


def _identity(items, bindings):
    """The host binds files in allowlist order, independently of the archive."""
    if bindings is None or isinstance(bindings, (str, bytes)):
        raise ValueError("Provide one SHA-256 digest per slide")
    digests = list(bindings)
    if (
        not items
        or len(items) != len(digests)
        or not all(isinstance(s, str) and re.fullmatch(r"[a-fA-F0-9]{64}", s) for s in digests)
    ):
        raise ValueError("Provide one SHA-256 digest per slide")
    digests = [s.lower() for s in digests]
    if len(set(digests)) != len(digests):
        raise ValueError("Duplicate slide content")
    geometry = [(a.slide.width, a.slide.height, a.coordinate_scale) for a in items]
    if not all(type(v) is int and v > 0 for row in geometry for v in row):
        raise ValueError("Invalid slide geometry")
    return np.asarray(digests, dtype="S64"), np.asarray(geometry, dtype="<i8")


def _settings(name, size, stride):
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 96
        or not name.isprintable()
        or type(size) is not int
        or type(stride) is not int
        or not 1 <= stride <= size <= 4096
    ):
        raise ValueError("Invalid model name, field size or stride")


def _offsets(offsets):
    if (
        offsets[0] != 0
        or np.any(offsets < 0)
        or np.any(offsets > _MAX_ROWS)
        or np.any(offsets[1:] <= offsets[:-1])
    ):
        raise ValueError("Every slide needs fields in a strictly ordered index")


def _rows(xy, features, count, geometry):
    if (
        xy.shape != (count, 2)
        or features.ndim != 2
        or features.shape[0] != count
        or not 3 <= features.shape[1] <= _MAX_DIM
        or not np.isfinite(xy).all()
        or (xy < 0).any()
        or (xy >= geometry[:2]).any()
        or not np.isfinite(features).all()
        or np.max(np.abs(features)) > 1e15
        or (np.linalg.norm(features, axis=1) < 1e-8).any()
    ):
        raise ValueError("Invalid field positions or embeddings")


def save_index(path, index, *, bindings=None):
    """Create an owner-only NPZ. Pass SHA-256 hex digests in the exact slide order."""
    digests, geometry = _identity(index.items, bindings)
    _settings(index.name, index.size, index.stride)
    if len(index.xy) != len(geometry) or len(index.vectors) != len(geometry):
        raise ValueError("Expected one field matrix per slide")
    offsets = np.asarray([0] + [len(a) for a in index.xy], dtype="<i8").cumsum(dtype="<i8")
    _offsets(offsets)
    for xy, x, geo in zip(index.xy, index.vectors, geometry):
        _rows(xy, x, len(xy), geo)
    if (
        len({x.shape[1] for x in index.vectors}) != 1
        or int(offsets[-1]) * index.vectors[0].shape[1] * 4 > _MAX_MATRIX_BYTES
    ):
        raise ValueError("Incompatible or oversized feature matrix")
    arrays = dict(
        version=np.array(_VERSION, dtype="<i4"),
        name=np.array(index.name, dtype="<U96"),
        size=np.array(index.size, dtype="<i4"),
        stride=np.array(index.stride, dtype="<i4"),
        bindings=digests,
        geometry=geometry,
        offsets=offsets,
        xy=np.concatenate(index.xy, dtype="<f4"),
        features=np.concatenate(index.vectors, dtype="<f4"),
    )
    # Exclusive creation protects slides and existing indexes from accidental replacement.
    stream = open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))
    try:
        with stream:
            np.savez(stream, allow_pickle=False, **arrays)
    except BaseException:
        Path(path).unlink(missing_ok=True)
        raise


def _array(archive, key, dtype, shape):
    """Validate header and member length before allocating any array."""
    info = archive.getinfo(key + ".npy")
    if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or info.flag_bits & 1:
        raise ValueError("Unsupported archive member")
    with archive.open(info) as member:
        version = format.read_magic(member)
        if version not in ((1, 0), (2, 0)):
            raise ValueError("Unsupported field array")
        header = format.read_array_header_1_0 if version == (1, 0) else format.read_array_header_2_0
        actual, _, kind = header(member)
        if key == "features" and len(actual) == 2 and 3 <= actual[1] <= _MAX_DIM:
            shape = (shape[0], actual[1])
        size = math.prod(actual) * kind.itemsize
        if (
            kind != np.dtype(dtype)
            or actual != shape
            or size > _MAX_MATRIX_BYTES
            or member.tell() + size != info.file_size
        ):
            raise ValueError("Invalid field array")
        member.seek(0)
        return np.load(member, allow_pickle=False)


def load_index(path, items, *, bindings=None):
    """Return a DIVA index after checking slide order, content, field shapes and values."""
    expected, geometry = _identity(items, bindings)
    n = len(items)
    try:
        with ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(_KEYS) or set(names) != {k + ".npy" for k in _KEYS}:
                raise ValueError("Unexpected index members")
            if _array(archive, "version", "<i4", ()).item() != _VERSION:
                raise ValueError("Unsupported index version")
            if not np.array_equal(expected, _array(archive, "bindings", "S64", (n,))) or not np.array_equal(
                geometry, _array(archive, "geometry", "<i8", (n, 3))
            ):
                raise ValueError("Slide content, order or geometry differs from the index")
            name = _array(archive, "name", "<U96", ()).item()
            size = _array(archive, "size", "<i4", ()).item()
            stride = _array(archive, "stride", "<i4", ()).item()
            _settings(name, size, stride)
            offsets = _array(archive, "offsets", "<i8", (n + 1,))
            _offsets(offsets)
            count = int(offsets[-1])
            xy = _array(archive, "xy", "<f4", (count, 2))
            features = _array(archive, "features", "<f4", (count, None))
    except (BadZipFile, EOFError) as exc:
        raise ValueError("Unreadable embedding index") from exc
    groups = [slice(a, b) for a, b in zip(offsets[:-1], offsets[1:])]
    for group, geo in zip(groups, geometry):
        _rows(xy[group], features[group], group.stop - group.start, geo)
    return Index(name, items, [xy[g] for g in groups], [features[g] for g in groups], size, stride)
