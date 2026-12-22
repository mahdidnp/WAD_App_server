
import hashlib
import hmac

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from devices.models import Device


class DevicePrincipal:
    is_authenticated = True
    is_anonymous = False

    def __init__(self, device):
        self.device = device

    @property
    def pk(self):
        return self.device.pk


class DeviceBearerAuthentication(BaseAuthentication):

    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")

        if not header.startswith("Bearer "):
            return None

        token = header.split(" ", 1)[1].strip()

        if not token:
            raise AuthenticationFailed("Device token is missing.")

        token_hash = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

        now = timezone.now()

        device = Device.objects.filter(
            access_token_hash=token_hash,
            token_expires_at__gt=now,
            configured=True,
            registration_status=Device.RegistrationStatus.APPROVED,
        ).first()

        if not device:
            raise AuthenticationFailed(
                "Invalid or expired device token."
            )

        device.last_seen_at = now
        device.save(update_fields=["last_seen_at", "updated_at"])

        return DevicePrincipal(device), None
