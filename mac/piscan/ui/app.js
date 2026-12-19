// piScan Mac web app — read-only project browser + three.js point preview.
// Vanilla ES module, no build step, offline assets served by `piscan serve`.

import { buildScan } from "./scan-view.js";
import * as THREE from "three";
import { GLTFLoader } from "/vendor/loaders/GLTFLoader.js";

const $ = (id) => document.getElementById(id);

const state = {
  health: null,
  projects: [],
  selectedProject: null,
  detail: null,
  selectedSession: null,
  loadingPoints: false,
  viewMode: "cloud", // cloud | model | plan
  planFolder: null,
  planDoc: null,
  interiorPlanFolder: null,
  interiorPlanDoc: null,
  interiorMeasurements: null,
  modelSource: null,
  modelFolder: null,
  modelLayers: new Map(),
  frame: null, // null = all frames, number = one raw revolution
  pointRequest: 0,
  section: { datum: "project", z: null, treeA: null, treeB: null },
  sectionProject: null,
  siteAutoTried: new Set(),
  siteAutoErrors: new Map(),
  liveRefreshFolder: null,
  liveRefreshTimer: null,
  liveRefreshTries: 0,
};

// ---------------------------------------------------------------------------
// small helpers
// ---------------------------------------------------------------------------

function h(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clear(node) {
  node.replaceChildren();
}

function badge(text, kind) {
  return h("span", `badge ${kind || "unset"}`, text);
}

const count = (value) => {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString() : "—";
};

const bytes = (value) => {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = number;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size >= 10 || unit === 0 ? Math.round(size) : size.toFixed(1)} ${units[unit]}`;
};

const INCHES_PER_METRE = 1 / 0.0254;
const FEET_PER_METRE = 1 / 0.3048;

function formatFraction(sixteenths) {
  const divisor = (a, b) => (b === 0 ? a : divisor(b, a % b));
  const common = divisor(sixteenths, 16);
  return `${sixteenths / common}/${16 / common}`;
}

/** Display a stored metric length as feet-inches rounded to 1/16 inch. */
function imperial(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const sign = number < 0 ? "-" : "";
  const totalSixteenths = Math.round(Math.abs(number) * INCHES_PER_METRE * 16);
  if (totalSixteenths === 0) return `0"`;
  const wholeInches = Math.floor(totalSixteenths / 16);
  const remainder = totalSixteenths % 16;
  const fraction = remainder === 0 ? "" : ` ${formatFraction(remainder)}`;
  const feet = Math.floor(wholeInches / 12);
  const inches = wholeInches % 12;
  if (feet === 0) {
    if (inches === 0) return `${sign}${formatFraction(remainder)}"`;
    return `${sign}${inches}${fraction}"`;
  }
  return `${sign}${feet}'-${inches}${fraction}"`;
}

const elapsed = (iso) => {
  if (!iso) return "—";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "—";
  const seconds = Math.max(0, (Date.now() - then) / 1000);
  if (seconds < 90) return `${Math.round(seconds)}s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)}h ago`;
  if (seconds < 2592000) return `${Math.round(seconds / 86400)}d ago`;
  return new Date(then).toLocaleDateString();
};

function typeKind(type) {
  return type === "exterior" || type === "interior" ? type : "unset";
}

function toast(message) {
  const node = h("div", "toast", message);
  document.body.append(node);
  setTimeout(() => node.remove(), 5000);
}

async function api(path) {
  const response = await fetch(path, { cache: "no-store" });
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

// ---------------------------------------------------------------------------
// project list
// ---------------------------------------------------------------------------

function renderProjectList() {
  const list = $("projectList");
  clear(list);
  const needle = $("search").value.trim().toLowerCase();
  const visible = state.projects.filter((project) => {
    if (!needle) return true;
    return `${project.site_name} ${project.folder} ${project.scan_type || ""}`
      .toLowerCase()
      .includes(needle);
  });
  $("projectCount").textContent = String(state.projects.length);
  $("noProjects").hidden = state.projects.length > 0;
  window.requestAnimationFrame(() => updateTouchScrollButtons("projectList"));
  if (state.projects.length > 0 && visible.length === 0) {
    list.append(h("p", "empty", "No projects match the filter."));
    return;
  }

  for (const project of visible) {
    const button = h("button", "project-item");
    button.type = "button";
    button.setAttribute("role", "listitem");
    button.dataset.folder = project.folder;
    if (project.folder === state.selectedProject) button.classList.add("active");

    const row1 = h("div", "row1");
    row1.append(h("span", "name", project.site_name));
    row1.append(badge(project.scan_type || "unset", typeKind(project.scan_type)));
    button.append(row1);

    const sub = h("div", "sub");
    const bits = [
      `${project.sessions.length} scan${project.sessions.length === 1 ? "" : "s"}`,
      project.site ? "site model" : "no site model",
      `${project.inbox.length} inbox`,
      `${project.exports.length} export${project.exports.length === 1 ? "" : "s"}`,
    ];
    for (const bit of bits) sub.append(h("span", "", bit));
    button.append(sub);

    button.addEventListener("click", () => selectProject(project.folder));
    list.append(button);
  }
  window.requestAnimationFrame(() => updateTouchScrollButtons("projectList"));
}

async function loadProjects({ preserve = false } = {}) {
  try {
    const payload = await api("/api/projects");
    state.projects = payload.projects || [];
    renderProjectList();
  } catch (error) {
    toast(`cannot load projects: ${error.message}`);
    state.projects = [];
    renderProjectList();
  }
  if (preserve && state.selectedProject) {
    await openProject(state.selectedProject);
  }
}

async function loadHealth() {
  try {
    const health = await api("/api/health");
    state.health = health;
    $("healthDot").className = "dot ok";
    $("dataRoot").textContent = health.data_root;
    $("dataRoot").title = health.data_root;
    if (health.read_only) {
      document.body.classList.add("read-only");
      const tag = document.querySelector(".brand .tag");
      if (tag) tag.textContent = "Pi mirror · read-only";
    }
    const localHost = ["127.0.0.1", "localhost", "::1", ""].includes(location.hostname);
    const kioskLocal = Boolean(health.kiosk) && localHost;
    const dock = $("kioskDock");
    if (dock) {
      dock.hidden = !kioskLocal;
      if (kioskLocal) {
        const capture = $("kioskCapture");
        capture.dataset.url = health.capture_url || "";
        capture.hidden = !health.capture_url;
        syncKioskButtons();
      } else {
        const overlay = $("captureOverlay");
        if (overlay) overlay.hidden = true;
      }
    }
  } catch (error) {
    state.health = null;
    $("healthDot").className = "dot bad";
    $("dataRoot").textContent = "server offline";
  }
}

function syncKioskButtons() {
  const overlay = $("captureOverlay");
  const open = Boolean(overlay && !overlay.hidden);
  const capture = $("kioskCapture");
  const studio = $("kioskStudio");
  if (capture) capture.hidden = open || !capture.dataset.url;
  if (studio) studio.hidden = !open;
}

function setCaptureOverlay(open) {
  const overlay = $("captureOverlay");
  const frame = $("captureFrame");
  const capture = $("kioskCapture");
  if (!overlay || !frame || !capture) return;
  if (open) {
    const url = capture.dataset.url;
    if (!url) return;
    if (!frame.getAttribute("src")) frame.src = url;
    overlay.hidden = false;
  } else {
    overlay.hidden = true;
  }
  syncKioskButtons();
}

function updateTouchScrollButtons(listId) {
  const list = $(listId);
  if (!list) return;
  const maxScroll = Math.max(0, list.scrollHeight - list.clientHeight);
  for (const button of document.querySelectorAll(
    `.touch-scroll-btn[data-scroll="${listId}"]`,
  )) {
    const dir = Number(button.dataset.dir) || 1;
    button.disabled =
      maxScroll < 4 || (dir < 0 ? list.scrollTop <= 1 : list.scrollTop >= maxScroll - 1);
  }
}

function wireTouchScrollRail(listId) {
  const list = $(listId);
  if (!list) return;
  for (const button of document.querySelectorAll(
    `.touch-scroll-btn[data-scroll="${listId}"]`,
  )) {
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
      if (moved) event.preventDefault();
      else move();
    });
  }
  list.addEventListener("scroll", () => updateTouchScrollButtons(listId), { passive: true });
  window.addEventListener("resize", () => updateTouchScrollButtons(listId));
  updateTouchScrollButtons(listId);
}

async function showDesktop() {
  const button = $("kioskDesktop");
  if (!button) return;
  button.disabled = true;
  try {
    const response = await fetch("/api/kiosk/desktop", { method: "POST" });
    const text = await response.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = null;
    }
    if (!response.ok) {
      throw new Error((payload && payload.error) || `HTTP ${response.status}`);
    }
    button.textContent = "Closing…";
  } catch (error) {
    toast(`cannot show desktop: ${error.message}`);
    button.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// project detail
// ---------------------------------------------------------------------------

function writeHash() {
  if (!state.selectedProject) {
    history.replaceState(null, "", location.pathname);
    return;
  }
  const suffix =
    state.viewMode === "plan"
      ? "&view=plan"
      : state.viewMode === "model"
        ? "&view=model"
        : "";
  history.replaceState(
    null,
    "",
    `#p=${encodeURIComponent(state.selectedProject)}${suffix}`,
  );
}

function selectProject(folder) {
  if (!folder) return;
  state.selectedProject = folder;
  writeHash();
  renderProjectList();
  openProject(folder);
}

async function openProject(folder) {
  cancelModel();
  state.pointRequest += 1;
  if (state.detail?.folder !== folder) {
    state.selectedSession = null;
    state.frame = null;
    state.modelSource = null;
  }
  state.selectedProject = folder;
  state.planFolder = null;
  state.planDoc = null;
  state.interiorPlanFolder = null;
  state.interiorPlanDoc = null;
  state.interiorMeasurements = null;
  state.modelFolder = null;
  if (state.liveRefreshTimer) {
    clearTimeout(state.liveRefreshTimer);
    state.liveRefreshTimer = null;
  }
  state.liveRefreshFolder = null;
  state.liveRefreshTries = 0;
  $("welcome").hidden = true;
  $("projectView").hidden = false;
  try {
    const result = await api(`/api/projects/${encodeURIComponent(folder)}`);
    if (state.selectedProject !== folder) return;
    state.detail = result;
  } catch (error) {
    toast(`cannot open project: ${error.message}`);
    return;
  }
  renderProject(state.detail);
  if (state.viewMode === "plan") {
    await loadPlan(state.detail);
    return;
  }
  if (state.viewMode === "model") {
    await loadModel(state.detail);
    return;
  }
  const first =
    registeredMaps(state.detail)[0] ||
    state.detail.sessions.find((session) => session.has_preview && session.map_source) ||
    state.detail.sessions.find((session) => session.has_preview) ||
    state.detail.sessions[0];
  if (first) {
    await selectSession(first);
  } else {
    state.selectedSession = null;
    viewer.setMessage("No session points to preview.");
    viewer.setEmpty();
    $("viewInfo").textContent = "No sessions in this project yet.";
  }
}

function statBlock(label, value) {
  const wrap = h("div", "head-stat");
  wrap.append(h("strong", "", value));
  wrap.append(h("span", "", label));
  return wrap;
}

function renderProject(project) {
  $("projectName").textContent = project.site_name;
  const type = $("projectType");
  type.className = `badge ${typeKind(project.scan_type)}`;
  type.textContent = project.scan_type || "unset";
  $("projectFolder").textContent = project.folder;
  $("projectRevision").textContent = `revision ${project.revision ?? "—"}`;

  const stats = $("headStats");
  clear(stats);
  stats.append(
    statBlock("sessions", count(project.sessions.length)),
    statBlock("site model", project.site ? "yes" : "no"),
    statBlock("inbox", count(project.inbox.length)),
    statBlock("exports", count(project.exports.length)),
  );

  renderSessions(project);
  renderCaptures(project);
  renderSite(project);
  renderInbox(project);
  renderExports(project);
}

function renderSessions(project) {
  const body = $("sessionsBody");
  clear(body);
  $("sessionsCount").textContent = String(project.sessions.length);
  $("noSessions").hidden = project.sessions.length > 0;
  for (const session of project.sessions) {
    const row = h("tr");
    if (state.selectedSession === session.folder) row.style.background = "#131f30";

    const nameCell = h("td");
    nameCell.append(h("div", "session-name", session.name));
    nameCell.append(h("div", "session-folder", session.folder));
    const bits = [];
    if (session.point_frame === "sensor" && !session.map_source) {
      bits.push("sensor-frame frames");
    }
    if (session.map_source === "merged-registered") {
      const placed = session.merged_scan_count || 0;
      const total = session.merged_source_count || placed;
      bits.push(placed && total && placed !== total ? `merged ${placed}/${total} scans` : `merged ${placed || "multiple"} scans`);
    } else if (session.map_source) {
      bits.push(`map: ${session.map_source}`);
    }
    if (session.raw_bytes) bits.push(bytes(session.raw_bytes));
    if (bits.length) nameCell.append(h("div", "cell-sub", bits.join(" · ")));
    row.append(nameCell);

    const typeCell = h("td");
    const sessionType = session.scan_type || project.scan_type;
    typeCell.append(badge(sessionType || "unset", typeKind(sessionType)));
    const sourceBits = [session.source || "unknown"];
    if (session.map_source === "merged-registered") sourceBits.push("merged map");
    else if (session.map_source) sourceBits.push("registered map");
    if (!session.scan_type && project.scan_type) sourceBits.push("type from project");
    typeCell.append(h("div", "cell-sub", sourceBits.join(" · ")));
    row.append(typeCell);

    const pointsCell = h("td", "num", count(session.point_count));
    row.append(pointsCell);
    row.append(h("td", "num", count(session.frame_count)));

    const createdCell = h("td");
    createdCell.append(h("div", "", elapsed(session.created_utc)));
    createdCell.append(h("div", "cell-sub", session.status || ""));
    row.append(createdCell);

    const actionCell = h("td");
    const button = h("button", "primary", "View points");
    button.type = "button";
    button.disabled = !session.has_preview;
    if (!session.has_preview) button.title = "No raw/frames.bin preview payload";
    button.addEventListener("click", async () => {
      if (state.selectedSession !== session.folder) state.frame = null;
      state.modelSource = null;
      state.selectedSession = session.folder;
      if (state.viewMode === "cloud") await selectSession(session);
      else await setViewMode("cloud");
    });
    actionCell.append(button);
    row.append(actionCell);
    body.append(row);
  }
}

function renderSiteFitForm(body, project, site) {
  if (project.scan_type === "interior") return;
  if (project.model && project.model.scene) return;
  if (!site && !(project.sessions || []).length) return;
  const fitting = (site && site.fitting) || {};
  const defaults = {
    maxTrunks: Number.isFinite(Number(fitting.max_trunks))
      ? Number(fitting.max_trunks)
      : 60,
    maxEccentricity: Number.isFinite(Number(fitting.max_eccentricity))
      ? Number(fitting.max_eccentricity)
      : 2.0,
    maxHeight: Number.isFinite(Number(fitting.max_height_m))
      ? Number(fitting.max_height_m)
      : 30.0,
    maxBaseRadius: Number.isFinite(Number(fitting.max_base_radius_m))
      ? Number(fitting.max_base_radius_m)
      : 2.0,
    grid: Number.isFinite(Number(site?.ground?.grid_m))
      ? Number(site.ground.grid_m)
      : 1.0,
    trim: Number.isFinite(Number(fitting.trim))
      ? Number(fitting.trim)
      : 0.999,
    platformHeight:
      site && Number.isFinite(Number(fitting.platform_height_m))
        ? Number(fitting.platform_height_m)
        : null,
    canopyMin: Number.isFinite(Number(fitting.canopy_min_m))
      ? Number(fitting.canopy_min_m)
      : 1.0,
    includeCanopy:
      typeof fitting.include_canopy === "boolean"
        ? fitting.include_canopy
        : true,
    includePlanes:
      typeof fitting.include_planes === "boolean"
        ? fitting.include_planes
        : true,
    groundMethod:
      fitting.ground_method === "lowest" ? "lowest" : "csf",
  };

  const section = h("div", "site-section site-fit-section");
  section.append(h("h4", "", "Redwood fitting & site build"));

  const form = h("form", "site-form");
  form.noValidate = true;
  const grid = h("div", "site-fields");

  const addField = (labelText, input, options = {}) => {
    const label = h("label", "site-field");
    label.append(h("span", "", labelText), input);
    if (options.hint) label.append(h("small", "", options.hint));
    grid.append(label);
    return input;
  };
  const numberInput = (value, attrs = {}) => {
    const input = document.createElement("input");
    input.type = "number";
    input.value = String(value);
    if (attrs.min !== undefined) input.min = String(attrs.min);
    if (attrs.max !== undefined) input.max = String(attrs.max);
    if (attrs.step !== undefined) input.step = String(attrs.step);
    return input;
  };
  const imperialInput = (metres, placeholder = "") => {
    const input = document.createElement("input");
    input.type = "text";
    input.className = "mono";
    input.value = Number.isFinite(metres) ? imperial(metres) : "";
    input.placeholder = placeholder;
    return input;
  };
  const checkbox = (checked) => {
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = Boolean(checked);
    return input;
  };

  const maxTrunks = addField(
    "Max trunks",
    numberInput(defaults.maxTrunks, { min: 1, max: 500, step: 1 }),
  );
  const maxEccentricity = addField(
    "Max eccentricity",
    numberInput(defaults.maxEccentricity, { min: 0.05, max: 50, step: 0.05 }),
    { hint: "Rejects foliage/partial candidates" },
  );
  const maxHeight = addField(
    "Max height (ft-in)",
    imperialInput(defaults.maxHeight),
  );
  const maxBaseRadius = addField(
    "Max base radius (ft-in)",
    imperialInput(defaults.maxBaseRadius),
  );
  const fitGrid = addField(
    "Ground grid cell (ft-in)",
    imperialInput(defaults.grid),
  );
  const platformHeight = addField(
    "Platform height (ft-in)",
    imperialInput(defaults.platformHeight, "not set (measured only)"),
    { hint: "Empty: measured slices only" },
  );
  const canopyMin = addField(
    "Canopy min height (ft-in)",
    imperialInput(defaults.canopyMin),
  );
  const trim = addField(
    "Trim quantile",
    numberInput(defaults.trim, { min: 0.5, max: 1, step: 0.001 }),
  );

  const groundMethod = document.createElement("select");
  for (const value of ["csf", "lowest"]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value === "csf" ? "CSF" : "lowest";
    groundMethod.append(option);
  }
  groundMethod.value = defaults.groundMethod;
  addField("Ground method", groundMethod);

  const includeCanopy = checkbox(defaults.includeCanopy);
  const includePlanes = checkbox(defaults.includePlanes);
  const checks = h("div", "site-checks");
  const canopyLabel = h("label", "check-inline");
  canopyLabel.append(includeCanopy, document.createTextNode("Include canopy"));
  const planesLabel = h("label", "check-inline");
  planesLabel.append(includePlanes, document.createTextNode("Include structures/planes"));
  checks.append(canopyLabel, planesLabel);
  grid.append(checks);
  form.append(grid);

  const actions = h("div", "site-form-actions");
  const button = h("button", "primary", site ? "Refit site" : "Build site");
  button.type = "submit";
  const status = h("span", "meta site-fit-status", "");
  actions.append(button, status);
  form.append(actions);

  const distanceLabel = { csf: "CSF", lowest: "lowest" };
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    status.classList.remove("error");
    const fail = (message) => {
      status.textContent = message;
      status.classList.add("error");
      toast(message);
    };
    const parseLength = (input, name, { allowEmpty = false } = {}) => {
      const text = input.value.trim();
      if (!text) {
        if (allowEmpty) return null;
        throw new Error(`${name} is required`);
      }
      const value = parseImperial(text);
      if (!Number.isFinite(value) || value <= 0) {
        throw new Error(`${name} must be a positive feet-inches value`);
      }
      return value;
    };
    let payload;
    try {
      const trunks = Number(maxTrunks.value);
      if (!Number.isInteger(trunks) || trunks < 1 || trunks > 500) {
        throw new Error("Max trunks must be an integer between 1 and 500");
      }
      const eccentricity = Number(maxEccentricity.value);
      if (!Number.isFinite(eccentricity) || eccentricity <= 0 || eccentricity > 50) {
        throw new Error("Max eccentricity must be between 0 and 50");
      }
      const trimValue = Number(trim.value);
      if (!Number.isFinite(trimValue) || trimValue <= 0 || trimValue > 1) {
        throw new Error("Trim quantile must be between 0 and 1");
      }
      payload = {
        max_trunks: trunks,
        max_eccentricity: eccentricity,
        max_height: parseLength(maxHeight, "Max height"),
        max_base_radius: parseLength(maxBaseRadius, "Max base radius"),
        grid: parseLength(fitGrid, "Ground grid cell"),
        platform_height: parseLength(platformHeight, "Platform height", {
          allowEmpty: true,
        }),
        canopy_min: parseLength(canopyMin, "Canopy min height"),
        trim: trimValue,
        include_canopy: includeCanopy.checked,
        include_planes: includePlanes.checked,
        ground_method: groundMethod.value,
      };
    } catch (error) {
      fail(error.message);
      return;
    }
    button.disabled = true;
    const originalLabel = button.textContent;
    button.textContent = "Fitting…";
    status.textContent = `building with ${distanceLabel[payload.ground_method]} ground…`;
    try {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(project.folder)}/site/build`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
      );
      const text = await response.text();
      let result = null;
      try {
        result = text ? JSON.parse(text) : null;
      } catch {
        result = { error: text.slice(0, 200) };
      }
      if (!response.ok) {
        throw new Error((result && result.error) || `HTTP ${response.status}`);
      }
      const trees = Number(result.site?.tree_count ?? 0);
      toast(
        `Site rebuilt: ${trees} tree${trees === 1 ? "" : "s"} from ${result.session?.split("--")[0] || "session"}${result.skp ? " — SKP updated" : ""}.`,
      );
      await refreshDetailCards();
      if (state.viewMode === "plan") await loadPlan(state.detail);
      else if (state.viewMode === "model") await loadModel(state.detail);
    } catch (error) {
      fail(`site build failed: ${error.message}`);
      button.disabled = false;
      button.textContent = originalLabel;
    }
  });

  section.append(form);
  body.append(section);
}

function scheduleLiveRefresh(project) {
  if (state.liveRefreshFolder !== project.folder) {
    if (state.liveRefreshTimer) clearTimeout(state.liveRefreshTimer);
    state.liveRefreshTimer = null;
    state.liveRefreshFolder = project.folder;
    state.liveRefreshTries = 0;
  }
  state.liveRefreshTries += 1;
  if (state.liveRefreshTimer || state.liveRefreshTries > 36) return;
  state.liveRefreshTimer = window.setTimeout(async () => {
    state.liveRefreshTimer = null;
    if (!state.detail || state.detail.folder !== project.folder) return;
    try {
      const updated = await api(
        `/api/projects/${encodeURIComponent(project.folder)}`,
      );
      if (!state.detail || state.detail.folder !== project.folder) return;
      state.detail = updated;
      renderProject(updated);
      if (state.viewMode === "plan") {
        if (updated.site) await loadPlan(updated);
        else if (updated.model && updated.model.scene) await loadInteriorPlan(updated);
      } else if (state.viewMode === "model" && (updated.site || updated.model?.scene)) {
        await loadModel(updated);
      }
    } catch {
      // keep polling while the page stays open
    }
  }, 4000);
}

async function autoBuildMissingSite(project) {
  if (state.health && state.health.read_only) return;
  try {
    const response = await fetch(
      `/api/projects/${encodeURIComponent(project.folder)}/site/build`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      },
    );
    const text = await response.text();
    let result = null;
    try {
      result = text ? JSON.parse(text) : null;
    } catch {
      result = { error: text.slice(0, 200) };
    }
    if (!response.ok) {
      throw new Error((result && result.error) || `HTTP ${response.status}`);
    }
    const trees = Number(result.site?.tree_count ?? 0);
    const skpText = result.skp
      ? "SKP exported"
      : `SKP skipped${result.skp_error ? `: ${result.skp_error}` : ""}`;
    toast(
      `Site model generated: ${trees} tree${trees === 1 ? "" : "s"} — 3D model, 2D plan and ${skpText}.`,
    );
    if (!state.detail || state.detail.folder !== project.folder) return;
    await refreshDetailCards();
    if (state.viewMode === "plan") await loadPlan(state.detail);
    else if (state.viewMode === "model" && !state.modelFolder) await loadModel(state.detail);
  } catch (error) {
    state.siteAutoErrors.set(project.folder, error.message);
    toast(`automatic site build failed: ${error.message}`);
    if (state.detail && state.detail.folder === project.folder) {
      renderSite(state.detail);
    }
  }
}

function renderSite(project) {
  const body = $("siteBody");
  clear(body);
  const site = project.site;
  const badgeNode = $("siteBadge");
  if (!site) {
    badgeNode.textContent = "none";
    const interiorModel = project.model && project.model.scene;
    const sessions = project.sessions || [];
    const hasRegisteredMap = sessions.some((session) => session.map_source);
    const livePending =
      !interiorModel &&
      !hasRegisteredMap &&
      sessions.some((session) => session.point_frame === "sensor");
    if (livePending) {
      const registration = project.live_registration;
      if (registration && registration.status === "failed") {
        body.append(
          h(
            "p",
            "empty",
            `Live Point-LIO registration failed: ${registration.error || "see the Mac watcher log"}. The raw capture is preserved; retry with piscan lio reconstruct.`,
          ),
        );
        return;
      }
      const message =
        state.liveRefreshTries > 36
          ? "Live scan received — Point-LIO registration is still running or failed. Check the Mac watcher log, then reload."
          : "Live scan received — registering the map with Point-LIO on the Mac… this view refreshes when it finishes.";
      body.append(h("p", "empty", message));
      scheduleLiveRefresh(project);
      return;
    }
    if (state.health && state.health.read_only) {
      body.append(
        h(
          "p",
          "empty",
          "No site model in this Pi mirror yet. Build or refit it on the Mac; the published snapshot will update here.",
        ),
      );
      return;
    }
    const canAutoBuild =
      !interiorModel &&
      project.scan_type !== "interior" &&
      sessions.length > 0;
    if (canAutoBuild) {
      const autoError = state.siteAutoErrors.get(project.folder);
      const message = autoError
        ? `No site.json yet. Automatic site build failed: ${autoError}. Retry with the fitting controls below.`
        : "No site.json yet. Generating 3D model and 2D plan from the capture…";
      body.append(h("p", "empty", message));
      renderSiteFitForm(body, project, null);
      if (!autoError && !state.siteAutoTried.has(project.folder)) {
        state.siteAutoTried.add(project.folder);
        autoBuildMissingSite(project);
      }
      return;
    }
    let message;
    if (interiorModel) {
      message =
        "Interior project — canonical geometry lives in model/scene.json; see Captures and the 3D model tab.";
    } else if (project.scan_type === "interior") {
      message =
        "Interior scan without a canonical model yet. L2 interior plane/wall reconstruction is not built; HouseCapture bundles import into model/scene.json. The point-cloud tab still shows the recorded session.";
    } else if (!(project.sessions || []).length) {
      message = "No site.json yet. This project has no imported scans to fit.";
    } else {
      message =
        "No site.json yet. Set redwood fitting parameters below to build the exterior site model.";
    }
    body.append(h("p", "empty", message));
    renderSiteFitForm(body, project, null);
    return;
  }
  if (site.error) {
    badgeNode.textContent = "error";
    body.append(h("p", "empty", site.error));
    return;
  }
  badgeNode.textContent = `v${site.schema_version ?? "?"} · imperial`;

  const groundSection = h("div", "site-section");
  groundSection.append(h("h4", "", "Ground & canopy"));
  const grid = h("div", "kv-grid");
  const addKv = (value, label) => {
    const node = h("div", "kv");
    node.append(h("strong", "", value));
    node.append(h("span", "", label));
    grid.append(node);
  };
  addKv(site.ground.method || "—", "ground method");
  addKv(
    Number.isFinite(site.ground.grid_m) ? imperial(site.ground.grid_m) : "—",
    "grid",
  );
  addKv(count(site.ground.faces), "ground faces");
  addKv(
    Number.isFinite(site.ground.interpolated)
      ? `${Math.round(site.ground.interpolated * 100)}%`
      : "—",
    "interpolated",
  );
  addKv(site.canopy.included ? count(site.canopy.faces) : "off", "canopy faces");
  addKv(site.glb ? "present" : "missing", "site.glb");
  groundSection.append(grid);
  body.append(groundSection);

  const treeSection = h("div", "site-section");
  treeSection.append(
    h("h4", "", `Trees (${site.tree_count}) · ${site.structure_count} fitted structure${site.structure_count === 1 ? "" : "s"}`),
  );
  if (!site.trees.length) {
    treeSection.append(h("p", "empty", "No trunks fitted."));
  } else {
    const table = h("table", "tree-table");
    const head = h("thead");
    const headRow = h("tr");
    for (const label of ["ID", "Centre (ft-in)", "Base Ø", "Measured top", "Platform"]) {
      headRow.append(h("th", "", label));
    }
    head.append(headRow);
    table.append(head);
    const tbody = h("tbody");
    for (const tree of site.trees) {
      const row = h("tr");
      row.append(h("td", "mono", tree.id || "—"));
      const centre = Array.isArray(tree.centre)
        ? tree.centre.map((v) => imperial(v)).join(", ")
        : "—";
      row.append(h("td", "mono", centre));
      row.append(
        h(
          "td",
          "num",
          Number.isFinite(tree.diameter_at_base_m)
            ? imperial(tree.diameter_at_base_m)
            : "—",
        ),
      );
      row.append(
        h(
          "td",
          "num",
          Number.isFinite(tree.measured_top_z) ? imperial(tree.measured_top_z) : "—",
        ),
      );
      const platformCell = h("td");
      const bits = [];
      if (Number.isFinite(tree.platform_height_m)) {
        bits.push(imperial(tree.platform_height_m));
      }
      if (Number.isFinite(tree.platform_radius_m)) {
        bits.push(`r ${imperial(tree.platform_radius_m)}`);
      }
      platformCell.append(
        h("div", "", bits.join(" · ") || "—"),
        h("div", "cell-sub", tree.platform_measured ? "measured" : "inferred"),
      );
      platformCell.append(
        badge(
          tree.platform_measured ? "measured" : "inferred",
          tree.platform_measured ? "ok" : "warn",
        ),
      );
      row.append(platformCell);
      tbody.append(row);
    }
    table.append(tbody);
    treeSection.append(table);
  }
  body.append(treeSection);
  renderSiteFitForm(body, project, site);

  const note = h("p", "note");
  note.append(
    document.createTextNode("Source: "),
    h("span", "code-path", `${project.folder}/site.json`),
  );
  if (site.source_session) {
    note.append(
      document.createTextNode(" · fitted from "),
      h("span", "code-path", site.source_session),
    );
  }
  body.append(note);
}

function inboxBadgeKind(status) {
  if (status === "queued") return "info";
  if (status === "ready") return "ok";
  if (status === "failed") return "bad";
  if (status === "validating" || status === "processing") return "warn";
  return "unset";
}

function renderInbox(project) {
  const body = $("inboxBody");
  clear(body);
  $("inboxCount").textContent = String(project.inbox.length);
  if (!project.inbox.length) {
    body.append(
      h(
        "p",
        "empty",
        "Empty. Upload above or drop a capture export into inbox/ — e.g. a 3D Model Anything room ZIP, drone photo set, photogrammetry/splat export, mesh, point cloud, orthophoto or elevation dataset. LiDAR remains the measurement authority; imported external layers are kept separate and viewable independently.",
      ),
    );
  } else {
    const list = h("ul", "entries");
    for (const entry of project.inbox) {
      const item = h("li");
      const status = entry.status || "unregistered";
      if (entry.error) item.title = entry.error;
      item.append(h("span", "entry-icon", entry.kind === "folder" ? "▸" : "•"));
      const nameNode = h("span", "entry-name", entry.name);
      nameNode.title = entry.name;
      item.append(nameNode);
      item.append(h("span", "entry-status", ""), badge(status, inboxBadgeKind(status)));
      if (
        status === "queued" &&
        entry.detected_format === "house-capture" &&
        entry.capture_id
      ) {
        const actions = h("span", "entry-actions");
        const importButton = h("button", "primary", "Import");
        importButton.type = "button";
        importButton.addEventListener("click", () =>
          importCapture(entry.capture_id, entry.name),
        );
        actions.append(importButton);
        item.append(actions);
      }
      const meta = [];
      if (entry.kind === "folder") meta.push(`${entry.files ?? 0} files`);
      if (entry.detected_format) {
        meta.push(
          entry.detected_version
            ? `${entry.detected_format} ${entry.detected_version}`
            : entry.detected_format,
        );
      }
      if (entry.duplicate_of) meta.push(`duplicate of ${entry.duplicate_of}`);
      if (entry.capture_id) meta.push(entry.capture_id);
      meta.push(bytes(entry.bytes));
      meta.push(elapsed(entry.modified_utc));
      item.append(h("span", "entry-meta", meta.join(" · ")));
      if (entry.error) item.append(h("div", "entry-error", entry.error));
      list.append(item);
    }
    body.append(list);
  }
  const note = h("p", "note");
  note.append(
    document.createTextNode("Folder: "),
    h("span", "code-path", `projects/${project.folder}/inbox/`),
  );
  body.append(note);
}

async function refreshDetailCards() {
  if (!state.detail) return;
  const updated = await api(
    `/api/projects/${encodeURIComponent(state.detail.folder)}`,
  );
  state.detail = updated;
  renderProject(updated);
  if (state.viewMode === "plan") {
    if (state.planDoc && state.planFolder === updated.folder) renderPlan();
    else if (
      state.interiorPlanDoc &&
      state.interiorPlanFolder === updated.folder
    ) {
      renderInteriorPlan();
    }
  }
}

async function uploadInboxFiles() {
  if (!state.detail) return;
  const input = $("inboxFiles");
  const files = Array.from(input.files || []);
  if (!files.length) {
    toast("Choose a file to upload into the inbox.");
    return;
  }
  const source = $("inboxSource").value;
  const button = $("inboxUpload");
  button.disabled = true;
  let uploaded = 0;
  try {
    for (const file of files) {
      const response = await fetch(
        `/api/projects/${encodeURIComponent(state.detail.folder)}/inbox/${encodeURIComponent(source)}/${encodeURIComponent(file.name)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/octet-stream" },
          body: file,
        },
      );
      const text = await response.text();
      let result = null;
      try {
        result = text ? JSON.parse(text) : null;
      } catch {
        result = { error: text.slice(0, 200) };
      }
      if (!response.ok) {
        throw new Error(
          `${file.name}: ${(result && result.error) || `HTTP ${response.status}`}`,
        );
      }
      uploaded += 1;
    }
    input.value = "";
    await refreshDetailCards();
    toast(`Uploaded ${uploaded} file${uploaded === 1 ? "" : "s"} to inbox/${source}/ — queued.`);
  } catch (error) {
    toast(`upload failed: ${error.message}`);
    if (uploaded) await refreshDetailCards();
  } finally {
    button.disabled = false;
  }
}

async function scanInboxDropped() {
  if (!state.detail) return;
  const button = $("inboxScan");
  button.disabled = true;
  try {
    const response = await fetch(
      `/api/projects/${encodeURIComponent(state.detail.folder)}/inbox/scan`,
      { method: "POST" },
    );
    const text = await response.text();
    let result = null;
    try {
      result = text ? JSON.parse(text) : null;
    } catch {
      result = { error: text.slice(0, 200) };
    }
    if (!response.ok) {
      throw new Error((result && result.error) || `HTTP ${response.status}`);
    }
    await refreshDetailCards();
    toast(`Registered ${result.registered} new/changed inbox item${result.registered === 1 ? "" : "s"} (hashed + detected).`);
  } catch (error) {
    toast(`inbox scan failed: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function captureBadgeKind(status) {
  if (status === "ready") return "ok";
  if (status === "processing" || status === "queued") return "warn";
  if (status === "failed") return "bad";
  if (status === "duplicate") return "info";
  return "unset";
}

function renderCaptures(project) {
  const body = $("capturesBody");
  clear(body);
  const captures = Array.isArray(project.captures) ? project.captures : [];
  $("capturesCount").textContent = String(captures.length);
  if (!captures.length) {
    body.append(
      h(
        "p",
        "empty",
        "No promoted captures yet. Import a queued bundle from the Inbox card to store its raw data and build the canonical model.",
      ),
    );
    return;
  }
  const list = h("ul", "entries");
  for (const capture of captures) {
    const item = h("li");
    const status = capture.status || "unset";
    item.title = capture.error || capture.raw_path || "";
    item.append(h("span", "entry-icon", "◆"));
    const name = h(
      "span",
      "entry-name",
      `${capture.capture_id} · ${capture.detected_format || capture.source || "capture"}${capture.detected_version ? ` ${capture.detected_version}` : ""}`,
    );
    name.title = capture.sha256 || "";
    item.append(name);
    item.append(h("span", "entry-status", ""), badge(status, captureBadgeKind(status)));
    const meta = [];
    if (capture.source) meta.push(capture.source);
    if (capture.model_revision) meta.push(`model rev ${capture.model_revision}`);
    if (capture.raw_path) meta.push(capture.raw_path);
    meta.push(elapsed(capture.imported_utc || capture.promoted_utc || capture.registered_utc));
    item.append(h("span", "entry-meta", meta.join(" · ")));

    const detail = h("div", "entry-detail");
    const rooms = Array.isArray(capture.imported_rooms) ? capture.imported_rooms : [];
    if (rooms.length) {
      for (const room of rooms) {
        const line = h("div");
        line.append(document.createTextNode("Room "));
        line.append(h("strong", "", room.name || room.id));
        line.append(
          document.createTextNode(
            ` · ${room.wall_count ?? 0} walls · ${room.opening_count ?? 0} openings · ${room.object_count ?? 0} objects${
              Number.isFinite(room.floor_area_m2)
                ? ` · floor ${sqFeet(room.floor_area_m2)}`
                : ""
            }`,
          ),
        );
        detail.append(line);
      }
    }
    if (capture.assets && typeof capture.assets === "object") {
      const a = capture.assets;
      const bits = [`${a.files ?? 0} files`];
      if (a.photos) bits.push(`${a.photos} photos`);
      if (a.depth_frames) bits.push(`${a.depth_frames} depth frames`);
      if (Array.isArray(a.meshes) && a.meshes.length) bits.push(`${a.meshes.length} mesh(es)`);
      if (Array.isArray(a.roomplan_json) && a.roomplan_json.length) bits.push(a.roomplan_json.join(", "));
      detail.append(h("div", "", `Assets: ${bits.join(" · ")}`));
    }
    if (Array.isArray(capture.unplaced_room_files) && capture.unplaced_room_files.length) {
      detail.append(
        h(
          "div",
          "",
          `Not placed yet (single-room import): ${capture.unplaced_room_files.join(", ")}`,
        ),
      );
    }
    if (capture.error) detail.append(h("div", "entry-error", capture.error));
    if (detail.childNodes.length) item.append(detail);
    list.append(item);
  }
  body.append(list);
}

function sqFeet(metresSquared) {
  const number = Number(metresSquared);
  if (!Number.isFinite(number)) return "—";
  return `${(number * 10.763910416709722).toFixed(1)} ft²`;
}

async function importCapture(captureId, label) {
  if (!state.detail) return;
  try {
    const response = await fetch(
      `/api/projects/${encodeURIComponent(state.detail.folder)}/captures/${encodeURIComponent(captureId)}/import`,
      { method: "POST" },
    );
    const text = await response.text();
    let result = null;
    try {
      result = text ? JSON.parse(text) : null;
    } catch {
      result = { error: text.slice(0, 200) };
    }
    if (!response.ok) {
      throw new Error((result && result.error) || `HTTP ${response.status}`);
    }
    await refreshDetailCards();
    const rooms = Array.isArray(result.rooms) ? result.rooms.length : 0;
    toast(
      `Imported ${label || captureId}: ${rooms} room${rooms === 1 ? "" : "s"}, model revision ${result.model_revision ?? "?"}${result.status === "unchanged" ? " (unchanged)" : ""}.`,
    );
    await setViewMode("model");
  } catch (error) {
    toast(`import failed: ${error.message}`);
    await refreshDetailCards().catch(() => {});
  }
}

function renderExports(project) {
  const body = $("exportsBody");
  clear(body);
  $("exportsCount").textContent = String(project.exports.length);
  if (!project.exports.length) {
    body.append(h("p", "empty", "No exports yet."));
    return;
  }
  const list = h("ul", "entries");
  for (const entry of project.exports) {
    const item = h("li");
    item.append(h("span", "entry-icon", "⇩"));
    const firstName = h("span", "entry-name", entry.file);
    firstName.title = entry.file;
    item.append(firstName);
    const meta = [entry.format.toUpperCase()];
    if (Number.isFinite(entry.voxel_m)) meta.push(`${imperial(entry.voxel_m)} voxel`);
    if (Number.isFinite(entry.faces)) meta.push(`${count(entry.faces)} faces`);
    meta.push(bytes(entry.bytes));
    meta.push(elapsed(entry.created_utc || entry.modified_utc));
    item.append(h("span", "entry-meta", meta.join(" · ")));
    list.append(item);
  }
  body.append(list);
}

// ---------------------------------------------------------------------------
// 2D site plan (SVG derived from site.json)
// ---------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";

function svgNode(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    node.setAttribute(key, String(value));
  }
  if (text !== undefined) node.textContent = text;
  return node;
}

function applyModeUi() {
  const mode = state.viewMode;
  const plan = mode === "plan";
  const model = mode === "model";
  for (const [id, name] of [
    ["modeCloud", "cloud"],
    ["modeModel", "model"],
    ["modePlan", "plan"],
  ]) {
    const button = $(id);
    button.classList.toggle("active", mode === name);
    button.setAttribute("aria-selected", String(mode === name));
  }
  $("gl").hidden = plan;
  $("planView").hidden = !plan;
  $("resetView").hidden = plan;
  $("planDimsLabel").hidden = !plan;
  $("planPlanesLabel").hidden = !plan;
  $("modelTools").hidden = !model;
  if (!model) {
    $("scanBar").hidden = true;
    $("routeKey").hidden = true;
    $("scanHeight").oninput = $("scanCut").onchange = null;
  }
  $("sectionBar").hidden = !plan;
  if (mode !== "cloud") $("frameBar").hidden = true;
  $("viewerMessage").hidden = plan;
  if (!plan) $("planLegend").hidden = true;
  $("viewerHint").textContent = plan
    ? "2D section plan derived from site.json · +Y up · imperial to 1/16 in · measured slices or interpolated between them; no extrapolation"
    : model
      ? "3D geometry (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset"
      : "raw point preview (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset";
}

function showPlanMessage(message) {
  clear($("planSvg"));
  $("planLegend").hidden = true;
  $("sectionBar").hidden = true;
  const messageNode = $("planMessage");
  messageNode.textContent = message;
  messageNode.hidden = false;
  $("viewInfo").textContent = message;
  $("viewState").hidden = true;
  $("resetView").disabled = true;
  $("planDimsLabel").hidden = true;
  $("planPlanesLabel").hidden = true;
}

async function loadPlan(project) {
  clear($("planSvg"));
  $("planMessage").hidden = true;
  $("viewInfo").textContent = "loading 2D site plan…";
  $("viewState").hidden = true;
  if (!project.site) {
    state.planFolder = null;
    state.planDoc = null;
    if (project.model && project.model.scene) {
      await loadInteriorPlan(project);
      return;
    }
    showPlanMessage(
      project.scan_type === "interior"
        ? "No interior canonical model yet — L2 interior plane/wall reconstruction is not built; HouseCapture bundles import into model/scene.json."
        : "No 2D plan in this project yet — build an exterior site model or import an interior capture.",
    );
    return;
  }
  try {
    const document = await api(
      `/api/projects/${encodeURIComponent(project.folder)}/site`,
    );
    state.planFolder = project.folder;
    state.planDoc = document;
    if (state.sectionProject !== project.folder || state.section.z === null) {
      initializeSection(project, document);
    }
    renderPlan();
  } catch (error) {
    state.planFolder = null;
    state.planDoc = null;
    showPlanMessage(`cannot load site.json: ${error.message}`);
  }
}

async function loadInteriorPlan(project) {
  clear($("planSvg"));
  $("planMessage").hidden = true;
  $("planLegend").hidden = true;
  $("sectionBar").hidden = true;
  $("viewInfo").textContent = "loading interior floor plan…";
  $("viewState").hidden = true;
  $("resetView").disabled = true;
  try {
    const encoded = encodeURIComponent(project.folder);
    const scene = await api(`/api/projects/${encoded}/model`);
    let measurements = { measurements: [] };
    try {
      measurements = await api(`/api/projects/${encoded}/measurements`);
    } catch {
      measurements = { measurements: [] };
    }
    state.interiorPlanFolder = project.folder;
    state.interiorPlanDoc = scene;
    state.interiorMeasurements = measurements;
    renderInteriorPlan();
  } catch (error) {
    state.interiorPlanFolder = null;
    state.interiorPlanDoc = null;
    showPlanMessage(`cannot load interior model: ${error.message}`);
  }
}

function furnitureAxes(forward) {
  let fx = Array.isArray(forward) ? Number(forward[0]) : NaN;
  let fy = Array.isArray(forward) ? Number(forward[1]) : NaN;
  if (!Number.isFinite(fx) || !Number.isFinite(fy) || (fx === 0 && fy === 0)) {
    return [0, 1];
  }
  const length = Math.hypot(fx, fy) || 1;
  return [fx / length, fy / length];
}

function renderInteriorPlan() {
  const project = state.detail;
  const scene = state.interiorPlanDoc;
  if (!project || !scene || state.interiorPlanFolder !== project.folder) return;
  const svg = $("planSvg");
  clear(svg);
  $("planMessage").hidden = true;
  $("planPlanesLabel").hidden = true;
  $("sectionBar").hidden = true;
  $("resetView").disabled = true;
  $("planDimsLabel").hidden = false;
  const dimLabel = $("planDimsLabel").querySelector("span");
  if (dimLabel) dimLabel.textContent = "Dimensions";

  const showDimensions = $("planDims").checked;
  const objects = Array.isArray(scene.objects) ? scene.objects : [];
  const floors = objects.filter((obj) => obj.type === "floor");
  const walls = objects.filter((obj) => obj.type === "wall");
  const openings = objects.filter((obj) => obj.type === "opening");
  const furniture = objects.filter((obj) => obj.type === "object");
  const room = Array.isArray(scene.rooms) && scene.rooms.length ? scene.rooms[0] : null;
  const dimensionUnits = state.interiorMeasurements?.units || "m";
  const measurements = Array.isArray(state.interiorMeasurements?.measurements)
    ? state.interiorMeasurements.measurements
    : [];
  const measurementMap = new Map();
  for (const item of measurements) {
    if (!item || !Array.isArray(item.object_ids)) continue;
    for (const objectId of item.object_ids) {
      measurementMap.set(`${objectId}|${item.kind}`, item);
    }
  }
  const measurementFor = (objectId, kind) =>
    measurementMap.get(`${objectId}|${kind}`) || null;
  const displayLength = (value) => imperial(Number(value));

  const wallMap = new Map();
  for (const wall of walls) {
    const geometry = wall.geometry || {};
    const start = Array.isArray(geometry.start)
      ? [Number(geometry.start[0]), Number(geometry.start[1])]
      : [0, 0];
    const end = Array.isArray(geometry.end)
      ? [Number(geometry.end[0]), Number(geometry.end[1])]
      : [0, 0];
    const dx = end[0] - start[0];
    const dy = end[1] - start[1];
    const length = Math.hypot(dx, dy) || 1;
    wallMap.set(wall.id, {
      wall,
      start,
      end,
      length,
      ux: dx / length,
      uy: dy / length,
      height: Number(geometry.height_m) || 0,
      normal: Array.isArray(geometry.inward_normal)
        ? [
            Number(geometry.inward_normal[0]) || 0,
            Number(geometry.inward_normal[1]) || 0,
          ]
        : [-dy / length, dx / length],
    });
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  const expand = (x, y) => {
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  };
  for (const floor of floors) {
    for (const point of floor.geometry?.points || []) expand(Number(point[0]), Number(point[1]));
  }
  for (const info of wallMap.values()) {
    expand(info.start[0], info.start[1]);
    expand(info.end[0], info.end[1]);
  }
  for (const object of furniture) {
    const geometry = object.geometry || {};
    const center = geometry.center || [0, 0, 0];
    const size = geometry.size || [0, 0, 0];
    const radius = Math.max(Number(size[0]) || 0, Number(size[2]) || 0) / 2;
    expand(Number(center[0]) - radius, Number(center[1]) - radius);
    expand(Number(center[0]) + radius, Number(center[1]) + radius);
  }
  if (!Number.isFinite(minX) || !Number.isFinite(minY) || maxX <= minX || maxY <= minY) {
    showPlanMessage("model/scene.json has no usable interior geometry to draw.");
    return;
  }
  const spanX = maxX - minX;
  const spanY = maxY - minY;
  minX -= spanX * 0.08;
  maxX += spanX * 0.08;
  minY -= spanY * 0.08;
  maxY += spanY * 0.08;

  const W = 1000;
  const H = 540;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.append(
    svgNode("rect", { class: "plan-frame", x: 16, y: 16, width: W - 32, height: H - 32, rx: 8 }),
  );
  const pad = 48;
  const scale = Math.min((W - pad * 2) / (maxX - minX), (H - pad * 2) / (maxY - minY));
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const tx = (x) => W / 2 + (x - cx) * scale;
  const ty = (y) => H / 2 - (y - cy) * scale;

  for (const floor of floors) {
    const points = (floor.geometry?.points || [])
      .map((point) => `${tx(Number(point[0])).toFixed(2)},${ty(Number(point[1])).toFixed(2)}`)
      .join(" ");
    if (!points) continue;
    svg.append(
      svgNode("polygon", {
        class: `floor-poly${floor.geometry_method === "inferred" ? " wall-inferred" : ""}`,
        points,
      }),
    );
  }

  walls.forEach((wall, index) => {
    const info = wallMap.get(wall.id);
    if (!info) return;
    svg.append(
      svgNode("line", {
        class: `wall-line${wall.geometry_method === "inferred" ? " wall-inferred" : ""}`,
        x1: tx(info.start[0]).toFixed(2),
        y1: ty(info.start[1]).toFixed(2),
        x2: tx(info.end[0]).toFixed(2),
        y2: ty(info.end[1]).toFixed(2),
      }),
    );
    if (showDimensions) {
      const mx = tx((info.start[0] + info.end[0]) / 2);
      const my = ty((info.start[1] + info.end[1]) / 2);
      const norm = Math.hypot(info.normal[0], info.normal[1]) || 1;
      const ox = (info.normal[0] / norm) * 15;
      const oy = -(info.normal[1] / norm) * 15;
      const lengthMeasurement = measurementFor(wall.id, "wall_length");
      const lengthValue = lengthMeasurement
        ? Number(lengthMeasurement.value)
        : info.length;
      svg.append(
        svgNode(
          "text",
          {
            class: "dim-text",
            x: (mx + ox).toFixed(2),
            y: (my + oy).toFixed(2),
            "text-anchor": "middle",
          },
          `W${index + 1} ${displayLength(lengthValue)}`,
        ),
      );
    }
  });

  const openingCounters = { door: 0, window: 0, opening: 0 };
  openings.forEach((opening) => {
    const geometry = opening.geometry || {};
    const wall = wallMap.get(geometry.wall_id);
    if (!wall) return;
    const kind = geometry.kind || "opening";
    openingCounters[kind] = (openingCounters[kind] || 0) + 1;
    const offset = Number(geometry.offset_m) || 0;
    const width = Number(geometry.width_m) || 0.8;
    const center = [
      wall.start[0] + wall.ux * offset,
      wall.start[1] + wall.uy * offset,
    ];
    const p1 = [
      tx(center[0] - wall.ux * width / 2),
      ty(center[1] - wall.uy * width / 2),
    ];
    const p2 = [
      tx(center[0] + wall.ux * width / 2),
      ty(center[1] + wall.uy * width / 2),
    ];
    svg.append(
      svgNode("line", {
        class: `opening-${kind}`,
        x1: p1[0].toFixed(2),
        y1: p1[1].toFixed(2),
        x2: p2[0].toFixed(2),
        y2: p2[1].toFixed(2),
      }),
    );
    if (showDimensions) {
      const norm = Math.hypot(wall.normal[0], wall.normal[1]) || 1;
      // Put opening labels on the opposite side from wall-length labels.
      const ox = -(wall.normal[0] / norm) * 17;
      const oy = (wall.normal[1] / norm) * 17;
      const widthMeasurement = measurementFor(opening.id, "opening_width");
      const widthValue = widthMeasurement ? Number(widthMeasurement.value) : width;
      const label = kind === "door" ? "D" : kind === "window" ? "Win" : "O";
      svg.append(
        svgNode(
          "text",
          {
            class: "dim-text",
            x: (tx(center[0]) + ox).toFixed(2),
            y: (ty(center[1]) + oy).toFixed(2),
            "text-anchor": "middle",
          },
          `${label}${openingCounters[kind]} ${displayLength(widthValue)}`,
        ),
      );
    }
  });

  for (const object of furniture) {
    const geometry = object.geometry || {};
    const center = geometry.center || [0, 0, 0];
    const size = geometry.size || [0, 0, 0];
    const [fx, fy] = furnitureAxes(geometry.forward);
    const nx = fy;
    const ny = -fx;
    const hw = (Number(size[0]) || 0) / 2;
    const hd = (Number(size[2]) || 0) / 2;
    const corners = [
      [center[0] - nx * hw - fx * hd, center[1] - ny * hw - fy * hd],
      [center[0] + nx * hw - fx * hd, center[1] + ny * hw - fy * hd],
      [center[0] + nx * hw + fx * hd, center[1] + ny * hw + fy * hd],
      [center[0] - nx * hw + fx * hd, center[1] - ny * hw + fy * hd],
    ];
    svg.append(
      svgNode("polygon", {
        class: "furniture-box",
        points: corners
          .map((point) => `${tx(point[0]).toFixed(2)},${ty(point[1]).toFixed(2)}`)
          .join(" "),
      }),
    );
    svg.append(
      svgNode(
        "text",
        {
          class: "obj-label",
          x: tx(Number(center[0])).toFixed(2),
          y: ty(Number(center[1])).toFixed(2),
          "text-anchor": "middle",
        },
        object.category || "object",
      ),
    );
  }

  // scale bar + axes note
  const barMetres = niceScaleFeet(scale) * 0.3048;
  const barPixels = barMetres * scale;
  svg.append(
    svgNode("line", { class: "scale-bar", x1: 34, y1: H - 27, x2: (34 + barPixels).toFixed(1), y2: H - 27 }),
    svgNode("line", { class: "scale-bar", x1: 34, y1: H - 31, x2: 34, y2: H - 23 }),
    svgNode("line", { class: "scale-bar", x1: (34 + barPixels).toFixed(1), y1: H - 31, x2: (34 + barPixels).toFixed(1), y2: H - 23 }),
    svgNode("text", { class: "plan-title", x: 34, y: H - 35 }, imperial(barMetres)),
    svgNode(
      "text",
      { class: "plan-title", x: 34, y: 32 },
      `${room?.name || project.site_name} · model/scene.json · +Y up · imperial`,
    ),
    svgNode("text", { class: "north", x: W - 34, y: 31, "text-anchor": "end" }, "N ↑"),
  );

  const legend = $("planLegend");
  const prevScroll = legend.scrollTop;
  clear(legend);
  legend.hidden = !showDimensions;
  if (showDimensions) {
    const floorMeasurement = floors.length
      ? measurementFor(floors[0].id, "floor_area")
      : null;
    const floorArea =
      floorMeasurement && Number.isFinite(Number(floorMeasurement.value))
        ? sqFeet(Number(floorMeasurement.value))
        : null;
    legend.append(
      h("h4", "", `${room?.name || "Room"}${floorArea ? ` · floor ${floorArea}` : ""}`),
    );
    const warn = h("div", "spacing-line");
    warn.append(document.createTextNode("Measurements: "));
    warn.append(badge("unverified", "warn"));
    warn.append(document.createTextNode(" — field-check before construction."));
    legend.append(warn);

    legend.append(h("h4", "", `Walls (${walls.length})`));
    walls.forEach((wall, index) => {
      const info = wallMap.get(wall.id);
      const lengthMeasurement = measurementFor(wall.id, "wall_length");
      const heightMeasurement = measurementFor(wall.id, "wall_height");
      const row = h("div", "legend-tree");
      const head = h("div", "lt-head");
      head.append(h("span", "lt-id", `W${index + 1}`));
      head.append(
        badge(
          wall.geometry_method || "fitted",
          wall.geometry_method === "inferred" ? "warn" : "info",
        ),
      );
      row.append(head);
      const bits = [];
      if (info) bits.push(`length ${displayLength(lengthMeasurement ? lengthMeasurement.value : info.length)}`);
      if (info) bits.push(`height ${displayLength(heightMeasurement ? heightMeasurement.value : info.height)}`);
      row.append(h("div", "lt-line", bits.join(" · ")));
      if (wall.confidence) row.append(h("div", "lt-line", `confidence ${wall.confidence}`));
      legend.append(row);
    });

    if (openings.length) {
      legend.append(h("h4", "", `Openings (${openings.length})`));
      openings.forEach((opening) => {
        const geometry = opening.geometry || {};
        const kind = geometry.kind || "opening";
        const width = measurementFor(opening.id, "opening_width");
        const height = measurementFor(opening.id, "opening_height");
        const sill = measurementFor(opening.id, "opening_sill");
        const row = h("div", "legend-tree");
        const head = h("div", "lt-head");
        head.append(h("span", "lt-id", `${kind} · ${geometry.wall_id || ""}`));
        head.append(
          badge(
            opening.geometry_method || "fitted",
            opening.geometry_method === "inferred" ? "warn" : "info",
          ),
        );
        row.append(head);
        const bits = [];
        if (width) bits.push(`width ${displayLength(width.value)}`);
        if (height) bits.push(`height ${displayLength(height.value)}`);
        if (sill) bits.push(`sill ${displayLength(sill.value)}`);
        row.append(h("div", "lt-line", bits.join(" · ") || "no measurements"));
        legend.append(row);
      });
    }

    if (furniture.length) {
      legend.append(h("h4", "", `Furniture bounds (${furniture.length})`));
      furniture.forEach((object) => {
        const geometry = object.geometry || {};
        const size = geometry.size || [0, 0, 0];
        const row = h("div", "legend-tree");
        const head = h("div", "lt-head");
        head.append(h("span", "lt-id", object.category || "object"));
        head.append(
          badge(
            object.geometry_method || "fitted",
            object.geometry_method === "inferred" ? "warn" : "info",
          ),
        );
        row.append(head);
        row.append(
          h(
            "div",
            "lt-line",
            `W ${displayLength(size[0])} × D ${displayLength(size[2])} × H ${displayLength(size[1])}`,
          ),
        );
        legend.append(row);
      });
    }
    legend.scrollTop = prevScroll;
  }

  const stateNode = $("viewState");
  stateNode.className = "badge info";
  stateNode.textContent = "model/scene.json";
  stateNode.hidden = false;
  $("viewInfo").textContent = `Interior floor plan · ${room?.name || "room"} · ${walls.length} walls · ${openings.length} openings · ${furniture.length} furniture · imperial to 1/16 in`;
  $("viewerHint").textContent =
    "2D floor plan derived from model/scene.json · +Y up · imperial to 1/16 in · same canonical geometry as the 3D model";
}

function niceScaleFeet(pixelsPerMetre) {
  const targets = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000];
  let best = targets[0];
  for (const value of targets) {
    const pixels = value * 0.3048 * pixelsPerMetre;
    if (pixels >= 55 && pixels <= 150) return value;
    if (pixels <= 150) best = value;
  }
  return best;
}

// -- imperial parsing (the UI never shows metric, but accepts it as input) --

function parseInchesPart(raw) {
  const text = String(raw).trim().replace(/[″”"]/g, "").replace(/\s+/g, " ");
  if (!text) return 0;
  let match = text.match(/^(\d+)\/(\d+)$/);
  if (match) {
    const denominator = Number(match[2]);
    return denominator ? Number(match[1]) / denominator : NaN;
  }
  match = text.match(/^(\d+(?:\.\d+)?)$/);
  if (match) return Number(match[1]);
  match = text.match(/^(\d+(?:\.\d+)?)\s+(\d+)\/(\d+)$/);
  if (match) {
    const denominator = Number(match[3]);
    if (!denominator) return NaN;
    return Number(match[1]) + Number(match[2]) / denominator;
  }
  return NaN;
}

function parseImperial(text) {
  if (text === null || text === undefined) return NaN;
  let value = String(text)
    .trim()
    .replace(/[′’]/g, "'")
    .replace(/[″”]/g, '"')
    .replace(/,/g, "")
    .replace(/\s+/g, " ");
  if (!value) return NaN;
  let sign = 1;
  if (value.startsWith("-")) {
    sign = -1;
    value = value.slice(1).trim();
  } else if (value.startsWith("+")) {
    value = value.slice(1).trim();
  }
  let feet = 0;
  let inchText = value;
  if (value.includes("'")) {
    const mark = value.indexOf("'");
    const feetText = value.slice(0, mark).trim();
    if (!/^\d+(?:\.\d+)?$/.test(feetText)) return NaN;
    feet = Number(feetText);
    inchText = value.slice(mark + 1).trim();
    if (inchText.startsWith("-")) inchText = inchText.slice(1).trim();
    if (inchText.startsWith('"')) inchText = inchText.slice(1).trim();
  }
  let inches = 0;
  if (inchText !== "") {
    inches = parseInchesPart(inchText);
    if (!Number.isFinite(inches)) return NaN;
  }
  return sign * (feet * 12 + inches) * 0.0254;
}

// -- trunk section geometry from site.json profile slices ------------------

const SECTION_SLICE_TOLERANCE = 0.004;
const SECTION_STEP_METRES = 0.0254 / 16;

function treeId(tree, index) {
  return String(tree.id || `T${index + 1}`);
}

function validProfileSlices(tree) {
  const raw = Array.isArray(tree.profile?.slices) ? tree.profile.slices : [];
  return raw
    .filter(
      (slice) =>
        slice &&
        Number.isFinite(Number(slice.z)) &&
        Array.isArray(slice.centre) &&
        Array.isArray(slice.radii) &&
        slice.radii.length >= 3,
    )
    .map((slice) => ({
      z: Number(slice.z),
      centre: [Number(slice.centre[0]), Number(slice.centre[1])],
      radii: slice.radii.map(Number),
      coverage: Number(slice.coverage),
      inliers: Number(slice.inliers),
    }))
    .sort((a, b) => a.z - b.z);
}

function treeSectionAt(tree, z) {
  const slices = validProfileSlices(tree);
  if (!slices.length) {
    return { kind: "unknown", reason: "no measured profile", slices };
  }
  const first = slices[0];
  const last = slices[slices.length - 1];
  if (z < first.z - SECTION_SLICE_TOLERANCE || z > last.z + SECTION_SLICE_TOLERANCE) {
    return {
      kind: "unknown",
      reason: `outside measured ${imperial(first.z)}–${imperial(last.z)} project z`,
      slices,
    };
  }
  const exact = slices.find((slice) => Math.abs(slice.z - z) <= SECTION_SLICE_TOLERANCE);
  if (exact) {
    return {
      kind: "measured",
      z: exact.z,
      centre: exact.centre,
      radii: exact.radii,
      coverage: exact.coverage,
      inliers: exact.inliers,
      slice: exact,
      slices,
    };
  }
  let lower = slices[0];
  let upper = slices[slices.length - 1];
  for (let index = 0; index < slices.length - 1; index += 1) {
    if (slices[index].z <= z && z <= slices[index + 1].z) {
      lower = slices[index];
      upper = slices[index + 1];
      break;
    }
  }
  const span = upper.z - lower.z;
  const t = span > 1e-9 ? (z - lower.z) / span : 0;
  const count = Math.min(lower.radii.length, upper.radii.length);
  const centre = [
    lower.centre[0] + (upper.centre[0] - lower.centre[0]) * t,
    lower.centre[1] + (upper.centre[1] - lower.centre[1]) * t,
  ];
  const radii = [];
  for (let index = 0; index < count; index += 1) {
    radii.push(lower.radii[index] + (upper.radii[index] - lower.radii[index]) * t);
  }
  return {
    kind: "interpolated",
    z,
    centre,
    radii,
    coverageMin: Math.min(lower.coverage, upper.coverage),
    coverageMax: Math.max(lower.coverage, upper.coverage),
    inliersMin: Math.min(lower.inliers, upper.inliers),
    inliersMax: Math.max(lower.inliers, upper.inliers),
    bracket: [lower.z, upper.z],
    slices,
  };
}

function sectionPolygon(section) {
  const centre = section.centre;
  return section.radii.map((radius, bin) => {
    const angle = (bin / section.radii.length) * Math.PI * 2;
    return [centre[0] + radius * Math.cos(angle), centre[1] + radius * Math.sin(angle)];
  });
}

function sectionMetrics(section) {
  const radii = section.radii;
  const count = radii.length;
  let crossSum = 0;
  for (let index = 0; index < count; index += 1) {
    crossSum += radii[index] * radii[(index + 1) % count];
  }
  const area = 0.5 * Math.abs(Math.sin((Math.PI * 2) / count)) * crossSum;
  return {
    equivalentDiameter: 2 * Math.sqrt(Math.abs(area) / Math.PI),
    majorDiameter: 2 * Math.max(...radii),
    minorDiameter: 2 * Math.min(...radii),
  };
}

function sliceMetrics(slice) {
  return sectionMetrics({ radii: slice.radii });
}

function treeProfileStats(tree) {
  const slices = validProfileSlices(tree);
  if (!slices.length) return { slices: [], empty: true };
  const bottom = slices[0];
  const top = slices[slices.length - 1];
  const bottomMetrics = sliceMetrics(bottom);
  const topMetrics = sliceMetrics(top);
  const dx = top.centre[0] - bottom.centre[0];
  const dy = top.centre[1] - bottom.centre[1];
  return {
    slices,
    bottom,
    top,
    bottomMetrics,
    topMetrics,
    taper: topMetrics.equivalentDiameter - bottomMetrics.equivalentDiameter,
    span: top.z - bottom.z,
    drift: Math.hypot(dx, dy),
    bearing: ((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360,
  };
}

function signedImperial(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const text = imperial(number);
  return number > 0 ? `+${text}` : text;
}

function inchesValue(metres) {
  return Math.round((Number(metres) / 0.0254) * 10000) / 10000;
}

function pointInPolygon(point, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];
    const intersect =
      yi > point[1] !== yj > point[1] &&
      point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi || 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

function segmentsIntersect(a, b, c, d) {
  const orient = (p, q, r) =>
    (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]);
  const o1 = orient(a, b, c);
  const o2 = orient(a, b, d);
  const o3 = orient(c, d, a);
  const o4 = orient(c, d, b);
  return o1 * o2 <= 0 && o3 * o4 <= 0;
}

function pointSegmentDistance(point, a, b) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const lengthSq = dx * dx + dy * dy;
  let t = lengthSq > 1e-18 ? ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / lengthSq : 0;
  t = Math.min(1, Math.max(0, t));
  return Math.hypot(point[0] - (a[0] + t * dx), point[1] - (a[1] + t * dy));
}

function minimumPolygonClearance(polyA, polyB) {
  for (let i = 0; i < polyA.length; i += 1) {
    const a1 = polyA[i];
    const a2 = polyA[(i + 1) % polyA.length];
    for (let j = 0; j < polyB.length; j += 1) {
      const b1 = polyB[j];
      const b2 = polyB[(j + 1) % polyB.length];
      if (segmentsIntersect(a1, a2, b1, b2)) {
        return { overlap: true, distance: 0 };
      }
    }
  }
  if (pointInPolygon(polyA[0], polyB) || pointInPolygon(polyB[0], polyA)) {
    return { overlap: true, distance: 0 };
  }
  let best = Infinity;
  for (const point of polyA) {
    for (let j = 0; j < polyB.length; j += 1) {
      best = Math.min(
        best,
        pointSegmentDistance(point, polyB[j], polyB[(j + 1) % polyB.length]),
      );
    }
  }
  for (const point of polyB) {
    for (let j = 0; j < polyA.length; j += 1) {
      best = Math.min(
        best,
        pointSegmentDistance(point, polyA[j], polyA[(j + 1) % polyA.length]),
      );
    }
  }
  return { overlap: false, distance: Number.isFinite(best) ? best : 0 };
}

function initializeSection(project, doc) {
  const trees = Array.isArray(doc.trees) ? doc.trees : [];
  const candidates = [];
  for (const tree of trees) {
    for (const slice of validProfileSlices(tree)) candidates.push(slice.z);
  }
  let bestZ = 0;
  if (candidates.length) {
    let bestCount = -1;
    for (const candidate of candidates) {
      let count = 0;
      for (const tree of trees) {
        if (treeSectionAt(tree, candidate).kind !== "unknown") count += 1;
      }
      if (
        count > bestCount ||
        (count === bestCount && Math.abs(candidate) < Math.abs(bestZ))
      ) {
        bestCount = count;
        bestZ = candidate;
      }
    }
  } else if (Array.isArray(doc.ground?.z_range) && doc.ground.z_range.every((v) => Number.isFinite(Number(v)))) {
    bestZ = (Number(doc.ground.z_range[0]) + Number(doc.ground.z_range[1])) / 2;
  }
  state.sectionProject = project.folder;
  state.section = { datum: "project", z: bestZ, treeA: null, treeB: null, profileTree: null };

  const datumSelect = $("sectionDatum");
  clear(datumSelect);
  const projectOption = document.createElement("option");
  projectOption.value = "project";
  projectOption.textContent = "Project datum";
  datumSelect.append(projectOption);
  trees.forEach((tree, index) => {
    const option = document.createElement("option");
    const id = treeId(tree, index);
    option.value = `tree:${id}`;
    option.textContent = `${id} base (${imperial(tree.ground_z)})`;
    datumSelect.append(option);
  });
  datumSelect.value = "project";

  const withData = trees.filter((tree) => treeSectionAt(tree, bestZ).kind !== "unknown");
  const first = withData[0] || trees[0];
  const second = withData[1] || trees[1] || first;
  state.section.treeA = first ? treeId(first, trees.indexOf(first)) : null;
  state.section.treeB = second ? treeId(second, trees.indexOf(second)) : null;
  state.section.profileTree = trees[0] ? treeId(trees[0], 0) : null;
}

function sectionDatumTree(doc, datum) {
  if (typeof datum !== "string" || !datum.startsWith("tree:")) return null;
  const id = datum.slice(5);
  const trees = Array.isArray(doc.trees) ? doc.trees : [];
  return trees.find((tree, index) => treeId(tree, index) === id) || null;
}

function sectionRange(doc) {
  const trees = Array.isArray(doc.trees) ? doc.trees : [];
  const tree = sectionDatumTree(doc, state.section.datum);
  if (tree && Number.isFinite(Number(tree.ground_z))) {
    const baseZ = Number(tree.ground_z);
    const heights = [0];
    for (const slice of validProfileSlices(tree)) heights.push(slice.z - baseZ);
    if (Number.isFinite(Number(tree.platform?.height_m))) {
      heights.push(Number(tree.platform.height_m));
    }
    const maxHeight = Math.max(...heights, 0.3048);
    return { min: baseZ, max: baseZ + maxHeight, baseZ };
  }
  const values = [];
  for (const tree of trees) {
    for (const slice of validProfileSlices(tree)) values.push(slice.z);
    if (
      Number.isFinite(Number(tree.ground_z)) &&
      Number.isFinite(Number(tree.platform?.height_m))
    ) {
      values.push(Number(tree.ground_z) + Number(tree.platform.height_m));
    }
  }
  if (!values.length) {
    const range = doc.ground?.z_range;
    if (Array.isArray(range) && range.every((value) => Number.isFinite(Number(value)))) {
      values.push(Number(range[0]), Number(range[1]));
    } else {
      values.push(0, 3);
    }
  }
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (max - min < 0.05) max = min + 0.3;
  return { min, max, baseZ: null };
}

function displayElevation(doc, z) {
  const tree = sectionDatumTree(doc, state.section.datum);
  if (tree && Number.isFinite(Number(tree.ground_z))) {
    return imperial(z - Number(tree.ground_z));
  }
  return imperial(z);
}

function renderPlan() {
  const project = state.detail;
  const doc = state.planDoc;
  if (!project || !doc || state.planFolder !== project.folder) return;
  const svg = $("planSvg");
  clear(svg);
  $("planMessage").hidden = true;
  $("planDimsLabel").hidden = false;
  $("planPlanesLabel").hidden = false;
  const extDimLabel = $("planDimsLabel").querySelector("span");
  if (extDimLabel) extDimLabel.textContent = "Trunk dimensions";
  $("sectionBar").hidden = false;
  $("resetView").disabled = true;

  const showDimensions = $("planDims").checked;
  const showPlanes = $("planPlanes").checked;
  const ground = doc.ground || {};
  const trees = Array.isArray(doc.trees) ? doc.trees : [];
  const structures = Array.isArray(doc.structures) ? doc.structures : [];
  const rawBounds = Array.isArray(ground.bounds) ? ground.bounds : [];

  const range = sectionRange(doc);
  if (!Number.isFinite(state.section.z)) state.section.z = range.min;
  state.section.z = Math.min(range.max, Math.max(range.min, state.section.z));

  // sync section controls
  const datumSelect = $("sectionDatum");
  datumSelect.value = state.section.datum;
  const slider = $("sectionElevationSlider");
  slider.min = String(range.min);
  slider.max = String(range.max);
  slider.step = String(SECTION_STEP_METRES);
  slider.value = String(state.section.z);
  const elevationInput = $("sectionElevationInput");
  elevationInput.value = displayElevation(doc, state.section.z);

  const sections = new Map();
  trees.forEach((tree, index) => {
    sections.set(treeId(tree, index), treeSectionAt(tree, state.section.z));
  });
  const knownCount = [...sections.values()].filter((section) => section.kind !== "unknown").length;
  const datumTree = sectionDatumTree(doc, state.section.datum);
  const datumSummary = datumTree
    ? `${treeId(datumTree, trees.indexOf(datumTree))} base · project z ${imperial(state.section.z)}`
    : `project z ${imperial(state.section.z)}`;
  $("sectionSummary").textContent = `${datumSummary} · ${knownCount}/${trees.length} trees with data`;
  if (typeof viewer.setSectionPlane === "function") {
    viewer.setSectionPlane(state.section.z, $("sectionClip3d").checked);
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  const useGroundBounds = trees.length === 0;
  const validGroundBounds =
    rawBounds.length === 6 &&
    rawBounds.every((value) => Number.isFinite(Number(value)));
  if (useGroundBounds && validGroundBounds) {
    minX = Number(rawBounds[0]);
    minY = Number(rawBounds[1]);
    maxX = Number(rawBounds[3]);
    maxY = Number(rawBounds[4]);
  }
  const expand = (x, y) => {
    const nx = Number(x);
    const ny = Number(y);
    if (!Number.isFinite(nx) || !Number.isFinite(ny)) return;
    minX = Math.min(minX, nx);
    minY = Math.min(minY, ny);
    maxX = Math.max(maxX, nx);
    maxY = Math.max(maxY, ny);
  };
  trees.forEach((tree, index) => {
    const section = sections.get(treeId(tree, index));
    if (section && section.kind !== "unknown") {
      for (const point of sectionPolygon(section)) expand(point[0], point[1]);
    } else if (Array.isArray(tree.centre)) {
      expand(tree.centre[0], tree.centre[1]);
    }
  });
  if (showPlanes) {
    for (const plane of structures) {
      for (const corner of plane.corners || []) expand(corner[0], corner[1]);
    }
  }
  if (!Number.isFinite(minX) && validGroundBounds) {
    minX = Number(rawBounds[0]);
    minY = Number(rawBounds[1]);
    maxX = Number(rawBounds[3]);
    maxY = Number(rawBounds[4]);
  }
  if (
    !Number.isFinite(minX) ||
    !Number.isFinite(minY) ||
    !Number.isFinite(maxX) ||
    !Number.isFinite(maxY) ||
    maxX <= minX ||
    maxY <= minY
  ) {
    showPlanMessage("site.json has no usable bounds to draw.");
    return;
  }
  const spanX = maxX - minX;
  const spanY = maxY - minY;
  const padX = spanX * 0.07;
  const padY = spanY * 0.07;
  minX -= padX;
  maxX += padX;
  minY -= padY;
  maxY += padY;

  const W = 1000;
  const H = 540;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.append(
    svgNode("rect", {
      class: "plan-frame",
      x: 16,
      y: 16,
      width: W - 32,
      height: H - 32,
      rx: 8,
    }),
  );

  const padLeft = 34;
  const padRight = 34;
  const padTop = 34;
  const padBottom = 46;
  const usableW = W - padLeft - padRight;
  const usableH = H - padTop - padBottom;
  const scale = Math.min(usableW / (maxX - minX), usableH / (maxY - minY));
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const tx = (x) => W / 2 + (x - cx) * scale;
  const ty = (y) => H / 2 - (y - cy) * scale;

  if (useGroundBounds && validGroundBounds) {
    const gx = tx(Number(rawBounds[0]));
    const gy = ty(Number(rawBounds[4]));
    const gw = (Number(rawBounds[3]) - Number(rawBounds[0])) * scale;
    const gh = (Number(rawBounds[4]) - Number(rawBounds[1])) * scale;
    svg.append(
      svgNode("rect", {
        class: "ground-extent",
        x: gx,
        y: gy,
        width: gw,
        height: gh,
      }),
    );
  }

  if (showPlanes) {
    for (const plane of structures) {
      const corners = Array.isArray(plane.corners) ? plane.corners : [];
      if (corners.length < 3) continue;
      const points = corners
        .map((corner) => `${tx(Number(corner[0])).toFixed(2)},${ty(Number(corner[1])).toFixed(2)}`)
        .join(" ");
      svg.append(svgNode("polygon", { class: "structure", points }));
    }
  }

  trees.forEach((tree, index) => {
    const id = treeId(tree, index);
    const section = sections.get(id);
    let anchor = Array.isArray(tree.centre)
      ? [Number(tree.centre[0]), Number(tree.centre[1])]
      : [0, 0];
    if (section && section.kind !== "unknown") anchor = section.centre;
    const sx = tx(anchor[0]);
    const sy = ty(anchor[1]);

    if (section && section.kind !== "unknown") {
      const points = sectionPolygon(section)
        .map((point) => `${tx(point[0]).toFixed(2)},${ty(point[1]).toFixed(2)}`)
        .join(" ");
      svg.append(svgNode("polygon", { class: "trunk", points }));
      svg.append(
        svgNode("line", {
          class: "trunk-centre",
          x1: (sx - 5).toFixed(2), y1: sy.toFixed(2),
          x2: (sx + 5).toFixed(2), y2: sy.toFixed(2),
        }),
        svgNode("line", {
          class: "trunk-centre",
          x1: sx.toFixed(2), y1: (sy - 5).toFixed(2),
          x2: sx.toFixed(2), y2: (sy + 5).toFixed(2),
        }),
      );
    } else {
      const d = 4;
      svg.append(
        svgNode("line", { class: "trunk-missing", x1: (sx - d).toFixed(2), y1: (sy - d).toFixed(2), x2: (sx + d).toFixed(2), y2: (sy + d).toFixed(2) }),
        svgNode("line", { class: "trunk-missing", x1: (sx - d).toFixed(2), y1: (sy + d).toFixed(2), x2: (sx + d).toFixed(2), y2: (sy - d).toFixed(2) }),
      );
    }

    const side = sx > W / 2 ? -1 : 1;
    const labelX = sx + side * 12;
    const labelBaseY = sy - 11 - (index % 4) * 5;
    svg.append(
      svgNode("line", {
        class: "leader",
        x1: sx.toFixed(2), y1: sy.toFixed(2),
        x2: labelX.toFixed(2), y2: labelBaseY.toFixed(2),
      }),
      svgNode(
        "text",
        {
          class: "plan-label",
          x: labelX.toFixed(2), y: labelBaseY.toFixed(2),
          "text-anchor": side > 0 ? "start" : "end",
        },
        id,
      ),
    );
  });

  // Legend: section dimensions per tree + pair spacing/clearance.
  const legend = $("planLegend");
  const prevScroll = legend.scrollTop;
  clear(legend);
  legend.hidden = !(showDimensions && trees.length > 0);
  if (showDimensions && trees.length > 0) {
    legend.append(h("h4", "", `Trunk section dimensions (${trees.length})`));
    trees.forEach((tree, index) => {
      const id = treeId(tree, index);
      const section = sections.get(id);
      const row = h("div", "legend-tree");
      const head = h("div", "lt-head");
      head.append(h("span", "lt-id", id));
      const kindLabel =
        section.kind === "measured"
          ? "measured slice"
          : section.kind === "interpolated"
            ? "interpolated"
            : "no data";
      head.append(
        badge(
          kindLabel,
          section.kind === "measured" ? "ok" : section.kind === "interpolated" ? "warn" : "unset",
        ),
      );
      row.append(head);

      if (section.kind !== "unknown") {
        const metrics = sectionMetrics(section);
        row.append(
          h(
            "div",
            "lt-line",
            `eq Ø ${imperial(metrics.equivalentDiameter)} · major Ø ${imperial(metrics.majorDiameter)} · minor Ø ${imperial(metrics.minorDiameter)}`,
          ),
          h(
            "div",
            "lt-line",
            `centre ${imperial(section.centre[0])}, ${imperial(section.centre[1])}`,
          ),
        );
        if (section.kind === "measured") {
          row.append(
            h(
              "div",
              "lt-line",
              `coverage ${Math.round(section.coverage * 100)}% · ${section.inliers} inliers · slice z ${imperial(section.z)}`,
            ),
          );
        } else {
          row.append(
            h(
              "div",
              "lt-line",
              `between project z ${imperial(section.bracket[0])}–${imperial(section.bracket[1])} · coverage ${Math.round(section.coverageMin * 100)}–${Math.round(section.coverageMax * 100)}%`,
            ),
          );
        }
      } else {
        row.append(h("div", "lt-line", `no measured section here — ${section.reason}`));
      }
      const baseBits = [];
      if (Number.isFinite(tree.diameter_at_base_m)) {
        baseBits.push(`base Ø ${imperial(tree.diameter_at_base_m)}`);
      }
      if (Number.isFinite(tree.measured_top_z)) {
        baseBits.push(`measured to ${imperial(tree.measured_top_z)}`);
      }
      const platform = tree.platform || {};
      if (Number.isFinite(platform.height_m)) {
        baseBits.push(`platform ${imperial(platform.height_m)} (${platform.measured ? "measured" : "inferred"})`);
      }
      if (baseBits.length) row.append(h("div", "lt-line", baseBits.join(" · ")));
      legend.append(row);
    });

    const idsForPanels = trees.map((tree, index) => treeId(tree, index));
    if (!idsForPanels.includes(state.section.profileTree)) {
      state.section.profileTree = idsForPanels[0];
    }
    const profilePanel = h("div", "profile-panel");
    profilePanel.append(h("h4", "", "Taper, lean & centre drift"));
    const profileWrap = h("label", "profile-select");
    profileWrap.append(h("span", "", "Tree"));
    const profileSelect = document.createElement("select");
    for (const id of idsForPanels) {
      const option = document.createElement("option");
      option.value = id;
      option.textContent = id;
      profileSelect.append(option);
    }
    profileSelect.value = state.section.profileTree;
    profileSelect.addEventListener("change", () => {
      state.section.profileTree = profileSelect.value;
      renderPlan();
    });
    profileWrap.append(profileSelect);
    profilePanel.append(profileWrap);
    const profileTreeIndex = Math.max(
      0,
      trees.findIndex((tree, index) => treeId(tree, index) === state.section.profileTree),
    );
    const profileTree = trees[profileTreeIndex];
    const stats = profileTree ? treeProfileStats(profileTree) : { slices: [], empty: true };
    if (stats.empty) {
      profilePanel.append(h("div", "spacing-line", "No measured profile slices for this tree."));
    } else {
      if (stats.slices.length === 1) {
        profilePanel.append(
          h(
            "div",
            "spacing-line",
            `Single measured slice at project z ${imperial(stats.bottom.z)} — no taper or lean trend.`,
          ),
        );
      } else {
        profilePanel.append(
          h(
            "div",
            "spacing-line",
            `Measured span ${imperial(stats.span)} · project z ${imperial(stats.bottom.z)} to ${imperial(stats.top.z)}`,
          ),
        );
        profilePanel.append(
          h(
            "div",
            "spacing-line",
            `eq Ø bottom → top ${imperial(stats.bottomMetrics.equivalentDiameter)} → ${imperial(stats.topMetrics.equivalentDiameter)} · taper ${signedImperial(stats.taper)}`,
          ),
        );
        profilePanel.append(
          h(
            "div",
            "spacing-line",
            `centre drift ${imperial(stats.drift)} at ${stats.bearing.toFixed(1)}° clockwise from +Y`,
          ),
        );
      }
      const tableWrap = h("div", "table-wrap");
      const table = h("table", "profile-table");
      const head = h("thead");
      const headRow = h("tr");
      for (const label of ["z", "eq Ø", "drift", "cover"]) {
        headRow.append(h("th", "", label));
      }
      head.append(headRow);
      table.append(head);
      const body = h("tbody");
      for (const slice of stats.slices) {
        const row = h("tr");
        const metrics = sliceMetrics(slice);
        const drift = Math.hypot(
          slice.centre[0] - stats.bottom.centre[0],
          slice.centre[1] - stats.bottom.centre[1],
        );
        row.append(
          h("td", "", imperial(slice.z)),
          h("td", "", imperial(metrics.equivalentDiameter)),
          h("td", "", imperial(drift)),
          h("td", "", Number.isFinite(slice.coverage) ? `${Math.round(slice.coverage * 100)}%` : "—"),
        );
        body.append(row);
      }
      table.append(body);
      tableWrap.append(table);
      profilePanel.append(tableWrap);
    }
    legend.append(profilePanel);

    const spacing = h("div", "spacing-panel");
    spacing.append(h("h4", "", "Tree spacing at this section"));
    if (trees.length >= 2) {
      const ids = trees.map((tree, index) => treeId(tree, index));
      if (!ids.includes(state.section.treeA)) state.section.treeA = ids[0];
      if (!ids.includes(state.section.treeB)) state.section.treeB = ids[1] || ids[0];
      const selects = h("div", "spacing-selects");
      const makeSelect = (labelText, key) => {
        const wrap = h("label", "bar-field");
        wrap.append(h("span", "", labelText));
        const select = document.createElement("select");
        for (const id of ids) {
          const option = document.createElement("option");
          option.value = id;
          option.textContent = id;
          select.append(option);
        }
        select.value = state.section[key];
        select.addEventListener("change", () => {
          state.section[key] = select.value;
          renderPlan();
        });
        wrap.append(select);
        return wrap;
      };
      selects.append(makeSelect("Tree A", "treeA"), makeSelect("Tree B", "treeB"));
      spacing.append(selects);

      const idA = state.section.treeA;
      const idB = state.section.treeB;
      const sectionA = sections.get(idA);
      const sectionB = sections.get(idB);
      if (idA === idB) {
        spacing.append(h("div", "spacing-line", "Select two different trees."));
      } else if (!sectionA || sectionA.kind === "unknown" || !sectionB || sectionB.kind === "unknown") {
        const missing = [];
        if (!sectionA || sectionA.kind === "unknown") missing.push(idA);
        if (!sectionB || sectionB.kind === "unknown") missing.push(idB);
        spacing.append(
          h("div", "spacing-line", `${missing.join(" and ")} have no measured section at this elevation.`),
        );
      } else {
        const centreSpacing = Math.hypot(
          sectionA.centre[0] - sectionB.centre[0],
          sectionA.centre[1] - sectionB.centre[1],
        );
        const clearance = minimumPolygonClearance(
          sectionPolygon(sectionA),
          sectionPolygon(sectionB),
        );
        const line1 = h("div", "spacing-line");
        line1.append(document.createTextNode("Centre-to-centre: "));
        line1.append(h("strong", "", imperial(centreSpacing)));
        const line2 = h("div", "spacing-line");
        line2.append(document.createTextNode("Min bark-to-bark clearance: "));
        line2.append(
          h("strong", "", clearance.overlap ? "overlapping at this elevation" : imperial(clearance.distance)),
        );
        spacing.append(line1, line2);
      }
    } else {
      spacing.append(h("div", "spacing-line", "Pair spacing needs two fitted trees."));
    }
    legend.append(spacing);
    legend.scrollTop = prevScroll;
  }

  const barFeet = niceScaleFeet(scale);
  const barMetres = barFeet * 0.3048;
  const barPixels = barMetres * scale;
  const barX = 34;
  const barY = H - 27;
  svg.append(
    svgNode("line", { class: "scale-bar", x1: barX, y1: barY, x2: (barX + barPixels).toFixed(1), y2: barY }),
    svgNode("line", { class: "scale-bar", x1: barX, y1: barY - 4, x2: barX, y2: barY + 4 }),
    svgNode("line", { class: "scale-bar", x1: (barX + barPixels).toFixed(1), y1: barY - 4, x2: (barX + barPixels).toFixed(1), y2: barY + 4 }),
    svgNode("text", { class: "plan-title", x: barX, y: barY - 8 }, imperial(barMetres)),
  );
  svg.append(
    svgNode(
      "text",
      { class: "plan-title", x: 34, y: 32 },
      `${doc.site_name || project.site_name} · imperial (ft-in) · +Y up`,
    ),
    svgNode("text", { class: "north", x: W - 34, y: 31, "text-anchor": "end" }, "N ↑"),
  );

  $("viewInfo").textContent = `2D site plan · ${trees.length} tree${trees.length === 1 ? "" : "s"} · ${ground.method || "—"} ground · section ${displayElevation(doc, state.section.z)}${datumTree ? " above base" : " project z"} · imperial to 1/16 in`;
  const stateNode = $("viewState");
  stateNode.className = "badge info";
  stateNode.textContent = "from site.json";
  stateNode.hidden = false;
}

const MODEL_COLORS = {
  Ground: { color: 0x8f8a66, opacity: 1.0 },
  Canopy: { color: 0x5fa269, opacity: 0.5 },
  Trunks: { color: 0x8b6a4c, opacity: 1.0 },
  Structures: { color: 0x9a8bd6, opacity: 1.0 },
};

function modelMaterial(name) {
  const spec = MODEL_COLORS[name] || { color: 0x9aa7b8, opacity: 1.0 };
  const transparent = spec.opacity < 1;
  return new THREE.MeshStandardMaterial({
    color: spec.color,
    roughness: 0.9,
    metalness: 0,
    transparent,
    opacity: spec.opacity,
    depthWrite: !transparent,
    side: THREE.DoubleSide,
  });
}

function configureModelLayers(names, defaults = {}, container = $("modelTools")) {
  clear(container);
  for (const name of names) {
    const label = h("label", "check-inline");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = defaults[name] !== undefined ? Boolean(defaults[name]) : true;
    input.addEventListener("change", () => {
      if (state.viewMode !== "model") return;
      for (const mesh of state.modelLayers.get(name) || []) {
        mesh.visible = input.checked;
      }
      if (name === "Paths") $("routeKey").hidden = !input.checked;
      viewer.redraw();
    });
    label.append(input, h("span", "", name));
    container.append(label);
    for (const mesh of state.modelLayers.get(name) || []) {
      mesh.visible = input.checked;
    }
  }
}

function showModelMessage(message) {
  viewer.setEmpty();
  const node = $("viewerMessage");
  node.textContent = message;
  node.hidden = false;
  $("viewInfo").textContent = message;
  $("viewState").hidden = true;
  $("resetView").disabled = true;
  $("modelTools").hidden = true;
}

function quadGeometry(points) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute(
    "position",
    new THREE.Float32BufferAttribute(
      points.flatMap((point) => [point[0], point[1], point[2]]),
      3,
    ),
  );
  geometry.setIndex([0, 1, 2, 0, 2, 3]);
  geometry.computeVertexNormals();
  return geometry;
}

function buildInteriorModel(scene) {
  const root = new THREE.Group();
  const layers = new Map();
  const addLayer = (name, mesh) => {
    root.add(mesh);
    if (!layers.has(name)) layers.set(name, []);
    layers.get(name).push(mesh);
  };
  const order = { floor: 0, wall: 1, opening: 2, object: 3 };
  const objects = Array.isArray(scene.objects) ? [...scene.objects] : [];
  objects.sort((a, b) => (order[a.type] ?? 9) - (order[b.type] ?? 9));
  const wallMap = new Map();
  for (const object of objects) {
    if (!object || typeof object !== "object" || !object.geometry) continue;
    const geometry = object.geometry;
    if (object.type === "floor") {
      const points = Array.isArray(geometry.points) ? geometry.points : [];
      if (points.length < 3) continue;
      const shape = new THREE.Shape(
        points.map((point) => new THREE.Vector2(Number(point[0]), Number(point[1]))),
      );
      const mesh = new THREE.Mesh(
        new THREE.ShapeGeometry(shape),
        new THREE.MeshStandardMaterial({
          color: object.geometry_method === "inferred" ? 0x766a58 : 0x9a8a6f,
          roughness: 0.95,
          metalness: 0,
          side: THREE.DoubleSide,
        }),
      );
      mesh.position.z =
        points.reduce((sum, point) => sum + (Number(point[2]) || 0), 0) / points.length;
      addLayer("Floors", mesh);
    } else if (object.type === "wall") {
      const start = geometry.start || [0, 0];
      const end = geometry.end || [0, 0];
      const base = Number(geometry.base_z) || 0;
      const height = Number(geometry.height_m) || 2.5;
      const mesh = new THREE.Mesh(
        quadGeometry([
          [start[0], start[1], base],
          [end[0], end[1], base],
          [end[0], end[1], base + height],
          [start[0], start[1], base + height],
        ]),
        new THREE.MeshStandardMaterial({
          color: 0xd9d4c7,
          roughness: 0.9,
          metalness: 0,
          side: THREE.DoubleSide,
        }),
      );
      wallMap.set(object.id, { geometry, mesh });
      addLayer("Walls", mesh);
    } else if (object.type === "opening") {
      const wall = wallMap.get(geometry.wall_id);
      if (!wall) continue;
      const start = wall.geometry.start || [0, 0];
      const end = wall.geometry.end || [0, 0];
      const dx = Number(end[0]) - Number(start[0]);
      const dy = Number(end[1]) - Number(start[1]);
      const length = Math.hypot(dx, dy) || 1;
      const ux = dx / length;
      const uy = dy / length;
      const inward = wall.geometry.inward_normal || [-uy, ux, 0];
      const normalNorm = Math.hypot(inward[0], inward[1]) || 1;
      const nx = (Number(inward[0]) / normalNorm) * 0.008;
      const ny = (Number(inward[1]) / normalNorm) * 0.008;
      const offset = Number(geometry.offset_m) || 0;
      const width = Number(geometry.width_m) || 0.8;
      const height = Number(geometry.height_m) || 2.0;
      const sill = Number(geometry.sill_m) || 0;
      const cx = Number(start[0]) + ux * offset + nx;
      const cy = Number(start[1]) + uy * offset + ny;
      const colors = {
        door: [0xd79a5d, 0.85],
        window: [0x61c4e8, 0.55],
        opening: [0xa3b0c2, 0.35],
      };
      const [color, opacity] = colors[geometry.kind] || colors.opening;
      const hw = width / 2;
      const mesh = new THREE.Mesh(
        quadGeometry([
          [cx - ux * hw, cy - uy * hw, sill],
          [cx + ux * hw, cy + uy * hw, sill],
          [cx + ux * hw, cy + uy * hw, sill + height],
          [cx - ux * hw, cy - uy * hw, sill + height],
        ]),
        new THREE.MeshStandardMaterial({
          color,
          roughness: 0.8,
          metalness: 0,
          transparent: true,
          opacity,
          depthWrite: false,
          side: THREE.DoubleSide,
        }),
      );
      addLayer("Openings", mesh);
    } else if (object.type === "object") {
      const center = geometry.center || [0, 0, 0];
      const size = geometry.size || [0.5, 0.5, 0.5];
      const [fx, fy] = furnitureAxes(geometry.forward);
      const mesh = new THREE.Mesh(
        new THREE.BoxGeometry(Number(size[0]) || 0.1, Number(size[2]) || 0.1, Number(size[1]) || 0.1),
        new THREE.MeshStandardMaterial({
          color: 0xb18cff,
          roughness: 0.8,
          metalness: 0,
        }),
      );
      mesh.position.set(Number(center[0]) || 0, Number(center[1]) || 0, Number(center[2]) || 0);
      mesh.rotation.z = Math.atan2(-fx, fy);
      addLayer("Objects", mesh);
    }
  }
  const orderedLayers = new Map();
  for (const name of ["Floors", "Walls", "Openings", "Objects"]) {
    if (layers.has(name)) orderedLayers.set(name, layers.get(name));
  }
  return { root, layers: orderedLayers };
}

async function loadInteriorModel(project, signal) {
  try {
    const scene = await api(`/api/projects/${encodeURIComponent(project.folder)}/model`);
    if (signal.aborted) return;
    const built = buildInteriorModel(scene);
    state.modelFolder = project.folder;
    state.modelLayers = built.layers;
    configureModelLayers([...built.layers.keys()]);
    viewer.setModel(built.root, { pitch: 0.95, distFactor: 1.45 });
    viewer.setSectionPlane(0, false);
    $("viewerHint").textContent =
      "Canonical interior model from model/scene.json (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset";
    $("viewerMessage").hidden = true;
    $("modelTools").hidden = false;
    $("resetView").disabled = false;
    const stateNode = $("viewState");
    stateNode.className = "badge info";
    stateNode.textContent = "model/scene.json";
    stateNode.hidden = false;
    const objects = Array.isArray(scene.objects) ? scene.objects : [];
    const counts = { wall: 0, opening: 0, object: 0 };
    for (const object of objects) {
      if (object && object.type in counts) counts[object.type] += 1;
    }
    const rooms = Array.isArray(scene.rooms) ? scene.rooms.length : 0;
    $("viewInfo").textContent = `Interior model · rev ${scene.model_revision ?? "?"} · ${rooms} room${rooms === 1 ? "" : "s"} · ${counts.wall} walls · ${counts.opening} openings · ${counts.object} furniture · Three.js`;
  } catch (error) {
    if (!signal.aborted) showModelMessage(`cannot load model/scene.json: ${error.message}`);
  }
}

function registeredMaps(project) {
  return project.sessions.filter(s => s.has_preview &&
    ["point-lio-registered", "merged-registered"].includes(s.map_source))
    .sort((a,b) => Number(b.map_source === "merged-registered") - Number(a.map_source === "merged-registered"));
}

let pendingModel = null;

function cancelModel() {
  pendingModel?.abort();
  pendingModel = null;
}

function chooseSource(project) {
  const scans = registeredMaps(project);
  const source = $("scanSource");
  clear(source);
  clear($("scanLayers"));
  clear($("modelTools"));
  $("modelTools").hidden = true;
  $("scanBar").hidden = scans.length === 0;
  $("scanSlice").hidden = true;
  $("scanTop").hidden = true;
  $("scanHeight").oninput = $("scanCut").onchange = null;
  $("routeKey").hidden = true;
  clear($("routeKey"));
  if (project.model?.scene) source.add(new Option("HouseCapture", "interior"));
  for (const scan of scans) {
    const label = scan.map_source === "merged-registered" ? "Merged" : "Scan";
    source.add(new Option(label + " · " + scan.name.replace(/\s*\(Point-LIO registered\)$/i, ""), "map:" + scan.folder));
  }
  if (project.site?.glb) source.add(new Option("Fitted site · 2D plan source", "site"));
  const selected = scans.find(s => s.folder === state.selectedSession);
  const value = state.modelSource || (!project.model?.scene && selected ? "map:" + selected.folder : "");
  if (value && [...source.options].some(o => o.value === value)) source.value = value;
  source.onchange = () => {
    state.modelSource = source.value;
    loadModel(project);
  };
  return scans.find(s => "map:" + s.folder === source.value);
}

function setupCut(built) {
  const slider = $("scanHeight"), toggle = $("scanCut");
  const bounds = new THREE.Box3().setFromObject(built.root);
  const plane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
  const low = Math.floor(bounds.min.z / .0254) * .0254;
  const high = Math.ceil(bounds.max.z / .0254) * .0254;
  slider.min = String(low);
  slider.max = String(high);
  slider.value = String(Math.max(low, Math.min(high, 1.524)));
  toggle.checked = false;
  const update = () => {
    const z = Number(slider.value);
    plane.constant = toggle.checked ? z : high + 1;
    $("scanValue").textContent = imperial(z);
    for (const tree of built.layers.get("Trunks") || []) tree.userData.cutAt(plane.constant);
    viewer.redraw();
  };
  built.root.traverse(node => {
    if (node.material) node.material.clippingPlanes = [plane];
  });
  slider.oninput = () => { toggle.checked = true; update(); };
  toggle.onchange = update;
  $("scanSlice").hidden = false;
  update();
}

async function loadRegisteredModel(project, scan, signal) {
  state.selectedSession = scan.folder;
  state.frame = null;
  renderSessions(project);
  const base = "/api/projects/" + encodeURIComponent(project.folder) +
    "/sessions/" + encodeURIComponent(scan.folder);
  $("viewInfo").textContent = "Building scan surfaces…";
  $("viewerMessage").textContent = "Preparing registered geometry…";
  $("viewerMessage").hidden = false;
  let waiting = true;
  // Only request the small preview for a cold build. Never replace a newer model.
  const timer = setTimeout(async () => {
    try {
      const response = await fetch(base + "/points?max=90000", { signal });
      if (!response.ok || signal.aborted || !waiting) return;
      const preview = decodePoints(await response.arrayBuffer());
      if (signal.aborted || !waiting || !preview.ok) return;
      viewer.setPoints(preview.positions, preview.colors, preview.count);
      $("viewerMessage").hidden = true;
      $("viewerHint").textContent = "Showing a point preview while the Mac builds the detailed model.";
    } catch { /* The model request handles errors independently. */ }
  }, 500);
  try {
    const response = await fetch(base + "/scan-model", {signal});
    if (!response.ok) {
      const info = await response.json().catch(() => ({}));
      throw Error(info.error || "HTTP " + response.status);
    }
    const data = await response.arrayBuffer();
    if (signal.aborted) return;
    const scans = registeredMaps(project).filter(s => s.route_source);
    const built = buildScan(data, scans.map(s => s.route_source));
    for (const route of built.paths) {
      const {color, path} = route.userData;
      const node = h("span", "", route.name);
      node.style.setProperty("--walk-color",color);
      const owner = scans.find(s => s.route_source === path.source);
      node.title = (owner?.name || path.source) + (path.ground ? " · on ground" : " · sensor height");
      $("routeKey").append(node);
    }
    $("routeKey").hidden = !built.paths.length;
    $("scanTop").hidden = false;
    $("scanTop").onclick = viewer.top;
    state.modelFolder = project.folder;
    state.modelLayers = built.layers;
    configureModelLayers([...built.layers.keys()], {Points: false}, $("scanLayers"));
    viewer.setModel(built.root, {pitch: .33, fitScan: true});
    viewer.setSectionPlane(0, false);
    setupCut(built);
    $("viewerMessage").hidden = true;
    $("resetView").disabled = false;
    $("viewState").hidden = false;
    $("viewState").className = "badge info";
    $("viewState").textContent = scan.map_source === "merged-registered" ? "Merged" : "Registered";
    const metrics = [count(built.header.points) + " returns", count(built.faces) + " surface triangles"];
    if (built.header.trees.length) metrics.push(built.header.trees.length + " trunks");
    $("viewInfo").textContent = metrics.join(" · ");
    $("viewerHint").textContent = "Drag to orbit · shift-drag to pan · scroll to zoom · cut height uses this map’s Z origin · " +
      (built.samples < built.header.points ? "Points shows a sample of " + count(built.samples) + " returns" : "Points overlays the measured returns");
  } catch (error) {
    if (!signal.aborted) showModelMessage("Scan model unavailable — " + error.message);
  } finally {
    waiting = false;
    clearTimeout(timer);
  }
}

async function loadModel(project) {
  cancelModel();
  state.pointRequest += 1;
  pendingModel = new AbortController();
  const {signal} = pendingModel;
  viewer.setEmpty();
  $("viewerMessage").hidden = true;
  $("resetView").disabled = true;
  $("viewInfo").textContent = "loading 3D model…";
  $("viewState").hidden = true;
  state.modelFolder = null;
  state.modelLayers = new Map();
  const scan = chooseSource(project);
  if (viewer.unavailable) return showModelMessage("WebGL is not available in this browser.");
  if (scan) {
    $("viewerHint").textContent = "The first reconstruction can take a moment. Recent maps stay in memory.";
    return loadRegisteredModel(project, scan, signal);
  }
  if ($("scanSource").value === "interior") {
    await loadInteriorModel(project, signal);
    return;
  }
  if (!project.site) {
    showModelMessage(
      project.scan_type === "interior"
        ? "No interior canonical model yet — L2 interior plane/wall reconstruction is not built; import a HouseCapture bundle from the Inbox, or view the registered point cloud."
        : "No 3D model in this project yet — it needs a built site.json/site.glb, or import a queued HouseCapture bundle from the Inbox.",
    );
    return;
  }
  if (!project.site.glb) {
    showModelMessage(
      "site.json exists but site.glb is missing — rebuild the site model.",
    );
    return;
  }
  try {
    const loader = new GLTFLoader();
    const gltf = await loader.loadAsync(
      `/api/projects/${encodeURIComponent(project.folder)}/site.glb`,
    );
    if (signal.aborted) return;
    const root = gltf.scene;
    // site.glb follows glTF Y-up; this viewer's camera is Z-up.
    root.rotation.x = Math.PI / 2;
    root.updateMatrixWorld(true);
    const layers = new Map();
    let meshCount = 0;
    root.traverse((object) => {
      if (!object.isMesh) return;
      meshCount += 1;
      object.frustumCulled = false;
      const rawName = String(object.name || object.parent?.name || "Mesh");
      const canonical =
        ["Ground", "Canopy", "Trunks", "Structures"].find((name) =>
          rawName.toLowerCase().includes(name.toLowerCase()),
        ) || rawName;
      if (Array.isArray(object.material)) {
        for (const material of object.material) material.dispose?.();
      } else {
        object.material?.dispose?.();
      }
      if (!object.geometry.getAttribute("normal")) {
        object.geometry.computeVertexNormals();
      }
      object.material = modelMaterial(canonical);
      if (!layers.has(canonical)) layers.set(canonical, []);
      layers.get(canonical).push(object);
    });
    state.modelFolder = project.folder;
    state.modelLayers = layers;
    configureModelLayers([...layers.keys()], { Structures: false });
    viewer.setModel(root);
    viewer.setSectionPlane(state.section.z ?? 0, $("sectionClip3d").checked);
    $("viewerHint").textContent =
      "3D site model from site.glb (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset";
    $("viewerMessage").hidden = true;
    $("modelTools").hidden = false;
    $("resetView").disabled = false;
    const stateNode = $("viewState");
    stateNode.className = "badge info";
    stateNode.textContent = "from site.glb";
    stateNode.hidden = false;
    $("viewInfo").textContent = `3D model · ${meshCount} mesh${meshCount === 1 ? "" : "es"} · Three.js`;
  } catch (error) {
    if (!signal.aborted) showModelMessage(`cannot load site.glb: ${error.message}`);
  }
}

function buildSectionExport() {
  const project = state.detail;
  const doc = state.planDoc;
  const z = state.section.z;
  const trees = Array.isArray(doc.trees) ? doc.trees : [];
  const sections = new Map();
  trees.forEach((tree, index) => {
    sections.set(treeId(tree, index), treeSectionAt(tree, z));
  });
  const datumTree = sectionDatumTree(doc, state.section.datum);

  const treeRows = trees.map((tree, index) => {
    const id = treeId(tree, index);
    const section = sections.get(id);
    const entry = {
      id,
      status: section.kind,
      base_diameter: Number.isFinite(tree.diameter_at_base_m)
        ? { inches: inchesValue(tree.diameter_at_base_m), display: imperial(tree.diameter_at_base_m) }
        : null,
      measured_top_z: Number.isFinite(tree.measured_top_z)
        ? { project_z_inches: inchesValue(tree.measured_top_z), display: imperial(tree.measured_top_z) }
        : null,
      platform: tree.platform
        ? {
            height_above_base: Number.isFinite(tree.platform.height_m)
              ? { inches: inchesValue(tree.platform.height_m), display: imperial(tree.platform.height_m) }
              : null,
            radius: Number.isFinite(tree.platform.radius_m)
              ? { inches: inchesValue(tree.platform.radius_m), display: imperial(tree.platform.radius_m) }
              : null,
            measured: Boolean(tree.platform.measured),
          }
        : null,
    };
    if (section.kind === "unknown") {
      entry.note = section.reason;
      return entry;
    }
    const metrics = sectionMetrics(section);
    entry.measurements = {
      equivalent_diameter: {
        inches: inchesValue(metrics.equivalentDiameter),
        display: imperial(metrics.equivalentDiameter),
      },
      major_diameter: {
        inches: inchesValue(metrics.majorDiameter),
        display: imperial(metrics.majorDiameter),
      },
      minor_diameter: {
        inches: inchesValue(metrics.minorDiameter),
        display: imperial(metrics.minorDiameter),
      },
      centre: {
        x_inches: inchesValue(section.centre[0]),
        y_inches: inchesValue(section.centre[1]),
        x_display: imperial(section.centre[0]),
        y_display: imperial(section.centre[1]),
      },
      coverage:
        section.kind === "measured"
          ? { value: section.coverage }
          : { min: section.coverageMin, max: section.coverageMax },
      inliers:
        section.kind === "measured"
          ? { value: section.inliers }
          : { min: section.inliersMin, max: section.inliersMax },
    };
    if (section.kind === "interpolated") {
      entry.interpolated_between_project_z = section.bracket.map((value) => ({
        inches: inchesValue(value),
        display: imperial(value),
      }));
    }
    entry.geometry_inches = {
      centre: [inchesValue(section.centre[0]), inchesValue(section.centre[1])],
      polygon: sectionPolygon(section).map((point) => [
        inchesValue(point[0]),
        inchesValue(point[1]),
      ]),
    };
    return entry;
  });

  const spacingIds = [state.section.treeA, state.section.treeB];
  let spacing = null;
  if (spacingIds[0] && spacingIds[1]) {
    const [idA, idB] = spacingIds;
    const sectionA = sections.get(idA);
    const sectionB = sections.get(idB);
    if (idA !== idB && sectionA?.kind !== "unknown" && sectionB?.kind !== "unknown") {
      const centreDistance = Math.hypot(
        sectionA.centre[0] - sectionB.centre[0],
        sectionA.centre[1] - sectionB.centre[1],
      );
      const clearance = minimumPolygonClearance(
        sectionPolygon(sectionA),
        sectionPolygon(sectionB),
      );
      spacing = {
        tree_a: idA,
        tree_b: idB,
        centre_to_centre: {
          inches: inchesValue(centreDistance),
          display: imperial(centreDistance),
        },
        min_bark_to_bark_clearance: clearance.overlap
          ? { overlap: true, display: "overlapping at this elevation" }
          : {
              overlap: false,
              inches: inchesValue(clearance.distance),
              display: imperial(clearance.distance),
            },
      };
    } else {
      spacing = { tree_a: idA, tree_b: idB, status: "no complete pair at this elevation" };
    }
  }

  const document = {
    kind: "site-trunk-section",
    schema_version: 1,
    generated_utc: new Date().toISOString(),
    project: {
      folder: project.folder,
      site_id: project.site_id,
      site_name: project.site_name,
    },
    source: {
      site_json: "site.json",
      site_created_utc: doc.created_utc || null,
      site_schema_version: doc.schema_version,
    },
    units: {
      display: "imperial feet-inches to nearest 1/16 in",
      geometry: "inches",
      angles: "degrees clockwise from +Y",
    },
    datum: datumTree
      ? {
          kind: "tree_base",
          tree_id: treeId(datumTree, trees.indexOf(datumTree)),
          base_project_z: {
            inches: inchesValue(datumTree.ground_z),
            display: imperial(datumTree.ground_z),
          },
        }
      : { kind: "project" },
    elevation: {
      project_z: { inches: inchesValue(z), display: imperial(z) },
      above_datum: {
        inches: inchesValue(
          datumTree ? z - Number(datumTree.ground_z) : z,
        ),
        display: displayElevation(doc, z),
      },
    },
    trees: treeRows,
    spacing,
  };

  const zSixteenths = Math.round((z / 0.0254) * 16);
  const datumPart = datumTree
    ? treeId(datumTree, trees.indexOf(datumTree)).replace(/[^A-Za-z0-9_-]/g, "_")
    : "project";
  const stamp = document.generated_utc.replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
  const name = `section-${datumPart}-${zSixteenths}sixteenths-${stamp}.json`;
  return { name, document };
}

async function saveSectionExport() {
  if (!state.planDoc || !state.detail || state.viewMode !== "plan") return;
  const button = $("sectionExport");
  button.disabled = true;
  try {
    const payload = buildSectionExport();
    const response = await fetch(
      `/api/projects/${encodeURIComponent(state.detail.folder)}/exports/section`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    );
    const text = await response.text();
    let result = null;
    try {
      result = text ? JSON.parse(text) : null;
    } catch {
      result = { error: text.slice(0, 200) };
    }
    if (!response.ok) {
      throw new Error((result && result.error) || `HTTP ${response.status}`);
    }
    toast(`Section exported: exports/${result.file}`);
    const updated = await api(
      `/api/projects/${encodeURIComponent(state.detail.folder)}`,
    );
    state.detail = updated;
    renderProject(updated);
    renderPlan();
  } catch (error) {
    toast(`export failed: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

async function setViewMode(mode) {
  if (!["cloud", "model", "plan"].includes(mode)) return;
  cancelModel();
  state.pointRequest += 1;
  state.viewMode = mode;
  applyModeUi();
  writeHash();
  if (!state.detail) return;
  if (mode === "plan") {
    await loadPlan(state.detail);
    return;
  }
  if (mode === "model") {
    await loadModel(state.detail);
    return;
  }
  const detail = state.detail;
  const session =
    detail.sessions.find((item) => item.folder === state.selectedSession) ||
    detail.sessions.find((item) => item.has_preview && item.map_source) ||
    detail.sessions.find((item) => item.has_preview) ||
    detail.sessions[0];
  if (session) {
    await selectSession(session);
  } else {
    state.selectedSession = null;
    viewer.setMessage("No session points to preview.");
    viewer.setEmpty();
    $("viewInfo").textContent = "No sessions in this project yet.";
    $("viewState").hidden = true;
  }
}

// ---------------------------------------------------------------------------
// session point preview
// ---------------------------------------------------------------------------

async function selectSession(session) {
  if (state.selectedSession !== session.folder) state.frame = null;
  state.selectedSession = session.folder;
  if (state.detail) renderSessions(state.detail);
  await loadSessionPoints(session);
}

async function loadSessionPoints(session) {
  state.pointRequest += 1;
  const requestId = state.pointRequest;
  const frameIndexRequested = state.frame;
  $("viewInfo").textContent = `${session.name} — loading points…`;
  const stateNode = $("viewState");
  stateNode.hidden = true;
  $("frameBar").hidden = true;
  const messageNode = $("viewerMessage");
  messageNode.hidden = true;
  $("viewerMessage").textContent = "";

  const frameQuery =
    frameIndexRequested === null ? "" : `&frame=${encodeURIComponent(frameIndexRequested)}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  let response;
  try {
    response = await fetch(
      `/api/projects/${encodeURIComponent(state.detail.folder)}/sessions/${encodeURIComponent(session.folder)}/points?max=150000${frameQuery}`,
      { signal: controller.signal },
    );
  } catch (error) {
    clearTimeout(timer);
    if (requestId !== state.pointRequest) return;
    const message =
      error.name === "AbortError" ? "preview timed out" : "preview unavailable";
    showViewerProblem(message);
    return;
  }
  clearTimeout(timer);
  if (requestId !== state.pointRequest) return;

  if (!response.ok) {
    const text = await response.text();
    if (requestId !== state.pointRequest) return;
    let message = `preview unavailable (HTTP ${response.status})`;
    try {
      message = JSON.parse(text).error || message;
    } catch {
      /* keep default */
    }
    showViewerProblem(message);
    return;
  }

  const buffer = await response.arrayBuffer();
  if (requestId !== state.pointRequest) return;
  const header = decodePoints(buffer);
  if (!header.ok) {
    showViewerProblem(header.error || "unreadable point preview");
    return;
  }
  viewer.setPoints(header.positions, header.colors, header.count);
  messageNode.hidden = true;
  $("resetView").disabled = header.count === 0;

  const pointFrame = response.headers.get("X-Preview-Point-Frame") || "";
  const posed = response.headers.get("X-Preview-Posed") === "1";
  const framePair = (response.headers.get("X-Preview-Frames") || "0/0").split("/");
  const frameIndexReturned =
    Number.parseInt(response.headers.get("X-Preview-Frame-Index") || "-1", 10) || -1;
  const sessionFrames =
    Number.parseInt(response.headers.get("X-Session-Frames") || "0", 10) || 0;
  const truncated = response.headers.get("X-Point-Truncated") === "1";
  const sampled = frameIndexReturned >= 0;

  if (pointFrame === "sensor") {
    if (sampled) {
      stateNode.className = "badge info";
      stateNode.textContent = `single raw revolution · frame ${frameIndexReturned + 1}/${sessionFrames || "?"}`;
    } else {
      stateNode.className = `badge ${posed ? "ok" : "warn"}`;
      stateNode.textContent = posed
        ? `registered preview · ${framePair[0]}/${framePair[1]} frames posed`
        : `unregistered preview — sensor frames stacked at origin`;
    }
  } else {
    stateNode.className = "badge info";
    stateNode.textContent = "world-frame preview";
  }
  stateNode.hidden = false;

  // Frame bar: only sensor-frame sessions with more than one raw revolution.
  const showFrameBar = pointFrame === "sensor" && sessionFrames > 1;
  $("frameBar").hidden = !showFrameBar;
  if (showFrameBar) {
    const slider = $("frameSlider");
    const current = sampled ? frameIndexReturned : 0;
    slider.min = "0";
    slider.max = String(sessionFrames - 1);
    slider.value = String(current);
    slider.dataset.sessionFrames = String(sessionFrames);
    $("frameLabel").textContent = sampled
      ? `frame ${frameIndexReturned + 1} / ${sessionFrames} · raw sensor frame`
      : `all ${sessionFrames} frames`;
    $("frameAll").disabled = !sampled;
  }

  const parts = [session.name];
  if (session.source) parts.push(session.source);
  parts.push(`${count(header.count)} points${truncated ? " (sampled)" : ""}`);
  if (sampled) parts.push(`raw frame ${frameIndexReturned + 1}`);
  if (header.count === 0) {
    messageNode.textContent = "No points in this session.";
    messageNode.hidden = false;
    parts.push("empty");
  }
  $("viewInfo").textContent = parts.join(" · ");
}

async function loadCurrentFrame(frame) {
  if (!state.detail || !state.selectedSession) return;
  const session = state.detail.sessions.find(
    (item) => item.folder === state.selectedSession,
  );
  if (!session) return;
  state.frame = frame === null ? null : Number(frame);
  await loadSessionPoints(session);
}

function showViewerProblem(message) {
  viewer.setEmpty();
  $("frameBar").hidden = true;
  const messageNode = $("viewerMessage");
  messageNode.textContent = message;
  messageNode.hidden = false;
  $("viewInfo").textContent = message;
  $("resetView").disabled = true;
  $("viewState").hidden = true;
}

/** Decode the PSCNPTS1 sample into normalized positions + a height ramp. */
function decodePoints(buffer) {
  if (buffer.byteLength < 36) return { ok: false, error: "point preview too short" };
  const view = new DataView(buffer);
  const magic = String.fromCharCode(
    view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3),
    view.getUint8(4), view.getUint8(5), view.getUint8(6), view.getUint8(7),
  );
  if (magic !== "PSCNPTS1") {
    return { ok: false, error: "unexpected point preview format" };
  }
  const count = view.getUint32(8, true);
  const min = [
    view.getFloat32(12, true),
    view.getFloat32(16, true),
    view.getFloat32(20, true),
  ];
  const max = [
    view.getFloat32(24, true),
    view.getFloat32(28, true),
    view.getFloat32(32, true),
  ];
  if (buffer.byteLength < 36 + count * 12) {
    return { ok: false, error: "truncated point preview" };
  }

  const centre = min.map((value, axis) => (value + max[axis]) / 2);
  const extent = Math.max(
    max[0] - min[0],
    max[1] - min[1],
    max[2] - min[2],
    1e-9,
  );
  const zSpan = max[2] - min[2] || 1;
  const positions = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);
  const low = [0.16, 0.28, 0.52];
  const mid = [0.24, 0.66, 0.56];
  const high = [0.96, 0.76, 0.34];

  for (let i = 0; i < count; i += 1) {
    const offset = 36 + i * 12;
    const x = view.getFloat32(offset, true);
    const y = view.getFloat32(offset + 4, true);
    const z = view.getFloat32(offset + 8, true);
    const index = i * 3;
    positions[index] = (x - centre[0]) / extent;
    positions[index + 1] = (y - centre[1]) / extent;
    positions[index + 2] = (z - centre[2]) / extent;

    let t = (z - min[2]) / zSpan;
    t = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0.5));
    const a = t < 0.5 ? low : mid;
    const b = t < 0.5 ? mid : high;
    const u = t < 0.5 ? t * 2 : (t - 0.5) * 2;
    colors[index] = a[0] + (b[0] - a[0]) * u;
    colors[index + 1] = a[1] + (b[1] - a[1]) * u;
    colors[index + 2] = a[2] + (b[2] - a[2]) * u;
  }
  return { ok: true, count, positions, colors, min, max };
}

// ---------------------------------------------------------------------------
// three.js point viewer
// ---------------------------------------------------------------------------

function createViewer(canvas) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false });
  } catch (error) {
    $("viewerMessage").textContent = "WebGL is not available in this browser.";
    $("viewerMessage").hidden = false;
    return {
      setPoints() {},
      unavailable: true,
      top() {},
      redraw() {},
      setModel() {},
      setSectionPlane() {},
      clearPoints() {},
      setEmpty() {},
      reset() {},
      state() {
        return null;
      },
    };
  }

  renderer.localClippingEnabled = true;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0x0b0e13, 1);
  const scene = new THREE.Scene();
  const overhead = new THREE.OrthographicCamera(-1,1,1,-1,.01,1000);
  let topDown = false;
  const camera = new THREE.PerspectiveCamera(55, 1, 0.01, 500);
  camera.up.set(0, 0, 1);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x334155, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 2.4);
  sun.position.set(80, 40, 160);
  scene.add(sun);

  const sectionGroup = new THREE.Group();
  const sectionPlane = new THREE.Mesh(
    new THREE.PlaneGeometry(1, 1),
    new THREE.MeshBasicMaterial({
      color: 0x4a9eff,
      transparent: true,
      opacity: 0.16,
      side: THREE.DoubleSide,
      depthWrite: false,
    }),
  );
  const sectionEdge = new THREE.LineSegments(
    new THREE.EdgesGeometry(new THREE.PlaneGeometry(1, 1)),
    new THREE.LineBasicMaterial({ color: 0x4a9eff, transparent: true, opacity: 0.8 }),
  );
  sectionGroup.add(sectionPlane, sectionEdge);
  sectionGroup.visible = false;
  scene.add(sectionGroup);

  let home = { yaw: -0.7, pitch: 0.45, dist: 2.4, target: [0, 0, 0] };
  const cameraState = { ...home, target: [0, 0, 0] };
  const FOV = (55 * Math.PI) / 180;
  const MIN_DIST = 0.001;
  const MAX_DIST = 200_000;
  let dirty = true;
  let points = null;
  let model = null;
  let modelBox = null;
  let sectionZ = 0;
  let sectionVisible = false;
  let pointSize = 2.2 * Math.min(window.devicePixelRatio || 1, 2);

  const clampDist = (value) => Math.min(MAX_DIST, Math.max(MIN_DIST, value));

  const render = () => {
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    const cosP = Math.cos(cameraState.pitch);
    const target = cameraState.target;
    camera.position.set(
      target[0] + cameraState.dist * cosP * Math.cos(cameraState.yaw),
      target[1] + cameraState.dist * cosP * Math.sin(cameraState.yaw),
      target[2] + cameraState.dist * Math.sin(cameraState.pitch),
    );
    camera.near = Math.max(1e-4, cameraState.dist * 0.002);
    camera.far = Math.max(1000, cameraState.dist * 100);
    camera.lookAt(target[0], target[1], target[2]);
    camera.updateProjectionMatrix();
    if (topDown && modelBox) {
      const half = cameraState.dist * Math.tan(FOV / 2);
      overhead.left = -half * camera.aspect;
      overhead.right = half * camera.aspect;
      overhead.top = half;
      overhead.bottom = -half;
      overhead.position.set(target[0],target[1],modelBox.max.z+2);
      overhead.far = modelBox.max.z-modelBox.min.z+4;
      overhead.updateProjectionMatrix();
      renderer.render(scene,overhead);
    } else {
      renderer.render(scene, camera);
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

  const resize = new ResizeObserver(() => {
    dirty = true;
  });
  resize.observe(canvas);

  const panBy = (dxPixels, dyPixels) => {
    const height = Math.max(1, canvas.clientHeight);
    const worldPerPixel =
      (2 * cameraState.dist * Math.tan(FOV / 2)) / height;
    const sinY = Math.sin(cameraState.yaw);
    const cosY = Math.cos(cameraState.yaw);
    const sinP = Math.sin(cameraState.pitch);
    const cosP = Math.cos(cameraState.pitch);
    const right = [-sinY, cosY, 0];
    const up = [-cosY * sinP, -sinY * sinP, cosP];
    for (let axis = 0; axis < 3; axis += 1) {
      cameraState.target[axis] +=
        (-dxPixels * right[axis] + dyPixels * up[axis]) * worldPerPixel;
    }
    dirty = true;
  };

  const zoomBy = (factor) => {
    cameraState.dist = clampDist(cameraState.dist * factor);
    dirty = true;
  };

  const reset = () => {
    topDown = false;
    cameraState.yaw = home.yaw;
    cameraState.pitch = home.pitch;
    cameraState.dist = home.dist;
    cameraState.target = [...home.target];
    dirty = true;
  };

  const pointers = new Map();
  let gesture = null;
  const distanceBetween = () => {
    const [a, b] = [...pointers.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  const midpoint = () => {
    const [a, b] = [...pointers.values()];
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  };

  canvas.addEventListener("contextmenu", (event) => event.preventDefault());
  canvas.addEventListener("dblclick", () => reset());
  const useTouchEvents = "ontouchstart" in window;
  canvas.addEventListener("pointerdown", (event) => {
    if (useTouchEvents && event.pointerType === "touch") return;
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size === 2) {
      gesture = {
        mid: midpoint(),
        span: distanceBetween(),
        dist: cameraState.dist,
      };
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
      const mid = midpoint();
      panBy(mid.x - gesture.mid.x, mid.y - gesture.mid.y);
      gesture.mid = mid;
      const span = distanceBetween();
      if (span > 1 && gesture.span > 1) {
        const wanted = clampDist(
          cameraState.dist * (gesture.span / span),
        );
        zoomBy(wanted / cameraState.dist);
      }
    } else if (pointers.size === 1) {
      if (event.shiftKey || event.button === 2 || (event.buttons & 2) === 2) {
        panBy(dx, dy);
      } else {
        topDown = false;
        cameraState.yaw -= dx * 0.008;
        cameraState.pitch = Math.min(
          1.45,
          Math.max(-1.45, cameraState.pitch + dy * 0.008),
        );
        dirty = true;
      }
    }
  });

  canvas.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      zoomBy(1 + event.deltaY * 0.0012);
    },
    { passive: false },
  );

  // Touch Events path (Chromium Wayland with --touch-events=enabled): gives
  // every finger a reliable id for two-finger pan + pinch, independent of
  // mouse-emulation or pointer-capture quirks.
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
          reset();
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
          dist: cameraState.dist,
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
          zoomBy(wanted / cameraState.dist);
        }
      } else if (touchPoints.size === 1 && (dx || dy)) {
        topDown = false;
        cameraState.yaw -= dx * 0.008;
        cameraState.pitch = Math.min(
          1.45,
          Math.max(-1.45, cameraState.pitch + dy * 0.008),
        );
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

  const disposePoints = () => {
    if (!points) return;
    scene.remove(points);
    points.geometry.dispose();
    points.material.dispose();
    points = null;
  };

  const disposeModel = () => {
    if (!model) return;
    scene.remove(model);
    model.traverse((object) => {
      if (object.geometry) object.geometry.dispose();
      if (Array.isArray(object.material)) {
        for (const material of object.material) material.dispose?.();
      } else {
        object.material?.dispose?.();
      }
    });
    model = null;
    modelBox = null;
    updateSectionPlane();
  };

  const updateSectionPlane = () => {
    if (!model || !modelBox || !sectionVisible) {
      sectionGroup.visible = false;
      dirty = true;
      return;
    }
    const center = modelBox.getCenter(new THREE.Vector3());
    const size = modelBox.getSize(new THREE.Vector3());
    const width = Math.max(size.x, size.y, 1) * 1.06;
    sectionGroup.scale.set(width, width, 1);
    sectionGroup.position.set(center.x, center.y, sectionZ);
    sectionGroup.visible = true;
    dirty = true;
  };

  return {
    top() {
      if (!modelBox) return;
      const visible = new THREE.Box3();
      model.traverseVisible(obj => { if (obj.geometry) visible.expandByObject(obj); });
      if (visible.isEmpty()) return;
      const size = visible.getSize(new THREE.Vector3());
      topDown = true;
      const aspect = canvas.clientWidth / Math.max(canvas.clientHeight,1);
      cameraState.yaw = -Math.PI/2;
      cameraState.pitch = Math.PI/2-.0001;
      cameraState.dist = .54*Math.max(.5,size.y,size.x/aspect)/Math.tan(FOV/2);
      cameraState.target = visible.getCenter(new THREE.Vector3()).toArray();
      dirty = true;
    },
    redraw() { dirty = true; },
    setPoints(positions, colors, count) {
      disposeModel();
      disposePoints();
      if (count > 0) {
        const geometry = new THREE.BufferGeometry();
        geometry.setAttribute(
          "position",
          new THREE.BufferAttribute(positions, 3),
        );
        geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
        const material = new THREE.PointsMaterial({
          size: pointSize,
          sizeAttenuation: false,
          vertexColors: true,
        });
        points = new THREE.Points(geometry, material);
        points.frustumCulled = false;
        scene.add(points);
      }
      home = { yaw: -0.7, pitch: 0.45, dist: 2.4, target: [0, 0, 0] };
      reset();
    },
    setModel(root, options = {}) {
      disposePoints();
      disposeModel();
      model = root;
      scene.add(model);
      model.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(model);
      modelBox = box.isEmpty() ? null : box.clone();
      const pitch = Number.isFinite(options.pitch) ? options.pitch : 0.45;
      const distFactor = Number.isFinite(options.distFactor) ? options.distFactor : 1.6;
      if (box.isEmpty()) {
        home = { yaw: -0.7, pitch, dist: 2.4, target: [0, 0, 0] };
      } else {
        const center = box.getCenter(new THREE.Vector3());
        const size = box.getSize(new THREE.Vector3());
        const radius = Math.max(size.length() / 2, 0.5);
        home = {
          yaw: -0.7,
          pitch,
          dist: radius * distFactor,
          target: [center.x, center.y, center.z],
        };
      }
      if (options.fitScan && !box.isEmpty()) {
        home.yaw = -.93;
        const aspect = Math.max(.25, canvas.clientWidth / Math.max(1,canvas.clientHeight));
        const forward = new THREE.Vector3(Math.cos(home.yaw)*Math.cos(pitch),
          Math.sin(home.yaw)*Math.cos(pitch), Math.sin(pitch));
        const right = new THREE.Vector3(-Math.sin(home.yaw),Math.cos(home.yaw),0);
        const up = new THREE.Vector3().crossVectors(forward, right);
        const center = new THREE.Vector3(...home.target), p = new THREE.Vector3();
        let distance = 1;
        let left = -Infinity, rightExtent = -Infinity, top = -Infinity, bottom = -Infinity;
        const scale = 1.05/Math.tan(FOV/2);
        model.traverse(obj => {
          const v = obj.geometry?.attributes.position;
          if (!v || !obj.visible) return;
          if (obj.parent !== model) return;
          for (let i = 0; i < v.count; ++i) {
            p.fromBufferAttribute(v,i).sub(center);
            const along = p.dot(forward), x = p.dot(right)*scale/aspect, y = p.dot(up)*scale;
            left = Math.max(left,along-x);
            rightExtent = Math.max(rightExtent,along+x);
            top = Math.max(top,along+y);
            bottom = Math.max(bottom,along-y);
          }
        });
        distance = Math.max(distance,(left+rightExtent)/2,(top+bottom)/2);
        center.addScaledVector(right,(rightExtent-left)*aspect/(2*scale));
        center.addScaledVector(up,(top-bottom)/(2*scale));
        home.target = center.toArray();
        home.dist = distance;
      }
      updateSectionPlane();
      reset();
    },
    setSectionPlane(z, visible) {
      const number = Number(z);
      sectionZ = Number.isFinite(number) ? number : 0;
      sectionVisible = Boolean(visible);
      updateSectionPlane();
    },
    clearPoints() {
      disposePoints();
      dirty = true;
    },
    setEmpty() {
      disposePoints();
      disposeModel();
      dirty = true;
    },
    reset,
    state() {
      return {
        yaw: cameraState.yaw,
        pitch: cameraState.pitch,
        dist: cameraState.dist,
        target: [...cameraState.target],
      };
    },
  };
}

const viewer = createViewer($("gl"));
window.__piscanView = () => viewer.state();
$("resetView").disabled = true;

// ---------------------------------------------------------------------------
// wiring + start
// ---------------------------------------------------------------------------

$("search").addEventListener("input", renderProjectList);
$("resetView").addEventListener("click", () => viewer.reset());
$("kioskCapture").addEventListener("click", () => setCaptureOverlay(true));
$("kioskStudio").addEventListener("click", () => setCaptureOverlay(false));
$("kioskDesktop").addEventListener("click", showDesktop);
wireTouchScrollRail("projectList");
$("refresh").addEventListener("click", async () => {
  await loadHealth();
  await loadProjects();
  if (state.selectedProject) await openProject(state.selectedProject);
});

function parseHash() {
  const raw = decodeURIComponent(location.hash.replace(/^#/, "")).trim();
  if (!raw) return null;
  const params = new URLSearchParams(raw);
  const folder = params.get("p");
  if (!folder) return null;
  const requested = params.get("view");
  const view = requested === "plan" ? "plan" : requested === "model" ? "model" : "cloud";
  return { folder, view };
}

for (const [id, mode] of [
  ["modeCloud", "cloud"],
  ["modeModel", "model"],
  ["modePlan", "plan"],
]) {
  $(id).addEventListener("click", () => setViewMode(mode));
}
$("planDims").addEventListener("change", () => {
  if (state.viewMode !== "plan") return;
  if (state.planDoc && state.planFolder === state.detail?.folder) renderPlan();
  else if (
    state.interiorPlanDoc &&
    state.interiorPlanFolder === state.detail?.folder
  ) {
    renderInteriorPlan();
  }
});
$("planPlanes").addEventListener("change", () => {
  if (state.viewMode === "plan" && state.planDoc) renderPlan();
});

$("frameSlider").addEventListener("input", () => {
  const slider = $("frameSlider");
  const total = Number(slider.dataset.sessionFrames) || 0;
  const value = Number(slider.value);
  $("frameLabel").textContent = `frame ${value + 1} / ${total} · raw sensor frame`;
});
$("frameSlider").addEventListener("change", () => {
  loadCurrentFrame(Number($("frameSlider").value));
});
$("frameAll").addEventListener("click", () => loadCurrentFrame(null));

$("sectionDatum").addEventListener("change", () => {
  if (!state.planDoc || state.viewMode !== "plan") return;
  state.section.datum = $("sectionDatum").value;
  const range = sectionRange(state.planDoc);
  if (!Number.isFinite(state.section.z)) state.section.z = range.min;
  state.section.z = Math.min(range.max, Math.max(range.min, state.section.z));
  renderPlan();
});
$("sectionElevationSlider").addEventListener("input", () => {
  if (!state.planDoc || state.viewMode !== "plan") return;
  state.section.z = Number($("sectionElevationSlider").value);
  renderPlan();
});
$("sectionElevationInput").addEventListener("change", () => {
  if (!state.planDoc || state.viewMode !== "plan") return;
  const parsed = parseImperial($("sectionElevationInput").value);
  if (!Number.isFinite(parsed)) {
    renderPlan();
    return;
  }
  const tree = sectionDatumTree(state.planDoc, state.section.datum);
  let absolute = parsed;
  if (tree && Number.isFinite(Number(tree.ground_z))) {
    absolute = Number(tree.ground_z) + parsed;
  }
  const range = sectionRange(state.planDoc);
  state.section.z = Math.min(range.max, Math.max(range.min, absolute));
  renderPlan();
});
$("sectionExport").addEventListener("click", saveSectionExport);
$("inboxUpload").addEventListener("click", uploadInboxFiles);
$("inboxScan").addEventListener("click", scanInboxDropped);
$("sectionClip3d").addEventListener("change", () => {
  if (state.section.z !== null && typeof viewer.setSectionPlane === "function") {
    viewer.setSectionPlane(state.section.z, $("sectionClip3d").checked);
  }
});

async function init() {
  applyModeUi();
  await loadHealth();
  await loadProjects();
  const initial = parseHash();
  if (initial) {
    state.viewMode = initial.view;
    applyModeUi();
    if (state.projects.some((project) => project.folder === initial.folder)) {
      selectProject(initial.folder);
    }
  }
}

init();
