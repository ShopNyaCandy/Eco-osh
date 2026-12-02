/**
 * EcoOsh admin moderation controller: manages administrator login gate,
 * RU/KY/EN live translations, citizen report moderation, and user directory.
 */

const CATEGORY_KEY_MAP = {
  air: "cat_air",
  water: "cat_water",
  soil_waste: "cat_soil_waste",
  noise_green: "cat_noise_green",
};

const SEVERITY_KEY_MAP = {
  good: "sev_low",
  moderate: "status_moderate",
  unhealthy: "status_unhealthy",
  critical: "status_critical",
};

const ROLE_KEY_MAP = {
  admin: "role_admin",
  user: "role_user",
};

const LOCALE_MAP = {
  ru: "ru-RU",
  ky: "ky-KG",
  en: "en-US",
};

let adminSearchTimer = null;
let cachedReports = [];
let cachedUsers = [];
let lastSessionUser = null;

function escapeHtml(value) {
  const div = document.createElement("div");
  div.textContent = String(value ?? "");
  return div.innerHTML;
}

function formatDate(isoString) {
  if (!isoString) return "—";
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) return isoString;
  return parsed.toLocaleString(LOCALE_MAP[getCurrentLang()] || "ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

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

function showActionFeedback(message, isError = false) {
  const el = document.getElementById("adminActionFeedback");
  el.textContent = message;
  el.className = `form-feedback ${isError ? "error" : "success"}`;
}

/** Check current session and toggle between admin login gate and dashboard. */
async function checkAdminSession() {
  const data = await fetchJson("/api/auth/me");
  const user = data.user;
  lastSessionUser = user;

  const gate = document.getElementById("adminLoginGate");
  const content = document.getElementById("adminDashboardContent");
  const pill = document.getElementById("adminUserPill");
  const gateMsg = document.getElementById("adminGateMessage");

  if (!user || user.role !== "admin") {
    gate.classList.remove("hidden");
    content.classList.add("hidden");
    pill.classList.add("hidden");
    gateMsg.textContent = user ? t("admin_gate_non_admin") : t("admin_gate_msg");
    return;
  }

  gate.classList.add("hidden");
  content.classList.remove("hidden");
  pill.classList.remove("hidden");

  const displayName = user.full_name || user.email;
  document.getElementById("adminDisplayName").textContent = displayName;
  document.getElementById("adminAvatarInitial").textContent = displayName.charAt(0).toUpperCase();

  await Promise.all([loadAdminReports(), loadAdminUsers()]);
}

/** Load filtered reports and summary counters for the admin panel. */
async function loadAdminReports() {
  const params = new URLSearchParams({
    search: document.getElementById("adminSearchInput").value,
    status: document.getElementById("adminStatusFilter").value,
    category: document.getElementById("adminCategoryFilter").value,
    severity: document.getElementById("adminSeverityFilter").value,
  });

  const data = await fetchJson(`/api/admin/reports?${params.toString()}`);
  cachedReports = data.reports;
  renderAdminStats(data.stats);
  renderReportsTable(cachedReports);
}

function renderAdminStats(stats) {
  document.getElementById("statTotal").textContent = stats.total;
  document.getElementById("statOpen").textContent = stats.open;
  document.getElementById("statInProgress").textContent = stats.in_progress;
  document.getElementById("statResolved").textContent = stats.resolved;
  document.getElementById("statUsers").textContent = stats.users_count;
}

function renderReportsTable(reports) {
  const tbody = document.getElementById("adminReportsTableBody");

  if (reports.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="5" style="text-align:center;color:var(--text-secondary);padding:24px;">
          ${escapeHtml(t("no_reports_match"))}
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = reports
    .map((report) => {
      const catLabel = t(CATEGORY_KEY_MAP[report.category] || report.category, report.category);
      const sevLabel = t(SEVERITY_KEY_MAP[report.severity] || report.severity, report.severity);
      const authorEmail = report.author_email ? `<div class="popup-meta">${escapeHtml(report.author_email)}</div>` : "";
      const mapHref = `/?lat=${encodeURIComponent(report.lat)}&lng=${encodeURIComponent(report.lng)}`;

      return `
        <tr data-report-id="${escapeHtml(report.id)}">
          <td>
            <div class="report-title-cell">${escapeHtml(report.title)}</div>
            <div class="report-desc-cell">${escapeHtml(report.description)}</div>
            <div style="margin-top:6px;">
              <a class="btn btn-ghost btn-sm mono" href="${mapHref}" style="padding:2px 6px;">
                ${escapeHtml(report.lat.toFixed(4))}, ${escapeHtml(report.lng.toFixed(4))} &rarr; ${escapeHtml(t("to_map_link"))}
              </a>
            </div>
          </td>
          <td>
            <div style="font-weight:500;">${escapeHtml(report.author_name || t("default_author"))}</div>
            ${authorEmail}
            <div class="popup-meta" style="margin-top:4px;">${escapeHtml(formatDate(report.created_at))}</div>
          </td>
          <td>
            <div>${escapeHtml(catLabel)}</div>
            <div style="margin-top:5px;">
              <span class="status-badge status-${escapeHtml(report.severity)}">${escapeHtml(sevLabel)}</span>
            </div>
          </td>
          <td>
            <div style="display:flex;flex-direction:column;gap:6px;">
              <select class="text-input js-status-select">
                <option value="open" ${report.status === "open" ? "selected" : ""}>${escapeHtml(t("rep_open"))}</option>
                <option value="in_progress" ${report.status === "in_progress" ? "selected" : ""}>${escapeHtml(t("rep_in_progress"))}</option>
                <option value="resolved" ${report.status === "resolved" ? "selected" : ""}>${escapeHtml(t("rep_resolved"))}</option>
                <option value="rejected" ${report.status === "rejected" ? "selected" : ""}>${escapeHtml(t("rep_rejected"))}</option>
              </select>
              <input
                type="text"
                class="text-input admin-note-input js-note-input"
                placeholder="${escapeHtml(t("admin_note_placeholder"))}"
                value="${escapeHtml(report.admin_note || "")}"
              />
            </div>
          </td>
          <td>
            <div class="row-actions">
              <button class="btn btn-primary btn-sm js-save-report" type="button">${escapeHtml(t("save_btn"))}</button>
              <button class="btn btn-danger-ghost btn-sm js-delete-report" type="button">${escapeHtml(t("delete_btn"))}</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll(".js-save-report").forEach((btn) => {
    btn.addEventListener("click", () => handleSaveReport(btn.closest("tr")));
  });
  tbody.querySelectorAll(".js-delete-report").forEach((btn) => {
    btn.addEventListener("click", () => handleDeleteReport(btn.closest("tr")));
  });
}

async function handleSaveReport(row) {
  const reportId = row.dataset.reportId;
  const status = row.querySelector(".js-status-select").value;
  const adminNote = row.querySelector(".js-note-input").value;

  try {
    const result = await fetchJson(`/api/admin/reports/${encodeURIComponent(reportId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, admin_note: adminNote }),
    });
    showActionFeedback(result.message);
    await loadAdminReports();
  } catch (error) {
    showActionFeedback(error.message, true);
  }
}

async function handleDeleteReport(row) {
  const reportId = row.dataset.reportId;
  if (!window.confirm(t("confirm_delete"))) {
    return;
  }

  try {
    const result = await fetchJson(`/api/admin/reports/${encodeURIComponent(reportId)}`, {
      method: "DELETE",
    });
    showActionFeedback(result.message);
    await loadAdminReports();
  } catch (error) {
    showActionFeedback(error.message, true);
  }
}

/** Load registered accounts directory for administrators. */
async function loadAdminUsers() {
  const data = await fetchJson("/api/admin/users");
  cachedUsers = data.users;
  renderUsersTable(cachedUsers);
}

function renderUsersTable(users) {
  const tbody = document.getElementById("adminUsersTableBody");

  tbody.innerHTML = users
    .map(
      (user) => `
      <tr>
        <td style="font-weight:600;">${escapeHtml(user.full_name)}</td>
        <td class="mono" style="font-size:0.8rem;">${escapeHtml(user.email)}</td>
        <td>
          <span class="status-badge ${user.role === "admin" ? "status-resolved" : "status-moderate"}">
            ${escapeHtml(t(ROLE_KEY_MAP[user.role] || user.role, user.role))}
          </span>
        </td>
        <td class="mono">${escapeHtml(user.reports_count)}</td>
        <td class="popup-meta">${escapeHtml(formatDate(user.created_at))}</td>
      </tr>
    `
    )
    .join("");
}

function handleAdminLanguageChange() {
  applyTranslations("page_title_admin");
  const gateMsg = document.getElementById("adminGateMessage");
  if (lastSessionUser && lastSessionUser.role !== "admin") {
    gateMsg.textContent = t("admin_gate_non_admin");
  }
  renderReportsTable(cachedReports);
  renderUsersTable(cachedUsers);
}

function bindEvents() {
  bindLanguageSwitcher(handleAdminLanguageChange);

  document.getElementById("adminLoginForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const feedback = document.getElementById("adminLoginFeedback");
    feedback.className = "form-feedback hidden";

    try {
      await fetchJson("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: document.getElementById("adminEmail").value,
          password: document.getElementById("adminPassword").value,
        }),
      });
      await checkAdminSession();
    } catch (error) {
      feedback.textContent = error.message;
      feedback.className = "form-feedback error";
    }
  });

  document.getElementById("adminLogoutBtn").addEventListener("click", async () => {
    await fetchJson("/api/auth/logout", { method: "POST" });
    await checkAdminSession();
  });

  document.getElementById("adminSearchInput").addEventListener("input", () => {
    clearTimeout(adminSearchTimer);
    adminSearchTimer = setTimeout(loadAdminReports, 200);
  });

  ["adminStatusFilter", "adminCategoryFilter", "adminSeverityFilter"].forEach((id) => {
    document.getElementById(id).addEventListener("change", loadAdminReports);
  });

  document.getElementById("refreshAdminBtn").addEventListener("click", loadAdminReports);

  document.getElementById("tabReportsView").addEventListener("click", () => {
    document.getElementById("tabReportsView").classList.add("active");
    document.getElementById("tabUsersView").classList.remove("active");
    document.getElementById("reportsPanel").classList.remove("hidden");
    document.getElementById("usersPanel").classList.add("hidden");
  });

  document.getElementById("tabUsersView").addEventListener("click", () => {
    document.getElementById("tabUsersView").classList.add("active");
    document.getElementById("tabReportsView").classList.remove("active");
    document.getElementById("usersPanel").classList.remove("hidden");
    document.getElementById("reportsPanel").classList.add("hidden");
  });
}

document.addEventListener("DOMContentLoaded", () => {
  applyTranslations("page_title_admin");
  bindEvents();
  checkAdminSession();
});
