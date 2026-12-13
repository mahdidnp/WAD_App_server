import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from devices.models import Account, Device

from django.contrib.auth import login
# from users.forms import SignupForm

LINK_COOLDOWN_SECONDS = 600

# log = logging.getLogger(__name__)
# def home(request):
#     return render(request, "home.html")


# def _human_duration(seconds: int) -> str:
#     seconds = int(max(0, seconds))
#     if seconds < 60:
#         return f"{seconds}s"
#     m = seconds // 60
#     if m < 60:
#         return f"{m}m"
#     return f"{m // 60}h {m % 60}m"


# def _link_context(account):
#     from messaging.models import TelegramAccount, TelegramAccountRequest
#     recipients = TelegramAccount.objects.filter(account=account)
#     pending = TelegramAccountRequest.objects.filter(account=account, status="PENDING")
#     return {"telegram_accounts": recipients, "telegram_linked": recipients.exists(), "telegram_requests": pending}


