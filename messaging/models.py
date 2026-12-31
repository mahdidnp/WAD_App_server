from django.db import models

class NotificationLog(models.Model):
    """
    Outbound Telegram audit trail. Not required for correctness —
    safe to prune (e.g. keep 30 days) if volume becomes an issue.
    """
    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("dropped_no_chat", "Dropped — no chat_id"),
        ("blocked", "Blocked by user"),
    ]

    account = models.ForeignKey(
        "users.Account",
        null=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    device = models.ForeignKey(
        "devices.Device",
        null=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
    )
    chat_id = models.BigIntegerField(null=True, blank=True)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="queued")
    error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notification_logs"
        indexes = [
            models.Index(fields=["account", "created_at"], name="nlog_acct_idx"),
            models.Index(fields=["status"], name="nlog_status_idx"),
        ]
class TelegramAccount(models.Model):
    account = models.ForeignKey("users.Account", on_delete=models.CASCADE, related_name="telegram_accounts")
    chat_id = models.BigIntegerField(unique=True)
    display_name = models.CharField(max_length=100, blank=True, default="")
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["linked_at"]

    def __str__(self):
        return f"{self.account_id}:{self.chat_id}"


class TelegramAccountRequest(models.Model):
    class Action(models.TextChoices):
        ADD = "ADD", "Add Telegram account"
        REMOVE = "REMOVE", "Remove Telegram account"
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        FULFILLED = "FULFILLED", "Fulfilled"

    account = models.ForeignKey("users.Account", on_delete=models.CASCADE, related_name="telegram_requests")
    action = models.CharField(max_length=8, choices=Action.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    telegram_account = models.ForeignKey(TelegramAccount, null=True, blank=True, on_delete=models.SET_NULL, related_name="removal_requests")
    display_name = models.CharField(max_length=100, blank=True, default="")
    link_token = models.CharField(max_length=64, blank=True, unique=True, null=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey("users.Account", null=True, blank=True, on_delete=models.SET_NULL, related_name="reviewed_telegram_requests")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    fulfilled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"], name="tg_req_status_idx")]

class TelegramLinkToken(models.Model):
    """One-time, short-lived Telegram linking token for Main User self-service."""
    account = models.ForeignKey("users.Account", on_delete=models.CASCADE, related_name="telegram_link_tokens")
    token = models.CharField(max_length=64, unique=True)
    display_name = models.CharField(max_length=100, blank=True, default="")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]