"""Small, generated TIFFs exercise the browser adapter through real DIVA reads."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import numpy as np
import pytest
import tifffile
from PIL import Image

from diva_web.reader import Slide, make_demo


def write_grid(path, w=1031, h=519):
    y, x = np.indices((h, w), dtype=np.uint16)
    rgb = np.stack((x % 197, y % 211, (x + y) % 251), axis=-1).astype(np.uint8)
    tifffile.imwrite(path, rgb, tile=(128, 128), photometric="rgb", metadata=None)
    return Image.fromarray(rgb)


def test_pyramid_uses_stored_levels_and_excludes_associated_images(tmp_path, monkeypatch):
    path = tmp_path / "demo.tif"
    make_demo(path)
    with pytest.raises(FileExistsError):
        make_demo(path)
    slide = Slide(path)
    assert slide.levels == [(3072, 2048), (1536, 1024), (768, 512), (384, 256)]
    assert slide.mpp == pytest.approx(0.5)
    calls = []
    read = slide._slide.read_tile_bgrx

    def counted(*args):
        calls.append(args)
        return read(*args)

    monkeypatch.setattr(slide._slide, "read_tile_bgrx", counted)
    monkeypatch.setattr(slide._slide, "load_previews", lambda: pytest.fail("No associated images"))
    with tifffile.TiffFile(path) as tif:
        for i in range(4):
            expected = tif.pages[i].asarray()[:512, :512]
            assert np.array_equal(slide.tile(i, 0, 0), expected)
    assert calls == [(i, 0, 0) for i in range(4)]
    assert slide.tile(2, 1, 0).size == (256, 512)
    slide.close()


def test_single_level_odd_edges_padding_and_tile_seams(tmp_path):
    path = tmp_path / "odd.tif"
    grid = write_grid(path)
    s = Slide(path)
    assert s.levels == [(1031, 519), (516, 260), (258, 130)]
    assert s.mpp is None
    assert np.array_equal(s.tile(0, 2, 1), grid.crop((1024, 512, 1031, 519)))
    assert np.array_equal(s.region(480, 411, 100, 100), grid.crop((480, 411, 580, 511)))
    assert np.array_equal(
        s.region(-1, -1, 3, 3),
        np.array(
            [
                [[255, 255, 255], [255, 255, 255], [255, 255, 255]],
                [[255, 255, 255], [0, 0, 0], [1, 0, 1]],
                [[255, 255, 255], [0, 1, 1], [1, 1, 2]],
            ]
        ),
    )
    assert s.region(9999, 0, 50, 20).getextrema() == ((255, 255),) * 3
    assert s.region(-300, -300, 10, 4).getextrema() == ((255, 255),) * 3
    for level in (1, 2):
        width, height = s.levels[level]
        scale = 2**level
        pad = Image.new("RGB", (scale * width, scale * height), "white")
        pad.paste(grid)
        expected = pad.resize((width, height), Image.Resampling.BOX)
        actual = np.concatenate(
            [np.asarray(s.tile(level, i, 0)) for i in range((width + 511) // 512)], axis=1
        )
        # Pillow can round a half-way value differently in a narrow edge tile.
        np.testing.assert_allclose(actual, np.asarray(expected), rtol=0, atol=1)
    for tile in [(-1, 0, 0), (0, 0, -1), (0, 3, 0), (3, 0, 0), (1, 0, 1), (0, 1.5, 0)]:
        with pytest.raises(ValueError):
            s.tile(*tile)
    for size, out in [(0, 100), (100, 0), (float("nan"), 10), (200, 4096), (99999, 1)]:
        with pytest.raises(ValueError):
            s.region(0, 0, size, out)
    s.close()


def test_non_dyadic_pyramid(tmp_path):
    path = tmp_path / "thirds.tif"
    with tifffile.TiffWriter(path) as writer:
        for i, size in enumerate([(4608, 1536), (1536, 512)]):
            w, h = size
            rgb = np.zeros((h, w, 3), dtype=np.uint8)
            rgb[:, :, i] = 128
            writer.write(rgb, tile=(256, 256), photometric="rgb", subfiletype=i, metadata=None)
    s = Slide(path)
    assert s.tile(1, 0, 0).getpixel((150, 100)) == (128, 0, 0)
    assert s.tile(2, 0, 0).getpixel((150, 100)) == (0, 128, 0)
    assert s.tile(2, 2, 0).size == (128, 384)
    assert s.region(3020.75, 4.5, 997, 200).getpixel((10, 50)) == (0, 128, 0)
    s.close()


def test_shutdown_waits_for_active_reads(tmp_path, monkeypatch):
    path = tmp_path / "work.tif"
    grid = write_grid(path)
    s = Slide(path)
    ready = Event()
    release = Event()
    read = s._native

    def wait(*args):
        ready.set()
        assert release.wait(5)
        return read(*args)

    monkeypatch.setattr(s, "_native", wait)
    with ThreadPoolExecutor(2) as pool:
        tile = pool.submit(s.tile, 0, 0, 0)
        assert ready.wait(5)
        done = pool.submit(s.close)
        assert not done.done()
        release.set()
        assert np.array_equal(tile.result(), grid.crop((0, 0, 512, 512)))
        done.result()
    s.close()
    with pytest.raises(RuntimeError):
        s.tile(0, 0, 0)
    with pytest.raises(RuntimeError):
        s.region(0, 0, 64, 32)


def test_reader_error_is_generic(tmp_path):
    with pytest.raises(ValueError) as err:
        Slide(tmp_path / "unavailable.tif")
    assert "unavailable" not in str(err.value)
