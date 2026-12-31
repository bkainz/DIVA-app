"""Profile counts on invented shapes only. The detector never sees a study."""

import asyncio

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageDraw

from diva_web import cells, server
from diva_web.search import Index, Item


class Drawing:
    width, height, mpp = 2048, 2048, 0.5

    def __init__(self):
        self.calls = 0

    def region(self, x, y, size, out):
        self.calls += 1
        assert size == out <= cells.MAX_SIDE
        im = Image.new("RGB", (size, size), "#f3d9e7")
        draw = ImageDraw.Draw(im)
        # One round, one elongated and one intermediate dark object. The
        # fourth touches the box boundary. The last lies below the rectangle.
        for box in [
            (8, 42, 22, 56),
            (58, 24, 80, 30),
            (109, 54, 125, 64),
            (292, 12, 315, 31),
            (99, 215, 115, 230),
        ]:
            draw.ellipse(box, fill="#59307b")
        return im

    def close(self):
        pass


BOX = [50, 20, 300, 200]


def test_positions_edge_filter_and_shares():
    data = cells.detect(Item(Drawing(), "Invented", coordinate_scale=2), BOX)
    assert not data["limited"] and data["box"] == BOX and data["total"] == 3
    assert [g["name"] for g in data["classes"]] == ["Round", "Elongated", "Other"]
    assert all(
        g["count"] == 1 and g["share"] == pytest.approx(1 / 3) for g in data["classes"]
    )
    assert len(data["objects"]) == 3
    for o in data["objects"]:
        x, y = [(65.5, 69.5), (119.5, 47.5), (167.5, 79.5)][o["group"]]
        assert abs(o["x"] - x) < 0.6 and abs(o["y"] - y) < 0.6
        assert o["area"] > 0 and o["ratio"] >= 1


@pytest.mark.parametrize("fill", ["white", "#835392", "#f7e6ed"])
def test_flat_fields_do_not_generate_candidates(fill):
    slide = Drawing()
    slide.mpp = None
    slide.region = lambda x, y, size, out: Image.new("RGB", (out, out), fill)
    data = cells.detect(Item(slide, "Blank"), BOX)
    assert not data["objects"] and not data["total"] and not data["limited"]
    assert all(not c["count"] and not c["share"] for c in data["classes"])


def test_refuse_excessive_count_without_returning_a_partial_total(monkeypatch):
    monkeypatch.setattr(cells, "MAX_OBJECTS", 2)
    assert cells.detect(Item(Drawing(), "Many"), BOX) == {"box": BOX, "limited": True}


@pytest.mark.parametrize(
    "box",
    [
        None,
        [],
        {},
        [0, 0, 16],
        [False, 0, 90, 90],
        [float("nan"), 0, 16, 16],
        [-1, 0, 80, 80],
        [0, 0, 15, 80],
        [0, 0, 80, 1537],
        [2000, 0, 80, 80],
        [0, 0, 20, 10**25],
        [0, 2048, 16, 16],
    ],
)
def test_invalid_box_never_reads_pixels(box):
    slide = Drawing()
    with pytest.raises(ValueError):
        cells.detect(Item(slide, "Drawing"), box)
    assert not slide.calls


def test_authenticated_counts_only():
    async def check():
        slide = Drawing()
        items = [Item(slide, "Invented")]
        idx = Index("Test", items, [[[12, 12]]], [np.ones((1, 3))], 128, 64)
        app = server.app_for(items, [idx], "Demo", 8779, "unit-test")
        headers = {"Host": "127.0.0.1:8779"}
        async with TestClient(TestServer(app)) as client:
            payload = {"slide": 0, "box": BOX}
            res = await client.post("/api/cells", headers=headers, json=payload)
            assert res.status == 401
            headers["Authorization"] = "Bearer unit-test"
            for bad in [
                {"slide": -1, "box": BOX},
                {"slide": 0, "box": [0, 0, 9000, 9000]},
            ]:
                assert (
                    await client.post("/api/cells", headers=headers, json=bad)
                ).status == 400
            assert not slide.calls
            res = await client.post("/api/cells", headers=headers, json=payload)
            assert res.status == 200 and res.headers["Cache-Control"] == "no-store"
            assert (await res.json())["total"] == 3 and slide.calls == 1

    asyncio.run(check())


def test_cells_in_browser_with_slide_and_case_switch(tmp_path):
    """Two views in one group, then a different group, all on invented patterns."""
    import socket

    from aiohttp import web

    from diva_web.index import build, colour_demo
    from diva_web.reader import Slide, make_demo

    pw = pytest.importorskip("playwright.async_api")
    path = tmp_path / "pattern.tif"
    make_demo(path)

    async def check():
        items = [
            Item(
                Slide(path), label, fields=[{"box": box, "points": []}], specimen=group
            )
            for label, group, box in [
                ("A", "First", [250, 250, 1800, 1200]),
                ("B", "First", [500, 550, 510, 400]),
                ("C", "Second", [200, 200, 1800, 1200]),
            ]
        ]
        idx = build(items, colour_demo, "Colour")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            app = server.app_for(
                items,
                [idx],
                "Demo",
                port,
                "unit-test",
                case_labels=[i.specimen for i in items],
            )
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            try:
                await web.SockSite(runner, sock).start()
                async with pw.async_playwright() as driver:
                    browser = await driver.chromium.launch()
                    page = await browser.new_page(
                        viewport={"width": 1450, "height": 920}
                    )
                    errors = []
                    page.on("pageerror", lambda e: errors.append(e.name))
                    await page.goto(f"http://127.0.0.1:{port}/#unit-test")
                    await page.wait_for_function("() => data && data.matches.length")
                    await page.click('[data-tab="cells"]')
                    assert "Zoom" in await page.inner_text("#cellRun")
                    await page.click("#cellRun")
                    count = await page.inner_text("#cellTotal")
                    assert count != "0"
                    assert await page.locator(".cellGroup").count() == 3
                    await page.locator(".cellGroup").first.click()
                    await page.locator(".cellObject").first.click()
                    assert not await page.locator(".cellObject:not(.cellType0)").count()
                    await page.wait_for_selector(".cellObject.on")
                    await page.uncheck("#cellMarkers")
                    await page.check("#cellMarkers")
                    await page.click("#cellRegion")
                    await page.click('[data-tab="matches"]')
                    assert not await page.locator("#cells").is_visible()
                    await page.click('[data-tab="cells"]')
                    assert await page.inner_text("#cellTotal") == count
                    assert await page.locator(".slide:visible").count() == 2
                    await page.locator(".slide:visible").nth(1).click()
                    await page.wait_for_function(
                        "() => sid === 1 && tab === 'cells' && $('cellTotal')"
                    )
                    assert await page.inner_text("#cellTotal") not in ("0", count)
                    await page.select_option("#cases", "2")
                    await page.wait_for_function(
                        "() => sid === 2 && tab === 'matches' && data?.slide === 2"
                    )
                    assert await page.locator(".slide:visible").count() == 1
                    assert not await page.locator("#cells").is_visible()
                    await page.click('[data-tab="cells"]')
                    assert not await page.locator("#cellTotal").count()
                    assert "Zoom" in await page.inner_text("#cellRun")
                    assert not errors
                    await browser.close()
            finally:
                await runner.cleanup()

    asyncio.run(check())
