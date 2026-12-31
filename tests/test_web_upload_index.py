"""Small invented single-file slides. No external files or inference services."""

from __future__ import annotations

import os
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from diva_web import intake_index as ii

pytest.importorskip("diva_web.reader")
pytest.importorskip("openslide")
tifffile = pytest.importorskip("tifffile")


def _make(path, *, blank=False):
    # First column is blank on both rows. One dark scanner border, one white region.
    a = np.full((1024, 1536, 3), 255, np.uint8)
    a[:512, :512] = 0
    if not blank:
        a[:512, 512:1024] = [163, 36, 82]
        a[:512, 1024:] = [138, 95, 217]
        a[512:, 512:1024] = [205, 102, 142]
        a[512:, 1024:] = [120, 42, 87]
    with tifffile.TiffWriter(path) as writer:
        for i in range(3):
            writer.write(
                a[:: 2**i, :: 2**i],
                tile=(256, 256),
                compression="deflate",
                photometric="rgb",
                subfiletype=int(i > 0),
                metadata=None,
            )
    path.chmod(0o600)
    return path


@pytest.fixture
def model(monkeypatch):
    calls = []

    def encode(images):
        assert (
            images.dtype == np.uint8
            and images.shape[1:] == (224, 224, 3)
            and len(images) <= ii.BATCH
        )
        calls.append(len(images))
        y, x = np.ogrid[:14, :14]
        out = np.ones((len(images), 14, 14, 384), np.float32)
        out[..., :3] = images[:, :1, :1, :]
        out[..., 3] = x
        out[..., 4] = y
        return out

    monkeypatch.setattr(ii, "_encoder", lambda: nullcontext(encode))
    return calls


def test_independent_slides_search_and_same_specimen_scope(tmp_path, model):
    files = [_make(tmp_path / ("opaque." + suffix)) for suffix in ["tiff", "wsi"]]
    indexes = [tmp_path / f"{i}.npz" for i in range(2)]
    for src, dest in zip(files, indexes, strict=True):
        progress = []
        ii.build(src, dest, progress.append)
        assert (
            progress == sorted(set(progress))
            and progress[0] == 0
            and progress[-1] == 100
        )
        assert all(type(p) is int for p in progress)
        assert dest.stat().st_mode & 0o077 == 0
        with np.load(dest, allow_pickle=False) as arrays:
            assert all(arrays[k].dtype.kind in "uif" for k in arrays)
    assert sum(model) == 8
    items, models = ii.load(files, indexes, ["PAS", "H&E"], "group")
    try:
        assert [x.label for x in items] == ["PAS · 01", "H&E · 02"]
        assert all(not x.fields and x.specimen == "group" for x in items)
        (index,) = models
        assert index.total == 8 and index.size == index.stride == 512
        np.testing.assert_array_equal(
            index.xy[0], [[768, 256], [1280, 256], [768, 768], [1280, 768]]
        )
        assert not index.search(0, 0, False, "other")["matches"]
        assert index.search(0, 0, False, "related")["matches"][0]["slide"] == 1
        assert index.detail.stride == 512 / 7 and len(index.detail.xy[1]) == 4 * 49
        np.testing.assert_allclose(
            index.detail.xy[0][0], [512 + 256 / 7, 256 / 7], atol=1e-4
        )
        np.testing.assert_allclose(index.detail.vectors[0][0, 3:5], [0.5, 0.5])
        np.testing.assert_allclose(index.vectors[0][0, 3:5], [6.5, 6.5])
        assert len(index.detail.search(0, 768, 256, False, 1)["scores"]) == 196
    finally:
        for item in items:
            item.slide.close()
    with pytest.raises(ii.IntakeError, match="match"):
        ii.load(files, indexes[::-1], ["PAS", "H&E"], "group")


def test_no_overwrite_and_invalid_bindings(tmp_path, model):
    src = _make(tmp_path / "local.tif")
    dest = tmp_path / "index.npz"
    ii.build(src, dest, lambda _: None)
    before = dest.read_bytes()
    with pytest.raises(FileExistsError):
        ii.build(src, dest, lambda _: None)
    assert dest.read_bytes() == before
    with np.load(dest, allow_pickle=False) as z:
        arrays = dict(z)
    arrays["features"][0, 0] += 1
    np.savez(dest, **arrays)
    with pytest.raises(ii.IntakeError, match="integrity"):
        ii.load([src], [dest], ["Jones"], "panel")
    dest.write_bytes(before)
    os.utime(src, ns=(src.stat().st_atime_ns, src.stat().st_mtime_ns + 10))
    with pytest.raises(ii.IntakeError, match="changed"):
        ii.load([src], [dest], ["Jones"], "panel")


def test_dense_map_caps_preserve_full_field_index(tmp_path, model, monkeypatch):
    src = _make(tmp_path / "demo.svs")
    for key in ("MAX_PANEL_FINE", "MAX_FINE"):
        with monkeypatch.context() as layer:
            layer.setattr(ii, key, 2)
            dest = tmp_path / (key + ".npz")
            ii.build(src, dest, lambda _: None)
            items, models = ii.load([src], [dest], ["SV40"], "example")
            try:
                assert models[0].detail is None and models[0].total == 4
            finally:
                items[0].slide.close()


def test_blank_invalid_and_permission_failures_are_safe(tmp_path, model):
    path = _make(tmp_path / "not-for-display.tif", blank=True)
    dest = tmp_path / "index.npz"
    with pytest.raises(ii.IntakeError, match="No searchable tissue"):
        ii.build(path, dest, lambda _: None)
    link = tmp_path / "link.tif"
    link.symlink_to(path)
    path.chmod(0o644)
    for p in (link, path, tmp_path / "unavailable.tiff"):
        with pytest.raises(ii.IntakeError) as caught:
            ii.build(p, dest, lambda _: None)
        assert str(tmp_path) not in str(caught.value) and p.name not in str(
            caught.value
        )
    path.chmod(0o600)
    path.write_bytes(b"synthetic invalid image")
    with pytest.raises(ii.IntakeError, match="TIFF"):
        ii.build(path, dest, lambda _: None)
    assert not dest.exists() and not model


def test_rejects_non_tiff_workflows_and_unbounded_source(tmp_path, model):
    for suffix in ("dcm", "mrxs", "ome.tif"):
        path = _make(tmp_path / ("opaque." + suffix))
        with pytest.raises(ii.IntakeError):
            ii.build(path, tmp_path / "unused.npz", lambda _: None)
    fake = SimpleNamespace(
        width=120000, height=80000, _slide=SimpleNamespace(level_dims=[(120000, 80000)])
    )
    with pytest.raises(ii.IntakeError, match="overview"):
        ii._grid(fake, lambda _: None)
    assert not model


def test_interrupted_worker_and_partial_publish_are_never_visible(
    tmp_path, monkeypatch
):
    @contextmanager
    def failure():
        def fail(_):
            raise RuntimeError("sensitive decoder exception")

        yield fail

    monkeypatch.setattr(ii, "_encoder", failure)
    path = _make(tmp_path / "input.tif")
    with pytest.raises(ii.IntakeError) as caught:
        ii.build(path, tmp_path / "index.npz", lambda _: None)
    assert "sensitive" not in str(caught.value)
    assert list(tmp_path.iterdir()) == [path]


def test_atomic_verify_before_link(tmp_path, monkeypatch, model):
    def fail(*_args):
        raise OSError("private path")

    path = _make(tmp_path / "input.tif")
    monkeypatch.setattr(ii, "_read", fail)
    with pytest.raises(ii.IntakeError):
        ii.build(path, tmp_path / "index.npz", lambda _: None)
    assert list(tmp_path.iterdir()) == [path]


def test_real_local_encoder_on_invented_tiff(tmp_path):
    if not os.environ.get("DIVA_INDEX_WEIGHTS"):
        pytest.skip("Optional local CPU encoder unavailable")
    path = _make(tmp_path / "invented.tif")
    dest = tmp_path / "index.npz"
    ii.build(path, dest, lambda _: None)
    items, models = ii.load([path], [dest], ["PAS"], "sample")
    try:
        assert models[0].vectors[0].shape == (4, 384)
        assert len(models[0].detail.xy[0]) == 196
        assert np.isfinite(models[0].vectors[0]).all()
        assert np.std(models[0].vectors[0], axis=0).max() > 0.01
    finally:
        items[0].slide.close()


def test_native_crop_matches_viewer_at_odd_edges(tmp_path):
    from contextlib import closing

    path = tmp_path / "demo.ndpi"
    data = np.random.default_rng(42).integers(0, 256, (773, 1025, 3), dtype=np.uint8)
    tifffile.imwrite(path, data, photometric="rgb", tile=(256, 256), metadata=None)
    path.chmod(0o600)
    with closing(ii._open(path)) as slide:
        crop = ii._cropper(slide)
        points = ii._grid(slide, lambda _: None)
        assert len(points) == 6
        assert np.all(points >= 0) and np.all(points < [1025, 773])
        for x, y in points.tolist():
            expected = slide.region(x - 256, y - 256, 512, 512)
            np.testing.assert_array_equal(np.asarray(crop(x, y)), np.asarray(expected))
    assert slide._pin.closed
