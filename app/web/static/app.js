const list = document.querySelector("#camera-list");
const cameraCount = document.querySelector("#camera-count");
const cameraDialog = document.querySelector("#camera-dialog");
const cameraForm = document.querySelector("#camera-form");
const cameraError = document.querySelector("#camera-error");
const eventLog = document.querySelector("#event-log");
const streamStatus = document.querySelector("#stream-status");
const yamlDialog = document.querySelector("#yaml-dialog");
const yamlPreview = document.querySelector("#yaml-preview");
const deleteDialog = document.querySelector("#delete-dialog");
const deleteCameraName = document.querySelector("#delete-camera-name");
const formYamlPreview = document.querySelector("#form-yaml-preview");
const toastRegion = document.querySelector("#toast-region");

let paused = false;
let pendingDeleteUsername = "";

function escapeHtml(value) {
  const element = document.createElement("span");
  element.textContent = value ?? "";
  return element.innerHTML;
}

function relativeTime(timestamp) {
  if (!timestamp) return "never";
  const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(timestamp)) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

function localTimestamp(timestamp) {
  if (!timestamp) return "-";
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return timestamp;
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Phnom_Penh",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).format(date) + " GMT+7";
}

function showToast(message, kind = "ok") {
  const toast = document.createElement("div");
  toast.className = `toast is-${kind}`;
  toast.textContent = message;
  toastRegion.append(toast);
  setTimeout(() => toast.remove(), 3200);
}

function setStreamState(state, label) {
  streamStatus.className = `stream-pill is-${state}`;
  streamStatus.querySelector(".stream-label").textContent = label;
}

async function getJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

function buildFrigateYaml(username) {
  return [
    "onvif:",
    `  host: ${window.location.hostname}`,
    `  port: ${window.location.port || 8000}`,
    "  # Must match Virtual Username in ONVIF IR Bridge",
    `  user: ${username}`,
    "  password: doesnotmatter",
    "  ignore_time_mismatch: true",
  ].join("\n");
}

function actionButtonClass(token, label) {
  if (token === "98" || /on/i.test(label)) return "btn btn-ir btn-ir-on";
  if (token === "99" || /off/i.test(label)) return "btn btn-ir btn-ir-off";
  return "btn btn-ir";
}

async function loadCameras() {
  const [cameras, actions, status] = await Promise.all([
    getJson("/api/cameras"),
    getJson("/api/actions"),
    getJson("/api/status"),
  ]);
  list.replaceChildren();
  const entries = Object.entries(cameras);
  cameraCount.textContent = `${entries.length} camera${entries.length === 1 ? "" : "s"}`;

  if (entries.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.innerHTML = `
      <p>No cameras configured yet. Add a Hikvision camera to start routing ONVIF presets.</p>
      <button type="button" class="btn btn-primary" data-empty-add>Add your first camera</button>
    `;
    list.append(empty);
  }

  for (const [username, camera] of entries) {
    const allowed = camera.actions == null ? Object.keys(actions) : camera.actions;
    const reachInfo = status.reachability?.[username];
    const reachability = reachInfo?.state || "unknown";
    const irState = status.ir_states?.[username] || "unknown";
    const reachDetail = reachInfo?.message
      ? `${reachability.replace("_", " ")} — ${reachInfo.message} (checked ${relativeTime(reachInfo.checked_at)}). Click to re-check.`
      : "Not checked yet. Click to check reachability.";
    const seen = status.last_seen?.[username];
    const actionButtons = allowed.map((token) => {
      const action = actions[token];
      if (!action) return "";
      const isActive = (token === "98" && irState === "on") || (token === "99" && irState === "off");
      const cls = `${actionButtonClass(token, action.label)}${isActive ? " is-active" : ""}`;
      return `<button type="button" class="${cls}" data-trigger="${escapeHtml(token)}" data-username="${escapeHtml(username)}"><span class="ir-dot" aria-hidden="true"></span>${escapeHtml(action.label)}</button>`;
    }).join("");

    const card = document.createElement("article");
    card.className = "camera-card";
    card.innerHTML = `
      <div class="camera-card-header">
        <h2 title="${escapeHtml(username)}">${escapeHtml(username)}</h2>
        <button type="button" class="badge badge-${escapeHtml(reachability)}" data-check="${escapeHtml(username)}" title="${escapeHtml(reachDetail)}">${escapeHtml(reachability.replace("_", " "))}</button>
      </div>
      <div class="camera-meta">
        <div class="meta-row">
          <span class="meta-label">Target</span>
          <span class="meta-value">${escapeHtml(camera.ip)}:${escapeHtml(camera.port)} · ch ${escapeHtml(camera.channel)}</span>
        </div>
        <div class="meta-row">
          <span class="meta-label">Last Frigate</span>
          <span class="meta-value" title="${seen ? escapeHtml(localTimestamp(seen.timestamp)) : ""}">${seen ? `${escapeHtml(seen.action)} · ${relativeTime(seen.timestamp)}` : "never"}</span>
        </div>
      </div>
      <div class="action-buttons">${actionButtons}</div>
      <div class="card-actions">
        <button type="button" class="btn btn-ghost" data-edit="${escapeHtml(username)}">Edit</button>
        <button type="button" class="btn btn-ghost" data-yaml="${escapeHtml(username)}">Frigate YAML</button>
        <button type="button" class="btn btn-ghost btn-delete-card" data-delete="${escapeHtml(username)}">Delete</button>
      </div>
      <div class="inline-result" data-result="${escapeHtml(username)}"></div>
    `;
    list.append(card);
  }

  const filter = document.querySelector("#log-camera");
  const selected = filter.value;
  filter.replaceChildren(new Option("All", ""));
  for (const username of Object.keys(cameras)) filter.append(new Option(username, username));
  filter.value = selected;
}

function updateFormYamlPreview() {
  const user = cameraForm.elements.username.value.trim() || "<virtual-username>";
  formYamlPreview.textContent = buildFrigateYaml(user);
}

function openCamera(camera = null, username = "") {
  cameraForm.reset();
  cameraError.textContent = "";
  cameraForm.elements.original_username.value = username;
  cameraForm.elements.username.value = username;
  if (camera) {
    for (const field of ["ip", "port", "real_user", "channel"]) {
      cameraForm.elements[field].value = camera[field] ?? "";
    }
  }
  document.querySelector("#camera-dialog-title").textContent = camera ? "Edit camera" : "Add camera";
  updateFormYamlPreview();
  cameraDialog.showModal();
}

async function triggerAction(username, token, button) {
  button.disabled = true;
  const holder = document.querySelector(`[data-result="${CSS.escape(username)}"]`);
  try {
    const response = await fetch(`/api/cameras/${encodeURIComponent(username)}/actions/${encodeURIComponent(token)}/test`, { method: "POST" });
    const data = await response.json();
    holder.innerHTML = `<span class="${response.ok ? "result-ok" : "result-error"}">${response.ok ? "Success" : "Error"}: ${escapeHtml(data.message || data.detail || response.status)}</span>`;
    await loadHistory();
    await loadCameras();
  } catch (err) {
    holder.innerHTML = `<span class="result-error">Error: ${escapeHtml(err.message)}</span>`;
  } finally {
    button.disabled = false;
  }
}

document.querySelector("#add-camera").addEventListener("click", () => openCamera());
document.querySelector("#cancel-camera").addEventListener("click", () => cameraDialog.close());
document.querySelector("#cancel-camera-x").addEventListener("click", () => cameraDialog.close());
cameraForm.addEventListener("input", updateFormYamlPreview);
document.querySelector("#copy-form-yaml").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(formYamlPreview.textContent);
    showToast("Frigate YAML copied to clipboard");
  } catch {
    showToast("Clipboard blocked — copy manually from the preview", "error");
  }
});

const howDialog = document.querySelector("#how-dialog");
document.querySelector("#how-it-works").addEventListener("click", () => howDialog.showModal());
document.querySelector("#close-how").addEventListener("click", () => howDialog.close());

document.querySelector("#close-yaml").addEventListener("click", () => yamlDialog.close());
document.querySelector("#cancel-yaml").addEventListener("click", () => yamlDialog.close());
document.querySelector("#cancel-delete").addEventListener("click", () => deleteDialog.close());

for (const dialog of [cameraDialog, yamlDialog, deleteDialog, howDialog]) {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
}

document.querySelector("#copy-yaml-btn").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(yamlPreview.textContent);
    showToast("Frigate YAML copied to clipboard");
    yamlDialog.close();
  } catch {
    showToast("Clipboard blocked — copy manually from the code box", "error");
  }
});

document.querySelector("#confirm-delete").addEventListener("click", async () => {
  if (!pendingDeleteUsername) return;
  const response = await fetch(`/api/cameras/${encodeURIComponent(pendingDeleteUsername)}`, { method: "DELETE" });
  deleteDialog.close();
  if (response.ok) {
    showToast(`Deleted ${pendingDeleteUsername}`);
    await loadCameras();
  } else {
    showToast(`Failed to delete ${pendingDeleteUsername}`, "error");
  }
  pendingDeleteUsername = "";
});

document.querySelector("#check-all").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await fetch("/api/status/check", { method: "POST" });
    await loadCameras();
    showToast("Camera reachability refreshed");
  } catch {
    showToast("Failed to check camera reachability", "error");
  } finally {
    button.disabled = false;
  }
});

list.addEventListener("click", async (event) => {
  if (event.target.closest("[data-empty-add]")) {
    openCamera();
    return;
  }
  const trigger = event.target.closest("[data-trigger]");
  if (trigger) {
    await triggerAction(trigger.dataset.username, trigger.dataset.trigger, trigger);
    return;
  }
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.check) {
    button.disabled = true;
    try {
      await fetch(`/api/status/check/${encodeURIComponent(button.dataset.check)}`, { method: "POST" });
      await loadCameras();
    } finally {
      button.disabled = false;
    }
  } else if (button.dataset.edit) {
    const cameras = await getJson("/api/cameras");
    openCamera(cameras[button.dataset.edit], button.dataset.edit);
  } else if (button.dataset.delete) {
    pendingDeleteUsername = button.dataset.delete;
    deleteCameraName.textContent = pendingDeleteUsername;
    deleteDialog.showModal();
  } else if (button.dataset.yaml) {
    const yamlUsername = button.dataset.yaml;
    document.querySelector("#yaml-dialog-title").textContent = `Frigate YAML · ${yamlUsername}`;
    yamlPreview.textContent = buildFrigateYaml(yamlUsername);
    yamlDialog.showModal();
  }
});

cameraForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = new FormData(cameraForm);
  const original = data.get("original_username");
  const username = data.get("username").trim();
  const payload = {
    name: username,
    ip: data.get("ip").trim(),
    port: Number(data.get("port")),
    real_user: data.get("real_user").trim(),
    channel: Number(data.get("channel")),
    onvif_pass: "",
  };
  if (data.get("real_pass")) payload.real_pass = data.get("real_pass");
  if (original) payload.username = username;
  const create = !original;
  const response = await fetch(
    `/api/cameras/${encodeURIComponent(create ? username : original)}`,
    {
      method: create ? "POST" : "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(create
        ? { ...payload, real_pass: payload.real_pass || "" }
        : payload),
    },
  );
  if (!response.ok) {
    cameraError.textContent = await response.text();
    return;
  }
  cameraDialog.close();
  showToast(create ? `Added ${username}` : `Updated ${username}`);
  await loadCameras();
  fetch(`/api/status/check/${encodeURIComponent(username)}`, { method: "POST" })
    .then(() => loadCameras())
    .catch(() => {});
});

function renderEvent(event) {
  if (paused) return;
  const cameraFilter = document.querySelector("#log-camera").value;
  const sourceFilter = document.querySelector("#log-source").value;
  if (cameraFilter && event.username !== cameraFilter) return;
  if (sourceFilter && event.source !== sourceFilter) return;

  const emptyRow = eventLog.querySelector(".log-empty");
  if (emptyRow) emptyRow.remove();

  const row = document.createElement("div");
  const failed = event.status_code != null && event.status_code >= 400;
  let summary = "";
  if (event.soap_action) summary = `SOAP ${event.soap_action}`;
  if (event.method) summary = `${event.method} ${event.path} → ${event.status_code ?? "-"} (${event.latency_ms ?? "-"}ms)`;
  const sourceClass = event.source === "frigate" ? "source-frigate" : event.source === "ui" ? "source-ui" : "";

  row.className = `event-row ${failed ? "failure" : "success"}`;
  row.innerHTML = `
    <span class="event-time">${escapeHtml(localTimestamp(event.timestamp))}</span>
    <span class="event-actor">
      <span class="source-pill ${sourceClass}">${escapeHtml(event.source || "-")}</span>
      <span>${escapeHtml(event.username || "-")}</span>
    </span>
    <span class="event-summary" title="${escapeHtml(summary)}${event.message ? ` · ${escapeHtml(event.message)}` : ""}">${escapeHtml(summary)}${event.message ? ` · ${escapeHtml(event.message)}` : ""}</span>
  `;
  eventLog.prepend(row);
  while (eventLog.children.length > 100) eventLog.lastElementChild.remove();
}

async function loadHistory() {
  const data = await getJson("/api/events");
  eventLog.replaceChildren();
  for (const event of data.events || []) renderEvent(event);
  if (eventLog.children.length === 0) {
    eventLog.innerHTML = '<div class="log-empty">No matching events yet.</div>';
  }
  await loadCameras();
}

document.querySelector("#log-pause").addEventListener("change", (event) => {
  paused = event.target.checked;
  setStreamState(paused ? "paused" : "live", paused ? "Paused" : "Live");
});
document.querySelector("#clear-log").addEventListener("click", async () => {
  const response = await fetch("/api/events", { method: "DELETE" });
  if (response.ok) {
    eventLog.innerHTML = '<div class="log-empty">No matching events yet.</div>';
    showToast("Translation log cleared");
  } else {
    showToast("Failed to clear log", "error");
  }
});
document.querySelector("#log-camera").addEventListener("change", loadHistory);
document.querySelector("#log-source").addEventListener("change", loadHistory);

function connectEventStream() {
  const source = new EventSource("/api/events/stream");
  source.onopen = () => {
    if (!paused) setStreamState("live", "Live");
  };
  source.onerror = () => {
    if (!paused) setStreamState("connecting", "Reconnecting");
  };
  source.onmessage = (message) => {
    try {
      const event = JSON.parse(message.data);
      renderEvent(event);
      if (event.kind === "isapi_response") {
        loadCameras();
      }
    } catch {}
  };
}

loadHistory();
connectEventStream();
setInterval(loadCameras, 15000);
