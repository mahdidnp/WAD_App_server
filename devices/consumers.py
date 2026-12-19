# import hashlib
# from django.utils import timezone
# from channels.generic.websocket import AsyncJsonWebsocketConsumer
# from asgiref.sync import sync_to_async
# from devices.models import Device


# def _parse_query(query_string):
#     params = {}
#     for part in query_string.split("&"):
#         if "=" in part:
#             key, value = part.split("=", 1)
#             params[key] = value
#     return params


# class DeviceProvisioningConsumer(AsyncJsonWebsocketConsumer):
#     """
#     WebSocket used to deliver the generated device password (and identity)
#     to the device right after the Main User approves its registration.

#     The device connects with `?token=<provisioning_token>` obtained during
#     registration and waits in the device's provisioning group until the
#     Main User approves it.
#     """

#     async def connect(self):
#         params = _parse_query(self.scope["query_string"].decode("utf-8"))
#         token = params.get("token", "")

#         self.device = await sync_to_async(self._get_device)(token)
#         if not self.device:
#             await self.close(code=4001)
#             return

#         self.group_name = f"provision_{self.device.pk}"
#         await self.channel_layer.group_add(self.group_name, self.channel_name)
#         await self.accept()

#     async def disconnect(self, code):
#         if getattr(self, "group_name", None):
#             await self.channel_layer.group_discard(self.group_name, self.channel_name)

#     async def device_provision(self, event):
#         await self.send_json({
#             "type": "provision",
#             "device_id": event.get("device_id"),
#             "device_username": event.get("device_username"),
#             "password": event.get("password"),
#         })
#         await self.close()

#     @staticmethod
#     def _get_device(token):
#         if not token:
#             return None
#         return Device.objects.filter(
#             provisioning_token=token,
#             configured=False,
#         ).first()


# class DeviceCommunicationConsumer(AsyncJsonWebsocketConsumer):
#     """
#     Ongoing communication channel for a configured, authenticated device.

#     The device connects with `?token=<access_token>` obtained by logging in
#     with its username and password. This channel is separate from the
#     provisioning channel, which is terminated once credentials are delivered.
#     """

#     async def connect(self):
#         params = _parse_query(self.scope["query_string"].decode("utf-8"))
#         token = params.get("token", "")

#         self.device = await sync_to_async(self._get_device)(token)
#         if not self.device:
#             await self.close(code=4001)
#             return

#         self.group_name = f"comms_{self.device.pk}"
#         await self.channel_layer.group_add(self.group_name, self.channel_name)
#         await self.accept()
#         await self.send_json({
#             "type": "communication",
#             "status": "connected",
#             "device_id": self.device.device_id,
#         })

#     async def disconnect(self, code):
#         if getattr(self, "group_name", None):
#             await self.channel_layer.group_discard(self.group_name, self.channel_name)

#     async def receive_json(self, content, **kwargs):
#         await self.send_json({
#             "type": "ack",
#             "received": content,
#         })

#     @staticmethod
#     def _get_device(token):
#         if not token:
#             return None
#         digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
#         return Device.objects.filter(
#             access_token_hash=digest,
#             token_expires_at__gt=timezone.now(),
#         ).first()


import hashlib
from urllib.parse import parse_qs

from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async
from django.utils import timezone

from devices.models import Device, DeviceTelemetry


class DeviceProvisioningConsumer(AsyncJsonWebsocketConsumer):
    """
    One persistent WebSocket for:
      1. Receiving IDENTIFY commands before approval.
      2. Receiving credentials after approval.

    Authentication uses the temporary provisioning token.
    """

    async def connect(self):
        query = parse_qs(
            self.scope["query_string"].decode("utf-8")
        )
        token = query.get("token", [""])[0]

        self.device = await self.get_device(token)

        if not self.device:
            await self.close(code=4001)
            return

        self.group_name = f"provision_{self.device.pk}"

        await self.channel_layer.group_add(
            self.group_name,
            self.channel_name,
        )

        await self.accept()

        await self.send_json({
            "type": "provisioning_connected",
            "device_id": self.device.device_id,
            "status": self.device.workflow_status,
        })

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(
                self.group_name,
                self.channel_name,
            )

    async def device_identify(self, event):
        """
        Server -> device.
        The device must acknowledge IDENTIFY using the HTTP API.
        """

        await self.send_json({
            "type": "command",
            "command_id": event["command_id"],
            "command": "IDENTIFY",
            "payload": event.get("payload", {}),
            "expires_at": event.get("expires_at"),
        })

    async def device_provision(self, event):
        """
        Server -> device.
        Deliver credentials after Main User approval.
        """

        await self.send_json({
            "type": "provision",
            "device_id": event["device_id"],
            "device_username": event["device_username"],
            "password": event["password"],
        })

        # The device will now log in through the HTTP API.
        await self.close()

    @database_sync_to_async
    def get_device(self, token):
        if not token:
            return None

        digest = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

        return Device.objects.filter(
            provisioning_token_hash=digest,
            provisioning_token_expires_at__gt=timezone.now(),
            registration_status__in=[
                Device.RegistrationStatus.PENDING,
                Device.RegistrationStatus.APPROVED,
            ],
        ).first()


class DeviceCommunicationConsumer(AsyncJsonWebsocketConsumer):
    """
    Authenticated, ongoing device communication.

    Device -> server: telemetry.
    Server -> device: commands.
    """

    async def connect(self):
        query = parse_qs(
            self.scope["query_string"].decode("utf-8")
        )
        token = query.get("token", [""])[0]

        self.device = await self.get_device(token)

        if not self.device:
            await self.close(code=4001)
            return

        self.group_name = f"comms_{self.device.pk}"

        await self.channel_layer.group_add(
            self.group_name,
            self.channel_name,
        )

        await self.accept()

        await self.send_json({
            "type": "communication_connected",
            "device_id": self.device.device_id,
        })

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(
                self.group_name,
                self.channel_name,
            )

    async def receive_json(self, content, **kwargs):
        message_type = content.get("type")

        if message_type not in ("telemetry", "heartbeat"):
            await self.send_json({
                "type": "error",
                "detail": "Unsupported message type.",
            })
            return

        payload = content.get("payload", {})

        if not isinstance(payload, dict):
            await self.send_json({
                "type": "error",
                "detail": "Telemetry payload must be a JSON object.",
            })
            return

        await self.store_telemetry(payload)

    async def device_command(self, event):
        """
        Server -> device command delivery.
        No automatic command acknowledgement is generated here.
        """

        await self.send_json({
            "type": "command",
            "command_id": event["command_id"],
            "command": event["command"],
            "payload": event.get("payload", {}),
            "expires_at": event.get("expires_at"),
        })

    @database_sync_to_async
    def get_device(self, token):
        if not token:
            return None

        digest = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

        return Device.objects.filter(
            access_token_hash=digest,
            token_expires_at__gt=timezone.now(),
            configured=True,
        ).first()

    @database_sync_to_async
    def store_telemetry(self, payload):
        DeviceTelemetry.objects.create(
            device=self.device,
            payload=payload,
        )

        self.device.last_seen_at = timezone.now()
        self.device.save(
            update_fields=["last_seen_at", "updated_at"]
        )

        # Keep the existing notification workflow.
        from messaging.tasks import dispatch_device_notification_task

        dispatch_device_notification_task.delay(
            self.device.pk,
            payload,
        )
