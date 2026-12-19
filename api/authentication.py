from django.contrib.auth.hashers import check_password
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from devices.models import Device

def normalize_device_username(value):
    return str(value).replace(":", "").replace("-", "").strip().lower()

class DeviceCredentialAuthentication(BaseAuthentication):
    """HTTP Basic auth for ESP devices: username=device_id, password=provisioned secret."""
    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return None
        import base64
        try:
            raw = base64.b64decode(header.split(" ", 1)[1]).decode()
            device_username, secret = raw.rsplit(":", 1)
        except Exception:
            raise AuthenticationFailed("Invalid device credentials.")
        device = next((d for d in Device.objects.filter(configured=True).only("id", "device_id", "device_password_hash") if normalize_device_username(d.device_id) == normalize_device_username(device_username)), None)
        if not device or not device.device_password_hash or not check_password(secret, device.device_password_hash):
            raise AuthenticationFailed("Invalid device credentials.")
        device.last_seen_at = timezone.now()
        device.save(update_fields=["last_seen_at", "updated_at"])
        return (DevicePrincipal(device), None)

class DevicePrincipal:
    is_authenticated = True
    is_anonymous = False
    def __init__(self, device): self.device = device
    @property
    def pk(self): return self.device.pk
