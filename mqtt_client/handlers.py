import json
import logging
import uuid

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from devices.models import Device, PairingCode, DeviceCommand
# from messaging.tasks import send_telegram_task
from messaging.providers import telegram

log = logging.getLogger(__name__)


def _decode(payload: bytes) -> str:
    """Turn broker bytes into a stripped text string. Empty on decode failure."""
    try:
        return (payload or b"").decode("utf-8").strip()
    except UnicodeDecodeError:
        return ""

def _humanize_key(key: str) -> str:
    """Convert JSON keys into readable labels."""
    return str(key).replace("_", " ").strip().title()


def _format_telemetry_fields(data, level=0):
    """
    Recursively extract every key and value from telemetry JSON.
    Supports nested dictionaries, lists, and all JSON value types.
    """
    lines = []
    indent = "  " * level

    if isinstance(data, dict):
        for key, value in data.items():
            label = _humanize_key(key)

            if isinstance(value, dict):
                lines.append(f"{indent}• {label}:")

                if value:
                    lines.extend(
                        _format_telemetry_fields(value, level + 1)
                    )
                else:
                    lines.append(f"{indent}  Empty")

            elif isinstance(value, list):
                lines.append(f"{indent}• {label}:")

                if not value:
                    lines.append(f"{indent}  Empty")
                    continue

                for index, item in enumerate(value, start=1):
                    if isinstance(item, (dict, list)):
                        lines.append(f"{indent}  Item {index}:")
                        lines.extend(
                            _format_telemetry_fields(item, level + 2)
                        )
                    else:
                        lines.append(
                            f"{indent}  - {_format_telemetry_value(item)}"
                        )

            else:
                lines.append(
                    f"{indent}• {label}: {_format_telemetry_value(value)}"
                )

    elif isinstance(data, list):
        for index, item in enumerate(data, start=1):
            lines.append(f"{indent}Item {index}:")
            lines.extend(
                _format_telemetry_fields(item, level + 1)
            )

    return lines


def _format_telemetry_value(value):
    """Preserve meaningful JSON values."""
    if value is True:
        return "Yes"

    if value is False:
        return "No"

    if value is None:
        return "Not reported"

    return str(value)


def format_telemetry_notification(device, payload):
    """Build a readable Telegram notification from complete telemetry."""

    data = json.loads(payload)

    device_name = device.name or device.device_id

    lines = [
        "📡 Device Telemetry",
        "",
        f"Device: {device_name}",
        "",
        "Telemetry Data:",
    ]

    lines.extend(_format_telemetry_fields(data))

    return "\n".join(lines)


def handle_telemetry_message(topic: str, payload: bytes):
    """Enqueue telemetry notification without blocking the MQTT handler."""

    parts = topic.split("/")

    if len(parts) < 3 or parts[0] != "devices" or parts[2] != "data":
        return

    device_id = parts[1]

    text = _decode(payload)

    if not text:
        log.warning("Empty telemetry payload on %s", topic)
        return

    try:
        # Validate that the payload contains valid JSON.
        json.loads(text)

        from messaging.tasks import send_telegram_task

        send_telegram_task.delay(device_id, text)

    except json.JSONDecodeError:
        log.exception("Invalid telemetry JSON from device %s", device_id)

    except Exception:
        log.exception(
            "Failed to enqueue telemetry notification for device %s",
            device_id
        )


def handle_pairing_message(device_id: str, payload: bytes):
    code = _decode(payload)

    if not (code.isdigit() and len(code) == 8):
        log.warning(
            "Invalid pairing code %r for device %s",
            code,
            device_id,
        )
        return

    device, created = Device.objects.get_or_create(
        device_id=device_id
    )

    if created:
        log.info("New device registered: %s", device_id)

    now = timezone.now()

    with transaction.atomic():
        # Serialize pairing-code updates for this device.
        device = (
            Device.objects
            .select_for_update()
            .get(pk=device.pk)
        )

        existing_code = (
            PairingCode.objects
            .select_for_update()
            .filter(code=code)
            .first()
        )

        if existing_code is not None:
            if existing_code.used_at is not None:
                log.warning(
                    "Device %s republished an already-used pairing code",
                    device_id,
                )
                return

            if existing_code.device_id != device.pk:
                log.error(
                    "Pairing code collision: code=%s device=%s",
                    code,
                    device_id,
                )
                return

            if existing_code.expires_at > now:
                # Same active code: MQTT reconnect.
                # Preserve its original expiration.
                log.info(
                    "Device %s republished its existing pairing code",
                    device_id,
                )
            else:
                # Do not resurrect an expired historical code.
                log.warning(
                    "Device %s republished an expired pairing code",
                    device_id,
                )

            return

        # A genuinely new code has arrived.
        # Supersede pending CLAIM commands associated with
        # previous pairing codes belonging to this device.
        pending_claims = (
            DeviceCommand.objects
            .select_for_update()
            .filter(
                device=device,
                command=DeviceCommand.CommandType.CLAIM,
                status=DeviceCommand.Status.PENDING,
                pairing_code__isnull=False,
            )
        )

        superseded_count = pending_claims.update(
            status=DeviceCommand.Status.SUPERSEDED,
            completed_at=now,
            error_message=(
                "Superseded because the device issued a new pairing code."
            ),
        )

        # Expire previous active, unused pairing codes.
        PairingCode.objects.filter(
            device=device,
            used_at__isnull=True,
            expires_at__gt=now,
        ).update(
            expires_at=now,
        )

        # Store the new pairing code.
        PairingCode.objects.create(
            code=code,
            device=device,
            issued_at=now,
            expires_at=now + timedelta(hours=24),
        )

        log.info(
            "Stored new pairing code for device %s; "
            "superseded %s pending CLAIM command(s)",
            device_id,
            superseded_count,
        )

def handle_command_acknowledgment(device_id: str, payload: bytes):
    """
    Process an ESP32 acknowledgment for any supported command.

    Lock order:
        Device -> PairingCode -> DeviceCommand

    Acknowledgments for superseded, completed, or timed-out
    commands are ignored.
    """

    # ---------------------------------------------------------
    # 1. Decode and validate acknowledgment
    # ---------------------------------------------------------

    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        log.warning(
            "Invalid acknowledgment JSON from device %s",
            device_id,
        )
        return

    if not isinstance(data, dict):
        log.warning(
            "Acknowledgment must be a JSON object: %s",
            device_id,
        )
        return

    try:
        command_id = uuid.UUID(str(data.get("command_id")))
    except (ValueError, TypeError, AttributeError):
        log.warning(
            "Invalid command_id from device %s",
            device_id,
        )
        return

    ack_command = data.get("command")
    ack_status = data.get("status")

    if ack_status not in ("SUCCESS", "FAILED"):
        log.warning(
            "Invalid acknowledgment status from %s",
            device_id,
        )
        return

    notification_chat_id = None
    notification_text = None

    # ---------------------------------------------------------
    # 2. Discover related IDs without acquiring locks
    # ---------------------------------------------------------

    command_info = (
        DeviceCommand.objects
        .filter(command_id=command_id)
        .values("device_id", "pairing_code_id")
        .first()
    )

    if command_info is None:
        log.warning(
            "Acknowledgment for unknown command %s from %s",
            command_id,
            device_id,
        )
        return

    # ---------------------------------------------------------
    # 3. Process acknowledgment inside one transaction
    # ---------------------------------------------------------

    with transaction.atomic():

        # Lock 1: Device
        locked_device = (
            Device.objects
            .select_for_update()
            .filter(pk=command_info["device_id"])
            .first()
        )

        if locked_device is None:
            log.warning(
                "Device for command %s no longer exists",
                command_id,
            )
            return

        # Verify the actual device that sent the acknowledgment.
        if locked_device.device_id != device_id:
            log.warning(
                "Device mismatch for acknowledgment command=%s device=%s",
                command_id,
                device_id,
            )
            return

        # Lock 2: PairingCode (CLAIM commands only)
        if command_info["pairing_code_id"] is not None:
            pairing_code = (
                PairingCode.objects
                .select_for_update()
                .filter(pk=command_info["pairing_code_id"])
                .first()
            )
        else:
            pairing_code = None

        # Lock 3: DeviceCommand
        command = (
            DeviceCommand.objects
            .select_related("requested_by")
            .filter(command_id=command_id)
            .first()
        )

        if command is None:
            log.warning(
                "Command %s disappeared while processing acknowledgment",
                command_id,
            )
            return

        # Recheck command type.
        if command.command != ack_command:
            log.warning(
                "Command type mismatch for acknowledgment %s",
                command_id,
            )
            return

        # Ignore superseded commands.
        if command.status == DeviceCommand.Status.SUPERSEDED:
            log.info(
                "Ignoring acknowledgment for superseded command %s",
                command_id,
            )
            return

        # Ignore duplicate or late acknowledgments.
        if command.status != DeviceCommand.Status.PENDING:
            log.info(
                "Ignoring duplicate/late acknowledgment %s",
                command_id,
            )
            return

        # -----------------------------------------------------
        # 4. Process acknowledgment result
        # -----------------------------------------------------

        now = timezone.now()

        command.acknowledgment = data
        notification_chat_id = command.notification_chat_id

        if ack_status == "FAILED":

            command.status = DeviceCommand.Status.FAILED
            command.error_message = str(
                data.get("message", "Device rejected command")
            )

            notification_text = (
                f"Device command {command.command} failed for "
                f"{device_id}: {command.error_message}"
            )

        else:

            if command.command == DeviceCommand.CommandType.CLAIM:

                account = command.requested_by

                # Validate CLAIM prerequisites.
                if pairing_code is None or account is None:
                    command.status = DeviceCommand.Status.FAILED
                    command.error_message = (
                        "CLAIM command is missing its pairing code or account."
                    )

                elif pairing_code.used_at is not None:
                    command.status = DeviceCommand.Status.FAILED
                    command.error_message = (
                        "Pairing code has already been used."
                    )

                elif pairing_code.expires_at <= now:
                    command.status = DeviceCommand.Status.FAILED
                    command.error_message = (
                        "Pairing code expired before acknowledgment."
                    )

                else:
                    # Verify that this is still the latest active code.
                    latest_active_code = (
                        PairingCode.objects
                        .filter(
                            device=locked_device,
                            used_at__isnull=True,
                            expires_at__gt=now,
                        )
                        .order_by("-issued_at", "-code")
                        .first()
                    )

                    if (
                        latest_active_code is None
                        or latest_active_code.pk != pairing_code.pk
                    ):
                        command.status = DeviceCommand.Status.FAILED
                        command.error_message = (
                            "Pairing code is no longer the latest active code."
                        )

                    elif locked_device.owner_id is not None:
                        command.status = DeviceCommand.Status.FAILED
                        command.error_message = (
                            "Device is already owned by another account."
                        )

                    else:
                        # Claim succeeded.
                        locked_device.owner = account
                        locked_device.claimed_at = now
                        locked_device.pending_unclaim = False

                        # Restore the device name supplied through Telegram.
                        requested_name = command.payload.get("device_name")

                        if requested_name:
                            locked_device.name = requested_name

                        locked_device.save(
                            update_fields=[
                                "owner",
                                "claimed_at",
                                "pending_unclaim",
                                "name",
                                "updated_at",
                            ]
                        )

                        pairing_code.used_at = now
                        pairing_code.used_by = account

                        pairing_code.save(
                            update_fields=[
                                "used_at",
                                "used_by",
                            ]
                        )

                        command.status = DeviceCommand.Status.SUCCEEDED

                        notification_text = (
                            f"Device {device_id} has been successfully linked."
                        )

            elif command.command == DeviceCommand.CommandType.UNCLAIM:

                account = command.requested_by

                if (
                    account is None
                    or locked_device.owner_id != account.pk
                ):
                    command.status = DeviceCommand.Status.FAILED
                    command.error_message = (
                        "Device ownership changed before UNCLAIM acknowledgment."
                    )

                else:
                    # Unclaim succeeded.
                    locked_device.owner = None
                    locked_device.claimed_at = None
                    locked_device.pending_unclaim = False
                    locked_device.unclaim_requested_at = None
                    locked_device.last_unclaim_nonce = None

                    locked_device.save(
                        update_fields=[
                            "owner",
                            "claimed_at",
                            "pending_unclaim",
                            "unclaim_requested_at",
                            "last_unclaim_nonce",
                            "updated_at",
                        ]
                    )

                    command.status = DeviceCommand.Status.SUCCEEDED

                    notification_text = (
                        f"Device {device_id} has been successfully removed."
                    )

            else:
                command.status = DeviceCommand.Status.FAILED
                command.error_message = (
                    f"Unsupported command type: {command.command}"
                )

        # -----------------------------------------------------
        # 5. Finalize command
        # -----------------------------------------------------

        if command.status == DeviceCommand.Status.FAILED:
            notification_text = (
                f"Device command {command.command} failed for "
                f"{device_id}: {command.error_message}"
            )

        command.completed_at = now

        command.save(
            update_fields=[
                "status",
                "acknowledgment",
                "error_message",
                "completed_at",
                "updated_at",
            ]
        )

    # ---------------------------------------------------------
    # 6. Notify Telegram after transaction commits
    # ---------------------------------------------------------

    if notification_chat_id and notification_text:
        try:
            telegram.send_message(
                notification_chat_id,
                notification_text,
            )
        except Exception:
            log.exception(
                "Failed to send command result notification for %s",
                command_id,
            )
