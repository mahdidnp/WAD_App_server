from django.contrib import admin
from .models import TelegramAccount, TelegramAccountRequest, NotificationLog

@admin.register(TelegramAccount)
class TelegramAccountAdmin(admin.ModelAdmin):
    list_display = ("account", "chat_id", "linked_at")
    search_fields = ("account__user__username", "chat_id")

@admin.register(TelegramAccountRequest)
class TelegramAccountRequestAdmin(admin.ModelAdmin):
    list_display = ("account", "action", "status", "created_at", "reviewed_at")
    list_filter = ("action", "status")

admin.site.register(NotificationLog)
