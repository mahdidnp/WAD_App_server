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

    # Device registration lifecycle
    class RegistrationStatus(models.TextChoices):
        PENDING = "PENDING", "Pending approval"
        APPROVED = "APPROVED", "Approved"
        REVOKED = "REVOKED", "Revoked"

    class WorkflowStatus(models.TextChoices):
        PENDING_APPROVAL = "PENDING_APPROVAL", "Pending approval"
        APPROVED = "APPROVED", "Approved"
        PROVISIONING = "PROVISIONING", "Provisioning"
        CONFIGURED = "CONFIGURED", "Configured"

    registration_status = models.CharField(
        max_length=16,
        choices=RegistrationStatus.choices,
        default=RegistrationStatus.REVOKED,
        db_index=True,
    )

    mac_address = models.CharField(
        max_length=17,
        blank=True,
    )

    reported_name = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    workflow_status = models.CharField(
        max_length=40,
        choices=WorkflowStatus.choices,
        default=WorkflowStatus.PENDING_APPROVAL,
        db_index=True,
    )

    last_registration_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    device_type = models.CharField(max_length=32, blank=True)

    firmware_version = models.CharField(
        max_length=32,
        blank=True,
    )

    registered_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    approved_by = models.ForeignKey(
        Account,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_devices",
    )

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

    pending_device_username = models.CharField(max_length=64, blank=True)

    device_password_hash = models.CharField(
        max_length=128,
        blank=True,
    )
    pending_device_password_hash = models.CharField(max_length=128, blank=True)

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

    # Hash of the temporary token delivered over the registration WebSocket.
    provisioning_token_hash = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
    )

    # Retained only to make duplicate credential acknowledgments idempotent.
    # The active provisioning token hash is cleared after the first ACK.
    provisioning_ack_token_hash = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
    )
    
    provisioning_token_expires_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    credentials_created_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # Temporary credential delivery
    provisioning_password_encrypted = models.TextField(
        blank=True,
    )

    provisioning_expires_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # One-time token used to authenticate the device's provisioning WebSocket.
    provisioning_token = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
    )

    credentials_acknowledged_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # ACK timestamp for the currently staged provisioning bundle; separate from
    # acknowledgement of the credentials currently active for device login.
    provisioning_credentials_acknowledged_at = models.DateTimeField(null=True, blank=True)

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

    # Last telemetry event reported by the device.
    last_event = models.CharField(
        max_length=32,
        blank=True,
        default="",
    )

    last_event_at = models.DateTimeField(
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

        constraints = [
            models.UniqueConstraint(
                fields=["mac_address"],
                condition=~Q(mac_address=""),
                name="unique_nonempty_device_mac",
            ),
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


class DeviceLoginFailure(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Unresolved"
        RESOLVED = "RESOLVED", "Resolved"

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="login_failures")
    reported_username = models.CharField(max_length=64, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    detail = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True)
    occurrence_count = models.PositiveIntegerField(default=1)
    first_failed_at = models.DateTimeField(default=timezone.now)
    last_failed_at = models.DateTimeField(default=timezone.now, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_failed_at"]
        constraints = [models.UniqueConstraint(fields=["device"], condition=Q(status="OPEN"), name="one_open_login_failure_per_device")]
        indexes = [models.Index(fields=["status", "last_failed_at"], name="dlf_status_time_idx")]


class DeviceProvisioningSession(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active configuration session"
        REQUESTED = "REQUESTED", "Re-provisioning requested"
        APPROVED = "APPROVED", "Approved"
        COMPLETED = "COMPLETED", "Completed"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    session_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="provisioning_sessions")
    channel_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    connected_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-connected_at"]
        indexes = [models.Index(fields=["device", "status", "expires_at"], name="dps_device_status_idx")]


class DeviceReprovisionRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        COMPLETED = "COMPLETED", "Completed"
        EXPIRED = "EXPIRED", "Expired"

    login_failure = models.ForeignKey(DeviceLoginFailure, on_delete=models.PROTECT, related_name="reprovision_requests")
    session = models.OneToOneField(DeviceProvisioningSession, on_delete=models.PROTECT, related_name="reprovision_request")
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="reprovision_requests")
    requested_by = models.ForeignKey("users.Account", on_delete=models.PROTECT, related_name="device_reprovision_requests")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey("users.Account", null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_reprovision_requests")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at"]
        indexes = [models.Index(fields=["status", "requested_at"], name="drr_status_time_idx")]


class DeviceRefreshToken(models.Model):
    """
    Stores hashed refresh tokens for ESP32 devices.
    The original refresh token is only stored on the device.
    """

    device = models.ForeignKey(
        Device,
        on_delete=models.CASCADE,
        related_name="refresh_tokens",
    )

    # SHA-256 hash of the original refresh token
    token_hash = models.CharField(
        max_length=64,
        unique=True,
    )

    # Identifies tokens belonging to the same login session.
    # Useful for detecting refresh-token reuse.
    family_id = models.UUIDField(
        default=uuid.uuid4,
        db_index=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    expires_at = models.DateTimeField(
        db_index=True,
    )

    last_used_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    # Points to the replacement token after rotation.
    replaced_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="previous_tokens",
    )

    class Meta:
        db_table = "device_refresh_tokens"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["device", "expires_at"],
                name="dev_refresh_exp_idx",
            ),
            models.Index(
                fields=["family_id", "revoked_at"],
                name="dev_refresh_family_idx",
            ),
        ]

    def __str__(self):
        return f"Refresh token for {self.device.device_id}"

    @property
    def is_active(self):
        return (
            self.revoked_at is None
            and self.expires_at > timezone.now()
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
        SILENT = "SILENT", "Silent panic"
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
    longitude = models.FloatField(null=True, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    gps_fix = models.BooleanField(null=True, blank=True)
    battery = models.FloatField(null=True, blank=True)
    distance = models.FloatField(null=True, blank=True)
    rssi = models.IntegerField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    @classmethod
    def from_payload(cls, device, payload):
        gps = payload.get("gps") or {}
        sensors = payload.get("sensors") or {}
        if not isinstance(gps, dict):
            gps = {}
        if not isinstance(sensors, dict):
            sensors = {}
        def first(*values):
            return next((value for value in values if value is not None), None)
        return cls.objects.create(
            device=device,
            payload=payload,
            longitude=first(gps.get("lon"), gps.get("longitude"), payload.get("lon"), payload.get("longitude")),
            latitude=first(gps.get("lat"), gps.get("latitude"), payload.get("lat"), payload.get("latitude")),
            gps_fix=first(gps.get("fix"), payload.get("fix")),
            battery=first(payload.get("battery"), payload.get("battery_percent"), sensors.get("battery"), sensors.get("battery_percent")),
            distance=first(payload.get("distance"), payload.get("distance_m"), sensors.get("distance"), sensors.get("distance_cm")),
            rssi=payload.get("rssi"),
        )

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