from django.shortcuts import render
from django.views.decorators.cache import never_cache


def login_page(request):
    return render(request, "users/login.html")


def signup_page(request):
    return render(request, "users/signup.html")


def dashboard_context(page_name, role, label):
    return {
        "page_name": page_name,
        "dashboard_role": role,
        "dashboard_label": label,
    }


# ===== Main User =====

MU_PAGES = {
    "devices": "dashboards/main_user/devices.html",
    "device-requests": "dashboards/main_user/device_requests.html",
    "login-failures": "dashboards/main_user/login_failures.html",
    "users": "dashboards/main_user/users.html",
    "device-assignment": "dashboards/main_user/device_assignment.html",
    "caretaker-assignment": "dashboards/main_user/caretaker_assignment.html",
    "telegram": "dashboards/main_user/telegram.html",
    "recorded-voices": "dashboards/main_user/recorded_voices.html",
    "requests-notifications": "dashboards/main_user/requests_notifications.html",
}


@never_cache
def main_user_page(request, name):
    template = MU_PAGES.get(name)
    if not template:
        from django.http import Http404
        raise Http404("Unknown main user page")
    return render(request, template, dashboard_context(name, "main-user", "Main User"))


# ===== Caretaker =====

CT_PAGES = {
    "overview": "dashboards/caretaker/overview.html",
    "devices": "dashboards/caretaker/devices.html",
    "recorded-voices": "dashboards/caretaker/recorded_voices.html",
    "telegram": "dashboards/caretaker/telegram.html",
}


@never_cache
def caretaker_page(request, name):
    template = CT_PAGES.get(name)
    if not template:
        from django.http import Http404
        raise Http404("Unknown caretaker page")
    return render(request, template, dashboard_context(name, "caretaker", "Caretaker Portal"))


# ===== End User =====

EU_PAGES = {
    "my-devices": "dashboards/end_user/my_devices.html",
    "login-failures": "dashboards/end_user/login_failures.html",
    "recorded-voices": "dashboards/end_user/recorded_voices.html",
    "telegram": "dashboards/end_user/telegram.html",
}


@never_cache
def end_user_page(request, name):
    template = EU_PAGES.get(name)
    if not template:
        from django.http import Http404
        raise Http404("Unknown end user page")
    return render(request, template, dashboard_context(name, "end-user", "End User Portal"))


@never_cache
def caretaker_dashboard_page(request):
    return caretaker_page(request, "overview")


@never_cache
def end_user_dashboard_page(request):
    return end_user_page(request, "my-devices")
