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

The viewer samples a square grid at the reader's highest resolution and drops mostly white fields. It resizes RGB fields to 224 × 224, applies the model's normalisation and averages the non-prefix patch tokens. This produces one 384-dimensional descriptor per field. The Matches list ranks entire fields. A host may also provide a dense token map for local similarity and RGB colours. Use comparable physical scales across slides. Set the field edge and grid spacing with `--size` and `--stride`. A 512 px field at 0.5 µm per pixel covers 256 µm. The default grid budget is 25,000 positions before glass filtering. On large scans, prepare an index offline.

### Compare models

Pass one or more trusted local indexes with the same slide files in the same order. The server verifies each file against the SHA-256 digest recorded by the index builder. Use the same positions, field size and preprocessing policy for fair comparisons. The [custom encoder guide](custom-embeddings.md) includes a reproducible example.

```bash
python -m diva_web --index first.npz --index second.npz slide-a.svs slide-b.svs
```

## Explore a study

- Drag to pan, scroll to zoom, or press **F** to fit the slide. Review fields are optional bookmarks. A box can mark a reviewed region even if the whole slide has been processed.
- Click tissue in **Similarity**, double-click in **Tissue** or use **Find similar**. A circle indicates a local token query. A square shows the field used for patch matching. **Matches** ranks non-overlapping fields by cosine similarity. Select a result to inspect it on the target slide or use the split icon for patch comparison.
- A host can supply one biopsy per example patient, including repeated stains. **Same biopsy** searches the other slides in the reference biopsy. **Other patients** excludes its entire group. The raw group keys stay on the host. Standalone file loading has no patient linkage. Similar-looking fields need not be corresponding anatomical structures.
- **Models** compares encoders at the same field. An unavailable row means the field positions or sizes differ. Compare ranks within the same candidate set. Raw cosine scores from different models have no common calibration. **Centre features** subtracts each slide's mean vector before unit normalisation.
- **Similarity** uses the 5th and 99th percentiles on the displayed slide. **Features** shows three shared PCA components of slide-centred features as RGB. Select **Tokens** for local measurements when available, or **Fields** for the pooled descriptors. Smoothing blends nearby samples and leaves unsupported gaps empty. Turn it off to inspect the sampling grid. Neither map is a segmentation.
- **Compare** opens two slides. Place corresponding landmark pairs to fit a similarity transform with translation, rotation and uniform scale. Check the fit and residuals before linking pan and zoom. Provisional local matches supplied by a host are separate jump targets. They never enter a global fit automatically.
- **Cells** counts dark nucleus-like profiles in the current field. The colours describe appearance groups. Use the counts, percentages, filters and object list to inspect results. These are exploratory image features, without validated biological cell identities.
- **Predict** compares two user-defined slide groups. Supply at least two independent specimens per group. The classifier holds out the entire specimen, averages unit field embeddings and projects onto the difference of the remaining class centroids. The signed field contributions average to the slide margin. Its descriptive AUC uses one vote per labelled specimen. This is an exploratory contrast, without clinical calibration or independent validation.
- Use the eyes to toggle contours and **Findings** to jump to objects. **M** measures and **B** draws boxes. **GeoJSON** exports your marks for the current slide. Distances use scanner calibration when available. Export before closing, reloading or switching libraries.

## Optional host integrations

The standalone command keeps uploads disabled. A trusted Python host can pass `case_labels`, `pairs` and `brand` to `diva_web.server.serve`. Repeated display aliases select a biopsy. Set `Item.specimen` consistently for exclusion and specimen-level prediction. Pair entries have zero-based slide indices `a` and `b`, a list of `[x1, y1, x2, y2]` in viewer pixels and an optional `local` flag. For spatial maps, set `index.detail = Detail(items, xy, vectors, stride)` using `diva_web.detail.Detail`. Supply raw per-slide matrices in the same order, with coordinates at token centres. New indexes must preserve earlier model ordinals. Replace whole layer lists to refresh overlays.

A single-user Linux host with local DistillPath weights may enable **My patients** by passing `intake=Intake(private_dir)` from `diva_web.intake`. Use a new owner-only directory on an approved volume. Set `DIVA_INDEX_WEIGHTS` to the trusted local DistillPath-IS16-HOpt0 folder and optionally `DIVA_INDEX_PYTHON` to the absolute path of a separate Python environment with CPU torch, timm and safetensors. The worker checks both weight and config digests. The process needs OpenSlide, Linux file descriptors and private storage. Use one writer per directory.

Create a numbered patient, choose slides from one biopsy, assign each stain and confirm eligibility. Only use authorised, de-identified material, including metadata and pixels. The server stores original file contents under generated names. Removing the filename does not anonymise a scan. Uploads stay on that host until removed by its operator. Each additional biopsy is separate. Appending slides creates a new revision and preserves an already open tab's view. The isolated library supports local search, paired comparison, maps and profile counts. It does not import clinical labels, annotations or training data from the built-in collection.

The importer checks single-file OpenSlide-readable TIFF or BigTIFF containers with SVS, TIFF, TIF, NDPI, SCN, BIF or WSI extensions. Multi-file sets are unsupported. Limits include 24 slides and 64 GiB per biopsy and 256 GiB of uploaded originals per store. The worker screens a pyramid overview and native 512-pixel fields for tissue, with at most 32,768 candidates per slide and 131,072 fields per biopsy. Fine maps use 7 × 7 pooled spatial tokens per field if the entire panel fits. A field-only result is available for larger panels within the field limit.

## Scope and security

The browser is an exploratory viewer. Desktop training, the external assistant and clinical reporting remain out of scope. The reader needs pyramid levels for very large images. The default installation targets OpenSlide-readable formats and tiled TIFF. Reader coverage depends on installed codecs. Scanner-specific bounds and calibration need checking before using measurements or transferring coordinates to another tool.

Loopback and the random session link are designed for a single trusted user over SSH. The link fragment is removed from the address bar and retained in tab session storage. Restart the server to rotate access. Avoid shared browser profiles, public reverse proxies, access logs, tracing and recording. No external fonts, scripts or analytics load. Only operator-supplied files and explicitly submitted uploads are indexed. Keep slide files, exported marks, weights and indexes out of version control.

## Verification

Run the following from the fork root. Browser checks use generated TIFFs, a temporary local server and Chromium. Pytest skips the browser check if Playwright is absent.

```bash
python -m pip install pytest playwright
python -m playwright install chromium
python -m pytest -q tests/test_web_*.py
```

The original desktop workbench is by Daniel Martin. See [NOTICE](../NOTICE), [LICENSE](../LICENSE) and [third-party notices](../THIRD_PARTY_NOTICES.md). Cite the upstream project and the model actually used. This fork adds the browser implementation and tests.
