(function () {
    "use strict";

    let pendingTrack = false;
    let lastCaptureSignature = "";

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

    function formatTime(isoStr) {
        if (!isoStr) return "--";
        const dt = new Date(isoStr);
        return Number.isNaN(dt.getTime()) ? isoStr : dt.toLocaleString("vi-VN");
    }

    function formatUptime(sec) {
        const s = Math.max(0, Number(sec || 0));
        const h = String(Math.floor(s / 3600)).padStart(2, "0");
        const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
        const r = String(s % 60).padStart(2, "0");
        return `${h}:${m}:${r}`;
    }

    function showToast(message, type = "ok") {
        const box = document.getElementById("toastContainer");
        const el = document.createElement("div");
        el.className = `toast ${type}`;
        el.textContent = message;
        box.appendChild(el);
        setTimeout(() => el.remove(), 3800);
    }

    function setBanner(type, text) {
        const el = document.getElementById("commandBanner");
        if (!text) {
            el.className = "banner hidden";
            el.textContent = "";
            return;
        }
        el.className = `banner ${type}`;
        el.textContent = text;
    }

    function setButtonsDisabled(disabled) {
        ["btnArm", "btnReset", "btnDisarm"].forEach((id) => {
            document.getElementById(id).disabled = disabled;
        });
    }

    function askConfirmDisarm() {
        return new Promise((resolve) => {
            const modal = document.getElementById("confirmModal");
            const cancelBtn = document.getElementById("confirmCancelBtn");
            const okBtn = document.getElementById("confirmProceedBtn");
            modal.classList.remove("hidden");

            const done = (res) => {
                modal.classList.add("hidden");
                cancelBtn.removeEventListener("click", onCancel);
                okBtn.removeEventListener("click", onOk);
                resolve(res);
            };
            const onCancel = () => done(false);
            const onOk = () => done(true);
            cancelBtn.addEventListener("click", onCancel);
            okBtn.addEventListener("click", onOk);
        });
    }

    async function sendCommand(action) {
        if (action === "disarm" && !(await askConfirmDisarm())) {
            return;
        }

        setButtonsDisabled(true);
        setBanner("", `Dang gui lenh ${action.toUpperCase()} xuong ESP32...`);

        try {
            const resp = await fetch(`/api/control/${action}`, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRF-Token": getCsrfToken(),
                },
                body: JSON.stringify(action === "disarm" ? { confirm: true } : {}),
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                const msg = data.error || `Loi gui lenh ${action.toUpperCase()}`;
                setBanner("err", msg);
                showToast(msg, "err");
                setButtonsDisabled(false);
                return;
            }
            pendingTrack = true;
            await refreshStatus();
        } catch (err) {
            setBanner("err", "Khong ket noi duoc toi server Flask.");
            setButtonsDisabled(false);
        }
    }

    function openImageModal(url, filename, timeStr) {
        document.getElementById("imageModalImg").src = url;
        document.getElementById("imageModalTitle").textContent = filename;
        document.getElementById("imageModalMeta").textContent = `Thoi gian: ${timeStr}`;
        document.getElementById("imageModal").classList.remove("hidden");
    }

    function renderCaptures(items) {
        const grid = document.getElementById("capturesGrid");
        document.getElementById("captureCount").textContent = `${items.length} anh`;
        const sig = items.map((i) => i.filename).join("|");
        if (sig === lastCaptureSignature) return;
        lastCaptureSignature = sig;

        if (!items.length) {
            grid.innerHTML = '<div class="muted">Chua co anh chup nao.</div>';
            return;
        }

        grid.innerHTML = items
            .map(
                (item) => `
            <div class="capture-item" data-url="${escapeHtml(item.url)}" data-name="${escapeHtml(item.filename)}" data-time="${escapeHtml(formatTime(item.captured_at))}">
                <img src="${escapeHtml(item.url)}" alt="${escapeHtml(item.filename)}" loading="lazy">
                <div class="capture-meta mono">${escapeHtml(formatTime(item.captured_at))}</div>
            </div>`
            )
            .join("");

        grid.querySelectorAll(".capture-item").forEach((card) => {
            card.addEventListener("click", () => {
                openImageModal(card.dataset.url, card.dataset.name, card.dataset.time);
            });
        });
    }

    function renderEvents(events) {
        const body = document.getElementById("eventsBody");
        if (!events || !events.length) {
            body.innerHTML = '<tr><td colspan="4" class="muted">Chua co su kien nao.</td></tr>';
            return;
        }
        body.innerHTML = events
            .map(
                (ev) => `
            <tr>
                <td class="mono">${escapeHtml(formatTime(ev.timestamp))}</td>
                <td class="mono"><strong>${escapeHtml(ev.event_type)}</strong></td>
                <td class="mono">${escapeHtml(ev.source)}</td>
                <td>${escapeHtml(ev.description)}</td>
            </tr>`
            )
            .join("");
    }

    function updatePill(id, label, value, level) {
        const el = document.getElementById(id);
        el.className = `pill ${level || ""}`;
        el.innerHTML = `${label}: <strong>${escapeHtml(value)}</strong>`;
    }

    function applySnapshot(data) {
        const sys = data.system || {};
        const mqtt = data.mqtt || {};
        const esp = data.esp32 || {};

        updatePill("pillMqtt", "MQTT", mqtt.status || "Unknown", mqtt.status === "Connected" ? "ok" : "err");
        updatePill(
            "pillEsp32",
            "ESP32",
            esp.status || "Unknown",
            esp.status === "Connected" ? "ok" : esp.status === "Offline" ? "err" : "warn"
        );
        updatePill(
            "pillMode",
            "MODE",
            sys.security_mode || "UNKNOWN",
            sys.security_mode === "ARMED" ? "ok" : sys.security_mode === "DISARMED" ? "warn" : ""
        );
        updatePill(
            "pillTelegram",
            "Telegram",
            sys.telegram_status || "--",
            sys.telegram_status === "Connected" ? "ok" : "warn"
        );

        document.getElementById("detailBadge").textContent = `STATUS: ${sys.detail || "UNKNOWN"}`;
        document.getElementById("stDetail").textContent = sys.detail || "Cho phan hoi ESP32";
        document.getElementById("stBroker").textContent = `Broker: ${mqtt.broker}:${mqtt.port}`;
        document.getElementById("uptimeLabel").textContent = `Uptime: ${formatUptime(data.uptime_seconds)}`;

        const modeEl = document.getElementById("stMode");
        modeEl.textContent = sys.security_mode || "UNKNOWN";
        modeEl.className = `stat-value ${sys.security_mode === "ARMED" ? "val-ok" : sys.security_mode === "DISARMED" ? "val-warn" : ""}`;

        const pirEl = document.getElementById("stPir");
        pirEl.textContent = sys.pir || "UNKNOWN";
        pirEl.className = `stat-value ${sys.pir === "MOTION" ? "val-warn" : sys.pir === "CLEAR" ? "val-ok" : ""}`;

        const camEl = document.getElementById("stCamera");
        camEl.textContent = sys.camera || "IDLE";
        camEl.className = `stat-value ${sys.camera === "VERIFYING" ? "val-warn" : sys.camera === "ERROR" ? "val-err" : "val-ok"}`;
        document.getElementById("stAiProc").textContent = sys.ai_process_running
            ? "ai_mqtt_camera.py: Dang chay"
            : "ai_mqtt_camera.py: Chua bat";

        const alarmEl = document.getElementById("stAlarm");
        alarmEl.textContent = sys.alarm || "UNKNOWN";
        alarmEl.className = `stat-value ${sys.alarm === "ON" ? "val-err" : sys.alarm === "OFF" ? "val-ok" : ""}`;
        document.getElementById("stAiResult").textContent = `AI gan nhat: ${sys.ai_last_result || "Chua co"}`;

        const pending = data.pending_command;
        if (pending && pending.status === "PENDING") {
            setButtonsDisabled(true);
            setBanner("", `Dang cho ESP32 xac nhan lenh ${pending.command}...`);
            pendingTrack = true;
        } else {
            setButtonsDisabled(false);
            if (pendingTrack && pending) {
                pendingTrack = false;
                if (pending.status === "CONFIRMED") {
                    setBanner("ok", `ESP32 da xac nhan lenh ${pending.command}.`);
                    showToast(`Da thuc hien ${pending.command}`, "ok");
                } else if (pending.status === "TIMEOUT") {
                    setBanner("err", `Lenh ${pending.command} het thoi gian cho ESP32 phan hoi.`);
                    showToast(`Timeout lenh ${pending.command}`, "err");
                }
            }
        }

        renderCaptures(data.recent_captures || []);
        renderEvents(data.recent_events || []);
    }

    async function refreshStatus() {
        try {
            const resp = await fetch("/api/status", { credentials: "same-origin" });
            if (!resp.ok) return;
            const data = await resp.json();
            applySnapshot(data);
        } catch (err) {
            // Bo qua loi tam thoi khi server dang khoi dong lai
        }
    }

    document.addEventListener("DOMContentLoaded", () => {
        document.getElementById("btnArm").addEventListener("click", () => sendCommand("arm"));
        document.getElementById("btnReset").addEventListener("click", () => sendCommand("reset"));
        document.getElementById("btnDisarm").addEventListener("click", () => sendCommand("disarm"));
        document.getElementById("imageModalClose").addEventListener("click", () => {
            document.getElementById("imageModal").classList.add("hidden");
        });

        setInterval(() => {
            document.getElementById("liveClock").textContent = new Date().toLocaleString("vi-VN");
        }, 1000);

        refreshStatus();
        setInterval(refreshStatus, 2000);
    });
})();
