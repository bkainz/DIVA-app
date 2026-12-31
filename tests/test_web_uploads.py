"""Loopback intake tests. No real slides or benchmark inputs."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("aiohttp")
pytest.importorskip("diva_web.server")
from aiohttp.test_utils import TestClient, TestServer

from diva_web import intake
from diva_web.search import Index, Item
from diva_web.server import app_for

AUTH = {"Host": "127.0.0.1:8779", "Authorization": "Bearer invented"}
SIZE = 310_001  # larger than the normal JSON body limit
SLIDE = {"size": SIZE, "extension": "svs", "stain": "PAS"}
PLAN = {"patient": 0, "biopsy": 0, "confirmed": True, "slides": [SLIDE]}


def fixture(stains):
    items = [
        Item(
            SimpleNamespace(
                width=512, height=512, mpp=0.25, levels=[(512, 512)], close=lambda: None
            ),
            stain,
            specimen="shared",
        )
        for stain in stains
    ]
    return items, [
        Index(
            "dummy",
            items,
            [[(64, 64), (448, 448)]] * len(items),
            [np.eye(3)[:2]] * len(items),
            256,
            256,
        )
    ]


def client(adapter):
    items, indexes = fixture(["Base"])
    app = app_for(
        items, indexes, "Demo", 8779, "invented", brand="Sample-DIVA", intake=adapter
    )
    return TestClient(TestServer(app), headers=AUTH)


async def submit(c, adapter, plan, *, bad=False):
    r = await c.post("/api/intake", json=plan)
    assert r.status == 200
    key = (await r.json())["upload"]
    url = "/api/intake/" + key
    for i, spec in enumerate(plan["slides"]):
        blob = (b"!" if bad else b"X") * spec["size"]
        assert (await c.put(f"{url}/{i}", data=blob)).status == 204
        assert (await c.put(f"{url}/{i}", data=blob)).status == 409
    assert (await c.post(url + "/finish", json={})).status == 202
    await asyncio.wait_for(adapter.queue.join(), 10)
    return "/api/workspaces/" + key + "/library"


def test_isolated_biopsy_versions_and_restart(tmp_path, monkeypatch):
    calls = []

    def build(path, dest, progress):
        assert path.stat().st_mode & 0o077 == 0
        if path.read_bytes()[0] == 33:
            raise RuntimeError("sensitive decoder message")
        dest.write_bytes(b"synthetic")
        progress(90)
        calls.append(1)

    def load(paths, indexes, stains, alias):
        assert all(index.is_file() for index in indexes)
        assert len(paths) == len(indexes) == len(stains)
        return fixture(stains)

    monkeypatch.setattr(intake.encoder, "build", build)
    monkeypatch.setattr(intake.encoder, "load", load)

    async def check():
        root = tmp_path / "intake"
        adapter = intake.Intake(root)
        async with client(adapter) as c:
            html = await (await c.get("/", headers={"Authorization": ""})).text()
            assert '<div class="brand">Sample-DIVA</div>' in html
            first = await submit(c, adapter, PLAN)
            add = dict(PLAN, patient=1, biopsy=1, slides=[dict(SLIDE, stain="H&E")])
            second = await submit(c, adapter, add)
            assert len(calls) == 2  # appending never re-encodes earlier slides
            for url, n in [(second, 2), (first, 1), ("/api/library", 1)]:
                body = await (await c.get(url)).json()
                assert len(body["slides"]) == n
            failed = await submit(c, adapter, add, bad=True)
            assert (await c.get(failed)).status == 404
            assert (await c.get(second)).status == 200
            await submit(c, adapter, dict(PLAN, patient=1))
            await submit(c, adapter, PLAN)
        async with client(intake.Intake(root)) as c:
            assert (await c.get(second)).status == 200
            listing = await c.get("/api/intake")
            assert "sensitive" not in await listing.text()
            patients = (await listing.json())["patients"]
            assert [len(p["biopsies"]) for p in patients] == [2, 1]
            row = patients[0]["biopsies"][0]
            assert row["slides"] == 2 and row["state"] == "ready" and row["message"]
            assert row["stains"] == ["PAS", "H&E"]

    asyncio.run(check())


def test_input_limits_no_paths_and_abort(tmp_path):
    async def check():
        adapter = intake.Intake(tmp_path / "intake")
        async with client(adapter) as c:
            for method, url in [
                ("GET", "/api/intake"),
                ("POST", "/api/intake"),
                ("PUT", "/api/intake/unknown/0"),
                ("DELETE", "/api/intake/unknown"),
            ]:
                assert (
                    await c.request(method, url, headers={"Authorization": ""})
                ).status == 401
            for change, code in [
                ({"confirmed": False}, 400),
                ({"patient": True}, 400),
                ({"biopsy": 9}, 404),
                ({"patient": 9}, 404),
                ({"patientName": "x"}, 400),
                ({"slides": []}, 400),
                ({"slides": [SLIDE] * 25}, 413),
                ({"slides": [dict(SLIDE, size=1 << 38)]}, 413),
                ({"slides": [dict(SLIDE, extension="../tif")]}, 400),
                ({"slides": [dict(SLIDE, name="example.tif")]}, 400),
                ({"slides": [dict(SLIDE, stain="arbitrary text")]}, 400),
            ]:
                assert (await c.post("/api/intake", json=PLAN | change)).status == code
            key = (await (await c.post("/api/intake", json=PLAN)).json())["upload"]
            url = "/api/intake/" + key
            assert (await c.post(url + "/finish")).status == 409
            assert (await c.put(url + "/1", data=b"x")).status == 409
            assert (await c.put(url + "/0", data=b"x")).status == 400
            assert (await c.delete(url)).status == 204
            assert not list(adapter.base.iterdir())
            assert (await c.post(url + "/finish")).status == 404

    asyncio.run(check())
