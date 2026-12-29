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

    const titles = {
        devices: "Devices",
        users: "Users",
        telegram: "Telegram Management",
        "device-requests": "Device Requests",
        "login-failures": "Device Login Failures",
        "device-assignment": "Device Assignment",
        "caretaker-assignment": "Caretaker Assignment",
        "recorded-voices": "Recorded Voices",
        "requests-notifications": "Requests and Notifications",
    };


    // --------------------------------------------------
    // GENERAL HELPERS
    // --------------------------------------------------

    const $ = (id) => document.getElementById(id);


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


    // --------------------------------------------------
    // AUTHENTICATION
    // --------------------------------------------------

    async function initializeDashboard() {

        try {
            const user = await API.get("/auth/me/");

            if (user.role !== "MAIN_USER") {
                API.clearToken();
                window.location.href = APP_URLS.login;
                return;
            }

            state.user = user;

            $("welcome-message").textContent =
                `Welcome, ${user.username}`;

            showSection("devices");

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

    function showSection(sectionName) {

        document.querySelectorAll(".content-section")
            .forEach(section => {
                section.classList.remove("active");
            });

        document.querySelectorAll(".menu-item")
            .forEach(button => {
                button.classList.remove("active");
            });

        const section = $(`${sectionName}-section`);

        if (!section) return;

        section.classList.add("active");

        const menuButton = document.querySelector(
            `.menu-item[data-section="${sectionName}"]`
        );

        if (menuButton) {
            menuButton.classList.add("active");
        }

        $("page-title").textContent = titles[sectionName];

        // Load data when entering a section.

        if (sectionName === "devices") {
            loadDevices();
        }

        if (sectionName === "device-requests") {
            loadDeviceRequests();
            loadReprovisionRequests();
        }
        if (sectionName === "login-failures") loadLoginFailures();

        if (sectionName === "users") {
            loadUsers();
        }

        if (sectionName === "device-assignment") {
            loadDeviceAssignmentData();
        }

        if (sectionName === "caretaker-assignment") {
            loadCaretakerAssignmentData();
        }

        if (sectionName === "telegram") {
            loadMyTelegramData();
        }

        if (sectionName === "recorded-voices") {
            loadRecordedVoices();
        }

        if (sectionName === "requests-notifications") {
            loadTelegramRequests();
        }
    }


    document.querySelectorAll(".menu-item")
        .forEach(button => {

            button.addEventListener("click", () => {
                showSection(button.dataset.section);
            });

        });


    // --------------------------------------------------
    // DEVICES
    // --------------------------------------------------

    async function loadDevices() {

        setLoading("devices-table", 6);

        try {

            const devices = await API.get("/devices/");

            state.devices = devices;

            renderDevices();

        } catch (error) {

            showErrorInTable(
                "devices-table",
                6,
                error.message
            );

            showNotification(error.message, "error");
        }
    }


    function renderDevices() {

        const tbody = $("devices-table");

        tbody.replaceChildren();

        const devices = state.devices;

        $("total-devices").textContent = devices.length;

        $("configured-devices").textContent =
            devices.filter(device => device.configured).length;

        $("unconfigured-devices").textContent =
            devices.filter(device => !device.configured).length;


        if (!devices.length) {
            setEmpty("devices-table", 6, "No devices found.");
            return;
        }


        devices.forEach(device => {

            const row = document.createElement("tr");

            row.appendChild(makeCell(device.device_id));
            row.appendChild(makeCell(device.name));

            const statusCell = document.createElement("td");

            statusCell.textContent = device.configured
                ? "Configured"
                : "Unconfigured";

            statusCell.className = device.configured
                ? "status-configured"
                : "status-unconfigured";

            row.appendChild(statusCell);

            row.appendChild(makeCell(
                device.owner_username || "Not assigned"
            ));

            row.appendChild(makeCell(
                formatDate(device.last_seen_at)
            ));

            row.appendChild(makeCell(
                device.distance_threshold ?? "-"
            ));

            tbody.appendChild(row);

        });
    }


    $("refresh-devices").addEventListener(
        "click",
        loadDevices
    );

    // --------------------------------------------------
    // INITIAL DEVICE REGISTRATION
    // --------------------------------------------------

    let pendingApprovalDeviceId = null;

    async function loadDeviceRequests() {
        setLoading("device-requests-table", 6);

        try {
            const response = await API.get("/admin/devices/pending/");

            const devices = Array.isArray(response)
                ? response
                : response.devices || response.results || [];

            renderDeviceRequests(devices);

        } catch (error) {
            showErrorInTable(
                "device-requests-table",
                6,
                error.message
            );

            showNotification(error.message, "error");
        }
    }


    function renderDeviceRequests(devices) {
        const tbody = $("device-requests-table");
        tbody.replaceChildren();

        if (!devices.length) {
            setEmpty(
                "device-requests-table",
                6,
                "No device requests or devices awaiting provisioning."
            );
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

            row.appendChild(makeCell(
                workflowStatus || registrationStatus || "-"
            ));

            const actionCell = document.createElement("td");

            const isNewRegistration =
                !configured &&
                (
                    registrationStatus === "PENDING" ||
                    registrationStatus === "APPROVED"
                );

            if (isNewRegistration) {

                const identifyButton = makeButton(
                    "Identify",
                    "secondary-button",
                    () => identifyDevice(deviceId)
                );

                const approveButton = makeButton(
                    "Approve",
                    "primary-button",
                    () => openApproveModal(deviceId)
                );

                const rejectButton = makeButton(
                    "Reject",
                    "danger-button",
                    () => rejectDevice(deviceId)
                );

                actionCell.append(
                    identifyButton,
                    document.createTextNode(" "),
                    approveButton,
                    document.createTextNode(" "),
                    rejectButton
                );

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

        if (nameInput) {
            nameInput.value = "";
        }

        const modal = $("approve-modal");

        if (modal) {
            modal.classList.remove("hidden");
        }
    }


    $("approve-cancel").addEventListener("click", () => {
        pendingApprovalDeviceId = null;
        $("approve-modal").classList.add("hidden");
    });


    $("approve-confirm").addEventListener("click", async () => {

        const deviceId = pendingApprovalDeviceId;
        const nameInput = $("approve-name-input");

        const name = nameInput
            ? nameInput.value.trim()
            : "";

        if (!deviceId) {
            $("approve-modal").classList.add("hidden");
            return;
        }

        if (!name) {
            showNotification(
                "Please enter a device name.",
                "error"
            );
            return;
        }

        try {
            const result = await API.post(
                `/admin/devices/${encodeURIComponent(deviceId)}/approve/`,
                { name }
            );

            showNotification(
                result.detail ||
                `Device ${deviceId} approved. Credentials will be retrieved by the device.`
            );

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
            await API.post(
                `/devices/${encodeURIComponent(deviceId)}/commands/`,
                { command: "IDENTIFY" }
            );

            showNotification(
                `Identify command sent to device ${deviceId}.`
            );

        } catch (error) {
            showNotification(error.message, "error");
        }
    }


    async function rejectDevice(deviceId) {

        if (!confirm(
            `Reject the registration request for device ${deviceId}?`
        )) {
            return;
        }

        try {
            const result = await API.post(
                `/admin/devices/${encodeURIComponent(deviceId)}/reject/`,
                {}
            );

            showNotification(
                result.detail || `Device ${deviceId} rejected.`
            );

            await loadDeviceRequests();
            await loadDevices();

        } catch (error) {
            showNotification(error.message, "error");
        }
    }


    $("refresh-device-requests").addEventListener("click", () => {
        loadDeviceRequests();
        loadReprovisionRequests();
    });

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

    $("refresh-login-failures").addEventListener("click", loadLoginFailures);

    // --------------------------------------------------
    // USERS
    // --------------------------------------------------

    async function loadUsers() {

        setLoading("users-table", 5);

        try {

            const users = await API.get("/admin/users/");

            state.users = users;

            renderUsers();

        } catch (error) {

            showErrorInTable(
                "users-table",
                5,
                error.message
            );

            showNotification(error.message, "error");
        }
    }


    function renderUsers() {

        const tbody = $("users-table");

        tbody.replaceChildren();

        if (!state.users.length) {
            setEmpty("users-table", 5, "No users found.");
            return;
        }

        state.users.forEach(user => {

            const row = document.createElement("tr");

            row.appendChild(makeCell(user.account_id));
            row.appendChild(makeCell(user.username));
            row.appendChild(makeCell(user.email));

            row.appendChild(makeCell(
                user.role === "END_USER"
                    ? "End User"
                    : "Caretaker"
            ));

            let shiftStatus = "N/A";

            if (user.role === "CARETAKER") {
                if (user.pending_deactivation) {
                    shiftStatus = "Deactivation Pending";
                } else {
                    shiftStatus = user.shift_active ? "Active" : "Inactive";
                }
            }

            row.appendChild(makeCell(shiftStatus));

            tbody.appendChild(row);

        });
    }


    $("refresh-users").addEventListener(
        "click",
        loadUsers
    );


    // --------------------------------------------------
    // DEVICE ASSIGNMENT
    // --------------------------------------------------

    async function loadDeviceAssignmentData() {

        setLoading("device-assignments-table", 4);

        try {

            const [devices, users] = await Promise.all([
                API.get("/devices/"),
                API.get("/admin/users/"),
            ]);

            state.devices = devices;
            state.users = users;

            populateDeviceAssignmentSelects();

            renderDeviceAssignments();

        } catch (error) {

            showErrorInTable(
                "device-assignments-table",
                4,
                error.message
            );

            showNotification(error.message, "error");
        }
    }


    function populateDeviceAssignmentSelects() {

        const deviceSelect = $("assignment-device");
        const userSelect = $("assignment-user");

        deviceSelect.replaceChildren();
        userSelect.replaceChildren();

        deviceSelect.add(new Option(
            "Select a configured device",
            ""
        ));

        userSelect.add(new Option(
            "Select an End User",
            ""
        ));

        state.devices
            .filter(device => device.configured)
            .forEach(device => {

                const option = new Option(
                    `${device.name} (${device.device_id})`,
                    device.device_id
                );

                deviceSelect.add(option);
            });


        state.users
            .filter(user => user.role === "END_USER")
            .forEach(user => {

                userSelect.add(new Option(
                    user.username,
                    user.account_id
                ));

            });
    }


    function renderDeviceAssignments() {

        const tbody = $("device-assignments-table");

        tbody.replaceChildren();

        const assignedDevices = state.devices.filter(
            device => device.owner !== null && device.owner !== undefined
        );

        if (!assignedDevices.length) {
            setEmpty(
                "device-assignments-table",
                4,
                "No device assignments found."
            );
            return;
        }


        assignedDevices.forEach(device => {

            const row = document.createElement("tr");

            row.appendChild(makeCell(device.device_id));
            row.appendChild(makeCell(device.name));

            row.appendChild(makeCell(
                device.owner_username || device.owner
            ));

            const actionCell = document.createElement("td");

            const button = makeButton(
                "Unassign",
                "danger-button",
                () => unassignDevice(device.device_id)
            );

            actionCell.appendChild(button);

            row.appendChild(actionCell);

            tbody.appendChild(row);

        });
    }


    $("device-assignment-form").addEventListener(
        "submit",
        async event => {

            event.preventDefault();

            const deviceId = $("assignment-device").value;
            const endUserId = $("assignment-user").value;

            if (!deviceId || !endUserId) {
                showNotification(
                    "Select a device and an End User.",
                    "error"
                );
                return;
            }

            try {

                await API.post(
                    `/admin/devices/${encodeURIComponent(deviceId)}/assign/`,
                    {
                        end_user_id: Number(endUserId),
                    }
                );

                showNotification("Device assigned successfully.");

                event.target.reset();

                await loadDeviceAssignmentData();

            } catch (error) {

                showNotification(error.message, "error");
            }
        }
    );


    async function unassignDevice(deviceId) {

        if (!confirm("Are you sure you want to unassign this device?")) {
            return;
        }

        try {

            await API.post(
                `/admin/devices/${encodeURIComponent(deviceId)}/assign/`,
                {
                    end_user_id: null,
                }
            );

            showNotification("Device unassigned successfully.");

            await loadDeviceAssignmentData();

        } catch (error) {

            showNotification(error.message, "error");
        }
    }


    // --------------------------------------------------
    // CARETAKER ASSIGNMENT
    // --------------------------------------------------

    async function loadCaretakerAssignmentData() {

        setLoading("caretaker-assignments-table", 3);

        try {

            const [users, assignments] = await Promise.all([
                API.get("/admin/users/"),
                API.get("/admin/caretaker-assignments/"),
            ]);

            state.users = users;
            state.caretakerAssignments = assignments;

            populateCaretakerSelects();

            renderCaretakerAssignments();

        } catch (error) {

            showErrorInTable(
                "caretaker-assignments-table",
                3,
                error.message
            );

            showNotification(error.message, "error");
        }
    }


    function populateCaretakerSelects() {

        const caretakerSelect = $("caretaker-select");
        const endUserSelect = $("caretaker-end-user-select");

        caretakerSelect.replaceChildren();
        endUserSelect.replaceChildren();

        caretakerSelect.add(new Option(
            "Select a Caretaker",
            ""
        ));

        endUserSelect.add(new Option(
            "Select an End User",
            ""
        ));


        state.users
            .filter(user => user.role === "CARETAKER")
            .forEach(user => {

                caretakerSelect.add(new Option(
                    user.username,
                    user.account_id
                ));

            });


        state.users
            .filter(user => user.role === "END_USER")
            .forEach(user => {

                endUserSelect.add(new Option(
                    user.username,
                    user.account_id
                ));

            });
    }


    function renderCaretakerAssignments() {

        const tbody = $("caretaker-assignments-table");

        tbody.replaceChildren();

        if (!state.caretakerAssignments.length) {

            setEmpty(
                "caretaker-assignments-table",
                3,
                "No caretaker assignments found."
            );

            return;
        }


        state.caretakerAssignments.forEach(assignment => {

            const row = document.createElement("tr");

            row.appendChild(
                makeCell(assignment.end_user_username)
            );

            row.appendChild(
                makeCell(assignment.caretaker_username)
            );

            const actionCell = document.createElement("td");

            const button = makeButton(
                "Remove",
                "danger-button",
                () => removeCaretakerAssignment(assignment)
            );

            actionCell.appendChild(button);

            row.appendChild(actionCell);

            tbody.appendChild(row);

        });
    }


    $("caretaker-assignment-form").addEventListener(
        "submit",
        async event => {

            event.preventDefault();

            const caretakerId = $("caretaker-select").value;
            const endUserId = $("caretaker-end-user-select").value;

            if (!caretakerId || !endUserId) {
                showNotification(
                    "Select both a Caretaker and an End User.",
                    "error"
                );
                return;
            }

            try {

                await API.post(
                    "/admin/caretaker-assignments/",
                    {
                        caretaker_id: Number(caretakerId),
                        end_user_id: Number(endUserId),
                    }
                );

                showNotification(
                    "Caretaker assigned successfully."
                );

                event.target.reset();

                await loadCaretakerAssignmentData();

            } catch (error) {

                showNotification(error.message, "error");
            }
        }
    );


    async function removeCaretakerAssignment(assignment) {

        if (!confirm("Remove this caretaker assignment?")) {
            return;
        }

        try {

            await API.delete(
                "/admin/caretaker-assignments/",
                {
                    caretaker_id: assignment.caretaker_id,
                    end_user_id: assignment.end_user_id,
                }
            );

            showNotification(
                "Caretaker assignment removed successfully."
            );

            await loadCaretakerAssignmentData();

        } catch (error) {

            showNotification(error.message, "error");
        }
    }


    // --------------------------------------------------
    // TELEGRAM REQUESTS AND NOTIFICATIONS
    // --------------------------------------------------

    async function loadTelegramRequests() {
        setLoading("telegram-requests-table", 5);
        setLoading("caretaker-deactivation-requests-table", 4);
        setLoading("threshold-requests-table", 5);

        try {
            const [telegramResult, deactivationResult, thresholdResult] =
                await Promise.all([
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

        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    function renderTelegramRequests() {
        const tbody = $("telegram-requests-table");

        tbody.replaceChildren();

        const requests = state.telegramRequests;

        if (!requests.length) {
            setEmpty(
                "telegram-requests-table",
                5,
                "There are no pending Telegram requests."
            );
            return;
        }

        requests.forEach(item => {
            const row = document.createElement("tr");

            row.appendChild(makeCell(item.username));
            row.appendChild(makeCell(item.account_id));

            row.appendChild(makeCell(
                item.action === "ADD"
                    ? "Add Telegram account"
                    : "Remove Telegram account"
            ));

            row.appendChild(makeCell(
                formatDate(item.created_at)
            ));

            const actionCell = document.createElement("td");

            const approveButton = makeButton(
                "Approve",
                "primary-button",
                () => reviewTelegramRequest(item.id, "APPROVE")
            );

            const rejectButton = makeButton(
                "Reject",
                "danger-button",
                () => reviewTelegramRequest(item.id, "REJECT")
            );

            actionCell.append(
                approveButton,
                document.createTextNode(" "),
                rejectButton
            );

            row.appendChild(actionCell);

            tbody.appendChild(row);
        });
    }


    function renderCaretakerDeactivationRequests() {
        const tbody = $("caretaker-deactivation-requests-table");
        tbody.replaceChildren();

        const requests = state.caretakerDeactivationRequests;

        if (!requests.length) {
            setEmpty(
                "caretaker-deactivation-requests-table",
                4,
                "No pending caretaker deactivation requests."
            );
            return;
        }

        requests.forEach(item => {
            const row = document.createElement("tr");

            // Caretaker
            row.appendChild(makeCell(item.username));

            // Assigned End Users
            row.appendChild(makeCell(
                item.assigned_end_users?.join(", ") || "-"
            ));

            // Status
            row.appendChild(makeCell(
                "Waiting for Main User approval"
            ));

            // Decision buttons
            const actionCell = document.createElement("td");

            const approveButton = makeButton(
                "Approve",
                "primary-button",
                () => reviewCaretakerDeactivation(item.account_id, true)
            );

            const rejectButton = makeButton(
                "Reject",
                "danger-button",
                () => reviewCaretakerDeactivation(item.account_id, false)
            );

            actionCell.append(
                approveButton,
                document.createTextNode(" "),
                rejectButton
            );

            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function reviewCaretakerDeactivation(caretakerId, approve) {

        const action = approve ? "approve" : "reject";

        const confirmation = approve
            ? "Approve this caretaker's deactivation? Their shift will become inactive."
            : "Reject this caretaker's deactivation request? Their shift will remain active.";

        if (!confirm(confirmation)) {
            return;
        }

        try {
            const result = await API.post(
                `/admin/caretaker-deactivations/${caretakerId}/review/`,
                {
                    approve: approve
                }
            );

            showNotification(
                approve
                    ? "Caretaker deactivation approved."
                    : "Caretaker deactivation rejected."
            );

            await Promise.all([
                loadTelegramRequests(),
                loadUsers()
            ]);

        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    function renderThresholdRequests() {
        const tbody = $("threshold-requests-table");
        tbody.replaceChildren();

        if (!state.thresholdRequests.length) {
            setEmpty(
                "threshold-requests-table",
                6,
                "There are no pending threshold change requests."
            );
            return;
        }

        state.thresholdRequests.forEach(item => {
            const row = document.createElement("tr");
            row.appendChild(makeCell(item.requested_by));
            row.appendChild(makeCell(item.requester_role));
            row.appendChild(makeCell(
                item.device_name
                    ? `${item.device_name} (${item.device_id})`
                    : item.device_id
            ));
            row.appendChild(makeCell(`${item.requested_value} m`));
            row.appendChild(makeCell(formatDate(item.created_at)));

            const actionCell = document.createElement("td");
            const approveButton = makeButton(
                "Approve",
                "primary-button",
                () => reviewThresholdRequest(item.id, true)
            );
            const rejectButton = makeButton(
                "Reject",
                "danger-button",
                () => reviewThresholdRequest(item.id, false)
            );
            actionCell.append(
                approveButton,
                document.createTextNode(" "),
                rejectButton
            );
            row.appendChild(actionCell);
            tbody.appendChild(row);
        });
    }

    async function reviewThresholdRequest(requestId, approve) {
        const prompt = approve
            ? "Approve this threshold change? The server will send the new value to the device."
            : "Reject this threshold change?";
        if (!confirm(prompt)) return;

        try {
            const result = await API.post(
                `/admin/threshold-requests/${requestId}/review/`,
                { approve }
            );
            showNotification(result.detail || result.status);
            await loadTelegramRequests();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function reviewTelegramRequest(requestId, decision) {
        const confirmation = decision === "APPROVE"
            ? "Approve this Telegram request?"
            : "Reject this Telegram request?";

        if (!confirm(confirmation)) {
            return;
        }

        try {
            const result = await API.post(
                `/admin/telegram-requests/${requestId}/review/`,
                { decision }
            );

            showNotification(result.detail);

            await loadTelegramRequests();

        } catch (error) {
            showNotification(error.message, "error");
        }
    }


    $("refresh-telegram-requests").addEventListener(
        "click",
        loadTelegramRequests
    );


    // --------------------------------------------------
    // MAIN USER TELEGRAM MANAGEMENT
    // --------------------------------------------------

    async function loadMyTelegramData() {
        const container = $("telegram-accounts");

        container.replaceChildren(
            document.createElement("p")
        );

        try {
            const result = await API.get("/telegram/");

            renderMyTelegramAccounts(
                result.linked_accounts || []
            );

        } catch (error) {
            container.replaceChildren(
                makeElement("p", error.message)
            );

            showNotification(error.message, "error");
        }
    }


    function renderMyTelegramAccounts(accounts) {
        const container = $("telegram-accounts");
        container.replaceChildren();

        if (!accounts.length) {
            container.appendChild(
                makeElement("p", "No Telegram accounts linked.")
            );
            return;
        }

        accounts.forEach(account => {
            const card = document.createElement("div");
            card.className = "telegram-card";

            card.appendChild(
                makeElement("strong", `Telegram account #${account.id}`)
            );

            card.appendChild(
                makeElement("p", `Chat ID: ${account.chat_id}`)
            );

            card.appendChild(
                makeElement(
                    "p",
                    `Linked: ${formatDate(account.linked_at)}`
                )
            );

            card.appendChild(
                makeButton(
                    "Remove Telegram",
                    "danger-button",
                    () => removeMyTelegramAccount(account.id)
                )
            );

            container.appendChild(card);
        });
    }


    async function createMyTelegramLink() {
        const resultContainer = $("telegram-link-result");
        resultContainer.replaceChildren();

        try {
            const result = await API.post("/telegram/", {
                action: "ADD",
            });

            showNotification(result.detail);

            if (result.link_url) {
                const link = document.createElement("a");

                link.href = result.link_url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.textContent = "Open Telegram linking link";

                resultContainer.appendChild(link);

                resultContainer.appendChild(
                    makeElement(
                        "p",
                        `Link expires: ${formatDate(result.expires_at)}`
                    )
                );
            }

            await loadMyTelegramData();

        } catch (error) {
            showNotification(error.message, "error");
        }
    }


    async function removeMyTelegramAccount(accountId) {
        if (!confirm("Remove this Telegram account immediately?")) {
            return;
        }

        try {
            const result = await API.post("/telegram/", {
                action: "REMOVE",
                telegram_account_id: accountId,
            });

            showNotification(result.detail);

            await loadMyTelegramData();

        } catch (error) {
            showNotification(error.message, "error");
        }
    }


    async function loadRecordedVoices() {
        const container = $("recorded-voices-list");
    
        container.replaceChildren(
            makeElement("p", "Loading recordings...")
        );
    
        try {
            const recordings = await API.get("/recorded-voices/");
        
            state.recordings = recordings;
        
            renderRecordedVoices();
        
        } catch (error) {
            container.replaceChildren(
                makeElement("p", error.message)
            );
        
            showNotification(error.message, "error");
        }
    }
    
    
    function formatFileSize(bytes) {
        if (!bytes) return "0 KB";
    
        if (bytes < 1024 * 1024) {
            return `${(bytes / 1024).toFixed(1)} KB`;
        }
    
        return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    }
    
    
    function renderRecordedVoices() {
        const container = $("recorded-voices-list");
    
        container.replaceChildren();
    
        if (!state.recordings.length) {
            container.appendChild(
                makeElement("p", "No voice recordings received yet.")
            );
            return;
        }
    
        const recordingsByDevice = new Map();
        state.recordings.forEach(recording => {
            const key = recording.device_id || recording.device_name || "unknown";
            if (!recordingsByDevice.has(key)) recordingsByDevice.set(key, []);
            recordingsByDevice.get(key).push(recording);
        });

        recordingsByDevice.forEach(deviceRecordings => {
            const deviceHeading = makeElement(
                "h3",
                deviceRecordings[0].device_name || deviceRecordings[0].device_id || "Device",
                "recorded-voice-device-heading"
            );
            const deviceGroup = makeElement("div", "", "recorded-voice-device-group");
            deviceGroup.appendChild(deviceHeading);

            const cards = makeElement("div", "", "recorded-voices-list");

            deviceRecordings.forEach(recording => {
            const card = makeElement(
                "div",
                "",
                "recorded-voice-card"
            );
        
            const title = makeElement(
                "h3",
                recording.original_filename || "Voice recording"
            );
        
            const sender = makeElement(
                "p",
                `Device: ${recording.device_name || recording.device_id}`
            );
        
            const date = makeElement(
                "p",
                `Received: ${formatDate(recording.received_at)}`
            );
        
            const size = makeElement(
                "p",
                `Size: ${formatFileSize(recording.file_size)}`
            );
        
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
                
                    const response = await fetch(
                        `${API_BASE_URL}${recording.play_url}`,
                        {
                            headers: {
                                "Authorization": `Token ${token}`,
                            },
                        }
                    );
                
                    if (response.status === 401) {
                        API.clearToken();
                        window.location.href = APP_URLS.login;
                        throw new Error("Your session has expired.");
                    }
                
                    if (!response.ok) {
                        throw new Error("Unable to load recording.");
                    }
                
                    audioBlob = await response.blob();
                
                    return audioBlob;
                })();
            
                try {
                    return await loadingPromise;
                } finally {
                    loadingPromise = null;
                }
            }
        
            const playButton = makeButton(
                "Load and Play",
                "primary-button",
                async () => {
                    try {
                        if (!audio.src) {
                            const blob = await getAudioBlob();
                        
                            audio.src = URL.createObjectURL(blob);
                            audio.hidden = false;
                        }
                    
                        await audio.play();
                    
                    } catch (error) {
                        showNotification(error.message, "error");
                    }
                }
            );
        
            const downloadButton = makeButton(
                "Download",
                "secondary-button",
                async () => {
                    try {
                        const blob = await getAudioBlob();
                        const url = URL.createObjectURL(blob);
                    
                        const link = document.createElement("a");
                        link.href = url;
                        link.download =
                            recording.original_filename || "recording";
                    
                        document.body.appendChild(link);
                        link.click();
                        link.remove();
                    
                        setTimeout(() => {
                            URL.revokeObjectURL(url);
                        }, 30000);
                    
                    } catch (error) {
                        showNotification(error.message, "error");
                    }
                }
            );
        
            card.append(
                title,
                sender,
                date,
                size,
                playButton,
                downloadButton,
                audio
            );
        
            cards.appendChild(card);
            });

            deviceGroup.appendChild(cards);
            container.appendChild(deviceGroup);
        });
    }
    
    
    $("refresh-recorded-voices").addEventListener(
        "click",
        loadRecordedVoices
    );
    

    $("link-telegram").addEventListener(
        "click",
        createMyTelegramLink
    );

    $("refresh-telegram").addEventListener(
        "click",
        loadMyTelegramData
    );

    // --------------------------------------------------
    // START DASHBOARD
    // --------------------------------------------------

    initializeDashboard();

});