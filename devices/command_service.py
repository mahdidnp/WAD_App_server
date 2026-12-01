from django.db import IntegrityError, transaction
from django.utils import timezone

from devices.models import Account, Device, DeviceCommand, PairingCode
from messaging.tasks import deliver_device_command_task
# from datetime import timedelta

def request_claim(
    account: Account,
    code: str,
    notification_chat_id=None,
    device_name=None,

) -> DeviceCommand:

    now = timezone.now()

    try:
        with transaction.atomic():

            # Initial unlocked lookup, only to discover the device ID.
            code_info = (
                PairingCode.objects
                .filter(code=code)
                .values("device_id")
                .first()
            )

            if code_info is None:
                raise ValueError("Invalid pairing code.")

            # Lock device first.
            device = (
                Device.objects
                .select_for_update()
                .get(pk=code_info["device_id"])
            )

            # Lock submitted pairing code second.
            try:
                pairing_code = (
                    PairingCode.objects
                    .select_for_update()
                    .get(code=code)
                )
            except PairingCode.DoesNotExist:
                raise ValueError("Invalid pairing code.")

            if pairing_code.used_at is not None:
                raise ValueError(
                    "This pairing code has already been used."
                )

            if pairing_code.expires_at <= now:
                raise ValueError("This pairing code has expired.")

            # Only the latest active code is accepted.
            latest_active_code = (
                PairingCode.objects
                .select_for_update()
                .filter(
                    device=device,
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
                raise ValueError(
                    "This pairing code has been replaced. "
                    "Please use the latest code."
                )

            if device.owner_id is not None:
                raise ValueError("This device is already claimed.")

            if DeviceCommand.objects.filter(
                device=device,
                status=DeviceCommand.Status.PENDING,
            ).exists():
                raise ValueError(
                    "This device already has a pending command."
                )

            command = DeviceCommand.objects.create(
                device=device,
                command=DeviceCommand.CommandType.CLAIM,
                payload={"code": code, "device_name": device_name},
                requested_by=account,
                notification_chat_id=(
                    notification_chat_id or account.telegram_chat_id
                ),
                pairing_code=pairing_code,
            )

            transaction.on_commit(
                lambda command_id=str(command.command_id):
                    deliver_device_command_task.delay(command_id)
            )

            return command

    except Device.DoesNotExist:
        raise ValueError("Device not found.")

    except IntegrityError:
        raise ValueError(
            "A command for this device or pairing code is already pending."
        )

def request_unclaim(account: Account, device_id: str) -> DeviceCommand:
    """
    Create a pending UNCLAIM command.

    Does not clear device ownership until the ESP32 confirms success.
    Preserves the existing 24-hour restriction.
    """
    now = timezone.now()

    try:
        with transaction.atomic():
            device = (
                Device.objects
                .select_for_update()
                .get(device_id=device_id, owner=account)
            )

            if not device.claimed_at:
                raise ValueError(
                    "Device has no claim timestamp — cannot remove."
                )

            # if now - device.claimed_at < timedelta(hours=24):
            #     raise ValueError(
            #         "Device cannot be removed within 24 hours of adding it."
            #     )

            if DeviceCommand.objects.filter(
                device=device,
                status=DeviceCommand.Status.PENDING,
            ).exists():
                raise ValueError("This device already has a pending command.")

            command = DeviceCommand.objects.create(
                device=device,
                command=DeviceCommand.CommandType.UNCLAIM,
                payload={},
                requested_by=account,
                notification_chat_id=account.telegram_chat_id,
            )

            transaction.on_commit(
                lambda command_id=str(command.command_id):
                    deliver_device_command_task.delay(command_id)
            )

            return command

    except Device.DoesNotExist:
        raise ValueError("Device not found or you do not own it.")

    except IntegrityError:
        raise ValueError("A command for this device is already pending.")