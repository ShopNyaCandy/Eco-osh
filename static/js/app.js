/**
 * EcoOsh frontend controller: manages the interactive Leaflet map,
 * RU/KY/EN live translations, user authentication, and citizen reports.
 */

const CATEGORY_KEYS = {
  air: { labelKey: "cat_full_air", shortKey: "cat_air" },
  water: { labelKey: "cat_full_water", shortKey: "cat_water" },
  soil_waste: { labelKey: "cat_full_soil_waste", shortKey: "cat_soil_waste" },
  noise_green: { labelKey: "cat_full_noise_green", shortKey: "cat_noise_green" },
};

const STATUS_KEYS = {
  good: "status_good",
  moderate: "status_moderate",
  unhealthy: "status_unhealthy",
  critical: "status_critical",
};

const REPORT_STATUS_KEYS = {
  open: "rep_open",
  in_progress: "rep_in_progress",
  resolved: "rep_resolved",
  rejected: "rep_rejected",
};

const STATUS_COLORS = {
  good: "#16a34a",
  moderate: "#ca8a04",
  unhealthy: "#ea580c",
  critical: "#dc2626",
};

const state = {
  category: "all",
  status: "all",
  search: "",
  showHeatmap: true,
  showReports: true,
  selectedStationId: null,
  isPickingLocation: false,
  stations: [],
  reports: [],
  currentUser: null,
  authMode: "login",
  openReportAfterAuth: false,
};

const BASEMAPS = {
  osm: {
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    attribution: "&copy; OpenStreetMap contributors",
  },
  satellite: {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{x}/{y}",
    attribution: "&copy; Esri World Imagery",
  },
  light: {
    url: "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png",
    attribution: "&copy; OpenStreetMap &copy; CARTO",
  },
};

const OSH_CENTER = [40.514, 72.8161];
const OSH_DEFAULT_ZOOM = 13;

let map = null;
let activeTileLayer = null;
let oshContextLayerGroup = null;
let stationLayerGroup = null;
let reportLayerGroup = null;
let heatLayer = null;
let trendChartInstance = null;
let searchDebounceTimer = null;

/** Escape untrusted text before inserting into HTML popups or templates. */
function escapeHtml(value) {
  const div = document.createElement("div");
  div.textContent = String(value ?? "");
  return div.innerHTML;
}

/** Fetch JSON from the Flask API with consistent error handling and language header. */
async function fetchJson(url, options = {}) {
  const headers = {
    "X-Lang": getCurrentLang(),
    ...(options.headers || {}),
  };
  const response = await fetch(url, { ...options, headers });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data;
}

function getCategoryText(category, kind = "shortKey") {
  const entry = CATEGORY_KEYS[category];
  return entry ? t(entry[kind], category) : category;
}

function getStatusText(status) {
  return t(STATUS_KEYS[status] || status, status);
}

function getReportStatusText(status) {
  return t(REPORT_STATUS_KEYS[status] || status, status);
}

/** Switch the active Leaflet tile basemap. */
function setBasemap(mode) {
  if (!map || !BASEMAPS[mode]) {
    return;
  }

  if (activeTileLayer) {
    map.removeLayer(activeTileLayer);
  }

  const config = BASEMAPS[mode];
  activeTileLayer = L.tileLayer(config.url, {
    attribution: config.attribution,
    maxZoom: 19,
  }).addTo(map);
}

/** Render interactive Osh geographic features (Ak-Buura River and key eco zones). */
function renderOshGeographicContext() {
  if (!oshContextLayerGroup) {
    return;
  }
  oshContextLayerGroup.clearLayers();

  const akBuuraPath = [
    [40.4705, 72.8125],
    [40.4785, 72.8112],
    [40.4955, 72.8075],
    [40.5115, 72.8022],
    [40.5205, 72.7998],
    [40.5345, 72.8045],
    [40.5515, 72.8124],
    [40.5645, 72.8168],
  ];

  const riverLine = L.polyline(akBuuraPath, {
    color: "#0284c7",
    weight: 4,
    opacity: 0.72,
    dashArray: "8, 4",
  });
  riverLine.bindTooltip(t("ak_buura_name"), { sticky: true });
  riverLine.bindPopup(
    `<div class="popup-title">${escapeHtml(t("ak_buura_name"))}</div><div class="popup-meta">${escapeHtml(t("ak_buura_desc"))}</div>`
  );
  riverLine.addTo(oshContextLayerGroup);

  const keyZones = [
    {
      name: t("zone_sulaiman_name"),
      note: t("zone_sulaiman_desc"),
      center: [40.5179, 72.7852],
      radius: 420,
      color: "#16a34a",
    },
    {
      name: t("zone_industrial_name"),
      note: t("zone_industrial_desc"),
      center: [40.5255, 72.8365],
      radius: 650,
      color: "#ea580c",
    },
  ];

  keyZones.forEach((zone) => {
    const circle = L.circle(zone.center, {
      radius: zone.radius,
      color: zone.color,
      weight: 1.5,
      opacity: 0.55,
      fillColor: zone.color,
      fillOpacity: 0.08,
    });
    circle.bindPopup(
      `<div class="popup-title">${escapeHtml(zone.name)}</div><div class="popup-meta">${escapeHtml(zone.note)}</div>`
    );
    circle.addTo(oshContextLayerGroup);
  });
}

/** Initialize the interactive Leaflet map centered on Osh, Kyrgyzstan. */
function initMap() {
  const params = new URLSearchParams(window.location.search);
  const focusLat = parseFloat(params.get("lat"));
  const focusLng = parseFloat(params.get("lng"));
  const hasFocus = Number.isFinite(focusLat) && Number.isFinite(focusLng);

  const initialCenter = hasFocus ? [focusLat, focusLng] : OSH_CENTER;
  const initialZoom = hasFocus ? 15 : OSH_DEFAULT_ZOOM;

  map = L.map("map", { zoomControl: true }).setView(initialCenter, initialZoom);

  setBasemap("osm");

  oshContextLayerGroup = L.layerGroup().addTo(map);
  stationLayerGroup = L.layerGroup().addTo(map);
  reportLayerGroup = L.layerGroup().addTo(map);

  renderOshGeographicContext();
  map.on("click", handleMapClick);

  window.addEventListener("resize", () => map && map.invalidateSize());
  setTimeout(() => map && map.invalidateSize(), 150);
}

/** Handle map clicks when the user is picking coordinates for a new report. */
function handleMapClick(event) {
  if (!state.isPickingLocation) {
    return;
  }

  document.getElementById("reportLat").value = event.latlng.lat.toFixed(6);
  document.getElementById("reportLng").value = event.latlng.lng.toFixed(6);

  stopPickMode();
  openReportModal();
}

function startPickMode() {
  state.isPickingLocation = true;
  document.getElementById("reportModal").classList.add("hidden");
  document.getElementById("pickModeBanner").classList.remove("hidden");
  document.getElementById("map").style.cursor = "crosshair";
}

function stopPickMode() {
  state.isPickingLocation = false;
  document.getElementById("pickModeBanner").classList.add("hidden");
  document.getElementById("map").style.cursor = "";
}

/** Sync top navigation auth controls with the current user session. */
function renderAuthState() {
  const guestControls = document.getElementById("guestAuthControls");
  const userControls = document.getElementById("userProfileControls");
  const adminLink = document.getElementById("adminNavLink");

  if (!state.currentUser) {
    guestControls.classList.remove("hidden");
    userControls.classList.add("hidden");
    adminLink.classList.add("hidden");
    return;
  }

  guestControls.classList.add("hidden");
  userControls.classList.remove("hidden");

  const name = state.currentUser.full_name || state.currentUser.email;
  document.getElementById("userDisplayName").textContent = name;
  document.getElementById("userAvatarInitial").textContent = name.charAt(0).toUpperCase();

  if (state.currentUser.role === "admin") {
    adminLink.classList.remove("hidden");
  } else {
    adminLink.classList.add("hidden");
  }
}

async function loadCurrentUser() {
  const data = await fetchJson("/api/auth/me");
  state.currentUser = data.user;
  renderAuthState();
}

function setAuthMode(mode) {
  state.authMode = mode;
  const isRegister = mode === "register";

  document.getElementById("tabLoginBtn").classList.toggle("active", !isRegister);
  document.getElementById("tabRegisterBtn").classList.toggle("active", isRegister);
  document.getElementById("fullNameGroup").classList.toggle("hidden", !isRegister);
  document.getElementById("authFullName").required = isRegister;
  document.getElementById("authSubmitBtn").textContent = t(isRegister ? "submit_register" : "submit_login");
  document.getElementById("authFeedback").classList.add("hidden");
}

function openAuthModal(mode = "login", hintMessage = "") {
  setAuthMode(mode);
  const hintEl = document.getElementById("authContextHint");
  if (hintMessage) {
    hintEl.textContent = hintMessage;
    hintEl.classList.remove("hidden");
  } else {
    hintEl.classList.add("hidden");
  }
  document.getElementById("authModal").classList.remove("hidden");
}

function closeAuthModal() {
  state.openReportAfterAuth = false;
  document.getElementById("authModal").classList.add("hidden");
}

async function handleAuthSubmit(event) {
  event.preventDefault();
  const feedbackEl = document.getElementById("authFeedback");
  feedbackEl.className = "form-feedback hidden";

  const isRegister = state.authMode === "register";
  const endpoint = isRegister ? "/api/auth/register" : "/api/auth/login";
  const payload = {
    email: document.getElementById("authEmail").value,
    password: document.getElementById("authPassword").value,
  };
  if (isRegister) {
    payload.full_name = document.getElementById("authFullName").value;
  }

  try {
    const result = await fetchJson(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    state.currentUser = result.user;
    renderAuthState();
    document.getElementById("authForm").reset();

    const shouldOpenReport = state.openReportAfterAuth;
    closeAuthModal();
    if (shouldOpenReport) {
      openReportModal();
    }
  } catch (error) {
    feedbackEl.textContent = error.message;
    feedbackEl.className = "form-feedback error";
  }
}

async function handleLogout() {
  await fetchJson("/api/auth/logout", { method: "POST" });
  state.currentUser = null;
  renderAuthState();
}

/** Load and display top-bar KPI summary metrics and live Osh weather. */
async function loadOverview(forceRefresh = false) {
  const params = new URLSearchParams({ lang: getCurrentLang() });
  if (forceRefresh) {
    params.set("refresh", "1");
  }

  const data = await fetchJson(`/api/overview?${params.toString()}`);
  const { summary, weather, live_mode: liveMode } = data;

  document.getElementById("kpiAirAqi").textContent = summary.average_air_aqi;
  document.getElementById("kpiWaterWqi").textContent = summary.average_water_wqi;
  document.getElementById("kpiAlerts").textContent = summary.active_alerts;
  document.getElementById("kpiReports").textContent = summary.citizen_reports_count;

  const weatherPill = document.getElementById("weatherPill");
  const weatherText = document.getElementById("weatherText");
  if (weather) {
    weatherText.textContent = `${weather.temperature_c}°C · ${weather.wind_speed_kmh} ${t("weather_wind_unit")} · ${weather.humidity_pct}%`;
    weatherPill.classList.remove("hidden");
  } else {
    weatherPill.classList.add("hidden");
  }

  const liveDot = document.getElementById("liveIndicatorDot");
  const liveLabel = document.getElementById("liveIndicatorLabel");
  liveDot.classList.toggle("offline", !liveMode);
  liveLabel.textContent = t(liveMode ? "live_badge" : "offline_badge");
}

/** Load stations matching current filters and update map + sidebar list. */
async function loadStations(forceRefresh = false) {
  const params = new URLSearchParams({
    lang: getCurrentLang(),
    category: state.category,
    status: state.status,
    search: state.search,
  });
  if (forceRefresh) {
    params.set("refresh", "1");
  }

  const data = await fetchJson(`/api/stations?${params.toString()}`);
  state.stations = data.stations;

  renderStationMarkers(data.stations);
  renderHeatmap(data.heat_points);
  renderStationList(data.stations);
}

/** Load citizen reports and render markers if enabled. */
async function loadReports() {
  const data = await fetchJson("/api/reports");
  state.reports = data.reports;
  renderReportMarkers(data.reports);
}

/** Render circle markers for monitoring stations on the map. */
function renderStationMarkers(stations) {
  stationLayerGroup.clearLayers();

  stations.forEach((station) => {
    const color = STATUS_COLORS[station.status] || "#64748b";
    const marker = L.circleMarker([station.lat, station.lng], {
      radius: 8,
      color: "#ffffff",
      weight: 2.5,
      fillColor: color,
      fillOpacity: 0.95,
    });

    const catShort = getCategoryText(station.category, "shortKey");
    marker.bindTooltip(
      `${escapeHtml(station.name)} (${escapeHtml(catShort)}: ${escapeHtml(station.score)} ${escapeHtml(station.score_label)})`,
      { direction: "top" }
    );

    marker.on("click", () => selectStation(station.id));
    marker.addTo(stationLayerGroup);
  });
}

/** Render or remove the Leaflet heatmap overlay based on toggle state. */
function renderHeatmap(heatPoints) {
  if (heatLayer) {
    map.removeLayer(heatLayer);
    heatLayer = null;
  }

  if (!state.showHeatmap || typeof L.heatLayer !== "function" || heatPoints.length === 0) {
    return;
  }

  heatLayer = L.heatLayer(heatPoints, {
    radius: 34,
    blur: 24,
    maxZoom: 15,
    gradient: {
      0.25: "#22c55e",
      0.5: "#eab308",
      0.75: "#f97316",
      1.0: "#ef4444",
    },
  }).addTo(map);
}

/** Render citizen report markers with localized popups. */
function renderReportMarkers(reports) {
  reportLayerGroup.clearLayers();
  if (!state.showReports) {
    return;
  }

  reports.forEach((report) => {
    const marker = L.circleMarker([report.lat, report.lng], {
      radius: 7,
      color: "#ffffff",
      weight: 2,
      fillColor: "#0284c7",
      fillOpacity: 0.92,
    });

    const categoryLabel = getCategoryText(report.category, "labelKey");
    const severityLabel = getStatusText(report.severity);
    const statusLabel = getReportStatusText(report.status);
    const noteHtml = report.admin_note
      ? `<p style="margin-top:6px;font-size:0.76rem;color:#059669;"><strong>${escapeHtml(t("comment_prefix"))}:</strong> ${escapeHtml(report.admin_note)}</p>`
      : "";

    const popupHtml = `
      <div class="popup-title">${escapeHtml(report.title)}</div>
      <div class="popup-meta">${escapeHtml(categoryLabel)} &middot; ${escapeHtml(severityLabel)} &middot; ${escapeHtml(statusLabel)}</div>
      <p style="margin-top:6px;font-size:0.8rem;line-height:1.4;">${escapeHtml(report.description)}</p>
      <div class="popup-meta" style="margin-top:6px;">${escapeHtml(t("author_prefix"))}: ${escapeHtml(report.author_name || t("default_author"))}</div>
      ${noteHtml}
    `;

    marker.bindPopup(popupHtml);
    marker.addTo(reportLayerGroup);
  });
}

/** Render filtered station cards inside the left sidebar. */
function renderStationList(stations) {
  const listEl = document.getElementById("stationList");
  const countBadge = document.getElementById("stationCountBadge");
  countBadge.textContent = stations.length;

  if (stations.length === 0) {
    listEl.innerHTML = `<p class="popup-meta">${escapeHtml(t("no_stations_match"))}</p>`;
    return;
  }

  listEl.innerHTML = stations
    .map((station) => {
      const catShort = getCategoryText(station.category, "shortKey");
      const statusLabel = getStatusText(station.status);
      const selectedClass = station.id === state.selectedStationId ? "selected" : "";
      return `
        <button class="station-card ${selectedClass}" data-station-id="${escapeHtml(station.id)}" type="button">
          <div class="station-card-top">
            <span class="station-card-title">${escapeHtml(station.name)}</span>
            <span class="status-badge status-${escapeHtml(station.status)}">${escapeHtml(statusLabel)}</span>
          </div>
          <div class="station-card-meta">
            <span>${escapeHtml(catShort)} &middot; ${escapeHtml(station.district)}</span>
            <span class="mono">${escapeHtml(station.score)} ${escapeHtml(station.score_label)}</span>
          </div>
        </button>
      `;
    })
    .join("");

  listEl.querySelectorAll(".station-card").forEach((card) => {
    card.addEventListener("click", () => selectStation(card.dataset.stationId));
  });
}

/** Open the station detail drawer, focus the map, and draw the trend chart. */
async function selectStation(stationId, shouldFly = true) {
  state.selectedStationId = stationId;
  renderStationList(state.stations);

  const data = await fetchJson(
    `/api/stations/${encodeURIComponent(stationId)}?lang=${encodeURIComponent(getCurrentLang())}`
  );
  const station = data.station;

  if (shouldFly) {
    map.flyTo([station.lat, station.lng], 14, { duration: 0.6 });
  }

  document.getElementById("detailCategory").textContent = getCategoryText(station.category, "labelKey");
  document.getElementById("detailName").textContent = station.name;
  document.getElementById("detailDistrict").textContent = station.district;

  const isLiveStation = station.data_source === "live";
  const observedTime = station.observed_at ? ` · ${station.observed_at.replace("T", " ")}` : "";
  document.getElementById("detailSourceMeta").textContent =
    `${t(isLiveStation ? "source_live" : "source_baseline")}${observedTime}`;

  document.getElementById("detailScoreLabel").textContent = station.score_label;
  document.getElementById("detailScoreValue").textContent = station.score;

  const badge = document.getElementById("detailStatusBadge");
  badge.textContent = getStatusText(station.status);
  badge.className = `status-badge status-${station.status}`;

  const metricsGrid = document.getElementById("detailMetricsGrid");
  metricsGrid.innerHTML = (station.metrics || [])
    .map(
      (metric) => `
      <div class="metric-tile">
        <div class="metric-label">${escapeHtml(metric.label)}</div>
        <div class="metric-value">${escapeHtml(metric.value)} <span class="popup-meta">${escapeHtml(metric.unit)}</span></div>
      </div>
    `
    )
    .join("");

  document.getElementById("detailSummary").textContent = station.summary;
  document.getElementById("detailRecommendation").textContent = station.recommendation;

  renderTrendChart(station);
  document.getElementById("detailDrawer").classList.remove("hidden");
}

/** Render or update the Chart.js line chart for a station. */
function renderTrendChart(station) {
  const canvas = document.getElementById("trendChart");
  if (!canvas || typeof Chart !== "function") {
    return;
  }

  if (trendChartInstance) {
    trendChartInstance.destroy();
  }

  const lineColor = STATUS_COLORS[station.status] || "#059669";
  trendChartInstance = new Chart(canvas, {
    type: "line",
    data: {
      labels: station.trend_labels || [],
      datasets: [
        {
          label: station.score_label,
          data: station.trend_values || [],
          borderColor: lineColor,
          backgroundColor: `${lineColor}1a`,
          fill: true,
          tension: 0.35,
          pointRadius: 3,
        },
      ],
    },
    options: {
      responsive: true,
      plugins: {
        legend: { display: false },
      },
      scales: {
        x: {
          ticks: { color: "#64748b", font: { size: 11 } },
          grid: { color: "rgba(15, 23, 42, 0.05)" },
        },
        y: {
          ticks: { color: "#64748b", font: { size: 11 } },
          grid: { color: "rgba(15, 23, 42, 0.05)" },
        },
      },
    },
  });
}

function handleOpenReportFlow() {
  if (!state.currentUser) {
    state.openReportAfterAuth = true;
    openAuthModal("register", t("auth_report_hint"));
    return;
  }
  openReportModal();
}

function openReportModal() {
  document.getElementById("reportFeedback").classList.add("hidden");
  document.getElementById("reportModal").classList.remove("hidden");
}

function closeReportModal() {
  document.getElementById("reportModal").classList.add("hidden");
}

/** Submit a new citizen environmental report to the Flask backend. */
async function handleReportSubmit(event) {
  event.preventDefault();
  const feedbackEl = document.getElementById("reportFeedback");
  feedbackEl.className = "form-feedback hidden";

  const payload = {
    title: document.getElementById("reportTitle").value,
    category: document.getElementById("reportCategory").value,
    severity: document.getElementById("reportSeverity").value,
    lat: Number(document.getElementById("reportLat").value),
    lng: Number(document.getElementById("reportLng").value),
    description: document.getElementById("reportDescription").value,
  };

  try {
    const result = await fetchJson("/api/reports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    feedbackEl.textContent = result.message;
    feedbackEl.className = "form-feedback success";

    document.getElementById("reportForm").reset();
    document.getElementById("reportLat").value = payload.lat.toFixed(6);
    document.getElementById("reportLng").value = payload.lng.toFixed(6);

    await Promise.all([loadReports(), loadOverview()]);
    map.flyTo([payload.lat, payload.lng], 14, { duration: 0.5 });

    setTimeout(() => closeReportModal(), 800);
  } catch (error) {
    feedbackEl.textContent = error.message;
    feedbackEl.className = "form-feedback error";
  }
}

/** Re-render all UI text and localized API data when language changes. */
async function handleLanguageChange() {
  applyTranslations("page_title_map");
  setAuthMode(state.authMode);
  renderOshGeographicContext();
  renderReportMarkers(state.reports);

  const tasks = [loadOverview(), loadStations()];
  if (state.selectedStationId) {
    tasks.push(selectStation(state.selectedStationId, false));
  }
  await Promise.all(tasks);
}

function bindPillGroup(containerId, stateKey, datasetKey) {
  const container = document.getElementById(containerId);
  container.querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      container.querySelectorAll(".pill").forEach((btn) => btn.classList.remove("active"));
      pill.classList.add("active");
      state[stateKey] = pill.dataset[datasetKey];
      loadStations();
    });
  });
}

function bindEvents() {
  bindLanguageSwitcher(handleLanguageChange);
  bindPillGroup("categoryFilters", "category", "category");
  bindPillGroup("statusFilters", "status", "status");

  document.getElementById("searchInput").addEventListener("input", (event) => {
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = setTimeout(() => {
      state.search = event.target.value;
      loadStations();
    }, 200);
  });

  document.getElementById("heatmapToggle").addEventListener("change", (event) => {
    state.showHeatmap = event.target.checked;
    loadStations();
  });

  document.getElementById("reportsToggle").addEventListener("change", (event) => {
    state.showReports = event.target.checked;
    renderReportMarkers(state.reports);
  });

  document.getElementById("closeDrawerBtn").addEventListener("click", () => {
    state.selectedStationId = null;
    document.getElementById("detailDrawer").classList.add("hidden");
    renderStationList(state.stations);
  });

  document.getElementById("sidebarToggleBtn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
    setTimeout(() => map && map.invalidateSize(), 220);
  });

  // Basemap switcher & reset view
  document.querySelectorAll(".map-mode-btn[data-basemap]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".map-mode-btn[data-basemap]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      setBasemap(btn.dataset.basemap);
    });
  });

  document.getElementById("resetMapViewBtn").addEventListener("click", () => {
    map.flyTo(OSH_CENTER, OSH_DEFAULT_ZOOM, { duration: 0.5 });
  });

  document.getElementById("refreshLiveBtn").addEventListener("click", async () => {
    const tasks = [loadOverview(true), loadStations(true), loadReports()];
    if (state.selectedStationId) {
      tasks.push(selectStation(state.selectedStationId, false));
    }
    await Promise.all(tasks);
  });

  // Auth events
  document.getElementById("openLoginBtn").addEventListener("click", () => openAuthModal("login"));
  document.getElementById("openRegisterBtn").addEventListener("click", () => openAuthModal("register"));
  document.getElementById("closeAuthModalBtn").addEventListener("click", closeAuthModal);
  document.getElementById("tabLoginBtn").addEventListener("click", () => setAuthMode("login"));
  document.getElementById("tabRegisterBtn").addEventListener("click", () => setAuthMode("register"));
  document.getElementById("authForm").addEventListener("submit", handleAuthSubmit);
  document.getElementById("logoutBtn").addEventListener("click", handleLogout);

  // Report events
  document.getElementById("openReportModalBtn").addEventListener("click", handleOpenReportFlow);
  document.getElementById("closeReportModalBtn").addEventListener("click", closeReportModal);
  document.getElementById("cancelReportBtn").addEventListener("click", closeReportModal);
  document.getElementById("pickOnMapBtn").addEventListener("click", startPickMode);
  document.getElementById("cancelPickBtn").addEventListener("click", () => {
    stopPickMode();
    openReportModal();
  });
  document.getElementById("reportForm").addEventListener("submit", handleReportSubmit);
}

/** Bootstrap the EcoOsh dashboard. */
async function bootstrap() {
  applyTranslations("page_title_map");
  setAuthMode("login");
  initMap();
  bindEvents();
  await Promise.all([loadCurrentUser(), loadOverview(), loadStations(), loadReports()]);
}

document.addEventListener("DOMContentLoaded", bootstrap);
