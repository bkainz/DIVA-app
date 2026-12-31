"""Offline checks for group contrasts, shared token colours and sparse heat maps."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from diva_web import detail
from diva_web.contrast import contrast
from diva_web.detail import Detail
from diva_web.search import Item


def assignment():
    # The first specimen has two labelled views with different field counts
    # and one unlabelled sibling. The last slide has no known group.
    names = ["a", "a", "a", "b", "c", "d", "e", "e", ""]
    items = [Item(None, "Drawing", specimen=n) for n in names]
    x, y, z = np.eye(3)
    raw = [
        [x, x, -y],
        [z],
        [y],
        [x, y],
        [-x],
        [y, z],
        [-z, -z],
        [-y],
        [z, -x],
    ]
    index = SimpleNamespace(items=items, raw=[np.array(rows) for rows in raw])
    return index, [-1, -1, 0, -1, -1, 1, 1, 1, 0]


def test_other_specimens_only_equal_votes_and_additive_field_margins():
    idx, labels = assignment()
    result = contrast(idx, labels)
    assert set(result) == {"slides", "auc", "groups", "limit"}
    assert result["groups"] == 5
    # Rebuild the training population from scratch every time. Each labelled
    # specimen has one vote, regardless of how many slides and fields it has.
    groups = [[0, 1], [3], [4], [5], [6, 7]]

    def delta(v, a, b):
        # Independent nearest-centroid form, including the intercept.
        return ((v - a) ** 2).sum(-1) / 2 - ((v - b) ** 2).sum(-1) / 2

    margins = []
    for i, row in enumerate(result["slides"]):
        train = [g for g in groups if idx.items[g[0]].specimen != idx.items[i].specimen]
        a, b = [
            np.mean(
                [
                    np.mean([idx.raw[j].mean(0) for j in g], axis=0)
                    for g in train
                    if labels[g[0]] == sign
                ],
                axis=0,
            )
            for sign in (-1, 1)
        ]
        expected = delta(idx.raw[i].mean(0), a, b)
        assert set(row) == {"scores", "margin"}
        np.testing.assert_allclose(row["scores"], delta(idx.raw[i], a, b), atol=1e-12)
        assert row["margin"] == pytest.approx(expected)
        assert np.mean(row["scores"]) == pytest.approx(expected)
        margins.append(expected)
    # AUC is computed once per labelled specimen. The extra slides do not
    # increase either the numerator or the denominator of the pair count.
    votes = [np.mean([margins[i] for i in g]) for g in groups]
    expected = np.mean(
        [0.5 if p == n else float(p > n) for p in votes[3:] for n in votes[:3]]
    )
    assert result["auc"] == pytest.approx(expected)
    before = result["slides"]
    idx.raw[1] = -idx.raw[1]
    after = contrast(idx, labels)["slides"]
    assert before[0] == after[0] and before[2] == after[2]
    assert before[5] != after[5]


def test_unknown_groups_are_independent_and_ties_count_half():
    idx = SimpleNamespace(
        items=[Item(None, "Drawing") for _ in range(5)], raw=[np.eye(3)] * 5
    )
    result = contrast(idx, [-1, -1, 1, 1, 0])
    assert result["groups"] == 4 and result["auc"] == 0.5
    assert np.isfinite(result["limit"]) and result["limit"] > 0
    assert all(r["margin"] == 0 for r in result["slides"])


@pytest.mark.parametrize(
    "change",
    [
        {0: 1},  # conflicting labels for one specimen
        {5: 0},  # two positive slides but just one independent positive specimen
        {0: True},
        {2: 1.0},
        {3: None},
        {4: -2},
        {5: "1"},
    ],
)
def test_invalid_assignments_rejected(change):
    idx, labels = assignment()
    for i, value in change.items():
        labels[i] = value
    with pytest.raises(ValueError):
        contrast(idx, labels)


def test_wrong_group_count_or_type_rejected():
    idx, labels = assignment()
    for bad in (None, labels[:-1], tuple(labels), [0] * len(labels)):
        with pytest.raises(ValueError):
            contrast(idx, bad)
    with pytest.raises(ValueError):
        contrast(SimpleNamespace(items=idx.items * 30), labels * 30)


def test_token_colours_share_balanced_axes_and_projection_across_slides(monkeypatch):
    # Both slides have orthogonal axes but in a different order. Equal support
    # yields pooled variances proportional to 80, 41 and 53. Extra unsampled
    # rows would make the second channel dominate an unbalanced projection.
    def cloud(sizes):
        return np.vstack([np.diag(sizes), -np.diag(sizes), np.zeros(3)])

    a, b = cloud([8, 4, 2]), cloud([4, 5, 7])
    dense = np.zeros((13, 3))
    dense[::2] = b
    dense[1, 1], dense[3, 1] = -200, 200
    matrices = [(a + 32).astype(np.float16), (dense - 48).astype(np.float32)]
    items = [Item(SimpleNamespace(width=256, height=128), "Drawing") for _ in matrices]
    xy = [np.array([[10 * j, 32] for j in range(len(m))]) for m in matrices]
    monkeypatch.setattr(detail, "_BLOCK_ELEMENTS", 6)
    layer = Detail(items, xy, matrices, 10)
    low, high = np.percentile(np.vstack([a, b])[:, [0, 2, 1]], [1, 99], axis=0)
    for i in (1, 0, 1):
        output = layer.colours(i)
        assert set(output) == {"xy", "rgb", "stride"}
        assert output["xy"] == xy[i].tolist() and output["stride"] == 10
        projected = (a, dense)[i][:, [0, 2, 1]]
        expected = np.clip(255 * (projected - low) / (high - low), 0, 255).astype(
            np.uint8
        )
        np.testing.assert_allclose(output["rgb"], expected, atol=1)
    assert layer.colours(0)["rgb"][-1] == layer.colours(1)["rgb"][-1]
    for target in (-1, 2, True):
        with pytest.raises(ValueError):
            layer.colours(target)


def test_colour_axes_require_three_dimensions_and_enough_samples():
    item = Item(SimpleNamespace(width=8, height=8), "Drawing")
    for n, dim in ((2, 3), (3, 2)):
        layer = Detail([item], [np.ones((n, 2))], [np.ones((n, dim))], 1)
        with pytest.raises(ValueError):
            layer.colours(0)


@pytest.fixture(scope="module")
def canvas():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page()
        page.set_content("<!doctype html><canvas width='128' height='96'></canvas>")
        page.add_script_tag(
            path=Path(__file__).resolve().parents[1] / "diva_web/static/heat.js"
        )
        page.add_script_tag(
            content="""
            const g = document.querySelector("canvas").getContext("2d", {willReadFrequently:true});
            const pixel = (x,y) => Array.from(g.getImageData(x,y,1,1).data);
            const palette = [[255,0,0],[0,255,0],[0,0,255]];
            const empty = () => g.clearRect(0,0,128,96);
            """
        )
        yield page
        browser.close()


def test_smoothing_interpolates_scores_before_palette_and_respects_empty_gaps(canvas):
    def samples(smooth, rgb=False):
        return canvas.evaluate(
            """([smooth, rgb]) => {
                empty();
                const settings = {xy:[[25.5,25.5],[35.5,25.5],[95.5,25.5]],
                    stride:10, scores:[0,1,0], lo:0, hi:1, palette};
                if(rgb) settings.rgb = [palette[0],palette[2],palette[0]];
                heatSurface(settings, smooth)(g,0,0,1,1);
                return [25,30,35,17,65,95].map(x => pixel(x,25));
            }""",
            [smooth, rgb],
        )

    red, mid, blue, feather, gap, island = samples(True)
    assert red == island == [255, 0, 0, 255] and blue == [0, 0, 255, 255]
    assert mid == [0, 255, 0, 255]  # 0.5 looked up in the nonlinear palette
    assert 0 < feather[3] < 255 and gap == [0, 0, 0, 0]
    hard = samples(False)
    assert hard[1] in (red, blue) and hard[3][3] == hard[4][3] == 0
    np.testing.assert_allclose(samples(True, True)[1], [128, 0, 128, 255], atol=1)


@pytest.mark.parametrize("zoom", [1, 1.25, 2])
def test_shared_raster_borders_have_no_seams_or_missing_neighbours(canvas, zoom):
    # Render the same four samples around a tile corner and in a tile's
    # interior. Panning both to the same viewport must reproduce the pixels.
    interior, corner = canvas.evaluate(
        """zoom => [160,320].map(mid => {
            empty();
            const xy = [-5,5].flatMap(x => [-5,5].map(y => [mid+x,mid+y]));
            const draw = heatSurface({xy, stride:10, rgb:[[230,10,20],[60,180,90],
                [130,90,255],[240,190,20]]}, true);
            draw(g,64-mid*zoom,48-mid*zoom,zoom,zoom);
            return Array.from(g.getImageData(56,40,16,16).data);
        })""",
        zoom,
    )
    actual = np.array(corner).reshape(16, 16, 4)
    assert actual[:, 7:9, 3].min() > 0 and actual[7:9, :, 3].min() > 0
    np.testing.assert_allclose(corner, interior, atol=2)


def test_display_mask_preserves_white_glass_and_restores_canvas_state(canvas):
    results = canvas.evaluate(
        """() => [0,0.5,1].map(alpha => {
            g.save();
            g.fillStyle = "white";
            g.fillRect(0,0,128,96);
            g.fillStyle = "black";
            g.fillRect(0,0,64,96);
            const draw = heatSurface({xy:[[30,45],[93,45]], stride:24, rgb:[palette[0],palette[0]]}, true);
            g.translate(7,4);
            g.globalAlpha = 0.75;
            paintHeat(g,draw,0,0,1,1,alpha,true);
            const result = [pixel(30,45),pixel(93,45),g.globalAlpha,g.getTransform().e];
            g.restore();
            return result;
        })"""
    )
    for alpha, (ink, white, opacity, shift) in zip((0, 0.5, 1), results, strict=True):
        assert white == [255] * 4
        np.testing.assert_allclose(ink, [round(255 * alpha), 0, 0, 255], atol=1)
        assert opacity == 0.75 and shift == 7
