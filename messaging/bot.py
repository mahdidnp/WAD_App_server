import logging
from django.db import transaction, IntegrityError
from django.utils import timezone
from .models import TelegramAccount, TelegramAccountRequest, TelegramLinkToken
from .providers import telegram as tg

log = logging.getLogger(__name__)

def _link_approved_request(chat_id, token):
    message = None
    try:
        with transaction.atomic():
            req = TelegramAccountRequest.objects.select_for_update().filter(
                link_token=token,
                action=TelegramAccountRequest.Action.ADD,
                status=TelegramAccountRequest.Status.APPROVED,
                expires_at__gt=timezone.now(),
            ).first()
            standalone = None if req else TelegramLinkToken.objects.select_for_update().filter(
                token=token, expires_at__gt=timezone.now()
            ).first()

            if not req and not standalone:
                message = "This Telegram linking link is invalid, expired, or has already been used. Generate a new link from your WAD dashboard."
            elif TelegramAccount.objects.filter(chat_id=chat_id).exists():
                message = "This Telegram account is already linked to a WAD account."
            else:
                owner = req.account if req else standalone.account
                display_name = req.display_name if req else standalone.display_name
                TelegramAccount.objects.create(
                    account=owner,
                    chat_id=chat_id,
                    display_name=display_name,
                )
                if req:
                    req.status = TelegramAccountRequest.Status.FULFILLED
                    req.fulfilled_at = timezone.now()
                    req.link_token = None
                    req.expires_at = None
                    req.save(update_fields=["status", "fulfilled_at", "link_token", "expires_at"])
                else:
                    standalone.delete()
                message = "Telegram account successfully linked to your WAD account."
    except IntegrityError:
        message = "This Telegram account is already linked to a WAD account."

    tg.send_message(chat_id, message)

def handle_update(update: dict):
    message = update.get("message") or {}
    if not message:
        return
    chat_id = message.get("chat", {}).get("id")
    text = (message.get("text") or "").strip()
    if not chat_id:
        return
    if text.startswith("/start"):
        payload = text[len("/start"):].strip()
        if payload.startswith("link_"):
            _link_approved_request(chat_id, payload[5:])
        else:
            tg.send_message(chat_id, "WAD notifications bot. To link this Telegram account, submit an add-account request in your WAD dashboard and wait for Main Client approval.")
        return
    linked = TelegramAccount.objects.filter(chat_id=chat_id).exists()
    if linked:
        tg.send_message(chat_id, "This Telegram account is linked to WAD. Device notifications will be delivered according to caretaker assignments and active shifts.")
    else:
        tg.send_message(chat_id, "This Telegram account is not linked. Submit an add-account request in the WAD web application and wait for Main Client approval.")