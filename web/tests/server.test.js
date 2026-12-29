import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import dgram from "node:dgram";
import { createApp, hashPassword, verifyPassword, loadConfig, createStunServer } from "../server.js";

function startHttp(server) {
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      resolve(address.port);
    });
  });
}

async function makeFixture(overrides = {}) {
  const seen = [];
  const backend = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) {
      chunks.push(chunk);
    }
    const bodyText = Buffer.concat(chunks).toString("utf8");
    seen.push({
      url: req.url,
      method: req.method,
      authorization: req.headers.authorization || null,
      range: req.headers.range || null,
      body: bodyText ? JSON.parse(bodyText) : null,
    });
    if (req.url === "/healthz") {
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify({ status: "ok", viewers: 0 }));
      return;
    }
    if (req.url === "/api/recordings/sample.mp4") {
      const payload = "0123456789";
      if (req.headers.range) {
        res.statusCode = 206;
        res.setHeader("Content-Type", "video/mp4");
        res.setHeader("Content-Range", "bytes 0-3/10");
        res.setHeader("Accept-Ranges", "bytes");
        res.setHeader("Content-Length", "4");
        res.end(payload.slice(0, 4));
      } else {
        res.statusCode = 200;
        res.setHeader("Content-Type", "video/mp4");
        res.setHeader("Accept-Ranges", "bytes");
        res.setHeader("Content-Length", String(payload.length));
        res.end(payload);
      }
      return;
    }
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ echoedUrl: req.url, echoedMethod: req.method }));
  });
  const backendPort = await startHttp(backend);
  const config = {
    webHost: "127.0.0.1",
    webPort: 0,
    webPassword: "",
    webPasswordHash: hashPassword("test-pass"),
    streamToken: "backend-secret-token",
    pyStreamBase: "http://127.0.0.1:" + backendPort,
    connectRetryWindowMs: 1000,
    sessionSecret: "test-session-secret",
    loginMaxFailures: 3,
    loginWindowMs: 60000,
    sessionCookieSecure: false,
    ...overrides,
  };
  const app = createApp(config);
  const webServer = http.createServer(app);
  const webPort = await startHttp(webServer);
  const base = "http://127.0.0.1:" + webPort;

  async function request(path, options = {}, cookie = "") {
    const headers = { ...(options.headers || {}) };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    if (cookie) {
      headers.Cookie = cookie;
    }
    const response = await fetch(base + path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    const setCookies = typeof response.headers.getSetCookie === "function"
      ? response.headers.getSetCookie()
      : [response.headers.get("set-cookie")].filter(Boolean);
    const nextCookie = setCookies.length > 0
      ? setCookies[0].split(";")[0]
      : cookie;
    return { response, cookie: nextCookie };
  }

  async function login(password = "test-pass") {
    return request("/login", { method: "POST", body: { password } });
  }

  async function close() {
    await new Promise((resolve) => webServer.close(resolve));
    await new Promise((resolve) => backend.close(resolve));
  }

  return { base, request, login, close, seen, backend };
}

test("password hash verification and legacy password support", () => {
  const hash = hashPassword("hello-world");
  assert.ok(hash.startsWith("scrypt:"));
  const config = { webPasswordHash: hash, webPassword: "" };
  assert.equal(verifyPassword("hello-world", config), true);
  assert.equal(verifyPassword("wrong", config), false);
  assert.equal(verifyPassword("legacy", { webPasswordHash: "", webPassword: "legacy" }), true);
  assert.equal(verifyPassword("legacy2", { webPasswordHash: "", webPassword: "legacy" }), false);
});

test("app-config does not leak token before login", async () => {
  const f = await makeFixture();
  try {
    const { response } = await f.request("/app-config");
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.authenticated, false);
    assert.equal(body.streamToken, undefined);
    const api = await f.request("/api/healthz");
    assert.equal(api.response.status, 401);
    assert.equal(f.seen.length, 0);
  } finally {
    await f.close();
  }
});

test("login rate limiting blocks after configured failures", async () => {
  const f = await makeFixture();
  try {
    const wrong = await f.login("wrong");
    assert.equal(wrong.response.status, 401);
    const second = await f.login("wrong2");
    assert.equal(second.response.status, 401);
    const third = await f.login("wrong3");
    assert.equal(third.response.status, 401);
    const blocked = await f.login("test-pass");
    assert.equal(blocked.response.status, 429);
  } finally {
    await f.close();
  }
});

test("login, authenticated config and logout", async () => {
  const f = await makeFixture();
  try {
    const ok = await f.login("test-pass");
    assert.equal(ok.response.status, 200);
    assert.ok(ok.cookie.startsWith("webcam.sid="));
    const body = await ok.response.json();
    assert.equal(body.authenticated, true);
    assert.equal(body.streamToken, undefined);
    const configRes = await f.request("/app-config", {}, ok.cookie);
    const configBody = await configRes.response.json();
    assert.equal(configBody.authenticated, true);
    assert.equal(configBody.streamToken, undefined);
    const logout = await f.request("/logout", { method: "POST" }, ok.cookie);
    assert.equal(logout.response.status, 200);
  } finally {
    await f.close();
  }
});

test("authenticated proxy injects bearer token and hides it from responses", async () => {
  const f = await makeFixture();
  try {
    const login = await f.login("test-pass");
    const cookie = login.cookie;
    assert.ok(cookie);
    const health = await f.request("/api/healthz", {}, cookie);
    assert.equal(health.response.status, 200);
    const healthText = await health.response.text();
    assert.equal(healthText.includes("backend-secret-token"), false);
    assert.equal(f.seen[0].authorization, "Bearer backend-secret-token");
    assert.equal(f.seen[0].url, "/healthz");

    const start = await f.request(
      "/api/recordings/start",
      { method: "POST", body: { mode: "continuous" } },
      cookie,
    );
    assert.equal(start.response.status, 200);
    const last = f.seen[f.seen.length - 1];
    assert.equal(last.url, "/api/recordings/start");
    assert.equal(last.method, "POST");
    assert.deepEqual(last.body, { mode: "continuous" });
    assert.equal(last.authorization, "Bearer backend-secret-token");
  } finally {
    await f.close();
  }
});

test("unauthenticated proxy requests are rejected before backend", async () => {
  const f = await makeFixture();
  try {
    const offer = await f.request("/api/webrtc/offer", {
      method: "POST",
      body: { sdp: "x", type: "offer" },
    });
    assert.equal(offer.response.status, 401);
    const start = await f.request("/api/recordings/start", { method: "POST", body: {} });
    assert.equal(start.response.status, 401);
    assert.equal(f.seen.length, 0);
  } finally {
    await f.close();
  }
});

test("recording range proxy preserves 206 headers and body", async () => {
  const f = await makeFixture();
  try {
    const login = await f.login("test-pass");
    const cookie = login.cookie;
    const ranged = await f.request(
      "/api/recordings/sample.mp4",
      { headers: { Range: "bytes=0-3" } },
      cookie,
    );
    assert.equal(ranged.response.status, 206);
    assert.equal(ranged.response.headers.get("content-range"), "bytes 0-3/10");
    assert.equal(ranged.response.headers.get("accept-ranges"), "bytes");
    assert.equal(await ranged.response.text(), "0123");
    const last = f.seen[f.seen.length - 1];
    assert.equal(last.range, "bytes=0-3");
    assert.equal(last.authorization, "Bearer backend-secret-token");
  } finally {
    await f.close();
  }
});

test("unknown api route returns 404 json for authenticated user", async () => {
  const f = await makeFixture();
  try {
    const login = await f.login("test-pass");
    const res = await f.request("/api/unknown", {}, login.cookie);
    assert.equal(res.response.status, 404);
    const body = await res.response.json();
    assert.equal(body.error, "not found");
  } finally {
    await f.close();
  }
});

test("loadConfig reads environment and validates required secrets", () => {
  const config = loadConfig({
    WEB_PORT: "3123",
    WEB_PASSWORD_HASH: "scrypt:16384:8:1:aa:bb",
    STREAM_TOKEN: "tok",
    SESSION_SECRET: "sec",
  });
  assert.equal(config.webPort, 3123);
  assert.equal(config.pyStreamBase, "http://127.0.0.1:41201");
  assert.throws(() => createApp({ ...config, streamToken: "" }), /STREAM_TOKEN/);
  assert.throws(() => createApp({ ...config, sessionSecret: "" }), /SESSION_SECRET/);
  assert.throws(() => createApp({ ...config, webPasswordHash: "" }), /WEB_PASSWORD/);
});


test("app-config advertises STUN server based on request host", async () => {
  const f = await makeFixture({ stunEnabled: true, stunPort: 3478 });
  try {
    const { response } = await f.request("/app-config");
    const body = await response.json();
    assert.ok(Array.isArray(body.iceServers));
    assert.equal(body.iceServers.length, 1);
    assert.deepEqual(body.iceServers[0].urls, ["stun:127.0.0.1:3478"]);
  } finally {
    await f.close();
  }
});

test("stun server responds with XOR-MAPPED-ADDRESS", async () => {
  const socket = await createStunServer(0);
  const port = socket.address().port;
  const client = dgram.createSocket("udp4");
  try {
    await new Promise((resolve) => client.bind(0, "127.0.0.1", resolve));
    const cookie = 0x2112a442;
    const transactionId = Buffer.from("0123456789abcdef01234567", "hex");
    const request = Buffer.alloc(20);
    request.writeUInt16BE(0x0001, 0);
    request.writeUInt16BE(0, 2);
    request.writeUInt32BE(cookie, 4);
    transactionId.copy(request, 8);
    const response = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("stun timeout")), 2000);
      client.once("message", (message) => {
        clearTimeout(timer);
        resolve(message);
      });
      client.send(request, port, "127.0.0.1");
    });
    assert.equal(response.readUInt16BE(0), 0x0101);
    assert.equal(response.readUInt32BE(4), cookie);
    assert.equal(response.subarray(8, 20).toString("hex"), transactionId.toString("hex"));
    assert.equal(response.readUInt16BE(20), 0x0020);
    assert.equal(response.readUInt16BE(24), 0x0001);
    const mappedPort = response.readUInt16BE(26) ^ (cookie >>> 16);
    assert.equal(mappedPort, client.address().port);
    const mappedInt = (response.readUInt32BE(28) ^ cookie) >>> 0;
    const mappedIp = [(mappedInt >>> 24) & 255, (mappedInt >>> 16) & 255, (mappedInt >>> 8) & 255, mappedInt & 255].join(".");
    assert.equal(mappedIp, "127.0.0.1");
  } finally {
    client.close();
    socket.close();
  }
});


test("config endpoints update runtime settings and persist to DATA_DIR", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "webcam-config-test-"));
  const f = await makeFixture({
    dataDir,
    streamProfiles: ["1920x1080@30:MJPG", "1280x720@30:MJPG", "640x480@30:MJPG"],
    defaultRecordMode: "on_demand",
    defaultRecordSegmentSeconds: 120,
    defaultRecordMaxBytes: 5 * 1024 * 1024 * 1024,
    defaultSnapshotQuality: 90,
    defaultAudioEnabled: true,
    sudoPath: "/bin/true",
    systemctlPath: "/bin/true",
    restartTimeoutMs: 50,
  });
  try {
    const login = await f.login("test-pass");
    const cookie = login.cookie;
    const initial = await f.request("/api/config", {}, cookie);
    assert.equal(initial.response.status, 200);
    const initialBody = await initial.response.json();
    assert.equal(initialBody.settings.video_profile, "1920x1080@30:MJPG");
    assert.equal(initialBody.settings.audio_enabled, true);
    assert.equal(initialBody.settings.record_mode, "on_demand");
    assert.deepEqual(initialBody.available_profiles, ["1920x1080@30:MJPG", "1280x720@30:MJPG", "640x480@30:MJPG"]);

    const updated = await f.request(
      "/api/config",
      {
        method: "PUT",
        body: {
          video_profile: "1280x720@30:MJPG",
          audio_enabled: false,
          record_mode: "continuous",
          record_segment_seconds: 60,
          record_max_bytes: 100 * 1024 * 1024,
          snapshot_quality: 75,
        },
      },
      cookie,
    );
    assert.equal(updated.response.status, 200);
    const updatedBody = await updated.response.json();
    assert.equal(updatedBody.ok, true);
    assert.equal(updatedBody.restarted, true);
    assert.equal(updatedBody.settings.video_profile, "1280x720@30:MJPG");
    assert.equal(updatedBody.settings.audio_enabled, false);
    assert.equal(updatedBody.settings.record_mode, "continuous");
    assert.equal(updatedBody.settings.record_segment_seconds, 60);
    assert.equal(updatedBody.settings.record_max_bytes, 100 * 1024 * 1024);
    assert.equal(updatedBody.settings.snapshot_quality, 75);

    const settingsFile = path.join(dataDir, "settings.json");
    assert.equal(fs.existsSync(settingsFile), true);
    assert.equal(fs.statSync(settingsFile).mode & 0o777, 0o600);
    const onDisk = JSON.parse(fs.readFileSync(settingsFile, "utf8"));
    assert.equal(onDisk.video_profile, "1280x720@30:MJPG");
    assert.equal(fs.existsSync(path.join(dataDir, "restart-backend.request")), true);

    const invalid = await f.request(
      "/api/config",
      {
        method: "PUT",
        body: {
          video_profile: "1920x1080@30:MJPG",
          audio_enabled: true,
          record_mode: "on_demand",
          record_segment_seconds: 5,
          record_max_bytes: 100 * 1024 * 1024,
          snapshot_quality: 90,
        },
      },
      cookie,
    );
    assert.equal(invalid.response.status, 400);
    const invalidProfile = await f.request(
      "/api/config",
      {
        method: "PUT",
        body: {
          video_profile: "999x999@99:MJPG",
          audio_enabled: true,
          record_mode: "on_demand",
          record_segment_seconds: 60,
          record_max_bytes: 100 * 1024 * 1024,
          snapshot_quality: 90,
        },
      },
      cookie,
    );
    assert.equal(invalidProfile.response.status, 400);
  } finally {
    await f.close();
  }
});

test("password change persists override and login uses new password", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "webcam-password-test-"));
  const f = await makeFixture({ dataDir, sudoPath: "/bin/true", systemctlPath: "/bin/true" });
  try {
    const login = await f.login("test-pass");
    const cookie = login.cookie;

    const wrongCurrent = await f.request(
      "/api/config/password",
      { method: "PUT", body: { current_password: "wrong", new_password: "new-password-123" } },
      cookie,
    );
    assert.equal(wrongCurrent.response.status, 400);

    const tooShort = await f.request(
      "/api/config/password",
      { method: "PUT", body: { current_password: "test-pass", new_password: "short" } },
      cookie,
    );
    assert.equal(tooShort.response.status, 400);

    const changed = await f.request(
      "/api/config/password",
      { method: "PUT", body: { current_password: "test-pass", new_password: "new-password-123" } },
      cookie,
    );
    assert.equal(changed.response.status, 200);
    assert.equal((await changed.response.json()).ok, true);

    const logout = await f.request("/logout", { method: "POST" }, cookie);
    assert.equal(logout.response.status, 200);

    const oldLogin = await f.login("test-pass");
    assert.equal(oldLogin.response.status, 401);
    const newLogin = await f.login("new-password-123");
    assert.equal(newLogin.response.status, 200);
  } finally {
    await f.close();
  }
});
