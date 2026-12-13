from rest_framework.permissions import BasePermission
from users.models import Account

class IsMainClient(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and getattr(getattr(request.user, "account", None), "role", None) == Account.Role.MAIN_USER)

class IsApplicationUser(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and hasattr(request.user, "account"))
