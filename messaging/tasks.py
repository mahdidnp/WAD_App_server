import logging
import requests
from celery import shared_task
from devices.models import Device, DeviceCommand
from django.utils import timezone
from users.models import Account, CaretakerAssignment
from .models import NotificationLog, TelegramAccount
from .providers import telegram as tg

from .recipients import (
    get_device_notification_accounts,
    get_telegram_accounts,
)

logger = logging.getLogger(__name__)

def _recipients_for_device(device):
    owner = device.owner
    if owner is None:
        return []
    assignments = CaretakerAssignment.objects.filter(end_user=owner)
    if not assignments.exists():
        return list(TelegramAccount.objects.filter(account=owner).values_list("account_id", "chat_id"))
    active = assignments.filter(caretaker__shift_active=True).select_related("caretaker")
    if active.exists():
        ids = [a.caretaker_id for a in active]
        return list(TelegramAccount.objects.filter(account_id__in=ids).values_list("account_id", "chat_id"))
    main_ids = list(Account.objects.filter(role=Account.Role.MAIN_USER).values_list("id", flat=True))
    return list(TelegramAccount.objects.filter(account_id__in=main_ids).values_list("account_id", "chat_id"))

@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def dispatch_device_notification_task(self, device_pk, payload):
    device = Device.objects.select_related("owner").filter(
        pk=device_pk,
        configured=True,
    ).first()

    if not device:
        logger.warning(
            "Notification for unknown/unconfigured device %s",
            device_pk,
        )
        return

    message = (
        "📡 WAD device notification\n"
        "Device: {}\n\n{}"
    ).format(
        device.name or device.device_id,
        _format_payload(payload),
    )

    wad_accounts = get_device_notification_accounts(device)
    telegram_accounts = get_telegram_accounts(wad_accounts)

    if not telegram_accounts.exists():
        NotificationLog.objects.create(
            device=device,
            body=message,
            status="dropped_no_chat",
        )
        return

    # One Celery task per Telegram account.
    for telegram_account in telegram_accounts:
        deliver_telegram_message_task.delay(
            telegram_account.account_id,
            device.pk,
            telegram_account.chat_id,
            message,
        )
        
@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def deliver_telegram_message_task(self, account_id, device_id, chat_id, message):
    account = Account.objects.filter(pk=account_id).first()
    device = Device.objects.filter(pk=device_id).first()
    log = NotificationLog.objects.create(account=account, device=device, chat_id=chat_id, body=message, status="queued")
    try:
        tg.send_message(chat_id, message)
        log.status = "sent"; log.sent_at = timezone.now(); log.save(update_fields=["status", "sent_at"])
    except tg.TelegramError as exc:
        log.error = str(exc); log.status = "blocked" if exc.blocked else "failed"; log.save(update_fields=["error", "status"])
        if exc.blocked:
            # Keep the recipient linked: account removal still requires Main Client approval.
            return
        if exc.rate_limited or exc.code >= 500:
            raise self.retry(exc=exc, countdown=exc.retry_after or 60)
    except requests.RequestException as exc:
        log.error = str(exc); log.status = "failed"; log.save(update_fields=["error", "status"])
        raise self.retry(exc=exc, countdown=60)

def _format_payload(payload):
    if isinstance(payload, dict):
        return "\n".join(f"{key}: {value}" for key, value in payload.items())
    return str(payload)

@shared_task
def notify_main_user_deactivation_task(caretaker_id, uncovered_end_user_ids):
    caretaker = Account.objects.select_related("user").filter(
        pk=caretaker_id,
        role=Account.Role.CARETAKER,
    ).first()
    if not caretaker:
        return

    caretaker_name = caretaker.full_name.strip() or caretaker.user.username
    text = (
        "⚠️ WAD caretaker shift deactivation blocked\n"
        f"Caretaker: {caretaker_name} (@{caretaker.user.username})\n"
        "Reason: No other active caretaker is currently covering one or more "
        "of this caretaker's assigned End Users.\n"
        "caretaker's shift remains active until coverage is available "
        "and the deactivation request is resolved."
    )

    main_ids = Account.objects.filter(
        role=Account.Role.MAIN_USER,
    ).values_list("id", flat=True)
    for account_id, chat_id in TelegramAccount.objects.filter(
        account_id__in=main_ids,
    ).values_list("account_id", "chat_id"):
        deliver_telegram_message_task.delay(
            account_id,
            None,
            chat_id,
            text,
        )


@shared_task
def notify_main_user_threshold_request_task(request_id):
    from devices.models import ThresholdChangeRequest

    threshold_request = (
        ThresholdChangeRequest.objects
        .select_related(
            "device",
            "requested_by",
            "requested_by__user",
        )
        .filter(pk=request_id)
        .first()
    )
    if not threshold_request:
        return

    device = threshold_request.device
    requester = threshold_request.requested_by
    requester_name = requester.full_name.strip() or requester.user.username
    role_label = requester.get_role_display()

    text = (
        "📏 WAD device threshold change request\n"
        f"Device: {device.name or device.device_id}\n"
        f"Device ID: {device.device_id}\n"
        f"Requested threshold: {threshold_request.requested_value} meters\n"
        f"Requested by: {requester_name} (@{requester.user.username})\n"
        f"Role: {role_label}\n"
        "Approval is still required in the WAD app for requested threshold to take place."
    )

    main_ids = Account.objects.filter(
        role=Account.Role.MAIN_USER,
    ).values_list("id", flat=True)
    for account_id, chat_id in TelegramAccount.objects.filter(
        account_id__in=main_ids,
    ).values_list("account_id", "chat_id"):
        deliver_telegram_message_task.delay(
            account_id,
            device.pk,
            chat_id,
            text,
        )

@shared_task
def deliver_device_command_task(command_id):
    """HTTP polling replaces MQTT publishing; this task expires stale commands only."""
    command = DeviceCommand.objects.filter(command_id=command_id, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED]).first()
    if command and command.expires_at <= timezone.now():
        command.status = DeviceCommand.Status.TIMED_OUT
        command.completed_at = timezone.now()
        command.save(update_fields=["status", "completed_at", "updated_at"])


@shared_task
def notify_main_user_login_failure_task(failure_id):
    from devices.models import DeviceLoginFailure
    failure = DeviceLoginFailure.objects.select_related("device").filter(pk=failure_id).first()
    if not failure:
        return
    message = (
        "⚠️ WAD device login failure\n"
        f"Device: {failure.device.name or failure.device.device_id}\n"
        f"Device ID: {failure.device.device_id}\n"
        f"Occurrences: {failure.occurrence_count}\n"
        f"Last failure: {failure.last_failed_at:%Y-%m-%d %H:%M:%S UTC}\n"
        "This is an informational incident; no approval is required."
    )
    main_ids = Account.objects.filter(role=Account.Role.MAIN_USER).values_list("id", flat=True)
    for account_id, chat_id in TelegramAccount.objects.filter(account_id__in=main_ids).values_list("account_id", "chat_id"):
        deliver_telegram_message_task.delay(account_id, failure.device.pk, chat_id, message)


@shared_task
def notify_main_user_reprovision_request_task(request_id):
    from devices.models import DeviceReprovisionRequest
    item = DeviceReprovisionRequest.objects.select_related("device", "requested_by", "requested_by__user").filter(pk=request_id).first()
    if not item:
        return
    message = (
        "🔐 WAD re-provisioning approval required\n"
        f"Device: {item.device.name or item.device.device_id}\n"
        f"Device ID: {item.device.device_id}\n"
        f"Requested by: {item.requested_by.user.username}\n"
        "The device is in configuration mode. Review the request in the WAD web app."
    )
    main_ids = Account.objects.filter(role=Account.Role.MAIN_USER).values_list("id", flat=True)
    for account_id, chat_id in TelegramAccount.objects.filter(account_id__in=main_ids).values_list("account_id", "chat_id"):
        deliver_telegram_message_task.delay(account_id, None, chat_id, message)