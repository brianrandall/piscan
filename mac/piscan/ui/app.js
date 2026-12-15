// piScan Mac web app — read-only project browser + three.js point preview.
// Vanilla ES module, no build step, offline assets served by `piscan serve`.

import * as THREE from "three";
import { GLTFLoader } from "/vendor/loaders/GLTFLoader.js";

const $ = (id) => document.getElementById(id);

const state = {
  projects: [],
  selectedProject: null,
  detail: null,
  selectedSession: null,
  loadingPoints: false,
  viewMode: "cloud", // cloud | model | plan
  planFolder: null,
  planDoc: null,
  modelFolder: null,
  modelLayers: new Map(),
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
    $("healthDot").className = "dot ok";
    $("dataRoot").textContent = health.data_root;
    $("dataRoot").title = health.data_root;
  } catch (error) {
    $("healthDot").className = "dot bad";
    $("dataRoot").textContent = "server offline";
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
  state.selectedProject = folder;
  state.planFolder = null;
  state.planDoc = null;
  state.modelFolder = null;
  $("welcome").hidden = true;
  $("projectView").hidden = false;
  try {
    state.detail = await api(`/api/projects/${encodeURIComponent(folder)}`);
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
    if (session.map_source) bits.push(`map: ${session.map_source}`);
    if (session.raw_bytes) bits.push(bytes(session.raw_bytes));
    if (bits.length) nameCell.append(h("div", "cell-sub", bits.join(" · ")));
    row.append(nameCell);

    const typeCell = h("td");
    const sessionType = session.scan_type || project.scan_type;
    typeCell.append(badge(sessionType || "unset", typeKind(sessionType)));
    const sourceBits = [session.source || "unknown"];
    if (session.map_source) sourceBits.push("registered map");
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
      state.selectedSession = session.folder;
      if (state.viewMode === "cloud") await selectSession(session);
      else await setViewMode("cloud");
    });
    actionCell.append(button);
    row.append(actionCell);
    body.append(row);
  }
}

function renderSite(project) {
  const body = $("siteBody");
  clear(body);
  const site = project.site;
  const badgeNode = $("siteBadge");
  if (!site) {
    badgeNode.textContent = "none";
    body.append(
      h(
        "p",
        "empty",
        "No site.json yet. Run `piscan site build` for an exterior project; interior projects will use their own model path.",
      ),
    );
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

  const note = h("p", "note");
  note.append(
    document.createTextNode("Source: "),
    h("span", "code-path", `${project.folder}/site.json`),
  );
  body.append(note);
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
        "Empty. Drop a capture export here — e.g. a 3D Model Anything room ZIP or another point-cloud bundle.",
      ),
    );
  } else {
    const list = h("ul", "entries");
    for (const entry of project.inbox) {
      const item = h("li");
      item.append(h("span", "entry-icon", entry.kind === "folder" ? "▸" : "•"));
      item.append(h("span", "entry-name", entry.name));
      const meta = [];
      if (entry.kind === "folder") meta.push(`${entry.files ?? 0} files`);
      meta.push(bytes(entry.bytes));
      meta.push(elapsed(entry.modified_utc));
      item.append(h("span", "entry-meta", meta.join(" · ")));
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
  $("viewerMessage").hidden = plan;
  if (!plan) $("planLegend").hidden = true;
  $("viewerHint").textContent = plan
    ? "2D plan derived from site.json · +Y up · imperial to 1/16 in · profiles at the lowest measured slice"
    : model
      ? "3D geometry from site.glb (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset"
      : "raw point preview (Three.js) · drag to orbit · shift-drag or right-drag to pan · scroll to zoom · double-click to reset";
}

function showPlanMessage(message) {
  clear($("planSvg"));
  $("planLegend").hidden = true;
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
    showPlanMessage(
      "No site.json in this project yet — build the exterior site model first.",
    );
    return;
  }
  try {
    const document = await api(
      `/api/projects/${encodeURIComponent(project.folder)}/site`,
    );
    state.planFolder = project.folder;
    state.planDoc = document;
    renderPlan();
  } catch (error) {
    state.planFolder = null;
    state.planDoc = null;
    showPlanMessage(`cannot load site.json: ${error.message}`);
  }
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

function renderPlan() {
  const project = state.detail;
  const document = state.planDoc;
  if (!project || !document || state.planFolder !== project.folder) return;
  const svg = $("planSvg");
  clear(svg);
  $("planMessage").hidden = true;
  $("planDimsLabel").hidden = false;
  $("planPlanesLabel").hidden = false;
  $("resetView").disabled = true;

  const showDimensions = $("planDims").checked;
  const showPlanes = $("planPlanes").checked;
  const ground = document.ground || {};
  const trees = Array.isArray(document.trees) ? document.trees : [];
  const structures = Array.isArray(document.structures) ? document.structures : [];
  const rawBounds = Array.isArray(ground.bounds) ? ground.bounds : [];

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

  const treeSlices = trees.map((tree) => {
    const slices = Array.isArray(tree.profile?.slices)
      ? tree.profile.slices
          .filter((slice) => slice && Number.isFinite(Number(slice.z)))
          .slice()
          .sort((a, b) => Number(a.z) - Number(b.z))
      : [];
    return slices[0] || null;
  });

  trees.forEach((tree, index) => {
    if (Array.isArray(tree.centre)) expand(tree.centre[0], tree.centre[1]);
    const slice = treeSlices[index];
    if (slice && Array.isArray(slice.centre) && Array.isArray(slice.radii)) {
      const cx = Number(slice.centre[0]);
      const cy = Number(slice.centre[1]);
      const radiusMax = Math.max(...slice.radii.map(Number), 0);
      expand(cx - radiusMax, cy - radiusMax);
      expand(cx + radiusMax, cy + radiusMax);
    }
  });
  if (showPlanes) {
    for (const plane of structures) {
      for (const corner of plane.corners || []) expand(corner[0], corner[1]);
    }
  }
  // No trees and no usable ground bounds: last chance is the planes.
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
        .map((corner) => {
          const [px, py] = [Number(corner[0]), Number(corner[1])];
          return `${tx(px).toFixed(2)},${ty(py).toFixed(2)}`;
        })
        .join(" ");
      svg.append(svgNode("polygon", { class: "structure", points }));
    }
  }

  trees.forEach((tree, index) => {
    const slice = treeSlices[index];
    let centre = Array.isArray(tree.centre)
      ? [Number(tree.centre[0]), Number(tree.centre[1])]
      : [0, 0];
    let radii = null;
    if (slice && Array.isArray(slice.centre) && Array.isArray(slice.radii)) {
      centre = [Number(slice.centre[0]), Number(slice.centre[1])];
      radii = slice.radii.map(Number);
    }
    const sx = tx(centre[0]);
    const sy = ty(centre[1]);

    if (radii && radii.length >= 3) {
      const points = radii
        .map((radius, bin) => {
          const angle = (bin / radii.length) * Math.PI * 2;
          const px = tx(centre[0] + radius * Math.cos(angle));
          const py = ty(centre[1] + radius * Math.sin(angle));
          return `${px.toFixed(2)},${py.toFixed(2)}`;
        })
        .join(" ");
      svg.append(svgNode("polygon", { class: "trunk", points }));
    } else {
      const radius = Number.isFinite(tree.diameter_at_base_m)
        ? tree.diameter_at_base_m / 2
        : 0.2;
      svg.append(
        svgNode("circle", {
          class: "trunk",
          cx: sx.toFixed(2),
          cy: sy.toFixed(2),
          r: Math.max(2, radius * scale).toFixed(2),
        }),
      );
    }
    svg.append(
      svgNode("line", {
        class: "trunk-centre",
        x1: (sx - 5).toFixed(2),
        y1: sy.toFixed(2),
        x2: (sx + 5).toFixed(2),
        y2: sy.toFixed(2),
      }),
      svgNode("line", {
        class: "trunk-centre",
        x1: sx.toFixed(2),
        y1: (sy - 5).toFixed(2),
        x2: sx.toFixed(2),
        y2: (sy + 5).toFixed(2),
      }),
    );

    const side = sx > W / 2 ? -1 : 1;
    const labelX = sx + side * 12;
    const labelBaseY = sy - 11 - (index % 4) * 5;
    const treeId = String(tree.id || `T${index + 1}`);
    svg.append(
      svgNode("line", {
        class: "leader",
        x1: sx.toFixed(2),
        y1: sy.toFixed(2),
        x2: labelX.toFixed(2),
        y2: labelBaseY.toFixed(2),
      }),
      svgNode(
        "text",
        {
          class: "plan-label",
          x: labelX.toFixed(2),
          y: labelBaseY.toFixed(2),
          "text-anchor": side > 0 ? "start" : "end",
        },
        treeId,
      ),
    );
  });

  // Dimensions live in a side legend so they stay readable when trees cluster.
  const legend = $("planLegend");
  clear(legend);
  legend.hidden = !(showDimensions && trees.length > 0);
  if (showDimensions && trees.length > 0) {
    legend.append(h("h4", "", `Trunk dimensions (${trees.length})`));
    trees.forEach((tree, index) => {
      const slice = treeSlices[index];
      const platform = tree.platform || {};
      const row = h("div", "legend-tree");
      const head = h("div", "lt-head");
      head.append(h("span", "lt-id", String(tree.id || `T${index + 1}`)));
      head.append(
        badge(
          platform.measured ? "measured" : "inferred",
          platform.measured ? "ok" : "warn",
        ),
      );
      row.append(head);

      const line1 = [];
      if (Number.isFinite(tree.diameter_at_base_m)) {
        line1.push(`base Ø ${imperial(tree.diameter_at_base_m)}`);
      }
      if (Number.isFinite(tree.measured_top_z)) {
        line1.push(`measured to ${imperial(tree.measured_top_z)}`);
      }
      row.append(h("div", "lt-line", line1.join(" · ") || "no dimensions"));

      const line2 = [];
      if (Number.isFinite(platform.height_m)) {
        line2.push(`platform ${imperial(platform.height_m)}`);
      }
      if (Number.isFinite(platform.radius_m)) {
        line2.push(`r ${imperial(platform.radius_m)}`);
      }
      if (slice && Number.isFinite(Number(slice.z))) {
        line2.push(`profile z ${imperial(Number(slice.z))}`);
      }
      row.append(h("div", "lt-line", line2.join(" · ")));
      legend.append(row);
    });
  }

  const barFeet = niceScaleFeet(scale);
  const barMetres = barFeet * 0.3048;
  const barPixels = barMetres * scale;
  const barX = 34;
  const barY = H - 27;
  svg.append(
    svgNode("line", {
      class: "scale-bar",
      x1: barX,
      y1: barY,
      x2: (barX + barPixels).toFixed(1),
      y2: barY,
    }),
    svgNode("line", {
      class: "scale-bar",
      x1: barX,
      y1: barY - 4,
      x2: barX,
      y2: barY + 4,
    }),
    svgNode("line", {
      class: "scale-bar",
      x1: (barX + barPixels).toFixed(1),
      y1: barY - 4,
      x2: (barX + barPixels).toFixed(1),
      y2: barY + 4,
    }),
    svgNode(
      "text",
      { class: "plan-title", x: barX, y: barY - 8 },
      imperial(barMetres),
    ),
  );
  svg.append(
    svgNode(
      "text",
      { class: "plan-title", x: 34, y: 32 },
      `${document.site_name || project.site_name} · imperial (ft-in) · +Y up`,
    ),
    svgNode("text", { class: "north", x: W - 34, y: 31, "text-anchor": "end" }, "N ↑"),
  );

  $("viewInfo").textContent = `2D site plan · ${trees.length} tree${trees.length === 1 ? "" : "s"} · ${ground.method || "—"} ground · profiles at lowest measured slice`;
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

async function loadModel(project) {
  viewer.setEmpty();
  $("viewerMessage").hidden = true;
  $("resetView").disabled = true;
  $("viewInfo").textContent = "loading 3D model…";
  $("viewState").hidden = true;
  state.modelFolder = null;
  state.modelLayers = new Map();
  if (!project.site) {
    showModelMessage(
      "No 3D model in this project yet — it needs a built site.json and site.glb.",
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
      object.material = modelMaterial(canonical);
      if (!layers.has(canonical)) layers.set(canonical, []);
      layers.get(canonical).push(object);
    });
    viewer.setModel(root);
    state.modelFolder = project.folder;
    state.modelLayers = layers;
    for (const input of document.querySelectorAll("[data-model-layer]")) {
      const name = input.dataset.modelLayer;
      const label = input.closest("label");
      if (label) label.hidden = !layers.has(name);
      for (const mesh of layers.get(name) || []) mesh.visible = input.checked;
    }
    $("viewerMessage").hidden = true;
    $("modelTools").hidden = false;
    $("resetView").disabled = false;
    const stateNode = $("viewState");
    stateNode.className = "badge info";
    stateNode.textContent = "from site.glb";
    stateNode.hidden = false;
    $("viewInfo").textContent = `3D model · ${meshCount} mesh${meshCount === 1 ? "" : "es"} · Three.js`;
  } catch (error) {
    showModelMessage(`cannot load site.glb: ${error.message}`);
  }
}

async function setViewMode(mode) {
  if (!["cloud", "model", "plan"].includes(mode)) return;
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
  state.selectedSession = session.folder;
  if (state.detail) renderSessions(state.detail);
  $("viewInfo").textContent = `${session.name} — loading points…`;
  const stateNode = $("viewState");
  stateNode.hidden = true;
  const messageNode = $("viewerMessage");
  messageNode.hidden = true;
  $("viewerMessage").textContent = "";

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  let response;
  try {
    response = await fetch(
      `/api/projects/${encodeURIComponent(state.detail.folder)}/sessions/${encodeURIComponent(session.folder)}/points?max=150000`,
      { signal: controller.signal },
    );
  } catch (error) {
    clearTimeout(timer);
    const message =
      error.name === "AbortError" ? "preview timed out" : "preview unavailable";
    showViewerProblem(message);
    return;
  }
  clearTimeout(timer);

  if (!response.ok) {
    const text = await response.text();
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
  const truncated = response.headers.get("X-Point-Truncated") === "1";
  if (pointFrame === "sensor") {
    stateNode.className = `badge ${posed ? "ok" : "warn"}`;
    stateNode.textContent = posed
      ? `registered preview · ${framePair[0]}/${framePair[1]} frames posed`
      : `unregistered preview — sensor frames stacked at origin`;
  } else {
    stateNode.className = "badge info";
    stateNode.textContent = "world-frame preview";
  }
  stateNode.hidden = false;

  const parts = [session.name];
  if (session.source) parts.push(session.source);
  parts.push(`${count(header.count)} points${truncated ? " (sampled)" : ""}`);
  if (header.count === 0) {
    messageNode.textContent = "No points in this session.";
    messageNode.hidden = false;
    parts.push("empty");
  }
  $("viewInfo").textContent = parts.join(" · ");
}

function showViewerProblem(message) {
  viewer.setEmpty();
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
      setModel() {},
      clearPoints() {},
      setEmpty() {},
      reset() {},
      state() {
        return null;
      },
    };
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0x0b0e13, 1);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(55, 1, 0.01, 500);
  camera.up.set(0, 0, 1);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x334155, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 2.4);
  sun.position.set(80, 40, 160);
  scene.add(sun);

  let home = { yaw: -0.7, pitch: 0.45, dist: 2.4, target: [0, 0, 0] };
  const cameraState = { ...home, target: [0, 0, 0] };
  const FOV = (55 * Math.PI) / 180;
  const MIN_DIST = 0.001;
  const MAX_DIST = 200_000;
  let dirty = true;
  let points = null;
  let model = null;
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
    renderer.render(scene, camera);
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
  canvas.addEventListener("pointerdown", (event) => {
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
  };

  return {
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
    setModel(root) {
      disposePoints();
      disposeModel();
      model = root;
      scene.add(model);
      model.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(model);
      if (box.isEmpty()) {
        home = { yaw: -0.7, pitch: 0.45, dist: 2.4, target: [0, 0, 0] };
      } else {
        const center = box.getCenter(new THREE.Vector3());
        const size = box.getSize(new THREE.Vector3());
        const radius = Math.max(size.length() / 2, 0.5);
        home = {
          yaw: -0.7,
          pitch: 0.45,
          dist: radius * 1.6,
          target: [center.x, center.y, center.z],
        };
      }
      reset();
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
  if (state.viewMode === "plan" && state.planDoc) renderPlan();
});
$("planPlanes").addEventListener("change", () => {
  if (state.viewMode === "plan" && state.planDoc) renderPlan();
});
for (const input of document.querySelectorAll("[data-model-layer]")) {
  input.addEventListener("change", () => {
    if (state.viewMode !== "model" || !state.modelFolder) return;
    const meshes = state.modelLayers.get(input.dataset.modelLayer) || [];
    for (const mesh of meshes) mesh.visible = input.checked;
  });
}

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
