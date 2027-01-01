const API_BASE_URL = "/api";

const APP_URLS = {
    login: "/users/login/",
    signup: "/users/signup/",
};

const API = {
    getToken() {
    return sessionStorage.getItem("authToken");
    },
    
    setToken(token) {
        sessionStorage.setItem("authToken", token);
    },
    
    clearToken() {
        sessionStorage.removeItem("authToken");
    },

    async request(endpoint, options = {}) {
        const token = this.getToken();

        if (!token) {
            window.location.href = "/users/login/";
            throw new Error("Authentication required.");
        }

        const headers = {
            "Authorization": `Token ${token}`,
            "Accept": "application/json",
            ...options.headers,
        };

        if (options.body && !(options.body instanceof FormData)) {
            headers["Content-Type"] = "application/json";
        }

        let response;

        try {
            response = await fetch(`${API_BASE_URL}${endpoint}`, {
                ...options,
                headers,
            });
        } catch (error) {
            throw new Error("Unable to connect to the server.");
        }

        if (response.status === 401) {
            this.clearToken();
            window.location.href = "/users/login/";
            throw new Error("Your session has expired.");
        }

        const contentType = response.headers.get("content-type") || "";

        const data = contentType.includes("application/json")
            ? await response.json()
            : null;

        if (!response.ok) {
            let message = data?.detail;

            if (!message && data && typeof data === "object") {
                message = Object.entries(data)
                    .map(([field, errors]) => {
                        const value = Array.isArray(errors)
                            ? errors.join(", ")
                            : errors;

                        return `${field}: ${value}`;
                    })
                    .join("\n");
            }

            throw new Error(message || `Request failed (${response.status}).`);
        }

        return data;
    },

    get(endpoint) {
        return this.request(endpoint);
    },

    post(endpoint, body) {
        return this.request(endpoint, {
            method: "POST",
            body: JSON.stringify(body),
        });
    },

    delete(endpoint, body) {
        return this.request(endpoint, {
            method: "DELETE",
            body: JSON.stringify(body),
        });
    },
};

// Shared toast notifications for all pages. Every toast dismisses after 3 seconds.
window.showToast = function (message, type = "success") {
    const text = String(message ?? "").trim();
    if (!text) return null;

    let container = document.getElementById("toast-container");
    if (!container) {
        container = document.createElement("div");
        container.id = "toast-container";
        container.className = "toast-container";
        container.setAttribute("aria-live", "polite");
        container.setAttribute("aria-atomic", "false");
        document.body.appendChild(container);
    }

    const isError = String(type).toLowerCase() === "error" || String(type).toLowerCase() === "danger";
    const toast = document.createElement("div");
    toast.className = `notification ${isError ? "error" : "success"}`;
    toast.setAttribute("role", isError ? "alert" : "status");
    toast.textContent = text;
    container.appendChild(toast);

    window.setTimeout(() => {
        toast.classList.add("toast-leaving");
        window.setTimeout(() => toast.remove(), 220);
    }, 3000);

    return toast;
};
