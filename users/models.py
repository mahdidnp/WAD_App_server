
from django.conf import settings
from django.db import models
from django.db.models import Q

class Account(models.Model):
    """Application identity and WAD role, separate from Django Admin privileges."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="account",
    )

    class Role(models.TextChoices):
        MAIN_USER = "MAIN_USER", "Main User"
        CARETAKER = "CARETAKER", "Caretaker"
        END_USER = "END_USER", "End User"

    role = models.CharField(
        max_length=16,
        choices=Role.choices,
        default=Role.END_USER,
        db_index=True,
    )

    shift_active = models.BooleanField(default=False)
    pending_deactivation = models.BooleanField(default=False)

    full_name = models.CharField(max_length=200, blank=True)
    addresses = models.JSONField(default=list, blank=True)
    mobile_phone_numbers = models.JSONField(default=list, blank=True)
    email_addresses = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "accounts"

        constraints = [
            models.UniqueConstraint(
                fields=["role"],
                condition=Q(role="MAIN_USER"),
                name="only_one_main_user",
            ),
        ]

    def __str__(self):
        return f"Account<{self.user.username}>"

class CaretakerAssignment(models.Model):
    """A caretaker's responsibility for an End User and their devices."""

    caretaker = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="caretaker_assignments",
    )

    end_user = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="caretaker_assignments_received",
    )

    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("caretaker", "end_user"),
                name="uniq_caretaker_enduser",
            )
        ]
        indexes = [
            models.Index(
                fields=("end_user", "caretaker"),
                name="care_enduser_idx",
            )
        ]

    def __str__(self):
        return f"{self.caretaker} -> {self.end_user}"
