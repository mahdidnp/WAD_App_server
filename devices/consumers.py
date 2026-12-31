import hashlib
import hmac
import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.utils import timezone

from devices.models import Device, DeviceTelemetry, DeviceCommand, DeviceLoginFailure, DeviceProvisioningSession, DeviceReprovisionRequest
from rest_framework.authtoken.models import Token
from users.models import Account, CaretakerAssignment


def _headers(scope):
    return {key.decode("latin1").lower(): value.decode("latin1") for key, value in scope.get("headers", [])}


class DeviceRegistrationConsumer(AsyncJsonWebsocketConsumer):
    """Initial registration and physical re-provisioning channel."""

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
        api_key_matches = bool(
            expected_key and supplied_key and hmac.compare_digest(supplied_key, expected_key)
        )
        if not valid_device_id or not api_key_matches:
            await self.close(code=4401)
            return

        # The MAC/device ID identifies the device record. The shared API key
        # authorizes the device to enter the registration/provisioning channel.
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
            if registration_state == "REPROVISIONING_READY":
                self.provisioning_session_id = approval_token
                await self.send_json({
                    "type": "reprovisioning_ready",
                    "device_id": self.device_id,
                    "session_id": approval_token,
                    "status": "WAITING_FOR_END_USER_REQUEST",
                    "message": "Device is in configuration mode. Waiting for the assigned End User to request re-provisioning.",
                })
            elif registration_state == "APPROVED":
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
            if device.registration_status == Device.RegistrationStatus.REVOKED:
                return None
            if (device.registration_status == Device.RegistrationStatus.APPROVED
                    and device.provisioning_password_encrypted
                    and device.provisioning_credentials_acknowledged_at is None):
                import secrets
                token = secrets.token_urlsafe(32)
                device.provisioning_token_hash = hashlib.sha256(token.encode()).hexdigest()
                from datetime import timedelta
                device.provisioning_token_expires_at = now + timedelta(minutes=15)
                device.provisioning_expires_at = now + timedelta(minutes=15)
                device.save(update_fields=[
                    "device_type", "firmware_version", "last_registration_at",
                    "provisioning_token_hash", "provisioning_token_expires_at",
                    "provisioning_expires_at", "updated_at",
                ])
                return device.device_id, device.pk, "APPROVED", token
            active_failure = DeviceLoginFailure.objects.filter(
                device=device, status=DeviceLoginFailure.Status.OPEN
            ).first()
            assigned_to_end_user = bool(
                device.owner_id and device.owner.role == "END_USER"
            )
            if device.configured or (assigned_to_end_user and active_failure and device.credentials_acknowledged_at):
                if not active_failure or not assigned_to_end_user:
                    return None
                from datetime import timedelta
                now = timezone.now()
                DeviceReprovisionRequest.objects.filter(
                    session__device=device,
                    status=DeviceReprovisionRequest.Status.PENDING,
                ).update(status=DeviceReprovisionRequest.Status.EXPIRED)
                DeviceProvisioningSession.objects.filter(
                    device=device,
                    status__in=[DeviceProvisioningSession.Status.ACTIVE, DeviceProvisioningSession.Status.REQUESTED],
                ).update(status=DeviceProvisioningSession.Status.CANCELLED, channel_name="", updated_at=now)
                session = DeviceProvisioningSession.objects.create(
                    device=device,
                    channel_name=self.channel_name,
                    status=DeviceProvisioningSession.Status.ACTIVE,
                    expires_at=now + timedelta(minutes=15),
                )
                self.device_pk = device.pk
                self.provisioning_session_id = str(session.session_id)
                device.device_type = device_type
                device.firmware_version = firmware
                device.last_registration_at = now
                device.save(update_fields=["device_type", "firmware_version", "last_registration_at", "updated_at"])
                return device.device_id, device.pk, "REPROVISIONING_READY", str(session.session_id)
            device.device_type = device_type
            device.firmware_version = firmware
            device.last_registration_at = now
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
        session_id = getattr(self, "provisioning_session_id", None)
        if session_id:
            await self.expire_provisioning_session(session_id, self.channel_name)

    @database_sync_to_async
    def expire_provisioning_session(self, session_id, channel_name):
        DeviceProvisioningSession.objects.filter(
            session_id=session_id, channel_name=channel_name,
            status__in=[DeviceProvisioningSession.Status.ACTIVE, DeviceProvisioningSession.Status.REQUESTED],
        ).update(status=DeviceProvisioningSession.Status.EXPIRED, channel_name="")
        DeviceReprovisionRequest.objects.filter(
            session__session_id=session_id,
            status=DeviceReprovisionRequest.Status.PENDING,
        ).update(status=DeviceReprovisionRequest.Status.EXPIRED)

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

    async def device_reprovisioning_rejected(self, event):
        await self.send_json({
            "type": "reprovisioning_rejected",
            "device_id": event["device_id"],
            "message": "Re-provisioning was rejected by the Main User.",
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
        telemetry = await self.store_telemetry(payload)
        await self.channel_layer.group_send(
            f"device_location_{self.device.pk}",
            {"type": "telemetry.update", **telemetry},
        )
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
        record = DeviceTelemetry.from_payload(self.device, payload)
        self.device.last_seen_at = timezone.now()
        event = payload.get("event") if isinstance(payload, dict) else None
        update_fields = ["last_seen_at", "updated_at"]
        if event:
            self.device.last_event = event
            self.device.last_event_at = timezone.now()
            update_fields += ["last_event", "last_event_at"]
        self.device.save(update_fields=update_fields)
        from messaging.tasks import dispatch_device_notification_task
        dispatch_device_notification_task.delay(self.device.pk, payload)
        return {
            "device_id": self.device.device_id,
            "payload": record.payload,
            "latitude": record.latitude,
            "longitude": record.longitude,
            "fix": record.gps_fix,
            "battery": record.battery,
            "distance": record.distance,
            "rssi": record.rssi,
            "received_at": record.received_at.isoformat(),
        }

class DeviceLocationConsumer(AsyncJsonWebsocketConsumer):
    """Read-only location stream for an authenticated, authorized dashboard user."""

    async def connect(self):
        protocols = self.scope.get("subprotocols", [])
        token = next((value[5:] for value in protocols if value.startswith("auth.")), "")
        self.device_id = self.scope.get("url_route", {}).get("kwargs", {}).get("device_id", "")
        account_id = await self.authorize_location_access(token, self.device_id)
        if not account_id:
            await self.close(code=4403)
            return

        self.group_name = f"device_location_{self.device_pk}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept(subprotocol="wad-location")
        await self.send_json({"type": "location_stream_ready", "device_id": self.device_id})

    @database_sync_to_async
    def authorize_location_access(self, token, device_id):
        if not token or not device_id:
            return None
        user_token = Token.objects.select_related("user").filter(key=token, user__is_active=True).first()
        if not user_token:
            return None
        try:
            account = user_token.user.account
        except Account.DoesNotExist:
            return None
        device = Device.objects.filter(device_id=device_id, configured=True).select_related("owner").first()
        if not device:
            return None
        allowed = account.role == Account.Role.MAIN_USER
        if account.role == Account.Role.END_USER:
            allowed = device.owner_id == account.pk
        elif account.role == Account.Role.CARETAKER:
            allowed = CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists()
        if not allowed:
            return None
        self.device_pk = device.pk
        return account.pk

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def telemetry_update(self, event):
        """Forward the complete telemetry record to authorized dashboard clients."""
        await self.send_json({
            "type": "telemetry_update",
            "device_id": event.get("device_id"),
            "payload": event.get("payload", {}),
            "latitude": event.get("latitude"),
            "longitude": event.get("longitude"),
            "fix": event.get("fix"),
            "battery": event.get("battery"),
            "distance": event.get("distance"),
            "rssi": event.get("rssi"),
            "received_at": event.get("received_at"),
        })

    async def location_update(self, event):
        # Kept for compatibility with existing location-only senders.
        await self.send_json({
            "type": "location_update",
            "latitude": event.get("latitude"),
            "longitude": event.get("longitude"),
            "fix": event.get("fix"),
            "received_at": event.get("received_at"),
        })