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
    path("dashboard/caretaker/", user_views.caretaker_dashboard_page, name="caretaker-dashboard"),
    path("dashboard/end-user/", user_views.end_user_dashboard_page, name="end-user-dashboard"),
    path("dashboard/main-user/",user_views.main_user_dashboard,name="main-user-dashboard"),
    path("telegram/link/", messaging_views.create_telegram_link, name="create_telegram_link"),
    path("telegram/unlink/", messaging_views.unlink_telegram, name="unlink_telegram"),
]