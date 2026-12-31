"""Private, single-user slide intake. Never joins or mutates a benchmark library."""

import asyncio
import contextlib
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from aiohttp import web

from diva_web import intake_index as encoder

STAINS = (
    "PAS",
    "H&E",
    "Jones",
    "EVG",
    "C4d",
    "SV40",
    "Trichrome",
    "CD3",
    "CD8",
    "Other",
)
MAX_SLIDES = 24
MARGIN = 20 * 1024**3
MAX_STORE = 256 * 1024**3
KEY = re.compile("[0-9a-f]{32}")


class Intake:
    """All state transitions run on the event loop. Only the worker opens slides."""

    def __init__(self, base: Path):
        self.base = base
        base.mkdir(mode=0o700, exist_ok=True)
        encoder._private(base, directory=True)
        self.catalog = base / "library.json"
        self.entries = []
        if self.catalog.exists():
            encoder._private(self.catalog)
            self.entries = json.loads(self.catalog.read_bytes())
        self.pending = {}
        self.queue = asyncio.Queue()

    def _save(self):
        with tempfile.NamedTemporaryFile(dir=self.base, delete=False) as f:
            f.write(json.dumps(self.entries, ensure_ascii=False).encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, self.catalog)

    def install(self, app):
        app.router.add_get("/api/intake", self.listing)
        app.router.add_post("/api/intake", self.begin)
        app.router.add_put("/api/intake/{key}/{i}", self.receive)
        app.router.add_delete("/api/intake/{key}", self.cancel)
        app.router.add_post("/api/intake/{key}/finish", self.finish)
        app.cleanup_ctx.append(self.lifecycle)

    async def lifecycle(self, app):
        for entry in self.entries:
            if entry["state"] == "processing":
                self.queue.put_nowait(entry)
        task = asyncio.create_task(self._worker())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            for upload in self.pending.values():
                upload["tmp"].cleanup()

    def _expire(self):
        for key, draft in list(self.pending.items()):
            if not draft["busy"] and time.monotonic() - draft["touch"] > 3600:
                self.pending.pop(key)["tmp"].cleanup()

    async def listing(self, req):
        self._expire()
        groups = {}
        for e in self.entries:
            biopsies = groups.setdefault(e["patient"], {})
            b = e["biopsy"]
            if (
                e["state"] == "failed"
                and b in biopsies
                and biopsies[b]["state"] == "ready"
            ):
                biopsies[b]["message"] = "Could not add slides. " + e["message"]
                continue
            biopsies[b] = {
                "number": b,
                "state": e["state"],
                "progress": e["progress"],
                "message": e["message"],
                "slides": len(e["slides"]),
                "remainingBytes": encoder.MAX_BYTES
                - sum(s["size"] for s in e["slides"]),
                "stains": [s["stain"] for s in e["slides"]],
                "workspace": e["key"] if e["state"] == "ready" else "",
            }
        return web.json_response(
            {
                "patients": [
                    {"number": p, "biopsies": list(bs.values())}
                    for p, bs in groups.items()
                ],
                "stains": STAINS,
                "extensions": sorted(ext[1:] for ext in encoder.EXTENSIONS),
                "maxBytes": encoder.MAX_BYTES,
                "maxSlides": MAX_SLIDES,
            }
        )

    async def begin(self, req):
        self._expire()
        data = await req.json()
        if (
            set(data) != {"patient", "biopsy", "confirmed", "slides"}
            or data["confirmed"] is not True
        ):
            raise web.HTTPBadRequest()
        p, b, slides = data["patient"], data["biopsy"], data["slides"]
        if (
            type(p) is not int
            or type(b) is not int
            or not isinstance(slides, list)
            or not slides
        ):
            raise web.HTTPBadRequest()
        if len(self.pending) >= 4 or self.queue.qsize() >= 4:
            raise web.HTTPTooManyRequests()
        existing = [e for e in self.entries if e["patient"] == p]
        if p and not existing:
            raise web.HTTPNotFound()
        related = [e for e in existing if e["biopsy"] == b]
        parent = next((e for e in reversed(related) if e["state"] == "ready"), None)
        if b and not parent:
            raise web.HTTPNotFound()
        if b and (
            related[-1]["state"] == "processing"
            or any(
                u["patient"] == p and u["biopsy"] == b for u in self.pending.values()
            )
        ):
            raise web.HTTPConflict()
        prior = parent["slides"] if parent else []
        if len(slides) + len(prior) > MAX_SLIDES:
            return web.Response(status=413)
        for s in slides:
            if (
                not isinstance(s, dict)
                or set(s) != {"extension", "size", "stain"}
                or "." + s["extension"] not in encoder.EXTENSIONS
                or s["stain"] not in STAINS
                or type(s["size"]) is not int
                or s["size"] < 16
            ):
                raise web.HTTPBadRequest()
        size = sum(s["size"] for s in slides)
        if size + sum(s["size"] for s in prior) > encoder.MAX_BYTES:
            return web.Response(status=413)
        reserved = sum(u["size"] for u in self.pending.values())
        used = sum(
            s["size"] for e in self.entries for s in e["slides"] if s["key"] == e["key"]
        )
        if (
            used + reserved + size > MAX_STORE
            or shutil.disk_usage(self.base).free
            < MARGIN + reserved + size + len(slides) * encoder.MAX_INDEX
        ):
            return web.Response(status=507)
        key = secrets.token_hex(16)
        tmp = tempfile.TemporaryDirectory(dir=self.base, prefix=".receiving-")
        self.pending[key] = {
            "patient": p,
            "biopsy": b,
            "prior": prior,
            "size": size,
            "tmp": tmp,
            "slides": slides,
            "received": 0,
            "busy": False,
            "touch": time.monotonic(),
        }
        return web.json_response({"upload": key})

    async def receive(self, req):
        u = self.pending.get(req.match_info["key"])
        if u is None:
            raise web.HTTPNotFound()
        i = int(req.match_info["i"])
        if u["busy"] or i != u["received"] or i >= len(u["slides"]):
            raise web.HTTPConflict()
        spec = u["slides"][i]
        if (
            req.content_type != "application/octet-stream"
            or req.content_length != spec["size"]
            or "Content-Encoding" in req.headers
        ):
            raise web.HTTPBadRequest()
        path = Path(u["tmp"].name) / f"{i}.{spec['extension']}"
        u["busy"] = True
        try:
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as stream:
                count = 0
                async for block in req.content.iter_chunked(1024**2):
                    count += len(block)
                    if count > spec["size"] or u.get("cancelled"):
                        raise web.HTTPBadRequest()
                    await asyncio.to_thread(stream.write, block)
                if count != spec["size"]:
                    raise web.HTTPBadRequest()
                await asyncio.to_thread(stream.flush)
                await asyncio.to_thread(os.fsync, stream.fileno())
            u["received"] += 1
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            u.update(busy=False, touch=time.monotonic())
            if u.get("cancelled"):
                u["tmp"].cleanup()
        return web.Response(status=204)

    async def cancel(self, req):
        u = self.pending.pop(req.match_info["key"], None)
        if u is None:
            raise web.HTTPNotFound()
        u["cancelled"] = True
        if not u["busy"]:
            u["tmp"].cleanup()
        return web.Response(status=204)

    async def finish(self, req):
        key = req.match_info["key"]
        u = self.pending.get(key)
        if u is None:
            raise web.HTTPNotFound()
        if u["busy"] or u["received"] != len(u["slides"]):
            raise web.HTTPConflict()
        p = u["patient"] or 1 + max((e["patient"] for e in self.entries), default=0)
        b = u["biopsy"] or 1 + max(
            (e["biopsy"] for e in self.entries if e["patient"] == p), default=0
        )
        entry = {
            "patient": p,
            "biopsy": b,
            "key": key,
            "state": "processing",
            "message": "Waiting for local processing",
            "progress": 0,
            "slides": u["prior"]
            + [dict(s, key=key, i=i) for i, s in enumerate(u["slides"])],
        }
        final = self.base / key
        os.rename(u["tmp"].name, final)
        self.entries.append(entry)
        try:
            self._save()
        except Exception:
            self.entries.pop()
            os.rename(final, u["tmp"].name)
            raise
        del self.pending[key]
        u["tmp"].cleanup()
        self.queue.put_nowait(entry)
        return web.json_response({"queued": True}, status=202)

    def _paths(self, s):
        if (
            not KEY.fullmatch(s["key"])
            or type(s["i"]) is not int
            or "." + s["extension"] not in encoder.EXTENSIONS
            or s["stain"] not in STAINS
        ):
            raise ValueError("Invalid catalogue")
        folder = self.base / s["key"]
        return folder / f"{s['i']}.{s['extension']}", folder / f"{s['i']}.npz"

    def _load(self, entry):
        paths, indexes = zip(*(self._paths(s) for s in entry["slides"]), strict=True)
        alias = f"Patient {entry['patient']:02} · Biopsy {entry['biopsy']:02}"
        items, models = encoder.load(
            list(paths), list(indexes), [s["stain"] for s in entry["slides"]], alias
        )
        return {
            "items": items,
            "indexes": models,
            "case_labels": [alias] * len(items),
            "label": "Local · My patients",
            "notice": "Private upload. Local DistillPath similarity and field-based cell exploration. "
            "No benchmark annotations or diagnostic predictions. Check image scale and tissue coverage.",
        }

    async def open(self, key):
        for e in self.entries:
            if e["key"] == key and e["state"] == "ready":
                return await asyncio.to_thread(self._load, e)
        raise web.HTTPNotFound()

    async def _worker(self):
        loop = asyncio.get_running_loop()
        while True:
            e = await self.queue.get()
            try:
                new = [s for s in e["slides"] if s["key"] == e["key"]]
                count = len(new)
                for j, s in enumerate(new):
                    path, dest = self._paths(s)
                    e["message"] = (
                        f"Indexing slide {j + 1} of {len(new)} with DistillPath"
                    )

                    def progress(pct, j=j, entry=e, n=count):
                        loop.call_soon_threadsafe(
                            entry.update, {"progress": min(99, (100 * j + pct) // n)}
                        )

                    if not dest.exists():
                        await asyncio.to_thread(encoder.build, path, dest, progress)
                e["message"] = "Verifying biopsy"
                config = await asyncio.to_thread(self._load, e)
                for item in config["items"]:
                    await asyncio.to_thread(item.slide.close)
                del config
                e.update(state="ready", message="", progress=100)
            except encoder.IntakeError as exc:
                e.update(state="failed", message=str(exc))
            except Exception:  # noqa: BLE001 - decoder exceptions can expose file metadata
                e.update(
                    state="failed",
                    message="Check the slide format and available local storage.",
                )
            try:
                self._save()
            except OSError:
                # The durable record still says processing. The next restart
                # rechecks every saved index before it can become visible.
                e.update(
                    state="failed",
                    message="Could not save status. Check storage and restart to retry.",
                )
            finally:
                self.queue.task_done()
