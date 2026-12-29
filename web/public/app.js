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
const controlsContainerEl = document.querySelector("#controls-container");
const controlsMessageEl = document.querySelector("#controls-message");
const controlsRefreshButton = document.querySelector("#controls-refresh");
const controlsResetPtzButton = document.querySelector("#controls-reset-ptz");
const passwordForm = document.querySelector("#password-form");
const currentPasswordInput = document.querySelector("#current-password");
const newPasswordInput = document.querySelector("#new-password");
const confirmPasswordInput = document.querySelector("#confirm-password");
const passwordSubmitButton = document.querySelector("#password-submit");
const passwordMessageEl = document.querySelector("#password-message");
const settingsForm = document.querySelector("#settings-form");
const videoProfileSelect = document.querySelector("#set-video-profile");
const audioEnabledCheckbox = document.querySelector("#set-audio-enabled");
const settingsRecordModeSelect = document.querySelector("#set-record-mode");
const segmentSecondsInput = document.querySelector("#set-segment-seconds");
const recordMaxMbInput = document.querySelector("#set-record-max-mb");
const snapshotQualityInput = document.querySelector("#set-snapshot-quality");
const settingsSubmitButton = document.querySelector("#settings-submit");
const settingsMessageEl = document.querySelector("#settings-message");
const tabButtons = Array.from(document.querySelectorAll(".tab"));
const tabPanels = {
  live: document.querySelector("#tab-live"),
  recordings: document.querySelector("#tab-recordings"),
  snapshots: document.querySelector("#tab-snapshots"),
  debug: document.querySelector("#tab-debug"),
  controls: document.querySelector("#tab-controls"),
  settings: document.querySelector("#tab-settings"),
};

const STATUS_LABELS = {
  live: "直播中",
  connecting: "连接中",
  reconnecting: "重连中",
  offline: "离线",
  "connecting-fallback": "连接中（网络回退）",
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
  controlsData: null,
};

const CONTROL_LABELS = {
  brightness: "亮度",
  contrast: "对比度",
  saturation: "饱和度",
  hue: "色调",
  white_balance_automatic: "自动白平衡",
  gamma: "伽马",
  power_line_frequency: "电源频率防闪烁",
  white_balance_temperature: "白平衡色温",
  sharpness: "锐度",
  backlight_compensation: "背光补偿",
  auto_exposure: "自动曝光模式",
  exposure_time_absolute: "曝光时间",
  exposure_dynamic_framerate: "动态帧率",
  pan_absolute: "水平云台 (Pan)",
  tilt_absolute: "垂直云台 (Tilt)",
  zoom_absolute: "变焦 (Zoom)",
};

const GROUP_LABELS = {
  "User Controls": "图像与白平衡",
  "Camera Controls": "曝光 / 云台 / 变焦",
};

const MENU_LABELS = {
  "Manual Mode": "手动模式",
  "Aperture Priority Mode": "光圈优先模式",
  "Disabled": "禁用",
};

function setStatus(value) {
  const className = value.startsWith("connecting (")
    ? "connecting-fallback"
    : value.startsWith("connecting")
      ? "connecting"
      : value;
  statusEl.textContent = STATUS_LABELS[className] || value;
  statusEl.className = "status " + className;
}

function setMessage(value) {
  messageEl.textContent = value;
}

function friendlyError(message) {
  if (!message) {
    return "操作失败";
  }
  const map = {
    "Invalid password": "密码错误",
    "Too many login attempts. Try again later.": "尝试次数过多，请稍后再试",
    "not authenticated": "未登录或登录状态已过期",
    "backend unavailable": "后端服务暂不可用",
    "recording not found": "录像不存在",
    "snapshot not found": "抓拍不存在",
  };
  return map[message] || String(message);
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
  return date.toLocaleString("zh-CN", { hour12: false });
}

function formatProfileLabel(label) {
  const match = /^(\d+)x(\d+)@(\d+):(.+)$/.exec(label);
  if (!match) return label;
  return match[1] + "×" + match[2] + " @ " + match[3] + "fps " + match[4];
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
    throw new Error("未登录或登录状态已过期");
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
    const detail = data && (data.error || data.detail);
    const message = Array.isArray(detail)
      ? detail.map((item) => item.msg || JSON.stringify(item)).join("; ")
      : detail;
    throw new Error(friendlyError(message || ("请求失败（" + response.status + "）")));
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
    audioToggleButton.textContent = "声音已开启";
  } catch (_error) {
    videoEl.muted = true;
    audioToggleButton.textContent = "重试开启声音";
  }
}

function updateAudioControls() {
  if (!state.audioAvailable) {
    audioToggleButton.hidden = true;
    audioToggleButton.textContent = "开启声音";
    return;
  }

  audioToggleButton.hidden = false;
  audioToggleButton.textContent = state.audioUnlocked ? "声音已开启" : "开启声音";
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
        setMessage("浏览器阻止了自动播放，请点击“开启声音”或“重新连接”启动画面。");
      }
    });
  }
}

async function refreshStreamMeta() {
  try {
    const meta = await apiJson("/api/stream-meta");
    const configured = meta.configured_width + "×" + meta.configured_height + "@" + meta.configured_fps;
    const active = meta.width + "×" + meta.height + "@" + meta.fps + " " + meta.fourcc;
    streamMetaEl.textContent =
      "设备：" + meta.device_name +
      " | 当前生效：" + active +
      " | 配置：" + configured +
      " | 降级序列：" + (meta.profiles || []).join(" > ");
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
  setMessage("正在协商摄像头画面...");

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
            ? "实时画面已连接，声音已开启。"
            : "实时画面已连接（当前静音）。点击“开启声音”可取消静音。",
        );
      } else {
        setMessage("实时画面已连接，音频不可用，仅播放画面。");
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
        setMessage("连接断开，正在重试一次...");
        await startStream(attempt + 1);
      } else {
        setStatus("offline");
        setMessage("连接失败，请刷新页面或点击“重新连接”重试。");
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
      throw new Error("推流协商失败（" + response.status + "）");
    }

    const answer = await response.json();
    if (pc !== state.currentPc || sessionId !== state.streamSessionId || pc.signalingState === "closed") {
      return;
    }
    state.audioAvailable = answer.audio_enabled === true;
    updateAudioControls();
    await pc.setRemoteDescription(answer);

    if (answer.partial_candidates) {
      setStatus("connecting-fallback");
      setMessage("候选地址收集超时，正在等待网络恢复...");
      clearRetryTimer();
      state.retryTimer = window.setTimeout(async () => {
        if (pc === state.currentPc && !isConnectedState(pc)) {
          state.connecting = false;
          if (attempt < 1) {
            setStatus("reconnecting");
            setMessage("回退连接超时，正在重试一次...");
            await startStream(attempt + 1);
          } else {
            await cleanupPeer();
            setStatus("offline");
            setMessage("网络回退连接失败，请刷新页面或点击“重新连接”重试。");
          }
        }
      }, state.config?.connectRetryWindowMs || 8000);
    }
  } catch (error) {
    if (pc === state.currentPc && sessionId === state.streamSessionId) {
      await cleanupPeer(pc);
      if (state.authenticated) {
        setStatus("offline");
        setMessage(error instanceof Error ? error.message : "启动画面失败。");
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
    const modeLabel = (recState.active_mode || recState.mode) === "continuous" ? "连续录制" : "按需录制";
    let text = "录制中（" + modeLabel + "）";
    if (recState.active_name) text += " · " + recState.active_name;
    if (recState.active_bytes) text += " · " + formatBytes(recState.active_bytes);
    if (recState.mode === "continuous" && recState.segment_seconds) {
      text += " · 每 " + recState.segment_seconds + " 秒分段";
    }
    recordStatusEl.textContent = text;
  } else {
    recordStatusEl.textContent = recState.mode === "continuous" ? "空闲（连续录制模式）" : "空闲";
  }
  const used = recState.recordings_bytes || 0;
  const max = recState.max_bytes || 0;
  const modeText = recState.mode === "continuous" ? "连续分段录制" : "按需录制";
  recordingsInfoEl.textContent =
    "录制模式：" + modeText +
    " | 当前是否录制：" + (recording ? "是" : "否") +
    " | 已用空间：" + formatBytes(used) +
    (max > 0 ? " / " + formatBytes(max) : "") +
    (recState.last_error ? " | 最近错误：" + recState.last_error : "");
}

function renderRecordings() {
  updateRecordingControls();
  recordingsListEl.innerHTML = "";
  const items = state.recordings.items || [];
  if (items.length === 0) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = "暂无录像文件。";
    recordingsListEl.appendChild(empty);
    return;
  }
  for (const item of items) {
    const li = document.createElement("li");
    const info = document.createElement("span");
    info.textContent = item.name + " · " + formatTime(item.created_at) + " · " + formatBytes(item.size) + (item.active ? " · 录制中" : "");
    const actions = document.createElement("span");
    actions.className = "item-actions";

    const playButton = document.createElement("button");
    playButton.type = "button";
    playButton.textContent = "回放";
    playButton.disabled = item.active === true;
    playButton.addEventListener("click", () => {
      playbackEl.src = "/api/recordings/" + encodeURIComponent(item.name);
      playbackEl.play().catch(() => {});
    });

    const downloadLink = document.createElement("a");
    downloadLink.href = "/api/recordings/" + encodeURIComponent(item.name);
    downloadLink.download = item.name;
    downloadLink.textContent = "下载";

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "danger";
    deleteButton.textContent = "删除";
    deleteButton.disabled = item.active === true;
    deleteButton.addEventListener("click", async () => {
      if (!window.confirm("确定删除录像 " + item.name + " 吗？")) return;
      try {
        await apiJson("/api/recordings/" + encodeURIComponent(item.name), { method: "DELETE" });
        if (playbackEl.src.endsWith(encodeURIComponent(item.name))) {
          playbackEl.pause();
          playbackEl.removeAttribute("src");
        }
        await refreshRecordings();
      } catch (error) {
        window.alert(error instanceof Error ? error.message : "删除失败");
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
    empty.textContent = "暂无抓拍图片。";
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
    link.textContent = "下载";

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "danger";
    deleteButton.textContent = "删除";
    deleteButton.addEventListener("click", async () => {
      if (!window.confirm("确定删除抓拍 " + item.name + " 吗？")) return;
      try {
        await apiJson("/api/snapshots/" + encodeURIComponent(item.name), { method: "DELETE" });
        await refreshSnapshots();
      } catch (error) {
        window.alert(error instanceof Error ? error.message : "删除失败");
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
  debugStatusEl.textContent = "加载中...";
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

function controlLabel(name) {
  return CONTROL_LABELS[name] || name;
}

function menuOptionLabel(label) {
  return MENU_LABELS[label] || label;
}

function formatControlValue(control, value) {
  if (!control) return String(value);
  if (control.type === "bool") return value ? "开启" : "关闭";
  if (control.type === "menu") {
    const option = (control.menu || []).find((item) => item.value === value);
    return option ? menuOptionLabel(option.label) : String(value);
  }
  if (control.name === "white_balance_temperature") return value + " K";
  return String(value);
}

const controlTimers = new Map();

async function setCameraControl(name, value, rerender) {
  try {
    const data = await apiJson("/api/camera/controls", {
      method: "PUT",
      body: JSON.stringify({ controls: { [name]: value } }),
    });
    state.controlsData = data;
    if (rerender) {
      renderCameraControls();
    }
    const applied = (data.controls || []).find((item) => item.name === name) || { name, type: "int" };
    controlsMessageEl.textContent = "已应用：" + controlLabel(name) + " = " + formatControlValue(applied, value);
    controlsMessageEl.className = "status-message success";
  } catch (error) {
    controlsMessageEl.textContent = "控制失败：" + (error instanceof Error ? error.message : "未知错误");
    controlsMessageEl.className = "status-message error";
    if (rerender) {
      await refreshCameraControls();
    }
  }
}

function scheduleCameraControl(name, value) {
  const existing = controlTimers.get(name);
  if (existing) {
    window.clearTimeout(existing);
  }
  const timer = window.setTimeout(() => {
    controlTimers.delete(name);
    void setCameraControl(name, value, false);
  }, 120);
  controlTimers.set(name, timer);
}

function renderCameraControls() {
  controlsContainerEl.innerHTML = "";
  const data = state.controlsData;
  if (!data || !data.available) {
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = (data && data.error) ? data.error : "当前没有可用的摄像头控制项。";
    controlsContainerEl.appendChild(p);
    return;
  }
  const controls = data.controls || [];
  if (controls.length === 0) {
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = "未发现可用的摄像头控制项。";
    controlsContainerEl.appendChild(p);
    return;
  }
  const groups = new Map();
  for (const control of controls) {
    const group = control.group || "Controls";
    if (!groups.has(group)) {
      groups.set(group, []);
    }
    groups.get(group).push(control);
  }
  for (const [groupName, items] of groups.entries()) {
    const groupEl = document.createElement("div");
    groupEl.className = "controls-group";
    const title = document.createElement("h3");
    title.textContent = GROUP_LABELS[groupName] || groupName;
    groupEl.appendChild(title);
    const grid = document.createElement("div");
    grid.className = "controls-grid";

    for (const control of items) {
      const card = document.createElement("div");
      card.className = "control-card";
      const disabled = control.inactive === true || control.read_only === true;
      if (disabled) {
        card.classList.add("disabled");
      }
      const head = document.createElement("div");
      head.className = "control-head";
      const labelEl = document.createElement("span");
      labelEl.className = "control-label";
      labelEl.textContent = controlLabel(control.name);
      const valueEl = document.createElement("span");
      valueEl.className = "control-value";
      valueEl.textContent = formatControlValue(control, Number(control.value));
      head.appendChild(labelEl);
      head.appendChild(valueEl);
      card.appendChild(head);

      if (control.type === "bool") {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "toggle-button" + (Number(control.value) ? " active" : "");
        button.textContent = Number(control.value) ? "已开启（点击关闭）" : "已关闭（点击开启）";
        button.disabled = control.read_only === true;
        button.addEventListener("click", () => {
          void setCameraControl(control.name, Number(control.value) ? 0 : 1, true);
        });
        card.appendChild(button);
      } else if (control.type === "menu") {
        const select = document.createElement("select");
        for (const option of control.menu || []) {
          const optionEl = document.createElement("option");
          optionEl.value = String(option.value);
          optionEl.textContent = menuOptionLabel(option.label);
          select.appendChild(optionEl);
        }
        select.value = String(control.value);
        select.disabled = control.read_only === true;
        select.addEventListener("change", () => {
          void setCameraControl(control.name, parseInt(select.value, 10), true);
        });
        card.appendChild(select);
      } else {
        const min = Number.isFinite(Number(control.min)) ? Number(control.min) : 0;
        const max = Number.isFinite(Number(control.max)) ? Number(control.max) : 100;
        const step = Math.max(1, Number(control.step) || 1);
        const current = Number(control.value);
        const row = document.createElement("div");
        row.className = "control-slider";
        const minus = document.createElement("button");
        minus.type = "button";
        minus.textContent = "−";
        minus.disabled = disabled || current <= min;
        const plus = document.createElement("button");
        plus.type = "button";
        plus.textContent = "+";
        plus.disabled = disabled || current >= max;
        const range = document.createElement("input");
        range.type = "range";
        range.min = String(min);
        range.max = String(max);
        range.step = String(step);
        range.value = String(current);
        range.disabled = disabled;
        range.addEventListener("input", () => {
          const value = Number(range.value);
          valueEl.textContent = formatControlValue(control, value);
          scheduleCameraControl(control.name, value);
        });
        const stepTo = (target) => {
          const next = Math.min(max, Math.max(min, target));
          range.value = String(next);
          valueEl.textContent = formatControlValue(control, next);
          void setCameraControl(control.name, next, false);
        };
        minus.addEventListener("click", () => stepTo(Number(range.value) - step));
        plus.addEventListener("click", () => stepTo(Number(range.value) + step));
        row.appendChild(minus);
        row.appendChild(range);
        row.appendChild(plus);
        card.appendChild(row);
        if (disabled) {
          const hint = document.createElement("span");
          hint.className = "control-hint";
          hint.textContent = control.inactive ? "当前不可调：请先切换自动白平衡/自动曝光模式。" : "该项为只读。";
          card.appendChild(hint);
        }
      }
      grid.appendChild(card);
    }
    groupEl.appendChild(grid);
    controlsContainerEl.appendChild(groupEl);
  }
}

async function refreshCameraControls() {
  controlsMessageEl.textContent = "正在读取摄像头控制项...";
  controlsMessageEl.className = "status-message";
  try {
    const data = await apiJson("/api/camera/controls");
    state.controlsData = data;
    renderCameraControls();
    if (data.available) {
      controlsMessageEl.textContent = "拖动滑块或点击按钮可实时调整画面，修改立即生效。";
      controlsMessageEl.className = "status-message";
    } else {
      controlsMessageEl.textContent = data.error || "摄像头控制项不可用";
      controlsMessageEl.className = "status-message error";
    }
  } catch (error) {
    controlsMessageEl.textContent = error instanceof Error ? error.message : "读取控制项失败";
    controlsMessageEl.className = "status-message error";
  }
}

async function resetPtzControls() {
  const data = state.controlsData;
  const names = new Set((data?.controls || []).map((item) => item.name));
  const controls = {};
  if (names.has("pan_absolute")) controls.pan_absolute = 0;
  if (names.has("tilt_absolute")) controls.tilt_absolute = 0;
  if (names.has("zoom_absolute")) controls.zoom_absolute = 0;
  if (Object.keys(controls).length === 0) {
    controlsMessageEl.textContent = "当前设备没有云台/变焦控制项。";
    controlsMessageEl.className = "status-message";
    return;
  }
  try {
    const updated = await apiJson("/api/camera/controls", {
      method: "PUT",
      body: JSON.stringify({ controls }),
    });
    state.controlsData = updated;
    renderCameraControls();
    controlsMessageEl.textContent = "云台与变焦已归位。";
    controlsMessageEl.className = "status-message success";
  } catch (error) {
    controlsMessageEl.textContent = "归位失败：" + (error instanceof Error ? error.message : "未知错误");
    controlsMessageEl.className = "status-message error";
  }
}

async function loadSettingsForm() {
  try {
    const data = await apiJson("/api/config");
    videoProfileSelect.innerHTML = "";
    for (const profile of data.available_profiles || []) {
      const option = document.createElement("option");
      option.value = profile;
      option.textContent = formatProfileLabel(profile);
      videoProfileSelect.appendChild(option);
    }
    const settings = data.settings || {};
    if (settings.video_profile) {
      videoProfileSelect.value = settings.video_profile;
    }
    audioEnabledCheckbox.checked = settings.audio_enabled === true;
    settingsRecordModeSelect.value = settings.record_mode || "on_demand";
    segmentSecondsInput.value = settings.record_segment_seconds || 120;
    recordMaxMbInput.value = Math.max(10, Math.round((settings.record_max_bytes || 0) / (1024 * 1024)));
    snapshotQualityInput.value = settings.snapshot_quality || 90;
    settingsMessageEl.textContent = "";
    settingsMessageEl.className = "status-message";
  } catch (error) {
    settingsMessageEl.textContent = error instanceof Error ? error.message : "加载配置失败";
    settingsMessageEl.className = "status-message error";
  }
}

async function refreshActiveTab() {
  try {
    if (state.activeTab === "recordings") {
      await refreshRecordings();
    } else if (state.activeTab === "snapshots") {
      await refreshSnapshots();
    } else if (state.activeTab === "debug") {
      await refreshDebug();
    } else if (state.activeTab === "controls") {
      await refreshCameraControls();
    } else if (state.activeTab === "settings") {
      await loadSettingsForm();
    } else {
      await refreshStreamMeta();
    }
  } catch (error) {
    if (state.authenticated) {
      setMessage(error instanceof Error ? error.message : "请求失败");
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
  setMessage("请登录后开始查看实时画面。");
  playbackEl.pause();
  playbackEl.removeAttribute("src");
}

async function enterApp() {
  state.authenticated = true;
  loginErrorEl.hidden = true;
  loginForm.hidden = true;
  appEl.hidden = false;
  setMessage("正在准备连接...");
  startPolling();
  await refreshStreamMeta();
  await startStream();
  await refreshRecordingState().catch(() => {});
  if (state.activeTab === "settings") {
    await loadSettingsForm();
  } else if (state.activeTab === "controls") {
    await refreshCameraControls();
  }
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
    loginErrorEl.textContent = "请输入管理员密码。";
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
      if (response.status === 401) {
        loginErrorEl.textContent = "密码错误，请重试。";
      } else if (response.status === 429) {
        loginErrorEl.textContent = "尝试次数过多，请稍后再试。";
      } else {
        loginErrorEl.textContent = "登录失败（" + response.status + "）。";
      }
      loginErrorEl.hidden = false;
      return;
    }
    passwordInput.value = "";
    state.config = await fetchConfig();
    await enterApp();
  } catch (_error) {
    loginErrorEl.textContent = "登录请求失败，请检查网络连接。";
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
    setMessage("实时画面已连接，声音已开启。");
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
    setMessage("抓拍已保存：" + data.item.name);
    if (state.activeTab === "snapshots") {
      await refreshSnapshots();
    }
  } catch (error) {
    setMessage("抓拍失败：" + (error instanceof Error ? error.message : "未知错误"));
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
    setMessage("已开始录制。");
  } catch (error) {
    setMessage("开始录制失败：" + (error instanceof Error ? error.message : "未知错误"));
  }
});

recordStopButton.addEventListener("click", async () => {
  recordStopButton.disabled = true;
  try {
    await apiJson("/api/recordings/stop", { method: "POST" });
    await refreshRecordingState();
    await refreshRecordings().catch(() => {});
    setMessage("录制已停止。");
  } catch (error) {
    setMessage("停止录制失败：" + (error instanceof Error ? error.message : "未知错误"));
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
      setMessage("已切换为连续分段录制模式。");
    } else {
      setMessage("已切换为按需录制模式。");
    }
  } catch (error) {
    setMessage("切换录制模式失败：" + (error instanceof Error ? error.message : "未知错误"));
  }
});

recordingsRefreshButton.addEventListener("click", () => {
  refreshRecordings().catch((error) => {
    recordingsInfoEl.textContent = error instanceof Error ? error.message : "刷新失败";
  });
});

snapshotsRefreshButton.addEventListener("click", () => {
  refreshSnapshots().catch((error) => {
    snapshotsGridEl.textContent = error instanceof Error ? error.message : "刷新失败";
  });
});

debugRefreshButton.addEventListener("click", () => {
  refreshDebug().catch((error) => {
    debugStatusEl.textContent = error instanceof Error ? error.message : "刷新失败";
  });
});

controlsRefreshButton.addEventListener("click", () => {
  void refreshCameraControls();
});

controlsResetPtzButton.addEventListener("click", () => {
  void resetPtzControls();
});

for (const button of tabButtons) {
  button.addEventListener("click", () => selectTab(button.dataset.tab));
}

passwordForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  passwordMessageEl.className = "status-message";
  const currentPassword = currentPasswordInput.value;
  const newPassword = newPasswordInput.value;
  const confirmPassword = confirmPasswordInput.value;
  if (!currentPassword) {
    passwordMessageEl.textContent = "请输入当前密码。";
    passwordMessageEl.className = "status-message error";
    return;
  }
  if (newPassword.length < 8) {
    passwordMessageEl.textContent = "新密码至少需要 8 位。";
    passwordMessageEl.className = "status-message error";
    return;
  }
  if (newPassword !== confirmPassword) {
    passwordMessageEl.textContent = "两次输入的新密码不一致。";
    passwordMessageEl.className = "status-message error";
    return;
  }
  passwordSubmitButton.disabled = true;
  try {
    await apiJson("/api/config/password", {
      method: "PUT",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    passwordForm.reset();
    passwordMessageEl.textContent = "密码修改成功，下次登录请使用新密码。";
    passwordMessageEl.className = "status-message success";
  } catch (error) {
    passwordMessageEl.textContent = error instanceof Error ? error.message : "修改密码失败";
    passwordMessageEl.className = "status-message error";
  } finally {
    passwordSubmitButton.disabled = false;
  }
});

settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  settingsMessageEl.className = "status-message";
  const segmentSeconds = Number(segmentSecondsInput.value);
  const maxMb = Number(recordMaxMbInput.value);
  const snapshotQuality = Number(snapshotQualityInput.value);
  if (!Number.isInteger(segmentSeconds) || segmentSeconds < 10 || segmentSeconds > 3600) {
    settingsMessageEl.textContent = "连续录制分段时长需为 10 到 3600 之间的整数。";
    settingsMessageEl.className = "status-message error";
    return;
  }
  if (!Number.isFinite(maxMb) || maxMb < 10) {
    settingsMessageEl.textContent = "录像磁盘配额至少为 10 MB。";
    settingsMessageEl.className = "status-message error";
    return;
  }
  if (!Number.isInteger(snapshotQuality) || snapshotQuality < 1 || snapshotQuality > 100) {
    settingsMessageEl.textContent = "抓拍质量需为 1 到 100 之间的整数。";
    settingsMessageEl.className = "status-message error";
    return;
  }
  settingsSubmitButton.disabled = true;
  settingsMessageEl.textContent = "正在保存配置...";
  try {
    const result = await apiJson("/api/config", {
      method: "PUT",
      body: JSON.stringify({
        video_profile: videoProfileSelect.value,
        audio_enabled: audioEnabledCheckbox.checked,
        record_mode: settingsRecordModeSelect.value,
        record_segment_seconds: segmentSeconds,
        record_max_bytes: Math.round(maxMb * 1024 * 1024),
        snapshot_quality: snapshotQuality,
      }),
    });
    if (result.restarted) {
      settingsMessageEl.textContent = "配置已保存，后端服务正在重启，实时画面将自动重连...";
      settingsMessageEl.className = "status-message success";
      await new Promise((resolve) => window.setTimeout(resolve, 3500));
      state.connecting = false;
      await cleanupPeer();
      await startStream();
      await refreshStreamMeta();
      await refreshRecordingState().catch(() => {});
      settingsMessageEl.textContent = "配置已保存并已应用。";
    } else if (result.restart_error) {
      settingsMessageEl.textContent = "配置已保存，但自动重启后端服务失败：" + result.restart_error;
      settingsMessageEl.className = "status-message error";
    } else {
      settingsMessageEl.textContent = "配置已保存（无变更，无需重启）。";
      settingsMessageEl.className = "status-message success";
    }
  } catch (error) {
    settingsMessageEl.textContent = error instanceof Error ? error.message : "保存配置失败";
    settingsMessageEl.className = "status-message error";
  } finally {
    settingsSubmitButton.disabled = false;
  }
});

await syncUi();
