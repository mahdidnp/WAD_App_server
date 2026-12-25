import hashlib

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from devices.models import Device


def generate_device_username(mac_address):
    normalized_mac = (
        str(mac_address)
        .replace(":", "")
        .replace("-", "")
        .strip()
        .lower()
    )

    seed = f"wad-device-username:{normalized_mac}".encode("utf-8")
    random_part = hashlib.sha256(seed).hexdigest()[:20]

    return f"wad_{random_part}"

class DeviceCredentialAuthentication(BaseAuthentication):
    """Authenticate device HTTP API requests and distinguish token failures."""

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.lower().startswith("bearer "):
            raise AuthenticationFailed({
                "error_code": "ACCESS_TOKEN_REQUIRED",
                "detail": "A Bearer access token is required.",
            })

        raw_token = header.split(" ", 1)[1].strip()
        if not raw_token:
            raise AuthenticationFailed({
                "error_code": "ACCESS_TOKEN_INVALID",
                "detail": "Access token is invalid.",
            })

        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        device = Device.objects.filter(
            configured=True, access_token_hash=digest,
        ).first()
        if not device:
            raise AuthenticationFailed({
                "error_code": "ACCESS_TOKEN_INVALID",
                "detail": "Access token is invalid.",
            })
        if not device.token_expires_at or device.token_expires_at <= timezone.now():
            raise AuthenticationFailed({
                "error_code": "ACCESS_TOKEN_EXPIRED",
                "detail": "Access token has expired. Use the refresh-token API.",
            })

        device.last_seen_at = timezone.now()
        device.save(update_fields=["last_seen_at", "updated_at"])
        return DevicePrincipal(device), None


class DevicePrincipal:
    is_authenticated = True
    is_anonymous = False

    def __init__(self, device):
        self.device = device

    @property
    def pk(self):
        return self.device.pk