document.addEventListener("DOMContentLoaded", () => {
    const dashboard = document.querySelector(".dashboard");
    if (!dashboard) return;

    const overlay = document.createElement("div");
    overlay.id = "device-detail-overlay";
    overlay.className = "device-detail-overlay hidden";
    overlay.innerHTML = `
      <section class="device-detail-panel" role="dialog" aria-modal="true" aria-labelledby="device-detail-title">
        <button type="button" class="device-detail-close" aria-label="Close">×</button>
        <h2 id="device-detail-title">Device details</h2>
        <div class="device-detail-content">Loading device information...</div>
      </section>`;
    document.body.appendChild(overlay);

    const close = () => overlay.classList.add("hidden");
    overlay.querySelector(".device-detail-close").addEventListener("click", close);
    overlay.addEventListener("click", event => { if (event.target === overlay) close(); });
    document.addEventListener("keydown", event => { if (event.key === "Escape") close(); });

    function value(v, suffix = "") {
        return v === null || v === undefined || v === "" ? "—" : `${v}${suffix}`;
    }
    function item(label, v) {
        const wrapper = document.createElement("div");
        wrapper.className = "device-detail-item";
        const name = document.createElement("span"); name.textContent = label;
        const data = document.createElement("strong"); data.textContent = v;
        wrapper.append(name, data); return wrapper;
    }
    function section(title, content) {
        const block = document.createElement("section");
        const heading = document.createElement("h3"); heading.textContent = title;
        block.append(heading, content); return block;
    }

    async function showDevice(deviceId) {
        overlay.classList.remove("hidden");
        const content = overlay.querySelector(".device-detail-content");
        content.textContent = "Loading device information...";
        try {
            const [devices, telemetry, commands] = await Promise.all([
                API.get("/devices/"),
                API.get(`/devices/${encodeURIComponent(deviceId)}/telemetry/`),
                API.get(`/devices/${encodeURIComponent(deviceId)}/commands/`)
            ]);
            const device = devices.find(row => row.device_id === deviceId);
            if (!device) throw new Error("Device information is unavailable.");
            const latest = telemetry[0] || {};
            const data = latest.payload || {};
            const info = document.createElement("div"); info.className = "device-detail-grid";
            [
                item("Name", value(device.name || device.device_id)),
                item("Device ID", value(device.device_id)),
                item("Configuration", device.configured ? "Configured" : "Unconfigured"),
                item("Last seen", device.last_seen_at ? new Date(device.last_seen_at).toLocaleString() : "Never"),
                item("Distance threshold", value(device.distance_threshold, " m")),
                item("Last event", value(device.last_event)),
                item("Event time", device.last_event_at ? new Date(device.last_event_at).toLocaleString() : "—"),
                item("Longitude", value(latest.longitude ?? data.gps?.lon ?? data.longitude)),
                item("Latitude", value(latest.latitude ?? data.gps?.lat ?? data.latitude)),
                item("GPS fix", value(latest.fix ?? data.gps?.fix ?? data.fix)),
                item("Battery", value(latest.battery ?? data.battery ?? data.battery_percent ?? data.sensors?.battery_percent, "%")),
                item("Distance", value(latest.distance ?? data.distance ?? data.sensors?.distance_cm)),
                item("RSSI", value(latest.rssi ?? data.rssi, " dBm")),
            ].forEach(el => info.appendChild(el));

            const commandList = document.createElement("div"); commandList.className = "device-detail-commands";
            const commandNames = ["ALARM", "TRACKING", "SILENT / PANIC", "SET_THRESHOLD"];
            commandNames.forEach(name => commandList.appendChild(item("Available command", name)));
            const history = document.createElement("div");
            if (!commands.length) history.textContent = "No command history.";
            else commands.slice(0, 10).forEach(command => {
                const line = document.createElement("p");
                line.textContent = `${command.command} — ${command.status} — ${new Date(command.created_at).toLocaleString()}`;
                history.appendChild(line);
            });

            const telemetryHistory = document.createElement("div");
            if (!telemetry.length) telemetryHistory.textContent = "No telemetry has been received yet.";
            else telemetry.slice(0, 10).forEach(row => {
                const line = document.createElement("p");
                line.textContent = `${new Date(row.received_at).toLocaleString()} | ${row.payload?.event || "Telemetry"} | Lat ${value(row.latitude)} | Lon ${value(row.longitude)} | Battery ${value(row.battery, "%")} | Distance ${value(row.distance)} | RSSI ${value(row.rssi)}`;
                telemetryHistory.appendChild(line);
            });
            content.replaceChildren(
                section("Device information and latest telemetry", info),
                section("Commands", commandList),
                section("Recent command history", history),
                section("Recent telemetry", telemetryHistory)
            );
            overlay.querySelector("#device-detail-title").textContent = device.name || device.device_id;
        } catch (error) {
            content.textContent = error.message || "Could not load device details.";
        }
    }

    document.addEventListener("click", event => {
        const trigger = event.target.closest(".device-detail-trigger");
        if (!trigger || event.target.closest("button, input, select, textarea, a")) return;
        if (trigger.dataset.deviceId) showDevice(trigger.dataset.deviceId);
    });
    document.addEventListener("keydown", event => {
        const trigger = event.target.closest(".device-detail-trigger");
        if (trigger && (event.key === "Enter" || event.key === " ")) {
            event.preventDefault(); showDevice(trigger.dataset.deviceId);
        }
    });
});
