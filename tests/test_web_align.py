"""Exercise the alignment dialog offline with two generated geometric slides."""

from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
STATIC = Path(__file__).resolve().parents[1] / "diva_web" / "static"
PANES = ".alView canvas"
# The second drawing is half the size, rotated clockwise and translated.
POINTS = [[96, 160, 304, 176], [352, 320, 224, 304], [160, 384, 192, 208]]
FIXTURE = r"""
let sid = 0, cx = 256, cy = 256, zoom = 1, warning = "", keys = 0;
const lib = {slides: ['Pattern A','Pattern B','Unrelated'].map(label =>
  ({w:512,h:512,levels:1,label}))};
function icon() { return document.createElementNS("http://www.w3.org/2000/svg", "svg"); }
function toast(message) { warning = message; }
document.onkeydown = () => keys++;
async function api(path, body, asImage) {
  if (!asImage || !/^tile\/[012]\/0\/0\/0$/.test(path)) throw Error("Unexpected route");
  const c = document.createElement("canvas");
  c.width = c.height = 512;
  const g = c.getContext("2d");
  g.fillStyle = "#fbf6f2";
  g.fillRect(0,0,512,512);
  if (path.split("/")[1] === "1") g.setTransform(0,0.5,-0.5,0,384,128);
  g.fillStyle = "#ee2324";
  g.fillRect(176,140,96,60);
  g.fillStyle = "#693a97";
  for (const [x,y] of [[96,160],[352,320],[160,384]]) {
    g.beginPath();
    g.arc(x, y, 16, 0, Math.PI * 2);
    g.fill();
  }
  return new Promise(resolve => c.toBlob(resolve));
}
"""
# Return the centroid of the red rectangle, relative to each pane's centre.
# This checks pixels after rendering, independently of the fitted coefficients.
CENTROIDS = """
() => [...document.querySelectorAll(".alView canvas")].map(c => {
  const d = c.getContext("2d").getImageData(0,0,c.width,c.height).data;
  let sx=0, sy=0, n=0;
  for(let i=0;i<d.length;i+=4) if (d[i]>210 && d[i+1]<65 && d[i+2]<65) {
    sx += i/4 % c.width;
    sy += Math.floor(i/4/c.width);
    n++;
  }
  return n ? [sx/n-c.width/2, sy/n-c.height/2] : null;
})
"""


@pytest.fixture
def page():
    with pw.sync_playwright() as driver:
        # These tests read both canvases back repeatedly. Keep them on the
        # CPU to avoid waiting on a headless GPU process for every readback.
        browser = driver.chromium.launch(args=["--disable-accelerated-2d-canvas"])
        p = browser.new_page(viewport={"width": 1240, "height": 840})
        p.set_default_timeout(4000)
        errors = []
        p.on("pageerror", lambda e: errors.append(e.name))
        p.on("request", lambda r: errors.append(r.resource_type))
        p.set_content("<!doctype html><html><body></body></html>")
        for filename in ("ui.css", "align.css"):
            p.add_style_tag(path=STATIC / filename)
        p.add_script_tag(content=FIXTURE)
        p.add_script_tag(path=STATIC / "align.js")
        yield p
        browser.close()
        assert not errors


def open_pair(p, supplied=False):
    if supplied:
        p.evaluate("points => lib.pairs = [{a:0, b:1, points}]", POINTS)
    # Keep the first render active on headless hosts. Do not schedule the
    # expensive full-canvas readback on the same animation frames as tile
    # decode and draw. Poll independently, including after viewport changes.
    p.bring_to_front()
    p.evaluate("openAlignment()")
    p.wait_for_function(
        f"() => {{ const c = ({CENTROIDS})(); return c.length === 2 && c.every(Boolean); }}",
        polling=50,
        timeout=15000,
    )


def position(p, i, x, y):
    box = p.locator(PANES).nth(i).bounding_box()
    z = min(box["width"], box["height"]) * 0.92 / 512
    return (
        box["x"] + box["width"] / 2 + (x - 256) * z,
        box["y"] + box["height"] / 2 + (y - 256) * z,
    )


def registered(p, tol=1.5):
    p.wait_for_function(
        f"""() => {{
        const [a,b] = ({CENTROIDS})();
        return a && b && Math.hypot(a[0]-b[0], a[1]-b[1]) < {tol};
        }}""",
        polling=50,
    )


def test_known_transform_rotates_scales_and_tracks_from_both_panes(page):
    open_pair(page, supplied=True)
    assert page.get_attribute("#alignment", "data-linked") == "true"
    stats = page.inner_text("#alStats")
    assert (
        "Supplied" in stats
        and "90.0°" in stats
        and "0.500×" in stats
        and "RMS 0.0" in stats
    )
    registered(page)
    before = page.evaluate(CENTROIDS)[0]
    page.click('[aria-label="Zoom in B"]')
    page.wait_for_function(
        f"() => ({CENTROIDS})()[0]?.[1] < {before[1] - 12}", polling=50
    )
    registered(page)
    for i in [0, 1]:
        x, y = position(page, i, 256, 256)
        before = page.evaluate(CENTROIDS)[0]
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 24, y + 29, steps=4)
        page.mouse.up()
        page.wait_for_function(
            f"() => ({CENTROIDS})()[0]?.[0] > {before[0] + 20}", polling=50
        )
        registered(page)
    page.click("#alLink")
    assert page.get_attribute("#alignment", "data-linked") == "false"
    page.click("#alReset")
    assert page.is_disabled("#alLink")
    page.click("#alRestore")
    registered(page)
    page.select_option('select[aria-label="Slide A"]', "1")
    assert "-90.0°" in page.inner_text("#alStats") and "2.000×" in page.inner_text(
        "#alStats"
    )
    registered(page)
    page.select_option('select[aria-label="Slide B"]', "2")
    assert page.is_disabled("#alLink")
    assert "Unrelated slides" in page.inner_text("#alWarning")


def test_unlinked_until_explicit_manual_pairs_with_undo_and_reset(page):
    open_pair(page)
    assert "Unregistered" in page.inner_text("#alStatus")
    assert page.is_disabled("#alLink")
    page.click("#alFit")
    page.click("#alAdd")
    page.mouse.click(*position(page, 1, 150, 150))
    assert "Start" in page.inner_text("#alGuide")
    page.mouse.click(*position(page, 0, 100, 150))
    page.keyboard.press("Escape")
    assert page.is_visible("#alignment") and page.is_disabled("#alUndo")
    for j, (x, y, u, v) in enumerate(POINTS):
        page.mouse.click(*position(page, 0, x, y))
        assert page.is_disabled("#alLink")
        page.mouse.click(*position(page, 1, u, v))
        assert page.locator("#alPairs button").count() == j + 1
        assert page.is_disabled("#alLink") == (j == 0)
    assert "Manual" in page.inner_text("#alStats")
    assert page.get_attribute("#alignment", "data-linked") == "false"
    page.click("#alLink")
    registered(page, tol=3)
    page.click("#alUndo")
    assert "Two-point fit" in page.inner_text("#alStats")
    page.click("#alUndo")
    assert page.is_disabled("#alLink")
    page.click("#alReset")
    assert page.locator("#alPairs button").count() == 0
    page.keyboard.press("f")
    page.keyboard.press("Escape")
    page.wait_for_selector("#alignment", state="detached")
    assert page.evaluate("keys") == 0


def test_reject_bad_supplied_pairs_and_keep_controls_visible_on_mobile(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("""() => lib.pairs = [
        {a:0, b:1, local:true, points:[]},
        {a:0, b:1, local:true, points:[[0,0,512,0]]},
        {a:0, b:1, local:"true", points:[[0,0,0,0],[40,40,40,40]]},
        {a:0, b:1, points:[[0,0,0,0],[0,0,30,40]]},
        {a:0, b:1, points:[[20,10,5,0],[30,20,5,0]]},
        {a:0, b:1, points:[[0,0,0,0],[512,200,40,50]]}
    ]""")
    open_pair(page)
    assert page.is_disabled("#alLink")
    a, b = [node.bounding_box() for node in page.locator(PANES).all()]
    assert a["height"] > 120 and b["y"] > a["y"] + a["height"]
    assert page.evaluate(
        "() => {const e=document.querySelector('#alignment');return e.scrollWidth<=e.clientWidth}"
    )
    page.click("#alClose")
    page.wait_for_selector("#alignment", state="detached")
    page.evaluate("() => { lib.slides.length=1; openAlignment(); }")
    assert "at least two slides" in page.evaluate("warning")


def test_missing_first_animation_frame_does_not_block_tile_requests(page):
    # Reproduce a visible dialog whose compositor defers the initial frame.
    # Load and decode the same pair of fixtures. Both rendered centroids must
    # still agree, including after a camera change, with no animation callback.
    page.evaluate("""() => {
        let handle = 0;
        window.requestAnimationFrame = () => ++handle;
        window.cancelAnimationFrame = () => {};
    }""")
    open_pair(page, supplied=True)
    registered(page)
    before = page.evaluate(CENTROIDS)[0]
    page.evaluate("document.querySelector('[aria-label=\"Zoom in B\"]').click()")
    page.wait_for_function(
        f"() => ({CENTROIDS})()[0]?.[1] < {before[1] - 12}", polling=50
    )
    registered(page)


def local_regions(page, multiple=False):
    # The first point names the two actual centres of the red test shape.
    # The remaining deliberately inconsistent local matches cannot be used
    # to infer rotation or extrapolate a global link between panes.
    points = [[224, 170, 299, 240]]
    if multiple:
        points.extend([[200, 150, 319, 256], [80, 90, 300, 30]])
    page.evaluate(
        """points => {
            lib.cases = ["Panel A", "Panel A", "Panel B"];
            lib.pairs = [{a:0, b:1, local:true, points}];
        }""",
        points,
    )
    open_pair(page)
    assert page.get_attribute("#alignment", "data-local") == "true"
    assert page.get_attribute("#alignment", "data-linked") == "false"
    assert page.is_disabled("#alLink")
    assert page.is_hidden("#alUndo")
    assert "provisional local match" in page.inner_text("#alStats")
    assert "Linking is unavailable" in page.inner_text("#alGuide")
    assert page.locator("#alPairs button").count() == len(points)


def jump_to_centres(page):
    page.get_by_role("button", name="Jump to paired region 1", exact=True).click()
    page.wait_for_function(
        f"() => ({CENTROIDS})().every(p => p && Math.hypot(...p) < 2)", polling=50
    )
    assert page.get_attribute("#alPairs button:first-child", "aria-pressed") == "true"


def test_one_provisional_match_centres_both_panes_with_independent_cameras(page):
    page.set_viewport_size({"width": 390, "height": 844})
    local_regions(page)
    zoom_before = page.locator(".alBar output").all_text_contents()
    jump_to_centres(page)
    zoom_after = page.locator(".alBar output").all_text_contents()
    for before, after in zip(zoom_before, zoom_after, strict=True):
        assert float(after.rstrip("%")) > float(before.rstrip("%"))
    page.click('[aria-label="Zoom in A"]')
    page.wait_for_function(
        "old => document.querySelector('.alBar output').textContent !== old",
        arg=zoom_after[0],
        polling=50,
    )
    assert page.locator(".alBar output").nth(1).inner_text() == zoom_after[1]
    box = page.locator(PANES).first.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 24, y + 20, steps=3)
    page.mouse.up()
    page.wait_for_function(
        f"""() => {{
            const [a,b] = ({CENTROIDS})();
            return a && b && a[0] > 20 && Math.hypot(...b) < 2;
        }}""",
        polling=50,
    )
    assert page.evaluate(
        "() => {const e=document.querySelector('#alignment');return e.scrollWidth<=e.clientWidth}"
    )
    page.select_option('select[aria-label="Slide A"]', "1")
    jump_to_centres(page)
    assert page.is_disabled("#alLink")


def test_provisional_regions_never_enter_a_manual_fit(page):
    local_regions(page, multiple=True)
    assert "RMS" not in page.inner_text("#alStats")
    page.get_by_role("button", name="Jump to paired region 2", exact=True).click()
    page.wait_for_function(
        f"""() => {{
            const [a,b] = ({CENTROIDS})();
            return a && b && a[0] > 15 && b[0] < -15;
        }}""",
        polling=50,
    )
    jump_to_centres(page)
    page.click("#alReset")
    assert page.is_visible("#alRestore") and page.is_disabled("#alLink")
    assert page.locator("#alPairs button").count() == 0
    page.click("#alRestore")
    assert page.is_disabled("#alLink")
    page.click("#alAdd")
    assert page.locator("#alPairs button").count() == 0
    for j, (x, y, u, v) in enumerate(POINTS[:2]):
        page.mouse.click(*position(page, 0, x, y))
        page.mouse.click(*position(page, 1, u, v))
        assert page.locator("#alPairs button").count() == j + 1
        assert page.is_disabled("#alLink") == (j == 0)
    assert "Manual" in page.inner_text("#alStats")
    page.click("#alLink")
    registered(page, tol=3)
    page.click("#alRestore")
    assert page.get_attribute("#alignment", "data-linked") == "false"
    assert page.is_disabled("#alLink")
    assert page.locator("#alPairs button").count() == 3
    page.select_option('select[aria-label="Slide B"]', "2")
    assert page.is_hidden("#alJumpLabel")
    assert page.locator("#alPairs button").count() == 0
    page.select_option('select[aria-label="Slide B"]', "1")
    assert page.is_disabled("#alLink")
    jump_to_centres(page)


def test_same_group_peer_and_names_without_any_registration(page):
    page.evaluate("lib.cases = ['Repeat', 'Another', 'Repeat']")
    open_pair(page)
    assert page.input_value('select[aria-label="Slide B"]') == "2"
    assert (
        page.inner_text('select[aria-label="Slide A"] option:checked')
        == "Repeat · Pattern A"
    )
    assert page.is_disabled("#alLink") and page.is_hidden("#alJumpLabel")
