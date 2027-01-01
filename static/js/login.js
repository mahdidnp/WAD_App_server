
document.addEventListener("DOMContentLoaded", () => {
    const loginForm = document.getElementById("login-form");
    const errorMessage = document.getElementById("login-error");
    const submitButton = document.getElementById("login-button");

    if (!loginForm) {
        console.error("Login form not found.");
        return;
    }

    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();

        errorMessage.textContent = "";
        errorMessage.style.display = "none";

        submitButton.disabled = true;
        submitButton.textContent = "Logging in...";

        const username = loginForm.querySelector(
            '[name="username"]'
        ).value.trim();

        const password = loginForm.querySelector(
            '[name="password"]'
        ).value;

        try {
            const response = await fetch("/api/auth/token/", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Accept": "application/json"
                },
                body: JSON.stringify({
                    username: username,
                    password: password
                })
            });

            const data = await response.json().catch(() => ({}));

            if (!response.ok) {
                throw new Error(
                    data.detail || "Invalid username or password."
                );
            }

            // Store the API token for subsequent API requests.
            API.setToken(data.token);

            // Redirect according to the user's role.
            switch (data.user.role) {
                case "MAIN_USER":
                    window.location.href = "/dashboard/main-user/";
                    break;

                case "END_USER":
                    window.location.href = "/dashboard/end-user/";
                    break;

                case "CARETAKER":
                    window.location.href = "/dashboard/caretaker/";
                    break;

                default:
                    throw new Error("Unknown user role.");
            }

        } catch (error) {
            errorMessage.textContent = "";
            errorMessage.style.display = "none";
            window.showToast(error.message || "Unable to connect to the server.", "error");

        } finally {
            submitButton.disabled = false;
            submitButton.textContent = "Log in";
        }
    });
});
