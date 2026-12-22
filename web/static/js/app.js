(function () {
    "use strict";

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute("content") || "" : "";
    }

    function escapeHtml(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    async function apiFetch(url, options = {}) {
        const opts = Object.assign({ credentials: "same-origin" }, options);
        const headers = new Headers(opts.headers || {});
        const method = (opts.method || "GET").toUpperCase();
        if (method !== "GET" && method !== "HEAD") {
            headers.set("X-CSRF-Token", getCsrfToken());
            if (opts.body && !headers.has("Content-Type")) {
                headers.set("Content-Type", "application/json");
            }
        }
        opts.headers = headers;

        const resp = await fetch(url, opts);
        let data = null;
        try {
            data = await resp.json();
        } catch (err) {
            data = { ok: false, error: "Invalid JSON response from server." };
        }
        if (!resp.ok && data && !data.error) {
            data.error = `HTTP ${resp.status}`;
        }
        return { ok: resp.ok, status: resp.status, data };
    }

    function showToast(message, type = "info") {
        const container = document.getElementById("toastContainer");
        if (!container) return;
        const el = document.createElement("div");
        el.className = `toast ${type}`;
        el.textContent = message;
        container.appendChild(el);
        setTimeout(() => {
            el.remove();
        }, 4200);
    }

    function showConfirmModal(title, message, proceedLabel = "Confirm") {
        return new Promise((resolve) => {
            const modal = document.getElementById("confirmModal");
            const titleEl = document.getElementById("confirmModalTitle");
            const msgEl = document.getElementById("confirmModalMessage");
            const cancelBtn = document.getElementById("confirmCancelBtn");
            const proceedBtn = document.getElementById("confirmProceedBtn");

            titleEl.textContent = title;
            msgEl.textContent = message;
            proceedBtn.textContent = proceedLabel;
            modal.classList.remove("hidden");

            const cleanup = (result) => {
                modal.classList.add("hidden");
                cancelBtn.removeEventListener("click", onCancel);
                proceedBtn.removeEventListener("click", onProceed);
                resolve(result);
            };
            const onCancel = () => cleanup(false);
            const onProceed = () => cleanup(true);

            cancelBtn.addEventListener("click", onCancel);
            proceedBtn.addEventListener("click", onProceed);
        });
    }

    function openImageModal(src, title, metaText = "") {
        const modal = document.getElementById("imageModal");
        const img = document.getElementById("imageModalImg");
        const titleEl = document.getElementById("imageModalTitle");
        const metaEl = document.getElementById("imageModalMeta");
        if (!modal || !img) return;
        img.src = src;
        titleEl.textContent = title || "AI Detection Snapshot";
        metaEl.textContent = metaText;
        modal.classList.remove("hidden");
    }

    function formatTimestamp(isoStr) {
        if (!isoStr) return "--";
        const dt = new Date(isoStr);
        if (Number.isNaN(dt.getTime())) return isoStr;
        return dt.toLocaleString("vi-VN");
    }

    function formatUptime(totalSec) {
        const s = Math.max(0, Number(totalSec) || 0);
        const hrs = Math.floor(s / 3600);
        const mins = Math.floor((s % 3600) / 60);
        const secs = s % 60;
        return [hrs, mins, secs].map((v) => String(v).padStart(2, "0")).join(":");
    }

    function setPillTone(pill, tone) {
        if (!pill) return;
        pill.classList.remove("ok", "danger", "warn", "cyan");
        if (tone) pill.classList.add(tone);
    }

    function updateHeaderStatus(snapshot) {
        const mqttPill = document.getElementById("hdrMqttPill");
        const mqttText = document.getElementById("hdrMqttText");
        const espPill = document.getElementById("hdrEsp32Pill");
        const espText = document.getElementById("hdrEsp32Text");
        const modePill = document.getElementById("hdrModePill");
        const modeText = document.getElementById("hdrModeText");

        if (!snapshot) return;

        const mStatus = snapshot.mqtt.status;
        mqttText.textContent = mStatus;
        setPillTone(mqttPill, mStatus === "Connected" ? "ok" : mStatus === "Connecting" ? "warn" : "danger");

        const eStatus = snapshot.esp32.status;
        espText.textContent = eStatus;
        setPillTone(espPill, eStatus === "Connected" ? "ok" : "warn");

        const mode = snapshot.system.security_mode;
        modeText.textContent = mode;
        if (snapshot.system.alarm === "ON") {
            setPillTone(modePill, "danger");
        } else if (mode === "ARMED") {
            setPillTone(modePill, "ok");
        } else if (mode === "DISARMED") {
            setPillTone(modePill, "cyan");
        } else {
            setPillTone(modePill, "warn");
        }
    }

    function badgeClassForEvent(eventType) {
        if (eventType === "ALARM_ON" || eventType === "AI_PERSON") return "badge-danger";
        if (eventType === "AI_ERROR" || eventType === "AI_TIMEOUT" || eventType === "MQTT_DISCONNECTED") return "badge-warn";
        if (eventType === "ARM" || eventType === "AI_NO_PERSON" || eventType === "MQTT_RECONNECTED" || eventType === "MQTT_CONNECTED") return "badge-ok";
        if (eventType === "RESET" || eventType === "PIR_MOTION") return "badge-cyan";
        return "badge-muted";
    }

    // Shared status bus for pages
    const statusListeners = [];
    function onStatusUpdate(fn) {
        statusListeners.push(fn);
    }

    async function pollGlobalStatus() {
        try {
            const { ok, data } = await apiFetch("/api/status");
            if (ok && data) {
                updateHeaderStatus(data);
                statusListeners.forEach((fn) => fn(data));
            }
        } catch (err) {
            // Silent retry on next cycle
        }
    }

    // ==============================================
    // HISTORY PAGE CONTROLLER
    // ==============================================
    function initHistoryPage() {
        const state = { page: 1, perPage: 15, totalPages: 1 };
        const form = document.getElementById("historyFilterForm");
        const tbody = document.getElementById("historyTableBody");
        const typeSelect = document.getElementById("filterEventType");
        const prevBtn = document.getElementById("btnPrevPage");
        const nextBtn = document.getElementById("btnNextPage");
        const pageInfo = document.getElementById("historyPageInfo");
        const totalInfo = document.getElementById("historyTotalInfo");
        const clearBtn = document.getElementById("btnClearHistory");
        const resetBtn = document.getElementById("btnResetFilters");

        async function loadHistory() {
            const params = new URLSearchParams({
                page: String(state.page),
                per_page: String(state.perPage),
            });
            const df = document.getElementById("filterDateFrom").value;
            const dt = document.getElementById("filterDateTo").value;
            const et = typeSelect.value;
            const q = document.getElementById("filterSearch").value.trim();

            if (df) params.set("date_from", df);
            if (dt) params.set("date_to", dt);
            if (et && et !== "ALL") params.set("event_type", et);
            if (q) params.set("search", q);

            const { ok, data } = await apiFetch(`/api/history?${params.toString()}`);
            if (!ok || !data.ok) {
                showToast("Failed to load event history.", "error");
                return;
            }

            // Populate event types dropdown without losing selection
            const currentVal = typeSelect.value;
            if (Array.isArray(data.event_types)) {
                typeSelect.innerHTML = '<option value="ALL">ALL EVENTS</option>';
                data.event_types.forEach((t) => {
                    const opt = document.createElement("option");
                    opt.value = t;
                    opt.textContent = t;
                    typeSelect.appendChild(opt);
                });
                typeSelect.value = currentVal || "ALL";
            }

            state.totalPages = data.total_pages || 1;
            pageInfo.textContent = `Page ${data.page} / ${state.totalPages}`;
            totalInfo.textContent = `${data.total} total events`;
            prevBtn.disabled = data.page <= 1;
            nextBtn.disabled = data.page >= state.totalPages;

            tbody.innerHTML = "";
            if (!data.items || data.items.length === 0) {
                tbody.innerHTML = '<tr><td colspan="7" style="color:var(--text-muted);">No matching events recorded in SQLite.</td></tr>';
                return;
            }

            data.items.forEach((item) => {
                const tr = document.createElement("tr");
                const imgBtn = item.image_path
                    ? `<button type="button" class="btn btn-primary view-img-btn" data-file="${escapeHtml(item.image_path)}" data-ts="${escapeHtml(formatTimestamp(item.timestamp))}">View Photo</button>`
                    : '<span style="color:var(--text-muted);">--</span>';

                tr.innerHTML = `
                    <td class="mono">#${escapeHtml(item.id)}</td>
                    <td class="mono">${escapeHtml(formatTimestamp(item.timestamp))}</td>
                    <td><span class="badge ${badgeClassForEvent(item.event_type)}">${escapeHtml(item.event_type)}</span></td>
                    <td class="mono">${escapeHtml(item.source)}</td>
                    <td>${escapeHtml(item.description)}</td>
                    <td class="mono">${escapeHtml(item.ai_result || "--")}</td>
                    <td>${imgBtn}</td>
                `;
                tbody.appendChild(tr);
            });

            tbody.querySelectorAll(".view-img-btn").forEach((btn) => {
                btn.addEventListener("click", () => {
                    const file = btn.getAttribute("data-file");
                    const ts = btn.getAttribute("data-ts");
                    openImageModal(`/api/captures/${encodeURIComponent(file)}`, file, `Captured: ${ts}`);
                });
            });
        }

        form.addEventListener("submit", (e) => {
            e.preventDefault();
            state.page = 1;
            loadHistory();
        });

        resetBtn.addEventListener("click", () => {
            document.getElementById("filterDateFrom").value = "";
            document.getElementById("filterDateTo").value = "";
            typeSelect.value = "ALL";
            document.getElementById("filterSearch").value = "";
            state.page = 1;
            loadHistory();
        });

        prevBtn.addEventListener("click", () => {
            if (state.page > 1) {
                state.page -= 1;
                loadHistory();
            }
        });

        nextBtn.addEventListener("click", () => {
            if (state.page < state.totalPages) {
                state.page += 1;
                loadHistory();
            }
        });

        clearBtn.addEventListener("click", async () => {
            const confirmed = await showConfirmModal(
                "Clear All Event History",
                "This will permanently delete all recorded security events from SQLite. Capture images on disk will remain untouched. Continue?",
                "Delete All Events"
            );
            if (!confirmed) return;

            const { ok, data } = await apiFetch("/api/history", {
                method: "DELETE",
                body: JSON.stringify({ confirm: "CLEAR_HISTORY" }),
            });
            if (ok && data.ok) {
                showToast(`Cleared ${data.deleted} historical events.`, "ok");
                state.page = 1;
                loadHistory();
            } else {
                showToast((data && data.error) || "Failed to clear history.", "error");
            }
        });

        loadHistory();
    }

    // ==============================================
    // DEVICES PAGE CONTROLLER
    // ==============================================
    function initDevicesPage() {
        const grid = document.getElementById("devicesGrid");
        const advisory = document.getElementById("heartbeatAdvisory");

        function deviceBadge(status) {
            if (status === "Connected") return "badge-ok";
            if (status === "Error") return "badge-danger";
            if (status === "Disconnected") return "badge-danger";
            return "badge-warn";
        }

        async function loadDevices() {
            const { ok, data } = await apiFetch("/api/devices");
            if (!ok || !data.ok) return;

            advisory.textContent = data.heartbeat_note || "";
            grid.innerHTML = "";
            data.devices.forEach((dev) => {
                const card = document.createElement("div");
                card.className = "card";
                card.innerHTML = `
                    <div class="card-header">
                        <span class="card-title">${escapeHtml(dev.name)}</span>
                        <span class="badge ${deviceBadge(dev.status)}">${escapeHtml(dev.status)}</span>
                    </div>
                    <div class="stat-label">${escapeHtml(dev.category)}</div>
                    <div style="margin: 8px 0; font-size: 13px;">${escapeHtml(dev.detail)}</div>
                    <div class="stat-sub mono">${escapeHtml(dev.meta)}</div>
                `;
                grid.appendChild(card);
            });
        }

        loadDevices();
        setInterval(loadDevices, 5000);
    }

    // ==============================================
    // SETTINGS PAGE CONTROLLER
    // ==============================================
    function initSettingsPage() {
        const form = document.getElementById("settingsForm");
        const envBadge = document.getElementById("settingsTgEnvBadge");
        const feedback = document.getElementById("settingsFeedback");

        async function loadSettings() {
            const { ok, data } = await apiFetch("/api/settings");
            if (!ok || !data.ok) {
                showToast("Failed to load settings.", "error");
                return;
            }
            const s = data.settings;
            document.getElementById("setMqttBroker").value = s.mqtt_broker;
            document.getElementById("setMqttPort").value = s.mqtt_port;
            document.getElementById("setCameraIndex").value = s.camera_index;
            document.getElementById("setYoloConfidence").value = s.yolo_confidence;
            document.getElementById("setAiDuration").value = s.ai_verify_duration;
            document.getElementById("setTgNotify").value = String(Boolean(s.telegram_notifications_enabled));
            document.getElementById("setCapturesDir").value = s.captures_dir;
            document.getElementById("setDbPath").value = s.database_path;

            const tg = data.telegram;
            envBadge.textContent = `Telegram: ${tg.status} (${tg.env_masked})`;
            envBadge.className = `badge ${tg.configured ? "badge-ok" : "badge-warn"}`;
        }

        form.addEventListener("submit", async (e) => {
            e.preventDefault();
            feedback.textContent = "Validating and saving...";

            const payload = {
                mqtt_broker: document.getElementById("setMqttBroker").value.trim(),
                mqtt_port: Number(document.getElementById("setMqttPort").value),
                camera_index: Number(document.getElementById("setCameraIndex").value),
                yolo_confidence: Number(document.getElementById("setYoloConfidence").value),
                ai_verify_duration: Number(document.getElementById("setAiDuration").value),
                telegram_notifications_enabled: document.getElementById("setTgNotify").value === "true",
                captures_dir: document.getElementById("setCapturesDir").value.trim(),
            };

            const { ok, data } = await apiFetch("/api/settings", {
                method: "POST",
                body: JSON.stringify(payload),
            });

            if (ok && data.ok) {
                feedback.textContent = "Saved successfully.";
                showToast("Settings saved and MQTT configuration applied.", "ok");
            } else {
                const msg = (data && data.errors && data.errors.join(" ")) || (data && data.error) || "Validation failed.";
                feedback.textContent = msg;
                showToast(msg, "error");
            }
        });

        loadSettings();
    }

    // Boot shared behaviors
    document.addEventListener("DOMContentLoaded", () => {
        const clockEl = document.getElementById("liveClock");
        const updateClock = () => {
            if (clockEl) {
                clockEl.textContent = new Date().toLocaleString("vi-VN", {
                    dateStyle: "full",
                    timeStyle: "medium",
                });
            }
        };
        updateClock();
        setInterval(updateClock, 1000);

        const menuToggle = document.getElementById("menuToggle");
        const sidebar = document.getElementById("sidebar");
        if (menuToggle && sidebar) {
            menuToggle.addEventListener("click", () => {
                sidebar.classList.toggle("open");
            });
        }

        const imageModalClose = document.getElementById("imageModalClose");
        const imageModal = document.getElementById("imageModal");
        if (imageModalClose && imageModal) {
            imageModalClose.addEventListener("click", () => imageModal.classList.add("hidden"));
            imageModal.addEventListener("click", (ev) => {
                if (ev.target === imageModal) imageModal.classList.add("hidden");
            });
        }

        pollGlobalStatus();
        setInterval(pollGlobalStatus, 2500);
    });

    window.SmartSecurity = {
        apiFetch,
        escapeHtml,
        showToast,
        showConfirmModal,
        openImageModal,
        formatTimestamp,
        formatUptime,
        badgeClassForEvent,
        onStatusUpdate,
        pollGlobalStatus,
        initHistoryPage,
        initDevicesPage,
        initSettingsPage,
    };
})();
