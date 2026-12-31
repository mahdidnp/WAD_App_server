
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

    function stopLocationStream() {
        locationSession += 1;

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
            const [devices, telemetry, commands] =
                await Promise.all([
                    API.get("/devices/"),
                    API.get(
                        `/devices/${encodeURIComponent(deviceId)}/telemetry/`
                    ),
                    API.get(
                        `/devices/${encodeURIComponent(deviceId)}/commands/`
                    )
                ]);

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

            const commandList = document.createElement("div");
            commandList.className = "device-detail-commands";

            const commandNames = [
                "ALARM",
                "TRACKING",
                "SILENT / PANIC",
                "SET_THRESHOLD"
            ];

            commandNames.forEach(name => {
                commandList.appendChild(
                    item("Available command", name)
                );
            });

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
