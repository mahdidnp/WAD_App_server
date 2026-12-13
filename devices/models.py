import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
from users.models import Account

class Device(models.Model):
    """
    One server-side record represents the Device A–Device B pair.
    Device B communicates with the server.
    """

    device_id = models.CharField(max_length=64, unique=True)

    name = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    owner = models.ForeignKey(
        Account,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="devices",
    )

    claimed_at = models.DateTimeField(null=True, blank=True)
    configured = models.BooleanField(default=False, db_index=True)

    # Legacy credential field. Keep until existing authentication
    # code has been migrated and this field is confirmed unused.
    credential_hash = models.CharField(max_length=128, blank=True)

    # Device authentication credentials
    device_username = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
    )

    device_password_hash = models.CharField(
        max_length=128,
        blank=True,
    )

    # Store only the SHA-256 hash of the current access token.
    access_token_hash = models.CharField(
        max_length=64,
        blank=True,
    )

    token_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
    )

    credentials_created_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    token_issued_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    distance_threshold = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    # Device B reports event-driven telemetry.
    last_seen_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "devices"
        indexes = [
            models.Index(fields=["owner"], name="dev_owner_idx"),
        ]

    def __str__(self):
        return self.device_id

    @property
    def is_claimed(self) -> bool:
        return self.owner_id is not None

    @property
    def has_credentials(self) -> bool:
        return bool(
            self.device_username
            and self.device_password_hash
        )

    @property
    def has_valid_token(self) -> bool:
        return bool(
            self.access_token_hash
            and self.token_expires_at
            and self.token_expires_at > timezone.now()
        )


def device_command_expiry():
    return timezone.now() + timedelta(minutes=2)

class DeviceCommand(models.Model):
    class CommandType(models.TextChoices):
        SET_THRESHOLD = "SET_THRESHOLD", "Set distance threshold"
        ALARM_ON = "ALARM_ON", "Alarm on"
        ALARM_OFF = "ALARM_OFF", "Alarm off"
        TRACKING_ON = "TRACKING_ON", "Tracking on"
        TRACKING_OFF = "TRACKING_OFF", "Tracking off"
        IDENTIFY = "IDENTIFY", "Identify device"
        CUSTOM = "CUSTOM", "Custom"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        DELIVERED = "DELIVERED", "Delivered to device"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"
        TIMED_OUT = "TIMED_OUT", "Timed out"
        SUPERSEDED = "SUPERSEDED", "Superseded"

    command_id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name="commands",
    )

    command = models.CharField(
        max_length=32,
        choices=CommandType.choices,
    )

    payload = models.JSONField(default=dict, blank=True)

    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )

    # Account that initiated the command.
    requested_by = models.ForeignKey(
        Account,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="device_commands",
    )

    attempts = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(default=device_command_expiry)

    acknowledgment = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "device_commands"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["device", "status"],
                name="dc_device_status_idx",
            ),
            models.Index(
                fields=["status", "last_sent_at"],
                name="dc_status_sent_idx",
            ),
            models.Index(
                fields=["expires_at"],
                name="dc_expires_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["device"],
                condition=Q(status="PENDING"),
                name="one_pending_command_per_device",
            ),
        ]

    def __str__(self):
        return f"{self.command} {self.device.device_id} ({self.status})"


class DeviceTelemetry(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="telemetry_records")
    payload = models.JSONField()
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [models.Index(fields=("device", "received_at"), name="telemetry_dev_time_idx")]


class ThresholdChangeRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="threshold_requests")
    requested_by = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="threshold_requests")
    requested_value = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(Account, null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_threshold_requests")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

class VoiceRecording(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="voice_recordings")
    audio_file = models.FileField(upload_to="voice_recordings/%Y/%m/")
    recorded_at = models.DateTimeField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-recorded_at", "-uploaded_at"]
