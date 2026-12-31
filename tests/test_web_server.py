"""Offline checks for the DIVA browser API. All slides and features are invented."""

import asyncio
import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from diva_web import features, server
from diva_web.index import build, colour_demo
from diva_web.search import Index, Item

PORT = 8779
HOST = f"127.0.0.1:{PORT}"
TOKEN = "invented-test-value"
AUTH = {"Host": HOST, "Authorization": "Bearer " + TOKEN}
QUERY = dict(model=0, slide=0, x=100, y=100, centered=False, scope="all")


class Drawing:
    width, height, mpp = 768, 384, 0.5
    levels = [(768, 384), (384, 192)]

    def __init__(self):
        self.calls = []
        self.closed = False

    def tile(self, level, col, row):
        self.calls.append(("tile", level, col, row))
        w, h = self.levels[level]
        return Image.new("RGB", (min(512, w - col * 512), min(512, h - row * 512)), "#e278a5")

    def region(self, x, y, size, out):
        self.calls.append(("region", x, y, size, out))
        return Image.new("RGB", (out, out), "#ed99d7")

    def close(self):
        self.closed = True


def library():
    # The first two slides have a shared specimen. The third is independent.
    items = [
        Item(Drawing(), f"Example {i}", specimen=group, coordinate_scale=2)
        for i, group in enumerate(["group-hidden", "group-hidden", "different-hidden"])
    ]
    xy = [(100, 100), (199, 199), (200, 100), (200, 100), (300, 100), (500, 300)]
    vectors = [[3, 4, 0], [3, 4, 0], [6, 8, 0], [6, 8, 0], [0, 1, 0], [-4, 3, 1]]
    model = Index("Example model", items, [xy] * 3, [vectors] * 3, size=100, stride=50)
    return items, model


def client_for(items, model):
    app = server.app_for(items, [model], "Examples", PORT, TOKEN, notice="Synthetic")
    return TestClient(TestServer(app), headers=AUTH)


def test_loopback_auth_and_minimal_library(tmp_path, monkeypatch):
    # The public shell may load without a secret. It never contains slide data.
    (tmp_path / "index.html").write_text("<p>Viewer</p>", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", tmp_path)

    async def check():
        items, model = library()
        app = server.app_for(items, [model], "Examples", PORT, TOKEN)
        async with TestClient(TestServer(app)) as c:
            r = await c.get("/", headers={"Host": HOST})
            assert r.status == 200 and await r.text() == "<p>Viewer</p>"
            for url in ("/api/library", "/api/tile/0/0/0/0", "/api/patch/0/0/0", "/api/preview/0"):
                for headers in ({"Host": HOST}, {**AUTH, "Authorization": "Bearer wrong"}):
                    r = await c.get(url, headers=headers)
                    assert r.status == 401 and await r.read() == b""
                    assert r.headers["Cache-Control"] == "no-store"
            assert (await c.get("/api/library?token=" + TOKEN, headers={"Host": HOST})).status == 401
            for extra in (
                {"Host": f"foreign.invalid:{PORT}"},
                {"Host": "127.0.0.1:8800"},
                {"Origin": "https://foreign.invalid"},
                {"Sec-Fetch-Site": "cross-site"},
            ):
                r = await c.get("/api/library", headers={**AUTH, **extra})
                assert r.status == 403 and await r.read() == b""
            for url in ("/api/search", "/api/export"):
                assert (await c.post(url, headers={"Host": HOST}, json={})).status == 401
            assert not any(i.slide.calls for i in items)
            host = f"localhost:{PORT}"
            r = await c.get(
                "/api/library",
                headers={**AUTH, "Host": host, "Origin": "http://" + host, "Sec-Fetch-Site": "same-origin"},
            )
            assert r.status == 200
            assert r.headers["Referrer-Policy"] == "no-referrer"
            assert r.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
            assert "connect-src 'self'" in r.headers["Content-Security-Policy"]
            body = await r.text()
            assert TOKEN not in body and "hidden" not in body and "vectors" not in body
            data = await r.json()
            assert len(data["slides"]) == 3 and data["slides"][0]["levels"] == 2
            assert data["models"][0]["count"] == 18
            assert len(data["palette"]) == 128
        assert all(i.slide.closed for i in items)

    asyncio.run(check())


def test_images_search_and_route_bounds():
    async def check():
        items, model = library()
        async with client_for(items, model) as c:
            for path, dims in (("/api/tile/0/0/1/0", (256, 384)), ("/api/patch/0/1/4", (256, 256))):
                for _ in range(2):
                    r = await c.get(path)
                    assert r.status == 200 and r.content_type == "image/jpeg"
                    assert r.headers["Cache-Control"] == "no-store"
                    with Image.open(io.BytesIO(await r.read())) as im:
                        assert im.size == dims and im.mode == "RGB"
                        im.load()
            assert items[0].slide.calls == [("tile", 0, 1, 0)]
            assert items[1].slide.calls == [("region", 250, 50, 100, 256)]
            for path in (
                "/api/tile/-1/0/0/0",
                "/api/tile/3/0/0/0",
                "/api/tile/1/2/0/0",
                "/api/tile/1/1/1/0",
                "/api/tile/1/0/0/1",
                "/api/tile/0/0/abc/0",
                "/api/preview/-1",
                "/api/preview/3",
                "/api/patch/1/0/0",
                "/api/patch/0/3/0",
                "/api/patch/0/1/-1",
                "/api/patch/0/1/6",
            ):
                r = await c.get(path)
                assert r.status == 400 and await r.read() == b""
            assert (await c.get("/api/unlisted")).status == 404
            assert (await c.get("/api/search")).status == 405
            assert (await c.post("/api/search", json=QUERY)).status == 200
            for change in (
                {"model": True},
                {"slide": -1},
                {"x": "100"},
                {"y": 384},
                {"centered": 1},
                {"x": 720, "y": 10},
                {"x": None},
                {"scope": "unknown"},
            ):
                r = await c.post("/api/search", json={**QUERY, **change})
                assert r.status == 400 and await r.read() == b""
            for path in ("/api/search", "/api/export"):
                r = await c.post(path, data=b"{", headers={"Content-Type": "application/json"})
                assert r.status == 400 and not await r.read()
                r = await c.post(path, json={"data": "x" * (193 * 1024)})
                assert r.status == 413 and not await r.read()
            assert sum(len(i.slide.calls) for i in items) == 2

            items[0].fields = [{"box": [100, 50, 180, 90]}]
            for i in [0, 1]:
                r = await c.get(f"/api/preview/{i}")
                assert r.status == 200 and Image.open(io.BytesIO(await r.read())).size == (192, 192)
            # Use the first field if specified, otherwise use the middle indexed patch.
            assert items[0].slide.calls[-1] == ("region", 145, 50, 90, 192)
            assert items[1].slide.calls[-1] == ("region", 100, 0, 200, 192)

            def broken(*args):
                raise OSError("internal codec detail")

            items[2].slide.tile = broken
            r = await c.get("/api/tile/2/0/0/0")
            assert r.status == 500 and not await r.read()

    asyncio.run(check())


def test_geojson_positions_and_physical_units():
    async def check():
        items, model = library()
        rect = dict(kind="box", label="Review", points=[32, 46, 12, 6])
        ruler = dict(kind="ruler", points=[5, 10, 65, 90])
        async with client_for(items, model) as c:
            r = await c.post("/api/export", json={"slide": 0, "drawings": [rect, ruler]})
            assert r.status == 200
            data = await r.json()
            assert data["type"] == "FeatureCollection" and data["diva"]["size"] == [1536, 768]
            region, line = data["features"]
            assert region["properties"]["classification"]["name"] == "Review"
            assert set(map(tuple, region["geometry"]["coordinates"][0])) == {
                (24, 12),
                (64, 12),
                (24, 92),
                (64, 92),
            }
            assert region["properties"]["diva"]["stats"]["area"] == pytest.approx(200)
            assert line["geometry"] == {"type": "LineString", "coordinates": [[10, 20], [130, 180]]}
            assert line["properties"]["length_um"] == pytest.approx(50)
            items[0].slide.mpp = None
            assert server.geojson(items[0], [ruler])["features"][0]["properties"]["length_um"] is None
            for change in (
                {"label": "unlisted"},
                {"kind": "other"},
                {"points": [1, 2, 1, 4]},
                {"points": [-1, 1, 2, 3]},
                {"points": [1, True, 2, 3]},
                {"points": [1, 2, 3, 385]},
                {"points": [1, 2, 3]},
            ):
                r = await c.post("/api/export", json={"slide": 0, "drawings": [{**rect, **change}]})
                assert r.status == 400
            with pytest.raises(ValueError):
                server.geojson(items[0], [{**ruler, "points": [1, 2, 3, float("nan")]}])
            with pytest.raises(ValueError):
                server.geojson(items[0], [rect] * 1001)

    asyncio.run(check())


def test_cosine_scope_and_overlap():
    items, model = library()
    assert model.nearest(0, 303, 101) == 4
    same = model.search(0, 0, False, "same")
    # Diagonally overlapping the query by even one pixel excludes a window.
    # Touching is fine. One of the duplicate positions must also disappear.
    assert [(m["slide"], m["point"]) for m in same["matches"]] == [(0, 2), (0, 4), (0, 5)]
    assert [m["score"] for m in same["matches"]] == pytest.approx([1, 0.8, 0], abs=1e-6)
    assert {m["slide"] for m in model.search(0, 0, False, "other")["matches"]} == {2}
    assert {m["slide"] for m in model.search(0, 0, False, "all")["matches"]} == {0, 1, 2}
    assert {m["slide"] for m in model.search(0, 0, False, "related")["matches"]} == {1}
    items[0].specimen = items[1].specimen = ""
    assert not model.search(0, 0, False, "related")["matches"]
    for center in (True, False):
        result = model.search(0, 0, center, "all")
        vectors = np.array(model.vectors[0], dtype=float)
        if center:
            vectors -= vectors.mean(0)
        ref = vectors @ vectors[0] / (np.linalg.norm(vectors[0]) * np.linalg.norm(vectors, axis=1))
        np.testing.assert_allclose(result["scores"][0], ref, atol=1e-5)
        for k, hit in enumerate(result["matches"]):
            i, j = hit["slide"], hit["point"]
            for other in result["matches"][:k]:
                if other["slide"] == i:
                    assert max(abs(model.xy[i][j] - model.xy[i][other["point"]])) >= model.size
    with pytest.raises(ValueError):
        server.app_for(items[:], [model], "Wrong order", PORT, TOKEN)


def test_index_grid_budget_glass_and_vector_validation():
    slide = Drawing()
    items = [Item(slide, "One")]
    seen = []

    def encoder(images):
        seen.append(len(images))
        return colour_demo(images)

    model = build(items, encoder, "Colour", size=256, stride=192, batch=3, budget=8)
    assert seen == [3, 3, 2] and model.total == 8
    assert model.describe()["dim"] == 7 * 7 * 6
    assert model.xy[0][0].tolist() == [96, 96] and model.xy[0][-1].tolist() == [672, 288]
    with pytest.raises(ValueError, match="Constant features"):
        model.search(0, 0, True, "all")
    with pytest.raises(ValueError, match="budget"):
        build(items, encoder, "Colour", size=256, stride=192, budget=7)
    slide.region = lambda x, y, size, out: Image.new("RGB", (out, out), "white")
    with pytest.raises(ValueError, match="No tissue"):
        build(items, encoder, "Colour", size=256, stride=192)
    for xy, vector in (
        ([0, 0], [0, 0, 0]),
        ([1, 1], [1, 2, np.nan]),
        ([1, 2], [1, 2]),
        ([1, -1], [1, 2, 3]),
        ([768, 0], [1, 2, 3]),
    ):
        with pytest.raises(ValueError):
            Index("invalid", items, [[xy]], [[vector]], 100, 50)


def test_distillpath_rejects_missing_or_incompatible_weights(tmp_path, monkeypatch):
    # No model or ML dependency is required to exercise the loader guards.
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "timm", SimpleNamespace())
    with pytest.raises(ValueError, match="safetensors"):
        features.distillpath(tmp_path)
    (tmp_path / "model.safetensors").touch()

    def fake_model(name, *, pretrained, num_classes):
        assert name.startswith("local-dir:") and pretrained and num_classes == 0
        return SimpleNamespace(eval=lambda: SimpleNamespace(num_features=768))

    monkeypatch.setattr(sys.modules["timm"], "create_model", fake_model, raising=False)
    with pytest.raises(ValueError, match="DistillPath"):
        features.distillpath(tmp_path)


def test_patch_tokens_exclude_prefix_and_average_without_ml_install(tmp_path, monkeypatch):
    """The offline wrapper's input scale, prefix handling and output checks."""
    from contextlib import nullcontext

    class Tensor(np.ndarray):
        def to(self, device):
            assert device == "cpu"
            return self

        def permute(self, *axes):
            return self.transpose(axes)

        def float(self):
            return self.astype(np.float32)

        def cpu(self):
            return self

        def numpy(self):
            return np.asarray(self)

    def fake_tensor(a, device):
        return SimpleNamespace(view=lambda *dims: np.asarray(a, np.float32).reshape(*dims))

    fake_torch = SimpleNamespace(
        tensor=fake_tensor,
        inference_mode=lambda: lambda fn: fn,
        autocast=lambda **kwargs: nullcontext(),
        from_numpy=lambda x: x.view(Tensor),
        isfinite=np.isfinite,
    )
    tokens = np.zeros((2, 4, 384), dtype=np.float32).view(Tensor)
    tokens[:, :2] = 100
    tokens[0, 2:] = [np.full(384, 2), np.full(384, 6)]
    tokens[1, 2:] = -1

    def forward(data):
        assert data.shape == (2, 3, 224, 224)
        np.testing.assert_allclose(data[0, :, 0, 0], [1, 0, -2])
        return tokens

    model = SimpleNamespace(
        num_features=384,
        patch_embed=SimpleNamespace(patch_size=(16, 16)),
        num_prefix_tokens=2,
        pretrained_cfg={"mean": [0.5, 0, 0.5], "std": [0.5, 1, 0.25]},
        forward_features=forward,
        eval=lambda: model,
        to=lambda device: model,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "timm", SimpleNamespace(create_model=lambda *a, **k: model))
    (tmp_path / "model.safetensors").touch()
    encode = features.distillpath(tmp_path)
    images = np.zeros((2, 224, 224, 3), dtype=np.uint8)
    images[0, :, :, 0] = 255
    assert np.array_equal(encode(images), np.stack([np.full(384, 4), np.full(384, -1)]))
    for bad in (images.astype(np.float32), images[:, :200], images[:, :, :, :1]):
        with pytest.raises(ValueError):
            encode(bad)
    tokens[0, -1, 0] = np.nan
    with pytest.raises(ValueError, match="Non-finite"):
        encode(images)


@pytest.mark.skipif(os.name != "posix", reason="Unix sockets require POSIX")
def test_private_link_socket_is_loopback_only_and_rejects_shared_directories(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    folder = Path("access")
    folder.mkdir(mode=0o700)
    path = folder / "link.sock"
    monkeypatch.setattr(server.secrets, "token_urlsafe", lambda n: TOKEN)

    async def consume(app):
        app.freeze()
        await app.startup()
        try:
            reader, writer = await asyncio.open_unix_connection(str(path))
            try:
                assert await reader.readline() == f"http://{HOST}/#{TOKEN}\n".encode()
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            await app.cleanup()

    def run(app, **kwargs):
        assert kwargs["host"] == "127.0.0.1" and kwargs["port"] == PORT
        assert kwargs["access_log"] is None and kwargs["print"] is None
        asyncio.run(consume(app))

    monkeypatch.setattr(server.web, "run_app", run)
    items, model = library()
    server.serve(items, [model], "Example", port=PORT, link_socket=path)
    output = capsys.readouterr()
    assert TOKEN not in output.out + output.err

    # A mistaken output name must never cause a regular file to be unlinked.
    existing = folder / "keep.txt"
    existing.write_text("unchanged", encoding="utf-8")
    items, model = library()
    with pytest.raises(ValueError):
        server.serve(items, [model], "Example", port=PORT, link_socket=existing)
    assert existing.read_text(encoding="utf-8") == "unchanged"
    folder.chmod(0o750)
    with pytest.raises(ValueError):
        server.serve(items, [model], "Example", port=PORT, link_socket=path)


def test_lazy_overlays_keep_old_thumbnails_and_detect_replacement():
    async def check():
        items, model = library()
        items[1].layers = [dict(id="dots", defaultHidden=True, objects=[dict(x=90, y=70)])]
        async with client_for(items, model) as c:
            data = await (await c.get("/api/library?view=1")).json()
            deferred = data["slides"][1]
            assert deferred["deferred"] and deferred["layers"] == []
            assert deferred["defaultOff"] == ["dots"]
            original = await (await c.get("/api/overlays/1")).json()
            assert original["revision"] == 0 and original["layers"] == items[1].layers
            items[1].layers = [dict(id="boxes", objects=[dict(x=410, y=320)])]
            changed = await (await c.get("/api/changes")).json()
            assert changed == dict(revisions=[0, 1, 0], strides=[None])
            assert (await (await c.get("/api/overlays/1")).json())["revision"] == 1
            for version, x in [(1, 410), (0, 90)]:
                r = await c.get(f"/api/finding/1/0/0?revision={version}")
                assert r.status == 200 and items[1].slide.calls[-1][1] == x - 35
            for url in ("/api/overlays/-1", "/api/overlays/3", "/api/finding/1/0/0?revision=2"):
                assert (await c.get(url)).status == 400
            for url in ("/api/changes", "/api/overlays/1"):
                assert (await c.get(url, headers={"Authorization": "Bearer invalid"})).status == 401

    asyncio.run(check())


def test_constant_fields_dont_become_false_matches():
    items, _ = library()
    v = np.full((199, 3), [0.1, 1.1, 0.37], dtype=np.float32)
    idx = Index("uniform", items[:1], [[(n, 1) for n in range(199)]], [v], 32, 32)
    with pytest.raises(ValueError):
        idx.search(0, 0, True, "all")
