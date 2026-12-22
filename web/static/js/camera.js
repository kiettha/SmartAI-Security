(function () {
    "use strict";

    const S = window.SmartSecurity;
    let currentLatestFile = null;

    async function loadCameraAiStatus() {
        const { ok, data } = await S.apiFetch("/api/ai/status");
        if (!ok || !data.ok) return;

        const sys = data.system;
        const cfg = data.ai_config;

        const procEl = document.getElementById("camProcessStatus");
        procEl.textContent = sys.ai_process_running ? "ONLINE" : "OFFLINE";
        procEl.style.color = sys.ai_process_running ? "var(--green)" : "var(--red)";
        document.getElementById("camIndexMeta").textContent = `Camera Index: ${cfg.camera_index}`;

        const stateEl = document.getElementById("camVerifyState");
        stateEl.textContent = sys.camera;
        stateEl.style.color =
            sys.camera === "VERIFYING"
                ? "var(--amber)"
                : sys.camera === "ERROR"
                ? "var(--red)"
                : "var(--cyan)";
        document.getElementById("camVerifyDuration").textContent =
            sys.ai_verify_duration_sec != null
                ? `Last duration: ${sys.ai_verify_duration_sec}s`
                : "Last duration: --";

        const resEl = document.getElementById("camAiResult");
        resEl.textContent = sys.ai_last_result || "WAITING";
        resEl.style.color =
            sys.ai_last_result === "PERSON"
                ? "var(--red)"
                : sys.ai_last_result === "NO_PERSON"
                ? "var(--green)"
                : "var(--text-secondary)";
        document.getElementById("camVerifiedAt").textContent = sys.ai_last_verified_at
            ? S.formatTimestamp(sys.ai_last_verified_at)
            : "No verification completed yet";

        document.getElementById("camYoloConfig").textContent = sys.yolo_model_exists ? "YOLOv8n Ready" : "Model Missing";
        document.getElementById("camConfMeta").textContent = `Confidence: ${cfg.yolo_confidence} | Max Verify: ${cfg.ai_verify_duration}s`;

        document.getElementById("pipeMode").textContent = sys.security_mode;
        document.getElementById("pipePir").textContent = sys.pir;
        document.getElementById("pipeAi").textContent = sys.ai_state;
        document.getElementById("pipeAlarm").textContent = sys.alarm;

        // Latest capture
        const imgEl = document.getElementById("latestCaptureImg");
        const emptyEl = document.getElementById("latestCaptureEmpty");
        const badgeEl = document.getElementById("latestCaptureBadge");
        const metaEl = document.getElementById("latestCaptureMeta");

        if (data.latest_capture) {
            const cap = data.latest_capture;
            badgeEl.textContent = cap.filename;
            metaEl.textContent = `Captured: ${S.formatTimestamp(cap.captured_at)} | Size: ${cap.size_kb} KB`;
            if (currentLatestFile !== cap.filename) {
                currentLatestFile = cap.filename;
                imgEl.src = cap.url;
                imgEl.onclick = () => S.openImageModal(cap.url, cap.filename, metaEl.textContent);
            }
            imgEl.classList.remove("hidden");
            emptyEl.classList.add("hidden");
        } else {
            imgEl.classList.add("hidden");
            emptyEl.classList.remove("hidden");
            badgeEl.textContent = "NONE";
            metaEl.textContent = "--";
        }

        // Gallery
        const gallery = document.getElementById("capturesGallery");
        gallery.innerHTML = "";
        const items = data.recent_captures || [];
        if (items.length === 0) {
            gallery.innerHTML = '<div style="color:var(--text-muted);">No capture images found in captures/.</div>';
            return;
        }
        items.forEach((cap) => {
            const card = document.createElement("div");
            card.className = "capture-card";
            card.innerHTML = `
                <img src="${S.escapeHtml(cap.url)}" alt="${S.escapeHtml(cap.filename)}" loading="lazy">
                <div class="capture-meta">
                    <div class="mono" style="color:var(--text-primary); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${S.escapeHtml(cap.filename)}</div>
                    <div>${S.escapeHtml(S.formatTimestamp(cap.captured_at))} (${cap.size_kb} KB)</div>
                </div>
            `;
            card.addEventListener("click", () => {
                S.openImageModal(cap.url, cap.filename, `Captured: ${S.formatTimestamp(cap.captured_at)} | ${cap.size_kb} KB`);
            });
            gallery.appendChild(card);
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        document.getElementById("refreshCapturesBtn").addEventListener("click", loadCameraAiStatus);
        loadCameraAiStatus();
        setInterval(loadCameraAiStatus, 3000);
    });
})();
