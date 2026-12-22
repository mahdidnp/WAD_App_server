from django.contrib import admin

from .models import RecordedVoice


@admin.register(RecordedVoice)
class RecordedVoiceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "device",
        "original_filename",
        "file_size",
        "received_at",
    )

    list_filter = ("received_at",)
    search_fields = (
        "device__device_id",
        "device__name",
        "original_filename",
    )

    readonly_fields = ("received_at", "file_size")