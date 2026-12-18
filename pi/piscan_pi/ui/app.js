// piScan touch UI — dependency-free ES module.
//
// Talks to the same loopback server that serves this file, so it works
// identically on the Pi touchscreen and on an iPad pointed at it.

const $ = (id) => document.getElementById(id);

const state = {
  health: null,
  sessions: [],      // rows shown for the open project
  allSessions: [],   // every session the Pi has
  projects: [],
  project: null,     // {site_id, name, sessions, ...}
  selected: null,    // folder name
  detail: null,      // {session, verification}
  source: "synthetic",
  busy: false,
  newProject: false, // the dialog is creating a project
  scanType: "exterior", // exterior | interior, for a new project
  capture: null,     // last /captures status
  captureTimer: null,
  warmupSeconds: 60,
  warmup: null,      // { deadline, timer } while the L2 spins up
  pendingScan: null, // capture body waiting for the warmup timer
  warmupTimer: null,
  autoSelectedLive: null,
  frame: null,       // null = whole-session preview, else one revolution
  frameCount: 0,     // frames in the selected session
  posedFrames: 0,
};

// --------------------------------------------------------------------------
// api
// --------------------------------------------------------------------------

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await response.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = { error: text.slice(0, 200) };
  }
  if (!response.ok) {
    throw new Error((payload && payload.error) || `HTTP ${response.status}`);
  }
  return payload;
}

const bytes = (n) => {
  if (!Number.isFinite(n)) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
};

const count = (n) => (Number.isFinite(n) ? n.toLocaleString() : "—");

function elapsed(iso) {
  if (!iso) return "";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "";
  const secs = Math.max(0, (Date.now() - then) / 1000);
  if (secs < 90) return `${Math.round(secs)}s ago`;
  if (secs < 5400) return `${Math.round(secs / 60)}m ago`;
  if (secs < 172800) return `${Math.round(secs / 3600)}h ago`;
  return `${Math.round(secs / 86400)}d ago`;
}

// --------------------------------------------------------------------------
// header
// --------------------------------------------------------------------------

function setStatus(kind, text) {
  const dot = $("statusDot");
  dot.className = `dot ${kind}`;
  $("meta").textContent = text;
}

async function loadHealth() {
  try {
    state.health = await api("/health");
    state.source = state.health.default_source || "synthetic";
    const warmup = Number(state.health.warmup_seconds);
    state.warmupSeconds = Number.isFinite(warmup) && warmup >= 0 ? warmup : 60;
    setStatus("ok", `${bytes(state.health.disk_free_bytes)} free`);
    return true;
  } catch (error) {
    state.health = null;
    setStatus("bad", "offline");
    return false;
  }
}

// --------------------------------------------------------------------------
// session list
// --------------------------------------------------------------------------

function badge(text, kind) {
  const span = document.createElement("span");
  span.className = `badge ${kind}`;
  span.textContent = text;
  return span;
}

function renderSessions() {
  const list = $("sessions");
  list.replaceChildren();
  $("empty").hidden = state.sessions.length > 0;
  $("empty").textContent = state.project
    ? "No scans in this project yet. Tap “New scan”."
    : "No sessions yet. Tap “New scan”.";

  for (const row of state.sessions) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "session";
    button.dataset.folder = row.folder;
    button.setAttribute("aria-current", String(row.folder === state.selected));

    const name = document.createElement("span");
    name.className = "name";
    name.textContent = row.name || row.folder;
    button.append(name);

    const sub = document.createElement("span");
    sub.className = "sub";
    const bits = [];
    if (row.in_progress) bits.push("recording…");
    else {
      if (Number.isFinite(row.points)) bits.push(`${count(row.points)} pts`);
      const when = elapsed(row.created_utc);
      if (when) bits.push(when);
    }
    sub.textContent = bits.join(" · ");
    button.append(sub);

    const tags = document.createElement("span");
    tags.className = "sub";
    if (row.in_progress) tags.append(badge("live", "live"));
    else if (row.verified) tags.append(badge("verified", "ok"));
    else tags.append(badge("unverified", "bad"));
    if (row.source) tags.append(document.createTextNode(" "), badge(row.source, "source"));
    button.append(tags);

    button.addEventListener("click", () => selectSession(row.folder));
    item.append(button);
    list.append(item);
  }
  window.requestAnimationFrame(() => updateScrollButtons("sessions"));
}

function stagingBase(folder) {
  return String(folder || "").replace(/\.\d+\.[0-9a-f]{8}$/, "");
}

async function loadSessions({ quiet = false } = {}) {
  if (state.busy && !quiet) return;
  try {
    const payload = await api("/sessions");
    let rows = payload.sessions || [];

    // A session still being written has no metadata yet, so the listing cannot
    // know its site. The capture does, so the live row joins the open project.
    const live = state.capture;
    if (live && live.state === "recording") {
      rows = rows.map((row) =>
        row.in_progress && stagingBase(row.folder) === live.folder
          ? { ...row, site_id: live.site_id, name: live.name || row.name }
          : row,
      );
    }

    state.allSessions = rows;
    state.sessions = state.project
      ? rows.filter((row) => row.site_id === state.project.site_id)
      : rows;
    let selectLive = null;
    if (live && live.state === "recording" && live.folder) {
      const liveRow = state.sessions.find(
        (row) => row.in_progress && stagingBase(row.folder) === live.folder,
      );
      if (liveRow && state.autoSelectedLive !== live.folder && state.selected !== liveRow.folder) {
        state.autoSelectedLive = live.folder;
        selectLive = liveRow.folder;
      }
    }
    renderSessions();
    if (selectLive) {
      await selectSession(selectLive);
      if (!quiet) await loadHealth();
      return;
    }
    if (!quiet) await loadHealth();
  } catch (error) {
    setStatus("bad", error.message.slice(0, 60));
  }
}

// --------------------------------------------------------------------------
// projects (a project is the set of scans sharing one site_id)
// --------------------------------------------------------------------------

function showChooser() {
  state.project = null;
  state.selected = null;
  $("projectChip").hidden = true;
  $("chooser").hidden = false;
  $("chooserChoices").hidden = false;
  $("projectPicker").hidden = true;
  $("chooserSub").textContent = "Start a new project, or open one you already scanned.";
  if (location.hash) history.replaceState(null, "", location.pathname);
}

async function showProjectPicker() {
  $("chooserChoices").hidden = true;
  $("projectPicker").hidden = false;
  $("chooserSub").textContent = "Opening a project loads its scans.";
  await loadProjects();
}

async function loadProjects() {
  try {
    const payload = await api("/projects");
    state.projects = payload.projects || [];
  } catch (error) {
    state.projects = [];
    setStatus("bad", error.message.slice(0, 60));
  }
  renderProjects();
}

function renderProjects() {
  const list = $("projects");
  list.replaceChildren();
  $("noProjects").hidden = state.projects.length > 0;

  for (const project of state.projects) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "session";
    button.dataset.siteId = project.site_id;

    const name = document.createElement("span");
    name.className = "name";
    name.textContent = project.name || project.site_id.slice(0, 8);
    button.append(name);

    const sub = document.createElement("span");
    sub.className = "sub";
    const bits = [`${project.sessions} scan${project.sessions === 1 ? "" : "s"}`];
    if (project.points) bits.push(`${count(project.points)} pts`);
    const when = elapsed(project.last_utc);
    if (when) bits.push(when);
    sub.textContent = bits.join(" · ");
    button.append(sub);

    button.addEventListener("click", () => openProject(project));
    item.append(button);
    list.append(item);
  }
  window.requestAnimationFrame(() => updateScrollButtons("projects"));
}

async function openProject(project) {
  if (!project) return;
  state.project = project;
  state.allSessions = state.allSessions || [];

  $("chooser").hidden = true;
  $("projectChip").hidden = false;
  $("projectChipName").textContent = project.name || project.site_id.slice(0, 8);
  setStatus("ok", `${bytes(state.health ? state.health.disk_free_bytes : NaN)} free`);

  await loadSessions({ quiet: true });

  const chosen = state.sessions.find((row) => row.verified) || state.sessions[0];
  if (chosen) await selectSession(chosen.folder);
  else $("viewInfo").textContent = "No scans yet";

  history.replaceState(null, "", `#p=${encodeURIComponent(project.site_id)}`);
}

async function openProjectById(siteId) {
  if (!state.projects.length) await loadProjects();
  const project = state.projects.find((item) => item.site_id === siteId);
  if (!project) return false;
  await openProject(project);
  return true;
}

// --------------------------------------------------------------------------
// selection
// --------------------------------------------------------------------------

function hashFolder() {
  const raw = decodeURIComponent(location.hash.replace(/^#/, "")).trim();
  if (!raw || raw.startsWith("p=")) return null;
  return raw;
}

function hashProject() {
  const raw = decodeURIComponent(location.hash.replace(/^#/, "")).trim();
  return raw.startsWith("p=") ? raw.slice(2) : null;
}

async function selectSession(folder) {
  state.selected = folder;
  state.frame = null;
  if (hashFolder() !== folder) {
    history.replaceState(null, "", `#${encodeURIComponent(folder)}`);
  }
  renderSessions();

  try {
    state.detail = await api(`/sessions/${encodeURIComponent(folder)}`);
  } catch (error) {
    $("viewInfo").textContent = error.message;
    return;
  }

  const meta = state.detail.session || {};
  const name = meta.name || folder;
  $("viewInfo").textContent = `${name} — loading points…`;

  const problem = await loadPoints(folder, { frame: state.frame });

  const parts = [name];
  if (meta.source) parts.push(meta.source);
  if (Number.isFinite(meta.point_count)) parts.push(`${count(meta.point_count)} points`);
  const ok = state.detail.verification && state.detail.verification.ok;
  if (problem) parts.push(problem);
  else if (!ok) parts.push("unverified");
  $("viewInfo").textContent = parts.join(" · ");

  updateAddLabel();
}

/** Returns a short human message when there is nothing to draw, else null. */
async function loadPoints(folder, { frame = null } = {}) {
  const query = frame === null ? "" : `&frame=${frame}`;
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 30000);
  let response;
  try {
    response = await fetch(
      `/sessions/${encodeURIComponent(folder)}/points?max=200000${query}`,
      { signal: controller.signal },
    );
  } catch (error) {
    $("viewInfo").textContent =
      error.name === "AbortError"
        ? "preview timed out — the session may be very large"
        : "preview unavailable";
    viewer.setMessage("no preview");
    return "no preview";
  } finally {
    window.clearTimeout(timeout);
  }

  if (!response.ok) {
    const text = await response.text();
    let message = `preview unavailable (HTTP ${response.status})`;
    try {
      message = JSON.parse(text).error || message;
    } catch {
      /* keep the default */
    }
    viewer.setMessage(message);
    return "no preview";
  }

  const loaded = decodePoints(await response.arrayBuffer());
  viewer.setPoints(loaded.positions, loaded.count);
  updatePreviewState(response.headers, frame);
  if (loaded.count === 0) {
    viewer.setMessage("no points in this session");
    return "empty";
  }
  return null;
}

/**
 * Say plainly whether the preview is placed in the world. A session with no
 * poses is every revolution stacked at the origin — that reads as a blob, and
 * the UI should not let that look like a reconstruction.
 */
function updatePreviewState(headers, frame) {
  const posed = headers.get("X-Preview-Posed") === "1";
  const [posedFrames, sampledFrames] = String(headers.get("X-Preview-Frames") || "0/0")
    .split("/")
    .map((value) => Number.parseInt(value, 10) || 0);
  const sessionFrames =
    Number.parseInt(headers.get("X-Session-Frames") || "0", 10) || sampledFrames;

  state.frameCount = sessionFrames;
  state.posedFrames = posedFrames;
  updateFrameControls(frame);

  const element = $("previewState");
  // One frame is one cloud: there is no registration to talk about.
  element.hidden = sessionFrames <= 1;
  element.classList.remove("warn");

  if (frame !== null) {
    element.textContent = `single revolution ${frame + 1} of ${sessionFrames} — raw, sensor frame`;
  } else if (posed) {
    element.textContent = `registered preview · ${posedFrames}/${sampledFrames} frames posed`;
  } else if (posedFrames === 0) {
    element.textContent = "unregistered preview — every scan stacked at the origin";
    element.classList.add("warn");
  } else {
    element.textContent =
      `partially posed (${posedFrames}/${sampledFrames} frames) — stacked`;
    element.classList.add("warn");
  }
}

function updateFrameControls(frame) {
  const total = Number(state.frameCount) || 0;
  const available = total > 1;
  $("frameBar").hidden = !available;
  if (!available) return;
  const atStart = frame === null ? false : frame <= 0;
  const atEnd = frame === null ? false : frame >= total - 1;
  $("frameBack10").disabled = atStart;
  $("frameBack").disabled = atStart;
  $("frameNext").disabled = atEnd;
  $("frameNext10").disabled = atEnd;
  $("frameLabel").textContent =
    frame === null ? "all frames" : `frame ${frame + 1} / ${total}`;
}

function stepFrame(delta) {
  if (!state.selected) return;
  const total = Number(state.frameCount) || 0;
  if (total <= 1) return;
  const max = total - 1;
  let next;
  if (state.frame === null) {
    next = delta > 0 ? Math.min(max, Math.abs(delta) - 1) : Math.max(0, max - (Math.abs(delta) - 1));
  } else {
    next = Math.min(max, Math.max(0, state.frame + delta));
  }
  setFrame(next);
}

function setFrame(frame) {
  state.frame = frame;
  updateFrameControls(frame);
  if (!state.selected) return;
  loadPoints(state.selected, { frame }).catch(() => {});
}

// Big touch rails for the session and project lists (no tiny scrollbar drag needed).
function updateScrollButtons(listId) {
  const list = $(listId);
  if (!list) return;
  const maxScroll = Math.max(0, list.scrollHeight - list.clientHeight);
  for (const button of document.querySelectorAll(
    `.scroll-btn[data-scroll="${listId}"]`,
  )) {
    const dir = Number(button.dataset.dir) || 1;
    button.disabled =
      maxScroll < 4 || (dir < 0 ? list.scrollTop <= 1 : list.scrollTop >= maxScroll - 1);
  }
}

function wireScrollRail(listId) {
  const list = $(listId);
  if (!list) return;
  const buttons = Array.from(
    document.querySelectorAll(`.scroll-btn[data-scroll="${listId}"]`),
  );
  for (const button of buttons) {
    const dir = Number(button.dataset.dir) || 1;
    let holdTimer = null;
    let repeatTimer = null;
    let moved = false;
    const move = () => {
      const step = Math.max(140, Math.round(list.clientHeight * 0.72));
      list.scrollBy({ top: dir * step, behavior: "smooth" });
      moved = true;
    };
    const stopHold = () => {
      if (holdTimer) window.clearTimeout(holdTimer);
      if (repeatTimer) window.clearInterval(repeatTimer);
      holdTimer = null;
      repeatTimer = null;
    };
    button.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      moved = false;
      stopHold();
      move();
      holdTimer = window.setTimeout(() => {
        repeatTimer = window.setInterval(move, 160);
      }, 380);
    });
    button.addEventListener("pointerup", stopHold);
    button.addEventListener("pointercancel", stopHold);
    button.addEventListener("pointerleave", stopHold);
    button.addEventListener("click", (event) => {
      if (moved) {
        event.preventDefault();
        return;
      }
      move();
    });
  }
  list.addEventListener("scroll", () => updateScrollButtons(listId), { passive: true });
  window.addEventListener("resize", () => updateScrollButtons(listId));
  updateScrollButtons(listId);
}

/**
 * Per-axis 1st/99th percentile via a coarse histogram: O(n), no sorting.
 * Returns the header's min/max when there is nothing to measure.
 */
function robustBounds(raw, n, min, max) {
  if (!n) return { min, max };
  const BINS = 512;
  const hist = [new Uint32Array(BINS), new Uint32Array(BINS), new Uint32Array(BINS)];
  const span = [0, 1, 2].map((axis) => Math.max(1e-9, max[axis] - min[axis]));

  for (let i = 0; i < n; i += 1) {
    for (let axis = 0; axis < 3; axis += 1) {
      const t = (raw[i * 3 + axis] - min[axis]) / span[axis];
      const bin = Math.min(BINS - 1, Math.max(0, Math.floor(t * (BINS - 1))));
      hist[axis][bin] += 1;
    }
  }

  const quantile = (axis, q) => {
    const target = n * q;
    let seen = 0;
    for (let bin = 0; bin < BINS; bin += 1) {
      seen += hist[axis][bin];
      if (seen >= target) return min[axis] + (bin / (BINS - 1)) * span[axis];
    }
    return max[axis];
  };

  return {
    min: [quantile(0, 0.01), quantile(1, 0.01), quantile(2, 0.01)],
    max: [quantile(0, 0.99), quantile(1, 0.99), quantile(2, 0.99)],
  };
}

function decodePoints(buffer) {
  const view = new DataView(buffer);
  const magic = new TextDecoder().decode(new Uint8Array(buffer, 0, 8));
  if (magic !== "PSCNPTS1" || buffer.byteLength < 36) {
    return { positions: new Float32Array(0), count: 0 };
  }
  const n = view.getUint32(8, true);
  const min = [view.getFloat32(12, true), view.getFloat32(16, true), view.getFloat32(20, true)];
  const max = [view.getFloat32(24, true), view.getFloat32(28, true), view.getFloat32(32, true)];

  const raw = new Float32Array(buffer, 36, n * 3);
  // Frame on the 1st..99th percentile, not the extremes: one stray return 30 m
  // up would otherwise shrink a whole park scan into a blob.
  const bounds = robustBounds(raw, n, min, max);
  const centre = [0, 1, 2].map((axis) => (bounds.min[axis] + bounds.max[axis]) / 2);
  const extent = Math.max(
    1e-6,
    (bounds.max[0] - bounds.min[0]) / 2,
    (bounds.max[1] - bounds.min[1]) / 2,
    (bounds.max[2] - bounds.min[2]) / 2,
  );

  const positions = new Float32Array(n * 3);
  const scale = 1 / extent;
  for (let i = 0; i < n; i += 1) {
    positions[i * 3] = (raw[i * 3] - centre[0]) * scale;
    positions[i * 3 + 1] = (raw[i * 3 + 1] - centre[1]) * scale;
    positions[i * 3 + 2] = (raw[i * 3 + 2] - centre[2]) * scale;
  }
  return { positions, count: n };
}

// --------------------------------------------------------------------------
// webgl viewer
// --------------------------------------------------------------------------

const VERTEX_SHADER = `
attribute vec3 aPos;
uniform mat4 uMatrix;
uniform float uSize;
varying float vHeight;

void main() {
  gl_Position = uMatrix * vec4(aPos, 1.0);
  gl_PointSize = uSize;
  vHeight = aPos.z;
}
`;

const FRAGMENT_SHADER = `
precision mediump float;
varying float vHeight;

vec3 ramp(float t) {
  vec3 low  = vec3(0.16, 0.28, 0.52);
  vec3 mid  = vec3(0.24, 0.66, 0.56);
  vec3 high = vec3(0.96, 0.76, 0.34);
  t = clamp(t, 0.0, 1.0);
  return t < 0.5 ? mix(low, mid, t * 2.0) : mix(mid, high, (t - 0.5) * 2.0);
}

void main() {
  vec2 offset = gl_PointCoord - vec2(0.5);
  if (dot(offset, offset) > 0.25) discard;
  gl_FragColor = vec4(ramp(vHeight * 0.5 + 0.5), 1.0);
}
`;

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(shader) || "shader failed");
  }
  return shader;
}

function perspective(fovRadians, aspect, near, far) {
  const f = 1 / Math.tan(fovRadians / 2);
  const range = 1 / (near - far);
  return new Float32Array([
    f / aspect, 0, 0, 0,
    0, f, 0, 0,
    0, 0, (near + far) * range, -1,
    0, 0, near * far * range * 2, 0,
  ]);
}

function lookAt(eye, centre, up) {
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
  const norm = (a) => {
    const len = Math.hypot(a[0], a[1], a[2]) || 1;
    return [a[0] / len, a[1] / len, a[2] / len];
  };

  const z = norm(sub(eye, centre));
  const x = norm(cross(up, z));
  const y = cross(z, x);

  return new Float32Array([
    x[0], y[0], z[0], 0,
    x[1], y[1], z[1], 0,
    x[2], y[2], z[2], 0,
    -dot(x, eye), -dot(y, eye), -dot(z, eye), 1,
  ]);
}

function multiply(a, b) {
  const out = new Float32Array(16);
  for (let row = 0; row < 4; row += 1) {
    for (let col = 0; col < 4; col += 1) {
      let sum = 0;
      for (let k = 0; k < 4; k += 1) sum += a[k * 4 + row] * b[col * 4 + k];
      out[col * 4 + row] = sum;
    }
  }
  return out;
}

function createViewer(canvas) {
  const gl = canvas.getContext("webgl", {
    antialias: true,
    alpha: false,
    depth: true,
    preserveDrawingBuffer: false,
  });

  if (!gl) {
    canvas.replaceWith(
      Object.assign(document.createElement("p"), {
        className: "overlay",
        textContent: "WebGL is not available in this browser.",
      }),
    );
    return { setPoints() {}, setMessage() {}, reset() {} };
  }

  const program = gl.createProgram();
  gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX_SHADER));
  gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(gl.getProgramInfoLog(program) || "program failed");
  }
  gl.useProgram(program);

  const aPos = gl.getAttribLocation(program, "aPos");
  const uMatrix = gl.getUniformLocation(program, "uMatrix");
  const uSize = gl.getUniformLocation(program, "uSize");

  const buffer = gl.createBuffer();
  let vertexCount = 0;

  const camera = { yaw: -0.7, pitch: 0.45, dist: 2.4, target: [0, 0, 0] };
  const HOME = { yaw: camera.yaw, pitch: camera.pitch, dist: camera.dist };
  // No practical floor: you can keep zooming into the scan. The tiny epsilon
  // only exists so the projection matrix stays invertible.
  const MIN_DIST = 1e-4;
  const MAX_DIST = 50;
  const FOV = (55 * Math.PI) / 180;
  const clampDist = (value) => Math.min(MAX_DIST, Math.max(MIN_DIST, value));
  let dirty = true;

  const render = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.round(canvas.clientWidth * dpr));
    const height = Math.max(1, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }

    gl.viewport(0, 0, width, height);
    gl.clearColor(0.043, 0.055, 0.075, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    if (vertexCount > 0) {
      const cosP = Math.cos(camera.pitch);
      const target = camera.target;
      const eye = [
        target[0] + camera.dist * cosP * Math.cos(camera.yaw),
        target[1] + camera.dist * cosP * Math.sin(camera.yaw),
        target[2] + camera.dist * Math.sin(camera.pitch),
      ];
      // Near and far scale with the distance, or a close-up would be clipped
      // away the moment the camera gets inside the model.
      const near = Math.max(1e-6, camera.dist * 0.02);
      const far = Math.max(2, camera.dist * 50);
      const projection = perspective(FOV, width / height, near, far);
      const view = lookAt(eye, target, [0, 0, 1]);
      const matrix = multiply(projection, view);

      gl.uniformMatrix4fv(uMatrix, false, matrix);
      gl.uniform1f(uSize, Math.max(1.4, 2.2 * dpr));

      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.POINTS, 0, vertexCount);
    }
  };

  const loop = () => {
    if (dirty) {
      dirty = false;
      render();
    }
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);

  new ResizeObserver(() => {
    dirty = true;
  }).observe(canvas);

  // -- interaction -------------------------------------------------------- //

  const pointers = new Map();
  let gesture = null; // two-finger pan + pinch
  let lastTap = 0;

  const distanceBetween = () => {
    const [a, b] = [...pointers.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };

  const midpoint = () => {
    const [a, b] = [...pointers.values()];
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  };

  /**
   * Move the camera in its own picture plane: one world unit per pixel is set
   * by the distance and the field of view, so a drag tracks the point under
   * the finger at any zoom.
   */
  const panBy = (dxPixels, dyPixels) => {
    const height = Math.max(1, canvas.clientHeight);
    const worldPerPixel = (2 * camera.dist * Math.tan(FOV / 2)) / height;
    const sinY = Math.sin(camera.yaw);
    const cosY = Math.cos(camera.yaw);
    const sinP = Math.sin(camera.pitch);
    const cosP = Math.cos(camera.pitch);
    // Camera basis: right is horizontal, up leans with the pitch.
    const right = [-sinY, cosY, 0];
    const up = [-cosY * sinP, -sinY * sinP, cosP];
    const k = worldPerPixel;
    camera.target[0] += (-dxPixels * right[0] + dyPixels * up[0]) * k;
    camera.target[1] += (-dxPixels * right[1] + dyPixels * up[1]) * k;
    camera.target[2] += (-dxPixels * right[2] + dyPixels * up[2]) * k;
    dirty = true;
  };

  /**
   * Zoom toward whatever is under the cursor: the point on the view plane stays
   * put while the camera moves towards it, so repeated zooming travels through
   * the scan rather than stopping at the centre.
   */
  const zoomAt = (factor, clientX, clientY) => {
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(1, rect.width);
    const height = Math.max(1, rect.height);
    const ndcX = ((clientX - rect.left) / width) * 2 - 1;
    const ndcY = 1 - ((clientY - rect.top) / height) * 2;

    const halfHeight = camera.dist * Math.tan(FOV / 2);
    const halfWidth = halfHeight * (width / height);
    const sinY = Math.sin(camera.yaw);
    const cosY = Math.cos(camera.yaw);
    const sinP = Math.sin(camera.pitch);
    const cosP = Math.cos(camera.pitch);
    const right = [-sinY, cosY, 0];
    const up = [-cosY * sinP, -sinY * sinP, cosP];

    const anchor = [0, 1, 2].map(
      (axis) =>
        camera.target[axis] +
        right[axis] * ndcX * halfWidth +
        up[axis] * ndcY * halfHeight,
    );

    const next = clampDist(camera.dist * factor);
    const applied = next / camera.dist;
    for (let axis = 0; axis < 3; axis += 1) {
      camera.target[axis] = anchor[axis] + (camera.target[axis] - anchor[axis]) * applied;
    }
    camera.dist = next;
    dirty = true;
  };

  const useTouchEvents = "ontouchstart" in window;
  canvas.addEventListener("pointerdown", (event) => {
    if (useTouchEvents && event.pointerType === "touch") return;
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size === 2) {
      gesture = { mid: midpoint(), span: distanceBetween(), dist: camera.dist };
    }
    const now = Date.now();
    if (pointers.size === 1 && now - lastTap < 300) {
      Object.assign(camera, HOME);
      dirty = true;
      lastTap = 0;
    } else {
      lastTap = now;
    }
  });

  const release = (event) => {
    pointers.delete(event.pointerId);
    if (pointers.size < 2) gesture = null;
  };
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);

  canvas.addEventListener("pointermove", (event) => {
    if (useTouchEvents && event.pointerType === "touch") return;
    const previous = pointers.get(event.pointerId);
    if (!previous) return;
    const dx = event.clientX - previous.x;
    const dy = event.clientY - previous.y;
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });

    if (pointers.size >= 2 && gesture) {
      // Two fingers: the midpoint slides the camera, the span zooms it.
      const mid = midpoint();
      panBy(mid.x - gesture.mid.x, mid.y - gesture.mid.y);
      gesture.mid = mid;
      const span = distanceBetween();
      if (span > 1 && gesture.span > 1) {
        const wanted = clampDist(gesture.dist * (gesture.span / span));
        zoomAt(wanted / camera.dist, mid.x, mid.y);
      }
    } else if (pointers.size === 1) {
      if (event.shiftKey || event.button === 1) {
        panBy(dx, dy); // desktop: shift-drag or middle-drag
      } else {
        camera.yaw -= dx * 0.008;
        camera.pitch = Math.min(1.45, Math.max(-1.45, camera.pitch + dy * 0.008));
      }
    } else {
      return;
    }
    dirty = true;
  });

  canvas.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      zoomAt(1 + event.deltaY * 0.0012, event.clientX, event.clientY);
      dirty = true;
    },
    { passive: false },
  );

  // Touch Events path for the Pi touchscreen: all fingers arrive with stable
  // identifiers, so one finger orbits and two fingers slide-pan + pinch-zoom.
  const touchPoints = new Map();
  let touchGesture = null;
  let touchMoved = false;
  let lastTouchTap = 0;
  const touchValues = () => [...touchPoints.values()];
  const touchMid = () => {
    const [a, b] = touchValues();
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  };
  const touchSpan = () => {
    const [a, b] = touchValues();
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  const resetView = () => {
    Object.assign(camera, HOME);
    dirty = true;
  };
  canvas.addEventListener(
    "touchstart",
    (event) => {
      event.preventDefault();
      const changed = Array.from(event.changedTouches || []);
      if (!changed.length) return;
      if (touchPoints.size === 0) {
        touchMoved = false;
        const now = Date.now();
        if (now - lastTouchTap < 300) {
          resetView();
          lastTouchTap = 0;
        } else {
          lastTouchTap = now;
        }
      }
      for (const touch of changed) {
        touchPoints.set(touch.identifier, { x: touch.clientX, y: touch.clientY });
      }
      if (touchPoints.size === 2) {
        touchGesture = {
          mid: touchMid(),
          span: touchSpan(),
          dist: camera.dist,
        };
        lastTouchTap = 0;
      } else if (touchPoints.size > 2) {
        touchGesture = null;
      }
    },
    { passive: false },
  );
  canvas.addEventListener(
    "touchmove",
    (event) => {
      if (!touchPoints.size) return;
      event.preventDefault();
      let dx = 0;
      let dy = 0;
      for (const touch of Array.from(event.changedTouches || [])) {
        const previous = touchPoints.get(touch.identifier);
        if (previous) {
          dx += touch.clientX - previous.x;
          dy += touch.clientY - previous.y;
        }
        touchPoints.set(touch.identifier, { x: touch.clientX, y: touch.clientY });
      }
      if (Math.abs(dx) + Math.abs(dy) > 2) touchMoved = true;
      if (touchPoints.size >= 2 && touchGesture) {
        const mid = touchMid();
        panBy(mid.x - touchGesture.mid.x, mid.y - touchGesture.mid.y);
        touchGesture.mid = mid;
        const span = touchSpan();
        if (span > 1 && touchGesture.span > 1) {
          const wanted = clampDist(touchGesture.dist * (touchGesture.span / span));
          zoomAt(wanted / camera.dist, mid.x, mid.y);
        }
      } else if (touchPoints.size === 1 && (dx || dy)) {
        camera.yaw -= dx * 0.008;
        camera.pitch = Math.min(1.45, Math.max(-1.45, camera.pitch + dy * 0.008));
        dirty = true;
      }
    },
    { passive: false },
  );
  const endTouch = (event) => {
    event.preventDefault();
    for (const touch of Array.from(event.changedTouches || [])) {
      touchPoints.delete(touch.identifier);
    }
    if (touchPoints.size < 2) touchGesture = null;
    if (touchPoints.size === 0 && touchMoved) lastTouchTap = 0;
  };
  canvas.addEventListener("touchend", endTouch, { passive: false });
  canvas.addEventListener("touchcancel", endTouch, { passive: false });

  return {
    setPoints(positions, n) {
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, positions, gl.STATIC_DRAW);
      vertexCount = n;
      dirty = true;
    },
    setMessage(text) {
      vertexCount = 0;
      dirty = true;
    },
    reset() {
      Object.assign(camera, HOME);
      camera.target = [0, 0, 0];
      dirty = true;
    },
    // Read-only view state: used by the UI tests to prove a gesture moved the
    // camera rather than just repainting.
    state() {
      return {
        yaw: camera.yaw,
        pitch: camera.pitch,
        dist: camera.dist,
        target: [...camera.target],
      };
    },
  };
}

const viewer = createViewer($("gl"));
window.__piscanView = () => viewer.state();

// --------------------------------------------------------------------------
// new scan dialog
// --------------------------------------------------------------------------

function openDialog({ newProject = false } = {}) {
  state.newProject = newProject;
  const selected = state.sessions.find((row) => row.folder === state.selected);
  const nameField = $("fName");
  const stamp = new Date().toISOString().slice(0, 16).replace("T", " ");

  $("newTitle").textContent = newProject ? "New project" : "New scan";
  // Only a new project needs the question; a scan inherits its project's type.
  $("typeRow").hidden = !newProject;
  if (newProject) setScanType(state.scanType);
  $("submitScan").textContent = newProject ? "Create" : "Start";

  if (newProject) {
    nameField.value = `Site - ${stamp}`;
  } else if (!nameField.value) {
    const base = (selected && selected.name) || state.project?.name || "Scan";
    nameField.value = `${base} - ${stamp}`;
  }

  updateAddLabel();
  updateSourceHints();
  $("newError").hidden = true;
  $("newDialog").showModal();
  nameField.focus();
  nameField.select();
}

function updateSourceHints() {
  // A live capture is driven by the sensor, so frame/point counts do not apply.
  const live = state.source === "live";
  $("syntheticRow").hidden = live;
  $("newNote").textContent = live
    ? "Live capture from the L2 — recording runs until you tap Stop & save."
    : "Synthetic capture — no sensor is connected, so these points are generated.";
}

function setScanType(type) {
  state.scanType = type;
  for (const button of $("typeRow").querySelectorAll(".seg-btn")) {
    button.setAttribute("aria-pressed", String(button.dataset.type === type));
  }
}

$("typeRow").addEventListener("click", (event) => {
  const button = event.target.closest(".seg-btn");
  if (button) setScanType(button.dataset.type);
});

function updateAddLabel() {
  const checkbox = $("fAdd");
  const selected = state.sessions.find((row) => row.folder === state.selected);
  // Inside a project the site is already known, so the checkbox is noise.
  const canAdd =
    !state.project && Boolean(selected && selected.site_id && !selected.in_progress);
  checkbox.disabled = !canAdd;
  if (!canAdd) checkbox.checked = false;
  $("addRow").hidden = !canAdd;
  if (canAdd) {
    $("addLabel").textContent = `Add to “${selected.name || selected.folder}”`;
  }
}

function stopWarmupTimer() {
  if (state.warmupTimer) {
    window.clearInterval(state.warmupTimer);
    state.warmupTimer = null;
  }
}

function resetWarmupUi() {
  stopWarmupTimer();
  state.warmup = null;
  $("warmupBox").hidden = true;
  $("newNote").hidden = false;
  $("cancelScan").textContent = "Cancel";
  $("submitScan").disabled = false;
}

function updateWarmupText() {
  if (!state.warmup) return;
  const remaining = Math.max(0, Math.ceil((state.warmup.deadline - Date.now()) / 1000));
  state.warmup.remaining = remaining;
  $("warmupText").textContent =
    remaining > 0
      ? `Recording starts in ${remaining}s — leave the scanner still while it reaches speed.`
      : "Spin-up complete — starting recording…";
}

async function startCaptureFromScan(body, creatingProject) {
  const started = await api("/captures", {
    method: "POST",
    body: JSON.stringify(body),
  });
  if ($("newDialog").open) $("newDialog").close();
  state.newProject = false;

  if (creatingProject && started.site_id) {
    // Open the project straight away: it exists the moment its first scan
    // starts, even though /projects only lists finished sessions.
    await openProject({
      site_id: started.site_id,
      name: started.name,
      sessions: 0,
      points: 0,
      last_utc: new Date().toISOString(),
    });
  }

  // Applied last so the header keeps saying "recording".
  applyCapture(started);
  // Pick up the new in-progress session row so its raw cloud preview starts
  // updating automatically while recording.
  loadSessions({ quiet: true }).catch(() => {});
}

async function cancelWarmup() {
  const wasWarming = Boolean(state.warmup);
  state.pendingScan = null;
  resetWarmupUi();
  if ($("newDialog").open) $("newDialog").close();
  if (wasWarming) {
    try {
      await api("/sensor/standby", { method: "POST" });
    } catch {
      /* best effort: the sensor may already be stopped */
    }
  }
  loadHealth();
}

function beginWarmup(pending) {
  state.pendingScan = pending;
  const seconds = Math.max(0, Number(state.warmupSeconds) || 0);
  state.warmup = { deadline: Date.now() + seconds * 1000, remaining: Math.ceil(seconds) };
  $("newError").hidden = true;
  $("newNote").hidden = true;
  $("warmupBox").hidden = false;
  $("cancelScan").textContent = "Cancel spin-up";
  $("submitScan").disabled = true;
  updateWarmupText();
  if (seconds <= 0) {
    finishWarmup();
    return;
  }
  state.warmupTimer = window.setInterval(() => {
    if (!state.warmup) return;
    if (Date.now() >= state.warmup.deadline) finishWarmup();
    else updateWarmupText();
  }, 500);
}

async function finishWarmup() {
  if (!state.warmup || state.warmup.starting) return;
  const pending = state.pendingScan;
  if (!pending) {
    resetWarmupUi();
    return;
  }
  state.warmup.starting = true;
  stopWarmupTimer();
  $("warmupText").textContent = "Spin-up complete — starting recording…";
  try {
    await startCaptureFromScan(pending.body, pending.creatingProject);
    state.pendingScan = null;
    resetWarmupUi();
  } catch (error) {
    state.pendingScan = null;
    resetWarmupUi();
    try {
      await api("/sensor/standby", { method: "POST" });
    } catch {
      /* best effort */
    }
    $("newError").textContent = error.message;
    $("newError").hidden = false;
    loadHealth();
  }
}

async function submitScan(event) {
  event.preventDefault();
  if (state.busy || state.warmup) return;

  const name = $("fName").value.trim();
  if (!name) return;

  const live = state.source === "live";
  const creatingProject = state.newProject;
  const body = {
    name,
    source: state.source === "replay" ? "synthetic" : state.source,
    realtime: true,
  };
  if (!live) {
    body.frames = Number($("fFrames").value) || 1;
    body.points = Number($("fPoints").value) || 100;
  }

  const selected = state.sessions.find((row) => row.folder === state.selected);
  if (state.project) {
    // A scan started inside a project belongs to it, including its type.
    body.site_id = state.project.site_id;
    if (state.project.scan_type) body.scan_type = state.project.scan_type;
    if (selected && selected.session_id) body.link = [selected.session_id];
  } else if ($("fAdd").checked && selected && selected.site_id) {
    body.site_id = selected.site_id;
    if (selected.session_id) body.link = [selected.session_id];
  }

  if (creatingProject) body.scan_type = state.scanType;

  state.busy = true;
  $("submitScan").disabled = true;
  $("newError").hidden = true;
  try {
    if (live) {
      // Wake the sensor first; the countdown delays the actual recorder start.
      await api("/sensor/start", { method: "POST" });
      beginWarmup({ body, creatingProject });
      return;
    }
    await startCaptureFromScan(body, creatingProject);
  } catch (error) {
    $("newError").textContent = error.message;
    $("newError").hidden = false;
  } finally {
    state.busy = false;
    if (!state.warmup) $("submitScan").disabled = false;
  }
}

// --------------------------------------------------------------------------
// live capture (the recording runs server-side; this only watches it)
// --------------------------------------------------------------------------

function applyCapture(status) {
  state.capture = status;
  const running = status && status.state === "recording";
  $("recordingBar").hidden = !running;

  if (running) {
    $("recordingText").textContent =
      `${status.name || "capture"} · ${count(status.frames)} frames · ` +
      `${count(status.points)} pts · ${Math.round(status.elapsed_s)}s` +
      (status.measured_hz ? ` · ${status.measured_hz.toFixed(1)} Hz` : "");
    setStatus("live", "recording");
    if (!state.captureTimer) {
      state.captureTimer = window.setInterval(pollCapture, 1000);
    }
  } else {
    if (state.captureTimer) {
      window.clearInterval(state.captureTimer);
      state.captureTimer = null;
    }
    if (status && status.state === "complete" && status.promoted) {
      setStatus("ok", `saved · ${count(status.frames)} frames`);
    } else if (status && (status.state === "failed" || status.state === "interrupted")) {
      setStatus("error", status.error || status.state);
    }
  }
}

async function pollCapture() {
  try {
    const status = await api("/captures");
    const wasRunning = state.capture && state.capture.state === "recording";
    const wasSource = state.capture && state.capture.source;
    applyCapture(status);
    if (wasRunning && status.state !== "recording") {
      if (wasSource === "live") {
        try {
          await api("/sensor/standby", { method: "POST" });
        } catch {
          /* the stop endpoint normally handles this already */
        }
      }
      await loadSessions({ quiet: true });
      if (status.folder) await selectSession(status.folder);
      loadHealth();
    }
  } catch (error) {
    setStatus("error", error.message);
  }
}

async function stopCapture(discard) {
  const button = discard ? $("abortScan") : $("stopScan");
  const wasLive =
    (state.capture && state.capture.source === "live") || false;
  let standbyFailure = null;
  button.disabled = true;
  try {
    const status = await api(discard ? "/captures/abort" : "/captures/stop", {
      method: "POST",
    });
    // Belt and braces: the stop endpoint normally sends standby already, but
    // the user's only way to quiet the L2 is this button, so never rely on a
    // silent server-side failure leaving the sensor spinning.
    if (wasLive || (status && status.source === "live")) {
      try {
        await api("/sensor/standby", { method: "POST" });
      } catch (standbyError) {
        standbyFailure = `saved, but sensor standby failed: ${standbyError.message}`;
      }
    }
    if (!discard) {
      await loadSessions({ quiet: true });
      if (status.folder) await selectSession(status.folder);
    }
    await loadHealth();
    // Applied last so the outcome is not overwritten by the free-space text.
    applyCapture(status);
    if (standbyFailure) setStatus("error", standbyFailure);
  } catch (error) {
    setStatus("error", error.message);
  } finally {
    button.disabled = false;
  }
}

// --------------------------------------------------------------------------
// boot
// --------------------------------------------------------------------------

$("cancelScan").addEventListener("click", () => {
  if (state.warmup) cancelWarmup();
  else $("newDialog").close();
});
$("newDialog").addEventListener("cancel", (event) => {
  if (state.warmup) {
    event.preventDefault();
    cancelWarmup();
  }
});
$("newForm").addEventListener("submit", submitScan);
$("viewInfo").addEventListener("dblclick", () => viewer.reset());

$("frameBack10").addEventListener("click", () => stepFrame(-10));
$("frameBack").addEventListener("click", () => stepFrame(-1));
$("frameNext").addEventListener("click", () => stepFrame(1));
$("frameNext10").addEventListener("click", () => stepFrame(10));
$("frameAll").addEventListener("click", () => setFrame(null));
wireScrollRail("sessions");
wireScrollRail("projects");
$("newProjectBtn").addEventListener("click", () => {
  if (state.capture && state.capture.state === "recording") {
    setStatus("error", "stop the current capture first");
    return;
  }
  openDialog({ newProject: true });
});
$("openProjectBtn").addEventListener("click", showProjectPicker);
$("backToChoices").addEventListener("click", () => {
  $("projectPicker").hidden = true;
  $("chooserChoices").hidden = false;
  $("chooserSub").textContent = "Start a new project, or open one you already scanned.";
});
$("projectChip").addEventListener("click", showChooser);
$("newScan").addEventListener("click", () => {
  if (state.capture && state.capture.state === "recording") {
    setStatus("error", "stop the current capture first");
    return;
  }
  openDialog();
});
$("stopScan").addEventListener("click", () => stopCapture(false));
$("abortScan").addEventListener("click", () => stopCapture(true));

async function boot() {
  await loadHealth();
  await loadSessions();

  // Pick up a capture that is already running (page reload, second device).
  // A finished one is history, not news, so it is not re-announced.
  try {
    const live = await api("/captures");
    if (live.state === "recording") {
      applyCapture(live);
      await loadSessions({ quiet: true });
    }
  } catch {
    /* the API is older than this UI; recording simply is not shown */
  }

  // A deep link opens straight into its project; otherwise the start screen
  // offers exactly two choices: New project, or Open.
  const folder = hashFolder();
  const siteId = hashProject();

  if (folder) {
    const row = state.allSessions.find((item) => item.folder === folder);
    const opened = row && row.site_id && (await openProjectById(row.site_id));
    if (opened) await selectSession(folder);
    else if (row) {
      state.sessions = state.allSessions;
      await selectSession(folder);
    } else showChooser();
  } else if (siteId) {
    if (!(await openProjectById(siteId))) showChooser();
  } else {
    showChooser();
  }

  setInterval(() => loadSessions({ quiet: true }), 5000);
  let livePreviewBusy = false;
  setInterval(() => {
    const row = state.sessions.find((item) => item.folder === state.selected);
    if (
      row &&
      (row.in_progress || !row.complete_marker) &&
      state.selected &&
      state.frame === null &&
      !livePreviewBusy
    ) {
      livePreviewBusy = true;
      loadPoints(state.selected)
        .catch(() => {})
        .finally(() => {
          livePreviewBusy = false;
        });
    }
  }, 2500);
}

boot();
