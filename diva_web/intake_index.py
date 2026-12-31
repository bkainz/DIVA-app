"""Private, local search indexes for independent, uploaded single-file slides.

The reader and viewer run in the DIVA environment. A bounded binary pipe sends
only small RGB batches to a separate, offline, frozen CPU encoder. No upload
path, slide metadata, token or network credentials enter that process.
"""

from __future__ import annotations

import hashlib
import math
import os
import select
import stat
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import ExitStack, closing, contextmanager, redirect_stdout
from functools import lru_cache
from pathlib import Path

import numpy as np

EXTENSIONS = frozenset({".svs", ".tif", ".tiff", ".ndpi", ".bif", ".scn", ".wsi"})
SIZE, INPUT, GRID, DIM, BATCH = 512, 224, 14, 384, 12
FINE = GRID // 2
TRAINER = Path(os.environ.get("DIVA_INDEX_PYTHON", sys.executable))
MAX_BYTES = 64 * 1024**3
MAX_GRID = 262144
MAX_FIELDS = 32768
MAX_FINE = 196608
MAX_PANEL_FIELDS, MAX_PANEL_FINE = 131072, 480000
MAX_INDEX = 224 * 1024**2
VERSION = "local-distillpath-native512-v1"
ARRAYS = ("binding", "xy", "features", "detail_xy", "detail")


class IntakeError(ValueError):
    """Only fixed messages may be exposed to an upload client."""


def _private(path, *, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not kind(st.st_mode)
        or st.st_uid != os.getuid()
        or st.st_mode & 0o077
        or path.resolve() != path
        or (not directory and st.st_nlink != 1)
    ):
        raise IntakeError("Use private, owner-only files in a private local folder.")
    return st


def _source(path):
    _private(path.parent, directory=True)
    st = _private(path)
    if not 16 <= st.st_size <= MAX_BYTES or path.suffix.lower() not in EXTENSIONS:
        raise IntakeError(
            "Choose a supported, single-file whole-slide image up to 64 GiB."
        )
    # Never let the DICOM folder or multi-file OME readers discover adjacent files.
    with path.open("rb") as stream:
        magic = stream.read(4)
    if magic not in (
        b"II*\0",
        b"MM\0*",
        b"II+\0",
        b"MM\0+",
    ) or path.name.lower().endswith((".ome.tiff", ".ome.tif")):
        raise IntakeError("This slide needs a standalone TIFF or BigTIFF container.")
    return st


def _binding(st, slide):
    data = (
        VERSION,
        st.st_dev,
        st.st_ino,
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
        slide.width,
        slide.height,
        slide.mpp,
    )
    return np.frombuffer(hashlib.sha256(repr(data).encode()).digest(), np.uint8)


def _open(path):
    import openslide

    from diva_web.reader import Slide
    from workbench.slides import RealSlide

    class OpenSlideReader(RealSlide):
        def _open_with_backend(self):
            self.reader = "OpenSlide"
            return openslide.OpenSlide(str(self.path)), openslide

        def _direct_reader(self):
            return None

    class PinnedSlide(Slide):
        # Linux worker. Pin the validated file for the entire session, including
        # any later OpenSlide reopens. A suffix-free descriptor also prevents
        # format-specific sidecar discovery and auxiliary TIFF-reader handles.
        def __init__(self):
            self._pin = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")
            descriptor = Path("/proc/self/fd") / str(self._pin.fileno())
            try:
                if openslide.OpenSlide.detect_format(str(descriptor)) not in (
                    "aperio",
                    "generic-tiff",
                    "hamamatsu",
                    "leica",
                    "philips",
                    "trestle",
                    "ventana",
                ):
                    raise IntakeError(
                        "OpenSlide could not recognise this single-file slide. Try a tiled pyramidal TIFF."
                    )
                super().__init__(descriptor, reader=OpenSlideReader)
                if not isinstance(self._handle, openslide.OpenSlide):
                    self.close()
                    raise IntakeError(
                        "Only single-file OpenSlide images are supported."
                    )
            except BaseException:
                self._pin.close()
                raise

        def close(self):
            try:
                super().close()
            finally:
                self._pin.close()

    slide = PinnedSlide()
    try:
        w, h = slide.width, slide.height
        if (
            min(w, h) < 128
            or max(w, h) > 262144
            or math.ceil(w / SIZE) * math.ceil(h / SIZE) > MAX_GRID
            or len(slide._slide.level_dims) > 64
        ):
            raise IntakeError("The slide dimensions are outside the supported range.")
        if not any(max(a, b) <= 16384 for a, b in slide._slide.level_dims):
            raise IntakeError(
                "A lower-resolution pyramid level is required for this large slide."
            )
    except BaseException:
        slide.close()
        raise
    return slide


def _axis(n):
    count = math.ceil(n / SIZE)
    # Centre the grid on the image. Both partial ends use the same white padding.
    origin = (n - count * SIZE) // 2
    return origin, count


def _tissue(rgb):
    # Exclude dark scanner padding as well as blank and lightly tinted glass.
    low, high = rgb.min(axis=-1), rgb.max(axis=-1)
    return (
        (high > 30)
        & (rgb.sum(axis=-1, dtype=np.int16) < 720)
        & ((high - low > 6) | (low < 205))
    )


def _grid(slide, progress):
    """Read one bounded native overview once, never an unbounded full-size thumbnail."""
    w, h = slide.width, slide.height
    options = []
    for layer, (sw, sh) in enumerate(slide._slide.level_dims):
        if not (0 < sw <= w and 0 < sh <= h and sw * sh <= 128 * 1024**2):
            continue
        sx, sy = w / sw, h / sh
        if max(sx, sy) <= 64 and abs(sx / sy - 1) < 0.05:
            options.append((abs(math.log2(max(sx, sy) / 16)), layer, sw, sh))
    if not options:
        raise IntakeError(
            "This slide needs a tiled overview between full size and 64× downsampling."
        )
    _, layer, sw, sh = min(options)
    x0, nx = _axis(w)
    y0, ny = _axis(h)
    hits = np.zeros(nx * ny, np.int64)
    xx = ((((np.arange(sw) + 0.5) * w / sw) - x0) // SIZE).astype(np.int32)
    yy = ((((np.arange(sh) + 0.5) * h / sh) - y0) // SIZE).astype(np.int32)
    pixels = np.outer(
        np.bincount(yy, minlength=ny), np.bincount(xx, minlength=nx)
    ).ravel()
    with slide._reading():
        for y in range(0, sh, SIZE):
            for x in range(0, sw, SIZE):
                tile = np.asarray(slide._native(layer, x // SIZE, y // SIZE))
                if (
                    tile.shape != (min(sh - y, SIZE), min(sw - x, SIZE), 3)
                    or tile.dtype != np.uint8
                ):
                    raise IntakeError("A slide overview tile could not be decoded.")
                j, i = np.nonzero(_tissue(tile))
                if len(i):
                    ids = yy[y + j] * nx + xx[x + i]
                    unique, counts = np.unique(ids, return_counts=True)
                    hits[unique] += counts
            progress(2 + int(18 * min(sh, y + SIZE) / sh))
    # A permissive overview gate is followed by a second native-field check.
    selected = np.flatnonzero(hits > 0.015 * pixels)
    if len(selected) > MAX_FIELDS:
        raise IntakeError(
            "This slide has too much tissue for the local index. Use a smaller tissue region."
        )
    return np.column_stack(
        (
            x0 + (selected % nx) * SIZE + SIZE // 2,
            y0 + (selected // nx) * SIZE + SIZE // 2,
        )
    ).astype(np.int32)


def _worker():
    """Fixed-size binary protocol. Only the trusted local encoder runs here."""
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    with redirect_stdout(sys.stderr):
        import timm
        import torch

        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
        root = Path(os.environ["DIVA_INDEX_WEIGHTS"]).resolve(strict=True)
        for name, digest in {
            "config.json": "f8fda8c65da323509b90bbbf598f3753863a6538ceef93f0002a8707a645ee09",
            "model.safetensors": "dcbbd5901914d6f4a1ee126d60129b7ef0df143ebabe326b4cc1e197eb8b3e60",
        }.items():
            with (root / name).open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError("Invalid local weights")
        model = timm.create_model(
            "local-dir:" + str(root), pretrained=True, num_classes=0
        ).eval()
        if model.num_features != DIM or model.patch_embed.patch_size != (16, 16):
            raise ValueError("Invalid encoder grid")
        mean, std = [
            torch.tensor(model.pretrained_cfg[k]).view(1, 3, 1, 1)
            for k in ("mean", "std")
        ]

        @torch.inference_mode()
        def encode(rgb):
            x = torch.from_numpy(rgb).permute(0, 3, 1, 2).float() / 255
            raw = model.forward_features((x - mean) / std)
            return raw[:, model.num_prefix_tokens :].float().cpu().numpy()

        while header := source.read(4):
            (n,) = struct.unpack("<I", header)
            if not 1 <= n <= BATCH:
                raise ValueError("Invalid batch")
            rgb = (
                np.frombuffer(source.read(n * INPUT * INPUT * 3), np.uint8)
                .reshape(n, INPUT, INPUT, 3)
                .copy()
            )
            tokens = encode(rgb)
            if tokens.shape != (n, GRID**2, DIM) or not np.isfinite(tokens).all():
                raise ValueError("Invalid features")
            sink.write(tokens.astype("<f4", copy=False).tobytes())
            sink.flush()


def _exchange(proc, images):
    deadline = time.monotonic() + 180
    source, sink = proc.stdout.fileno(), proc.stdin.fileno()
    outgoing = memoryview(struct.pack("<I", len(images)) + images.tobytes())
    result = bytearray(len(images) * GRID**2 * DIM * 4)
    incoming = memoryview(result)
    while outgoing or incoming:
        left = deadline - time.monotonic()
        if left <= 0:
            raise IntakeError("The local encoder timed out. Please retry.")
        ready, writable, _ = select.select(
            [] if outgoing else [source], [sink] if outgoing else [], [], left
        )
        if writable:
            outgoing = outgoing[os.write(sink, outgoing) :]
        if ready:
            n = os.readv(source, [incoming])
            if not n:
                raise IntakeError(
                    "The local encoder stopped before finishing this slide."
                )
            incoming = incoming[n:]
    return np.frombuffer(result, "<f4").reshape(len(images), GRID, GRID, DIM)


@contextmanager
def _encoder():
    env = {
        "PATH": "/usr/bin:/bin",
        "DIVA_INDEX_WEIGHTS": os.environ.get("DIVA_INDEX_WEIGHTS", ""),
        "CUDA_VISIBLE_DEVICES": "",
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "OMP_NUM_THREADS": "4",
        "MKL_NUM_THREADS": "4",
        "OPENBLAS_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
    }
    with subprocess.Popen(
        [str(TRAINER), "-I", "-B", str(Path(__file__).resolve()), "--encode"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd="/",
        bufsize=0,
    ) as proc:
        try:
            os.set_blocking(proc.stdin.fileno(), False)
            os.set_blocking(proc.stdout.fileno(), False)
            yield lambda images: _exchange(proc, images)
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise IntakeError("The local encoder could not finish this slide.")
        finally:
            if proc.poll() is None:
                proc.kill()


def _cropper(slide):
    """Integer native crops. Each field reads at most four adjoining tiles."""
    from PIL import Image

    @lru_cache(maxsize=20)
    def tile(c, r):
        return slide.tile(0, c, r)

    def crop(x, y):
        x0, y0 = x - SIZE // 2, y - SIZE // 2
        image = Image.new("RGB", (SIZE, SIZE), "white")
        for r in range(
            max(y0, 0) // SIZE, math.ceil(min(y0 + SIZE, slide.height) / SIZE)
        ):
            for c in range(
                max(x0, 0) // SIZE, math.ceil(min(x0 + SIZE, slide.width) / SIZE)
            ):
                image.paste(tile(c, r), (c * SIZE - x0, r * SIZE - y0))
        return image

    return crop


def _features(slide, locations, progress):
    """Global vectors match DIVA. Detail pools local 2×2 token groups on tissue."""
    from PIL import Image

    if not len(locations):
        raise IntakeError("No searchable tissue was found on the slide.")
    positions, vectors, dxy, detail = [], [], [], []
    crop = _cropper(slide)
    fine_count = 0
    offsets = (np.arange(FINE) + 0.5) * (SIZE / FINE) - SIZE / 2
    grid = np.stack(np.meshgrid(offsets, offsets), axis=-1)
    with _encoder() as encode:
        for start in range(0, len(locations), BATCH):
            images, retained, masks = [], [], []
            for x, y in locations[start : start + BATCH]:
                tile = crop(int(x), int(y))
                image = np.asarray(
                    tile.resize((INPUT, INPUT), Image.Resampling.BICUBIC)
                )
                mask = _tissue(image)
                if mask.mean() < 0.035:
                    continue
                images.append(image)
                retained.append([x, y])
                masks.append(mask)
            if images:
                tokens = encode(np.stack(images))
                if not np.isfinite(tokens).all():
                    raise IntakeError("The local encoder returned invalid features.")
                positions.extend(retained)
                vectors.append(tokens.mean(axis=(1, 2)))
                if fine_count <= MAX_FINE:
                    xy = np.asarray(retained)[:, None, None, :] + grid
                    mask = (
                        np.stack(masks)
                        .reshape(-1, FINE, INPUT // FINE, FINE, INPUT // FINE)
                        .mean((2, 4))
                        > 0.25
                    )
                    mask &= ((xy >= 0) & (xy < [slide.width, slide.height])).all(
                        axis=-1
                    )
                    fine_count += int(mask.sum())
                    if fine_count > MAX_FINE:
                        # Keep a complete field index rather than a partial detail map.
                        dxy.clear()
                        detail.clear()
                    elif mask.any():
                        dxy.append(xy[mask].astype(np.float32))
                        pooled = tokens.reshape(-1, FINE, 2, FINE, 2, DIM).mean((2, 4))
                        detail.append(pooled[mask].astype(np.float16))
            progress(20 + int(75 * min(start + BATCH, len(locations)) / len(locations)))
    if not positions:
        raise IntakeError("No searchable tissue was found on the slide.")
    return {
        "xy": np.asarray(positions, np.int32),
        "features": np.concatenate(vectors),
        "detail_xy": np.concatenate(dxy) if dxy else np.empty((0, 2), np.float32),
        "detail": np.concatenate(detail) if detail else np.empty((0, DIM), np.float16),
    }


def _digest(a):
    return np.frombuffer(hashlib.sha256(a).digest(), np.uint8)


def _inspect(path):
    """Bound allocation before NumPy reads even one array from an index."""
    _private(path.parent, directory=True)
    if not 0 < _private(path).st_size <= MAX_INDEX:
        raise IntakeError("The saved index is empty or too large.")
    with zipfile.ZipFile(path) as archive:
        keys = (*ARRAYS, "digest")
        if sorted(archive.namelist()) != sorted(k + ".npy" for k in keys):
            raise IntakeError("The saved index has an unexpected layout.")
        specs = {}
        for key in keys:
            info = archive.getinfo(key + ".npy")
            if info.compress_type != zipfile.ZIP_STORED or info.file_size > MAX_INDEX:
                raise IntakeError("The saved index uses an unsupported format.")
            with archive.open(info) as handle:
                if np.lib.format.read_magic(handle) != (1, 0):
                    raise IntakeError("The saved index needs to be rebuilt.")
                shape, fortran, dtype = np.lib.format.read_array_header_1_0(
                    handle, max_header_size=512
                )
                if (
                    fortran
                    or dtype.hasobject
                    or dtype.itemsize * math.prod(shape) + handle.tell()
                    != info.file_size
                ):
                    raise IntakeError("The saved index has inconsistent array sizes.")
                specs[key] = shape, dtype
        n = specs["xy"][0][0]
        m = specs["detail_xy"][0][0]
        if not (1 <= n <= MAX_FIELDS and 0 <= m <= MAX_FINE) or specs != {
            "binding": ((32,), np.dtype("u1")),
            "xy": ((n, 2), np.dtype("i4")),
            "features": ((n, DIM), np.dtype("f4")),
            "detail_xy": ((m, 2), np.dtype("f4")),
            "detail": ((m, DIM), np.dtype("f2")),
            "digest": ((len(ARRAYS), 32), np.dtype("u1")),
        }:
            raise IntakeError("The saved index has invalid dimensions.")
    return n, m


def _read(path, slide, binding, include_detail):
    n, m = _inspect(path)
    data = {}
    with np.load(path, allow_pickle=False) as archive:
        expected = archive["digest"]
        for i, k in enumerate(ARRAYS):
            if k.startswith("detail") and not include_detail:
                continue
            arr = archive[k]
            if not np.array_equal(_digest(arr), expected[i]):
                raise IntakeError("The saved index failed its integrity check.")
            data[k] = arr
    if not np.array_equal(data["binding"], binding):
        raise IntakeError("The source slide changed or does not match this index.")
    for prefix in ("", "detail_") if include_detail and m else ("",):
        xy = data[prefix + "xy"]
        values = data["detail" if prefix else "features"]
        if (
            not np.isfinite(xy).all()
            or np.any(xy < 0)
            or np.any(xy >= [slide.width, slide.height])
            or not np.isfinite(values).all()
            or not (values != 0).any(axis=1).all()
        ):
            raise IntakeError(
                "The saved index contains invalid coordinates or features."
            )
    if len(np.unique(data["xy"], axis=0)) != n:
        raise IntakeError("The saved index contains duplicate fields.")
    return data


def _publish(dest, slide, arrays):
    arrays["digest"] = np.stack([_digest(arrays[k]) for k in ARRAYS])
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            np.savez(handle, **arrays)
            handle.flush()
            os.fsync(handle.fileno())
            check = _read(temp, slide, arrays["binding"], True)
            if any(not np.array_equal(check[k], arrays[k]) for k in ARRAYS):
                raise IntakeError("The saved index could not be verified.")
            os.link(temp, dest)
        finally:
            temp.unlink(missing_ok=True)


def build(path: Path, dest: Path, progress) -> None:
    """Atomically publish one independent index. Progress is an integer from 0 to 100."""
    try:
        last = -1

        def update(value):
            nonlocal last
            if value > last:
                progress(value)
                last = value

        update(0)
        _private(dest.parent, directory=True)
        if dest.suffix.lower() != ".npz":
            raise IntakeError("A local NPZ index destination is required.")
        if dest.exists() or dest.is_symlink():
            raise FileExistsError
        original = _source(path)
        with closing(_open(path)) as slide:
            binding = _binding(original, slide)
            update(2)
            xy = _grid(slide, update)
            data = _features(slide, xy, update)
            if not np.array_equal(binding, _binding(_source(path), slide)):
                raise IntakeError("The source slide changed during processing.")
            data["binding"] = binding
            update(97)
            _publish(dest, slide, data)
        update(100)
    except IntakeError:
        raise
    except FileExistsError:
        raise FileExistsError("An index already exists for this slide.") from None
    except Exception:  # noqa: BLE001 - decoder exceptions can expose paths or metadata
        raise IntakeError(
            "The slide could not be decoded or indexed. Check the slide and retry."
        ) from None


def load(paths: list[Path], indexes: list[Path], stains: list[str], alias: str):
    """Open one specimen. The caller owns the returned slide handles."""
    try:
        from diva_web.detail import Detail
        from diva_web.search import Index, Item

        if (
            not 1 <= len(paths) <= 24
            or len(paths) != len(indexes)
            or len(paths) != len(stains)
            or len(set(paths)) != len(paths)
            or len(set(indexes)) != len(paths)
            or not isinstance(alias, str)
            or not alias
            or len(alias) > 128
        ):
            raise IntakeError(
                "Choose one specimen with 1 to 24 different slides and matching indexes."
            )
        files = [_source(path) for path in paths]
        if sum(st.st_size for st in files) > MAX_BYTES:
            raise IntakeError("The combined upload exceeds 64 GiB.")
        counts = [_inspect(index) for index in indexes]
        if sum(n for n, _ in counts) > MAX_PANEL_FIELDS:
            raise IntakeError(
                "Too many tissue fields for one viewer. Open a smaller group of slides."
            )
        fine = all(m for _, m in counts) and sum(m for _, m in counts) <= MAX_PANEL_FINE
        items, xy, features, dxy, detail = [], [], [], [], []
        with ExitStack() as cleanup:
            for i, (path, index, stain, st) in enumerate(
                zip(paths, indexes, stains, files, strict=True), 1
            ):
                if (
                    not isinstance(stain, str)
                    or not 1 <= len(stain) <= 40
                    or not all(c.isalnum() or c in "&+ ._/-()" for c in stain)
                ):
                    raise IntakeError("Choose a valid stain label.")
                slide = cleanup.enter_context(closing(_open(path)))
                data = _read(index, slide, _binding(st, slide), fine)
                items.append(
                    Item(
                        slide=slide,
                        label=f"{stain} · {i:02d}",
                        fields=[],
                        specimen=alias,
                    )
                )
                xy.append(data["xy"])
                features.append(data["features"])
                if fine:
                    dxy.append(data["detail_xy"])
                    detail.append(data["detail"])
            model = Index("DistillPath", items, xy, features, SIZE, SIZE)
            model.detail = Detail(items, dxy, detail, SIZE / FINE) if fine else None
            cleanup.pop_all()
        return items, [model]
    except IntakeError:
        raise
    except Exception:  # noqa: BLE001 - decoder exceptions can expose paths or metadata
        raise IntakeError(
            "The saved slide and index could not be opened safely."
        ) from None


if __name__ == "__main__" and sys.argv[1:] == ["--encode"]:
    _worker()
