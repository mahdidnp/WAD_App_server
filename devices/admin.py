from django.contrib import admin
from .models import Device, DeviceCommand, DeviceTelemetry, ThresholdChangeRequest, VoiceRecording, DeviceLoginFailure, DeviceProvisioningSession, DeviceReprovisionRequest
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


@admin.register(DeviceLoginFailure)
class DeviceLoginFailureAdmin(admin.ModelAdmin):
    list_display = ("device", "status", "occurrence_count", "first_failed_at", "last_failed_at")
    list_filter = ("status",)
    search_fields = ("device__device_id", "reported_username")
    readonly_fields = ("created_at", "updated_at", "first_failed_at", "last_failed_at")


@admin.register(DeviceProvisioningSession)
class DeviceProvisioningSessionAdmin(admin.ModelAdmin):
    list_display = ("device", "status", "connected_at", "expires_at")
    list_filter = ("status",)
    search_fields = ("device__device_id", "session_id")
    readonly_fields = ("session_id", "connected_at", "created_at", "updated_at")


@admin.register(DeviceReprovisionRequest)
class DeviceReprovisionRequestAdmin(admin.ModelAdmin):
    list_display = ("device", "requested_by", "status", "requested_at", "reviewed_at")
    list_filter = ("status",)
    search_fields = ("device__device_id", "requested_by__user__username")
    readonly_fields = ("requested_at", "reviewed_at", "completed_at")