"use strict";

// The server assigns all patient and biopsy numbers. Original filenames stay
// in the browser's File objects and are never included in a request or label.
window.setupIntake = function setupIntake({ api, token, workspace, dirty }) {
  const trigger = document.getElementById("intakeOpen");
  if (!trigger || document.getElementById("intake")) return;
  const dialog = document.createElement("dialog");
  dialog.id = "intake";
  dialog.setAttribute("aria-labelledby", "inTitle");
  dialog.innerHTML = `
    <div class="inHeader">
      <div><small>LOCAL LIBRARY</small><h2 id="inTitle">My patients</h2></div>
      <button id="inClose" aria-label="Close my patients" title="Close">×</button>
    </div>
    <div id="inBody">
      <div id="inList">
        <div class="inBar">
          <button id="inNew" class="inPrimary">+ New patient</button>
          <button id="inRefresh">Refresh</button>
          <button id="inHome">Built-in slides</button>
        </div>
        <p id="inUpdate" role="status"></p>
        <div id="inPatients"></div>
      </div>
      <div id="inForm" hidden>
        <fieldset id="inControls">
          <button id="inBack">‹ My patients</button>
          <h3 id="inTarget"></h3><p id="inContext"></p>
          <div id="inDrop">
            <input id="inFiles" type="file" multiple hidden>
            <button id="inChoose">Choose slides</button>
            <span>or drop files here</span>
            <div id="inLimits"></div>
          </div>
          <p>Use selection order to assign stains. Add one stain at a time if needed. Filenames stay off the server.</p>
          <p id="inSelection" role="status"></p>
          <div id="inRows"></div>
          <label id="inConsent">
            <input type="checkbox" id="inConfirm">
            <span>I confirm these slides and their metadata are approved and de-identified.
            They contain no held-out or benchmark data.</span>
          </label>
        </fieldset>
        <div id="inUpload" hidden>
          <b id="inStep" role="status"></b>
          <progress id="inProgress" max="100" value="0" aria-label="Upload progress"></progress>
        </div>
        <p id="inError" role="alert"></p>
        <div class="inBar inActions">
          <button id="inCancel" hidden>Cancel upload</button>
          <button id="inSubmit" class="inPrimary" disabled>Import slides</button>
        </div>
      </div>
    </div>
    <p class="inNotice">Original files, including embedded metadata, are stored privately on this server.
      Research use only. Do not use for clinical decisions.</p>`;
  document.body.append(dialog);
  const get = (id) => dialog.querySelector("#in" + id);
  const make = (tag, cls, label) => {
    const node = document.createElement(tag);
    node.className = cls;
    if (label !== undefined) node.textContent = label;
    return node;
  };
  const button = (label, action, cls = "") => {
    const b = make("button", cls, label);
    b.onclick = action;
    return b;
  };
  const alias = (kind, n) => kind + " " + String(n).padStart(2, "0");
  const count = (n) => n + (n === 1 ? " slide" : " slides");
  const bytes = (n) => {
    const k = Math.max(0, Math.min(4, Math.floor(Math.log2(n || 1) / 10)));
    return (
      Number((n / 1024 ** k).toFixed(k ? 1 : 0)) +
      " " +
      ["B", "KiB", "MiB", "GiB", "TiB"][k]
    );
  };
  const validKey = (s) => typeof s === "string" && /^[A-Za-z0-9_-]+$/.test(s);
  let library,
    target,
    request,
    timer,
    lastList,
    generation = 0,
    selection = [];
  const total = () => selection.reduce((sum, item) => sum + item.file.size, 0);
  const capacity = () => library.maxSlides - target.existing;

  function navigate(key) {
    if (request || key === workspace || (key && !validKey(key))) return;
    if (
      dirty() &&
      !window.confirm(
        "Switching slides will discard unsaved drawings. Switch anyway?",
      )
    )
      return;
    location.assign(key ? "/?workspace=" + encodeURIComponent(key) : "/");
  }

  function biopsyRow(patient, biopsy) {
    const row = make("div", "inBiopsy");
    const info = make("div", "inDescription");
    const name = alias("Biopsy", biopsy.number);
    const ready = biopsy.state === "ready" && validKey(biopsy.workspace);
    const active = ready && workspace === biopsy.workspace;
    const processing = biopsy.state === "processing";
    const percent = Math.max(
      0,
      Math.min(100, Math.round(Number(biopsy.progress) || 0)),
    );
    const state = ready
      ? active
        ? "Open now"
        : "Ready"
      : processing
        ? "Processing · " + percent + "%"
        : "Failed";
    const heading = make("div", "inBar");
    heading.append(make("b", "", name), make("span", "inState", state));
    row.dataset.state = ready ? "ready" : processing ? "processing" : "failed";
    info.append(heading);
    const stains = new Map();
    for (const stain of biopsy.stains)
      stains.set(stain, (stains.get(stain) || 0) + 1);
    const labels = [...stains].map(([label, n]) =>
      n > 1 ? label + " ×" + n : label,
    );
    info.append(make("p", "", [count(biopsy.slides), ...labels].join(" · ")));
    if (processing) {
      const meter = make("progress", "");
      meter.max = 100;
      meter.value = percent;
      meter.setAttribute("aria-label", name + " processing progress");
      info.append(meter);
    }
    if (biopsy.message) info.append(make("p", "inMessage", biopsy.message));
    row.append(info);
    if (ready) {
      const actions = make("div", "inBar");
      if (biopsy.slides < library.maxSlides)
        actions.append(button("Add slides", () => begin(patient, biopsy)));
      if (!active)
        actions.append(
          button("Open", () => navigate(biopsy.workspace), "inPrimary"),
        );
      row.append(actions);
    }
    return row;
  }

  function renderPatients() {
    const list = get("Patients");
    if (!library.patients.length) {
      const intro = make("div", "inEmpty");
      intro.append(
        make("h3", "", "Your first biopsy"),
        make(
          "p",
          "",
          "Create a patient and choose slides from one biopsy. You can add further biopsies later.",
        ),
      );
      list.replaceChildren(intro);
      return;
    }
    list.replaceChildren(
      ...library.patients.map((p) => {
        const card = make("section", "inPatient");
        const heading = make("div", "inBar inPatientHead");
        heading.append(
          make("h3", "", alias("Patient", p.number)),
          button("+ New biopsy", () => begin(p.number)),
        );
        card.append(heading, ...p.biopsies.map((b) => biopsyRow(p.number, b)));
        return card;
      }),
    );
  }

  function stopPolling() {
    clearTimeout(timer);
    generation++;
  }

  async function refresh() {
    stopPolling();
    const version = generation;
    get("Refresh").disabled = true;
    try {
      const data = await api("intake");
      if (generation !== version) return;
      library = data;
      const snapshot = JSON.stringify(data.patients);
      if (snapshot !== lastList) {
        renderPatients();
        lastList = snapshot;
      }
      get("New").disabled = false;
      const busy = data.patients.some((p) =>
        p.biopsies.some((b) => b.state === "processing"),
      );
      get("Update").textContent = busy
        ? "Processing continues after you close this panel."
        : "";
      if (busy) timer = setTimeout(refresh, 4000);
    } catch {
      if (generation !== version) return;
      get("Update").textContent =
        "Could not refresh the library. Check the connection and try again.";
    } finally {
      if (generation === version) get("Refresh").disabled = false;
    }
  }

  function clearSelection() {
    selection = [];
    get("Files").value = "";
    get("Rows").replaceChildren();
    get("Confirm").checked = false;
    get("Error").textContent = "";
  }

  function showLibrary() {
    clearSelection();
    get("List").hidden = false;
    get("Form").hidden = true;
    get("Home").hidden = !workspace;
    get("New").disabled = !library;
    get("Update").textContent = "Checking the library…";
    get("Body").scrollTop = 0;
    refresh();
  }

  function begin(patient = 0, biopsy = null) {
    stopPolling();
    clearSelection();
    target = {
      patient,
      biopsy: biopsy?.number || 0,
      existing: biopsy?.slides || 0,
      bytesLeft: biopsy?.remainingBytes ?? library.maxBytes,
    };
    get("Target").textContent = !patient
      ? "New patient · First biopsy"
      : alias("Patient", patient) +
        " · " +
        (biopsy ? alias("Biopsy", biopsy.number) : "New biopsy");
    get("Context").textContent = biopsy
      ? "Add to the existing " +
        count(target.existing) +
        ". A new version will be prepared."
      : "Choose only slides from this biopsy. The server assigns the numbers.";
    get("Files").accept = library.extensions.map((ext) => "." + ext).join(",");
    get("Limits").textContent =
      library.extensions.join(", ").toUpperCase() +
      " · Up to " +
      count(capacity()) +
      " · " +
      bytes(target.bytesLeft) +
      " available for this biopsy";
    get("List").hidden = true;
    get("Form").hidden = false;
    get("Body").scrollTop = 0;
    renderSelection();
    get("Choose").focus();
  }

  function updateSubmit() {
    get("Submit").disabled =
      Boolean(request) ||
      !selection.length ||
      !get("Confirm").checked ||
      selection.some((item) => !item.stain);
  }

  function renderSelection() {
    get("Confirm").checked = false;
    get("Selection").textContent = selection.length
      ? count(selection.length) + " · " + bytes(total())
      : "";
    get("Choose").disabled = selection.length >= capacity();
    get("Rows").replaceChildren(
      ...selection.map((item, i) => {
        const row = make("div", "inRow");
        const label = "Slide " + (i + 1);
        const info = make("div", "inDescription");
        info.append(
          make("b", "", label),
          make(
            "p",
            "",
            item.extension.toUpperCase() + " · " + bytes(item.file.size),
          ),
        );
        const stain = make("select", "");
        stain.setAttribute("aria-label", label + " stain");
        stain.add(new Option("Select stain…", ""));
        for (const name of library.stains) stain.add(new Option(name, name));
        stain.value = item.stain;
        stain.onchange = () => {
          item.stain = stain.value;
          updateSubmit();
        };
        const remove = button("×", () => {
          selection.splice(i, 1);
          get("Error").textContent = "";
          renderSelection();
        });
        remove.setAttribute("aria-label", "Remove slide " + (i + 1));
        row.append(info, stain, remove);
        return row;
      }),
    );
    updateSubmit();
  }

  function addFiles(files) {
    if (request || !files.length) return;
    const added = Array.from(files, (file) => ({
      file,
      extension: file.name.match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase(),
      stain: "",
    }));
    const error = get("Error");
    if (added.length + selection.length > capacity()) {
      error.textContent =
        "This biopsy has room for " +
        count(capacity() - selection.length) +
        " more.";
    } else if (
      added.some(
        (i) => !i.file.size || !library.extensions.includes(i.extension),
      )
    ) {
      error.textContent =
        "Choose non-empty slides in one of the listed formats.";
    } else if (
      added.reduce((sum, i) => sum + i.file.size, total()) > target.bytesLeft
    ) {
      error.textContent =
        "This biopsy has room for " +
        bytes(target.bytesLeft) +
        ". Choose fewer slides.";
    } else {
      error.textContent = "";
      selection.push(...added);
      renderSelection();
    }
  }

  function sendFile(job, item, i, sent, size) {
    return new Promise((resolve, reject) => {
      const xhr = (job.xhr = new XMLHttpRequest());
      xhr.open("PUT", "/api/intake/" + job.id + "/" + i);
      xhr.setRequestHeader("Authorization", "Bearer " + token);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (e) => {
        const pct = Math.min(100, Math.floor(((sent + e.loaded) * 100) / size));
        get("Step").textContent =
          "Uploading slide " +
          (i + 1) +
          " of " +
          selection.length +
          " · " +
          pct +
          "%";
        get("Progress").value = pct;
      };
      xhr.onload = () =>
        xhr.status >= 200 && xhr.status < 300
          ? resolve()
          : reject(new Error(String(xhr.status)));
      xhr.onabort =
        xhr.onerror =
        xhr.ontimeout =
          () => reject(new Error("Interrupted"));
      // A raw Blob carries no filename or multipart metadata.
      xhr.send(item.file.slice(0, item.file.size, "application/octet-stream"));
    });
  }

  async function discard(job) {
    if (!job.id) return true;
    try {
      const r = await fetch("/api/intake/" + job.id, {
        method: "DELETE",
        headers: { Authorization: "Bearer " + token },
        credentials: "omit",
        referrerPolicy: "no-referrer",
        keepalive: true,
      });
      return r.ok || r.status === 404;
    } catch {
      return false;
    }
  }

  function cancel() {
    if (!request || request.finishing || request.cancelled) return;
    request.cancelled = true;
    get("Cancel").disabled = true;
    get("Step").textContent = "Cancelling upload…";
    request.xhr?.abort();
  }

  async function submit() {
    if (get("Submit").disabled || request) return;
    const job = (request = { cancelled: false, finishing: false });
    const size = total();
    get("Controls").disabled = true;
    get("Close").disabled = true;
    get("Cancel").disabled = false;
    get("Cancel").hidden = get("Upload").hidden = false;
    get("Error").textContent = "";
    get("Progress").value = 0;
    get("Step").textContent = "Preparing upload…";
    updateSubmit();
    try {
      const response = await api("intake", {
        patient: target.patient,
        biopsy: target.biopsy,
        confirmed: true,
        slides: selection.map(({ file, extension, stain }) => ({
          extension,
          size: file.size,
          stain,
        })),
      });
      if (!validKey(response.upload)) throw new Error("Invalid upload token");
      job.id = response.upload;
      let sent = 0;
      for (const [i, item] of selection.entries()) {
        if (job.cancelled) throw new Error("Cancelled");
        await sendFile(job, item, i, sent, size);
        sent += item.file.size;
      }
      if (job.cancelled) throw new Error("Cancelled");
      job.finishing = true;
      get("Cancel").disabled = true;
      get("Progress").value = 100;
      get("Step").textContent = "Queueing slides for processing…";
      await api("intake/" + job.id + "/finish", {});
      showLibrary();
    } catch (error) {
      const removed = await discard(job);
      const reason = {
        409: "This biopsy already has an upload in progress. Refresh the library before trying again.",
        507: "The server has insufficient storage. Free some space before trying again.",
        413: "The upload is too large. Choose fewer slides.",
        401: "Your session has expired. Reopen the private link.",
      }[error.message];
      get("Error").textContent =
        (job.cancelled
          ? "Upload cancelled."
          : reason ||
            "Import could not be confirmed. Check the library before retrying.") +
        (removed
          ? ""
          : " The server could not confirm cleanup of the partial upload.");
    } finally {
      request = null;
      get("Controls").disabled = get("Close").disabled = false;
      get("Cancel").hidden = get("Upload").hidden = true;
      updateSubmit();
    }
  }

  get("New").onclick = () => begin();
  get("Home").onclick = () => navigate("");
  get("Refresh").onclick = refresh;
  get("Back").onclick = showLibrary;
  get("Choose").onclick = () => get("Files").click();
  get("Files").onchange = (e) => {
    addFiles(e.target.files);
    e.target.value = "";
  };
  get("Drop").ondragover = (e) => {
    e.preventDefault();
    get("Drop").classList.add("over");
  };
  get("Drop").ondragleave = () => get("Drop").classList.remove("over");
  get("Drop").ondrop = (e) => {
    e.preventDefault();
    get("Drop").classList.remove("over");
    addFiles(e.dataTransfer.files);
  };
  get("Confirm").onchange = updateSubmit;
  get("Submit").onclick = submit;
  get("Cancel").onclick = cancel;
  get("Close").onclick = () => dialog.close();
  dialog.oncancel = (e) => {
    if (request) e.preventDefault();
  };
  dialog.onclose = () => {
    stopPolling();
    clearSelection();
  };
  window.addEventListener("beforeunload", (e) => {
    if (request) {
      e.preventDefault();
      e.returnValue = true;
    }
  });
  window.addEventListener("pagehide", () => {
    if (request && !request.finishing) {
      cancel();
      discard(request);
    }
  });
  trigger.onclick = () => {
    if (dialog.open) return;
    dialog.showModal();
    showLibrary();
  };
};
