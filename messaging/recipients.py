from django.db.models import Q

from users.models import Account, CaretakerAssignment
from messaging.models import TelegramAccount


def get_device_notification_accounts(device):
    """
    Return the WAD accounts that should receive telemetry
    notifications for a device.

    Rules:
    - No caretaker assignments: return the End User.
    - Caretaker assignments exist: return only caretakers
      who are active or pending deactivation.
    - Never return Main Users.
    """
    owner = device.owner

    if not owner or owner.role != Account.Role.END_USER:
        return Account.objects.none()

    assignments = CaretakerAssignment.objects.filter(
        end_user=owner,
    )

    if not assignments.exists():
        return Account.objects.filter(
            pk=owner.pk,
            role=Account.Role.END_USER,
        )

    caretaker_ids = assignments.values_list(
        "caretaker_id",
        flat=True,
    )

    return Account.objects.filter(
        pk__in=caretaker_ids,
        role=Account.Role.CARETAKER,
    ).filter(
        Q(shift_active=True) |
        Q(pending_deactivation=True)
    ).distinct()


def get_telegram_accounts(accounts):
    """
    Return all TelegramAccount records associated with
    the supplied WAD accounts.

    Returns TelegramAccount objects, not just chat IDs,
    so callers can also identify the owning WAD account.
    """
    return TelegramAccount.objects.filter(
        account__in=accounts,
    ).select_related("account").distinct()