"""Portable field indexes tested with generated colours and invented fingerprints."""

import hashlib
import io
import os
from zipfile import ZipFile

import numpy as np
import pytest
from PIL import Image

from diva_web import external
from diva_web.index import build
from diva_web.search import Item


class Swatch:
    height = 128

    def __init__(self, width):
        self.width = width

    def region(self, x, y, size, out):
        return Image.new("RGB", (out, out), (int(x) + 32, int(y) + 32, 96))


def fake_encoder(images):
    assert images.dtype == np.uint8 and images.shape[1:] == (224, 224, 3)
    return images.mean(axis=(1, 2)).astype(np.float32)


@pytest.fixture
def sample(tmp_path):
    items = [Item(Swatch(128), "Invisible A"), Item(Swatch(192), "Invisible B")]
    index = build(items, fake_encoder, "Colour · test", 64, 64, batch=3)
    bindings = [hashlib.sha256(s).hexdigest() for s in (b"file A", b"file B")]
    path = tmp_path / "example.npz"
    external.save_index(path, index, bindings=bindings)
    return path, index, bindings


def test_reopen_preserves_positions_features_search_and_identity(sample):
    path, source, bindings = sample
    fresh = [Item(Swatch(128), "First"), Item(Swatch(192), "Second")]
    other = external.load_index(path, fresh, bindings=[s.upper() for s in bindings])
    assert other.items is fresh
    assert other.describe() == source.describe()
    assert [len(row) for row in other.xy] == [4, 6]
    assert other.search(0, 0, False, "other") == source.search(0, 0, False, "other")
    for saved, restored in zip(source.vectors, other.vectors):
        np.testing.assert_array_equal(saved, restored)
    with np.load(path, allow_pickle=False) as archive:
        assert all(not archive[k].dtype.hasobject for k in archive.files)
        assert not {"labels", "specimen", "paths"} & set(archive.files)
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        external.save_index(path, source, bindings=bindings)
    assert path.read_bytes() == before


def test_transposed_arrays_from_custom_encoders_round_trip(sample):
    path, index, bindings = sample
    target = path.with_name("column-major.npz")
    index.vectors = [np.asfortranarray(v) for v in index.vectors]
    index.xy = [np.asfortranarray(v) for v in index.xy]
    external.save_index(target, index, bindings=bindings)
    restored = external.load_index(target, index.items, bindings=bindings)
    for i, v in enumerate(index.vectors):
        np.testing.assert_array_equal(restored.vectors[i], v)
        np.testing.assert_array_equal(restored.xy[i], index.xy[i])


def test_content_order_and_geometry_checked_against_host(sample):
    path, idx, ids = sample
    for bad in (
        None,
        [],
        ids[0],
        ids[::-1],
        [ids[0], ids[0]],
        ["z" * 64, ids[1]],
        [ids[0], "1" * 64],
        ["0" * 63, ids[1]],
    ):
        with pytest.raises(ValueError):
            external.load_index(path, idx.items, bindings=bad)
    with pytest.raises(ValueError):
        external.save_index(path.with_name("unbound.npz"), idx)
    with pytest.raises(ValueError):
        external.load_index(path, idx.items[::-1], bindings=ids)
    idx.items[0].coordinate_scale = 2
    with pytest.raises(ValueError):
        external.load_index(path, idx.items, bindings=ids)


def test_damaged_and_unexpected_archives_rejected(sample):
    path, idx, ids = sample
    bad = path.with_name("bad.npz")
    with np.load(path, allow_pickle=False) as archive:
        raw = dict(archive)
    for change in (
        {"version": np.int32(2)},
        {"stride": np.int32(0)},
        {"stride": np.int32(128)},
        {"size": np.int32(4097)},
        {"name": np.array("bad\nname", dtype="<U96")},
        {"offsets": np.array([0, 0, 10], dtype="<i8")},
        {"offsets": np.array([0, 4, 11], dtype="<i8")},
        {"offsets": np.array([0, 10, 4], dtype="<i8")},
        {"features": raw["features"][:-1]},
        {"features": raw["features"][:, :2]},
        {"features": raw["features"].astype(np.float64)},
        {"features": np.full((10, 3), np.nan, np.float32)},
        {"features": np.full((10, 3), 1e30, np.float32)},
        {"features": np.zeros((10, 3), np.float32)},
        {"features": np.full((10, 3), None, dtype=object)},
        {"xy": np.full((10, 2), 128, np.float32)},
        {"xy": raw["xy"][:-1]},
        {"xy": np.full((10, 2), -1, np.float32)},
        {"xy": np.full((10, 2), np.inf, np.float32)},
        {"unexpected": np.int32(0)},
    ):
        np.savez(bad, **{**raw, **change})
        with pytest.raises(ValueError):
            external.load_index(bad, idx.items, bindings=ids)
    bad.write_bytes(path.read_bytes()[:-32])
    with pytest.raises(ValueError):
        external.load_index(bad, idx.items, bindings=ids)


def test_oversized_array_rejected_before_allocation(sample, monkeypatch):
    path, idx, ids = sample
    bad = path.with_name("oversized.npz")
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(
        header, {"descr": "<f4", "fortran_order": False, "shape": (10, 1_000_000_000)}
    )
    with ZipFile(path) as src, ZipFile(bad, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, header.getvalue() if name == "features.npy" else src.read(name))

    original = np.load

    def checked(stream, **kwargs):
        assert stream.name != "features.npy"
        assert kwargs["allow_pickle"] is False
        return original(stream, **kwargs)

    monkeypatch.setattr(np, "load", checked)
    with pytest.raises(ValueError):
        external.load_index(bad, idx.items, bindings=ids)


def test_mutated_index_and_interrupted_saves_leave_no_output(sample, monkeypatch):
    path, idx, ids = sample
    target = path.with_name("new.npz")
    idx.vectors[0][0, 0] = np.nan
    with pytest.raises(ValueError):
        external.save_index(target, idx, bindings=ids)
    assert not target.exists()
    idx.vectors[0][0, 0] = 1

    def fail(stream, **kwargs):
        stream.write(b"partial")
        raise OSError("no space")

    monkeypatch.setattr(np, "savez", fail)
    with pytest.raises(OSError):
        external.save_index(target, idx, bindings=ids)
    assert not target.exists()
