"""Dense token maps tested with invented coordinates and vectors only."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest
from aiohttp.test_utils import make_mocked_request

from diva_web import detail, server
from diva_web.detail import Detail
from diva_web.search import Index, Item


def library():
    items = [
        Item(
            SimpleNamespace(width=512, height=256, mpp=None, levels=[(512, 256)]),
            f"Example {i}",
        )
        for i in range(2)
    ]
    xy = [
        np.array([[4.5, 10], [13, 10], [26, 10], [40, 35]], np.float32),
        np.array([[40, 30], [50, 30], [60, 30], [80, 40], [92, 54]], np.float32),
    ]
    vectors = [
        np.array([[8, 2, 1], [1, 3, 5], [2, -2, 1], [4, 6, 9]], np.float16),
        np.array(
            [[12, 4, 3], [26, 5, 9], [10, 5, 2], [15, 2, 1], [20, 1, 0]], np.float32
        ),
    ]
    return items, xy, vectors


@pytest.mark.parametrize("target", [0, 1])
@pytest.mark.parametrize("centered", [False, True])
def test_exact_click_pool_and_cosine_against_independent_reference(
    monkeypatch, target, centered
):
    # Force multi-block reads for validation, pooling and scoring.
    monkeypatch.setattr(detail, "_BLOCK_ELEMENTS", 3)
    items, xy, vectors = library()
    for a in vectors:
        a.flags.writeable = False
    layer = Detail(items, xy, vectors, 10.0)
    # First two locations lie inside the circle around the click. The third
    # would enter for a snapped anchor at the second token.
    result = layer.search(0, 10.25, 10, centered, target)
    assert result["anchor"] == [10.25, 10]
    assert result["stride"] == 10.0 and result["xy"] == xy[target].tolist()
    pooled = vectors[0][:2].astype(float)
    a = vectors[target].astype(float)
    if centered:
        pooled -= vectors[0].mean(0, dtype=float)
        a -= a.mean(0)
    q = (pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).mean(0)
    expected = (a @ q) / (np.linalg.norm(q) * np.linalg.norm(a, axis=1))
    np.testing.assert_allclose(result["scores"], expected, atol=1e-6)
    np.testing.assert_allclose(
        [result["lo"], result["hi"]], np.percentile(expected, [5, 99]), atol=1e-6
    )


def test_radius_includes_boundary_falls_back_to_nearest_and_rejects_glass():
    items, xy, vectors = library()
    layer = Detail(items, xy, vectors, 10)
    # Both the 1.5-stride pooling boundary and the 2-stride cutoff are closed.
    result = layer.search(0, 11, 10, False, 0)
    pooled = vectors[0][:3].astype(float)
    q = (pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).mean(0)
    a = vectors[0].astype(float)
    np.testing.assert_allclose(
        result["scores"],
        (a @ q) / (np.linalg.norm(q) * np.linalg.norm(a, axis=1)),
        atol=1e-6,
    )
    assert layer.search(0, 60, 35, False, 0)["scores"][3] == pytest.approx(1)
    with pytest.raises(ValueError):
        layer.search(0, 60.001, 35, False, 0)


def test_flat_target_has_finite_scale_and_constant_reference_is_rejected():
    items, xy, vectors = library()
    vectors[1][:] = [1.1, 0.3, 0.7]
    layer = Detail(items, xy, vectors, 10)
    for centered in (True, False):
        result = layer.search(0, 10, 10, centered, 1)
        assert len(set(result["scores"])) == 1
        assert -1 <= result["lo"] < result["hi"] <= 1
        json.dumps(result, allow_nan=False)
        if centered:
            assert result["scores"] == [0] * len(vectors[1])
    with pytest.raises(ValueError):
        layer.search(1, 40, 30, True, 0)


def test_invalid_or_oversized_detail_inputs_are_rejected(monkeypatch):
    items, xy, vectors = library()
    for stride in (0, -1, True, float("inf"), float("nan"), "10"):
        with pytest.raises(ValueError):
            Detail(items, xy, vectors, stride)
    for bad in (xy[::-1], xy[:1], [xy[0] + [512, 0], xy[1]], [xy[0] * np.nan, xy[1]]):
        with pytest.raises(ValueError):
            Detail(items, bad, vectors, 10)
    for bad in (
        vectors[:1],
        [vectors[0][:, :2], vectors[1]],
        [vectors[0].astype(object), vectors[1]],
        [vectors[0] * np.nan, vectors[1]],
        [vectors[0], vectors[1] * 1e25],
    ):
        with pytest.raises(ValueError):
            Detail(items, xy, bad, 10)
    monkeypatch.setattr(detail, "_MAX_TOKENS", 4)
    with pytest.raises(ValueError):
        Detail(items, xy, vectors, 10)
    monkeypatch.setattr(detail, "_MAX_TOKENS", 5)
    monkeypatch.setattr(detail, "_MAX_BYTES", sum(a.nbytes for a in vectors) - 1)
    with pytest.raises(ValueError):
        Detail(items, xy, vectors, 10)


def test_optional_detail_endpoint_is_guarded_and_never_emits_token_features():
    items, xy, vectors = library()
    fields = [[[4, 5], [9, 8], [32, 25]]] * 2
    models = [
        Index(label, items, fields, [np.eye(3)] * 2, 32, 32)
        for label in ("Plain", "Dense")
    ]
    models[1].detail = Detail(items[:], xy, vectors, 10)
    with pytest.raises(ValueError):
        server.app_for(items, models, "Example", 8779, "test")
    models[1].detail = Detail(items, xy, vectors, 10)
    app = server.app_for(items, models, "Example", 8779, "test")
    app.freeze()
    query = {"model": 1, "slide": 0, "x": 10.25, "y": 10, "centered": True, "target": 1}

    async def request(body=None, auth=True):
        headers = {"Host": "127.0.0.1:8779", "Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer test"
        payload = Mock(readany=AsyncMock(side_effect=[json.dumps(body).encode(), b""]))
        method, path = (
            ("GET", "/api/library") if body is None else ("POST", "/api/detail")
        )
        req = make_mocked_request(
            method, path, headers=headers, payload=payload, app=app
        )
        return await app._handle(req)

    async def check():
        response = await request()
        info = json.loads(response.body)
        assert [m["detailStride"] for m in info["models"]] == [None, 10]
        assert info["models"][1]["xy"] == fields
        assert (await request(query, auth=False)).status == 401
        r = await request(query)
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        data = json.loads(r.body)
        assert set(data) == {"xy", "scores", "stride", "lo", "hi", "anchor"}
        assert data == models[1].detail.search(0, 10.25, 10, True, 1)
        for change in (
            {"model": 0},
            {"model": True},
            {"slide": -1},
            {"target": 2},
            {"target": False},
            {"centered": 1},
            {"x": "10"},
            {"x": -0.5},
            {"x": 90},
            {"x": 512},
            {"x": float("nan")},
            {"y": float("inf")},
            {"y": True},
            {"y": 256},
        ):
            r = await request({**query, **change})
            assert r.status == 400 and not r.body
        assert (await request({})).status == 400

    asyncio.run(check())
