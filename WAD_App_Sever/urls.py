"""
URL configuration for WAD_App_Sever project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from api import views as api_views
from messaging import views as messaging_views
from users import views as user_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("api.urls")),
    path("", api_views.home, name="home"),
    path("users/", include("users.urls")),
    path("dashboard/main-user/", user_views.main_user_page, {"name": "devices"}, name="main-user-dashboard"),
    path("dashboard/main-user/devices/", user_views.main_user_page, {"name": "devices"}, name="main-user-devices"),
    path("dashboard/main-user/device-requests/", user_views.main_user_page, {"name": "device-requests"}, name="main-user-device-requests"),
    path("dashboard/main-user/login-failures/", user_views.main_user_page, {"name": "login-failures"}, name="main-user-login-failures"),
    path("dashboard/main-user/users/", user_views.main_user_page, {"name": "users"}, name="main-user-users"),
    path("dashboard/main-user/device-assignment/", user_views.main_user_page, {"name": "device-assignment"}, name="main-user-device-assignment"),
    path("dashboard/main-user/caretaker-assignment/", user_views.main_user_page, {"name": "caretaker-assignment"}, name="main-user-caretaker-assignment"),
    path("dashboard/main-user/telegram/", user_views.main_user_page, {"name": "telegram"}, name="main-user-telegram"),
    path("dashboard/main-user/recorded-voices/", user_views.main_user_page, {"name": "recorded-voices"}, name="main-user-recorded-voices"),
    path("dashboard/main-user/requests-notifications/", user_views.main_user_page, {"name": "requests-notifications"}, name="main-user-requests-notifications"),
    path("dashboard/caretaker/", user_views.caretaker_dashboard_page, name="caretaker-dashboard"),
    path("dashboard/caretaker/overview/", user_views.caretaker_page, {"name": "overview"}, name="caretaker-overview"),
    path("dashboard/caretaker/devices/", user_views.caretaker_page, {"name": "devices"}, name="caretaker-devices"),
    path("dashboard/caretaker/recorded-voices/", user_views.caretaker_page, {"name": "recorded-voices"}, name="caretaker-recorded-voices"),
    path("dashboard/caretaker/telegram/", user_views.caretaker_page, {"name": "telegram"}, name="caretaker-telegram"),
    path("dashboard/end-user/", user_views.end_user_dashboard_page, name="end-user-dashboard"),
    path("dashboard/end-user/my-devices/", user_views.end_user_page, {"name": "my-devices"}, name="end-user-my-devices"),
    path("dashboard/end-user/login-failures/", user_views.end_user_page, {"name": "login-failures"}, name="end-user-login-failures"),
    path("dashboard/end-user/recorded-voices/", user_views.end_user_page, {"name": "recorded-voices"}, name="end-user-recorded-voices"),
    path("dashboard/end-user/telegram/", user_views.end_user_page, {"name": "telegram"}, name="end-user-telegram"),
    path("telegram/link/", messaging_views.create_telegram_link, name="create_telegram_link"),
    path("telegram/unlink/", messaging_views.unlink_telegram, name="unlink_telegram"),
]