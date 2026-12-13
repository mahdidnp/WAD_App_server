from django.contrib import admin
from .models import Device, DeviceCommand, DeviceTelemetry, ThresholdChangeRequest, VoiceRecording
from users.models import Account, CaretakerAssignment

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "shift_active", "pending_deactivation")
    list_filter = ("role", "shift_active", "pending_deactivation")
    search_fields = ("user__username", "user__email")

@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("device_id", "name", "owner", "configured", "last_seen_at")
    list_filter = ("configured",)
    search_fields = ("device_id", "name", "owner__user__username")

@admin.register(DeviceCommand)
class DeviceCommandAdmin(admin.ModelAdmin):
    list_display = ("command_id", "device", "command", "status", "created_at", "completed_at")
    list_filter = ("command", "status")
    readonly_fields = ("command_id", "created_at", "updated_at", "completed_at")

admin.site.register(CaretakerAssignment)
admin.site.register(DeviceTelemetry)
admin.site.register(ThresholdChangeRequest)
admin.site.register(VoiceRecording)
