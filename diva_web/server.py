"""Loopback viewer for isolated libraries. Hosts can opt in to a local intake adapter."""

import asyncio
import functools
import hmac
import html
import io
import math
import os
import secrets
import socket
import stat
import sys
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from aiohttp import web
from shapely.geometry import box

from workbench.annotations import AnnotationDoc, Layer, Ruler
from workbench.embed_tools import heat_rgb

from .contrast import contrast
from .search import checked_int

STATIC = Path(__file__).parent / "static"
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
    "img-src 'self' blob: data:; connect-src 'self'; font-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
)
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": POLICY,
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
LABELS = {"Review": "#10a3ac", "Tissue": "#148b76", "Artifact": "#af7b1d"}


def geojson(item, drawings, labels=LABELS):
    """Emit the desktop viewer's GeoJSON, including calibrated ruler lengths."""
    s, scale = item.slide, item.coordinate_scale
    if not isinstance(drawings, list) or len(drawings) > 1000:
        raise ValueError
    doc = AnnotationDoc(
        size=(s.width * scale, s.height * scale),
        mpp=s.mpp / scale if s.mpp else None,
        slide_name=item.label,
    )
    for d in drawings:
        points = d["points"]
        if (
            not isinstance(points, list)
            or len(points) != 4
            or any(
                type(p) not in (int, float)
                or not math.isfinite(p)
                or not 0 <= p <= maxval
                for p, maxval in zip(points, (s.width, s.height) * 2)
            )
        ):
            raise ValueError
        x, y, u, v = [p * scale for p in points]
        if d["kind"] == "ruler":
            doc.rulers.append(Ruler(x, y, u, v))
        elif d["kind"] == "box" and x != u and y != v and d["label"] in labels:
            name = d["label"]
            if name not in [lay.name for lay in doc.layers]:
                doc.layers.append(Layer(name, labels[name]))
            doc.add(
                box(min(x, u), min(y, v), max(x, u), max(y, v)),
                kind="rectangle",
                layer=[lay.name for lay in doc.layers].index(name),
                undoable=False,
            )
        else:
            raise ValueError
    return doc.to_geojson()


def jpeg(im):
    stream = io.BytesIO()
    im.convert("RGB").save(stream, "JPEG", quality=94, subsampling=0)
    return stream.getvalue()


def app_for(
    items,
    indexes,
    label,
    port,
    token,
    notice="",
    labels=LABELS,
    *,
    pairs=(),
    case_labels=(),
    brand="DIVA",
    intake=None,
):
    """Only trusted host code can provide an intake adapter or update the library."""
    if not token:
        raise ValueError("Missing session secret")
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    static = {
        "/": ("index.html", "text/html"),
        "/ui.css": ("ui.css", "text/css"),
        "/app.js": ("app.js", "text/javascript"),
        "/heat.js": ("heat.js", "text/javascript"),
        "/cells.js": ("cells.js", "text/javascript"),
        "/cells.css": ("cells.css", "text/css"),
        "/align.js": ("align.js", "text/javascript"),
        "/align.css": ("align.css", "text/css"),
        "/intake.js": ("intake.js", "text/javascript"),
        "/intake.css": ("intake.css", "text/css"),
    }

    @web.middleware
    async def guard(req, handler):
        try:
            host = req.headers.getall("Host", [])
            if (
                len(host) != 1
                or host[0] not in hosts
                or req.headers.get("Origin", "http://" + host[0]) != "http://" + host[0]
                or req.headers.get("Sec-Fetch-Site", "none")
                not in ("same-origin", "none")
            ):
                raise web.HTTPForbidden()
            if req.path not in static and not hmac.compare_digest(
                req.headers.get("Authorization", "").encode(),
                ("Bearer " + token).encode(),
            ):
                raise web.HTTPUnauthorized()
            response = await handler(req)
        except web.HTTPException as exc:
            response = web.Response(status=exc.status)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            response = web.Response(status=400)
        except Exception:  # noqa: BLE001 - shield local decoder diagnostics
            # Paths and codec messages can contain sensitive slide names.
            response = web.Response(status=500)
        if (
            response.content_type == "application/json"
            and (response.content_length or 0) > 32768
        ):
            response.enable_compression()
        response.headers.update(HEADERS)
        return response

    app = web.Application(middlewares=[guard], client_max_size=192 * 1024)
    slots = asyncio.Semaphore(6)
    detail_slot = asyncio.Semaphore(1)

    async def run(fn, *args):
        async with slots:
            return await asyncio.to_thread(fn, *args)

    async def resource(req):
        name, mime = static[req.path]
        content = (STATIC / name).read_bytes()
        if name == "index.html":
            content = content.replace(b"DIVA", html.escape(brand).encode())
        return web.Response(body=content, content_type=mime, charset="utf-8")

    def bind(**config):
        return _library(run, detail_slot, labels, intake is not None, **config)

    primary, close = bind(
        items=items,
        indexes=indexes,
        label=label,
        notice=notice,
        pairs=pairs,
        case_labels=case_labels,
    )
    cache = {}
    busy = {}
    lock = asyncio.Lock()

    @asynccontextmanager
    async def workspace(key):
        # A tab is pinned to an immutable biopsy revision. Never fall back to a
        # different study on a stale key, even if the slide ordinals would fit.
        async with lock:
            if key not in cache:
                if len(cache) >= 2:
                    idle = next((k for k in cache if not busy[k]), None)
                    if idle is None:
                        raise web.HTTPServiceUnavailable()
                    await cache.pop(idle)[1]()
                    del busy[idle]
                cache[key] = bind(**await intake.open(key))
                busy[key] = 0
            busy[key] += 1
        try:
            yield cache[key][0]
        finally:
            busy[key] -= 1

    def dispatch(name):
        async def handler(req):
            async with workspace(req.match_info["workspace"]) as endpoints:
                return await endpoints[name](req)

        return handler

    async def shutdown(_):
        await close()
        for _, release in cache.values():
            await release()

    app.on_cleanup.append(shutdown)
    for path in static:
        app.router.add_get(path, resource)
    if intake is not None:
        intake.install(app)
    for method, path, name in (
        ("GET", "/library", "info"),
        ("GET", "/changes", "changes"),
        ("GET", "/models/{i}", "model_info"),
        ("GET", "/overlays/{i}", "overlays"),
        ("GET", "/tile/{i}/{level}/{col}/{row}", "tile"),
        ("GET", "/preview/{i}", "preview"),
        ("GET", "/finding/{i}/{layer}/{point}", "finding"),
        ("GET", "/patch/{model}/{i}/{point}", "patch"),
        ("POST", "/search", "search"),
        ("POST", "/detail", "detail"),
        ("POST", "/features", "features"),
        ("POST", "/contrast", "classify"),
        ("POST", "/cells", "cells"),
        ("POST", "/export", "export"),
    ):
        app.router.add_route(method, "/api" + path, primary[name])
        if intake is not None:
            app.router.add_route(
                method,
                "/api/workspaces/{workspace:[a-f0-9]{32}}" + path,
                dispatch(name),
            )
    return app


def _library(
    run,
    detail_slot,
    labels,
    enabled,
    *,
    items,
    indexes,
    label,
    notice="",
    pairs=(),
    case_labels=(),
):
    if not items or not indexes or any(idx.items is not items for idx in indexes):
        raise ValueError("Check slide and model order")
    if case_labels and (
        len(case_labels) != len(items)
        or any(not isinstance(s, str) for s in case_labels)
    ):
        raise ValueError("Expected one display alias per slide")

    def get_detail(idx):
        d = getattr(idx, "detail", None)
        if d is not None and d.items is not items:
            raise ValueError("Check token index slide order")
        return d

    for idx in indexes:
        get_detail(idx)
    # Keep the geometry behind open tabs stable as a host publishes broader
    # coverage. The host replaces a list atomically and never mutates old layers.
    versions = [[] for _ in items]

    def snapshot(i, layers):
        old = versions[i]
        if not old or old[-1] is not layers:
            if len(old) >= 16:
                raise ValueError("Too many overlay revisions")
            old.append(layers)
        return {"layers": layers, "revision": len(old) - 1}

    async def changes(req):
        return web.json_response(
            {
                "revisions": [
                    snapshot(i, a.layers)["revision"] for i, a in enumerate(items)
                ],
                "strides": [
                    d.stride if d is not None else None
                    for d in map(get_detail, indexes)
                ],
            }
        )

    async def overlays(req):
        i = checked_int(int(req.match_info["i"]), len(items))
        return await run(web.json_response, snapshot(i, items[i].layers))

    def describe(idx):
        if idx.items is not items:
            raise ValueError("Check published model slide order")
        layer = get_detail(idx)
        return dict(
            idx.describe(), detailStride=layer.stride if layer is not None else None
        )

    async def model_info(req):
        idx = indexes[checked_int(int(req.match_info["i"]), len(indexes))]
        return await run(lambda: web.json_response(describe(idx)))

    async def info(req):
        slides = [
            dict(
                label=a.label,
                w=a.slide.width,
                h=a.slide.height,
                mpp=a.slide.mpp,
                levels=len(a.slide.levels),
                fields=a.fields,
                **snapshot(i, a.layers),
            )
            for i, a in enumerate(items)
        ]
        if req.query.get("view") == "1":
            # Fetch full contour geometry only on the active slide. Initial
            # defaults still apply to layers first seen on a different slide.
            for slide in slides[1:]:
                slide["defaultOff"] = [
                    layer["id"]
                    for layer in slide["layers"]
                    if layer.get("defaultHidden")
                ]
                slide.update(layers=[], deferred=True)
        return await run(
            web.json_response,
            {
                "label": label,
                "liveLayers": True,
                "intake": enabled,
                "notice": notice,
                "slides": slides,
                "classes": list(labels),
                "pairs": pairs,
                "cases": case_labels,
                "models": [describe(idx) for idx in indexes],
                "palette": heat_rgb(np.linspace(0, 1, 128)).tolist(),
            },
        )

    @functools.lru_cache(maxsize=256)
    def render(i, level, col, row):
        return jpeg(items[i].slide.tile(level, col, row))

    async def tile(req):
        i, level, col, row = [
            int(req.match_info[k]) for k in ("i", "level", "col", "row")
        ]
        s = items[checked_int(i, len(items))].slide
        w, h = s.levels[checked_int(level, len(s.levels))]
        checked_int(col, (w + 511) // 512)
        checked_int(row, (h + 511) // 512)
        return web.Response(
            body=await run(render, i, level, col, row), content_type="image/jpeg"
        )

    @functools.lru_cache(maxsize=160)
    def crop(i, x, y, size, out):
        return jpeg(items[i].slide.region(x - size / 2, y - size / 2, size, out))

    async def preview(req):
        i = checked_int(int(req.match_info["i"]), len(items))
        item = items[i]
        if item.fields:
            x, y, w, h = item.fields[0]["box"]
            x, y, size = x + w / 2, y + h / 2, min(w, h)
        else:
            x, y = indexes[0].xy[i][len(indexes[0].xy[i]) // 2]
            size = indexes[0].size * 2
        return web.Response(
            body=await run(crop, i, float(x), float(y), size, 192),
            content_type="image/jpeg",
        )

    async def finding(req):
        i, layer, point = [int(req.match_info[k]) for k in ("i", "layer", "point")]
        item = items[checked_int(i, len(items))]
        layers = item.layers
        if "revision" in req.query:
            layers = versions[i][
                checked_int(int(req.query["revision"]), len(versions[i]))
            ]
        objects = layers[checked_int(layer, len(layers))]["objects"]
        obj = objects[checked_int(point, len(objects))]
        size = min(
            max(obj.get("extent", 0) * 2.6, indexes[0].size * 0.7),
            max(item.slide.width, item.slide.height),
        )
        return web.Response(
            body=await run(crop, i, obj["x"], obj["y"], size, 192),
            content_type="image/jpeg",
        )

    async def patch(req):
        m, i, p = [int(req.match_info[k]) for k in ("model", "i", "point")]
        index = indexes[checked_int(m, len(indexes))]
        xy = index.xy[checked_int(i, len(items))]
        x, y = xy[checked_int(p, len(xy))]
        return web.Response(
            body=await run(crop, i, float(x), float(y), index.size, 256),
            content_type="image/jpeg",
        )

    async def search(req):
        data = await req.json()
        idx = indexes[checked_int(data["model"], len(indexes))]
        i = checked_int(data["slide"], len(items))
        p = idx.nearest(i, data["x"], data["y"])
        return web.json_response(
            await run(idx.search, i, p, data["centered"], data["scope"])
        )

    def detail_response(layer, data):
        result = layer.search(
            data["slide"], data["x"], data["y"], data["centered"], data["target"]
        )
        return web.json_response(result)

    async def detail(req):
        data = await req.json()
        layer = get_detail(indexes[checked_int(data["model"], len(indexes))])
        if layer is None:
            raise ValueError("No token index")
        # Score and encode one dense map at a time, outside the event loop.
        async with detail_slot:
            return await run(detail_response, layer, data)

    async def features(req):
        data = await req.json()
        layer = get_detail(indexes[checked_int(data["model"], len(indexes))])
        if layer is None:
            raise ValueError("No token index")
        async with detail_slot:
            return await run(lambda: web.json_response(layer.colours(data["target"])))

    async def classify(req):
        data = await req.json()
        index = indexes[checked_int(data["model"], len(indexes))]
        async with detail_slot:
            return await run(lambda: web.json_response(contrast(index, data["labels"])))

    async def cells(req):
        from .cells import detect

        data = await req.json()
        item = items[checked_int(data["slide"], len(items))]
        async with detail_slot:
            return await run(lambda: web.json_response(detect(item, data["box"])))

    async def export(req):
        data = await req.json()
        item = items[checked_int(data["slide"], len(items))]
        return web.json_response(await run(geojson, item, data["drawings"], labels))

    async def close():
        render.cache_clear()
        crop.cache_clear()
        for item in items:
            await asyncio.to_thread(item.slide.close)

    return {
        "info": info,
        "changes": changes,
        "model_info": model_info,
        "overlays": overlays,
        "tile": tile,
        "preview": preview,
        "finding": finding,
        "patch": patch,
        "search": search,
        "detail": detail,
        "features": features,
        "classify": classify,
        "cells": cells,
        "export": export,
    }, close


def serve(
    items,
    indexes,
    label,
    port=8779,
    notice="",
    link_socket=None,
    launch=False,
    labels=LABELS,
    *,
    pairs=(),
    case_labels=(),
    brand="DIVA",
    intake=None,
):
    """With a private Unix socket, keep the access link out of service logs."""
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a non-privileged TCP port")
    token = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{port}/#{token}"
    app = app_for(
        items,
        indexes,
        label,
        port,
        token,
        notice,
        labels,
        pairs=pairs,
        case_labels=case_labels,
        brand=brand,
        intake=intake,
    )

    async def link(_):
        if link_socket:
            path = Path(link_socket)
            parent = path.parent.stat()
            if (
                os.name != "posix"
                or parent.st_uid != os.getuid()
                or parent.st_mode & 0o077
                or not stat.S_ISDIR(parent.st_mode)
                or path.is_symlink()
            ):
                raise ValueError("A private socket directory is required")
            if path.exists():
                if not stat.S_ISSOCK(path.stat().st_mode):
                    raise ValueError("Invalid link socket")
                with socket.socket(socket.AF_UNIX) as probe:
                    if probe.connect_ex(str(path)) == 0:
                        raise ValueError("An instance is running")
                path.unlink()

            async def handle(reader, writer):
                writer.write((url + "\n").encode())
                await writer.drain()
                writer.close()

            server = await asyncio.start_unix_server(handle, path=str(path))
            try:
                yield
            finally:
                server.close()
                await server.wait_closed()
        else:
            if not sys.stdout.isatty() and not launch:
                raise ValueError("Run in a terminal, or use --link-socket")
            if sys.stdout.isatty():
                print("Open this private link in your browser", url, flush=True)
            if launch:
                asyncio.get_running_loop().call_later(0.6, webbrowser.open, url)
            yield

    app.cleanup_ctx.append(link)
    web.run_app(
        app,
        host="127.0.0.1",
        port=port,
        print=None,
        access_log=None,
        shutdown_timeout=3,
    )


def show_link(path, hold=False):
    if not sys.stdout.isatty():
        raise ValueError("Use an interactive terminal for the access link")
    with socket.socket(socket.AF_UNIX) as client:
        client.connect(str(path))
        print(client.recv(512).decode().strip(), flush=True)
    if hold:
        print("Leave this terminal open while viewing. Press Ctrl-C to disconnect.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
