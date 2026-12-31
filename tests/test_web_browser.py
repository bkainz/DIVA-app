"""Optional Chromium end-to-end check using the procedural TIFF only."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time

import pytest

from diva_web.external import save_index
from diva_web.index import build, colour_demo
from diva_web.reader import Slide, make_demo
from diva_web.search import Item

pw = pytest.importorskip("playwright.sync_api")


@pytest.mark.skipif(os.name != "posix", reason="Uses a local link socket")
def test_local_browser(tmp_path):
    tmp_path.chmod(0o700)
    path = tmp_path / "example.tif"
    make_demo(path)
    items = [Item(Slide(path), "Example")]
    bindings = [hashlib.sha256(path.read_bytes()).hexdigest()]
    files = []
    try:
        for i in range(2):
            idx = build(items, colour_demo, f"Sample {i}")
            files.append(tmp_path / f"model{i}.npz")
            save_index(files[-1], idx, bindings=bindings)
    finally:
        items[0].slide.close()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    ipc = tmp_path / "link"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "diva_web",
            "--index",
            files[0],
            "--index",
            files[1],
            path,
            "--port",
            str(port),
            "--link-socket",
            ipc,
        ]
    )
    try:
        for _ in range(300):
            if ipc.exists() or process.poll() is not None:
                break
            time.sleep(0.1)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(str(ipc))
            link = sock.recv(512).decode().strip()
        with pw.sync_playwright() as driver:
            browser = driver.chromium.launch()
            page = browser.new_page(viewport={"width": 1420, "height": 900})
            errors, unexpected = [], []
            page.on("pageerror", lambda error: errors.append(error.name))
            page.on(
                "request",
                lambda r: (
                    unexpected.append(r.resource_type)
                    if not r.url.startswith((f"http://127.0.0.1:{port}/", "blob:", "data:"))
                    else None
                ),
            )
            page.goto(link)
            page.bring_to_front()
            page.wait_for_function("() => data && [...tiles.values()].some(t=>t.image)")
            assert "#" not in page.url
            assert page.locator("#results .card").count() > 0
            page.click('[data-tab="models"]')
            page.wait_for_selector(".modelRow:nth-child(2) img")
            page.click(".modelRow:nth-child(2) > button")
            page.wait_for_function("()=>mid===1 && data!==null")
            page.click('[data-map="sim"]')
            page.wait_for_selector("#legend:visible")
            page.locator(".pair").first.click()
            page.wait_for_function(
                "()=>[...document.querySelectorAll('#pair img')].filter(i=>i.naturalWidth>0).length===2"
            )
            page.click("#closeCompare")
            page.click('[data-map="pca"]')
            page.wait_for_selector("#pcaLabel:visible")
            page.click("#fit")
            page.click("#plus")
            page.click("#measure")
            page.mouse.move(620, 420)
            page.mouse.down()
            page.mouse.move(760, 510)
            page.mouse.up()
            page.click("#draw")
            page.mouse.move(600, 440)
            page.mouse.down()
            page.mouse.move(700, 510)
            page.mouse.up()
            with page.expect_download() as downloaded:
                page.click("#export")
            output = json.loads(downloaded.value.path().read_text())
            assert {f["geometry"]["type"] for f in output["features"]} == {"Polygon", "LineString"}
            page.click("#undo")
            page.click("#pan")
            page.set_viewport_size({"width": 390, "height": 844})
            page.click("#showInspector")
            page.wait_for_selector("#right.open")
            page.click("#closeInspector")
            assert not errors and not unexpected
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=12)
