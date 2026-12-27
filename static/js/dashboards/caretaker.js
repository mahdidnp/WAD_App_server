
document.addEventListener("DOMContentLoaded", () => {

    const state = {
        user: null,
        dashboard: null,
        commandBusy: new Set(),
    };

    const $ = id => document.getElementById(id);

    const titles = {
        overview: "Overview",
        telegram: "Telegram Management",
        devices: "Devices",
    };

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

    function setLoading(container, message) {
        $(container).replaceChildren(
            makeElement("p", message)
        );
    }

    // --------------------------------------------------
    // DEVICE HELPERS
    // --------------------------------------------------

    function getAllDevices() {
        return (state.dashboard?.end_users || [])
            .flatMap(user => user.devices || []);
    }

    async function loadDeviceCommandState(device) {

        device.alarmOn = false;
        device.trackingOn = false;

        try {
            const commands = await API.get(
                `/devices/${encodeURIComponent(device.device_id)}/commands/`
            );

            const latestSuccessful = {};

            for (const command of commands) {

                if (command.status !== "SUCCEEDED") continue;

                const key = command.command.replace(/_(ON|OFF)$/, "");

                if (
                    ["ALARM", "TRACKING"].includes(key) &&
                    !latestSuccessful[key]
                ) {
                    latestSuccessful[key] = command.command;
                }
            }

            device.alarmOn =
                latestSuccessful.ALARM === "ALARM_ON";

            device.trackingOn =
                latestSuccessful.TRACKING === "TRACKING_ON";

        } catch (error) {
            console.warn(
                `Could not load command history for ${device.device_id}`,
                error
            );
        }
    }

    // --------------------------------------------------
    // COMMAND SENDING
    // --------------------------------------------------

    async function sendCaretakerDeviceCommand(
        device,
        command,
        busyKey
    ) {

        if (!state.dashboard?.caretaker?.shift_active) {
            showNotification(
                "Activate your caretaker availability before sending commands.",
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

    async function requestCaretakerThresholdChange(device, value) {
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

    async function toggleCaretakerDeviceCommand(device, feature) {

        const isOn =
            feature === "ALARM"
                ? device.alarmOn
                : device.trackingOn;

        const command = `${feature}_${isOn ? "OFF" : "ON"}`;

        const success = await sendCaretakerDeviceCommand(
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

    async function sendCaretakerSilentCommand(device) {

        const success = await sendCaretakerDeviceCommand(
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

    // --------------------------------------------------
    // AUTHENTICATION
    // --------------------------------------------------

    async function initializeDashboard() {

        try {
            const user = await API.get("/auth/me/");

            if (user.role !== "CARETAKER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }

            state.user = user;

            $("welcome-message").textContent =
                `Welcome, ${user.username}`;

            await loadDashboard();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");
        }
    }

    $("logout-button").addEventListener("click", () => {
        API.clearToken();
        window.location.href = APP_URLS.login;
    });

    // --------------------------------------------------
    // NAVIGATION
    // --------------------------------------------------

    function showSection(name) {

        document.querySelectorAll(".content-section")
            .forEach(section => section.classList.remove("active"));

        document.querySelectorAll(".menu-item")
            .forEach(button => button.classList.remove("active"));

        const section = $(`${name}-section`);

        if (!section) return;

        section.classList.add("active");

        const button = document.querySelector(
            `.menu-item[data-section="${name}"]`
        );

        if (button) button.classList.add("active");

        $("page-title").textContent = titles[name];

        if (name === "overview") {
            renderOverview();
        }

        if (name === "devices") {
            renderDevices();
        }

        if (name === "telegram") {
            loadTelegramData();
        }
    }

    document.querySelectorAll(".menu-item")
        .forEach(button => {
            button.addEventListener("click", () => {
                showSection(button.dataset.section);
            });
        });

    // --------------------------------------------------
    // DASHBOARD DATA
    // --------------------------------------------------

    async function loadDashboard() {

        setLoading("overview-users", "Loading devices...");
        setLoading("devices-container", "Loading devices...");

        try {
            state.dashboard = await API.get(
                "/caretaker/dashboard/"
            );

            await Promise.all(
                getAllDevices().map(loadDeviceCommandState)
            );

            renderOverview();
            renderDevices();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");

            setLoading("overview-users", error.message);
            setLoading("devices-container", error.message);
        }
    }

    $("refresh-dashboard").addEventListener(
        "click",
        loadDashboard
    );

    $("caretaker-shift-toggle").addEventListener(
        "click",
        toggleCaretakerShift
    );

    $("refresh-devices").addEventListener(
        "click",
        loadDashboard
    );

    // --------------------------------------------------
    // OVERVIEW
    // --------------------------------------------------

    function renderOverview() {

        if (!state.dashboard) return;

        const caretaker = state.dashboard.caretaker;
        const endUsers = state.dashboard.end_users || [];
        const devices = getAllDevices();

        $("total-end-users").textContent = endUsers.length;

        $("total-devices").textContent = devices.length;

        $("configured-devices").textContent =
            devices.filter(device => device.configured).length;

        const active = caretaker.shift_active;
        const pending = caretaker.pending_deactivation;

        $("shift-status").textContent =
            pending
                ? "Deactivation Pending"
                : active
                    ? "Active"
                    : "Inactive";

        $("shift-status").className =
            `shift-status ${
                pending ? "pending" : active ? "active" : "inactive"
            }`;

        $("shift-description").textContent =
            pending
                ? "Your deactivation request is waiting for Main User approval."
                : active
                    ? "Your availability is currently active."
                    : "Your availability is currently inactive.";

        const toggle = $("caretaker-shift-toggle");

        toggle.disabled = false;

        if (pending) {
            toggle.textContent = "Cancel Deactivation Request";
            toggle.className = "primary-button";

        } else if (active) {
            toggle.textContent = "Deactivate Availability";
            toggle.className = "danger-button";

        } else {
            toggle.textContent = "Activate Availability";
            toggle.className = "primary-button";
        }

        const container = $("overview-users");

        container.replaceChildren();

        if (!endUsers.length) {
            container.appendChild(
                makeElement("p", "You have no assigned End Users.")
            );
            return;
        }

        endUsers.forEach(user => {

            const card = makeElement("div", "", "user-card");

            const heading = makeElement(
                "h3",
                user.full_name || user.username
            );

            const username = makeElement(
                "p",
                `Username: ${user.username}`
            );

            const count = makeElement(
                "p",
                `Devices: ${(user.devices || []).length}`
            );

            card.append(heading, username, count);

            container.appendChild(card);
        });
    }

    // --------------------------------------------------
    // CARETAKER AVAILABILITY
    // --------------------------------------------------

    async function toggleCaretakerShift() {

        const caretaker = state.dashboard?.caretaker;

        if (!caretaker) return;

        const pending = caretaker.pending_deactivation;
        const active = caretaker.shift_active;

        let action;

        if (pending) {
            action = "activate";

        } else if (active) {
            action = "deactivate";

        } else {
            action = "activate";
        }

        const messages = {
            activate: "Activate your caretaker availability?",
            deactivate: "Request deactivation of your caretaker availability.",
        };

        if (!confirm(messages[action])) return;

        const button = $("caretaker-shift-toggle");
        button.disabled = true;

        try {
            const result = await API.post(
                "/caretaker/shift/",
                {
                    action: action,
                }
            );

            if (result.pending) {
                showNotification(
                    "Deactivation request sent. Your availability remains active until approval."
                );

            } else if (result.shift_active) {
                showNotification(
                    pending
                        ? "Deactivation request cancelled."
                        : "Your availability is now active."
                );

            } else {
                showNotification(
                    "Your availability is now inactive."
                );
            }

            await loadDashboard();

        } catch (error) {
            showNotification(error.message, "error");

        } finally {
            button.disabled = false;
        }
    }

    // --------------------------------------------------
    // DEVICES PAGE
    // --------------------------------------------------

    function renderDevices() {

        const container = $("devices-container");

        if (!container) return;

        container.replaceChildren();

        const endUsers = state.dashboard?.end_users || [];

        const entries = endUsers.flatMap(user =>
            (user.devices || []).map(device => ({
                device,
                user
            }))
        );

        if (!entries.length) {
            container.appendChild(
                makeElement(
                    "p",
                    "No devices are available from your assigned End Users."
                )
            );
            return;
        }

        const shiftInactive =
            !state.dashboard?.caretaker?.shift_active;

        entries.forEach(({ device, user }) => {

            const card = makeElement(
                "article",
                "",
                "device-card"
            );

            card.append(
                makeElement(
                    "h3",
                    device.name || device.device_id
                ),

                makeElement(
                    "p",
                    `Device ID: ${device.device_id}`
                ),

                makeElement(
                    "p",
                    `End User: ${user.full_name || user.username}`
                ),

                makeElement(
                    "p",
                    `Username: ${user.username}`
                ),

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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:ALARM`);

            alarmButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.alarmOn))
            );

            alarmButton.addEventListener(
                "click",
                () => toggleCaretakerDeviceCommand(device, "ALARM")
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:TRACKING`);

            trackingButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.trackingOn))
            );

            trackingButton.addEventListener(
                "click",
                () => toggleCaretakerDeviceCommand(device, "TRACKING")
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:SILENT`);

            silentButton.addEventListener(
                "click",
                () => sendCaretakerSilentCommand(device)
            );

            controls.append(
                alarmButton,
                trackingButton,
                silentButton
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:THRESHOLD`);
            thresholdButton.addEventListener("click", async () => {
                const value = Number(thresholdInput.value);
                if (!Number.isSafeInteger(value) || value <= 0) {
                    showNotification("Enter a positive whole number of meters.", "error");
                    return;
                }
                await requestCaretakerThresholdChange(device, value);
            });
            thresholdControls.append(thresholdLabel, thresholdInput, thresholdButton);
            card.appendChild(thresholdControls);

            card.appendChild(controls);

            if (shiftInactive) {
                card.appendChild(
                    makeElement(
                        "p",
                        "Activate your availability to control this device.",
                        "device-command-hint"
                    )
                );
            }

            container.appendChild(card);
        });
    }

    // --------------------------------------------------
    // TELEGRAM MANAGEMENT
    // --------------------------------------------------

    async function loadTelegramData() {

        $("telegram-accounts").replaceChildren(
            makeElement("p", "Loading Telegram accounts...")
        );

        $("telegram-request-history").replaceChildren(
            makeElement("p", "Loading requests...")
        );

        try {
            const result = await API.get("/telegram/");

            const accounts = result.linked_accounts || [];
            const requests = result.requests || [];

            renderTelegramAccounts(accounts);
            renderTelegramRequests(requests, accounts);

        } catch (error) {
            showNotification(error.message, "error");

            $("telegram-accounts").replaceChildren(
                makeElement("p", error.message)
            );

            $("telegram-request-history").replaceChildren(
                makeElement("p", error.message)
            );
        }
    }

    function renderTelegramAccounts(accounts) {

        const container = $("telegram-accounts");

        container.replaceChildren();

        if (!accounts.length) {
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

        accounts.forEach(account => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement(
                    "strong",
                    `Telegram account #${account.id}`
                ),

                makeElement(
                    "p",
                    `Chat ID: ${account.chat_id}`
                ),

                makeElement(
                    "p",
                    `Linked: ${formatDate(account.linked_at)}`
                )
            );

            container.appendChild(card);
        });
    }

    function renderTelegramRequests(requests, accounts) {

        const container = $("telegram-request-history");

        container.replaceChildren();

        if (!requests.length) {
            container.appendChild(
                makeElement("p", "No Telegram requests found.")
            );
            return;
        }

        requests.forEach(item => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement(
                    "strong",
                    item.action === "ADD"
                        ? "Add Telegram account"
                        : "Remove Telegram account"
                ),

                makeElement(
                    "p",
                    `Status: ${item.status}`
                ),

                makeElement(
                    "p",
                    `Requested: ${formatDate(item.created_at)}`
                )
            );

            if (item.status === "PENDING") {
                card.appendChild(
                    makeElement(
                        "p",
                        "Waiting for Main User approval."
                    )
                );

            } else if (item.status === "REJECTED") {
                card.appendChild(
                    makeElement(
                        "p",
                        "This request was rejected."
                    )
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

                if (!accounts.length) {

                    card.appendChild(
                        makeElement(
                            "p",
                            "No linked Telegram accounts remain."
                        )
                    );

                } else {

                    accounts.forEach(account => {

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
            showNotification(error.message, "error");
        }
    }

    async function createTelegramRemovalRequest() {

        if (!confirm(
            "Request approval to remove one of your linked Telegram accounts?"
        )) return;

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
            showNotification(error.message, "error");
        }
    }

    async function generateTelegramLink(requestId) {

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
        }
    }

    async function removeTelegramAccount(requestId, accountId) {

        if (!confirm(
            `Remove Telegram account #${accountId}? This uses the approved removal request.`
        )) return;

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
            showNotification(error.message, "error");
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
    // START
    // --------------------------------------------------

    initializeDashboard();

});

document.addEventListener("DOMContentLoaded", () => {

    const state = {
        user: null,
        dashboard: null,
        commandBusy: new Set(),
        recordings: [],
    };

    const $ = id => document.getElementById(id);

    const titles = {
        overview: "Overview",
        telegram: "Telegram Management",
        devices: "Devices",
        "recorded-voices": "Recorded Voices",
    };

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

    function setLoading(container, message) {
        $(container).replaceChildren(
            makeElement("p", message)
        );
    }

    // --------------------------------------------------
    // DEVICE HELPERS
    // --------------------------------------------------

    function getAllDevices() {
        return (state.dashboard?.end_users || [])
            .flatMap(user => user.devices || []);
    }

    async function loadDeviceCommandState(device) {

        device.alarmOn = false;
        device.trackingOn = false;

        try {
            const commands = await API.get(
                `/devices/${encodeURIComponent(device.device_id)}/commands/`
            );

            const latestSuccessful = {};

            for (const command of commands) {

                if (command.status !== "SUCCEEDED") continue;

                const key = command.command.replace(/_(ON|OFF)$/, "");

                if (
                    ["ALARM", "TRACKING"].includes(key) &&
                    !latestSuccessful[key]
                ) {
                    latestSuccessful[key] = command.command;
                }
            }

            device.alarmOn =
                latestSuccessful.ALARM === "ALARM_ON";

            device.trackingOn =
                latestSuccessful.TRACKING === "TRACKING_ON";

        } catch (error) {
            console.warn(
                `Could not load command history for ${device.device_id}`,
                error
            );
        }
    }

    // --------------------------------------------------
    // COMMAND SENDING
    // --------------------------------------------------

    async function sendCaretakerDeviceCommand(
        device,
        command,
        busyKey
    ) {

        if (!state.dashboard?.caretaker?.shift_active) {
            showNotification(
                "Activate your caretaker availability before sending commands.",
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

    async function requestCaretakerThresholdChange(device, value) {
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

    async function toggleCaretakerDeviceCommand(device, feature) {

        const isOn =
            feature === "ALARM"
                ? device.alarmOn
                : device.trackingOn;

        const command = `${feature}_${isOn ? "OFF" : "ON"}`;

        const success = await sendCaretakerDeviceCommand(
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

    async function sendCaretakerSilentCommand(device) {

        const success = await sendCaretakerDeviceCommand(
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

    // --------------------------------------------------
    // AUTHENTICATION
    // --------------------------------------------------

    async function initializeDashboard() {

        try {
            const user = await API.get("/auth/me/");

            if (user.role !== "CARETAKER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }

            state.user = user;

            $("welcome-message").textContent =
                `Welcome, ${user.username}`;

            await loadDashboard();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");
        }
    }

    $("logout-button").addEventListener("click", () => {
        API.clearToken();
        window.location.href = APP_URLS.login;
    });

    // --------------------------------------------------
    // NAVIGATION
    // --------------------------------------------------

    function showSection(name) {

        document.querySelectorAll(".content-section")
            .forEach(section => section.classList.remove("active"));

        document.querySelectorAll(".menu-item")
            .forEach(button => button.classList.remove("active"));

        const section = $(`${name}-section`);

        if (!section) return;

        section.classList.add("active");

        const button = document.querySelector(
            `.menu-item[data-section="${name}"]`
        );

        if (button) button.classList.add("active");

        $("page-title").textContent = titles[name];

        if (name === "overview") {
            renderOverview();
        }

        if (name === "devices") {
            renderDevices();
        }

        if (name === "telegram") {
            loadTelegramData();
        }

        if (name === "recorded-voices") {
            loadRecordedVoices();
        }
    }

    document.querySelectorAll(".menu-item")
        .forEach(button => {
            button.addEventListener("click", () => {
                showSection(button.dataset.section);
            });
        });

    // --------------------------------------------------
    // DASHBOARD DATA
    // --------------------------------------------------

    async function loadDashboard() {

        setLoading("overview-users", "Loading devices...");
        setLoading("devices-container", "Loading devices...");

        try {
            state.dashboard = await API.get(
                "/caretaker/dashboard/"
            );

            await Promise.all(
                getAllDevices().map(loadDeviceCommandState)
            );

            renderOverview();
            renderDevices();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");

            setLoading("overview-users", error.message);
            setLoading("devices-container", error.message);
        }
    }

    $("refresh-dashboard").addEventListener(
        "click",
        loadDashboard
    );

    $("caretaker-shift-toggle").addEventListener(
        "click",
        toggleCaretakerShift
    );

    $("refresh-devices").addEventListener(
        "click",
        loadDashboard
    );

    // --------------------------------------------------
    // OVERVIEW
    // --------------------------------------------------

    function renderOverview() {

        if (!state.dashboard) return;

        const caretaker = state.dashboard.caretaker;
        const endUsers = state.dashboard.end_users || [];
        const devices = getAllDevices();

        $("total-end-users").textContent = endUsers.length;

        $("total-devices").textContent = devices.length;

        $("configured-devices").textContent =
            devices.filter(device => device.configured).length;

        const active = caretaker.shift_active;
        const pending = caretaker.pending_deactivation;

        $("shift-status").textContent =
            pending
                ? "Deactivation Pending"
                : active
                    ? "Active"
                    : "Inactive";

        $("shift-status").className =
            `shift-status ${
                pending ? "pending" : active ? "active" : "inactive"
            }`;

        $("shift-description").textContent =
            pending
                ? "Your deactivation request is waiting for Main User approval."
                : active
                    ? "Your availability is currently active."
                    : "Your availability is currently inactive.";

        const toggle = $("caretaker-shift-toggle");

        toggle.disabled = false;

        if (pending) {
            toggle.textContent = "Cancel Deactivation Request";
            toggle.className = "primary-button";

        } else if (active) {
            toggle.textContent = "Deactivate Availability";
            toggle.className = "danger-button";

        } else {
            toggle.textContent = "Activate Availability";
            toggle.className = "primary-button";
        }

        const container = $("overview-users");

        container.replaceChildren();

        if (!endUsers.length) {
            container.appendChild(
                makeElement("p", "You have no assigned End Users.")
            );
            return;
        }

        endUsers.forEach(user => {

            const card = makeElement("div", "", "user-card");

            const heading = makeElement(
                "h3",
                user.full_name || user.username
            );

            const username = makeElement(
                "p",
                `Username: ${user.username}`
            );

            const count = makeElement(
                "p",
                `Devices: ${(user.devices || []).length}`
            );

            card.append(heading, username, count);

            container.appendChild(card);
        });
    }

    // --------------------------------------------------
    // CARETAKER AVAILABILITY
    // --------------------------------------------------

    async function toggleCaretakerShift() {

        const caretaker = state.dashboard?.caretaker;

        if (!caretaker) return;

        const pending = caretaker.pending_deactivation;
        const active = caretaker.shift_active;

        let action;

        if (pending) {
            action = "activate";

        } else if (active) {
            action = "deactivate";

        } else {
            action = "activate";
        }

        const messages = {
            activate: "Activate your caretaker availability?",
            deactivate: "Request deactivation of your caretaker availability.",
        };

        if (!confirm(messages[action])) return;

        const button = $("caretaker-shift-toggle");
        button.disabled = true;

        try {
            const result = await API.post(
                "/caretaker/shift/",
                {
                    action: action,
                }
            );

            if (result.pending) {
                showNotification(
                    "Deactivation request sent. Your availability remains active until approval."
                );

            } else if (result.shift_active) {
                showNotification(
                    pending
                        ? "Deactivation request cancelled."
                        : "Your availability is now active."
                );

            } else {
                showNotification(
                    "Your availability is now inactive."
                );
            }

            await loadDashboard();

        } catch (error) {
            showNotification(error.message, "error");

        } finally {
            button.disabled = false;
        }
    }

    // --------------------------------------------------
    // DEVICES PAGE
    // --------------------------------------------------

    function renderDevices() {

        const container = $("devices-container");

        if (!container) return;

        container.replaceChildren();

        const endUsers = state.dashboard?.end_users || [];

        const entries = endUsers.flatMap(user =>
            (user.devices || []).map(device => ({
                device,
                user
            }))
        );

        if (!entries.length) {
            container.appendChild(
                makeElement(
                    "p",
                    "No devices are available from your assigned End Users."
                )
            );
            return;
        }

        const shiftInactive =
            !state.dashboard?.caretaker?.shift_active;

        entries.forEach(({ device, user }) => {

            const card = makeElement(
                "article",
                "",
                "device-card"
            );

            card.append(
                makeElement(
                    "h3",
                    device.name || device.device_id
                ),

                makeElement(
                    "p",
                    `Device ID: ${device.device_id}`
                ),

                makeElement(
                    "p",
                    `End User: ${user.full_name || user.username}`
                ),

                makeElement(
                    "p",
                    `Username: ${user.username}`
                ),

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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:ALARM`);

            alarmButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.alarmOn))
            );

            alarmButton.addEventListener(
                "click",
                () => toggleCaretakerDeviceCommand(device, "ALARM")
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:TRACKING`);

            trackingButton.setAttribute(
                "aria-pressed",
                String(Boolean(device.trackingOn))
            );

            trackingButton.addEventListener(
                "click",
                () => toggleCaretakerDeviceCommand(device, "TRACKING")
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:SILENT`);

            silentButton.addEventListener(
                "click",
                () => sendCaretakerSilentCommand(device)
            );

            controls.append(
                alarmButton,
                trackingButton,
                silentButton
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
                shiftInactive ||
                state.commandBusy.has(`${device.device_id}:THRESHOLD`);
            thresholdButton.addEventListener("click", async () => {
                const value = Number(thresholdInput.value);
                if (!Number.isSafeInteger(value) || value <= 0) {
                    showNotification("Enter a positive whole number of meters.", "error");
                    return;
                }
                await requestCaretakerThresholdChange(device, value);
            });
            thresholdControls.append(thresholdLabel, thresholdInput, thresholdButton);
            card.appendChild(thresholdControls);

            card.appendChild(controls);

            if (shiftInactive) {
                card.appendChild(
                    makeElement(
                        "p",
                        "Activate your availability to control this device.",
                        "device-command-hint"
                    )
                );
            }

            container.appendChild(card);
        });
    }

    // --------------------------------------------------
    // TELEGRAM MANAGEMENT
    // --------------------------------------------------

    async function loadTelegramData() {

        $("telegram-accounts").replaceChildren(
            makeElement("p", "Loading Telegram accounts...")
        );

        $("telegram-request-history").replaceChildren(
            makeElement("p", "Loading requests...")
        );

        try {
            const result = await API.get("/telegram/");

            const accounts = result.linked_accounts || [];
            const requests = result.requests || [];

            renderTelegramAccounts(accounts);
            renderTelegramRequests(requests, accounts);

        } catch (error) {
            showNotification(error.message, "error");

            $("telegram-accounts").replaceChildren(
                makeElement("p", error.message)
            );

            $("telegram-request-history").replaceChildren(
                makeElement("p", error.message)
            );
        }
    }

    function renderTelegramAccounts(accounts) {

        const container = $("telegram-accounts");

        container.replaceChildren();

        if (!accounts.length) {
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

        accounts.forEach(account => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement(
                    "strong",
                    `Telegram account #${account.id}`
                ),

                makeElement(
                    "p",
                    `Chat ID: ${account.chat_id}`
                ),

                makeElement(
                    "p",
                    `Linked: ${formatDate(account.linked_at)}`
                )
            );

            container.appendChild(card);
        });
    }

    function renderTelegramRequests(requests, accounts) {

        const container = $("telegram-request-history");

        container.replaceChildren();

        if (!requests.length) {
            container.appendChild(
                makeElement("p", "No Telegram requests found.")
            );
            return;
        }

        requests.forEach(item => {

            const card = makeElement("div", "", "telegram-card");

            card.append(
                makeElement(
                    "strong",
                    item.action === "ADD"
                        ? "Add Telegram account"
                        : "Remove Telegram account"
                ),

                makeElement(
                    "p",
                    `Status: ${item.status}`
                ),

                makeElement(
                    "p",
                    `Requested: ${formatDate(item.created_at)}`
                )
            );

            if (item.status === "PENDING") {
                card.appendChild(
                    makeElement(
                        "p",
                        "Waiting for Main User approval."
                    )
                );

            } else if (item.status === "REJECTED") {
                card.appendChild(
                    makeElement(
                        "p",
                        "This request was rejected."
                    )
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

                if (!accounts.length) {

                    card.appendChild(
                        makeElement(
                            "p",
                            "No linked Telegram accounts remain."
                        )
                    );

                } else {

                    accounts.forEach(account => {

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
            showNotification(error.message, "error");
        }
    }

    async function createTelegramRemovalRequest() {

        if (!confirm(
            "Request approval to remove one of your linked Telegram accounts?"
        )) return;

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
            showNotification(error.message, "error");
        }
    }

    async function generateTelegramLink(requestId) {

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
        }
    }

    async function removeTelegramAccount(requestId, accountId) {

        if (!confirm(
            `Remove Telegram account #${accountId}? This uses the approved removal request.`
        )) return;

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
            showNotification(error.message, "error");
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