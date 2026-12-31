# Use a local encoder in the browser viewer

Create one NPZ index for each feature model. The viewer can open these indexes without the encoder, its weights or a connection to a model service. Each index holds the full feature vectors, field positions, slide digests, dimensions and a display name. **Keep indexes private alongside the slides.** A digest checks that the same slide is supplied in the same position. It cannot certify who created an index or whether the features are correct. Use trusted local files.

## Try the format with an invented slide

Run this script from the repository root in the browser environment. It creates two new files and refuses to replace existing ones. This first example uses simple colour and texture statistics so that no model is needed.

```python
import hashlib
from pathlib import Path

from diva_web.external import load_index, save_index
from diva_web.index import build, colour_demo
from diva_web.reader import Slide, make_demo
from diva_web.search import Item


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


paths = [Path("example.tif")]
make_demo(paths[0])
bindings = [digest(p) for p in paths]
items = [Item(Slide(p), f"Slide {i}") for i, p in enumerate(paths, 1)]
try:
    index = build(items, colour_demo, "Colour and texture", size=512, stride=256)
    save_index("colour.npz", index, bindings=bindings)
    restored = load_index("colour.npz", items, bindings=bindings)
    assert restored.total == index.total
finally:
    for item in items:
        item.slide.close()
```

Open the saved index with its original slide.

```sh
python -m diva_web --index colour.npz example.tif
```

## Build with a foundation model

Replace the example paths with your own single-file slide paths, remove the `make_demo` call and keep the same slide order for every model. Use a short display name suitable for showing to users. No original filenames are required in the index.

`build` hands your encoder batches of RGB pixels in a NumPy `uint8` array of shape `(batch, 224, 224, 3)`. Return a two-dimensional array with one finite, nonzero feature vector per input field in the same order. Keep the same number of columns across all batches. Apply the preprocessing, pooling and normalization expected by the specific model. A classifier's logits and arrays of individual patch tokens generally need a different adapter.

For example, the following adapter assumes an **already local** ONNX encoder with one float32 input in NCHW order, RGB ImageNet normalization and a pooled vector as the first output. It requires `onnxruntime` in the indexing environment only. Check these assumptions against your model before running it.

```python
import numpy as np
import onnxruntime as ort

session = ort.InferenceSession("encoder.onnx", providers=["CPUExecutionProvider"])
input_name = session.get_inputs()[0].name
mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
std = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def encode(images):
    x = (images.astype(np.float32) / 255 - mean) / std
    output = session.run(None, {input_name: np.ascontiguousarray(x.transpose(0, 3, 1, 2))})[0]
    if output.ndim != 2 or len(output) != len(images):
        raise ValueError("Expected one pooled vector per field")
    return output


# Run inside the try block above, while the slides are open.
index = build(items, encode, "Local encoder", size=512, stride=256, batch=8)
save_index("encoder.npz", index, bindings=bindings)
```

Repeat `--index` to switch among models. Reuse an identical grid for point-by-point comparisons. Different field sizes or strides can select different tissue around the same location. Cosine scores from different encoders do not share a calibrated scale.

```sh
python -m diva_web --index encoder.npz --index second-model.npz first.tif second.tif
```

## Coordinates and limits

- `size` and `stride` are measured in pixels at the slide reader's highest resolution. Check the slide's microns per pixel before choosing the field size. For example, 512 pixels at 0.5 µm per pixel span 256 µm.
- `build` skips mostly white fields. Its default budget counts all 25,000 candidate positions across the slides before filtering. It stops on overflow or if any slide has no retained fields. For a larger scan, increase stride or set a suitable `budget` up to 250,000.
- If you already have features, construct `Index(name, items, xy, features, size, stride)` from `diva_web.search`. Supply one `(N, 2)` array of field **centres** in x, y order and one matching `(N, D)` matrix per slide. Each slide can have a different N. Save the result with `save_index` as above.
- The portable format stores float32 data. It allows up to 250,000 fields, 3 to 8,192 columns, a 2 GiB feature matrix and a 4,096-pixel field edge. Search and colour generation need additional memory. Loading checks the schema and rejects pickled arrays, missing or duplicate slide bindings, out-of-bounds centres, incompatible shapes and invalid features.
- Supply a full SHA-256 digest of each original file, computed independently when reopening. Moving a file preserves its binding. Editing its bytes, changing slide order or changing the coordinate scale invalidates the association. Do not copy the expected bindings out of the index to bypass this check.
