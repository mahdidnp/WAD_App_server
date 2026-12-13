from django.shortcuts import render
from django.views.decorators.cache import never_cache

def login_page(request):
    return render(request, "users/login.html")


def signup_page(request):
    return render(request, "users/signup.html")


def main_user_dashboard(request):
    return render(request, "dashboards/main_user.html")


@never_cache
def caretaker_dashboard_page(request):
    return render(request, "dashboards/caretaker.html")


@never_cache
def end_user_dashboard_page(request):
    return render(request, "dashboards/end_user.html")