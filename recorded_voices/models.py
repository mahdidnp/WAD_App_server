
import uuid
from pathlib import Path

from django.db import models
from django.utils import timezone


def recorded_voice_path(instance, filename):
    extension = Path(filename).suffix.lower() or ".bin"
    now = timezone.now()

    return (
        f"recorded_voices/{now:%Y/%m}/"
        f"{uuid.uuid4().hex}{extension}"
    )


class RecordedVoice(models.Model):
    device = models.ForeignKey(
        "devices.Device",
        on_delete=models.CASCADE,
        related_name="recorded_voices",
    )

    audio_file = models.FileField(
        upload_to=recorded_voice_path,
    )

    original_filename = models.CharField(
        max_length=255,
        blank=True,
    )

    mime_type = models.CharField(
        max_length=100,
        blank=True,
    )

    file_size = models.PositiveBigIntegerField(default=0)

    received_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
    )

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"Voice from {self.device}"
