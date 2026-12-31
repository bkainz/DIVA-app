# DIVA Tissue Explorer in a browser

This fork adds a single-user browser application. It runs on a workstation with no graphical desktop. It reuses Pathology DIVA's slide decoder, annotation and measurement export, embedding utilities and heat palette. The browser has its own canvas renderer and controls. There is no Windows installer to run on the server.

## Start with the generated slide

Use a new environment with Python 3.14. The following commands assume a checkout of this fork on Linux.

```bash
python3.14 -m venv .venv-web
source .venv-web/bin/activate
python -m pip install -r requirements-web.txt
python -m diva_web --demo
```

The terminal prints a private link. Open the complete link in a modern browser. Keep the process running. Use Ctrl-C to stop. The generated TIFF lives in a temporary directory. The offline demo works without model downloads. It ranks the RGB means and standard deviations of a 7 × 7 grid of blocks. This is a software demonstration with an invented pattern.

## Run on a machine reached over SSH

Forward the port from a trusted laptop. Keep both ends bound to loopback. Replace the login and directory below with your own.

```bash
ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:8779:127.0.0.1:8779 user@host
cd /path/to/DIVA-app
source .venv-web/bin/activate
python -m diva_web --demo
```

Open the printed link on the laptop. For a different port, change both port numbers and pass the same number via `--port`. The app checks the Host and Origin headers. A port forward without the private link cannot unlock the study.

For an unattended Linux service, use a new directory owned by the service account with permissions 0700. This keeps the private link out of service logs. With the environment activated, use the first two commands on the server and run the third in a second interactive terminal on that machine.

```bash
mkdir -m 700 ~/.diva-session
python -m diva_web --demo --link-socket ~/.diva-session/link.sock
python -m diva_web --link ~/.diva-session/link.sock --hold
```

## Bring local slides and a model

Use processed, authorised slides without identifiers in the tissue pixels. The server accepts explicit file paths and presents numbered slide aliases. It sends neither associated label images nor original filenames. The browser still receives slide pixels, coordinates and model-derived results. Keep the connection, browser and downloads private.

The optional built-in encoder uses the [DistillPath-IS16-HOpt0 weights](https://huggingface.co/RamonK/DistillPath-IS16-HOpt0). Obtain trusted local weights separately, with the original config.json and model.safetensors together in a directory. Install the matching CPU or CUDA build of PyTorch and torchvision for your system, plus timm. The built-in online indexing command uses CPU inference. The web service never submits images to an inference API.

```bash
python -m pip install torch torchvision timm safetensors
python -m diva_web --weights /path/to/local-model slide-a.svs slide-b.svs
```

The viewer samples a square grid at the reader's highest resolution and drops mostly white fields. It resizes RGB fields to 224 × 224, applies the model's normalisation and averages the non-prefix patch tokens. This produces one 384-dimensional descriptor per field. The desktop app can instead store a dense token map. The web workflow intentionally ranks entire fields. Use comparable physical scales across slides. Set the field edge and grid spacing with `--size` and `--stride`. A 512 px field at 0.5 µm per pixel covers 256 µm. The default grid budget is 25,000 positions before glass filtering. On large scans, prepare an index offline.

### Compare models

Pass one or more trusted local indexes with the same slide files in the same order. The server verifies each file against the SHA-256 digest recorded by the index builder. Use the same positions, field size and preprocessing policy for fair comparisons. The [custom encoder guide](custom-embeddings.md) includes a reproducible example.

```bash
python -m diva_web --index first.npz --index second.npz slide-a.svs slide-b.svs
```

## Explore

1. Drag to pan. Scroll to zoom around the pointer. **F** fits the slide. Click the minimap to move.
2. Double-click tissue or use **Find similar**. The square marks the nearest indexed field. **Matches** shows the best non-overlapping hits, ordered by cosine similarity. Open a hit on its slide or use the split icon for side-by-side inspection. The query stays fixed when visiting a hit.
3. **Models** shows each encoder's top hits at that exact reference field. An unavailable row means that the reference position or field size differs. Compare ranks within the same candidate set. Raw cosine scores from different models have no common calibration.
4. **Centre features** subtracts each slide's own mean vector before unit normalisation. Turn it off to inspect raw cosine similarities. **Other slides** excludes the source slide. If the server has group information it also excludes matching groups. Standalone file loading has no patient grouping.
5. **Similarity** maps the current reference against the indexed fields using DIVA's palette, from the library median to the maximum. **Features** uses a shared three-component PCA of slide-centred features, stretched between the 1st and 99th percentiles. Colour marks the sampled positions at grid spacing. Non-grid positions can overlap, and uncoloured regions have no samples. These maps do not establish which tissue caused a diagnosis.
6. If the adapter supplies overlays, use the eyes to change visibility and select a layer name or **Findings** to jump to objects. Use **M** to measure and **B** for boxes. **GeoJSON** exports only your own drawings on the active slide, in slide pixel coordinates. Distances use the available scanner calibration. Without calibration they are shown in pixels. Drawings are in tab memory until reload or close. Export before leaving.

## Scope and security

The browser is an exploratory viewer. It does not expose desktop training, registration, the external assistant or a clinical reporting workflow. The reader needs pyramid levels for very large images. The default installation targets OpenSlide-readable formats and tiled TIFF. Reader coverage depends on installed codecs. Scanner-specific bounds and calibration need checking before using measurements or transferring coordinates to another tool.

Loopback and the random session link are designed for a single trusted user over SSH. The link fragment is removed from the address bar and retained in tab session storage. Restart the server to rotate access. Avoid shared browser profiles, public reverse proxies, access logs, tracing and recording. No external fonts, scripts or analytics load. Only explicitly named local inputs are indexed. Keep slide files, exported marks, weights and indexes out of version control.

## Verification

Run the following from the fork root. Browser checks use generated TIFFs, a temporary local server and Chromium. Pytest skips the browser check if Playwright is absent.

```bash
python -m pip install pytest playwright
python -m playwright install chromium
python -m pytest -q tests/test_web_*.py
```

The original desktop workbench is by Daniel Martin. See [NOTICE](../NOTICE), [LICENSE](../LICENSE) and [third-party notices](../THIRD_PARTY_NOTICES.md). Cite the upstream project and the model actually used. This fork adds the browser implementation and tests.
