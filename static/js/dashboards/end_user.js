
document.addEventListener("DOMContentLoaded", () => {

    const state = {
        user: null,
        devices: [],
        telegramAccounts: [],
        telegramRequests: [],
        telegramLoading: false,
        telegramSubmitting: false,
        commandBusy: new Set(),
        recordings: [],
    };

    const $ = id => document.getElementById(id);

    // --------------------------------------------------
    // HELPERS
    // --------------------------------------------------

    function showNotification(message, type = "success") {
        const notification = $("notification");

        notification.textContent = message;
        notification.className = `notification ${type}`;
        notification.classList.remove("hidden");

        if (type !== "error") {
            setTimeout(() => {
                notification.classList.add("hidden");
            }, 4000);
        }
    }

    function makeElement(tag, text = "", className = "") {
        const element = document.createElement(tag);
        element.textContent = text;

        if (className) {
            element.className = className;
        }

        return element;
    }

    function formatDate(value) {
        if (!value) return "Never";

        const date = new Date(value);

        if (Number.isNaN(date.getTime())) return "-";

        return date.toLocaleString();
    }

    // --------------------------------------------------
    // NAVIGATION
    // --------------------------------------------------

    function showSection(sectionName) {
        const section = $(`${sectionName}-section`);

        if (!section) {
            console.error(`Section not found: ${sectionName}`);
            return;
        }

        document.querySelectorAll(".content-section").forEach(item => {
            item.classList.toggle("active", item === section);
        });

        document.querySelectorAll(".menu-item").forEach(item => {
            item.classList.toggle(
                "active",
                item.dataset.section === sectionName
            );
        });

        const titles = {
            "my-devices": "My Devices",
            "login-failures": "Device Login Failures",
            "telegram": "Telegram Management",
            "recorded-voices": "Recorded Voices",
        };

        $("page-title").textContent =
            titles[sectionName] || "Dashboard";

        if (sectionName === "my-devices") {
            loadDevices();
        }

        if (sectionName === "login-failures") loadLoginFailures();

        if (sectionName === "telegram") {
            loadTelegramData();
        }

        if (sectionName === "recorded-voices") {
            loadRecordedVoices();
        }
    }

    document.querySelectorAll(".menu-item").forEach(button => {
        button.addEventListener("click", () => {
            showSection(button.dataset.section);
        });
    });

    // --------------------------------------------------
    // AUTHENTICATION
    // --------------------------------------------------

    async function initializeDashboard() {
        try {
            const user = await API.get("/auth/me/");

            if (user.role !== "END_USER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }

            state.user = user;

            $("welcome-message").textContent =
                `Welcome, ${user.username}`;

            await loadDevices();

        } catch (error) {
            console.error("Dashboard initialization failed:", error);
            showNotification(error.message, "error");
        }
    }

    $("logout-button").addEventListener("click", () => {
        API.clearToken();
        window.location.href = APP_URLS.login;
    });

    // --------------------------------------------------
    // DEVICES
    // --------------------------------------------------

    async function loadDevices() {
        const container = $("devices-container");

        container.replaceChildren(
            makeElement("p", "Loading devices...")
        );

        try {
            const devices = await API.get("/devices/");

            // Restore the last acknowledged alarm/tracking states.
            await Promise.all(devices.map(async device => {
                device.alarmOn = false;
                device.trackingOn = false;

                try {
                    const commands = await API.get(
                        `/devices/${encodeURIComponent(device.device_id)}/commands/`
                    );

                    const latestSuccessful = {};

                    for (const command of commands) {
                        if (command.status !== "SUCCEEDED") continue;

                        if (
                            ["ALARM_ON", "ALARM_OFF", "TRACKING_ON", "TRACKING_OFF"].includes(command.command)
                            && !latestSuccessful[command.command.replace(/_(ON|OFF)$/, "")]
                        ) {
                            latestSuccessful[command.command.replace(/_(ON|OFF)$/, "")] = command.command;
                        }
                    }

                    device.alarmOn = latestSuccessful.ALARM === "ALARM_ON";
                    device.trackingOn = latestSuccessful.TRACKING === "TRACKING_ON";

                } catch (historyError) {
                    console.warn(
                        `Could not load command history for ${device.device_id}`,
                        historyError
                    );
                }
            }));

            state.devices = devices;
            renderDevices();

        } catch (error) {
            console.error("Loading devices failed:", error);

            container.replaceChildren(
                makeElement("p", error.message)
            );

            showNotification(error.message, "error");
        }
    }

    async function loadLoginFailures() {
        const container = $("login-failures-container");
        container.replaceChildren(makeElement("p", "Loading login failures..."));
        try {
            const response = await API.get("/enduser/login-failures/");
            const failures = response.login_failures || [];
            container.replaceChildren();
            if (!failures.length) return container.appendChild(makeElement("p", "No unresolved device login failures."));
            failures.forEach(item => {
                const card = makeElement("div", "", "device-card");
                card.append(makeElement("h3", item.device_name || item.device_id), makeElement("p", `Device ID: ${item.device_id}`), makeElement("p", `Failure: ${item.error_code || "Login failed"}`), makeElement("p", `Occurrences: ${item.occurrence_count}`), makeElement("p", `Last failure: ${formatDate(item.last_failed_at)}`), makeElement("p", item.configuration_mode ? "Device is connected in configuration mode." : item.request_status === "PENDING" ? "Your request was sent. Waiting for Main User approval." : item.request_status === "APPROVED" ? "Main User approved the request. Provisioning is in progress." : item.request_status === "REJECTED" ? "The Main User rejected the previous request. You may retry after pressing the device configuration button again." : "Waiting for the device's physical configuration button and connection."));
                const button = makeElement("button", item.request_pending ? "Request pending Main User approval" : "Request Re-provisioning", "primary-button");
                button.type = "button"; button.disabled = !item.configuration_mode || item.request_pending;
                button.addEventListener("click", () => requestReprovisioning(item.provisioning_session_id));
                card.appendChild(button); container.appendChild(card);
            });
        } catch (error) { container.replaceChildren(makeElement("p", error.message)); showNotification(error.message, "error"); }
    }

    async function requestReprovisioning(sessionId) {
        try {
            const result = await API.post("/enduser/reprovision-requests/", { session_id: sessionId });
            showNotification(result.detail || "Request sent to the Main User.");
            await loadLoginFailures();
        } catch (error) { showNotification(error.message, "error"); await loadLoginFailures(); }
    }

    $("refresh-login-failures").addEventListener("click", loadLoginFailures);

    function renderDevices() {
        const devices = state.devices;
        const container = $("devices-container");

        $("total-devices").textContent = devices.length;

        $("configured-devices").textContent =
            devices.filter(device => device.configured).length;

        $("unconfigured-devices").textContent =
            devices.filter(device => !device.configured).length;

        container.replaceChildren();

        const commandsDisabled = devices.some(
            device => device.commands_disabled
        );

        $("command-control-notice").classList.toggle(
            "hidden",
            !commandsDisabled
        );

        if (!devices.length) {
            container.appendChild(
                makeElement("p", "No devices are assigned to your account.")
            );
            return;
        }

        devices.forEach(device => {
            const card = makeElement("div", "", "device-card");

            card.append(
                makeElement("h3", device.name || device.device_id),
                makeElement("p", `Device ID: ${device.device_id}`),
                makeElement(
                    "p",
                    `Configuration: ${
                        device.configured ? "Configured" : "Unconfigured"
                    }`,
                    device.configured
                        ? "status-configured"
                        : "status-unconfigured"
                ),
                makeElement(
                    "p",
                    `Last seen: ${formatDate(device.last_seen_at)}`
                ),
                makeElement(
                    "p",
                    `Distance threshold: ${device.distance_threshold ?? "-"}`
                )
            );

            const controls = makeElement(
                "div",
                "",
                "device-command-controls"
            );

            // ALARM SWITCH

            const alarmButton = makeElement(
                "button",
                `ALARM: ${device.alarmOn ? "ON" : "OFF"}`,
                `device-command-button${device.alarmOn ? " is-active" : ""}`
            );

            alarmButton.type = "button";

            alarmButton.disabled =
                !device.configured ||
                Boolean(device.commands_disabled) ||
                state.commandBusy.has(`${device.device_id}:ALARM`);

            alarmButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.alarmOn))
            );

            alarmButton.addEventListener(
                "click",
                () => toggleDeviceCommand(device, "ALARM")
            );

            // TRACKING SWITCH

            const trackingButton = makeElement(
                "button",
                `TRACKING: ${device.trackingOn ? "ON" : "OFF"}`,
                `device-command-button${device.trackingOn ? " is-active" : ""}`
            );

            trackingButton.type = "button";

            trackingButton.disabled =
                !device.configured ||
                Boolean(device.commands_disabled) ||
                state.commandBusy.has(`${device.device_id}:TRACKING`);

            trackingButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.trackingOn))
            );

            trackingButton.addEventListener(
                "click",
                () => toggleDeviceCommand(device, "TRACKING")
            );

            // SILENT / PANIC BUTTON

            const silentButton = makeElement(
                "button",
                "SILENT / PANIC",
                "device-command-button silent-button"
            );

            silentButton.type = "button";

            silentButton.disabled =
                !device.configured ||
                Boolean(device.commands_disabled) ||
                state.commandBusy.has(`${device.device_id}:SILENT`);

            silentButton.addEventListener(
                "click",
                () => sendSilentCommand(device)
            );

            const commandStatus = makeElement(
                "p",
                "",
                "device-command-status"
            );

            commandStatus.id = `command-status-${device.id}`;

            controls.append(
                alarmButton,
                trackingButton,
                silentButton,
                commandStatus
            );

            const thresholdControls = makeElement(
                "div",
                "",
                "threshold-command-controls"
            );
            thresholdControls.style.cssText =
                "display:flex;flex-wrap:wrap;align-items:end;gap:10px;margin-top:12px;";
            const thresholdLabel = makeElement(
                "label",
                "New threshold (meters)"
            );
            thresholdLabel.style.cssText =
                "display:block;color:#344054;font-size:.9rem;font-weight:600;";
            const thresholdInput = makeElement("input");
            thresholdInput.type = "number";
            thresholdInput.min = "1";
            thresholdInput.step = "1";
            thresholdInput.inputMode = "numeric";
            thresholdInput.placeholder = "Enter meters";
            thresholdInput.style.cssText =
                "display:block;min-width:150px;margin-top:5px;padding:9px 10px;border:1px solid #cbd3df;border-radius:8px;font:inherit;";
            thresholdInput.setAttribute("aria-label", "New distance threshold in meters");

            const thresholdButton = makeElement(
                "button",
                "Request threshold change",
                "device-command-button threshold-request-button"
            );
            thresholdButton.type = "button";
            thresholdButton.disabled =
                !device.configured ||
                Boolean(device.commands_disabled) ||
                state.commandBusy.has(`${device.device_id}:THRESHOLD`);
            thresholdButton.addEventListener("click", async () => {
                const value = Number(thresholdInput.value);
                if (!Number.isSafeInteger(value) || value <= 0) {
                    showNotification("Enter a positive whole number of meters.", "error");
                    return;
                }
                await requestThresholdChange(device, value);
            });
            thresholdControls.append(thresholdLabel, thresholdInput, thresholdButton);
            card.appendChild(thresholdControls);

            card.appendChild(controls);
            container.appendChild(card);
        });
    }

    // --------------------------------------------------
    // COMMAND SENDING
    // --------------------------------------------------

    async function sendDeviceCommand(device, command, busyKey) {

        if (device.commands_disabled) {
            showNotification(
                "Device commands are managed by your assigned caretaker.",
                "error"
            );
            return false;
        }

        if (state.commandBusy.has(busyKey)) return false;

        state.commandBusy.add(busyKey);
        renderDevices();

        try {
            await API.post(
                `/devices/${encodeURIComponent(device.device_id)}/commands/`,
                {
                    command,
                    payload: {}
                }
            );

            return true;

        } catch (error) {
            showNotification(error.message, "error");
            return false;

        } finally {
            state.commandBusy.delete(busyKey);
            renderDevices();
        }
    }

    async function requestThresholdChange(device, value) {
        const busyKey = `${device.device_id}:THRESHOLD`;
        if (state.commandBusy.has(busyKey)) return;

        state.commandBusy.add(busyKey);
        renderDevices();
        try {
            const result = await API.post(
                `/devices/${encodeURIComponent(device.device_id)}/commands/`,
                {
                    command: "SET_THRESHOLD",
                    payload: { distance_threshold: value }
                }
            );
            showNotification(
                result.detail ||
                `Threshold request for ${value} m sent to the Main User for approval.`
            );
        } catch (error) {
            showNotification(error.message, "error");
        } finally {
            state.commandBusy.delete(busyKey);
            renderDevices();
        }
    }

    async function toggleDeviceCommand(device, feature) {

        const isOn =
            feature === "ALARM"
                ? device.alarmOn
                : device.trackingOn;

        const command = `${feature}_${isOn ? "OFF" : "ON"}`;

        const success = await sendDeviceCommand(
            device,
            command,
            `${device.device_id}:${feature}`
        );

        if (success) {

            if (feature === "ALARM") {
                device.alarmOn = !isOn;
            } else {
                device.trackingOn = !isOn;
            }

            renderDevices();

            showNotification(
                `${command} command sent to ${device.name || device.device_id}.`
            );
        }
    }

    async function sendSilentCommand(device) {

        const success = await sendDeviceCommand(
            device,
            "SILENT",
            `${device.device_id}:SILENT`
        );

        if (success) {
            showNotification(
                `SILENT command sent to ${device.name || device.device_id}.`
            );
        }
    }

    $("refresh-devices").addEventListener("click", loadDevices);

    // --------------------------------------------------
    // TELEGRAM MANAGEMENT
    // --------------------------------------------------

    async function loadTelegramData() {

        if (state.telegramLoading) return;

        state.telegramLoading = true;

        $("telegram-accounts").replaceChildren(
            makeElement("p", "Loading Telegram accounts...")
        );

        $("telegram-request-history").replaceChildren(
            makeElement("p", "Loading requests...")
        );

        try {
            const result = await API.get("/telegram/");

            state.telegramAccounts = result.linked_accounts || [];
            state.telegramRequests = result.requests || [];

            renderTelegramAccounts();
            renderTelegramRequests();

        } catch (error) {
            console.error("Loading Telegram data failed:", error);

            $("telegram-accounts").replaceChildren(
                makeElement("p", error.message)
            );

            $("telegram-request-history").replaceChildren(
                makeElement("p", error.message)
            );

            showNotification(error.message, "error");

        } finally {
            state.telegramLoading = false;
        }
    }

    function renderTelegramAccounts() {

        const container = $("telegram-accounts");

        container.replaceChildren();

        if (!state.telegramAccounts.length) {
            container.appendChild(
                makeElement("p", "No Telegram accounts linked.")
            );
            return;
        }

        const requestButton = makeElement(
            "button",
            "Request removal approval",
            "danger-button"
        );

        requestButton.type = "button";

        requestButton.addEventListener(
            "click",
            createTelegramRemovalRequest
        );

        container.appendChild(requestButton);

        state.telegramAccounts.forEach(account => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement("strong", `Telegram account #${account.id}`),
                makeElement("p", `Chat ID: ${account.chat_id}`),
                makeElement("p", `Linked: ${formatDate(account.linked_at)}`)
            );

            container.appendChild(card);
        });
    }

    function renderTelegramRequests() {

        const container = $("telegram-request-history");

        container.replaceChildren();

        if (!state.telegramRequests.length) {
            container.appendChild(
                makeElement("p", "No Telegram requests found.")
            );
            return;
        }

        state.telegramRequests.forEach(item => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement(
                    "strong",
                    item.action === "ADD"
                        ? "Add Telegram account"
                        : "Remove Telegram account"
                ),
                makeElement("p", `Status: ${item.status}`),
                makeElement("p", `Requested: ${formatDate(item.created_at)}`)
            );

            if (item.status === "PENDING") {
                card.appendChild(
                    makeElement("p", "Waiting for Main User approval.")
                );

            } else if (item.status === "REJECTED") {
                card.appendChild(
                    makeElement("p", "This request was rejected.")
                );

            } else if (item.status === "FULFILLED") {
                card.appendChild(
                    makeElement(
                        "p",
                        "This request has been completed and cannot be reused."
                    )
                );
            }

            if (item.action === "ADD" && item.status === "APPROVED") {

                if (item.link_url) {

                    const link = makeElement(
                        "a",
                        "Open Telegram linking link"
                    );

                    link.href = item.link_url;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";

                    card.appendChild(link);

                    card.appendChild(
                        makeElement(
                            "p",
                            `Link expires: ${formatDate(item.expires_at)}`
                        )
                    );

                } else {

                    const label = item.expires_at
                        ? "Generate a new Telegram link"
                        : "Generate Telegram link";

                    const generateButton = makeElement(
                        "button",
                        label,
                        "primary-button"
                    );

                    generateButton.type = "button";

                    generateButton.addEventListener(
                        "click",
                        () => generateTelegramLink(item.id)
                    );

                    card.appendChild(generateButton);
                }
            }

            if (item.action === "REMOVE" && item.status === "APPROVED") {

                card.appendChild(
                    makeElement(
                        "p",
                        "Choose which linked Telegram account to remove:"
                    )
                );

                if (!state.telegramAccounts.length) {

                    card.appendChild(
                        makeElement("p", "No linked Telegram accounts remain.")
                    );

                } else {

                    state.telegramAccounts.forEach(account => {

                        const removeButton = makeElement(
                            "button",
                            `Remove account #${account.id}`,
                            "danger-button"
                        );

                        removeButton.type = "button";

                        removeButton.addEventListener(
                            "click",
                            () => removeTelegramAccount(item.id, account.id)
                        );

                        card.appendChild(removeButton);
                    });
                }
            }

            container.appendChild(card);
        });
    }

    async function createTelegramLink() {

        if (state.telegramSubmitting) return;

        state.telegramSubmitting = true;

        const button = $("link-telegram");
        button.disabled = true;

        try {
            const result = await API.post(
                "/telegram/",
                { action: "ADD" }
            );

            showNotification(
                result.detail || "Telegram addition request submitted."
            );

            await loadTelegramData();

        } catch (error) {
            console.error("Telegram linking request failed:", error);
            showNotification(error.message, "error");

        } finally {
            state.telegramSubmitting = false;
            button.disabled = false;
        }
    }

    async function createTelegramRemovalRequest() {

        if (!confirm(
            "Request approval to remove one of your linked Telegram accounts?"
        )) return;

        if (state.telegramSubmitting) return;

        state.telegramSubmitting = true;

        try {
            const result = await API.post(
                "/telegram/",
                { action: "REMOVE" }
            );

            showNotification(
                result.detail || "Telegram removal approval requested."
            );

            await loadTelegramData();

        } catch (error) {
            console.error("Telegram removal request failed:", error);
            showNotification(error.message, "error");

        } finally {
            state.telegramSubmitting = false;
        }
    }

    async function generateTelegramLink(requestId) {

        if (state.telegramSubmitting) return;

        state.telegramSubmitting = true;

        try {
            const result = await API.post(
                `/telegram/requests/${requestId}/generate-link/`,
                {}
            );

            showNotification(
                result.detail || "Telegram link generated."
            );

            await loadTelegramData();

        } catch (error) {
            showNotification(error.message, "error");

        } finally {
            state.telegramSubmitting = false;
        }
    }

    async function removeTelegramAccount(requestId, accountId) {

        if (!confirm(
            `Remove Telegram account #${accountId}? This uses the approved removal request.`
        )) return;

        if (state.telegramSubmitting) return;

        state.telegramSubmitting = true;

        try {
            const result = await API.post(
                `/telegram/requests/${requestId}/remove/`,
                {
                    telegram_account_id: accountId,
                }
            );

            showNotification(
                result.detail || "Telegram account removed."
            );

            await loadTelegramData();

        } catch (error) {
            console.error("Telegram account removal failed:", error);
            showNotification(error.message, "error");

        } finally {
            state.telegramSubmitting = false;
        }
    }

    $("link-telegram").addEventListener(
        "click",
        createTelegramLink
    );

    $("refresh-telegram").addEventListener(
        "click",
        loadTelegramData
    );


    // --------------------------------------------------
    // RECORDED VOICES
    // --------------------------------------------------

    async function loadRecordedVoices() {
        const container = $("recorded-voices-list");
        container.replaceChildren(makeElement("p", "Loading recordings..."));

        try {
            state.recordings = await API.get("/recorded-voices/");
            renderRecordedVoices();
        } catch (error) {
            container.replaceChildren(makeElement("p", error.message));
            showNotification(error.message, "error");
        }
    }

    function formatVoiceFileSize(bytes) {
        if (!bytes) return "0 KB";
        return bytes < 1024 * 1024
            ? `${(bytes / 1024).toFixed(1)} KB`
            : `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    }

    function renderRecordedVoices() {
        const container = $("recorded-voices-list");
        container.replaceChildren();

        if (!state.recordings || !state.recordings.length) {
            container.appendChild(makeElement("p", "No voice recordings received yet."));
            return;
        }

        // API returns device groups in order, with newest recordings first per device.
        const groups = new Map();
        state.recordings.forEach(recording => {
            const key = recording.device_id || recording.device_name || "unknown";
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(recording);
        });

        for (const [deviceKey, recordings] of groups) {
            const heading = makeElement(
                "h3",
                recordings[0].device_name || recordings[0].device_id || "Device"
            );
            heading.className = "recorded-voice-device-heading";
            container.appendChild(heading);

            const group = makeElement("div", "", "recorded-voices-list");
            recordings.forEach(recording => {
                const card = makeElement("div", "", "recorded-voice-card");
                const title = makeElement("h3", recording.original_filename || "Voice recording");
                const date = makeElement("p", `Received: ${formatDate(recording.received_at)}`);
                const size = makeElement("p", `Size: ${formatVoiceFileSize(recording.file_size)}`);
                const audio = document.createElement("audio");
                audio.controls = true;
                audio.hidden = true;

                let blobPromise = null;
                async function getBlob() {
                    if (!blobPromise) {
                        blobPromise = fetch(`${API_BASE_URL}${recording.play_url}`, {
                            headers: { Authorization: `Token ${API.getToken()}` }
                        }).then(async response => {
                            if (response.status === 401) {
                                API.clearToken();
                                window.location.href = APP_URLS.login;
                                throw new Error("Your session has expired.");
                            }
                            if (!response.ok) throw new Error("Unable to load recording.");
                            return response.blob();
                        }).catch(error => {
                            blobPromise = null;
                            throw error;
                        });
                    }
                    return blobPromise;
                }

                const play = makeElement("button", "Load and Play", "primary-button");
                play.type = "button";
                play.addEventListener("click", async () => {
                    try {
                        if (!audio.src) {
                            audio.src = URL.createObjectURL(await getBlob());
                            audio.hidden = false;
                        }
                        await audio.play();
                    } catch (error) {
                        showNotification(error.message, "error");
                    }
                });

                const download = makeElement("button", "Download", "secondary-button");
                download.type = "button";
                download.addEventListener("click", async () => {
                    let objectUrl;
                    try {
                        objectUrl = URL.createObjectURL(await getBlob());
                        const link = document.createElement("a");
                        link.href = objectUrl;
                        link.download = recording.original_filename || "recording";
                        document.body.appendChild(link);
                        link.click();
                        link.remove();
                    } catch (error) {
                        showNotification(error.message, "error");
                    } finally {
                        if (objectUrl) setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
                    }
                });

                card.append(title, date, size, play, download, audio);
                group.appendChild(card);
            });
            container.appendChild(group);
        }
    }

    $("refresh-recorded-voices").addEventListener("click", loadRecordedVoices);


    // --------------------------------------------------
    // START
    // --------------------------------------------------

    initializeDashboard();

});