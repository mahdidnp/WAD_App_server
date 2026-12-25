import hashlib
import hmac
import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.utils import timezone

from devices.models import Device, DeviceTelemetry, DeviceCommand


def _headers(scope):
    return {key.decode("latin1").lower(): value.decode("latin1") for key, value in scope.get("headers", [])}


class DeviceRegistrationConsumer(AsyncJsonWebsocketConsumer):
    """Initial registration, identification and administrator approval channel."""

    async def device_registration_approved(self, event):
        await self.send_json({
            "type": "registration_approved",
            "device_id": event["device_id"],
            "provisioning_token": event["provisioning_token"],
        })

    async def connect(self):
        headers = _headers(self.scope)
        supplied_key = headers.get("x-api-key", "")
        device_id = headers.get("x-device-id", "").strip().lower()
        expected_key = getattr(settings, "DEVICE_API_KEY", "")

        import re
        valid_device_id = bool(re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", device_id))
        if (not expected_key or not supplied_key or
                not hmac.compare_digest(supplied_key, expected_key) or
                not valid_device_id):
            await self.close(code=4401)
            return

        self.handshake_device_id = device_id
        await self.accept()

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict):
            await self.send_json({"type": "error", "code": "INVALID_MESSAGE", "message": "A JSON object is required."})
            return

        message_type = content.get("type")
        if message_type == "register":
            requested_device_id = content.get("device_id")
            device_type = content.get("device_type")
            firmware = content.get("firmware_version")
            if not isinstance(requested_device_id, str) or not requested_device_id.strip():
                await self.send_json({"type": "error", "code": "INVALID_DEVICE_ID", "message": "Device ID is required."})
                return
            if requested_device_id.strip().lower() != self.handshake_device_id:
                await self.send_json({"type": "error", "code": "DEVICE_ID_MISMATCH", "message": "Device ID does not match the authenticated connection."})
                return
            if device_type not in {"WAD_DEVICE_A", "WAD_DEVICE_B"}:
                await self.send_json({"type": "error", "code": "INVALID_DEVICE_TYPE", "message": "Unsupported device type."})
                return
            if not isinstance(firmware, str) or len(firmware) > 32:
                await self.send_json({"type": "error", "code": "INVALID_MESSAGE", "message": "Invalid firmware_version."})
                return
            result = await self.register_device(content)
            if not result:
                await self.send_json({
                    "type": "error",
                    "code": "REGISTRATION_REJECTED",
                    "message": "This device cannot currently register.",
                })
                return
            self.device_id, self.device_pk, registration_state, approval_token = result
            self.group_name = f"register_{self.device_pk}"
            await self.channel_layer.group_add(self.group_name, self.channel_name)
            if registration_state == "APPROVED":
                await self.send_json({
                    "type": "registration_approved",
                    "device_id": self.device_id,
                    "provisioning_token": approval_token,
                    "message": "Device registration approved",
                })
            else:
                await self.send_json({
                    "type": "registration_pending",
                    "device_id": self.device_id,
                    "status": "PENDING_APPROVAL",
                    "message": "Waiting for administrator approval",
                })
            return

        if message_type == "identify_ack":
            if not getattr(self, "device_pk", None):
                await self.send_json({"type": "error", "code": "REGISTRATION_REQUIRED", "message": "Register before acknowledging commands."})
                return
            result = await self.ack_identify(content)
            await self.send_json(result)
            return

        await self.send_json({"type": "error", "code": "INVALID_MESSAGE", "message": "Unsupported message type."})

    @database_sync_to_async
    def register_device(self, content):
        device_id = str(content.get("device_id", "")).strip().lower()
        device_type = str(content.get("device_type", "")).strip()
        firmware = str(content.get("firmware_version", "")).strip()
        if not device_id or device_id != self.handshake_device_id:
            return None
        # serial_number is intentionally never read or processed.
        import re
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", device_id):
            return None
        if device_type not in {"WAD_DEVICE_A", "WAD_DEVICE_B"} or len(firmware) > 32:
            return None
        now = timezone.now()
        device, created = Device.objects.get_or_create(
            mac_address=device_id,
            defaults={
                "device_id": device_id,
                "configured": False,
                "registration_status": Device.RegistrationStatus.PENDING,
                "workflow_status": Device.WorkflowStatus.PENDING_APPROVAL,
                "device_type": device_type,
                "firmware_version": firmware,
                "registered_at": now,
                "last_registration_at": now,
            },
        )
        if not created:
            if device.configured or device.registration_status == Device.RegistrationStatus.REVOKED:
                return None
            device.device_type = device_type
            device.firmware_version = firmware
            device.last_registration_at = now
            if (device.registration_status == Device.RegistrationStatus.APPROVED
                    and device.credentials_acknowledged_at is None
                    and device.provisioning_password_encrypted):
                # A reconnect after approval receives a fresh token for the
                # same retained credentials. The old token is invalidated.
                import secrets
                token = secrets.token_urlsafe(32)
                device.provisioning_token_hash = hashlib.sha256(token.encode()).hexdigest()
                from datetime import timedelta
                device.provisioning_token_expires_at = now + timedelta(hours=24)
                device.provisioning_expires_at = now + timedelta(hours=24)
                device.save(update_fields=[
                    "device_type", "firmware_version", "last_registration_at",
                    "provisioning_token_hash", "provisioning_token_expires_at",
                    "provisioning_expires_at", "updated_at",
                ])
                return device.device_id, device.pk, "APPROVED", token
            if device.registration_status != Device.RegistrationStatus.PENDING:
                return None
            device.save(update_fields=["device_type", "firmware_version", "last_registration_at", "updated_at"])
        return device.device_id, device.pk, "PENDING", None

    @database_sync_to_async
    def ack_identify(self, content):
        command_id = content.get("command_id")
        success = content.get("success")
        if not isinstance(success, bool) or not command_id:
            return {"type": "error", "code": "INVALID_ACK", "message": "command_id and boolean success are required."}
        command = DeviceCommand.objects.filter(
            command_id=command_id, device_id=self.device_pk,
            command=DeviceCommand.CommandType.IDENTIFY,
            status=DeviceCommand.Status.DELIVERED,
            expires_at__gt=timezone.now(),
        ).first()
        if not command:
            return {"type": "error", "code": "COMMAND_NOT_FOUND", "message": "No active IDENTIFY command was found."}
        command.status = DeviceCommand.Status.SUCCEEDED if success else DeviceCommand.Status.FAILED
        command.acknowledgment = content
        command.completed_at = timezone.now()
        command.save(update_fields=["status", "acknowledgment", "completed_at", "updated_at"])
        return {"type": "identify_acknowledged", "command_id": str(command.command_id), "success": success}

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def device_identify(self, event):
        await self.send_json({
            "type": "command", "command_id": event["command_id"],
            "command": "IDENTIFY", "payload": event.get("payload", {}),
            "expires_at": event.get("expires_at"),
        })

    async def registration_approved(self, event):
        await self.send_json({
            "type": "registration_approved",
            "device_id": event["device_id"],
            "provisioning_token": event["provisioning_token"],
            "message": "Device registration approved",
        })


class DeviceCommunicationConsumer(AsyncJsonWebsocketConsumer):
    """Authenticated device WebSocket; token recovery uses the HTTP API."""

    async def connect(self):
        headers = _headers(self.scope)
        authorization = headers.get("authorization", "")
        self.device_id = headers.get("x-device-id", "").strip().lower()
        token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        result = await self.get_device_token_state(token, self.device_id)
        if not result:
            await self.accept()
            await self.send_json({
                "error_code": "ACCESS_TOKEN_INVALID",
                "detail": "Access token is invalid for this device.",
            })
            await self.close(code=4403)
            return

        self.device, token_expired = result
        self.access_token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self.authenticated = not token_expired
        self.auth_failure_code = "ACCESS_TOKEN_EXPIRED" if token_expired else None
        self.group_name = f"comms_{self.device.pk}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        if token_expired:
            await self.send_json({
                "error_code": "ACCESS_TOKEN_EXPIRED",
                "detail": "Access token has expired. Refresh through POST /api/auth/refresh/.",
            })
            return
        await self.send_json({
            "type": "connection_established",
            "device_id": self.device.device_id,
            "status": "connected",
            "message": "Communication WebSocket established successfully",
        })

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        message_type = content.get("type")

        if message_type == "authenticate":
            token = content.get("access_token", "")
            state = await self.validate_reauthentication(token)
            if state == "expired":
                await self.send_json({
                    "error_code": "ACCESS_TOKEN_EXPIRED",
                    "detail": "Access token has expired.",
                })
            elif state != "valid":
                await self.send_json({
                    "error_code": "ACCESS_TOKEN_INVALID",
                    "detail": "Access token is invalid.",
                })
            else:
                self.access_token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                self.authenticated = True
                self.auth_failure_code = None
                await self.send_json({"type": "authentication_successful"})
            return

        if not getattr(self, "authenticated", False):
            code = getattr(self, "auth_failure_code", None) or "ACCESS_TOKEN_INVALID"
            await self.send_json({
                "error_code": code,
                "detail": "Authenticate with a valid access token before sending telemetry.",
            })
            return

        if message_type not in ("telemetry", "heartbeat"):
            await self.send_json({"error_code": "UNSUPPORTED_MESSAGE", "detail": "Unsupported message type."})
            return
        payload = content.get("payload", {})
        if not isinstance(payload, dict):
            await self.send_json({"error_code": "INVALID_TELEMETRY_PAYLOAD", "detail": "Telemetry payload must be a JSON object."})
            return

        token_state = await self.current_access_token_state()
        if token_state != "valid":
            self.authenticated = False
            self.auth_failure_code = (
                "ACCESS_TOKEN_EXPIRED" if token_state == "expired"
                else "ACCESS_TOKEN_INVALID"
            )
            await self.send_json({
                "error_code": self.auth_failure_code,
                "detail": (
                    "Access token has expired. Refresh through POST /api/auth/refresh/."
                    if token_state == "expired" else "Access token is no longer valid."
                ),
            })
            return
        await self.store_telemetry(payload)
        await self.send_json({"type": "telemetry_acknowledged"})

    async def device_command(self, event):
        await self.send_json({
            "type": "command", "command_id": event["command_id"],
            "command": event["command"], "payload": event.get("payload", {}),
            "expires_at": event.get("expires_at"),
        })

    @database_sync_to_async
    def get_device_token_state(self, token, device_id):
        if not token or not device_id:
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        device = Device.objects.filter(
            device_id=device_id, access_token_hash=digest, configured=True,
        ).first()
        if not device:
            return None
        expired = not device.token_expires_at or device.token_expires_at <= timezone.now()
        return device, expired

    @database_sync_to_async
    def validate_reauthentication(self, token):
        if not token:
            return "invalid"
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        device = Device.objects.filter(
            pk=self.device.pk, access_token_hash=digest, configured=True,
        ).first()
        if not device:
            return "invalid"
        if not device.token_expires_at or device.token_expires_at <= timezone.now():
            return "expired"
        self.device = device
        return "valid"

    @database_sync_to_async
    def current_access_token_state(self):
        self.device.refresh_from_db(
            fields=[
                "token_expires_at",
                "access_token_hash",
                "configured",
            ]
        )

        if (
            not self.device.configured
            or self.device.access_token_hash != self.access_token_hash
        ):
            return "invalid"

        if (
            not self.device.token_expires_at
            or self.device.token_expires_at <= timezone.now()
        ):
            return "expired"

        return "valid"

    @database_sync_to_async
    def store_telemetry(self, payload):
        DeviceTelemetry.objects.create(device=self.device, payload=payload)
        self.device.last_seen_at = timezone.now()
        self.device.save(update_fields=["last_seen_at", "updated_at"])
        from messaging.tasks import dispatch_device_notification_task
        dispatch_device_notification_task.delay(self.device.pk, payload)
