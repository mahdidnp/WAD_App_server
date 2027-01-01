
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

    let locationSocket = null;
    let locationMap = null;
    let locationMarker = null;
    let activeDeviceId = null;
    let locationSession = 0;
    let leafletPromise = null;
    let activeTelemetryHistory = null;
    let activeTelemetryPayload = null;
    let currentAccount = null;
    let caretakerDashboard = null;
    const commandBusy = new Set();
    let activePopupCommandState = null;
    let activePopupCommandDeviceId = null;
    const activePopupCommandButtons = {};

    window.addEventListener("wad:device-command-state", event => {
        const { deviceId, feature, isOn } = event.detail || {};
        if (deviceId !== activePopupCommandDeviceId || !activePopupCommandState) return;
        if (feature === "ALARM") activePopupCommandState.alarmOn = Boolean(isOn);
        if (feature === "TRACKING") activePopupCommandState.trackingOn = Boolean(isOn);
        const button = activePopupCommandButtons[feature];
        if (button) updatePopupToggle(button, feature, activePopupCommandState);
    });

    function stopLocationStream() {
        locationSession += 1;
        activePopupCommandState = null;
        activePopupCommandDeviceId = null;
        Object.keys(activePopupCommandButtons).forEach(key => delete activePopupCommandButtons[key]);

        if (locationSocket) {
            locationSocket.onclose = null;
            locationSocket.close();
            locationSocket = null;
        }

        if (locationMap) {
            locationMap.remove();
            locationMap = null;
            locationMarker = null;
        }

        activeDeviceId = null;
        activeTelemetryHistory = null;
        activeTelemetryPayload = null;
    }

    const close = () => {
        stopLocationStream();
        overlay.classList.add("hidden");
    };

    function loadLeaflet() {
        if (window.L) return Promise.resolve();
        if (leafletPromise) return leafletPromise;

        leafletPromise = new Promise((resolve, reject) => {
            if (!document.querySelector('link[data-leaflet-css="true"]')) {
                const link = document.createElement("link");
                link.rel = "stylesheet";
                link.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
                link.dataset.leafletCss = "true";
                document.head.appendChild(link);
            }

            const script = document.createElement("script");
            script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
            script.onload = resolve;
            script.onerror = () => reject(new Error("Could not load the map library."));
            document.head.appendChild(script);
        });

        return leafletPromise;
    }

    function setLocationStatus(message, state = "info") {
        const status = overlay.querySelector(".device-location-status");

        if (status) {
            status.textContent = message;
            status.dataset.state = state;
        }
    }

    function updateLocation(latitude, longitude, receivedAt) {
        if (
            !locationMap ||
            !Number.isFinite(Number(latitude)) ||
            !Number.isFinite(Number(longitude))
        ) return;

        const position = [Number(latitude), Number(longitude)];

        if (!locationMarker) {
            locationMarker = window.L.marker(position).addTo(locationMap);
        } else {
            locationMarker.setLatLng(position);
        }

        locationMap.setView(position, Math.max(locationMap.getZoom(), 15));

        const time = receivedAt
            ? new Date(receivedAt).toLocaleString()
            : "Just now";

        setLocationStatus(`Location updated: ${time}`, "live");
    }

    async function initializeLocationMap(deviceId, latest, session) {
        const mapElement = overlay.querySelector("#device-live-map");
        if (!mapElement) return;

        try {
            await loadLeaflet();

            if (
                overlay.classList.contains("hidden") ||
                activeDeviceId !== deviceId ||
                locationSession !== session
            ) return;

            const hasFix =
                latest.fix === true ||
                latest.fix === 1 ||
                latest.fix === "true";

            const lat = Number(latest.latitude);
            const lon = Number(latest.longitude);

            const valid =
                hasFix &&
                Number.isFinite(lat) &&
                Number.isFinite(lon) &&
                Math.abs(lat) <= 90 &&
                Math.abs(lon) <= 180;

            const initial = valid ? [lat, lon] : [20, 0];

            locationMap = window.L.map(mapElement).setView(
                initial,
                valid ? 15 : 2
            );

            window.L.tileLayer(
                "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                {
                    maxZoom: 19,
                    attribution:
                        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
                    referrerPolicy: "strict-origin-when-cross-origin"
                }
            ).addTo(locationMap);

            if (valid) {
                updateLocation(lat, lon, latest.received_at);
            } else {
                setLocationStatus(
                    hasFix
                        ? "Waiting for valid GPS coordinates"
                        : "GPS fix unavailable",
                    "stale"
                );
            }

            requestAnimationFrame(() => {
                if (locationMap) locationMap.invalidateSize();
            });

            connectLocationStream(deviceId);

        } catch (error) {
            setLocationStatus(
                error.message || "Map unavailable",
                "error"
            );
        }
    }

    function connectLocationStream(deviceId) {
        const token = API.getToken();

        if (!token || !window.WebSocket) {
            setLocationStatus(
                "Live updates unavailable; reopen the device to refresh",
                "stale"
            );
            return;
        }

        const scheme =
            window.location.protocol === "https:" ? "wss:" : "ws:";

        const socket = new WebSocket(
            `${scheme}//${window.location.host}/ws/device/location/${encodeURIComponent(deviceId)}/`,
            ["wad-location", `auth.${token}`]
        );

        locationSocket = socket;

        socket.onopen = () => {
            setLocationStatus(
                "Connected — waiting for telemetry updates",
                "live"
            );
        };

        socket.onmessage = event => {
            let message;

            try {
                message = JSON.parse(event.data);
            } catch (_) {
                return;
            }

            if (message.type === "telemetry_update") {
                if (
                    !message.device_id ||
                    message.device_id === activeDeviceId
                ) {
                    applyTelemetryUpdate(message);
                }
            } else if (
                message.type === "location_update" &&
                message.fix === true
            ) {
                // Backward compatibility with older location-only broadcasts.
                updateLocation(
                    message.latitude,
                    message.longitude,
                    message.received_at
                );
            }
        };

        socket.onerror = () => {
            setLocationStatus(
                "Live connection failed",
                "error"
            );
        };

        socket.onclose = () => {
            if (
                locationSocket === socket &&
                !overlay.classList.contains("hidden")
            ) {
                setLocationStatus(
                    "Live connection closed; reopen the device to reconnect",
                    "stale"
                );
            }
        };
    }

    overlay.querySelector(".device-detail-close")
        .addEventListener("click", close);

    overlay.addEventListener("click", event => {
        if (event.target === overlay) close();
    });

    document.addEventListener("keydown", event => {
        if (event.key === "Escape") close();
    });

    function value(v, suffix = "") {
        return v === null || v === undefined || v === ""
            ? "—"
            : `${v}${suffix}`;
    }

    function item(label, v, telemetryField = null) {
        const wrapper = document.createElement("div");
        wrapper.className = "device-detail-item";

        const name = document.createElement("span");
        name.textContent = label;

        const data = document.createElement("strong");
        data.textContent = v;

        if (telemetryField) {
            data.dataset.telemetryField = telemetryField;
        }

        wrapper.append(name, data);
        return wrapper;
    }

    function telemetryValue(message, payload, field) {
        const gps =
            payload.gps && typeof payload.gps === "object"
                ? payload.gps
                : {};

        const sensors =
            payload.sensors && typeof payload.sensors === "object"
                ? payload.sensors
                : {};

        const values = {
            longitude:
                message.longitude ??
                gps.lon ??
                gps.longitude ??
                payload.lon ??
                payload.longitude,

            latitude:
                message.latitude ??
                gps.lat ??
                gps.latitude ??
                payload.lat ??
                payload.latitude,

            fix:
                message.fix ??
                gps.fix ??
                payload.fix,

            battery:
                message.battery ??
                payload.battery ??
                payload.battery_percent ??
                sensors.battery ??
                sensors.battery_percent,

            distance:
                message.distance ??
                payload.distance ??
                payload.distance_m ??
                sensors.distance ??
                sensors.distance_cm,

            rssi:
                message.rssi ??
                payload.rssi,

            event: payload.event
        };

        return values[field];
    }

    function appendTelemetryHistory(message) {
        if (!activeTelemetryHistory) return;

        const payload = message.payload || {};

        const timestamp = message.received_at
            ? new Date(message.received_at).toLocaleString()
            : new Date().toLocaleString();

        const line = document.createElement("p");

        line.textContent =
            `${timestamp} | ${payload.event || "Telemetry"} | ` +
            `Lat ${value(telemetryValue(message, payload, "latitude"))} | ` +
            `Lon ${value(telemetryValue(message, payload, "longitude"))} | ` +
            `Battery ${value(telemetryValue(message, payload, "battery"), "%")} | ` +
            `Distance ${value(telemetryValue(message, payload, "distance"))} | ` +
            `RSSI ${value(telemetryValue(message, payload, "rssi"))}`;

        activeTelemetryHistory.prepend(line);

        while (activeTelemetryHistory.children.length > 10) {
            activeTelemetryHistory.lastElementChild.remove();
        }
    }

    function applyTelemetryUpdate(message) {
        if (!activeDeviceId) return;

        const payload =
            message.payload &&
            typeof message.payload === "object"
                ? message.payload
                : {};

        [
            "longitude",
            "latitude",
            "fix",
            "battery",
            "distance",
            "rssi",
            "event"
        ].forEach(field => {
            const element = overlay.querySelector(
                `[data-telemetry-field="${field}"]`
            );

            if (!element) return;

            const current = telemetryValue(
                message,
                payload,
                field
            );

            if (current === undefined) return;

            const suffix =
                field === "battery"
                    ? "%"
                    : field === "rssi"
                        ? " dBm"
                        : "";

            element.textContent = value(current, suffix);
        });

        const eventTime = overlay.querySelector(
            '[data-telemetry-field="event_time"]'
        );

        if (eventTime && payload.event && message.received_at) {
            eventTime.textContent =
                new Date(message.received_at).toLocaleString();
        }

        const lastSeen = overlay.querySelector(
            '[data-telemetry-field="last_seen_at"]'
        );

        if (lastSeen) {
            lastSeen.textContent = message.received_at
                ? new Date(message.received_at).toLocaleString()
                : "Just now";
        }

        const fix = telemetryValue(message, payload, "fix");

        const hasFix =
            fix === true ||
            fix === 1 ||
            fix === "1" ||
            fix === "true";

        const latitude = telemetryValue(
            message,
            payload,
            "latitude"
        );

        const longitude = telemetryValue(
            message,
            payload,
            "longitude"
        );

        if (
            hasFix &&
            Number.isFinite(Number(latitude)) &&
            Number.isFinite(Number(longitude)) &&
            Math.abs(Number(latitude)) <= 90 &&
            Math.abs(Number(longitude)) <= 180
        ) {
            updateLocation(
                latitude,
                longitude,
                message.received_at
            );
        }

        appendTelemetryHistory(message);
    }

    function section(title, content) {
        const block = document.createElement("section");

        const heading = document.createElement("h3");
        heading.textContent = title;

        block.append(heading, content);

        return block;
    }

    function toast(message, type = "success") {
        if (typeof window.showToast === "function") {
            window.showToast(message, type);
        }
    }

    function updatePopupToggle(button, feature, state) {
        const on = feature === "ALARM" ? state.alarmOn : state.trackingOn;
        button.classList.toggle("is-on", on);
        button.setAttribute("aria-checked", String(on));
        const label = button.querySelector(".command-switch-label");
        if (label) label.textContent = on ? "ON" : "OFF";
    }

    function buildCommandControls(device, commands) {
        const panel = document.createElement("div");
        panel.className = "device-popup-command-list";

        const latest = {};
        for (const command of commands) {
            if (!["SUCCEEDED", "DELIVERED"].includes(command.status)) continue;
            const key = command.command.replace(/_(ON|OFF)$/, "");
            if (["ALARM", "TRACKING"].includes(key) && !latest[key]) {
                latest[key] = command.command;
            }
        }

        const state = {
            alarmOn: latest.ALARM === "ALARM_ON",
            trackingOn: latest.TRACKING === "TRACKING_ON"
        };
        activePopupCommandState = state;
        activePopupCommandDeviceId = device.device_id;
        Object.keys(activePopupCommandButtons).forEach(key => delete activePopupCommandButtons[key]);

        const caretakerActive = currentAccount?.role !== "CARETAKER" ||
            Boolean(caretakerDashboard?.caretaker?.shift_active);
        const endUserBlocked = currentAccount?.role === "END_USER" && Boolean(device.commands_disabled);
        const disabledReason = !caretakerActive
            ? "Activate your caretaker availability before sending commands."
            : endUserBlocked
                ? "Device commands are managed by your assigned caretaker."
                : "";

        const updateToggle = (button, feature) => updatePopupToggle(button, feature, state);

        const send = async (command, key, onSuccess) => {
            if (disabledReason) { toast(disabledReason, "error"); return; }
            if (commandBusy.has(key)) return;
            commandBusy.add(key);
            const buttons = panel.querySelectorAll("button, input");
            buttons.forEach(control => control.disabled = true);
            try {
                await API.post(`/devices/${encodeURIComponent(device.device_id)}/commands/`, {
                    command,
                    payload: command === "SET_THRESHOLD" ? { distance_threshold: key.value } : {}
                });
                if (onSuccess) onSuccess();
                toast(`${command} command sent to ${device.name || device.device_id}.`);
            } catch (error) {
                toast(error.message || `Could not send ${command}.`, "error");
            } finally {
                commandBusy.delete(key);
                buttons.forEach(control => control.disabled = Boolean(disabledReason));
            }
        };

        ["ALARM", "TRACKING"].forEach(feature => {
            const row = document.createElement("div");
            row.className = "device-popup-command-row";
            const text = document.createElement("div");
            text.className = "device-popup-command-copy";
            const small = document.createElement("span");
            small.textContent = "Available command";
            const name = document.createElement("strong");
            name.textContent = feature;
            text.append(small, name);

            const toggle = document.createElement("button");
            toggle.type = "button";
            toggle.className = "device-popup-switch";
            toggle.setAttribute("role", "switch");
            const track = document.createElement("span");
            track.className = "command-switch-track";
            const knob = document.createElement("span");
            knob.className = "command-switch-knob";
            const label = document.createElement("span");
            label.className = "command-switch-label";
            toggle.append(track, knob, label);
            toggle.disabled = Boolean(disabledReason);
            activePopupCommandButtons[feature] = toggle;
            updateToggle(toggle, feature);
            toggle.addEventListener("click", () => {
                const wasOn = feature === "ALARM" ? state.alarmOn : state.trackingOn;
                const command = `${feature}_${wasOn ? "OFF" : "ON"}`;
                send(command, `${device.device_id}:${feature}`, () => {
                    const nextState = !wasOn;
                    if (feature === "ALARM") state.alarmOn = nextState;
                    else state.trackingOn = nextState;
                    updateToggle(toggle, feature);
                    window.dispatchEvent(new CustomEvent("wad:device-command-state", {
                        detail: { deviceId: device.device_id, feature, isOn: nextState }
                    }));
                });
            });
            row.append(text, toggle);
            panel.appendChild(row);
        });

        const silentRow = document.createElement("div");
        silentRow.className = "device-popup-command-row";
        const silentText = document.createElement("div");
        silentText.className = "device-popup-command-copy";
        const silentSmall = document.createElement("span");
        silentSmall.textContent = "Available command";
        const silentName = document.createElement("strong");
        silentName.textContent = "SILENT / PANIC";
        silentText.append(silentSmall, silentName);
        const silentButton = document.createElement("button");
        silentButton.type = "button";
        silentButton.className = "device-popup-send-button";
        silentButton.textContent = "Send";
        silentButton.disabled = Boolean(disabledReason);
        silentButton.addEventListener("click", () => send("SILENT", `${device.device_id}:SILENT`));
        silentRow.append(silentText, silentButton);
        panel.appendChild(silentRow);

        const thresholdRow = document.createElement("div");
        thresholdRow.className = "device-popup-threshold";
        const thresholdLabel = document.createElement("label");
        thresholdLabel.textContent = "New threshold (meters)";
        const thresholdInput = document.createElement("input");
        thresholdInput.type = "number";
        thresholdInput.min = "1";
        thresholdInput.step = "1";
        thresholdInput.placeholder = "Enter meters";
        thresholdInput.disabled = Boolean(disabledReason);
        thresholdLabel.appendChild(thresholdInput);
        const thresholdButton = document.createElement("button");
        thresholdButton.type = "button";
        thresholdButton.className = "device-popup-send-button threshold-send-button";
        thresholdButton.textContent = "Send Request";
        thresholdButton.disabled = Boolean(disabledReason);
        thresholdButton.addEventListener("click", () => {
            const distance = Number(thresholdInput.value);
            if (!Number.isFinite(distance) || distance < 1) {
                toast("Enter a valid threshold of at least 1 meter.", "error");
                thresholdInput.focus();
                return;
            }
            if (!caretakerActive) { toast(disabledReason, "error"); return; }
            if (endUserBlocked) { toast(disabledReason, "error"); return; }
            if (commandBusy.has(`${device.device_id}:THRESHOLD`)) return;
            const busyKey = `${device.device_id}:THRESHOLD`;
            commandBusy.add(busyKey);
            thresholdButton.disabled = true;
            API.post(`/devices/${encodeURIComponent(device.device_id)}/commands/`, {
                command: "SET_THRESHOLD",
                payload: { distance_threshold: distance }
            }).then(result => {
                toast(result.detail || `Threshold request for ${distance} m sent to the Main User for approval.`);
                thresholdInput.value = "";
            }).catch(error => toast(error.message || "Could not send threshold request.", "error"))
              .finally(() => { commandBusy.delete(busyKey); thresholdButton.disabled = Boolean(disabledReason); });
        });
        thresholdRow.append(thresholdLabel, thresholdButton);
        panel.appendChild(thresholdRow);

        if (disabledReason) {
            const notice = document.createElement("p");
            notice.className = "device-popup-command-notice";
            notice.textContent = disabledReason;
            panel.appendChild(notice);
        }
        return panel;
    }

    async function showDevice(deviceId) {
        stopLocationStream();

        activeDeviceId = deviceId;

        const currentSession = locationSession;

        overlay.classList.remove("hidden");

        const content = overlay.querySelector(
            ".device-detail-content"
        );

        content.textContent = "Loading device information...";

        try {
            const [devices, telemetry, commands, account] =
                await Promise.all([
                    API.get("/devices/"),
                    API.get(`/devices/${encodeURIComponent(deviceId)}/telemetry/`),
                    API.get(`/devices/${encodeURIComponent(deviceId)}/commands/`),
                    currentAccount ? Promise.resolve(currentAccount) : API.get("/auth/me/")
                ]);
            currentAccount = account;
            if (currentAccount.role === "CARETAKER") {
                caretakerDashboard = await API.get("/caretaker/dashboard/");
            }

            const device = devices.find(
                row => row.device_id === deviceId
            );

            if (!device) {
                throw new Error(
                    "Device information is unavailable."
                );
            }

            const latest = telemetry[0] || {};
            const data = latest.payload || {};

            const info = document.createElement("div");
            info.className = "device-detail-grid";

            [
                item(
                    "Name",
                    value(device.name || device.device_id)
                ),

                item(
                    "Device ID",
                    value(device.device_id)
                ),

                item(
                    "Configuration",
                    device.configured
                        ? "Configured"
                        : "Unconfigured"
                ),

                item(
                    "Last seen",
                    device.last_seen_at
                        ? new Date(device.last_seen_at).toLocaleString()
                        : "Never",
                    "last_seen_at"
                ),

                item(
                    "Distance threshold",
                    value(device.distance_threshold, " m")
                ),

                item(
                    "Last event",
                    value(device.last_event),
                    "event"
                ),

                item(
                    "Event time",
                    device.last_event_at
                        ? new Date(device.last_event_at).toLocaleString()
                        : "—",
                    "event_time"
                ),

                item(
                    "Longitude",
                    value(
                        latest.longitude ??
                        data.gps?.lon ??
                        data.longitude
                    ),
                    "longitude"
                ),

                item(
                    "Latitude",
                    value(
                        latest.latitude ??
                        data.gps?.lat ??
                        data.latitude
                    ),
                    "latitude"
                ),

                item(
                    "GPS fix",
                    value(
                        latest.fix ??
                        data.gps?.fix ??
                        data.fix
                    ),
                    "fix"
                ),

                item(
                    "Battery",
                    value(
                        latest.battery ??
                        data.battery ??
                        data.battery_percent ??
                        data.sensors?.battery_percent,
                        "%"
                    ),
                    "battery"
                ),

                item(
                    "Distance",
                    value(
                        latest.distance ??
                        data.distance ??
                        data.sensors?.distance_cm
                    ),
                    "distance"
                ),

                item(
                    "RSSI",
                    value(
                        latest.rssi ??
                        data.rssi,
                        " dBm"
                    ),
                    "rssi"
                )

            ].forEach(el => info.appendChild(el));

            const commandList = buildCommandControls(device, commands);

            const history = document.createElement("div");

            if (!commands.length) {
                history.textContent = "No command history.";
            } else {
                commands.slice(0, 10).forEach(command => {
                    const line = document.createElement("p");

                    line.textContent =
                        `${command.command} — ${command.status} — ` +
                        `${new Date(command.created_at).toLocaleString()}`;

                    history.appendChild(line);
                });
            }

            const telemetryHistory = document.createElement("div");

            if (!telemetry.length) {
                telemetryHistory.textContent =
                    "No telemetry has been received yet.";
            } else {
                telemetry.slice(0, 10).forEach(row => {
                    const line = document.createElement("p");

                    line.textContent =
                        `${new Date(row.received_at).toLocaleString()} | ` +
                        `${row.payload?.event || "Telemetry"} | ` +
                        `Lat ${value(row.latitude)} | ` +
                        `Lon ${value(row.longitude)} | ` +
                        `Battery ${value(row.battery, "%")} | ` +
                        `Distance ${value(row.distance)} | ` +
                        `RSSI ${value(row.rssi)}`;

                    telemetryHistory.appendChild(line);
                });
            }

            activeTelemetryHistory = telemetryHistory;

            const locationBlock = document.createElement("section");

            const locationHeading = document.createElement("h3");
            locationHeading.textContent = "Live device location";

            const map = document.createElement("div");
            map.id = "device-live-map";
            map.className = "device-live-map";
            map.setAttribute("role", "application");
            map.setAttribute(
                "aria-label",
                "Live device location map"
            );

            const locationStatus = document.createElement("p");
            locationStatus.className = "device-location-status";
            locationStatus.textContent = "Loading map...";

            locationBlock.append(
                locationHeading,
                map,
                locationStatus
            );

            content.replaceChildren(
                locationBlock,
                section(
                    "Device information and latest telemetry",
                    info
                ),

                section("Commands", commandList),
                section("Recent command history", history),
                section("Recent telemetry", telemetryHistory)
            );

            overlay.querySelector(
                "#device-detail-title"
            ).textContent = device.name || device.device_id;

            const latestValidLocation = telemetry.find(row =>
                (
                    row.fix === true ||
                    row.fix === 1 ||
                    row.fix === "true"
                ) &&
                Number.isFinite(Number(row.latitude)) &&
                Number.isFinite(Number(row.longitude)) &&
                Math.abs(Number(row.latitude)) <= 90 &&
                Math.abs(Number(row.longitude)) <= 180
            ) || latest;

            await initializeLocationMap(
                deviceId,
                latestValidLocation,
                currentSession
            );

        } catch (error) {
            content.textContent =
                error.message ||
                "Could not load device details.";
        }
    }

    document.addEventListener("click", event => {
        const trigger = event.target.closest(
            ".device-detail-trigger"
        );

        if (
            !trigger ||
            event.target.closest(
                "button, input, select, textarea, a"
            )
        ) return;

        if (trigger.dataset.deviceId) {
            showDevice(trigger.dataset.deviceId);
        }
    });

    document.addEventListener("keydown", event => {
        const trigger = event.target.closest(
            ".device-detail-trigger"
        );

        if (
            trigger &&
            (event.key === "Enter" || event.key === " ")
        ) {
            event.preventDefault();
            showDevice(trigger.dataset.deviceId);
        }
    });
});
