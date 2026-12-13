const list = document.querySelector("#camera-list");
const cameraCount = document.querySelector("#camera-count");
const cameraDialog = document.querySelector("#camera-dialog");
const cameraForm = document.querySelector("#camera-form");
const cameraError = document.querySelector("#camera-error");
const eventLog = document.querySelector("#event-log");
let paused = false;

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

async function getJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

async function loadCameras() {
  const [cameras, actions, status] = await Promise.all([
    getJson("/api/cameras"),
    getJson("/api/actions"),
    getJson("/api/status"),
  ]);
  list.replaceChildren();
  cameraCount.textContent = `${Object.keys(cameras).length} camera${Object.keys(cameras).length === 1 ? "" : "s"}`;

  for (const [username, camera] of Object.entries(cameras)) {
    const allowed = camera.actions == null ? Object.keys(actions) : camera.actions;
    const reachability = status.reachability?.[username]?.state || "unknown";
    const seen = status.last_seen?.[username];
    const copiedPassword = camera.virtual_password_configured
      ? "<virtual-password>"
      : "doesnotmatter";
    const frigateYamlPreview = `onvif:\n  host: ${window.location.hostname}\n  port: 8000\n  user: ${username}\n  password: ${copiedPassword}\n  ignore_time_mismatch: true`;
    const actionButtons = allowed.map((token) => {
      const action = actions[token];
      return action
        ? `<button type="button" data-trigger="${escapeHtml(token)}" data-username="${escapeHtml(username)}">${escapeHtml(action.label)}</button>`
        : "";
    }).join("");
    const card = document.createElement("article");
    card.className = "camera-card";
    card.innerHTML = `
      <h2>${escapeHtml(camera.name)}</h2>
      <p><span class="badge badge-${escapeHtml(reachability)}">${escapeHtml(reachability)}</span></p>
      <p><strong>${escapeHtml(username)}</strong> · ${escapeHtml(camera.ip)}:${escapeHtml(camera.port)} · ch ${escapeHtml(camera.channel)}</p>
      <p>Last Frigate: ${seen ? `${escapeHtml(seen.action)} · ${relativeTime(seen.timestamp)}` : "never"}</p>
      <div class="action-buttons">${actionButtons}</div>
      <div class="card-actions">
        <button type="button" data-check="${escapeHtml(username)}">Check</button>
        <button type="button" data-edit="${escapeHtml(username)}">Edit</button>
        <button type="button" data-delete="${escapeHtml(username)}">Delete</button>
        <button type="button" data-yaml="${escapeHtml(username)}" aria-label="Copy Frigate YAML" title="${escapeHtml(frigateYamlPreview)}">Frigate YAML</button>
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

function openCamera(camera = null, username = "") {
  cameraForm.reset();
  cameraError.textContent = "";
  cameraForm.elements.original_username.value = username;
  cameraForm.elements.username.value = username;
  if (camera) {
    for (const field of ["name", "ip", "port", "real_user", "channel"]) {
      cameraForm.elements[field].value = camera[field] ?? "";
    }
  }
  document.querySelector("#camera-dialog-title").textContent = camera ? "Edit camera" : "Add camera";
  cameraDialog.showModal();
}

async function triggerAction(username, token) {
  const response = await fetch(`/api/cameras/${encodeURIComponent(username)}/actions/${encodeURIComponent(token)}/test`, {method:"POST"});
  const data = await response.json();
  const holder = document.querySelector(`[data-result="${CSS.escape(username)}"]`);
  holder.innerHTML = `<span class="${response.ok ? "result-ok" : "result-error"}">${response.ok ? "Success" : "Error"}: ${escapeHtml(data.message || data.detail || response.status)}</span>`;
  await loadHistory();
  await loadCameras();
}

document.querySelector("#add-camera").addEventListener("click", () => openCamera());
document.querySelector("#cancel-camera").addEventListener("click", () => cameraDialog.close());

const howDialog = document.querySelector("#how-dialog");
document.querySelector("#how-it-works").addEventListener("click", () => howDialog.showModal());
document.querySelector("#close-how").addEventListener("click", () => howDialog.close());

list.addEventListener("click", async (event) => {
  const trigger = event.target.closest("[data-trigger]");
  if (trigger) {
    await triggerAction(trigger.dataset.username, trigger.dataset.trigger);
    return;
  }
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.check) {
    await fetch(`/api/status/check/${encodeURIComponent(button.dataset.check)}`, {method:"POST"});
    await loadCameras();
  } else if (button.dataset.edit) {
    const cameras = await getJson("/api/cameras");
    openCamera(cameras[button.dataset.edit], button.dataset.edit);
  } else if (button.dataset.delete) {
    if (!confirm(`Delete camera ${button.dataset.delete}?`)) return;
    await fetch(`/api/cameras/${encodeURIComponent(button.dataset.delete)}`, {method:"DELETE"});
    await loadCameras();
  } else if (button.dataset.yaml) {
    const cameras = await getJson("/api/cameras");
    const camera = cameras[button.dataset.yaml];
    const password = camera.virtual_password_configured
      ? window.prompt("Enter the virtual ONVIF password:")
      : "username-only";
    if (password === null) return;
    const yaml = `onvif:\n  host: ${window.location.hostname}\n  port: 8000\n  user: ${button.dataset.yaml}\n  password: ${password}\n  ignore_time_mismatch: true`;
    try {
      await navigator.clipboard.writeText(yaml);
      alert("Frigate YAML copied");
    } catch {
      const textarea = document.createElement("textarea");
      textarea.className = "yaml-fallback";
      textarea.value = yaml;
      button.insertAdjacentElement("afterend", textarea);
      textarea.select();
    }
  }
});

cameraForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = new FormData(cameraForm);
  const original = data.get("original_username");
  const username = data.get("username").trim();
  const payload = {
    name:data.get("name").trim(),
    ip:data.get("ip").trim(),
    port:Number(data.get("port")),
    real_user:data.get("real_user").trim(),
    channel:Number(data.get("channel")),
  };
  if (data.get("onvif_pass")) payload.onvif_pass = data.get("onvif_pass");
  if (data.get("real_pass")) payload.real_pass = data.get("real_pass");
  if (original) payload.username = username;
  const create = !original;
  const response = await fetch(
    `/api/cameras/${encodeURIComponent(create ? username : original)}`,
    {
      method:create ? "POST" : "PUT",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify(create
        ? {...payload, real_pass:payload.real_pass || "", onvif_pass:payload.onvif_pass || ""}
        : payload),
    },
  );
  if (!response.ok) {
    cameraError.textContent = await response.text();
    return;
  }
  cameraDialog.close();
  await loadCameras();
});

function renderEvent(event) {
  if (paused) return;
  const cameraFilter = document.querySelector("#log-camera").value;
  const sourceFilter = document.querySelector("#log-source").value;
  const hideNoisy = document.querySelector("#hide-noisy").checked;
  if (cameraFilter && event.username !== cameraFilter) return;
  if (sourceFilter && event.source !== sourceFilter) return;
  if (hideNoisy && event.soap_action === "GetSystemDateAndTime") return;
  const row = document.createElement("div");
  const failed = event.status_code != null && event.status_code >= 400;
  let summary = "";
  if (event.soap_action) summary = `SOAP ${event.soap_action}`;
  if (event.method) summary = `${event.method} ${event.path} → ${event.status_code ?? "-"} (${event.latency_ms ?? "-"}ms)`;
  row.className = `event-row ${failed ? "failure" : "success"}`;
  row.innerHTML = `
    <span>${escapeHtml(localTimestamp(event.timestamp))}</span>
    <span>${escapeHtml(event.source)} · ${escapeHtml(event.username || "-")}</span>
    <span>${escapeHtml(summary)}${event.message ? ` · ${escapeHtml(event.message)}` : ""}</span>
  `;
  eventLog.prepend(row);
  while (eventLog.children.length > 100) eventLog.lastElementChild.remove();
}

async function loadHistory() {
  const data = await getJson("/api/events");
  eventLog.replaceChildren();
  for (const event of [...(data.events || [])].reverse()) renderEvent(event);
  await loadCameras();
}

document.querySelector("#log-pause").addEventListener("change", (event) => paused = event.target.checked);
document.querySelector("#clear-log").addEventListener("click", () => eventLog.replaceChildren());
document.querySelector("#log-camera").addEventListener("change", loadHistory);
document.querySelector("#log-source").addEventListener("change", loadHistory);
document.querySelector("#hide-noisy").addEventListener("change", loadHistory);

function connectEventStream() {
  const source = new EventSource("/api/events/stream");
  source.onmessage = (message) => {
    try { renderEvent(JSON.parse(message.data)); } catch {}
  };
}

loadHistory();
connectEventStream();
setInterval(loadCameras, 15000);
