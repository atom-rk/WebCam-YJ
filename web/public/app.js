const statusEl = document.querySelector("#status");
const messageEl = document.querySelector("#message");
const loginForm = document.querySelector("#login-form");
const loginErrorEl = document.querySelector("#login-error");
const passwordInput = document.querySelector("#password");
const appEl = document.querySelector("#app");
const reloadButton = document.querySelector("#reload");
const logoutButton = document.querySelector("#logout");
const audioToggleButton = document.querySelector("#audio-toggle");
const videoEl = document.querySelector("#player");
const snapshotButton = document.querySelector("#snapshot-btn");
const recordStartButton = document.querySelector("#record-start");
const recordStopButton = document.querySelector("#record-stop");
const recordModeSelect = document.querySelector("#record-mode");
const recordStatusEl = document.querySelector("#record-status");
const streamMetaEl = document.querySelector("#stream-meta");
const recordingsListEl = document.querySelector("#recordings-list");
const recordingsInfoEl = document.querySelector("#recordings-info");
const recordingsRefreshButton = document.querySelector("#recordings-refresh");
const playbackEl = document.querySelector("#playback");
const snapshotsGridEl = document.querySelector("#snapshots-grid");
const snapshotsRefreshButton = document.querySelector("#snapshots-refresh");
const debugStatusEl = document.querySelector("#debug-status");
const debugVideoEl = document.querySelector("#debug-video");
const debugAudioEl = document.querySelector("#debug-audio");
const debugRefreshButton = document.querySelector("#debug-refresh");
const tabButtons = Array.from(document.querySelectorAll(".tab"));
const tabPanels = {
  live: document.querySelector("#tab-live"),
  recordings: document.querySelector("#tab-recordings"),
  snapshots: document.querySelector("#tab-snapshots"),
  debug: document.querySelector("#tab-debug"),
};

const state = {
  config: null,
  currentPc: null,
  retryTimer: null,
  connecting: false,
  audioAvailable: false,
  audioUnlocked: false,
  streamSessionId: 0,
  authenticated: false,
  activeTab: "live",
  pollTimer: null,
  recordings: { state: null, items: [] },
};

function setStatus(value) {
  statusEl.textContent = value;
  const className = value.startsWith("connecting (")
    ? "connecting-fallback"
    : value.startsWith("connecting")
      ? "connecting"
      : value;
  statusEl.className = "status " + className;
}

function setMessage(value) {
  messageEl.textContent = value;
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  return (bytes / (1024 * 1024 * 1024)).toFixed(2) + " GB";
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString();
}

async function apiFetch(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
  });
  if (response.status === 401) {
    showSignedOut();
    throw new Error("Not authenticated");
  }
  return response;
}

async function apiJson(path, options = {}) {
  const response = await apiFetch(path, options);
  let data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }
  if (!response.ok) {
    const detail = data && (data.detail || data.error);
    throw new Error(detail ? String(detail) : "Request failed (" + response.status + ")");
  }
  return data;
}

function clearRetryTimer() {
  if (state.retryTimer) {
    window.clearTimeout(state.retryTimer);
    state.retryTimer = null;
  }
}

function stopPolling() {
  if (state.pollTimer) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  state.pollTimer = window.setInterval(() => {
    if (!state.authenticated) return;
    refreshRecordingState().catch(() => {});
  }, 3000);
}

async function fetchConfig() {
  const response = await fetch("/app-config", { credentials: "same-origin" });
  state.config = await response.json();
  return state.config;
}

function isConnectedState(pc) {
  return ["connected", "completed"].includes(pc.connectionState);
}

async function waitForIceGathering(pc, timeoutMs) {
  if (pc.iceGatheringState === "complete") {
    return;
  }
  await new Promise((resolve) => {
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      pc.removeEventListener("icegatheringstatechange", onChange);
      window.clearTimeout(timer);
      resolve();
    };
    const onChange = () => {
      if (pc.iceGatheringState === "complete") {
        finish();
      }
    };
    pc.addEventListener("icegatheringstatechange", onChange);
    const timer = window.setTimeout(finish, timeoutMs);
  });
}

async function cleanupPeer(targetPc = state.currentPc) {
  if (targetPc === state.currentPc) {
    clearRetryTimer();
    state.currentPc = null;
    videoEl.srcObject = null;
    state.audioAvailable = false;
    audioToggleButton.hidden = true;
  }

  if (targetPc) {
    targetPc.ontrack = null;
    targetPc.onconnectionstatechange = null;
    if (targetPc.signalingState !== "closed") {
      await targetPc.close();
    }
  }
}

async function enableAudioPlayback() {
  state.audioUnlocked = true;
  videoEl.muted = false;
  try {
    await videoEl.play();
    audioToggleButton.textContent = "Audio Enabled";
  } catch (_error) {
    videoEl.muted = true;
    audioToggleButton.textContent = "Retry Audio";
  }
}

function updateAudioControls() {
  if (!state.audioAvailable) {
    audioToggleButton.hidden = true;
    audioToggleButton.textContent = "Enable Audio";
    return;
  }

  audioToggleButton.hidden = false;
  audioToggleButton.textContent = state.audioUnlocked ? "Audio Enabled" : "Enable Audio";
}

function ensureVideoPlayback() {
  if (!videoEl.srcObject) {
    return;
  }
  if (!state.audioUnlocked) {
    videoEl.muted = true;
  }
  const promise = videoEl.play();
  if (promise && typeof promise.catch === "function") {
    promise.catch(() => {
      if (!state.audioUnlocked) {
        setMessage("Autoplay was blocked. Click Enable Audio or Reconnect to start playback.");
      }
    });
  }
}

async function refreshStreamMeta() {
  try {
    const meta = await apiJson("/api/stream-meta");
    const configured = meta.configured_width + "x" + meta.configured_height + "@" + meta.configured_fps;
    const active = meta.width + "x" + meta.height + "@" + meta.fps + " " + meta.fourcc;
    streamMetaEl.textContent =
      "Device: " + meta.device_name +
      " | Active: " + active +
      " | Configured: " + configured +
      " | Profiles: " + (meta.profiles || []).join(" > ");
  } catch (_error) {
    streamMetaEl.textContent = "";
  }
}

async function startStream(attempt = 0) {
  if (!state.config?.authenticated || state.connecting) {
    return;
  }

  const sessionId = ++state.streamSessionId;
  state.connecting = true;
  await cleanupPeer();
  setStatus(attempt > 0 ? "reconnecting" : "connecting");
  setMessage("Negotiating camera stream...");

  const pc = new RTCPeerConnection({ iceServers: state.config?.iceServers || [] });
  state.currentPc = pc;

  pc.addTransceiver("audio", { direction: "recvonly" });
  pc.addTransceiver("video", { direction: "recvonly" });
  pc.ontrack = (event) => {
    const [stream] = event.streams;
    if (stream) {
      if (videoEl.srcObject !== stream) {
        videoEl.srcObject = stream;
      }
      ensureVideoPlayback();
      if (state.audioUnlocked && state.audioAvailable) {
        void enableAudioPlayback();
      }
    }
  };

  pc.onconnectionstatechange = async () => {
    if (pc !== state.currentPc || sessionId !== state.streamSessionId) {
      return;
    }

    if (isConnectedState(pc)) {
      clearRetryTimer();
      setStatus("live");
      if (state.audioAvailable) {
        setMessage(
          state.audioUnlocked
            ? "Live camera stream with audio connected."
            : "Live camera stream connected. Video playing muted; click Enable Audio to unmute.",
        );
      } else {
        setMessage("Live camera stream connected. Audio unavailable; video only.");
      }
      state.connecting = false;
      ensureVideoPlayback();
      refreshStreamMeta();
      return;
    }

    if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
      clearRetryTimer();
      state.connecting = false;
      if (attempt < 1) {
        setStatus("reconnecting");
        setMessage("Connection dropped. Retrying once...");
        await startStream(attempt + 1);
      } else {
        setStatus("offline");
        setMessage("Stream connection failed. Refresh or reconnect to retry.");
      }
    }
  };

  try {
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const gatherTimeout = Math.min(state.config?.connectRetryWindowMs || 8000, 3000);
    await waitForIceGathering(pc, gatherTimeout);
    if (pc !== state.currentPc || sessionId !== state.streamSessionId || pc.signalingState === "closed") {
      return;
    }

    const response = await apiFetch("/api/webrtc/offer", {
      method: "POST",
      body: JSON.stringify(pc.localDescription),
    });

    if (!response.ok) {
      throw new Error("stream offer failed (" + response.status + ")");
    }

    const answer = await response.json();
    if (pc !== state.currentPc || sessionId !== state.streamSessionId || pc.signalingState === "closed") {
      return;
    }
    state.audioAvailable = answer.audio_enabled === true;
    updateAudioControls();
    await pc.setRemoteDescription(answer);

    if (answer.partial_candidates) {
      setStatus("connecting (network fallback)");
      setMessage("Candidate gathering timed out. Waiting for the connection to recover...");
      clearRetryTimer();
      state.retryTimer = window.setTimeout(async () => {
        if (pc === state.currentPc && !isConnectedState(pc)) {
          state.connecting = false;
          if (attempt < 1) {
            setStatus("reconnecting");
            setMessage("Fallback attempt timed out. Retrying once...");
            await startStream(attempt + 1);
          } else {
            await cleanupPeer();
            setStatus("offline");
            setMessage("Network fallback failed. Refresh or reconnect to retry.");
          }
        }
      }, state.config?.connectRetryWindowMs || 8000);
    }
  } catch (error) {
    if (pc === state.currentPc && sessionId === state.streamSessionId) {
      await cleanupPeer(pc);
      if (state.authenticated) {
        setStatus("offline");
        setMessage(error instanceof Error ? error.message : "Failed to start stream.");
      }
      state.connecting = false;
    }
  }
}

function updateRecordingControls() {
  const data = state.recordings;
  const recState = data.state || {};
  const recording = recState.recording === true;
  if (recState.mode) {
    recordModeSelect.value = recState.mode;
  }
  recordStartButton.hidden = recording;
  recordStopButton.hidden = !recording;
  recordStatusEl.classList.toggle("recording", recording);
  if (recording) {
    let text = "Recording (" + (recState.active_mode || recState.mode) + ")";
    if (recState.active_name) text += " · " + recState.active_name;
    if (recState.active_bytes) text += " · " + formatBytes(recState.active_bytes);
    if (recState.mode === "continuous" && recState.segment_seconds) {
      text += " · " + recState.segment_seconds + "s segments";
    }
    recordStatusEl.textContent = text;
  } else {
    recordStatusEl.textContent = recState.mode === "continuous" ? "Idle (continuous mode)" : "Idle";
  }
  const used = recState.recordings_bytes || 0;
  const max = recState.max_bytes || 0;
  recordingsInfoEl.textContent =
    "Mode: " + (recState.mode || "-") +
    " | Recording: " + (recording ? "yes" : "no") +
    " | Used: " + formatBytes(used) +
    (max > 0 ? " / " + formatBytes(max) : "") +
    (recState.last_error ? " | Last error: " + recState.last_error : "");
}

function renderRecordings() {
  updateRecordingControls();
  recordingsListEl.innerHTML = "";
  const items = state.recordings.items || [];
  if (items.length === 0) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = "No recordings yet.";
    recordingsListEl.appendChild(empty);
    return;
  }
  for (const item of items) {
    const li = document.createElement("li");
    const info = document.createElement("span");
    info.textContent = item.name + " · " + formatTime(item.created_at) + " · " + formatBytes(item.size) + (item.active ? " · recording" : "");
    const actions = document.createElement("span");
    actions.className = "item-actions";

    const playButton = document.createElement("button");
    playButton.type = "button";
    playButton.textContent = "Play";
    playButton.disabled = item.active === true;
    playButton.addEventListener("click", () => {
      playbackEl.src = "/api/recordings/" + encodeURIComponent(item.name);
      playbackEl.play().catch(() => {});
    });

    const downloadLink = document.createElement("a");
    downloadLink.href = "/api/recordings/" + encodeURIComponent(item.name);
    downloadLink.download = item.name;
    downloadLink.textContent = "Download";

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "danger";
    deleteButton.textContent = "Delete";
    deleteButton.disabled = item.active === true;
    deleteButton.addEventListener("click", async () => {
      if (!window.confirm("Delete recording " + item.name + "?")) return;
      try {
        await apiJson("/api/recordings/" + encodeURIComponent(item.name), { method: "DELETE" });
        if (playbackEl.src.endsWith(encodeURIComponent(item.name))) {
          playbackEl.pause();
          playbackEl.removeAttribute("src");
        }
        await refreshRecordings();
      } catch (error) {
        window.alert(error instanceof Error ? error.message : "Delete failed");
      }
    });

    actions.appendChild(playButton);
    actions.appendChild(downloadLink);
    actions.appendChild(deleteButton);
    li.appendChild(info);
    li.appendChild(actions);
    recordingsListEl.appendChild(li);
  }
}

async function refreshRecordingState() {
  const data = await apiJson("/api/recordings");
  state.recordings = data;
  updateRecordingControls();
  if (state.activeTab === "recordings") {
    renderRecordings();
  }
  return data;
}

async function refreshRecordings() {
  const data = await apiJson("/api/recordings");
  state.recordings = data;
  renderRecordings();
  return data;
}

function renderSnapshots(items) {
  snapshotsGridEl.innerHTML = "";
  if (!items || items.length === 0) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "No snapshots yet.";
    snapshotsGridEl.appendChild(empty);
    return;
  }
  for (const item of items) {
    const card = document.createElement("div");
    card.className = "snapshot-card";
    const img = document.createElement("img");
    img.src = "/api/snapshots/" + encodeURIComponent(item.name);
    img.alt = item.name;
    img.loading = "lazy";

    const body = document.createElement("div");
    body.className = "snapshot-body";
    const meta = document.createElement("span");
    meta.textContent = formatTime(item.created_at) + " · " + formatBytes(item.size);
    const actions = document.createElement("div");
    actions.className = "snapshot-actions";

    const link = document.createElement("a");
    link.href = "/api/snapshots/" + encodeURIComponent(item.name);
    link.download = item.name;
    link.textContent = "Download";

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "danger";
    deleteButton.textContent = "Delete";
    deleteButton.addEventListener("click", async () => {
      if (!window.confirm("Delete snapshot " + item.name + "?")) return;
      try {
        await apiJson("/api/snapshots/" + encodeURIComponent(item.name), { method: "DELETE" });
        await refreshSnapshots();
      } catch (error) {
        window.alert(error instanceof Error ? error.message : "Delete failed");
      }
    });

    actions.appendChild(link);
    actions.appendChild(deleteButton);
    body.appendChild(meta);
    body.appendChild(actions);
    card.appendChild(img);
    card.appendChild(body);
    snapshotsGridEl.appendChild(card);
  }
}

async function refreshSnapshots() {
  const data = await apiJson("/api/snapshots");
  renderSnapshots(data.items);
}

async function refreshDebug() {
  debugStatusEl.textContent = "Loading...";
  const [statusResult, videoResult, audioResult] = await Promise.allSettled([
    apiJson("/api/debug/status"),
    apiJson("/api/devices/video"),
    apiJson("/api/devices/audio"),
  ]);
  debugStatusEl.textContent =
    statusResult.status === "fulfilled"
      ? JSON.stringify(statusResult.value, null, 2)
      : String(statusResult.reason);
  debugVideoEl.textContent =
    videoResult.status === "fulfilled"
      ? JSON.stringify(videoResult.value, null, 2)
      : String(videoResult.reason);
  debugAudioEl.textContent =
    audioResult.status === "fulfilled"
      ? JSON.stringify(audioResult.value, null, 2)
      : String(audioResult.reason);
}

async function refreshActiveTab() {
  try {
    if (state.activeTab === "recordings") {
      await refreshRecordings();
    } else if (state.activeTab === "snapshots") {
      await refreshSnapshots();
    } else if (state.activeTab === "debug") {
      await refreshDebug();
    } else {
      await refreshStreamMeta();
    }
  } catch (error) {
    if (state.authenticated) {
      setMessage(error instanceof Error ? error.message : "Request failed");
    }
  }
}

function selectTab(name) {
  state.activeTab = name;
  for (const button of tabButtons) {
    button.classList.toggle("active", button.dataset.tab === name);
  }
  for (const [key, panel] of Object.entries(tabPanels)) {
    panel.hidden = key !== name;
  }
  refreshActiveTab();
}

function showSignedOut() {
  state.authenticated = false;
  state.config = null;
  state.connecting = false;
  state.streamSessionId++;
  stopPolling();
  cleanupPeer().catch(() => {});
  appEl.hidden = true;
  loginForm.hidden = false;
  setStatus("offline");
  setMessage("Sign in to start the stream.");
  playbackEl.pause();
  playbackEl.removeAttribute("src");
}

async function enterApp() {
  state.authenticated = true;
  loginErrorEl.hidden = true;
  loginForm.hidden = true;
  appEl.hidden = false;
  setMessage("Ready to connect.");
  startPolling();
  await refreshStreamMeta();
  await startStream();
  await refreshRecordingState().catch(() => {});
}

async function syncUi() {
  const config = await fetchConfig();
  if (config.authenticated) {
    await enterApp();
  } else {
    showSignedOut();
  }
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginErrorEl.hidden = true;
  const password = passwordInput.value.trim();
  if (!password) {
    loginErrorEl.textContent = "Password is required.";
    loginErrorEl.hidden = false;
    return;
  }
  try {
    const response = await fetch("/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    });
    if (!response.ok) {
      let detail = "Login failed.";
      try {
        const body = await response.json();
        if (body && body.error) detail = body.error;
      } catch (_error) {
        detail = "Login failed (" + response.status + ").";
      }
      loginErrorEl.textContent = detail;
      loginErrorEl.hidden = false;
      return;
    }
    passwordInput.value = "";
    state.config = await fetchConfig();
    await enterApp();
  } catch (_error) {
    loginErrorEl.textContent = "Login request failed.";
    loginErrorEl.hidden = false;
  }
});

reloadButton.addEventListener("click", async () => {
  state.connecting = false;
  await startStream();
});

audioToggleButton.addEventListener("click", async () => {
  await enableAudioPlayback();
  if (state.currentPc && isConnectedState(state.currentPc) && state.audioAvailable) {
    setMessage("Live camera stream with audio connected.");
  }
});

logoutButton.addEventListener("click", async () => {
  await fetch("/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
  showSignedOut();
});

snapshotButton.addEventListener("click", async () => {
  snapshotButton.disabled = true;
  try {
    const data = await apiJson("/api/snapshots", {
      method: "POST",
      body: JSON.stringify({ label: "manual" }),
    });
    setMessage("Snapshot saved: " + data.item.name);
    if (state.activeTab === "snapshots") {
      await refreshSnapshots();
    }
  } catch (error) {
    setMessage("Snapshot failed: " + (error instanceof Error ? error.message : "unknown error"));
  } finally {
    snapshotButton.disabled = false;
  }
});

recordStartButton.addEventListener("click", async () => {
  try {
    const mode = recordModeSelect.value;
    await apiJson("/api/recordings/start", {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
    await refreshRecordingState();
    setMessage("Recording started.");
  } catch (error) {
    setMessage("Start recording failed: " + (error instanceof Error ? error.message : "unknown error"));
  }
});

recordStopButton.addEventListener("click", async () => {
  recordStopButton.disabled = true;
  try {
    await apiJson("/api/recordings/stop", { method: "POST" });
    await refreshRecordingState();
    await refreshRecordings().catch(() => {});
    setMessage("Recording stopped.");
  } catch (error) {
    setMessage("Stop recording failed: " + (error instanceof Error ? error.message : "unknown error"));
  } finally {
    recordStopButton.disabled = false;
  }
});

recordModeSelect.addEventListener("change", async () => {
  const mode = recordModeSelect.value;
  try {
    await apiJson("/api/recordings/mode", {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
    await refreshRecordingState();
    if (mode === "continuous") {
      setMessage("Continuous recording mode enabled.");
    } else {
      setMessage("On-demand recording mode enabled.");
    }
  } catch (error) {
    setMessage("Change mode failed: " + (error instanceof Error ? error.message : "unknown error"));
  }
});

recordingsRefreshButton.addEventListener("click", () => {
  refreshRecordings().catch((error) => {
    recordingsInfoEl.textContent = error instanceof Error ? error.message : "Refresh failed";
  });
});

snapshotsRefreshButton.addEventListener("click", () => {
  refreshSnapshots().catch((error) => {
    snapshotsGridEl.textContent = error instanceof Error ? error.message : "Refresh failed";
  });
});

debugRefreshButton.addEventListener("click", () => {
  refreshDebug().catch((error) => {
    debugStatusEl.textContent = error instanceof Error ? error.message : "Refresh failed";
  });
});

for (const button of tabButtons) {
  button.addEventListener("click", () => selectTab(button.dataset.tab));
}

await syncUi();
