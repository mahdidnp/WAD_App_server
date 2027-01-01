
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

    // Page-specific controls are absent from other dashboard pages.
    function bind(id, eventName, handler) {
        const element = $(id);
        if (element) element.addEventListener(eventName, handler);
    }

    // --------------------------------------------------
    // HELPERS
    // --------------------------------------------------

    function showNotification(message, type = "success") {
        if (typeof window.showToast === "function") {
            window.showToast(message, type);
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


    function openWadModal({ title, message, inputLabel = null, placeholder = "", confirmText = "Continue", danger = false }) {
        return new Promise(resolve => {
            const overlay = document.createElement("div");
            overlay.className = "wad-modal-overlay";
            overlay.setAttribute("role", "dialog");
            overlay.setAttribute("aria-modal", "true");
            const card = document.createElement("div");
            card.className = "wad-modal-card";
            card.append(makeElement("h2", title, "wad-modal-title"), makeElement("p", message, "wad-modal-message"));
            let input = null;
            if (inputLabel) {
                const label = makeElement("label", inputLabel, "wad-modal-label");
                input = document.createElement("input");
                input.type = "text"; input.maxLength = 100; input.placeholder = placeholder; input.className = "wad-modal-input";
                label.appendChild(input); card.appendChild(label);
            }
            const actions = makeElement("div", "", "wad-modal-actions");
            const cancel = makeElement("button", "Cancel", "secondary-button"); cancel.type = "button";
            const confirm = makeElement("button", confirmText, danger ? "danger-button" : "primary-button"); confirm.type = "button";
            actions.append(cancel, confirm); card.appendChild(actions); overlay.appendChild(card); document.body.appendChild(overlay);
            const finish = value => { document.removeEventListener("keydown", onKeyDown); overlay.remove(); resolve(value); };
            const onKeyDown = event => { if (event.key === "Escape") finish(null); };
            cancel.addEventListener("click", () => finish(null));
            overlay.addEventListener("click", event => { if (event.target === overlay) finish(null); });
            confirm.addEventListener("click", () => finish(input ? input.value.trim() : true));
            document.addEventListener("keydown", onKeyDown);
            if (input) input.focus(); else confirm.focus();
        });
    }

    async function askForTelegramAccountName() {
        const value = await openWadModal({ title: "Name this Telegram account", message: "Enter a name so you can identify this linked Telegram account.", inputLabel: "Account name", placeholder: "e.g. Personal Telegram", confirmText: "Continue" });
        if (value === null) return null;
        if (!value) { showNotification("Please enter an account name.", "error"); return null; }
        return value;
    }

    function formatDate(value) {
        if (!value) return "Never";

        const date = new Date(value);

        if (Number.isNaN(date.getTime())) return "-";

        return date.toLocaleString();
    }

    // navigation handled by links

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

            const welcomeName = $("welcome-name");
            if (welcomeName) welcomeName.textContent = user.username;
            const welcomeMsg = $("welcome-message");
            if (welcomeMsg) welcomeMsg.textContent = `Welcome, ${user.username}`;

            const page = document.querySelector('.dashboard').dataset.page || "my-devices";
            if (page === "my-devices") {
                await loadDevices();
            } else if (page === "login-failures") {
                await loadLoginFailures();
            } else if (page === "recorded-voices") {
                await loadRecordedVoices();
            } else if (page === "telegram") {
                await loadTelegramData();
            }

        } catch (error) {
            console.error("Dashboard initialization failed:", error);
            showNotification(error.message, "error");
        }
    }

    bind("logout-button", "click", () => {
        API.clearToken();
        window.location.href = APP_URLS.login;
    });

    // Keep device cards synchronized with commands sent from the details popup.
    window.addEventListener("wad:device-command-state", event => {
        const { deviceId, feature, isOn } = event.detail || {};
        const device = state.devices.find(item => item.device_id === deviceId);
        if (!device || !["ALARM", "TRACKING"].includes(feature)) return;
        if (feature === "ALARM") device.alarmOn = Boolean(isOn);
        else device.trackingOn = Boolean(isOn);
        renderDevices();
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
                        if (!["SUCCEEDED", "DELIVERED"].includes(command.status)) continue;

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

    // refresh removed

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
            card.dataset.deviceId = device.device_id;
            card.classList.add("device-detail-trigger");
            card.tabIndex = 0;

            card.append(
                makeElement("h3", device.name || device.device_id),
                makeElement("p", `Distance threshold: ${device.distance_threshold ?? "—"}`),
                makeElement("p", `Last event: ${device.last_event || "—"}`)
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

            const nextState = !isOn;
            if (feature === "ALARM") device.alarmOn = nextState;
            else device.trackingOn = nextState;
            window.dispatchEvent(new CustomEvent("wad:device-command-state", {
                detail: { deviceId: device.device_id, feature, isOn: nextState }
            }));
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

    // refresh removed


    // --------------------------------------------------
    // TELEGRAM MANAGEMENT
    // --------------------------------------------------
    let approvedTelegramAddRequestId = null;

    async function loadTelegramData() {
        const accountsContainer = $("telegram-accounts");
        const requestsContainer = $("telegram-request-history");
        accountsContainer.replaceChildren(makeElement("p", "Loading Telegram accounts..."));
        requestsContainer.replaceChildren(makeElement("p", "Loading requests..."));
        try {
            const result = await API.get("/telegram/");
            const accounts = result.linked_accounts || [];
            const requests = (result.requests || []).slice(0, 3);
            renderTelegramAccounts(accounts, requests);
            renderTelegramRequests(requests);
            renderTelegramLinkControls(requests);
        } catch (error) {
            showNotification(error.message, "error");
            accountsContainer.replaceChildren(makeElement("p", error.message));
            requestsContainer.replaceChildren(makeElement("p", error.message));
        }
    }

    function renderTelegramAccounts(accounts, requests) {
        const container = $("telegram-accounts");
        container.replaceChildren();
        const approvedRemoval = requests.find(item => item.action === "REMOVE" && item.status === "APPROVED");
        const removalRequestButton = $("request-telegram-removal");
        if (removalRequestButton) {
            const removalAlreadyOpen = requests.some(item => item.action === "REMOVE" && ["PENDING", "APPROVED"].includes(item.status));
            removalRequestButton.disabled = !accounts.length || removalAlreadyOpen;
            removalRequestButton.title = !accounts.length
                ? "Link a Telegram account before requesting removal"
                : removalAlreadyOpen ? "A removal request is already awaiting use or review"
                    : "Request Main User approval to remove an account";
        }
        if (!accounts.length) {
            container.appendChild(makeElement("p", "No Telegram accounts linked yet."));
            return;
        }
        accounts.forEach(account => {
            const card = makeElement("div", "", "telegram-account-row");
            const details = makeElement("div", "", "telegram-account-details");
            details.append(
                makeElement("strong", account.display_name || `Telegram account #${account.id}`),
                makeElement("p", `Chat ID: ${account.chat_id}`),
                makeElement("p", `Linked: ${formatDate(account.linked_at)}`)
            );
            if (approvedRemoval) {
                const removeButton = makeElement("button", "Remove", "danger-button telegram-remove-button");
                removeButton.type = "button";
                removeButton.addEventListener("click", () => removeTelegramAccount(approvedRemoval.id, account.id));
                card.append(details, removeButton);
            } else {
                card.appendChild(details);
            }
            container.appendChild(card);
        });
    }

    function renderTelegramRequests(requests) {
        const container = $("telegram-request-history");
        container.replaceChildren();
        if (!requests.length) {
            container.appendChild(makeElement("p", "No Telegram requests found."));
            return;
        }
        requests.forEach(item => {
            const card = makeElement("div", "", `telegram-request-card status-${item.status.toLowerCase()}`);
            const heading = item.action === "ADD"
                ? `Add Telegram account${item.display_name ? `: ${item.display_name}` : ""}`
                : "Remove Telegram account";
            card.append(
                makeElement("strong", heading),
                makeElement("span", item.status, `telegram-status status-${item.status.toLowerCase()}`),
                makeElement("p", `Requested: ${formatDate(item.created_at)}`)
            );
            if (item.status === "PENDING") card.appendChild(makeElement("p", "Waiting for Main User approval."));
            else if (item.status === "REJECTED") card.appendChild(makeElement("p", "This request was rejected."));
            container.appendChild(card);
        });
    }

    function renderTelegramLinkControls(requests) {
        approvedTelegramAddRequestId = requests.find(item => item.action === "ADD" && item.status === "APPROVED")?.id || null;
        const linkButton = $("link-telegram");
        if (linkButton) linkButton.textContent = approvedTelegramAddRequestId ? "Generate Telegram Link" : "Link Telegram";
        const result = $("telegram-link-result");
        if (result) {
            result.replaceChildren();
            const approved = requests.find(item => item.action === "ADD" && item.status === "APPROVED" && item.link_url);
            if (approved) {
                const link = makeElement("a", "Open Telegram linking link");
                link.href = approved.link_url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                result.append(link, makeElement("p", `Link expires: ${formatDate(approved.expires_at)}`));
            }
        }
    }

    async function createTelegramLink() {
        if (approvedTelegramAddRequestId) {
            await generateTelegramLink(approvedTelegramAddRequestId);
            return;
        }
        const name = await askForTelegramAccountName();
        if (name === null) return;
        try {
            const result = await API.post("/telegram/", { action: "ADD", display_name: name });
            showNotification(result.detail || "Telegram addition request submitted.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function createTelegramRemovalRequest() {
        if (!confirm("Request Main User approval to remove one of your linked Telegram accounts?")) return;
        try {
            const result = await API.post("/telegram/", { action: "REMOVE" });
            showNotification(result.detail || "Telegram removal approval requested.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function generateTelegramLink(requestId) {
        try {
            const result = await API.post(`/telegram/requests/${requestId}/generate-link/`, {});
            showNotification(result.detail || "Telegram link generated.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function removeTelegramAccount(requestId, accountId) {
        if (!confirm(`Remove Telegram account #${accountId}? This uses the approved removal permission.`)) return;
        try {
            const result = await API.post(`/telegram/requests/${requestId}/remove/`, { telegram_account_id: accountId });
            showNotification(result.detail || "Telegram account removed.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    bind("link-telegram", "click", createTelegramLink);
    bind("request-telegram-removal", "click", createTelegramRemovalRequest);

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

    // refresh removed



    // --------------------------------------------------
    // START
    // --------------------------------------------------

    initializeDashboard();

});