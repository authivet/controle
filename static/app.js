const state = {
  engines: [],
  currentEngine: null,
  allDefects: [],
  pendingPoint: null,
  editingDefectId: null,
  inspection: {
    type: "fan",
    view: "front",
  },
  settings: { items: {}, preferences: {} },
  fan: {
    zoom: 1,
    panX: 0,
    panY: 0,
    dragging: false,
    moved: false,
    ignoreClick: false,
    startX: 0,
    startY: 0,
    originPanX: 0,
    originPanY: 0,
    draggedDefectId: null,
  },
};

const priorityLabels = {
  critique: "Critique",
  haute: "Haute",
  normale: "Normale",
  basse: "Basse",
};

const defectStatusLabels = {
  serviceable: "Serviceable",
  repairable: "Repairable",
  out_of_tolerance: "Defect out of tolerance",
};

const movementLabels = {
  planifie: "Arrivée planifiée",
  present: "Présent en atelier",
  sorti: "Sorti de l’atelier",
};

const inspectionLabels = {
  "fan:front": "Fan blades · Front view",
  "fan:rear": "Fan blades · Rear view",
  "general:left": "Inspection générale · Left side",
  "general:right": "Inspection générale · Right side",
};

const inspectionViewLabels = {
  fan: { front: "Front view", rear: "Rear view" },
  general: { left: "Left side", right: "Right side" },
};

const elements = {
  views: document.querySelectorAll(".view"),
  engineList: document.querySelector("#engineList"),
  engineSearch: document.querySelector("#engineSearch"),
  engineCount: document.querySelector("#engineCount"),
  emptyState: document.querySelector("#emptyState"),
  workspace: document.querySelector("#engineWorkspace"),
  engineSerial: document.querySelector("#engineSerial"),
  engineModel: document.querySelector("#engineModel"),
  engineMeta: document.querySelector("#engineMeta"),
  engineStatus: document.querySelector("#engineStatus"),
  defectCount: document.querySelector("#defectCount"),
  criticalCount: document.querySelector("#criticalCount"),
  receivedAt: document.querySelector("#receivedAt"),
  prioritySelect: document.querySelector("#prioritySelect"),
  pdfButton: document.querySelector("#pdfButton"),
  currentDefects: document.querySelector("#currentDefects"),
  currentDefectBadge: document.querySelector("#currentDefectBadge"),
  allDefectsBadge: document.querySelector("#allDefectsBadge"),
  allDefectsTable: document.querySelector("#allDefectsTable"),
  canvas: document.querySelector("#fanCanvas"),
  zoomLevel: document.querySelector("#zoomLevel"),
  inspectionViewTitle: document.querySelector("#inspectionViewTitle"),
  inspectionCaption: document.querySelector("#inspectionCaption"),
  inspectionViewTabs: document.querySelector("#inspectionViewTabs"),
  defectModal: document.querySelector("#defectModal"),
  defectForm: document.querySelector("#defectForm"),
  defectTypeSelect: document.querySelector("#defectTypeSelect"),
  selectedBlade: document.querySelector("#selectedBlade"),
  positionHelp: document.querySelector("#positionHelp"),
  engineModal: document.querySelector("#engineModal"),
  engineForm: document.querySelector("#engineForm"),
  managementSearch: document.querySelector("#managementSearch"),
  managementTable: document.querySelector("#managementTable"),
  toast: document.querySelector("#toast"),
};

const ctx = elements.canvas.getContext("2d");
const profileImages = {
  left: new Image(),
  right: new Image(),
};
profileImages.left.src = "/static/assets/pw1500g-left-side.png";
profileImages.right.src = "/static/assets/pw1500g-right-side.png";
Object.values(profileImages).forEach((image) => image.addEventListener("load", () => {
  if (state.inspection.type === "general") drawInspectionView();
}));

document.querySelector("#today").textContent = new Intl.DateTimeFormat("fr-FR", {
  day: "2-digit",
  month: "short",
  year: "numeric",
}).format(new Date());

async function api(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let error = "Une erreur est survenue.";
    try {
      error = (await response.json()).error || error;
    } catch {
      // Keep the generic message for non-JSON failures.
    }
    throw new Error(error);
  }
  if (response.status === 204) return null;
  return response.json();
}

async function boot() {
  await Promise.all([loadSettings(), loadDashboard()]);
  navigate("home");
}

async function loadDashboard() {
  const [engines, defects] = await Promise.all([api("/api/engines"), api("/api/defects")]);
  state.engines = engines;
  state.allDefects = defects;
  renderHomeStats();
  renderEngineList();
  renderAllDefects();
  renderManagement();
}

async function loadSettings() {
  state.settings = await api("/api/settings");
  renderSettings();
  refreshDynamicSelects();
}

function navigate(view) {
  const viewId = `${view}View`;
  elements.views.forEach((item) => item.classList.toggle("hidden", item.id !== viewId));
  document.body.classList.toggle("inspection-mode", view === "inspection");
  document.body.classList.remove("show-detail");
  document.querySelectorAll(".header-nav button").forEach((button) => {
    button.classList.toggle("active", button.dataset.nav === view);
  });
  if (view === "inspection" && !state.currentEngine) {
    const first = state.engines.find((engine) => engine.movement_status === "present");
    if (first) selectEngine(first.id);
  }
  if (view === "management") renderManagement();
  if (view === "settings") renderSettings();
}

function renderHomeStats() {
  document.querySelector("#homePresentCount").textContent = state.engines.filter(
    (engine) => engine.movement_status === "present",
  ).length;
  document.querySelector("#homeCriticalCount").textContent = state.engines.filter(
    (engine) => engine.movement_status !== "sorti" && engine.priority === "critique",
  ).length;
  document.querySelector("#homeDefectCount").textContent = state.allDefects.length;
}

function renderEngineList() {
  const search = elements.engineSearch.value.trim().toLowerCase();
  const visible = state.engines.filter(
    (engine) =>
      engine.movement_status === "present" &&
      `${engine.serial_number} ${engine.model} ${engine.work_order} ${engine.customer}`
        .toLowerCase()
        .includes(search),
  );
  elements.engineCount.textContent = visible.length;
  elements.engineList.innerHTML = visible
    .map(
      (engine) => `
        <button class="engine-card priority-${engine.priority} ${
          state.currentEngine?.id === engine.id ? "active" : ""
        }" data-engine-id="${engine.id}">
          <div class="engine-card-top">
            <strong>${escapeHtml(engine.serial_number)}</strong>
            <span>${escapeHtml(priorityLabels[engine.priority])}</span>
          </div>
          <span>${escapeHtml(engine.model)} · ${escapeHtml(engine.work_order)}</span>
          <div class="engine-card-bottom">
            <small>${escapeHtml(engine.workshop_zone)}</small>
            <small class="defect-pill">${engine.defect_count} défaut(s)</small>
          </div>
        </button>
      `,
    )
    .join("");

  elements.engineList.querySelectorAll(".engine-card").forEach((button) => {
    button.addEventListener("click", () => selectEngine(Number(button.dataset.engineId)));
  });
}

async function selectEngine(engineId) {
  state.currentEngine = await api(`/api/engines/${engineId}`);
  resetFanView();
  elements.emptyState.classList.add("hidden");
  elements.workspace.classList.remove("hidden");
  document.body.classList.add("show-detail");
  renderEngineList();
  renderEngine();
}

function renderEngine() {
  const engine = state.currentEngine;
  if (!engine) return;

  elements.engineSerial.textContent = engine.serial_number;
  elements.engineModel.textContent = engine.model;
  elements.engineMeta.textContent = `${engine.work_order} · ${engine.customer} · ${engine.workshop_zone}`;
  elements.engineStatus.textContent = engine.status;
  elements.defectCount.textContent = engine.defect_count;
  elements.criticalCount.textContent = engine.critical_defect_count;
  elements.receivedAt.textContent = formatDate(engine.received_at);
  elements.prioritySelect.value = engine.priority;
  elements.pdfButton.href = `/api/engines/${engine.id}/report.pdf`;
  elements.currentDefectBadge.textContent = activeDefects().length;
  renderInspectionSwitcher();
  renderCurrentDefects();
  drawInspectionView();
}

function renderCurrentDefects() {
  const defects = activeDefects();
  if (!defects.length) {
    elements.currentDefects.innerHTML = `
      <div class="no-data">
        Aucun défaut enregistré.<br />
        Cliquez sur la vue affichée pour ajouter le premier point.
      </div>
    `;
    return;
  }

  elements.currentDefects.innerHTML = defects
    .map(
      (defect, index) => `
        <article class="defect-card">
          <div class="defect-card-top">
            <div><span class="defect-index">${index + 1}</span><strong>${escapeHtml(defectLocationLabel(defect))}</strong></div>
            <span class="defect-status-chip status-${defect.defect_status}">${escapeHtml(defectStatusLabels[defect.defect_status])}</span>
          </div>
          <h4>${escapeHtml(defect.defect_type)} · ${escapeHtml(defect.location)}</h4>
          <p>${escapeHtml(defect.observation || defect.comment || "Aucune observation complémentaire.")}</p>
          <div class="defect-card-footer">
            <span>${formatDateTime(defect.created_at)}</span>
            <span class="defect-actions">
              <button class="text-button edit-button" data-edit-defect="${defect.id}">Modifier</button>
              <button class="text-button" data-delete-defect="${defect.id}">Supprimer</button>
            </span>
          </div>
        </article>
      `,
    )
    .join("");

  elements.currentDefects.querySelectorAll("[data-delete-defect]").forEach((button) => {
    button.addEventListener("click", () => deleteDefect(Number(button.dataset.deleteDefect)));
  });
  elements.currentDefects.querySelectorAll("[data-edit-defect]").forEach((button) => {
    button.addEventListener("click", () => openDefectModal(Number(button.dataset.editDefect)));
  });
}

function renderAllDefects() {
  elements.allDefectsBadge.textContent = state.allDefects.length;
  if (!state.allDefects.length) {
    elements.allDefectsTable.innerHTML = `<tr><td colspan="6" class="no-data">Aucun défaut saisi dans l’atelier.</td></tr>`;
    return;
  }

  elements.allDefectsTable.innerHTML = state.allDefects
    .map(
      (defect) => `
        <tr>
          <td><strong>${escapeHtml(defect.serial_number)}</strong><br />${escapeHtml(defect.model)}</td>
          <td>${escapeHtml(defectViewLabel(defect))}</td>
          <td>${escapeHtml(defect.location)}</td>
          <td>${escapeHtml(defect.defect_type)}</td>
          <td><span class="defect-status-chip status-${defect.defect_status}">${escapeHtml(defectStatusLabels[defect.defect_status])}</span></td>
          <td>${formatDateTime(defect.created_at)}</td>
        </tr>
      `,
    )
    .join("");
}

function activeDefects() {
  return (state.currentEngine?.defects || []).filter(
    (defect) => defect.inspection_type === state.inspection.type && defect.view_side === state.inspection.view,
  );
}

function defectViewLabel(defect) {
  return inspectionLabels[`${defect.inspection_type}:${defect.view_side}`] || "Fan blades · Front view";
}

function defectLocationLabel(defect) {
  return defect.inspection_type === "fan" ? `Ailette ${defect.blade_number}` : defectViewLabel(defect);
}

function renderInspectionSwitcher() {
  document.querySelectorAll("[data-inspection-type]").forEach((button) => {
    button.classList.toggle("active", button.dataset.inspectionType === state.inspection.type);
  });
  const views = inspectionViewLabels[state.inspection.type];
  elements.inspectionViewTabs.innerHTML = Object.entries(views)
    .map(([key, label]) => `<button class="${key === state.inspection.view ? "active" : ""}" data-view-side="${key}">${label}</button>`)
    .join("");
  elements.inspectionViewTabs.querySelectorAll("[data-view-side]").forEach((button) => {
    button.addEventListener("click", () => switchInspectionView(button.dataset.viewSide));
  });
  const label = inspectionLabels[`${state.inspection.type}:${state.inspection.view}`];
  elements.inspectionViewTitle.textContent = label;
  elements.inspectionCaption.textContent =
    state.inspection.type === "fan"
      ? `18 ailettes · ${inspectionViewLabels.fan[state.inspection.view]}`
      : `PW1500G · ${inspectionViewLabels.general[state.inspection.view]}`;
}

function switchInspectionType(type) {
  state.inspection.type = type;
  state.inspection.view = type === "fan" ? "front" : "left";
  resetFanView();
  renderEngine();
}

function switchInspectionView(view) {
  state.inspection.view = view;
  resetFanView();
  renderEngine();
}

function drawInspectionView() {
  const canvas = elements.canvas;
  const size = canvas.width;
  const center = size / 2;
  ctx.clearRect(0, 0, size, size);

  ctx.save();
  ctx.translate(center + state.fan.panX, center + state.fan.panY);
  ctx.scale(state.fan.zoom, state.fan.zoom);
  ctx.translate(-center, -center);
  if (state.inspection.type === "fan") {
    drawFanArtwork(size, state.inspection.view === "rear");
  } else {
    drawProfileArtwork(size, state.inspection.view);
  }
  activeDefects().forEach((defect, index) => {
    drawMarker(defect.x * size, defect.y * size, index + 1, defect.defect_status);
  });
  ctx.restore();
  elements.zoomLevel.textContent = `${Math.round(state.fan.zoom * 100)} %`;
  elements.canvas.classList.toggle("zoomed", state.fan.zoom > 1);
}

function drawFanArtwork(size, reverse) {
  const center = size / 2;
  const outerRadius = size * 0.42;
  ctx.save();
  ctx.translate(center, center);

  const gradient = ctx.createRadialGradient(0, 0, outerRadius * 0.2, 0, 0, outerRadius * 1.05);
  gradient.addColorStop(0, "#24495a");
  gradient.addColorStop(0.33, "#dde9eb");
  gradient.addColorStop(1, "#8caab1");
  ctx.beginPath();
  ctx.arc(0, 0, outerRadius * 1.08, 0, Math.PI * 2);
  ctx.fillStyle = gradient;
  ctx.fill();
  ctx.lineWidth = 4 / state.fan.zoom;
  ctx.strokeStyle = "#6c9199";
  ctx.stroke();

  for (let index = 0; index < 18; index += 1) {
    const direction = reverse ? -1 : 1;
    const start = radians(direction * index * 20 - 88);
    const end = radians(direction * index * 20 - 73);
    const inner = outerRadius * 0.31;
    const outer = outerRadius * 0.96;
    ctx.beginPath();
    ctx.moveTo(Math.cos(start) * inner, Math.sin(start) * inner);
    ctx.bezierCurveTo(
      Math.cos(start - 0.04) * outer * 0.78,
      Math.sin(start - 0.04) * outer * 0.78,
      Math.cos(start - 0.07) * outer,
      Math.sin(start - 0.07) * outer,
      Math.cos(end) * outer,
      Math.sin(end) * outer,
    );
    ctx.lineTo(Math.cos(end - 0.06) * inner, Math.sin(end - 0.06) * inner);
    ctx.closePath();
    const bladeGradient = ctx.createLinearGradient(
      Math.cos(start) * inner,
      Math.sin(start) * inner,
      Math.cos(end) * outer,
      Math.sin(end) * outer,
    );
    bladeGradient.addColorStop(0, "#a5c0c5");
    bladeGradient.addColorStop(0.56, "#dfe9e9");
    bladeGradient.addColorStop(1, "#8ba9af");
    ctx.fillStyle = bladeGradient;
    ctx.fill();
    ctx.strokeStyle = "#668d95";
    ctx.lineWidth = 2 / state.fan.zoom;
    ctx.stroke();

    const labelAngle = radians(direction * index * 20 - 81);
    ctx.fillStyle = "#456974";
    ctx.font = `700 ${16 / state.fan.zoom}px Manrope`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(
      String(index + 1),
      Math.cos(labelAngle) * outerRadius * 1.16,
      Math.sin(labelAngle) * outerRadius * 1.16,
    );
  }

  const hub = ctx.createRadialGradient(-30, -35, 15, 0, 0, outerRadius * 0.33);
  hub.addColorStop(0, "#eff5f6");
  hub.addColorStop(0.35, "#87aab1");
  hub.addColorStop(1, "#284b5d");
  ctx.beginPath();
  ctx.arc(0, 0, outerRadius * 0.32, 0, Math.PI * 2);
  ctx.fillStyle = hub;
  ctx.fill();
  ctx.lineWidth = 4 / state.fan.zoom;
  ctx.strokeStyle = "#17374b";
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(0, 0, outerRadius * 0.16, 0, Math.PI * 2);
  ctx.fillStyle = "#d7e4e5";
  ctx.fill();
  ctx.lineWidth = 3 / state.fan.zoom;
  ctx.strokeStyle = "#72949c";
  ctx.stroke();
  ctx.restore();
}

function drawProfileArtwork(size, side) {
  const image = profileImages[side];
  ctx.fillStyle = "#e7eef1";
  ctx.fillRect(0, 0, size, size);
  if (!image.complete || !image.naturalWidth) return;
  const ratio = Math.min(size / image.naturalWidth, size / image.naturalHeight);
  const width = image.naturalWidth * ratio;
  const height = image.naturalHeight * ratio;
  ctx.drawImage(image, (size - width) / 2, (size - height) / 2, width, height);
}

function drawMarker(x, y, index, defectStatus) {
  const color = {
    serviceable: "#2f8b68",
    repairable: "#e37b2e",
    out_of_tolerance: "#941f38",
  }[defectStatus] || "#941f38";
  const radius = 10 / state.fan.zoom;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.lineWidth = 3 / state.fan.zoom;
  ctx.strokeStyle = "#fff";
  ctx.stroke();
  ctx.fillStyle = "#fff";
  ctx.font = `800 ${11 / state.fan.zoom}px Manrope`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(String(index), x, y + 0.5 / state.fan.zoom);
}

function handleFanClick(event) {
  if (!state.currentEngine) return;
  if (state.fan.ignoreClick) {
    state.fan.ignoreClick = false;
    return;
  }
  const point = canvasPoint(event);
  const mapped = mapToFan(point.x, point.y);
  const x = mapped.x / elements.canvas.width;
  const y = mapped.y / elements.canvas.height;
  if (!isValidInspectionPoint(x, y)) {
    showToast(
      state.inspection.type === "fan"
        ? "Placez le point sur une ailette ou sur la couronne du fan."
        : "Placez le point sur le profil du moteur.",
    );
    return;
  }

  const blade = nearestBlade(x, y);
  state.pendingPoint = { x, y, blade };
  openDefectModal();
}

function canvasPoint(event) {
  const rect = elements.canvas.getBoundingClientRect();
  return {
    x: ((event.clientX - rect.left) / rect.width) * elements.canvas.width,
    y: ((event.clientY - rect.top) / rect.height) * elements.canvas.height,
  };
}

function mapToFan(x, y) {
  const center = elements.canvas.width / 2;
  return {
    x: (x - center - state.fan.panX) / state.fan.zoom + center,
    y: (y - center - state.fan.panY) / state.fan.zoom + center,
  };
}

function nearestBlade(x, y) {
  const angle = (Math.atan2(y - 0.5, x - 0.5) * 180) / Math.PI;
  return ((Math.round((angle + 90) / 20) % 18) + 18) % 18 + 1;
}

function zoomFan(nextZoom, focus = { x: elements.canvas.width / 2, y: elements.canvas.height / 2 }) {
  if (nextZoom <= 1) {
    resetFanView();
    return;
  }
  const center = elements.canvas.width / 2;
  const mapped = mapToFan(focus.x, focus.y);
  state.fan.zoom = Math.min(Math.max(nextZoom, 1), 3);
  state.fan.panX = focus.x - center - (mapped.x - center) * state.fan.zoom;
  state.fan.panY = focus.y - center - (mapped.y - center) * state.fan.zoom;
  drawInspectionView();
}

function resetFanView() {
  state.fan.zoom = 1;
  state.fan.panX = 0;
  state.fan.panY = 0;
  state.fan.ignoreClick = false;
  if (state.currentEngine) drawInspectionView();
}

function handleFanPointerDown(event) {
  const point = canvasPoint(event);
  const marker = findMarkerAt(point.x, point.y);
  if (marker) {
    state.fan.draggedDefectId = marker.id;
    state.fan.dragging = true;
    state.fan.moved = false;
    state.fan.startX = event.clientX;
    state.fan.startY = event.clientY;
    elements.canvas.setPointerCapture(event.pointerId);
    return;
  }
  if (state.fan.zoom <= 1) return;
  state.fan.dragging = true;
  state.fan.moved = false;
  state.fan.startX = event.clientX;
  state.fan.startY = event.clientY;
  state.fan.originPanX = state.fan.panX;
  state.fan.originPanY = state.fan.panY;
  elements.canvas.setPointerCapture(event.pointerId);
}

function handleFanPointerMove(event) {
  if (!state.fan.dragging) return;
  if (state.fan.draggedDefectId) {
    const point = canvasPoint(event);
    const mapped = mapToFan(point.x, point.y);
    const x = Math.min(Math.max(mapped.x / elements.canvas.width, 0), 1);
    const y = Math.min(Math.max(mapped.y / elements.canvas.height, 0), 1);
    const defect = state.currentEngine.defects.find((item) => item.id === state.fan.draggedDefectId);
    if (!defect || !isValidInspectionPoint(x, y)) return;
    state.fan.moved ||= Math.hypot(event.clientX - state.fan.startX, event.clientY - state.fan.startY) > 3;
    defect.x = x;
    defect.y = y;
    defect.blade_number = nearestBlade(x, y);
    drawInspectionView();
    return;
  }
  const rect = elements.canvas.getBoundingClientRect();
  const ratio = elements.canvas.width / rect.width;
  const dx = (event.clientX - state.fan.startX) * ratio;
  const dy = (event.clientY - state.fan.startY) * ratio;
  state.fan.moved ||= Math.hypot(dx, dy) > 4;
  state.fan.panX = state.fan.originPanX + dx;
  state.fan.panY = state.fan.originPanY + dy;
  drawInspectionView();
}

async function handleFanPointerUp(event) {
  if (!state.fan.dragging) return;
  state.fan.dragging = false;
  const draggedDefectId = state.fan.draggedDefectId;
  state.fan.draggedDefectId = null;
  state.fan.ignoreClick = state.fan.moved || Boolean(draggedDefectId);
  elements.canvas.releasePointerCapture(event.pointerId);
  if (!draggedDefectId) return;
  if (!state.fan.moved) {
    openDefectModal(draggedDefectId);
    return;
  }
  const defect = state.currentEngine.defects.find((item) => item.id === draggedDefectId);
  try {
    await api(`/api/defects/${draggedDefectId}/position`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ x: defect.x, y: defect.y, blade_number: defect.blade_number }),
    });
    await refreshCurrentEngine();
    showToast("Position du défaut mise à jour.");
  } catch (error) {
    await refreshCurrentEngine();
    showToast(error.message);
  }
}

function findMarkerAt(x, y) {
  const center = elements.canvas.width / 2;
  return activeDefects().find((defect) => {
    const markerX = center + state.fan.panX + (defect.x * elements.canvas.width - center) * state.fan.zoom;
    const markerY = center + state.fan.panY + (defect.y * elements.canvas.height - center) * state.fan.zoom;
    return Math.hypot(x - markerX, y - markerY) <= 18;
  });
}

function isValidInspectionPoint(x, y) {
  if (state.inspection.type === "general") {
    return x >= 0.04 && x <= 0.96 && y >= 0.2 && y <= 0.8;
  }
  const distance = Math.hypot(x - 0.5, y - 0.5);
  return distance <= 0.47 && distance >= 0.09;
}

function openDefectModal(defectId = null) {
  const defect = state.currentEngine?.defects.find((item) => item.id === defectId);
  state.editingDefectId = defect?.id || null;
  if (defect) {
    state.pendingPoint = { x: defect.x, y: defect.y, blade: defect.blade_number };
  }
  elements.defectForm.reset();
  refreshDynamicSelects();
  document.querySelector("#modalTitle").textContent = defect ? "Modifier le défaut" : "Ajouter un défaut";
  elements.selectedBlade.textContent =
    state.inspection.type === "fan"
      ? `Ailette ${state.pendingPoint.blade} · ${inspectionViewLabels.fan[state.inspection.view]}`
      : `PW1500G · ${inspectionViewLabels.general[state.inspection.view]}`;
  elements.positionHelp.textContent =
    state.inspection.type === "fan"
      ? "Point positionné sur la vue fan"
      : "Point positionné sur le profil moteur";
  if (defect) {
    elements.defectForm.elements.location.value = defect.location;
    elements.defectForm.elements.defect_type.value = defect.defect_type;
    elements.defectForm.elements.defect_status.value = defect.defect_status;
    elements.defectForm.elements.observation.value = defect.observation || "";
    elements.defectForm.elements.comment.value = defect.comment || "";
  }
  openModal("defectModal");
}

async function saveDefect(event) {
  event.preventDefault();
  if (!state.currentEngine || !state.pendingPoint) return;
  const formData = new FormData(elements.defectForm);
  formData.set("x", state.pendingPoint.x);
  formData.set("y", state.pendingPoint.y);
  formData.set("blade_number", state.pendingPoint.blade);
  formData.set("inspection_type", state.inspection.type);
  formData.set("view_side", state.inspection.view);
  try {
    const isEditing = Boolean(state.editingDefectId);
    await api(
      state.editingDefectId
        ? `/api/defects/${state.editingDefectId}`
        : `/api/engines/${state.currentEngine.id}/defects`,
      { method: state.editingDefectId ? "PUT" : "POST", body: formData },
    );
    closeModal("defectModal");
    await refreshCurrentEngine();
    showToast(isEditing ? "Défaut mis à jour." : "Défaut enregistré dans la fiche moteur.");
  } catch (error) {
    showToast(error.message);
  }
}

async function updatePriority() {
  if (!state.currentEngine) return;
  try {
    await api(`/api/engines/${state.currentEngine.id}/priority`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ priority: elements.prioritySelect.value }),
    });
    await refreshCurrentEngine();
    showToast("Priorité mise à jour.");
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteDefect(defectId) {
  if (!window.confirm("Supprimer ce défaut de la fiche moteur ?")) return;
  try {
    await api(`/api/defects/${defectId}`, { method: "DELETE" });
    await refreshCurrentEngine();
    showToast("Défaut supprimé.");
  } catch (error) {
    showToast(error.message);
  }
}

async function refreshCurrentEngine() {
  const engineId = state.currentEngine.id;
  await loadDashboard();
  await selectEngine(engineId);
}

function renderManagement() {
  const search = elements.managementSearch.value.trim().toLowerCase();
  const visible = state.engines.filter((engine) =>
    `${engine.serial_number} ${engine.model} ${engine.work_order} ${engine.customer} ${engine.workshop_zone}`
      .toLowerCase()
      .includes(search),
  );
  document.querySelector("#presentCount").textContent = state.engines.filter((engine) => engine.movement_status === "present").length;
  document.querySelector("#plannedCount").textContent = state.engines.filter((engine) => engine.movement_status === "planifie").length;
  document.querySelector("#releasedCount").textContent = state.engines.filter((engine) => engine.movement_status === "sorti").length;
  document.querySelector("#managementCriticalCount").textContent = state.engines.filter(
    (engine) => engine.movement_status !== "sorti" && engine.priority === "critique",
  ).length;

  elements.managementTable.innerHTML = visible
    .map(
      (engine) => `
        <tr>
          <td><strong>${escapeHtml(engine.serial_number)}</strong><br />${escapeHtml(engine.manufacturer)} · ${escapeHtml(engine.model)}</td>
          <td>${escapeHtml(engine.customer)}<br /><small>${escapeHtml(engine.work_order)}</small></td>
          <td>${escapeHtml(engine.workshop_zone)}</td>
          <td><span class="movement-chip movement-${engine.movement_status}">${escapeHtml(movementLabels[engine.movement_status])}</span></td>
          <td>${escapeHtml(engine.status)}</td>
          <td><span class="priority-chip priority-chip-${engine.priority}">${escapeHtml(priorityLabels[engine.priority])}</span></td>
          <td><button class="table-action" data-edit-engine="${engine.id}">Modifier</button></td>
        </tr>
      `,
    )
    .join("");
  elements.managementTable.querySelectorAll("[data-edit-engine]").forEach((button) => {
    button.addEventListener("click", () => openEngineModal(Number(button.dataset.editEngine)));
  });
}

function openEngineModal(engineId = null) {
  elements.engineForm.reset();
  refreshDynamicSelects();
  const engine = state.engines.find((item) => item.id === engineId);
  document.querySelector("#engineModalTitle").textContent = engine ? "Modifier la fiche moteur" : "Ajouter un moteur";
  document.querySelector("#deleteEngineButton").classList.toggle("hidden", !engine);
  document.querySelector("#engineIdInput").value = engine?.id || "";
  document.querySelector("#serialNumberInput").value = engine?.serial_number || "";
  document.querySelector("#manufacturerInput").value = engine?.manufacturer || "Pratt & Whitney";
  document.querySelector("#engineModelInput").value = engine?.model || settingValues("engine_models")[0]?.label || "";
  document.querySelector("#workOrderInput").value = engine?.work_order || "";
  document.querySelector("#customerInput").value = engine?.customer || "";
  document.querySelector("#workshopZoneInput").value = engine?.workshop_zone || settingValues("workshop_zones")[0]?.label || "";
  document.querySelector("#engineStatusInput").value = engine?.status || settingValues("workshop_statuses")[0]?.label || "";
  document.querySelector("#enginePriorityInput").value = engine?.priority || state.settings.preferences.default_priority || "normale";
  document.querySelector("#receivedAtInput").value = engine?.received_at || new Date().toISOString().slice(0, 10);
  document.querySelector("#movementStatusInput").value = engine?.movement_status || "present";
  document.querySelector("#plannedExitAtInput").value = engine?.planned_exit_at || "";
  document.querySelector("#engineNotesInput").value = engine?.notes || "";
  openModal("engineModal");
}

async function saveEngine(event) {
  event.preventDefault();
  const engineId = document.querySelector("#engineIdInput").value;
  const payload = {
    serial_number: document.querySelector("#serialNumberInput").value,
    manufacturer: document.querySelector("#manufacturerInput").value,
    model: document.querySelector("#engineModelInput").value,
    work_order: document.querySelector("#workOrderInput").value,
    customer: document.querySelector("#customerInput").value,
    workshop_zone: document.querySelector("#workshopZoneInput").value,
    status: document.querySelector("#engineStatusInput").value,
    priority: document.querySelector("#enginePriorityInput").value,
    received_at: document.querySelector("#receivedAtInput").value,
    movement_status: document.querySelector("#movementStatusInput").value,
    planned_exit_at: document.querySelector("#plannedExitAtInput").value,
    notes: document.querySelector("#engineNotesInput").value,
  };
  try {
    await api(engineId ? `/api/engines/${engineId}` : "/api/engines", {
      method: engineId ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    closeModal("engineModal");
    await loadDashboard();
    showToast(engineId ? "Fiche moteur mise à jour." : "Moteur ajouté au parc.");
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteEngine() {
  const engineId = document.querySelector("#engineIdInput").value;
  if (!engineId || !window.confirm("Supprimer définitivement cette fiche moteur et ses défauts ?")) return;
  try {
    await api(`/api/engines/${engineId}`, { method: "DELETE" });
    if (state.currentEngine?.id === Number(engineId)) state.currentEngine = null;
    closeModal("engineModal");
    await loadDashboard();
    showToast("Fiche moteur supprimée.");
  } catch (error) {
    showToast(error.message);
  }
}

function settingValues(category) {
  return state.settings.items[category] || [];
}

function refreshDynamicSelects() {
  fillSelect(elements.defectTypeSelect, settingValues("defect_types"), "Sélectionner");
  fillSelect(document.querySelector("#engineModelInput"), settingValues("engine_models"));
  fillSelect(document.querySelector("#workshopZoneInput"), settingValues("workshop_zones"));
  fillSelect(document.querySelector("#engineStatusInput"), settingValues("workshop_statuses"));
}

function fillSelect(select, items, placeholder = null) {
  if (!select) return;
  const selected = select.value;
  select.innerHTML = `${placeholder !== null ? `<option value="">${escapeHtml(placeholder)}</option>` : ""}${items
    .map((item) => `<option value="${escapeHtml(item.label)}">${escapeHtml(item.label)}</option>`)
    .join("")}`;
  if ([...select.options].some((option) => option.value === selected)) select.value = selected;
}

function renderSettings() {
  const preferences = state.settings.preferences || {};
  document.querySelector("#workshopNameInput").value = preferences.workshop_name || "";
  document.querySelector("#defaultPriorityInput").value = preferences.default_priority || "normale";
  document.querySelector("#inspectionNoteInput").value = preferences.inspection_note || "";
  renderSettingList("defectTypesList", "defect_types");
  renderSettingList("engineModelsList", "engine_models");
  renderSettingList("workshopZonesList", "workshop_zones");
  renderSettingList("workshopStatusesList", "workshop_statuses");
}

function renderSettingList(elementId, category) {
  const container = document.querySelector(`#${elementId}`);
  container.innerHTML = settingValues(category)
    .map(
      (item) => `
        <div class="setting-item">
          <span>${escapeHtml(item.label)}</span>
          ${category === "engine_models" ? '<strong class="fixed-setting">Fixe</strong>' : `<button data-delete-setting="${item.id}" title="Supprimer">×</button>`}
        </div>
      `,
    )
    .join("");
  container.querySelectorAll("[data-delete-setting]").forEach((button) => {
    button.addEventListener("click", () => deleteSettingItem(Number(button.dataset.deleteSetting)));
  });
}

async function addSettingItem(event) {
  event.preventDefault();
  const input = event.currentTarget.querySelector("input");
  try {
    await api("/api/settings/items", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category: event.currentTarget.dataset.settingCategory, label: input.value }),
    });
    input.value = "";
    await loadSettings();
    showToast("Valeur ajoutée à la configuration.");
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteSettingItem(itemId) {
  if (!window.confirm("Retirer cette valeur des listes proposées ?")) return;
  try {
    await api(`/api/settings/items/${itemId}`, { method: "DELETE" });
    await loadSettings();
    showToast("Valeur retirée de la configuration.");
  } catch (error) {
    showToast(error.message);
  }
}

async function savePreferences(event) {
  event.preventDefault();
  try {
    state.settings = await api("/api/settings/preferences", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        workshop_name: document.querySelector("#workshopNameInput").value,
        default_priority: document.querySelector("#defaultPriorityInput").value,
        inspection_note: document.querySelector("#inspectionNoteInput").value,
      }),
    });
    renderSettings();
    showToast("Préférences enregistrées.");
  } catch (error) {
    showToast(error.message);
  }
}

function openModal(modalId) {
  document.querySelector(`#${modalId}`).classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function closeModal(modalId) {
  if (modalId === "defectModal") {
    state.pendingPoint = null;
    state.editingDefectId = null;
  }
  document.querySelector(`#${modalId}`).classList.add("hidden");
  document.body.style.overflow = "";
}

function showToast(message) {
  elements.toast.textContent = message;
  elements.toast.classList.remove("hidden");
  clearTimeout(showToast.timeout);
  showToast.timeout = setTimeout(() => elements.toast.classList.add("hidden"), 3500);
}

function formatDate(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat("fr-FR").format(new Date(value));
}

function formatDateTime(value) {
  return new Intl.DateTimeFormat("fr-FR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function radians(degrees) {
  return (degrees * Math.PI) / 180;
}

function escapeHtml(value) {
  const node = document.createElement("div");
  node.textContent = String(value ?? "");
  return node.innerHTML;
}

document.querySelectorAll("[data-nav]").forEach((button) => button.addEventListener("click", () => navigate(button.dataset.nav)));
document.querySelectorAll("[data-inspection-type]").forEach((button) => {
  button.addEventListener("click", () => switchInspectionType(button.dataset.inspectionType));
});
document.querySelectorAll("[data-close-modal]").forEach((button) => {
  button.addEventListener("click", () => closeModal(button.dataset.closeModal));
});
document.querySelectorAll(".setting-add-form").forEach((form) => form.addEventListener("submit", addSettingItem));
elements.engineSearch.addEventListener("input", renderEngineList);
elements.managementSearch.addEventListener("input", renderManagement);
elements.canvas.addEventListener("click", handleFanClick);
elements.canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  zoomFan(state.fan.zoom + (event.deltaY < 0 ? 0.25 : -0.25), canvasPoint(event));
});
elements.canvas.addEventListener("pointerdown", handleFanPointerDown);
elements.canvas.addEventListener("pointermove", handleFanPointerMove);
elements.canvas.addEventListener("pointerup", handleFanPointerUp);
elements.canvas.addEventListener("pointercancel", handleFanPointerUp);
document.querySelector("#zoomIn").addEventListener("click", () => zoomFan(state.fan.zoom + 0.25));
document.querySelector("#zoomOut").addEventListener("click", () => zoomFan(state.fan.zoom - 0.25));
document.querySelector("#zoomReset").addEventListener("click", resetFanView);
elements.prioritySelect.addEventListener("change", updatePriority);
elements.defectForm.addEventListener("submit", saveDefect);
elements.engineForm.addEventListener("submit", saveEngine);
document.querySelector("#addEngineButton").addEventListener("click", () => openEngineModal());
document.querySelector("#deleteEngineButton").addEventListener("click", deleteEngine);
document.querySelector("#preferencesForm").addEventListener("submit", savePreferences);
document.querySelector("#mobileBack").addEventListener("click", () => document.body.classList.remove("show-detail"));
window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((modal) => closeModal(modal.id));
});

boot().catch((error) => showToast(error.message));
