from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.views.decorators.http import require_POST
from .models import TelegramAccountRequest


@login_required
@require_POST
def create_telegram_link(request):
    account = request.user.account
    if TelegramAccountRequest.objects.filter(
        account=account,
        action=TelegramAccountRequest.Action.ADD,
        status=TelegramAccountRequest.Status.PENDING,
    ).exists():
        messages.info(request, "A Telegram addition request is already pending.")
    else:
        TelegramAccountRequest.objects.create(
            account=account,
            action=TelegramAccountRequest.Action.ADD,
        )
        messages.success(request, "Telegram addition request sent for approval.")
    return redirect("dashboard")


@login_required
@require_POST
def unlink_telegram(request):
    account = request.user.account
    # Do not bind a Telegram account before approval. The requester selects
    # the account only after the Main User approves this REMOVE request.
    if TelegramAccountRequest.objects.filter(
        account=account,
        action=TelegramAccountRequest.Action.REMOVE,
        status=TelegramAccountRequest.Status.PENDING,
    ).exists():
        messages.info(request, "A Telegram removal request is already pending.")
    else:
        TelegramAccountRequest.objects.create(
            account=account,
            action=TelegramAccountRequest.Action.REMOVE,
        )
        messages.success(request, "Telegram removal request sent for approval.")
    return redirect("dashboard")