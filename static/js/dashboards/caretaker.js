document.addEventListener("DOMContentLoaded", () => {

    const state = {
        user: null,
        dashboard: null,
    };

    const $ = id => document.getElementById(id);

    const titles = {
        overview: "Overview",
        telegram: "Telegram Management",
        "end-users": "Assigned End Users",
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

    function getAllDevices() {
        return (state.dashboard?.end_users || [])
            .flatMap(user => user.devices || []);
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

        if (name === "end-users") {
            renderEndUsers();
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
        setLoading("overview-users", "Loading End Users...");
        setLoading("end-users-container", "Loading End Users...");

        try {
            state.dashboard = await API.get("/caretaker/dashboard/");

            renderOverview();
            renderEndUsers();

        } catch (error) {
            console.error(error);
            showNotification(error.message, "error");

            setLoading("overview-users", error.message);
            setLoading("end-users-container", error.message);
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

    $("refresh-end-users").addEventListener(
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
            const result = await API.post("/caretaker/shift/", {
                action: action,
            });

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
                showNotification("Your availability is now inactive.");
            }

            await loadDashboard();

        } catch (error) {
            showNotification(error.message, "error");
        } finally {
            button.disabled = false;
        }
    }

    // --------------------------------------------------
    // END USERS
    // --------------------------------------------------

    function renderEndUsers() {
        const container = $("end-users-container");
        container.replaceChildren();

        const endUsers = state.dashboard?.end_users || [];

        if (!endUsers.length) {
            container.appendChild(
                makeElement("p", "You have no assigned End Users.")
            );
            return;
        }

        endUsers.forEach(user => {
            const card = makeElement("div", "", "end-user-card");

            const heading = makeElement(
                "h3",
                user.full_name || user.username
            );

            const username = makeElement(
                "p",
                `Username: ${user.username}`
            );

            const accountId = makeElement(
                "p",
                `Account ID: ${user.account_id}`
            );

            const devicesHeading = makeElement("h4", "Devices");

            const devices = makeElement("div", "", "device-list");

            if (!user.devices || !user.devices.length) {
                devices.appendChild(
                    makeElement("p", "No devices assigned.")
                );
            } else {
                user.devices.forEach(device => {
                    const deviceCard = makeElement(
                        "div",
                        "",
                        "device-card"
                    );

                    const name = makeElement(
                        "strong",
                        device.name || device.device_id
                    );

                    const id = makeElement(
                        "p",
                        `Device ID: ${device.device_id}`
                    );

                    const configuration = makeElement(
                        "p",
                        `Configuration: ${
                            device.configured
                                ? "Configured"
                                : "Unconfigured"
                        }`
                    );

                    const lastSeen = makeElement(
                        "p",
                        `Last seen: ${formatDate(device.last_seen_at)}`
                    );

                    const threshold = makeElement(
                        "p",
                        `Distance threshold: ${
                            device.distance_threshold ?? "-"
                        }`
                    );

                    deviceCard.append(
                        name,
                        id,
                        configuration,
                        lastSeen,
                        threshold
                    );

                    devices.appendChild(deviceCard);
                });
            }

            card.append(
                heading,
                username,
                accountId,
                devicesHeading,
                devices
            );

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
            $("telegram-accounts").replaceChildren(makeElement("p", error.message));
            $("telegram-request-history").replaceChildren(makeElement("p", error.message));
        }
    }

    function renderTelegramAccounts(accounts) {
        const container = $("telegram-accounts");
        container.replaceChildren();

        if (!accounts.length) {
            container.appendChild(makeElement("p", "No Telegram accounts linked."));
            return;
        }

        const requestButton = makeElement("button", "Request removal approval", "danger-button");
        requestButton.type = "button";
        requestButton.addEventListener("click", createTelegramRemovalRequest);
        container.appendChild(requestButton);

        accounts.forEach(account => {
            const card = makeElement("div", "", "telegram-card");
            card.append(
                makeElement("strong", `Telegram account #${account.id}`),
                makeElement("p", `Chat ID: ${account.chat_id}`),
                makeElement("p", `Linked: ${formatDate(account.linked_at)}`)
            );
            container.appendChild(card);
        });
    }

    function renderTelegramRequests(requests, accounts) {
        const container = $("telegram-request-history");
        container.replaceChildren();

        if (!requests.length) {
            container.appendChild(makeElement("p", "No Telegram requests found."));
            return;
        }

        requests.forEach(item => {
            const card = makeElement("div", "", "telegram-card");
            card.append(
                makeElement("strong", item.action === "ADD" ? "Add Telegram account" : "Remove Telegram account"),
                makeElement("p", `Status: ${item.status}`),
                makeElement("p", `Requested: ${formatDate(item.created_at)}`)
            );

            if (item.status === "PENDING") {
                card.appendChild(makeElement("p", "Waiting for Main User approval."));
            } else if (item.status === "REJECTED") {
                card.appendChild(makeElement("p", "This request was rejected."));
            } else if (item.status === "FULFILLED") {
                card.appendChild(makeElement("p", "This request has been completed and cannot be reused."));
            }

            if (item.action === "ADD" && item.status === "APPROVED") {
                if (item.link_url) {
                    const link = makeElement("a", "Open Telegram linking link");
                    link.href = item.link_url;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    card.appendChild(link);
                    card.appendChild(makeElement("p", `Link expires: ${formatDate(item.expires_at)}`));
                } else {
                    const label = item.expires_at ? "Generate a new Telegram link" : "Generate Telegram link";
                    const generateButton = makeElement("button", label, "primary-button");
                    generateButton.type = "button";
                    generateButton.addEventListener("click", () => generateTelegramLink(item.id));
                    card.appendChild(generateButton);
                }
            }

            if (item.action === "REMOVE" && item.status === "APPROVED") {
                card.appendChild(makeElement("p", "Choose which linked Telegram account to remove:"));
                if (!accounts.length) {
                    card.appendChild(makeElement("p", "No linked Telegram accounts remain."));
                } else {
                    accounts.forEach(account => {
                        const removeButton = makeElement("button", `Remove account #${account.id}`, "danger-button");
                        removeButton.type = "button";
                        removeButton.addEventListener("click", () => removeTelegramAccount(item.id, account.id));
                        card.appendChild(removeButton);
                    });
                }
            }

            container.appendChild(card);
        });
    }

    async function createTelegramLink() {
        try {
            const result = await API.post("/telegram/", { action: "ADD" });
            showNotification(result.detail || "Telegram addition request submitted.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    async function createTelegramRemovalRequest() {
        if (!confirm("Request approval to remove one of your linked Telegram accounts?")) return;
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
        if (!confirm(`Remove Telegram account #${accountId}? This uses the approved removal request.`)) return;
        try {
            const result = await API.post(`/telegram/requests/${requestId}/remove/`, {
                telegram_account_id: accountId,
            });
            showNotification(result.detail || "Telegram account removed.");
            await loadTelegramData();
        } catch (error) {
            showNotification(error.message, "error");
        }
    }

    $("link-telegram").addEventListener("click", createTelegramLink);
    $("refresh-telegram").addEventListener("click", loadTelegramData);

    // --------------------------------------------------
    // START
    // --------------------------------------------------

    initializeDashboard();

});