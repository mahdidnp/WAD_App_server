import json
import logging

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from devices.models import Account, Device, PairingCode
from .models import TelegramLinkToken
from .providers import telegram as tg

log = logging.getLogger(__name__)

ADD_KEYBOARD = {"keyboard": [["➕ Link Device"]], "resize_keyboard": True}


def _link_token(chat_id, token):
    """
    Link a Telegram chat to an existing Account
    using a one-time TelegramLinkToken.
    """

    try:
        with transaction.atomic():
            link_token = (
                TelegramLinkToken.objects
                .select_for_update()
                .filter(token=token)
                .first()
            )

            if not link_token:
                tg.send_message(
                    chat_id,
                    "❌ Invalid linking token. Generate a new link from your dashboard."
                )
                return

            if link_token.used_at is not None:
                tg.send_message(
                    chat_id,
                    "❌ This linking token has already been used."
                )
                return

            if link_token.expires_at <= timezone.now():
                tg.send_message(
                    chat_id,
                    "❌ This linking token has expired. Generate a new one."
                )
                return

            account = (
                Account.objects
                .select_for_update()
                .get(pk=link_token.account_id)
            )

            # Prevent another account from using an already-linked chat.
            existing = (
                Account.objects
                .filter(telegram_chat_id=chat_id)
                .exclude(pk=account.pk)
                .exists()
            )

            if existing:
                tg.send_message(
                    chat_id,
                    "❌ This Telegram account is already linked to another account."
                )
                return

            account.telegram_chat_id = chat_id
            account.save(update_fields=["telegram_chat_id"])

            link_token.used_at = timezone.now()
            link_token.save(update_fields=["used_at"])

            # Consume the one-time token.
            link_token.delete()

        tg.send_message(
            chat_id,
            "✅ Telegram successfully linked to your account!",
            reply_markup=ADD_KEYBOARD,
        )

    except Account.DoesNotExist:
        log.exception("Account missing during Telegram linking.")
        tg.send_message(
            chat_id,
            "❌ The associated application account no longer exists."
        )

    except Exception:
        log.exception("Telegram account linking failed.")
        tg.send_message(
            chat_id,
            "❌ Could not complete Telegram linking."
        )



def handle_update(update: dict):
    """Entry point. Called by runbot for every Telegram update."""
    msg = update.get("message")
    if not msg:
        return

    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    account = Account.objects.filter(telegram_chat_id=chat_id).first()

    # /start [payload]
    if text.startswith("/start"):
        payload = text[len("/start"):].strip()
        if payload.startswith("link_"):
            _link_token(chat_id, payload[5:])
        else:
            _start(chat_id, account)
        return

    if not account:
        tg.send_message(
            chat_id,
            "Link your web account first (dashboard → Link Telegram)."
        )
        return

    # Check whether the bot is waiting for a device name.
    pending_code = cache.get(f"pending_device_name:{chat_id}")

    if pending_code:
        if text in ("/cancel", "Cancel"):
            cache.delete(f"pending_device_name:{chat_id}")
            tg.send_message(chat_id, "Device linking cancelled.")
            return

        _complete_claim(account, chat_id, pending_code, text)
        return

    if text in ("/linkdevice", "/add", "➕ Link Device"):
        tg.send_message(
            chat_id,
            "Send the 8-digit code from your device's setup page."
        )
        return

    if len(text) == 8 and text.isdigit():
        _claim(account, chat_id, text)
        return

    tg.send_message(
        chat_id,
        "Send /linkdevice to link a device.",
        reply_markup=ADD_KEYBOARD
    )

    # tg.send_message(chat_id, "✅ Telegram linked. Tap Link Device.", reply_markup=ADD_KEYBOARD)

def _claim(account, chat_id, code):
    # Rate limit: 5 attempts per 10 minutes per Telegram chat.
    rk = f"rl:claim:{chat_id}"

    try:
        n = cache.incr(rk)
    except ValueError:
        cache.set(rk, 1, timeout=600)
        n = 1

    if n > 5:
        tg.send_message(
            chat_id,
            "Too many attempts. Try again in 10 minutes."
        )
        return

    # Temporarily save the pairing code.
    cache.set(
        f"pending_device_name:{chat_id}",
        code,
        timeout=600,
    )

    tg.send_message(
        chat_id,
        "What would you like to name this device?\n\n"
        "Send /cancel to cancel."
    )

def _complete_claim(account, chat_id, code, device_name):

    if not device_name or len(device_name) > 100:
        tg.send_message(
            chat_id,
            "Please enter a device name between 1 and 100 characters."
        )
        return

    try:
        from devices.command_service import request_claim

        command = request_claim(
            account,
            code,
            notification_chat_id=chat_id,
            device_name=device_name,
        )

        cache.delete(f"pending_device_name:{chat_id}")

    except ValueError as exc:
        tg.send_message(chat_id, f"❌ {exc}")
        cache.delete(f"pending_device_name:{chat_id}")
        return

    except Exception:
        log.exception(
            "Failed to create CLAIM command for code=%s",
            code,
        )
        tg.send_message(
            chat_id,
            "❌ Could not process the claim request."
        )
        cache.delete(f"pending_device_name:{chat_id}")
        return

    tg.send_message(
        chat_id,
        (
            f"Claim request sent for device: {device_name}.\n"
            "Waiting for the device to confirm. "
            "You will receive another message when the result is available."
        ),
    )