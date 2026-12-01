import logging

from celery import shared_task
from django.utils import timezone
from .models import NotificationLog
from .providers import telegram as tg

from django.db import transaction
from django.utils import timezone
from datetime import timedelta
import requests
from mqtt_client.handlers import format_telemetry_notification

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_telegram_task(self, device_id: str, payload: str):
    from devices.models import Device

    device = (
        Device.objects
        .select_related("owner")
        .filter(device_id=device_id)
        .first()
    )

    if not device:
        logger.warning("Unknown device: %s", device_id)
        return

    account = device.owner

    if not account or not account.telegram_chat_id:
        NotificationLog.objects.create(
            account=account,
            device=device,
            status="dropped_no_chat",
            body=payload,
        )
        return

    # message = f"📟 {device.name}\n{payload}"
    message = format_telemetry_notification(device, payload)
    
    nlog = NotificationLog.objects.create(
        account=account,
        device=device,
        chat_id=account.telegram_chat_id,
        body=message,
        status="queued",
    )

    try:
        tg.send_message(account.telegram_chat_id, message)

        nlog.status = "sent"
        nlog.sent_at = timezone.now()
        nlog.save(update_fields=["status", "sent_at"])

    except tg.TelegramError as exc:
        if exc.blocked:
            account.telegram_chat_id = None
            account.telegram_linked_at = None
            account.save(
                update_fields=["telegram_chat_id", "telegram_linked_at"]
            )

            nlog.status = "blocked"
            nlog.error = str(exc)
            nlog.save(update_fields=["status", "error"])
            return

        if exc.rate_limited or exc.code >= 500:
            nlog.status = "failed"
            nlog.error = str(exc)
            nlog.save(update_fields=["status", "error"])

            raise self.retry(
                exc=exc,
                countdown=exc.retry_after or 60,
            )

        nlog.status = "failed"
        nlog.error = str(exc)
        nlog.save(update_fields=["status", "error"])

    except requests.RequestException as exc:
        nlog.status = "failed"
        nlog.error = str(exc)
        nlog.save(update_fields=["status", "error"])

        raise self.retry(exc=exc, countdown=60)

def _format_telemetry(device, payload: dict) -> str:
    parts = [f"📟 *{device.device_id}*"]
    for k, v in payload.items():
        if k == "ts":
            continue
        parts.append(f"{k}: `{v}`")
    return "\n".join(parts)
    
@shared_task
def deliver_device_command_task(command_id):
    """
    Publish one pending command.

    Device and command locks remain held until MQTT publishing
    finishes, preventing pairing-code replacement during publishing.
    """
    from devices.models import Device, DeviceCommand
    from mqtt_client.commands import publish_device_command

    now = timezone.now()

    # Discover device ID without acquiring a row lock.
    device_id = (
        DeviceCommand.objects
        .filter(command_id=command_id)
        .values_list("device_id", flat=True)
        .first()
    )

    if device_id is None:
        return

    with transaction.atomic():

        # Lock order: Device -> DeviceCommand
        device = (
            Device.objects
            .select_for_update()
            .filter(pk=device_id)
            .first()
        )

        if device is None:
            return

        command = (
            DeviceCommand.objects
            .select_for_update()
            .select_related("device")
            .filter(command_id=command_id)
            .first()
        )

        if command is None:
            return

        if command.status != DeviceCommand.Status.PENDING:
            return

        if command.expires_at <= now:
            return

        # Prevent duplicate Celery jobs from publishing repeatedly
        # within the retry interval.
        if (
            command.last_sent_at is not None
            and command.last_sent_at > now - timedelta(seconds=30)
        ):
            return

        if command.attempts >= 3:
            return

        command.attempts += 1
        command.last_sent_at = now

        command.save(
            update_fields=[
                "attempts",
                "last_sent_at",
                "updated_at",
            ]
        )

        # IMPORTANT:
        # Publish before leaving transaction.atomic().
        # Device and command locks are still held here.
        try:
            publish_device_command(command)

        except Exception:
            logging.getLogger(__name__).exception(
                "Failed to publish command %s",
                command_id,
            )