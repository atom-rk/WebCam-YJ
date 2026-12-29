import dgram from "node:dgram";
import express from "express";
import session from "express-session";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const ALLOWED_FORWARD_HEADERS = [
  "content-type",
  "content-length",
  "content-range",
  "accept-ranges",
  "content-disposition",
  "cache-control",
];

export function loadConfig(env = process.env) {
  return {
    webHost: env.WEB_HOST || "0.0.0.0",
    webPort: Number(env.WEB_PORT || 3000),
    webPassword: env.WEB_PASSWORD || "",
    webPasswordHash: env.WEB_PASSWORD_HASH || "",
    streamToken: env.STREAM_TOKEN || "",
    pyStreamBase: (env.PY_STREAM_BASE || "http://127.0.0.1:41201").replace(/\/+$/, ""),
    connectRetryWindowMs: Number(env.CONNECT_RETRY_WINDOW_MS || 8000),
    sessionSecret: env.SESSION_SECRET || "",
    loginMaxFailures: Number(env.LOGIN_MAX_FAILURES || 5),
    loginWindowMs: Number(env.LOGIN_WINDOW_MS || 15 * 60 * 1000),
    sessionCookieSecure: env.SESSION_COOKIE_SECURE === "1",
    stunEnabled: env.STUN_ENABLED !== "0",
    stunPort: Number(env.STUN_PORT || 3478),
    dataDir: env.DATA_DIR || "/var/lib/webcam-yj",
    streamProfiles: (env.STREAM_PROFILES || "1920x1080@30:MJPG,1920x1080@25:MJPG,1280x720@30:MJPG,1280x720@25:MJPG,640x480@30:MJPG,640x480@30:YUYV")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
    defaultAudioEnabled: env.AUDIO_ENABLED !== "0",
    defaultRecordMode: env.RECORD_MODE === "continuous" ? "continuous" : "on_demand",
    defaultRecordSegmentSeconds: Number(env.RECORD_SEGMENT_SECONDS || 120),
    defaultRecordMaxBytes: Number(env.RECORD_MAX_BYTES || 5 * 1024 * 1024 * 1024),
    defaultSnapshotQuality: Number(env.SNAPSHOT_QUALITY || 90),
    systemctlPath: env.SYSTEMCTL_PATH || "/usr/bin/systemctl",
    sudoPath: env.SUDO_PATH || "/usr/bin/sudo",
  };
}

export function validateConfig(config) {
  if (!config.sessionSecret) {
    throw new Error("SESSION_SECRET must be set");
  }
  if (!config.streamToken) {
    throw new Error("STREAM_TOKEN must be set");
  }
  if (!config.webPasswordHash && !config.webPassword) {
    throw new Error("WEB_PASSWORD_HASH (or WEB_PASSWORD) must be set");
  }
}

export function hashPassword(password) {
  const salt = crypto.randomBytes(16);
  const derived = crypto.scryptSync(password, salt, 32, {
    N: 16384,
    r: 8,
    p: 1,
    maxmem: 64 * 1024 * 1024,
  });
  return "scrypt:16384:8:1:" + salt.toString("hex") + ":" + derived.toString("hex");
}

function parsePasswordHash(value) {
  const parts = value.split(":");
  if (parts.length !== 6 || parts[0] !== "scrypt") {
    return null;
  }
  const N = Number(parts[1]);
  const r = Number(parts[2]);
  const p = Number(parts[3]);
  if (![N, r, p].every((item) => Number.isInteger(item) && item > 0)) {
    return null;
  }
  const saltHex = parts[4];
  const hashHex = parts[5];
  if (!saltHex || !hashHex) {
    return null;
  }
  try {
    return {
      N,
      r,
      p,
      salt: Buffer.from(saltHex, "hex"),
      hash: Buffer.from(hashHex, "hex"),
    };
  } catch (_error) {
    return null;
  }
}

export function verifyPassword(password, config) {
  if (config.webPasswordHash) {
    const parsed = parsePasswordHash(config.webPasswordHash);
    if (!parsed || parsed.hash.length === 0) {
      return false;
    }
    try {
      const derived = crypto.scryptSync(password, parsed.salt, parsed.hash.length, {
        N: parsed.N,
        r: parsed.r,
        p: parsed.p,
        maxmem: 128 * 1024 * 1024,
      });
      return crypto.timingSafeEqual(derived, parsed.hash);
    } catch (_error) {
      return false;
    }
  }
  if (config.webPassword) {
    const provided = crypto.createHash("sha256").update(password).digest();
    const expected = crypto.createHash("sha256").update(config.webPassword).digest();
    return crypto.timingSafeEqual(provided, expected);
  }
  return false;
}

function securityHeaders(_req, res, next) {
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Frame-Options", "DENY");
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader(
    "Content-Security-Policy",
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
  );
  next();
}

export function createStunServer(port = 3478) {
  const socket = dgram.createSocket({ type: "udp4", reuseAddr: true });
  socket.on("message", (msg, rinfo) => {
    if (msg.length < 20) {
      return;
    }
    const cookie = 0x2112a442;
    if (msg.readUInt16BE(0) !== 0x0001 || msg.readUInt32BE(4) !== cookie) {
      return;
    }
    let ip = rinfo.address;
    if (ip.startsWith("::ffff:")) {
      ip = ip.slice(7);
    }
    const parts = ip.split(".").map(Number);
    if (parts.length !== 4 || parts.some((part) => !Number.isInteger(part) || part < 0 || part > 255)) {
      return;
    }
    const transactionId = msg.subarray(8, 20);
    const xPort = rinfo.port ^ (cookie >>> 16);
    const ipInt = (((parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]) >>> 0) ^ cookie;
    const value = Buffer.alloc(8);
    value.writeUInt16BE(0x0001, 0);
    value.writeUInt16BE(xPort, 2);
    value.writeUInt32BE(ipInt >>> 0, 4);
    const attr = Buffer.alloc(4 + value.length);
    attr.writeUInt16BE(0x0020, 0);
    attr.writeUInt16BE(value.length, 2);
    value.copy(attr, 4);
    const header = Buffer.alloc(20);
    header.writeUInt16BE(0x0101, 0);
    header.writeUInt16BE(attr.length, 2);
    header.writeUInt32BE(cookie, 4);
    transactionId.copy(header, 8);
    socket.send(Buffer.concat([header, attr]), rinfo.port, rinfo.address);
  });
  return new Promise((resolve, reject) => {
    socket.once("error", reject);
    socket.bind(port, "0.0.0.0", () => resolve(socket));
  });
}

function runtimeSettingsPath(config) {
  if (!config.dataDir) {
    return null;
  }
  return path.join(config.dataDir, "settings.json");
}

function readRuntimeSettings(config) {
  const filePath = runtimeSettingsPath(config);
  if (!filePath) {
    return {};
  }
  try {
    const parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (_error) {
    return {};
  }
}

function writeRuntimeSettings(config, data) {
  const filePath = runtimeSettingsPath(config);
  if (!filePath) {
    throw new Error("DATA_DIR is not configured");
  }
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tempPath = filePath + ".tmp." + process.pid + "." + Date.now();
  fs.writeFileSync(tempPath, JSON.stringify(data, null, 2), { mode: 0o600 });
  fs.renameSync(tempPath, filePath);
  try {
    fs.chmodSync(filePath, 0o600);
  } catch (_error) {
    // ignore chmod failure on unusual filesystems
  }
}

function effectivePasswordConfig(config) {
  const runtime = readRuntimeSettings(config);
  if (typeof runtime.admin_password_hash === "string" && runtime.admin_password_hash) {
    return { ...config, webPasswordHash: runtime.admin_password_hash, webPassword: "" };
  }
  return config;
}

function availableProfiles(config) {
  if (Array.isArray(config.streamProfiles) && config.streamProfiles.length > 0) {
    return config.streamProfiles;
  }
  return [
    "1920x1080@30:MJPG",
    "1920x1080@25:MJPG",
    "1280x720@30:MJPG",
    "1280x720@25:MJPG",
    "640x480@30:MJPG",
    "640x480@30:YUYV",
  ];
}

function clampInt(value, fallback, min, max) {
  const num = Number.isFinite(Number(value)) ? Math.trunc(Number(value)) : fallback;
  return Math.min(Math.max(num, min), max);
}

function effectiveSettings(config) {
  const profiles = availableProfiles(config);
  const runtime = readRuntimeSettings(config);
  const videoProfile = profiles.includes(runtime.video_profile) ? runtime.video_profile : profiles[0];
  const audioEnabled = typeof runtime.audio_enabled === "boolean"
    ? runtime.audio_enabled
    : config.defaultAudioEnabled !== false;
  const recordMode = ["on_demand", "continuous"].includes(runtime.record_mode)
    ? runtime.record_mode
    : (config.defaultRecordMode === "continuous" ? "continuous" : "on_demand");
  return {
    video_profile: videoProfile,
    audio_enabled: audioEnabled,
    record_mode: recordMode,
    record_segment_seconds: clampInt(runtime.record_segment_seconds, clampInt(config.defaultRecordSegmentSeconds, 120, 10, 3600), 10, 3600),
    record_max_bytes: clampInt(runtime.record_max_bytes, clampInt(config.defaultRecordMaxBytes, 5 * 1024 * 1024 * 1024, 10 * 1024 * 1024, 1024 * 1024 * 1024 * 1024), 10 * 1024 * 1024, 1024 * 1024 * 1024 * 1024),
    snapshot_quality: clampInt(runtime.snapshot_quality, clampInt(config.defaultSnapshotQuality, 90, 1, 100), 1, 100),
  };
}

function buildIceServers(req, config) {
  if (config.stunEnabled === false || !config.stunPort) {
    return [];
  }
  const hostHeader = req.headers.host || "";
  if (!hostHeader) {
    return [];
  }
  let hostname = hostHeader;
  if (hostHeader.startsWith("[")) {
    const end = hostHeader.indexOf("]");
    if (end > 0) {
      hostname = hostHeader.slice(1, end);
    }
  } else {
    hostname = hostHeader.split(":")[0];
  }
  if (!hostname) {
    return [];
  }
  const urlHost = hostname.includes(":") ? "[" + hostname + "]" : hostname;
  return [{ urls: ["stun:" + urlHost + ":" + config.stunPort] }];
}

export function createApp(config) {
  validateConfig(config);
  const app = express();
  app.disable("x-powered-by");
  app.use(securityHeaders);
  app.use(express.json({ limit: "1mb" }));
  app.use(
    session({
      name: "webcam.sid",
      secret: config.sessionSecret,
      resave: false,
      saveUninitialized: false,
      cookie: {
        httpOnly: true,
        sameSite: "lax",
        secure: config.sessionCookieSecure,
        maxAge: 24 * 60 * 60 * 1000,
      },
    }),
  );

  const failures = new Map();

  function getClientIp(req) {
    return req.ip || req.socket.remoteAddress || "unknown";
  }

  function getFailureEntry(ip) {
    const now = Date.now();
    const entry = failures.get(ip);
    if (!entry) {
      return null;
    }
    if (entry.resetAt <= now) {
      failures.delete(ip);
      return null;
    }
    return entry;
  }

  function isLoginRateLimited(ip) {
    const entry = getFailureEntry(ip);
    return entry !== null && entry.count >= config.loginMaxFailures;
  }

  function recordLoginFailure(ip) {
    const now = Date.now();
    const entry = getFailureEntry(ip);
    if (!entry) {
      failures.set(ip, { count: 1, resetAt: now + config.loginWindowMs });
      return;
    }
    entry.count += 1;
  }

  function clearLoginFailures(ip) {
    failures.delete(ip);
  }

  function requireAuth(req, res, next) {
    if (req.session?.authenticated !== true) {
      return res.status(401).json({ error: "not authenticated" });
    }
    return next();
  }

  app.use(express.static(path.join(__dirname, "public")));

  app.get("/app-config", (req, res) => {
    const authenticated = req.session?.authenticated === true;
    res.json({
      authenticated,
      connectRetryWindowMs: config.connectRetryWindowMs,
      iceServers: buildIceServers(req, config),
    });
  });

  app.post("/login", (req, res) => {
    const ip = getClientIp(req);
    if (isLoginRateLimited(ip)) {
      return res.status(429).json({ error: "Too many login attempts. Try again later." });
    }
    const password = String(req.body?.password || "");
    if (!verifyPassword(password, effectivePasswordConfig(config))) {
      recordLoginFailure(ip);
      return res.status(401).json({ error: "Invalid password" });
    }
    clearLoginFailures(ip);
    req.session.authenticated = true;
    return res.json({
      authenticated: true,
      connectRetryWindowMs: config.connectRetryWindowMs,
      iceServers: buildIceServers(req, config),
    });
  });

  app.post("/logout", (req, res) => {
    req.session.destroy(() => {
      res.json({ ok: true });
    });
  });

  function backendHeaders(extra = {}) {
    return {
      Authorization: "Bearer " + config.streamToken,
      ...extra,
    };
  }

  async function proxyJson(req, res, backendPath, options = {}) {
    const method = options.method || req.method;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const headers = backendHeaders();
      const init = { method, headers, signal: controller.signal };
      if (Object.prototype.hasOwnProperty.call(options, "body") && options.body !== undefined) {
        headers["Content-Type"] = "application/json";
        init.body = JSON.stringify(options.body);
      }
      const upstream = await fetch(config.pyStreamBase + backendPath, init);
      const contentType = upstream.headers.get("content-type") || "application/json";
      const text = await upstream.text();
      res.status(upstream.status);
      res.setHeader("Content-Type", contentType);
      if (text) {
        res.send(text);
      } else {
        res.end();
      }
    } catch (_error) {
      if (!res.headersSent) {
        res.status(502).json({ error: "backend unavailable" });
      } else {
        res.end();
      }
    } finally {
      clearTimeout(timer);
    }
  }

  async function proxyStream(req, res, backendPath) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 60000);
    try {
      const headers = backendHeaders();
      if (req.headers.range) {
        headers.Range = req.headers.range;
      }
      const upstream = await fetch(config.pyStreamBase + backendPath, {
        method: req.method === "HEAD" ? "HEAD" : "GET",
        headers,
        signal: controller.signal,
      });
      if (!upstream.ok && upstream.status !== 206) {
        const contentType = upstream.headers.get("content-type") || "application/json";
        const text = await upstream.text();
        res.status(upstream.status);
        res.setHeader("Content-Type", contentType);
        res.send(text);
        return;
      }
      res.status(upstream.status);
      for (const name of ALLOWED_FORWARD_HEADERS) {
        const value = upstream.headers.get(name);
        if (value) {
          res.setHeader(name, value);
        }
      }
      if (req.method === "HEAD" || !upstream.body) {
        res.end();
        return;
      }
      const stream = Readable.fromWeb(upstream.body);
      stream.on("error", () => {
        res.destroy();
      });
      req.on("close", () => {
        controller.abort();
      });
      stream.pipe(res);
    } catch (_error) {
      if (!res.headersSent) {
        res.status(502).json({ error: "backend unavailable" });
      } else {
        res.end();
      }
    } finally {
      clearTimeout(timer);
    }
  }

  const api = express.Router();
  api.use(requireAuth);

  api.get("/config", (req, res) => {
    res.json({
      settings: effectiveSettings(config),
      available_profiles: availableProfiles(config),
    });
  });

  api.put("/config", async (req, res) => {
    try {
      const body = req.body && typeof req.body === "object" ? req.body : {};
      const current = effectiveSettings(config);
      const profiles = availableProfiles(config);
      const next = {
        video_profile: typeof body.video_profile === "string" ? body.video_profile : current.video_profile,
        audio_enabled: typeof body.audio_enabled === "boolean" ? body.audio_enabled : current.audio_enabled,
        record_mode: typeof body.record_mode === "string" ? body.record_mode : current.record_mode,
        record_segment_seconds: Number(body.record_segment_seconds),
        record_max_bytes: Number(body.record_max_bytes),
        snapshot_quality: Number(body.snapshot_quality),
      };
      if (!profiles.includes(next.video_profile)) {
        return res.status(400).json({ error: "不支持的视频采集配置" });
      }
      if (!["on_demand", "continuous"].includes(next.record_mode)) {
        return res.status(400).json({ error: "录制模式无效" });
      }
      if (!Number.isInteger(next.record_segment_seconds) || next.record_segment_seconds < 10 || next.record_segment_seconds > 3600) {
        return res.status(400).json({ error: "分段时长需为 10 到 3600 之间的整数秒" });
      }
      if (!Number.isInteger(next.record_max_bytes) || next.record_max_bytes < 10 * 1024 * 1024 || next.record_max_bytes > 1024 * 1024 * 1024 * 1024) {
        return res.status(400).json({ error: "录像配额超出允许范围（至少 10MB）" });
      }
      if (!Number.isInteger(next.snapshot_quality) || next.snapshot_quality < 1 || next.snapshot_quality > 100) {
        return res.status(400).json({ error: "抓拍质量需为 1 到 100 之间的整数" });
      }
      const runtime = readRuntimeSettings(config);
      const changed = JSON.stringify({
        video_profile: next.video_profile,
        audio_enabled: next.audio_enabled,
        record_mode: next.record_mode,
        record_segment_seconds: next.record_segment_seconds,
        record_max_bytes: next.record_max_bytes,
        snapshot_quality: next.snapshot_quality,
      }) !== JSON.stringify(current);
      const updated = { ...runtime, ...next };
      writeRuntimeSettings(config, updated);
      let restartError = null;
      let restarted = false;
      if (changed) {
        try {
          if (!config.dataDir) {
            throw new Error("DATA_DIR is not configured");
          }
          const triggerPath = path.join(config.dataDir, "restart-backend.request");
          fs.writeFileSync(triggerPath, String(Date.now()), { mode: 0o600 });
          restarted = true;
          const waitMs = Number(config.restartTimeoutMs || 25000);
          await new Promise((resolve) => setTimeout(resolve, 1200));
          const deadline = Date.now() + waitMs;
          let ready = false;
          while (Date.now() < deadline) {
            try {
              const health = await fetch(config.pyStreamBase + "/healthz", {
                headers: backendHeaders(),
                signal: AbortSignal.timeout(1500),
              });
              if (health.ok) {
                ready = true;
                break;
              }
            } catch (_error) {
              // backend is still restarting
            }
            await new Promise((resolve) => setTimeout(resolve, 300));
          }
          if (!ready) {
            restartError = "后端重启等待超时";
          }
        } catch (error) {
          restartError = error instanceof Error ? error.message : String(error);
        }
      }
      return res.json({
        ok: true,
        settings: effectiveSettings(config),
        restarted,
        restart_error: restartError,
      });
    } catch (error) {
      return res.status(500).json({ error: "保存配置失败：" + (error instanceof Error ? error.message : String(error)) });
    }
  });

  api.put("/config/password", (req, res) => {
    try {
      const body = req.body && typeof req.body === "object" ? req.body : {};
      const currentPassword = String(body.current_password || "");
      const newPassword = String(body.new_password || "");
      if (!verifyPassword(currentPassword, effectivePasswordConfig(config))) {
        return res.status(400).json({ error: "当前密码不正确" });
      }
      if (newPassword.length < 8) {
        return res.status(400).json({ error: "新密码至少需要 8 位" });
      }
      if (newPassword.length > 128) {
        return res.status(400).json({ error: "新密码过长（最多 128 位）" });
      }
      const runtime = readRuntimeSettings(config);
      runtime.admin_password_hash = hashPassword(newPassword);
      writeRuntimeSettings(config, runtime);
      return res.json({ ok: true });
    } catch (error) {
      return res.status(500).json({ error: "修改密码失败：" + (error instanceof Error ? error.message : String(error)) });
    }
  });

  api.get("/healthz", (req, res) => proxyJson(req, res, "/healthz", { method: "GET" }));
  api.get("/stream-meta", (req, res) => proxyJson(req, res, "/api/stream-meta", { method: "GET" }));
  api.post("/webrtc/offer", (req, res) =>
    proxyJson(req, res, "/api/webrtc/offer", { method: "POST", body: req.body }),
  );

  api.get("/recordings", (req, res) => proxyJson(req, res, "/api/recordings", { method: "GET" }));
  api.post("/recordings/start", (req, res) => {
    const body = req.body && typeof req.body.mode === "string" ? { mode: req.body.mode } : undefined;
    return proxyJson(req, res, "/api/recordings/start", { method: "POST", body });
  });
  api.post("/recordings/stop", (req, res) =>
    proxyJson(req, res, "/api/recordings/stop", { method: "POST" }),
  );
  api.post("/recordings/mode", (req, res) =>
    proxyJson(req, res, "/api/recordings/mode", { method: "POST", body: req.body }),
  );
  api.delete("/recordings/:name", (req, res) =>
    proxyJson(req, res, "/api/recordings/" + encodeURIComponent(req.params.name), { method: "DELETE" }),
  );
  api.get("/recordings/:name", (req, res) =>
    proxyStream(req, res, "/api/recordings/" + encodeURIComponent(req.params.name)),
  );
  api.head("/recordings/:name", (req, res) =>
    proxyStream(req, res, "/api/recordings/" + encodeURIComponent(req.params.name)),
  );

  api.get("/snapshots", (req, res) => proxyJson(req, res, "/api/snapshots", { method: "GET" }));
  api.post("/snapshots", (req, res) =>
    proxyJson(req, res, "/api/snapshots", {
      method: "POST",
      body: req.body && typeof req.body.label === "string" ? { label: req.body.label } : {},
    }),
  );
  api.delete("/snapshots/:name", (req, res) =>
    proxyJson(req, res, "/api/snapshots/" + encodeURIComponent(req.params.name), { method: "DELETE" }),
  );
  api.get("/snapshots/:name", (req, res) =>
    proxyStream(req, res, "/api/snapshots/" + encodeURIComponent(req.params.name)),
  );

  api.get("/devices/video", (req, res) =>
    proxyJson(req, res, "/api/devices/video", { method: "GET" }),
  );
  api.get("/devices/audio", (req, res) =>
    proxyJson(req, res, "/api/devices/audio", { method: "GET" }),
  );
  api.get("/camera/controls", (req, res) =>
    proxyJson(req, res, "/api/camera/controls", { method: "GET" }),
  );
  api.put("/camera/controls", (req, res) =>
    proxyJson(req, res, "/api/camera/controls", { method: "PUT", body: req.body }),
  );
  api.get("/debug/status", (req, res) =>
    proxyJson(req, res, "/api/debug/status", { method: "GET" }),
  );

  app.use("/api", api);
  app.use("/api", (_req, res) => {
    res.status(404).json({ error: "not found" });
  });

  app.get("*", (_req, res) => {
    res.sendFile(path.join(__dirname, "public", "index.html"));
  });

  return app;
}

export async function startServer(config = loadConfig()) {
  const app = createApp(config);
  let stunSocket = null;
  if (config.stunEnabled !== false && config.stunPort) {
    try {
      stunSocket = await createStunServer(config.stunPort);
      console.log("STUN server listening on udp 0.0.0.0:" + config.stunPort);
    } catch (error) {
      console.error("failed to start STUN server on udp " + config.stunPort + ": " + (error instanceof Error ? error.message : String(error)));
    }
  }
  return new Promise((resolve, reject) => {
    const server = app.listen(config.webPort, config.webHost, () => {
      console.log("web server listening on http://" + config.webHost + ":" + config.webPort);
      resolve({ app, server, stunSocket });
    });
    server.on("error", (error) => {
      if (stunSocket) {
        stunSocket.close();
      }
      reject(error);
    });
    server.on("close", () => {
      if (stunSocket) {
        stunSocket.close();
      }
    });
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  startServer().catch((error) => {
    console.error("failed to start web server: " + (error instanceof Error ? error.message : String(error)));
    process.exit(1);
  });
}
