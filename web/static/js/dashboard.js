(function () {
    "use strict";

    const S = window.SmartSecurity;
    let lastCommandPending = false;
    let lastRenderedCapture = null;

    function setButtonsDisabled(disabled) {
        ["btnArm", "btnReset", "btnDisarm"].forEach((id) => {
            const btn = document.getElementById(id);
            if (btn) btn.disabled = disabled;
        });
    }

    function renderBanner(type, text) {
        const banner = document.getElementById("commandBanner");
        if (!banner) return;
        if (!text) {
            banner.className = "pending-banner hidden";
            banner.textContent = "";
            return;
        }
        banner.className = `pending-banner ${type}`;
        banner.textContent = text;
    }

    async function sendSecurityCommand(action) {
        if (action === "disarm") {
            const confirmed = await S.showConfirmModal(
                "Confirm System DISARM",
                "Are you sure you want to DISARM the security system? PIR motion will no longer trigger AI verification or alarm.",
                "DISARM System"
            );
            if (!confirmed) return;
        }

        setButtonsDisabled(true);
        renderBanner("waiting", `Sending ${action.toUpperCase()} command to ESP32... awaiting hardware confirmation.`);

        try {
            const body = action === "disarm" ? JSON.stringify({ confirm: true }) : JSON.stringify({});
            const { ok, data } = await S.apiFetch(`/api/control/${action}`, {
                method: "POST",
                body,
            });

            if (!ok || !data.ok) {
                const msg = (data && data.error) || `Failed to send ${action.toUpperCase()}.`;
                renderBanner("error", msg);
                S.showToast(msg, "error");
                setButtonsDisabled(false);
                return;
            }

            lastCommandPending = true;
            await S.pollGlobalStatus();
        } catch (err) {
            renderBanner("error", "Network error communicating with local Flask server.");
            setButtonsDisabled(false);
        }
    }

    function drawActivityChart(hourlySeries) {
        const canvas = document.getElementById("activityChart");
        if (!canvas || !Array.isArray(hourlySeries)) return;

        const dpr = window.devicePixelRatio || 1;
        const rect = canvas.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return;

        canvas.width = rect.width * dpr;
        canvas.height = rect.height * dpr;

        const ctx = canvas.getContext("2d");
        ctx.scale(dpr, dpr);

        const w = rect.width;
        const h = rect.height;
        const padL = 32;
        const padR = 12;
        const padT = 14;
        const padB = 26;
        const plotW = w - padL - padR;
        const plotH = h - padT - padB;

        ctx.clearRect(0, 0, w, h);

        let maxVal = 1;
        hourlySeries.forEach((pt) => {
            maxVal = Math.max(maxVal, pt.motion || 0, pt.person || 0, pt.alarm || 0);
        });

        // Grid lines
        ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
        ctx.fillStyle = "#64748b";
        ctx.font = "11px Consolas, monospace";
        ctx.lineWidth = 1;

        for (let i = 0; i <= 4; i++) {
            const y = padT + (plotH * i) / 4;
            ctx.beginPath();
            ctx.moveTo(padL, y);
            ctx.lineTo(w - padR, y);
            ctx.stroke();

            const labelVal = Math.round(maxVal * (1 - i / 4));
            ctx.fillText(String(labelVal), 4, y + 4);
        }

        const groupW = plotW / hourlySeries.length;
        const barW = Math.max(2, (groupW - 4) / 3);

        hourlySeries.forEach((pt, idx) => {
            const x0 = padL + idx * groupW + 2;

            const bars = [
                { val: pt.motion || 0, color: "#f59e0b" },
                { val: pt.person || 0, color: "#22d3ee" },
                { val: pt.alarm || 0, color: "#ef4444" },
            ];

            bars.forEach((b, bIdx) => {
                if (b.val <= 0) return;
                const bh = (b.val / maxVal) * plotH;
                const bx = x0 + bIdx * barW;
                const by = padT + plotH - bh;
                ctx.fillStyle = b.color;
                ctx.fillRect(bx, by, barW - 1, bh);
            });

            if (idx % 3 === 0) {
                ctx.fillStyle = "#94a3b8";
                ctx.fillText(pt.hour.slice(0, 2) + "h", x0, h - 7);
            }
        });
    }

    function setColor(el, colorVar) {
        if (el) el.style.color = colorVar;
    }

    function renderOverview(snap) {
        const sys = snap.system;
        const mqtt = snap.mqtt;
        const stats = snap.stats || {};

        // Security Mode
        const modeEl = document.getElementById("ovSecurityMode");
        modeEl.textContent = sys.security_mode;
        setColor(
            modeEl,
            sys.alarm === "ON"
                ? "var(--red)"
                : sys.security_mode === "ARMED"
                ? "var(--green)"
                : sys.security_mode === "DISARMED"
                ? "var(--cyan)"
                : "var(--amber)"
        );
        document.getElementById("ovSystemDetail").textContent = `ESP32 state: ${sys.detail}`;
        document.getElementById("ctrlDetailBadge").textContent = `STATUS: ${sys.detail}`;

        // PIR
        const pirEl = document.getElementById("ovPirState");
        pirEl.textContent = sys.pir;
        setColor(
            pirEl,
            sys.pir === "MOTION" ? "var(--amber)" : sys.pir === "CLEAR" ? "var(--green)" : "var(--text-secondary)"
        );
        document.getElementById("ovPirTime").textContent = sys.pir_last_changed
            ? S.formatTimestamp(sys.pir_last_changed)
            : "No PIR event yet";

        // AI Camera
        const camEl = document.getElementById("ovCameraState");
        camEl.textContent = sys.camera;
        setColor(
            camEl,
            sys.camera === "VERIFYING"
                ? "var(--amber)"
                : sys.camera === "ERROR"
                ? "var(--red)"
                : sys.ai_process_running
                ? "var(--cyan)"
                : "var(--text-secondary)"
        );
        document.getElementById("ovAiProcSub").textContent = sys.ai_process_running
            ? "ai_mqtt_camera.py running"
            : "ai_mqtt_camera.py offline";

        // YOLO
        const yoloEl = document.getElementById("ovYoloState");
        yoloEl.textContent = sys.ai_state;
        setColor(
            yoloEl,
            sys.ai_state === "PERSON"
                ? "var(--red)"
                : sys.ai_state === "NO_PERSON"
                ? "var(--green)"
                : sys.ai_state === "VERIFYING"
                ? "var(--amber)"
                : sys.ai_state.includes("ERROR") || sys.ai_state.includes("TIMEOUT")
                ? "var(--red)"
                : "var(--text-secondary)"
        );
        document.getElementById("ovYoloTime").textContent = sys.ai_last_verified_at
            ? `${S.formatTimestamp(sys.ai_last_verified_at)}`
            : "No verification yet";

        // Alarm
        const alarmEl = document.getElementById("ovAlarmState");
        alarmEl.textContent = sys.alarm;
        setColor(
            alarmEl,
            sys.alarm === "ON" ? "var(--red)" : sys.alarm === "OFF" ? "var(--green)" : "var(--text-secondary)"
        );
        document.getElementById("ovAlarmTime").textContent = sys.alarm_last_changed
            ? S.formatTimestamp(sys.alarm_last_changed)
            : "GPIO25 / GPIO26";

        // Telegram
        const tgEl = document.getElementById("ovTelegramState");
        tgEl.textContent = sys.telegram_status;
        setColor(
            tgEl,
            sys.telegram_status === "Connected"
                ? "var(--green)"
                : sys.telegram_status === "Connecting"
                ? "var(--amber)"
                : "var(--red)"
        );

        // Metrics
        document.getElementById("metricMotion").textContent = stats.pir_motion_count || 0;
        document.getElementById("metricPerson").textContent = stats.ai_person_count || 0;
        document.getElementById("metricAlarm").textContent = stats.alarm_count || 0;
        document.getElementById("metricNoPerson").textContent = stats.ai_no_person_count || 0;
        document.getElementById("metricUptime").textContent = S.formatUptime(snap.uptime_seconds);
        document.getElementById("metricStartedAt").textContent = `Started: ${S.formatTimestamp(snap.started_at)}`;

        // Pending command feedback
        const pending = snap.pending_command;
        if (mqtt.status !== "Connected") {
            setButtonsDisabled(false);
            renderBanner("error", "MQTT Broker disconnected. Security commands are unavailable until MQTT reconnects.");
        } else if (pending && pending.status === "PENDING") {
            setButtonsDisabled(true);
            lastCommandPending = true;
            renderBanner("waiting", `Waiting for ESP32 confirmation for ${pending.command}...`);
        } else if (pending && pending.status === "CONFIRMED" && lastCommandPending) {
            setButtonsDisabled(false);
            lastCommandPending = false;
            renderBanner("confirmed", `ESP32 confirmed ${pending.command} at ${S.formatTimestamp(pending.confirmed_at)}.`);
            S.showToast(`Command ${pending.command} confirmed by ESP32.`, "ok");
        } else if (pending && pending.status === "TIMEOUT" && lastCommandPending) {
            setButtonsDisabled(false);
            lastCommandPending = false;
            renderBanner("error", `ESP32 did not confirm ${pending.command} within 6 seconds (Timeout). Check ESP32 power/Wi-Fi.`);
            S.showToast(`ESP32 confirmation timeout for ${pending.command}.`, "warn");
        } else {
            setButtonsDisabled(false);
        }

        // Chart
        document.getElementById("chartDateBadge").textContent = stats.today_date || "--";
        drawActivityChart(stats.hourly_series || []);

        // Latest Capture Preview
        const capBox = document.getElementById("ovCaptureBox");
        const capMeta = document.getElementById("ovCaptureMeta");
        if (snap.latest_capture) {
            const cap = snap.latest_capture;
            if (lastRenderedCapture !== cap.filename) {
                lastRenderedCapture = cap.filename;
                capBox.innerHTML = `<img src="${S.escapeHtml(cap.url)}" alt="Latest Capture" style="cursor:pointer;">`;
                capBox.querySelector("img").addEventListener("click", () => {
                    S.openImageModal(cap.url, cap.filename, `Captured: ${S.formatTimestamp(cap.captured_at)}`);
                });
            }
            capMeta.textContent = `${cap.filename} | ${S.formatTimestamp(cap.captured_at)} (${cap.size_kb} KB)`;
        }

        // Recent Events Table
        const tbody = document.getElementById("recentEventsBody");
        const recent = stats.recent_events || [];
        tbody.innerHTML = "";
        if (recent.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" style="color:var(--text-muted);">No events recorded yet.</td></tr>';
        } else {
            recent.forEach((ev) => {
                const tr = document.createElement("tr");
                tr.innerHTML = `
                    <td class="mono">${S.escapeHtml(S.formatTimestamp(ev.timestamp))}</td>
                    <td><span class="badge ${S.badgeClassForEvent(ev.event_type)}">${S.escapeHtml(ev.event_type)}</span></td>
                    <td class="mono">${S.escapeHtml(ev.source)}</td>
                    <td>${S.escapeHtml(ev.description)}</td>
                    <td class="mono">${S.escapeHtml(ev.ai_result || "--")}</td>
                `;
                tbody.appendChild(tr);
            });
        }
    }

    document.addEventListener("DOMContentLoaded", () => {
        document.getElementById("btnArm").addEventListener("click", () => sendSecurityCommand("arm"));
        document.getElementById("btnReset").addEventListener("click", () => sendSecurityCommand("reset"));
        document.getElementById("btnDisarm").addEventListener("click", () => sendSecurityCommand("disarm"));
        S.onStatusUpdate(renderOverview);
    });
})();
