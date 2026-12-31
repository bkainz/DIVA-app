"""Loopback-only viewer integration with an in-memory host and generated colours."""

import asyncio
import io
import socket

import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from diva_web import server
from diva_web.search import Index, Item

FIRST, NEW, APPENDED, MISSING = (c * 32 for c in "abcd")
TOKEN = "fixture-secret"
HOST = {"Host": "127.0.0.1:8779"}
AUTH = {**HOST, "Authorization": "Bearer " + TOKEN}


class Pattern:
    width = height = 512
    levels = ((512, 512),)
    mpp = 0.5

    def __init__(self, value):
        self.value = value
        self.closed = False

    def region(self, x, y, size, out):
        assert not self.closed
        return Image.new("RGB", (out, out), (self.value, 90, 130))

    def tile(self, level, col, row):
        return self.region(0, 0, 512, 512)

    def close(self):
        self.closed = True


def library(label, value, n=1):
    items = [Item(Pattern(value), f"Pattern {i + 1}", specimen=label) for i in range(n)]
    xy = [[96, 96], [256, 256], [96, 384], [384, 96]]
    index = Index(label, items, [xy] * n, [np.eye(4)] * n, 128, 128)
    return {
        "items": items,
        "indexes": [index],
        "label": label,
        "case_labels": [label] * n,
    }


class Host:
    """Only records requests. The generated viewer never decodes an upload."""

    def __init__(self):
        self.opened = []
        self.requests = []
        self.uploads = []
        self.cancelled = []
        self.full = False
        self.revisions = {FIRST: ("First", 85, 1)}
        self.current = {1: FIRST}

    async def open(self, key):
        self.opened.append(key)
        if key not in self.revisions:
            raise web.HTTPNotFound()
        return library(*self.revisions[key])

    def install(self, app):
        app.router.add_get("/api/intake", self.inventory)
        app.router.add_post("/api/intake", self.create)
        app.router.add_put("/api/intake/transfer/{i}", self.receive)
        app.router.add_post("/api/intake/transfer/finish", self.finish)
        app.router.add_delete("/api/intake/transfer", self.cancel)

    async def inventory(self, req):
        patients = []
        for number, key in self.current.items():
            n = self.revisions[key][2]
            biopsy = {
                "number": 1,
                "workspace": key,
                "slides": n,
                "state": "ready",
                "progress": 100,
                "message": "",
                "stains": ["A", "B"][:n],
            }
            patients.append({"number": number, "biopsies": [biopsy]})
        return web.json_response(
            {
                "patients": patients,
                "extensions": ["tif"],
                "stains": ["A", "B"],
                "maxBytes": 1024**2,
                "maxSlides": 3,
            }
        )

    async def create(self, req):
        self.requests.append(await req.json())
        return web.json_response({"upload": "transfer"})

    async def receive(self, req):
        self.uploads.append(
            (
                int(req.match_info["i"]),
                req.content_type,
                req.headers.get("Content-Disposition"),
                await req.read(),
            )
        )
        if self.full:
            raise web.HTTPInsufficientStorage()
        return web.Response(status=204)

    async def finish(self, req):
        if await req.json() != {}:
            raise web.HTTPBadRequest()
        request = self.requests[-1]
        if (request["patient"], request["biopsy"]) == (0, 0):
            self.current[2] = NEW
            self.revisions[NEW] = ("New", 165, len(request["slides"]))
        elif (request["patient"], request["biopsy"]) == (1, 1):
            self.current[1] = APPENDED
            self.revisions[APPENDED] = ("Appended", 205, 1 + len(request["slides"]))
        else:
            raise web.HTTPBadRequest()
        return web.json_response({"queued": True})

    async def cancel(self, req):
        self.cancelled.append(req.path)
        return web.Response(status=204)


def app(host, port=8779):
    return server.app_for(
        **library("Built in", 25),
        port=port,
        token=TOKEN,
        brand="Sample-DIVA",
        intake=host,
    )


def test_standalone_viewer_does_not_enable_import_or_workspace_routes():
    async def check():
        async with TestClient(TestServer(app(None))) as client:
            response = await client.get("/api/library", headers=AUTH)
            assert not (await response.json())["intake"]
            for route in ["/api/intake", f"/api/workspaces/{FIRST}/library"]:
                assert (await client.get(route, headers=AUTH)).status == 404

    asyncio.run(check())


def test_authentication_scope_and_revision_isolation():
    async def check():
        host = Host()
        host.revisions[APPENDED] = ("Appended", 205, 2)
        async with TestClient(TestServer(app(host))) as client:
            shell = await client.get("/", headers=HOST)
            text = await shell.text()
            assert "Sample-DIVA" in text and TOKEN not in text and FIRST not in text
            for path in ["/intake.js", "/intake.css"]:
                assert (await client.get(path, headers=HOST)).status == 200
            for method, path in [
                ("GET", "/api/intake"),
                ("POST", "/api/intake"),
                ("PUT", "/api/intake/transfer/0"),
                ("DELETE", "/api/intake/transfer"),
                ("POST", "/api/intake/transfer/finish"),
                ("GET", f"/api/workspaces/{FIRST}/library"),
                ("GET", f"/api/workspaces/{FIRST}/tile/0/0/0/0"),
            ]:
                response = await client.request(method, path, headers=HOST)
                assert response.status == 401
            foreign = {**AUTH, "Origin": "https://example.invalid"}
            assert (await client.get("/api/intake", headers=foreign)).status == 403
            assert (
                not host.opened
                and not host.requests
                and not host.uploads
                and not host.cancelled
            )
            for key in ["not-a-key", FIRST[:-1], MISSING]:
                for resource in ["library", "tile/0/0/0/0"]:
                    response = await client.get(
                        f"/api/workspaces/{key}/{resource}", headers=AUTH
                    )
                    assert response.status == 404 and not await response.read()
            assert host.opened == [MISSING, MISSING]
            for key, label, n, red in [
                ("", "Built in", 1, 25),
                (FIRST, "First", 1, 85),
                (APPENDED, "Appended", 2, 205),
                (FIRST, "First", 1, 85),
            ]:
                url = "/api" + ("/workspaces/" + key if key else "")
                res = await client.get(url + "/library?view=1", headers=AUTH)
                assert res.status == 200 and res.headers["Cache-Control"] == "no-store"
                content = await res.json()
                assert content["intake"] and content["label"] == label
                assert len(content["slides"]) == n == len(content["models"][0]["xy"])
                for path in ["/tile/0/0/0/0", "/preview/0", "/patch/0/0/0"]:
                    res = await client.get(url + path, headers=AUTH)
                    with Image.open(io.BytesIO(await res.read())) as im:
                        assert abs(im.getpixel((0, 0))[0] - red) <= 3
                payload = {
                    "model": 0,
                    "slide": 0,
                    "x": 96,
                    "y": 96,
                    "centered": False,
                    "scope": "all",
                }
                res = await client.post(url + "/search", headers=AUTH, json=payload)
                assert len((await res.json())["scores"]) == n
                assert (
                    await client.get(url + f"/preview/{n}", headers=AUTH)
                ).status == 400
            assert host.opened[-2:] == [FIRST, APPENDED]

    asyncio.run(check())


def sample(value):
    stream = io.BytesIO()
    Image.new("RGB", (5, 6), (value, 128, 30)).save(stream, format="TIFF")
    return {
        "name": f"generated-{value}.TIF",
        "mimeType": "image/tiff",
        "buffer": stream.getvalue(),
    }


def test_browser_create_append_and_reopen_workspace():
    pw = pytest.importorskip("playwright.async_api")

    async def check():
        host = Host()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            base = f"http://127.0.0.1:{port}/"
            runner = web.AppRunner(app(host, port), access_log=None)
            await runner.setup()
            try:
                await web.SockSite(runner, sock).start()
                async with pw.async_playwright() as driver:
                    browser = await driver.chromium.launch()
                    page = await browser.new_page(
                        viewport={"width": 1380, "height": 900}
                    )
                    errors, calls = [], []
                    page.on("pageerror", lambda e: errors.append(e.name))
                    page.on("request", lambda r: calls.append(r.url))
                    await page.goto(base + "#" + TOKEN)
                    await page.wait_for_function("() => data && data.matches.length")
                    assert await page.inner_text("#brandName") == "Sample-DIVA"
                    assert page.url == base
                    await page.click("#intakeOpen")
                    await page.click("#inNew")
                    files = [sample(25), sample(130)]
                    await page.set_input_files("#inFiles", files)
                    assert "generated-" not in await page.inner_text("#intake")
                    await page.select_option("#inRows .inRow:first-child select", "A")
                    await page.select_option("#inRows .inRow:last-child select", "B")
                    assert await page.is_disabled("#inSubmit")
                    await page.check("#inConfirm")
                    await page.click("#inSubmit")
                    await page.wait_for_selector("#inPatients .inPatient:nth-child(2)")
                    assert host.requests == [
                        {
                            "patient": 0,
                            "biopsy": 0,
                            "confirmed": True,
                            "slides": [
                                {
                                    "extension": "tif",
                                    "size": len(f["buffer"]),
                                    "stain": stain,
                                }
                                for f, stain in zip(files, ["A", "B"], strict=True)
                            ],
                        }
                    ]
                    assert host.uploads == [
                        (i, "application/octet-stream", None, f["buffer"])
                        for i, f in enumerate(files)
                    ]
                    await page.get_by_role(
                        "button", name="Open", exact=True
                    ).last.click()
                    await page.wait_for_url(base + "?workspace=" + NEW)
                    await page.wait_for_function(
                        "() => lib?.label === 'New' && data?.scores.length === 2"
                    )
                    assert await page.locator(".slide:visible").count() == 2
                    assert await page.locator(
                        "#scope option[value=other]"
                    ).is_disabled()
                    await page.click("#intakeOpen")
                    await page.get_by_role(
                        "button", name="Add slides", exact=True
                    ).first.click()
                    await page.set_input_files("#inFiles", files[0])
                    await page.select_option("#inRows select", "B")
                    await page.check("#inConfirm")
                    host.full = True
                    await page.click("#inSubmit")
                    await page.wait_for_selector("#inError:not(:empty)")
                    assert "storage" in await page.inner_text("#inError")
                    assert host.cancelled == ["/api/intake/transfer"]
                    assert host.current[1] == FIRST
                    host.full = False
                    await page.click("#inSubmit")
                    await page.wait_for_selector(
                        "#inPatients .inPatient:first-child .inDescription p:has-text('2 slides')"
                    )
                    assert (
                        host.requests[-1]["patient"] == host.requests[-1]["biopsy"] == 1
                    )
                    await page.get_by_role(
                        "button", name="Open", exact=True
                    ).first.click()
                    await page.wait_for_url(base + "?workspace=" + APPENDED)
                    await page.wait_for_function(
                        "() => lib?.label === 'Appended' && data?.scores.length === 2"
                    )
                    await page.click("#intakeOpen")
                    await page.click("#inHome")
                    await page.wait_for_url(base)
                    await page.wait_for_function(
                        "() => lib?.label === 'Built in' && data?.scores.length === 1"
                    )
                    for key in (NEW, APPENDED):
                        prefix = base + "api/workspaces/" + key + "/"
                        assert (
                            prefix + "library?view=1" in calls
                            and prefix + "search" in calls
                        )
                    for key in ("invalid-key", MISSING):
                        mark = len(calls)
                        await page.goto(base + "?workspace=" + key)
                        await page.wait_for_selector(
                            "#loadText:has-text('Library unavailable')"
                        )
                        assert await page.is_hidden("#intakeOpen")
                        assert not await page.locator(".slide").count()
                        assert not any(
                            url.startswith(base + "api/library") for url in calls[mark:]
                        )
                    assert not errors and all("generated-" not in url for url in calls)
                    await browser.close()
            finally:
                await runner.cleanup()

    asyncio.run(check())
