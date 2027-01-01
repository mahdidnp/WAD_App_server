
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("signup-form");
    const errorMessage = document.getElementById("signup-error");
    const submitButton = document.getElementById("signup-button");

    if (!form) return;

    form.addEventListener("submit", async (event) => {
        event.preventDefault();

        errorMessage.textContent = "";
        errorMessage.hidden = true;

        const username = form.elements.username.value.trim();
        const email = form.elements.email.value.trim();
        const fullName = form.elements.full_name.value.trim();
        const password = form.elements.password.value;
        const passwordConfirm = form.elements.password_confirm.value;
        const role = form.elements.role.value;

        if (password !== passwordConfirm) {
            errorMessage.textContent = "";
            errorMessage.hidden = true;
            window.showToast("Passwords do not match.", "error");
            return;
        }

        submitButton.disabled = true;
        submitButton.textContent = "Creating account...";

        try {
            const response = await fetch("/api/auth/signup/", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Accept": "application/json"
                },
                body: JSON.stringify({
                    username,
                    email,
                    full_name: fullName,
                    password,
                    role
                })
            });

            const data = await response.json();

            if (!response.ok) {
                if (data.detail) {
                    throw new Error(data.detail);
                }

                const errors = Object.entries(data)
                    .map(([field, messages]) => {
                        const text = Array.isArray(messages)
                            ? messages.join(", ")
                            : messages;

                        return `${field}: ${text}`;
                    })
                    .join("\n");

                throw new Error(errors || "Registration failed.");
            }

            if (!data.token || !data.user) {
                throw new Error(
                    "Account created, but the server did not return an authentication token."
                );
            }

            API.setToken(data.token);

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
                    throw new Error("Unknown account role.");
            }

        } catch (error) {
            errorMessage.textContent = "";
            errorMessage.hidden = true;
            window.showToast(error.message || "Unable to connect to the server.", "error");

        } finally {
            submitButton.disabled = false;
            submitButton.textContent = "Create Account";
        }
    });
});
