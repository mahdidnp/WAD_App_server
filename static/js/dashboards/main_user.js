document.addEventListener("DOMContentLoaded", () => {

    const state = {
        user: null,
        devices: [],
        users: [],
        caretakerAssignments: [],
        telegramRequests: [],
        caretakerDeactivationRequests: [],
        thresholdRequests: [],
        recordings: [],
    };

    const $ = (id) => document.getElementById(id);

    // Dashboard pages share this script, but not every page contains every control.
    // Bind only when the element exists so one page cannot stop another page from initializing.
    function bind(id, eventName, handler) {
        const element = $(id);
        if (element) element.addEventListener(eventName, handler);
    }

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

    function makeCell(value) {
        const td = document.createElement("td");
        td.textContent = value ?? "-";
        return td;
    }

    function makeButton(text, className, callback) {
        const button = document.createElement("button");
        button.textContent = text;
        button.className = className;
        button.addEventListener("click", callback);
        return button;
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

    function setLoading(tableId, colspan) {
        const tbody = $(tableId);
        const row = document.createElement("tr");
        const cell = makeCell("Loading...");
        cell.colSpan = colspan;
        row.appendChild(cell);
        tbody.replaceChildren(row);
    }

    function setEmpty(tableId, colspan, message) {
        const tbody = $(tableId);
        const row = document.createElement("tr");
        const cell = makeCell(message);
        cell.colSpan = colspan;
        row.appendChild(cell);
        tbody.replaceChildren(row);
    }

    function showErrorInTable(tableId, colspan, message) {
        setEmpty(tableId, colspan, message);
    }

    async function initializeDashboard() {
        try {
            const user = await API.get("/auth/me/");

            const role = document.querySelector('.dashboard').dataset.role;

            if (role === "main-user" && user.role !== "MAIN_USER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }
            if (role === "caretaker" && user.role !== "CARETAKER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }
            if (role === "end-user" && user.role !== "END_USER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }

            state.user = user;

            const welcomeName = $("welcome-name");
            if (welcomeName) welcomeName.textContent = user.username;
            const welcomeMsg = $("welcome-message");
            if (welcomeMsg) welcomeMsg.textContent = `Welcome, ${user.username}`;

            loadCurrentPage();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");
        }
    }

    bind("logout-button", "click", () => {
        API.clearToken();
        window.location.href = APP_URLS.login;
    });

    function loadCurrentPage() {
        const page = document.querySelector('.dashboard').dataset.page;
        if (page === "devices") {
            loadDevices();
        } else if (page === "device-requests") {
            loadDeviceRequests();
            loadReprovisionRequests();
        } else if (page === "login-failures") {
            loadLoginFailures();
        } else if (page === "users") {
            loadUsers();
        } else if (page === "device-assignment") {
            loadDeviceAssignmentData();
        } else if (page === "caretaker-assignment") {
            loadCaretakerAssignmentData();
        } else if (page === "telegram") {
            loadMyTelegramData();
        } else if (page === "recorded-voices") {
            loadRecordedVoices();
        } else if (page === "requests-notifications") {
            loadTelegramRequests();
        }
    }

    function eventBadgeHtml(event) {
        if (!event) return "-";
        const map = {
            "MOVEMENT_DETECTED": ["Movement", "event-movement"],
            "DISTANCE_BREACHED": ["Distance breached", "event-breached"],
            "BREACH_CLEARED": ["Back to zone", "event-cleared"],
        };
        const entry = map[event];
        if (!entry) return event;
        return `<span class="event-badge ${entry[1]}">${entry[0]}</span>`;
    }

    async function loadDevices() {
        setLoading("devices-table", 3);
        try {
            const devices = await API.get("/devices/");
            state.devices = devices;
            renderDevices();
        } catch (error) {
            showErrorInTable("devices-table", 3, error.message);
            showNotification(error.message, "error");
        }
    }

    function renderDevices() {
        const tbody = $("devices-table");
        tbody.replaceChildren();
        const devices = state.devices;
        $("total-devices").textContent = devices.length;
        $("configured-devices").textContent = devices.filter(device => device.configured).length;
        $("unconfigured-devices").textContent = devices.filter(device => !device.configured).length;
        if (!devices.length) {
            setEmpty("devices-table", 3, "No devices found.");
            return;
        }
        devices.forEach(device => {
            const row = document.createElement("tr");
            row.dataset.deviceId = device.device_id;
            row.classList.add("device-detail-trigger");
            row.tabIndex = 0;
            row.appendChild(makeCell(device.name || device.device_id));
            row.appendChild(makeCell(device.distance_threshold == null ? "-" : `${device.distance_threshold} m`));
            const eventCell = document.createElement("td");
            eventCell.innerHTML = eventBadgeHtml(device.last_event);
            row.appendChild(eventCell);
            tbody.appendChild(row);
        });
    }

    let pendingApprovalDeviceId = null;

    async function loadDeviceRequests() {
        setLoading("device-requests-table", 6);
        try {
            const response = await API.get("/admin/devices/pending/");
            const devices = Array.isArray(response) ? response : response.devices || response.results || [];
            renderDeviceRequests(devices);
        } catch (error) {
            showErrorInTable("device-requests-table", 6, error.message);
            showNotification(error.message, "error");
        }
    }

    function renderDeviceRequests(devices) {
        const tbody = $("device-requests-table");
        tbody.replaceChildren();
        if (!devices.length) {
            setEmpty("device-requests-table", 6, "No device requests or devices awaiting provisioning.");
            return;
        }
        devices.forEach(device => {
            const row = document.createElement("tr");
            const deviceId = device.device_id || "";
            const configured = Boolean(device.configured);
            const registrationStatus = device.registration_status || "";
            const workflowStatus = device.workflow_status || "";
            row.appendChild(makeCell(deviceId));
            row.appendChild(makeCell(device.mac_address || "-"));
            row.appendChild(makeCell(device.name || "-"));
            row.appendChild(makeCell(device.firmware_version || "-"));
            row.appendChild(makeCell(workflowStatus || registrationStatus || "-"));
            const actionCell = document.createElement("td");
            const isNewRegistration = !configured && (registrationStatus === "PENDING" || registrationStatus === "APPROVED");
            if (isNewRegistration) {
                const identifyButton = makeButton("Identify", "secondary-button", () => identifyDevice(deviceId));
                const approveButton = makeButton("Approve", "primary-button", () => openApproveModal(deviceId));
                const rejectButton = makeButton("Reject", "danger-button", () => rejectDevice(deviceId));
                actionCell.append(identifyButton, document.createTextNode(" "), approveButton, document.createTextNode(" "), rejectButton);
            } else {
                actionCell.textContent = "No action available";
            }
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function openApproveModal(deviceId) {
        pendingApprovalDeviceId = deviceId;
        const nameInput = $("approve-name-input");
        if (nameInput) nameInput.value = "";
        const modal = $("approve-modal");
        if (modal) modal.classList.remove("hidden");
    }

    bind("approve-cancel", "click", () => {
        pendingApprovalDeviceId = null;
        $("approve-modal").classList.add("hidden");
    });

    bind("approve-confirm", "click", async () => {
        const deviceId = pendingApprovalDeviceId;
        const nameInput = $("approve-name-input");
        const name = nameInput ? nameInput.value.trim() : "";
        if (!deviceId) { $("approve-modal").classList.add("hidden"); return; }
        if (!name) { showNotification("Please enter a device name.", "error"); return; }
        try {
            const result = await API.post(`/admin/devices/${encodeURIComponent(deviceId)}/approve/`, { name });
            showNotification(result.detail || `Device ${deviceId} approved.`);
            $("approve-modal").classList.add("hidden");
            pendingApprovalDeviceId = null;
            await loadDeviceRequests();
            await loadDevices();
        } catch (error) {
            showNotification(error.message, "error");
        }
    });

    async function identifyDevice(deviceId) {
        try {
            await API.post(`/devices/${encodeURIComponent(deviceId)}/commands/`, { command: "IDENTIFY" });
            showNotification(`Identify command sent to device ${deviceId}.`);
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function rejectDevice(deviceId) {
        if (!confirm(`Reject the registration request for device ${deviceId}?`)) return;
        try {
            const result = await API.post(`/admin/devices/${encodeURIComponent(deviceId)}/reject/`, {});
            showNotification(result.detail || `Device ${deviceId} rejected.`);
            await loadDeviceRequests();
            await loadDevices();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function loadLoginFailures() {
        setLoading("login-failures-table", 6);
        try {
            const response = await API.get("/admin/devices/login-failures/");
            const failures = response.login_failures || [];
            const tbody = $("login-failures-table"); tbody.replaceChildren();
            if (!failures.length) return setEmpty("login-failures-table", 6, "No unresolved device login failures.");
            failures.forEach(item => {
                const row = document.createElement("tr");
                row.append(makeCell(`${item.device_name || item.device_id} (${item.device_id})`), makeCell(item.end_user || "Unassigned"), makeCell(item.occurrence_count), makeCell(formatDate(item.first_failed_at)), makeCell(formatDate(item.last_failed_at)), makeCell("Unresolved"));
                tbody.appendChild(row);
            });
        } catch (error) { showErrorInTable("login-failures-table", 6, error.message); }
    }

    async function loadReprovisionRequests() {
        setLoading("reprovision-requests-table", 5);
        try {
            const response = await API.get("/admin/devices/reprovision-requests/");
            const requests = response.requests || [];
            const tbody = $("reprovision-requests-table"); tbody.replaceChildren();
            if (!requests.length) return setEmpty("reprovision-requests-table", 5, "No pending re-provisioning requests.");
            requests.forEach(item => {
                const row = document.createElement("tr");
                row.append(makeCell(`${item.device_name || item.device_id} (${item.device_id})`), makeCell(item.end_user), makeCell(formatDate(item.requested_at)), makeCell(item.session_active ? "Connected" : "Disconnected"));
                const action = document.createElement("td");
                const approve = makeButton("Approve", "primary-button", () => reviewReprovisionRequest(item.id, "approve"));
                const reject = makeButton("Reject", "danger-button", () => reviewReprovisionRequest(item.id, "reject"));
                approve.disabled = !item.session_active;
                action.append(approve, document.createTextNode(" "), reject); row.appendChild(action); tbody.appendChild(row);
            });
        } catch (error) { showErrorInTable("reprovision-requests-table", 5, error.message); }
    }

    async function reviewReprovisionRequest(id, action) {
        if (!confirm(`Are you sure you want to ${action} this re-provisioning request?`)) return;
        try {
            const result = await API.post(`/admin/devices/reprovision-requests/${id}/${action}/`, {});
            showNotification(result.detail || `Request ${action}d.`);
            await Promise.all([loadReprovisionRequests(), loadLoginFailures(), loadDevices()]);
        } catch (error) { showNotification(error.message, "error"); await loadReprovisionRequests(); }
    }

    async function loadUsers() {
        setLoading("users-table", 5);
        try {
            const users = await API.get("/admin/users/");
            state.users = users;
            renderUsers();
        } catch (error) {
            showErrorInTable("users-table", 5, error.message);
            showNotification(error.message, "error");
        }
    }

    function renderUsers() {
        const tbody = $("users-table");
        tbody.replaceChildren();
        if (!state.users.length) { setEmpty("users-table", 5, "No users found."); return; }
        state.users.forEach(user => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(user.account_id));
            row.appendChild(makeCell(user.username));
            row.appendChild(makeCell(user.email));
            row.appendChild(makeCell(user.role === "END_USER" ? "End User" : "Caretaker"));
            let shiftStatus = "N/A";
            if (user.role === "CARETAKER") {
                if (user.pending_deactivation) { shiftStatus = "Deactivation Pending"; }
                else { shiftStatus = user.shift_active ? "Active" : "Inactive"; }
            }
            row.appendChild(makeCell(shiftStatus));
            tbody.appendChild(row);
        });
    }

    async function loadDeviceAssignmentData() {
        setLoading("device-assignments-table", 4);
        try {
            const [devices, users] = await Promise.all([API.get("/devices/"), API.get("/admin/users/")]);
            state.devices = devices;
            state.users = users;
            populateDeviceAssignmentSelects();
            renderDeviceAssignments();
        } catch (error) {
            showErrorInTable("device-assignments-table", 4, error.message);
            showNotification(error.message, "error");
        }
    }

    function populateDeviceAssignmentSelects() {
        const deviceSelect = $("assignment-device");
        const userSelect = $("assignment-user");
        deviceSelect.replaceChildren();
        userSelect.replaceChildren();
        deviceSelect.add(new Option("Select a configured device", ""));
        userSelect.add(new Option("Select an End User", ""));
        state.devices.filter(device => device.configured).forEach(device => {
            deviceSelect.add(new Option(`${device.name} (${device.device_id})`, device.device_id));
        });
        state.users.filter(user => user.role === "END_USER").forEach(user => {
            userSelect.add(new Option(user.username, user.account_id));
        });
    }

    function renderDeviceAssignments() {
        const tbody = $("device-assignments-table");
        tbody.replaceChildren();
        const assignedDevices = state.devices.filter(device => device.owner !== null && device.owner !== undefined);
        if (!assignedDevices.length) { setEmpty("device-assignments-table", 4, "No device assignments found."); return; }
        assignedDevices.forEach(device => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(device.device_id));
            row.appendChild(makeCell(device.name));
            row.appendChild(makeCell(device.owner_username || device.owner));
            const actionCell = document.createElement("td");
            const button = makeButton("Unassign", "danger-button", () => unassignDevice(device.device_id));
            actionCell.appendChild(button);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    bind("device-assignment-form", "submit", async event => {
        event.preventDefault();
        const deviceId = $("assignment-device").value;
        const endUserId = $("assignment-user").value;
        if (!deviceId || !endUserId) { showNotification("Select a device and an End User.", "error"); return; }
        try {
            await API.post(`/admin/devices/${encodeURIComponent(deviceId)}/assign/`, { end_user_id: Number(endUserId) });
            showNotification("Device assigned successfully.");
            event.target.reset();
            await loadDeviceAssignmentData();
        } catch (error) { showNotification(error.message, "error"); }
    });

    async function unassignDevice(deviceId) {
        if (!confirm("Are you sure you want to unassign this device?")) return;
        try {
            await API.post(`/admin/devices/${encodeURIComponent(deviceId)}/assign/`, { end_user_id: null });
            showNotification("Device unassigned successfully.");
            await loadDeviceAssignmentData();
        } catch (error) { showNotification(error.message, "error"); }
    }

    async function loadCaretakerAssignmentData() {
        setLoading("caretaker-assignments-table", 3);
        try {
            const [users, assignments] = await Promise.all([API.get("/admin/users/"), API.get("/admin/caretaker-assignments/")]);
            state.users = users;
            state.caretakerAssignments = assignments;
            populateCaretakerSelects();
            renderCaretakerAssignments();
        } catch (error) {
            showErrorInTable("caretaker-assignments-table", 3, error.message);
            showNotification(error.message, "error");
        }
    }

    function populateCaretakerSelects() {
        const caretakerSelect = $("caretaker-select");
        const endUserSelect = $("caretaker-end-user-select");
        caretakerSelect.replaceChildren();
        endUserSelect.replaceChildren();
        caretakerSelect.add(new Option("Select a Caretaker", ""));
        endUserSelect.add(new Option("Select an End User", ""));
        state.users.filter(user => user.role === "CARETAKER").forEach(user => {
            caretakerSelect.add(new Option(user.username, user.account_id));
        });
        state.users.filter(user => user.role === "END_USER").forEach(user => {
            endUserSelect.add(new Option(user.username, user.account_id));
        });
    }

    function renderCaretakerAssignments() {
        const tbody = $("caretaker-assignments-table");
        tbody.replaceChildren();
        if (!state.caretakerAssignments.length) { setEmpty("caretaker-assignments-table", 3, "No caretaker assignments found."); return; }
        state.caretakerAssignments.forEach(assignment => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(assignment.end_user_username));
            row.appendChild(makeCell(assignment.caretaker_username));
            const actionCell = document.createElement("td");
            const button = makeButton("Remove", "danger-button", () => removeCaretakerAssignment(assignment));
            actionCell.appendChild(button);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    bind("caretaker-assignment-form", "submit", async event => {
        event.preventDefault();
        const caretakerId = $("caretaker-select").value;
        const endUserId = $("caretaker-end-user-select").value;
        if (!caretakerId || !endUserId) { showNotification("Select both a Caretaker and an End User.", "error"); return; }
        try {
            await API.post("/admin/caretaker-assignments/", { caretaker_id: Number(caretakerId), end_user_id: Number(endUserId) });
            showNotification("Caretaker assigned successfully.");
            event.target.reset();
            await loadCaretakerAssignmentData();
        } catch (error) { showNotification(error.message, "error"); }
    });

    async function removeCaretakerAssignment(assignment) {
        if (!confirm("Remove this caretaker assignment?")) return;
        try {
            await API.delete("/admin/caretaker-assignments/", { caretaker_id: assignment.caretaker_id, end_user_id: assignment.end_user_id });
            showNotification("Caretaker assignment removed successfully.");
            await loadCaretakerAssignmentData();
        } catch (error) { showNotification(error.message, "error"); }
    }

    async function loadTelegramRequests() {
        setLoading("telegram-requests-table", 5);
        setLoading("caretaker-deactivation-requests-table", 4);
        setLoading("threshold-requests-table", 5);
        try {
            const [telegramResult, deactivationResult, thresholdResult] = await Promise.all([
                API.get("/admin/telegram-requests/"),
                API.get("/admin/caretaker-deactivations/"),
                API.get("/admin/threshold-requests/")
            ]);
            state.telegramRequests = telegramResult.requests || [];
            state.caretakerDeactivationRequests = deactivationResult || [];
            state.thresholdRequests = thresholdResult || [];
            renderTelegramRequests();
            renderCaretakerDeactivationRequests();
            renderThresholdRequests();
        } catch (error) { showNotification(error.message, "error"); }
    }

    function renderTelegramRequests() {
        const tbody = $("telegram-requests-table");
        tbody.replaceChildren();
        const requests = state.telegramRequests;
        if (!requests.length) { setEmpty("telegram-requests-table", 6, "There are no pending Telegram requests."); return; }
        requests.forEach(item => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(item.username));
            row.appendChild(makeCell(item.account_id));
            row.appendChild(makeCell(item.action === "ADD" ? "Add Telegram account" : "Remove Telegram account"));
            row.appendChild(makeCell(item.display_name || "—"));
            row.appendChild(makeCell(formatDate(item.created_at)));
            const actionCell = document.createElement("td");
            const approveButton = makeButton("Approve", "primary-button", () => reviewTelegramRequest(item.id, "APPROVE"));
            const rejectButton = makeButton("Reject", "danger-button", () => reviewTelegramRequest(item.id, "REJECT"));
            actionCell.append(approveButton, document.createTextNode(" "), rejectButton);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    function renderCaretakerDeactivationRequests() {
        const tbody = $("caretaker-deactivation-requests-table");
        tbody.replaceChildren();
        const requests = state.caretakerDeactivationRequests;
        if (!requests.length) { setEmpty("caretaker-deactivation-requests-table", 4, "No pending caretaker deactivation requests."); return; }
        requests.forEach(item => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(item.username));
            row.appendChild(makeCell(item.assigned_end_users?.join(", ") || "-"));
            row.appendChild(makeCell("Waiting for Main User approval"));
            const actionCell = document.createElement("td");
            const approveButton = makeButton("Approve", "primary-button", () => reviewCaretakerDeactivation(item.account_id, true));
            const rejectButton = makeButton("Reject", "danger-button", () => reviewCaretakerDeactivation(item.account_id, false));
            actionCell.append(approveButton, document.createTextNode(" "), rejectButton);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function reviewCaretakerDeactivation(caretakerId, approve) {
        const action = approve ? "approve" : "reject";
        const confirmation = approve ? "Approve this caretaker's deactivation? Their shift will become inactive." : "Reject this caretaker's deactivation request? Their shift will remain active.";
        const confirmed = await openWadModal({ title: approve ? "Approve deactivation" : "Reject deactivation", message: confirmation, confirmText: approve ? "Approve" : "Reject", danger: !approve });
        if (!confirmed) return;
        try {
            await API.post(`/admin/caretaker-deactivations/${caretakerId}/review/`, { approve });
            showNotification(approve ? "Caretaker deactivation approved." : "Caretaker deactivation rejected.");
            await Promise.all([loadTelegramRequests(), loadUsers()]);
        } catch (error) { showNotification(error.message, "error"); }
    }

    function renderThresholdRequests() {
        const tbody = $("threshold-requests-table");
        tbody.replaceChildren();
        if (!state.thresholdRequests.length) { setEmpty("threshold-requests-table", 6, "There are no pending threshold change requests."); return; }
        state.thresholdRequests.forEach(item => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(item.requested_by));
            row.appendChild(makeCell(item.requester_role));
            row.appendChild(makeCell(item.device_name ? `${item.device_name} (${item.device_id})` : item.device_id));
            row.appendChild(makeCell(`${item.requested_value} m`));
            row.appendChild(makeCell(formatDate(item.created_at)));
            const actionCell = document.createElement("td");
            const approveButton = makeButton("Approve", "primary-button", () => reviewThresholdRequest(item.id, true));
            const rejectButton = makeButton("Reject", "danger-button", () => reviewThresholdRequest(item.id, false));
            actionCell.append(approveButton, document.createTextNode(" "), rejectButton);
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function reviewThresholdRequest(requestId, approve) {
        const confirmation = approve ? "Approve this threshold change? The server will send the new value to the device." : "Reject this threshold change?";
        const confirmed = await openWadModal({ title: approve ? "Approve threshold change" : "Reject threshold change", message: confirmation, confirmText: approve ? "Approve" : "Reject", danger: !approve });
        if (!confirmed) return;
        try {
            const result = await API.post(`/admin/threshold-requests/${requestId}/review/`, { approve });
            showNotification(result.detail || result.status);
            await loadTelegramRequests();
        } catch (error) { showNotification(error.message, "error"); }
    }

    async function reviewTelegramRequest(requestId, decision) {
        const approving = decision === "APPROVE";
        const confirmation = approving ? "Approve this Telegram request?" : "Reject this Telegram request?";
        const confirmed = await openWadModal({ title: approving ? "Approve Telegram request" : "Reject Telegram request", message: confirmation, confirmText: approving ? "Approve" : "Reject", danger: !approving });
        if (!confirmed) return;
        try {
            const result = await API.post(`/admin/telegram-requests/${requestId}/review/`, { decision });
            showNotification(result.detail);
            await loadTelegramRequests();
        } catch (error) { showNotification(error.message, "error"); }
    }

    async function loadMyTelegramData() {
        const accountsContainer = $("telegram-accounts");
        const requestsContainer = $("telegram-request-history");
        if (!accountsContainer) return;
        accountsContainer.replaceChildren(makeElement("p", "Loading Telegram accounts..."));
        if (requestsContainer) requestsContainer.replaceChildren(makeElement("p", "Loading requests..."));
        try {
            const result = await API.get("/telegram/");
            renderMyTelegramAccounts(result.linked_accounts || []);
        } catch (error) {
            accountsContainer.replaceChildren(makeElement("p", error.message));
            if (requestsContainer) requestsContainer.replaceChildren(makeElement("p", error.message));
            showNotification(error.message, "error");
        }
    }

    function renderMyTelegramAccounts(accounts) {
        const container = $("telegram-accounts");
        container.replaceChildren();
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
            const removeButton = makeButton("Remove", "danger-button telegram-remove-button", () => removeMyTelegramAccount(account.id));
            card.append(details, removeButton);
            container.appendChild(card);
        });
    }

    async function createMyTelegramLink() {
        const displayName = await askForTelegramAccountName();
        if (displayName === null) return;
        const resultContainer = $("telegram-link-result");
        resultContainer.replaceChildren();
        try {
            const result = await API.post("/telegram/", { action: "ADD", display_name: displayName });
            showNotification(result.detail || "Telegram link generated.");
            if (result.link_url) {
                const link = makeElement("a", "Open Telegram linking link");
                link.href = result.link_url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                resultContainer.appendChild(link);
                resultContainer.appendChild(makeElement("p", `Link expires: ${formatDate(result.expires_at)}`));
            }
            await loadMyTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function removeMyTelegramAccount(accountId) {
        const account = await API.get("/telegram/");
        const selected = (account.linked_accounts || []).find(item => item.id === accountId);
        if (!confirm(`Remove ${selected?.display_name || `Telegram account #${accountId}`}?`)) return;
        try {
            const result = await API.post("/telegram/", { action: "REMOVE", telegram_account_id: accountId });
            showNotification(result.detail || "Telegram account removed.");
            await loadMyTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function loadRecordedVoices() {
        const container = $("recorded-voices-list");
        container.replaceChildren(makeElement("p", "Loading recordings..."));
        try {
            const recordings = await API.get("/recorded-voices/");
            state.recordings = recordings;
            renderRecordedVoices();
        } catch (error) {
            container.replaceChildren(makeElement("p", error.message));
            showNotification(error.message, "error");
        }
    }

    function formatFileSize(bytes) {
        if (!bytes) return "0 KB";
        if (bytes < 1024 * 1024) { return `${(bytes / 1024).toFixed(1)} KB`; }
        return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    }

    function renderRecordedVoices() {
        const container = $("recorded-voices-list");
        container.replaceChildren();
        if (!state.recordings.length) { container.appendChild(makeElement("p", "No voice recordings received yet.")); return; }
        const recordingsByDevice = new Map();
        state.recordings.forEach(recording => {
            const key = recording.device_id || recording.device_name || "unknown";
            if (!recordingsByDevice.has(key)) recordingsByDevice.set(key, []);
            recordingsByDevice.get(key).push(recording);
        });
        recordingsByDevice.forEach(deviceRecordings => {
            const deviceHeading = makeElement("h3", deviceRecordings[0].device_name || deviceRecordings[0].device_id || "Device", "recorded-voice-device-heading");
            const deviceGroup = makeElement("div", "", "recorded-voice-device-group");
            deviceGroup.appendChild(deviceHeading);
            const cards = makeElement("div", "", "recorded-voices-list");
            deviceRecordings.forEach(recording => {
                const card = makeElement("div", "", "recorded-voice-card");
                const title = makeElement("h3", recording.original_filename || "Voice recording");
                const sender = makeElement("p", `Device: ${recording.device_name || recording.device_id}`);
                const date = makeElement("p", `Received: ${formatDate(recording.received_at)}`);
                const size = makeElement("p", `Size: ${formatFileSize(recording.file_size)}`);
                const audio = document.createElement("audio");
                audio.controls = true;
                audio.hidden = true;
                let audioBlob = null;
                let loadingPromise = null;
                async function getAudioBlob() {
                    if (audioBlob) return audioBlob;
                    if (loadingPromise) return loadingPromise;
                    loadingPromise = (async () => {
                        const token = API.getToken();
                        const response = await fetch(`${API_BASE_URL}${recording.play_url}`, { headers: { "Authorization": `Token ${token}` } });
                        if (response.status === 401) { API.clearToken(); window.location.href = APP_URLS.login; throw new Error("Your session has expired."); }
                        if (!response.ok) { throw new Error("Unable to load recording."); }
                        audioBlob = await response.blob();
                        return audioBlob;
                    })();
                    try { return await loadingPromise; } finally { loadingPromise = null; }
                }
                const playButton = makeButton("Load and Play", "primary-button", async () => {
                    try {
                        if (!audio.src) { const blob = await getAudioBlob(); audio.src = URL.createObjectURL(blob); audio.hidden = false; }
                        await audio.play();
                    } catch (error) { showNotification(error.message, "error"); }
                });
                const downloadButton = makeButton("Download", "secondary-button", async () => {
                    try {
                        const blob = await getAudioBlob();
                        const url = URL.createObjectURL(blob);
                        const link = document.createElement("a");
                        link.href = url;
                        link.download = recording.original_filename || "recording";
                        document.body.appendChild(link);
                        link.click();
                        link.remove();
                        setTimeout(() => { URL.revokeObjectURL(url); }, 30000);
                    } catch (error) { showNotification(error.message, "error"); }
                });
                card.append(title, sender, date, size, playButton, downloadButton, audio);
                cards.appendChild(card);
            });
            deviceGroup.appendChild(cards);
            container.appendChild(deviceGroup);
        });
    }

    bind("link-telegram", "click", createMyTelegramLink);

    initializeDashboard();

});
