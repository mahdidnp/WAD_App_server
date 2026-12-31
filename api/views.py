import re
import secrets
import hashlib
import uuid
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password, check_password
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.http import FileResponse, Http404
from rest_framework.views import APIView
from rest_framework.authtoken.models import Token
from devices.models import Device, DeviceCommand, DeviceTelemetry, DeviceRefreshToken, ThresholdChangeRequest, VoiceRecording, DeviceLoginFailure, DeviceProvisioningSession, DeviceReprovisionRequest
from users.models import Account, CaretakerAssignment
from messaging.models import TelegramAccount, TelegramAccountRequest
from .authentication import DeviceCredentialAuthentication, generate_device_username
from .permissions import IsMainClient
from .serializers import DeviceSerializer, CommandSerializer, TelegramAccountSerializer, TelegramRequestSerializer
from django.db import IntegrityError
from django.shortcuts import render
from django.conf import settings

User = get_user_model()

def hash_device_token(token):
    return hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()


def send_device_event(group_name, event):
    channel_layer = get_channel_layer()

    async_to_sync(channel_layer.group_send)(
        group_name,
        event,
    )

def home(request):
    return render(request, "home.html")

def account_for(user):
    try: return user.account
    except Account.DoesNotExist: raise PermissionDenied("WAD account is not configured.")

def assigned_device_ids(caretaker):
    return Device.objects.filter(owner__caretaker_assignments_received__caretaker=caretaker).values_list("id", flat=True)

def can_control(account, device):
    if account.role == Account.Role.MAIN_USER: return True
    if device.owner_id is None: return False
    if account.role == Account.Role.CARETAKER:
        return account.shift_active and CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists()
    if account.role == Account.Role.END_USER and device.owner_id == account.id:
        return not CaretakerAssignment.objects.filter(end_user=account).exists()
    return False

class UserProfileView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request, account_id):
        requester = account_for(request.user)
        target = Account.objects.select_related("user").filter(pk=account_id).first()
        if not target: raise ValidationError("Account not found.")
        if requester.role != Account.Role.MAIN_USER and requester.pk != target.pk:
            raise PermissionDenied("Profile access denied.")
        return Response({"account_id": target.pk, "username": target.user.username, "full_name": target.full_name, "addresses": target.addresses, "mobile_phone_numbers": target.mobile_phone_numbers, "email_addresses": target.email_addresses})
    def patch(self, request, account_id):
        requester = account_for(request.user)
        if requester.role != Account.Role.MAIN_USER: raise PermissionDenied("Only Main Client can edit End User profile information.")
        target = Account.objects.filter(pk=account_id).first()
        if not target: raise ValidationError("Account not found.")
        for field in ("full_name", "addresses", "mobile_phone_numbers", "email_addresses"):
            if field not in request.data: continue
            value = request.data[field]
            if field == "full_name":
                if not isinstance(value, str) or len(value) > 200: raise ValidationError({field: "Must be a string up to 200 characters."})
            else:
                if not isinstance(value, list) or not all(isinstance(x, str) for x in value): raise ValidationError({field: "Must be a list of strings."})
            setattr(target, field, value)
        target.save(update_fields=["full_name", "addresses", "mobile_phone_numbers", "email_addresses", "updated_at"])
        return self.get(request, account_id)

class DeviceDetailAdminView(APIView):
    permission_classes = [IsMainClient]
    def patch(self, request, device_id):
        with transaction.atomic():
            device = Device.objects.select_for_update().filter(device_id=device_id).first()
            if not device: raise ValidationError("Device not found.")
            if "name" in request.data:
                name = str(request.data["name"]).strip()
                if not name: raise ValidationError("Device name cannot be empty.")
                device.name = name
            threshold_changed = False
            if "distance_threshold" in request.data:
                value = request.data["distance_threshold"]
                if not isinstance(value, int) or value <= 0:
                    raise ValidationError("distance_threshold must be a positive integer.")
                threshold_changed = value != device.distance_threshold
                if threshold_changed:
                    now = timezone.now()
                    DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__lte=now).update(status=DeviceCommand.Status.TIMED_OUT, completed_at=now)
                    if DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__gt=now).exists():
                        return Response({"detail": "A device command is already awaiting acknowledgement."}, status=409)
                    device.distance_threshold = value
            device.save(update_fields=["name", "distance_threshold", "updated_at"])
            if threshold_changed:
                DeviceCommand.objects.create(device=device, command=DeviceCommand.CommandType.SET_THRESHOLD, payload={"distance_threshold": device.distance_threshold}, requested_by=account_for(request.user))
        return Response(DeviceSerializer(device).data)


class DeviceApprovalView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        """
        Return only new device registrations awaiting initial approval.
        """
        devices = Device.objects.filter(
            registration_status=Device.RegistrationStatus.PENDING
        )

        return Response({
            "devices": [
                {
                    "device_id": device.device_id,
                    "mac_address": device.mac_address,
                    "name": device.name,
                    "reported_name": device.reported_name,
                    "firmware_version": device.firmware_version,
                    "registered_at": device.registered_at,
                    "registration_status": device.registration_status,
                    "workflow_status": device.workflow_status,
                    "configured": device.configured,
                    "request_type": "INITIAL_REGISTRATION",
                }
                for device in devices
            ]
        })

    def post(self, request, device_id):
        """
        Approve an initial device registration.
        """
        with transaction.atomic():
            device = (
                Device.objects
                .select_for_update()
                .filter(device_id=device_id)
                .first()
            )

            if not device:
                return Response(
                    {"detail": "Device not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            now = timezone.now()
            if device.configured:
                return Response({"detail": "Configured devices use the End User re-provisioning approval workflow."}, status=409)

            # The approval UI may assign a user-facing name different
            # from the name initially reported by the device. Keep the
            # original value in reported_name and persist the approved
            # value in name. If omitted, retain the current name.
            approved_name = request.data.get("name")
            if approved_name is not None:
                if not isinstance(approved_name, str) or not approved_name.strip():
                    raise ValidationError({
                        "name": "Device name must be a non-empty string."
                    })
                device.name = approved_name.strip()

            # ------------------------------------------
            # INITIAL REGISTRATION
            # ------------------------------------------
            if not device.configured:

                if not device.name.strip():
                    raise ValidationError({
                        "name": "The Main User must provide a device name when approving registration."
                    })

                if (
                    device.registration_status
                    != Device.RegistrationStatus.PENDING
                ):
                    return Response(
                        {
                            "detail": "Only pending registrations can be approved.",
                            "registration_status": device.registration_status,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                # Do not approve while IDENTIFY is still awaiting
                # acknowledgement.
                DeviceCommand.objects.filter(
                    device=device,
                    command=DeviceCommand.CommandType.IDENTIFY,
                    status__in=[
                        DeviceCommand.Status.PENDING,
                        DeviceCommand.Status.DELIVERED,
                    ],
                    expires_at__lte=now,
                ).update(
                    status=DeviceCommand.Status.TIMED_OUT,
                    completed_at=now,
                )

                identify_pending = DeviceCommand.objects.filter(
                    device=device,
                    command=DeviceCommand.CommandType.IDENTIFY,
                    status__in=[
                        DeviceCommand.Status.PENDING,
                        DeviceCommand.Status.DELIVERED,
                    ],
                    expires_at__gt=now,
                ).exists()

                if identify_pending:
                    return Response(
                        {
                            "detail": (
                                "An IDENTIFY command is still awaiting "
                                "acknowledgement. Wait for its result or expiry."
                            )
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                # Approve and issue a one-time provisioning token.
                # Credentials are generated once and retained encrypted until ACK.
                from cryptography.fernet import Fernet
                import base64

                password = secrets.token_urlsafe(32)
                password_hash = make_password(password)
                generated_username = generate_device_username(device.device_id)
                provisioning_token = secrets.token_urlsafe(32)
                encryption_material = (settings.DEVICE_CREDENTIAL_ENCRYPTION_KEY or settings.SECRET_KEY).encode()
                encryption_key = base64.urlsafe_b64encode(hashlib.sha256(encryption_material).digest())
                encrypted_password = Fernet(encryption_key).encrypt(password.encode()).decode()

                device.registration_status = Device.RegistrationStatus.APPROVED
                device.workflow_status = Device.WorkflowStatus.PROVISIONING
                device.approved_at = now
                device.approved_by = account_for(request.user)
                device.device_username = generated_username
                device.device_password_hash = password_hash
                device.credential_hash = password_hash
                device.configured = False
                device.credentials_created_at = now
                device.credentials_acknowledged_at = None
                device.provisioning_credentials_acknowledged_at = None
                device.pending_device_username = ""
                device.pending_device_password_hash = ""
                device.provisioning_token_hash = hash_device_token(provisioning_token)
                device.provisioning_token_expires_at = now + timedelta(hours=24)
                device.provisioning_expires_at = now + timedelta(hours=24)
                device.provisioning_password_encrypted = encrypted_password
                device.save(update_fields=[
                    "name", "registration_status", "workflow_status", "approved_at",
                    "approved_by", "device_username", "device_password_hash",
                    "credential_hash",
                    "configured", "credentials_created_at", "credentials_acknowledged_at",
                    "provisioning_credentials_acknowledged_at", "pending_device_username", "pending_device_password_hash",
                    "provisioning_token_hash", "provisioning_token_expires_at",
                    "provisioning_expires_at", "provisioning_password_encrypted", "updated_at",
                ])

                event = {
                    "type": "device.registration_approved",
                    "device_id": device.device_id,
                    "provisioning_token": provisioning_token,
                }
                transaction.on_commit(lambda: send_device_event(f"register_{device.pk}", event))

                return Response({
                    "detail": "Device approved. Provisioning token sent through registration WebSocket.",
                    "device_id": device.device_id,
                    "device_username": generated_username,
                    "workflow_status": device.workflow_status,
                })


            return Response({"detail": "Device is not awaiting initial registration approval."}, status=409)

class DeviceBootstrapRegistrationView(APIView):
    """Legacy HTTP registration endpoint intentionally disabled.

    Initial registration now occurs exclusively through /ws/device/register/.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        return Response({
            "detail": "Initial device registration must use the registration WebSocket.",
            "websocket": "/ws/device/register/",
        }, status=status.HTTP_410_GONE)


class DeviceProvisioningCredentialsView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, device_id):
        from cryptography.fernet import Fernet
        import base64
        supplied_device_id = request.headers.get("X-Device-ID", "").strip().lower()
        token = request.headers.get("X-Provisioning-Token", "")
        if not supplied_device_id or not token or supplied_device_id != device_id.lower():
            return Response({"detail": "Device ID and provisioning token are required."}, status=401)
        now = timezone.now()
        with transaction.atomic():
            device = Device.objects.select_for_update().filter(
                device_id=device_id.lower(),
                provisioning_token_hash=hash_device_token(token),
                provisioning_token_expires_at__gt=now,
                registration_status=Device.RegistrationStatus.APPROVED,
                provisioning_credentials_acknowledged_at__isnull=True,
            ).first()
            if not device:
                return Response({"detail": "Invalid, expired, or already acknowledged provisioning token."}, status=401)
            if not device.provisioning_password_encrypted:
                return Response({"detail": "Provisioning credentials are unavailable."}, status=409)
            encryption_material = (settings.DEVICE_CREDENTIAL_ENCRYPTION_KEY or settings.SECRET_KEY).encode()
            encryption_key = base64.urlsafe_b64encode(hashlib.sha256(encryption_material).digest())
            try:
                password = Fernet(encryption_key).decrypt(device.provisioning_password_encrypted.encode()).decode()
            except Exception:
                return Response({"detail": "Stored provisioning credentials could not be decrypted."}, status=500)
            return Response({
                "status": "success", "device_id": device.device_id,
                "username": device.pending_device_username or device.device_username,
                "password": password,
            })



class DeviceCredentialAcknowledgmentView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, device_id):
        supplied_device_id = request.headers.get("X-Device-ID", "").strip().lower()
        token = request.headers.get("X-Provisioning-Token", "")
        if not supplied_device_id or supplied_device_id != device_id.lower() or not token:
            return Response({"detail": "Device ID and provisioning token are required."}, status=401)
        body_device_id = request.data.get("device_id", "")
        if (not isinstance(body_device_id, str) or body_device_id.lower() != device_id.lower()
                or request.data.get("status") != "credentials_received"):
            raise ValidationError("Invalid credential acknowledgment.")
        now = timezone.now()
        with transaction.atomic():
            token_hash = hash_device_token(token)
            device = Device.objects.select_for_update().filter(
                device_id=device_id.lower(),
                registration_status=Device.RegistrationStatus.APPROVED,
            ).filter(
                Q(provisioning_token_hash=token_hash)
                | Q(provisioning_ack_token_hash=token_hash)
            ).first()
            if not device:
                return Response({"detail": "Invalid provisioning token."}, status=401)
            if device.provisioning_credentials_acknowledged_at is None:
                if not device.provisioning_token_expires_at or device.provisioning_token_expires_at <= now:
                    return Response({"detail": "Provisioning token expired."}, status=401)
                device.provisioning_credentials_acknowledged_at = now
                device.provisioning_ack_token_hash = device.provisioning_token_hash
                device.provisioning_token_hash = ""
                device.provisioning_token_expires_at = None
                device.provisioning_password_encrypted = ""
                device.save(update_fields=[
                    "provisioning_credentials_acknowledged_at", "provisioning_ack_token_hash",
                    "provisioning_token_hash", "provisioning_token_expires_at",
                    "provisioning_password_encrypted", "updated_at",
                ])
        return Response({"status": "success", "message": "Credential delivery acknowledged"})





class DeviceLoginFailureReportView(APIView):
    """Record an unauthenticated device login failure, identified by MAC and authorized by the shared device API key."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        supplied_key = request.headers.get("X-Device-API-Key", "")
        expected_key = getattr(settings, "DEVICE_API_KEY", "")
        if not expected_key or not supplied_key or not secrets.compare_digest(supplied_key, expected_key):
            return Response({"detail": "Invalid device API key."}, status=401)

        device_id = str(request.data.get("device_id", "")).strip().lower()
        username = str(request.data.get("username", "")).strip().lower()
        device = Device.objects.filter(
            device_id=device_id,
            owner__role=Account.Role.END_USER,
            registration_status=Device.RegistrationStatus.APPROVED,
            credentials_acknowledged_at__isnull=False,
        ).first()
        if not device:
            return Response({"status": "recorded", "message": "Login failure report received."}, status=202)
        if device:
            now = timezone.now()
            failure, created = DeviceLoginFailure.objects.get_or_create(
                device=device, status=DeviceLoginFailure.Status.OPEN,
                defaults={
                    "reported_username": username[:64],
                    "error_code": str(request.data.get("error_code", "LOGIN_INVALID_CREDENTIALS"))[:64],
                    "detail": "Device authentication failed.",
                    "first_failed_at": now,
                    "last_failed_at": now,
                },
            )
            if not created:
                failure.occurrence_count += 1
                failure.reported_username = username[:64]
                failure.error_code = str(request.data.get("error_code", "LOGIN_INVALID_CREDENTIALS"))[:64]
                failure.last_failed_at = now
                failure.save(update_fields=["occurrence_count", "reported_username", "error_code", "last_failed_at", "updated_at"])
            if created:
                from messaging.tasks import notify_main_user_login_failure_task
                transaction.on_commit(lambda: notify_main_user_login_failure_task.delay(failure.pk))
        # Keep a non-enumerating response for unknown device IDs.
        return Response({"status": "recorded", "message": "Login failure report received."}, status=202)


class EndUserLoginFailuresView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        account = account_for(request.user)
        if account.role != Account.Role.END_USER:
            raise PermissionDenied("Only the assigned End User can view these login failures.")
        failures = DeviceLoginFailure.objects.filter(
            device__owner=account, status=DeviceLoginFailure.Status.OPEN
        ).select_related("device")
        now = timezone.now()
        results = []
        for failure in failures:
            session = DeviceProvisioningSession.objects.filter(
                device=failure.device,
                status=DeviceProvisioningSession.Status.ACTIVE,
                channel_name__gt="",
                expires_at__gt=now,
            ).order_by("-connected_at").first()
            latest_request = DeviceReprovisionRequest.objects.filter(
                login_failure=failure,
            ).order_by("-requested_at").first()
            pending = bool(latest_request and latest_request.status == DeviceReprovisionRequest.Status.PENDING)
            results.append({
                "id": failure.pk,
                "device_id": failure.device.device_id,
                "device_name": failure.device.name,
                "error_code": failure.error_code,
                "occurrence_count": failure.occurrence_count,
                "last_failed_at": failure.last_failed_at,
                "configuration_mode": bool(session),
                "provisioning_session_id": str(session.session_id) if session else None,
                "request_pending": pending,
                "request_status": latest_request.status if latest_request else None,
            })
        return Response({"login_failures": results})


class EndUserReprovisionRequestView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        account = account_for(request.user)
        if account.role != Account.Role.END_USER:
            raise PermissionDenied("Only an End User can request re-provisioning.")
        session_id = request.data.get("session_id")
        now = timezone.now()
        with transaction.atomic():
            session = DeviceProvisioningSession.objects.select_for_update().select_related("device").filter(
                session_id=session_id,
                status=DeviceProvisioningSession.Status.ACTIVE,
                channel_name__gt="",
                expires_at__gt=now,
                device__owner=account,
                device__registration_status=Device.RegistrationStatus.APPROVED,
                device__credentials_acknowledged_at__isnull=False,
            ).first()
            if not session:
                raise ValidationError("The device is not currently connected in configuration mode, or it is not assigned to your account.")
            failure = DeviceLoginFailure.objects.filter(
                device=session.device, status=DeviceLoginFailure.Status.OPEN
            ).first()
            if not failure:
                raise ValidationError("There is no unresolved login failure for this device.")
            existing = DeviceReprovisionRequest.objects.filter(
                session=session,
                status=DeviceReprovisionRequest.Status.PENDING,
            ).first()
            if existing:
                return Response({"detail": "A re-provisioning request is already pending approval.", "request_id": existing.pk}, status=200)
            reprovision_request = DeviceReprovisionRequest.objects.create(
                login_failure=failure, session=session, device=session.device,
                requested_by=account, status=DeviceReprovisionRequest.Status.PENDING,
            )
            session.status = DeviceProvisioningSession.Status.REQUESTED
            session.save(update_fields=["status", "updated_at"])
        from messaging.tasks import notify_main_user_reprovision_request_task
        transaction.on_commit(lambda: notify_main_user_reprovision_request_task.delay(reprovision_request.pk))
        return Response({"detail": "Re-provisioning request sent to the Main User.", "request_id": reprovision_request.pk}, status=201)


class MainUserLoginFailuresView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        failures = DeviceLoginFailure.objects.filter(
            status=DeviceLoginFailure.Status.OPEN
        ).select_related("device", "device__owner", "device__owner__user")
        return Response({"login_failures": [{
            "id": item.pk, "device_id": item.device.device_id,
            "device_name": item.device.name,
            "end_user": item.device.owner.user.username if item.device.owner else None,
            "occurrence_count": item.occurrence_count,
            "error_code": item.error_code,
            "first_failed_at": item.first_failed_at,
            "last_failed_at": item.last_failed_at,
        } for item in failures]})


class MainUserReprovisionRequestsView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        requests_qs = DeviceReprovisionRequest.objects.filter(
            status=DeviceReprovisionRequest.Status.PENDING
        ).select_related("device", "requested_by", "requested_by__user", "login_failure", "session")
        return Response({"requests": [{
            "id": item.pk, "device_id": item.device.device_id,
            "device_name": item.device.name,
            "end_user": item.requested_by.user.username,
            "requested_at": item.requested_at,
            "session_id": str(item.session.session_id),
            "session_active": item.session.expires_at > timezone.now() and bool(item.session.channel_name),
            "failure_id": item.login_failure_id,
        } for item in requests_qs]})

    def post(self, request, request_id, action):
        if action not in {"approve", "reject"}:
            raise ValidationError("Action must be approve or reject.")
        from cryptography.fernet import Fernet
        import base64
        now = timezone.now()
        with transaction.atomic():
            item = DeviceReprovisionRequest.objects.select_for_update().select_related("device", "session", "login_failure").filter(pk=request_id).first()
            if not item or item.status != DeviceReprovisionRequest.Status.PENDING:
                return Response({"detail": "Pending re-provisioning request not found."}, status=404)
            if item.session.expires_at <= now:
                item.status = DeviceReprovisionRequest.Status.EXPIRED
                item.session.status = DeviceProvisioningSession.Status.EXPIRED
                item.session.save(update_fields=["status", "updated_at"])
                item.save(update_fields=["status"])
                return Response({"detail": "The device configuration session has expired. The End User must retry."}, status=409)
            if item.session.status != DeviceProvisioningSession.Status.REQUESTED:
                return Response({"detail": "This provisioning session is no longer awaiting approval."}, status=409)
            item.reviewed_by = account_for(request.user)
            item.reviewed_at = now
            if action == "reject":
                item.status = DeviceReprovisionRequest.Status.REJECTED
                item.session.status = DeviceProvisioningSession.Status.CANCELLED
                item.session.channel_name = ""
                item.session.save(update_fields=["status", "channel_name", "updated_at"])
                item.save(update_fields=["status", "reviewed_by", "reviewed_at"])
                event = {"type": "device.reprovisioning_rejected", "device_id": item.device.device_id}
                transaction.on_commit(lambda: send_device_event(f"register_{item.device.pk}", event))
                return Response({"detail": "Re-provisioning request rejected."})

            device = Device.objects.select_for_update().get(pk=item.device_id)
            if not item.session.channel_name:
                # Approval is persisted but cannot be delivered to a disconnected WebSocket.
                return Response({"detail": "The device has disconnected. Ask the End User to reconnect it in configuration mode and submit a new request."}, status=409)

            password = secrets.token_urlsafe(32)
            generated_username = generate_device_username(device.device_id)
            provisioning_token = secrets.token_urlsafe(32)
            encryption_material = (settings.DEVICE_CREDENTIAL_ENCRYPTION_KEY or settings.SECRET_KEY).encode()
            encryption_key = base64.urlsafe_b64encode(hashlib.sha256(encryption_material).digest())
            encrypted_password = Fernet(encryption_key).encrypt(password.encode()).decode()
            device.pending_device_username = generated_username
            device.pending_device_password_hash = make_password(password)
            device.workflow_status = Device.WorkflowStatus.PROVISIONING
            device.credentials_created_at = now
            device.provisioning_credentials_acknowledged_at = None
            device.provisioning_token_hash = hash_device_token(provisioning_token)
            device.provisioning_ack_token_hash = ""
            device.provisioning_token_expires_at = now + timedelta(minutes=15)
            device.provisioning_expires_at = now + timedelta(minutes=15)
            device.provisioning_password_encrypted = encrypted_password
            device.save(update_fields=[
                "pending_device_username", "pending_device_password_hash",
                "workflow_status", "credentials_created_at", "provisioning_credentials_acknowledged_at",
                "provisioning_token_hash", "provisioning_ack_token_hash", "provisioning_token_expires_at", "provisioning_expires_at",
                "provisioning_password_encrypted", "updated_at",
            ])
            item.status = DeviceReprovisionRequest.Status.APPROVED
            item.session.status = DeviceProvisioningSession.Status.APPROVED
            item.session.save(update_fields=["status", "updated_at"])
            item.save(update_fields=["status", "reviewed_by", "reviewed_at"])
            event = {"type": "device.registration_approved", "device_id": device.device_id, "provisioning_token": provisioning_token}
            transaction.on_commit(lambda: send_device_event(f"register_{device.pk}", event))
        return Response({"detail": "Re-provisioning approved. The server has started provisioning.", "device_id": device.device_id, "device_username": generated_username})


class DeviceRefreshTokenView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        refresh_token = request.data.get("refresh_token", "")
        if not refresh_token:
            return Response({
                "error_code": "REFRESH_TOKEN_INVALID",
                "detail": "Refresh token is required.",
            }, status=status.HTTP_400_BAD_REQUEST)

        now = timezone.now()
        digest = hash_device_token(refresh_token)
        with transaction.atomic():
            token_record = DeviceRefreshToken.objects.select_for_update().filter(
                token_hash=digest,
            ).select_related("device").first()
            if not token_record:
                return Response({
                    "error_code": "REFRESH_TOKEN_INVALID",
                    "detail": "Refresh token is invalid.",
                }, status=status.HTTP_401_UNAUTHORIZED)
            if token_record.revoked_at is not None:
                return Response({
                    "error_code": "REFRESH_TOKEN_REVOKED",
                    "detail": "Refresh token has been revoked. Login is required.",
                }, status=status.HTTP_401_UNAUTHORIZED)
            if token_record.expires_at <= now:
                return Response({
                    "error_code": "REFRESH_TOKEN_EXPIRED",
                    "detail": "Refresh token has expired. Login is required.",
                }, status=status.HTTP_401_UNAUTHORIZED)
            device = token_record.device
            if not device.configured or device.registration_status != Device.RegistrationStatus.APPROVED:
                return Response({
                    "error_code": "DEVICE_NOT_AUTHORIZED",
                    "detail": "Device is no longer authorized.",
                }, status=status.HTTP_403_FORBIDDEN)

            new_access = secrets.token_urlsafe(32)
            device.access_token_hash = hash_device_token(new_access)
            device.token_expires_at = now + timedelta(seconds=settings.DEVICE_ACCESS_TOKEN_LIFETIME)
            device.save(update_fields=["access_token_hash", "token_expires_at", "updated_at"])
            token_record.last_used_at = now
            token_record.save(update_fields=["last_used_at"])

        return Response({
            "status": "success", "access_token": new_access,
            "token_type": "Bearer", "expires_in": settings.DEVICE_ACCESS_TOKEN_LIFETIME,
        })


class DeviceRejectionView(APIView):
    permission_classes = [IsMainClient]

    def post(self, request, device_id):
        device = Device.objects.filter(device_id=device_id).first()
        if not device:
            raise ValidationError("Device not found.")
        if device.configured:
            raise ValidationError("Cannot reject a configured device.")

        device.registration_status = Device.RegistrationStatus.REVOKED
        device.workflow_status = Device.WorkflowStatus.PENDING_APPROVAL
        device.provisioning_token_hash = ""
        device.provisioning_ack_token_hash = ""
        device.provisioning_password_encrypted = ""
        device.pending_device_username = ""
        device.pending_device_password_hash = ""
        device.provisioning_credentials_acknowledged_at = None
        device.provisioning_token_expires_at = None
        device.provisioning_expires_at = None
        device.save(update_fields=[
            "registration_status",
            "workflow_status",
            "provisioning_token_hash",
            "provisioning_ack_token_hash",
            "provisioning_password_encrypted",
            "pending_device_username",
            "pending_device_password_hash",
            "provisioning_credentials_acknowledged_at",
            "provisioning_token_expires_at",
            "provisioning_expires_at",
            "updated_at",
        ])

        return Response({
            "detail": "Device registration rejected.",
            "device_id": device.device_id,
        })


class DeviceAssignmentView(APIView):
    permission_classes = [IsMainClient]
    def post(self, request, device_id):
        device = Device.objects.filter(device_id=device_id).first()
        if not device: raise ValidationError("Device not found.")
        if not device.configured:
            raise ValidationError("Configure the device before assigning it to an End User.")
        owner_id = request.data.get("end_user_id")
        owner = Account.objects.filter(pk=owner_id, role=Account.Role.END_USER).first() if owner_id else None
        if owner_id and not owner: raise ValidationError("A valid End User account is required.")
        device.owner = owner
        device.claimed_at = timezone.now() if owner else None
        device.save(update_fields=["owner", "claimed_at", "updated_at"])
        return Response(DeviceSerializer(device).data)

class DeviceListView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request):
        account = account_for(request.user)
        qs = Device.objects.select_related("owner", "owner__user")
        if account.role == Account.Role.END_USER: qs = qs.filter(owner=account)
        elif account.role == Account.Role.CARETAKER: qs = qs.filter(owner__caretaker_assignments_received__caretaker=account).distinct()
        return Response(DeviceSerializer(qs, many=True).data)

class CommandCreateView(APIView):
    permission_classes = [IsAuthenticated]
    
    def get(self, request, device_id):
        account = account_for(request.user)

        device = Device.objects.filter(
            device_id=device_id,
            configured=True,
        ).first()

        if not device:
            raise ValidationError("Configured device not found.")

        if account.role == Account.Role.END_USER:
            if device.owner_id != account.pk:
                raise PermissionDenied("Device access denied.")

        if account.role == Account.Role.CARETAKER:
            if not CaretakerAssignment.objects.filter(
                caretaker=account,
                end_user=device.owner,
            ).exists():
                raise PermissionDenied("Device access denied.")

        commands = DeviceCommand.objects.filter(
            device=device
        ).order_by("-created_at")[:100]

        return Response(
            CommandSerializer(commands, many=True).data
        )

    def post(self, request, device_id):
        account = account_for(request.user)

        command_type = request.data.get("command")
        payload = request.data.get("payload") or {}

        allowed = {
            value
            for value, label in DeviceCommand.CommandType.choices
        }

        if command_type not in allowed:
            raise ValidationError("Unsupported command.")

        device = Device.objects.filter(
            device_id=device_id
        ).first()

        if not device:
            raise ValidationError("Device not found.")

        is_identify = (
            command_type == DeviceCommand.CommandType.IDENTIFY
        )

        if not device.configured and not is_identify:
            raise ValidationError(
                "Only IDENTIFY is allowed before device approval."
            )

        if command_type in {
            DeviceCommand.CommandType.IDENTIFY,
            DeviceCommand.CommandType.CUSTOM,
        } and account.role != Account.Role.MAIN_USER:
            raise PermissionDenied(
                "Only the Main Client can send IDENTIFY or CUSTOM commands."
            )

        if not isinstance(payload, dict):
            raise ValidationError("payload must be a JSON object.")

        if not can_control(account, device):
            raise PermissionDenied(
                "You are not authorized to control this device."
            )

        if command_type == "SET_THRESHOLD":
            value = payload.get("distance_threshold")

            if not isinstance(value, int) or value <= 0:
                raise ValidationError(
                    "distance_threshold must be a positive integer."
                )

            if account.role in {
                Account.Role.END_USER,
                Account.Role.CARETAKER,
            }:
                # Keep one pending request per requester and device. A newer
                # value replaces that request instead of creating another row.
                with transaction.atomic():
                    locked_device = Device.objects.select_for_update().get(
                        pk=device.pk
                    )
                    pending_requests = ThresholdChangeRequest.objects.filter(
                        device=locked_device,
                        requested_by=account,
                        status=ThresholdChangeRequest.Status.PENDING,
                    ).order_by("-created_at", "-pk")
                    threshold_request = pending_requests.first()

                    if threshold_request:
                        threshold_request.requested_value = value
                        threshold_request.created_at = timezone.now()
                        threshold_request.save(
                            update_fields=["requested_value", "created_at"]
                        )
                        # Clean up any older duplicates created by earlier
                        # versions or rapid concurrent submissions.
                        pending_requests.exclude(pk=threshold_request.pk).delete()
                        detail = (
                            "Your pending threshold request has been updated. "
                            "The Main User will see the latest value."
                        )
                        from messaging.tasks import notify_main_user_threshold_request_task
                        transaction.on_commit(
                            lambda request_pk=threshold_request.pk: (
                                notify_main_user_threshold_request_task.delay(request_pk)
                            )
                        )
                    else:
                        threshold_request = ThresholdChangeRequest.objects.create(
                            device=locked_device,
                            requested_by=account,
                            requested_value=value,
                        )
                        from messaging.tasks import notify_main_user_threshold_request_task
                        transaction.on_commit(
                            lambda request_pk=threshold_request.pk: (
                                notify_main_user_threshold_request_task.delay(request_pk)
                            )
                        )
                        detail = (
                            "Threshold change request sent to the Main User "
                            "for approval. The device threshold will change "
                            "only after approval and device acknowledgement."
                        )

                return Response(
                    {
                        "detail": detail,
                        "status": "PENDING",
                        "request_id": threshold_request.pk,
                        "device_id": device.device_id,
                        "requested_value": value,
                    },
                    status=status.HTTP_202_ACCEPTED,
                )

            payload = {
                "distance_threshold": value,
            }

        now = timezone.now()

        DeviceCommand.objects.filter(
            device=device,
            status__in=[
                DeviceCommand.Status.PENDING,
                DeviceCommand.Status.DELIVERED,
            ],
            expires_at__lte=now,
        ).update(
            status=DeviceCommand.Status.TIMED_OUT,
            completed_at=now,
        )

        try:
            with transaction.atomic():
                command = DeviceCommand.objects.create(
                    device=device,
                    command=command_type,
                    payload=payload,
                    requested_by=account,
                )

                # The command is being pushed to the device.
                command.status = DeviceCommand.Status.DELIVERED
                command.attempts = 1
                command.last_sent_at = now

                command.save(update_fields=[
                    "status",
                    "attempts",
                    "last_sent_at",
                    "updated_at",
                ])

                if command_type == "SET_THRESHOLD":
                    device.distance_threshold = payload[
                        "distance_threshold"
                    ]
                    device.save(update_fields=[
                        "distance_threshold",
                        "updated_at",
                    ])

                if is_identify and not device.configured:
                    group_name = f"register_{device.pk}"
                    event_type = "device.identify"
                else:
                    group_name = f"comms_{device.pk}"
                    event_type = "device.command"

                event = {
                    "type": event_type,
                    "command_id": str(command.command_id),
                    "command": command.command,
                    "payload": command.payload,
                    "expires_at": command.expires_at.isoformat(),
                }

                transaction.on_commit(
                    lambda: send_device_event(
                        group_name,
                        event,
                    )
                )

        except IntegrityError:
            return Response(
                {
                    "detail": (
                        "This device already has an "
                        "unprocessed command."
                    )
                },
                status=409,
            )

        return Response(
            CommandSerializer(command).data,
            status=201,
        )


class PanicNotificationView(APIView):
    """Legacy panic-notification endpoint, subject to the same caretaker control rule."""
    permission_classes = [IsAuthenticated]

    def post(self, request, device_id):
        account = account_for(request.user)
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device:
            raise ValidationError("Configured device not found.")

        allowed = account.role == Account.Role.MAIN_USER
        if account.role == Account.Role.END_USER:
            allowed = (
                device.owner_id == account.pk
                and not CaretakerAssignment.objects.filter(end_user=account).exists()
            )
        elif account.role == Account.Role.CARETAKER:
            allowed = (
                account.shift_active
                and CaretakerAssignment.objects.filter(
                    caretaker=account, end_user=device.owner
                ).exists()
            )
        if not allowed:
            raise PermissionDenied(
                "You are not authorized to send a panic notification for this device."
            )

        payload = {
            "event": "silent_panic",
            "initiated_by": request.user.username,
            "device_id": device.device_id,
        }
        with transaction.atomic():
            telemetry = DeviceTelemetry.objects.create(device=device, payload=payload)
            device.last_seen_at = telemetry.received_at
            device.last_event = payload["event"]
            device.last_event_at = telemetry.received_at
            device.save(update_fields=[
                "last_seen_at", "last_event", "last_event_at", "updated_at"
            ])

            from messaging.tasks import dispatch_device_notification_task
            transaction.on_commit(
                lambda: dispatch_device_notification_task.delay(device.pk, payload)
            )
            telemetry_event = {
                "type": "telemetry.update",
                "device_id": device.device_id,
                "payload": telemetry.payload,
                "latitude": telemetry.latitude,
                "longitude": telemetry.longitude,
                "fix": telemetry.gps_fix,
                "battery": telemetry.battery,
                "distance": telemetry.distance,
                "rssi": telemetry.rssi,
                "received_at": telemetry.received_at.isoformat(),
            }
            transaction.on_commit(
                lambda: send_device_event(
                    f"device_location_{device.pk}", telemetry_event
                )
            )

        return Response({"accepted": True}, status=202)


class DeviceVoiceUploadView(APIView):
    authentication_classes = [DeviceCredentialAuthentication]
    permission_classes = [IsAuthenticated]
    def post(self, request):
        audio = request.FILES.get("audio")
        if not audio: raise ValidationError("Multipart field 'audio' is required.")
        if audio.size > 25 * 1024 * 1024:
            raise ValidationError("Audio file exceeds the 25 MB upload limit.")
        recorded_at = request.data.get("recorded_at")
        recording = VoiceRecording.objects.create(device=request.user.device, audio_file=audio, recorded_at=recorded_at or None)
        return Response({"id": recording.pk, "uploaded": True}, status=201)

class DeviceVoiceListView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request, device_id):
        account = account_for(request.user)
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device: raise ValidationError("Configured device not found.")
        if account.role == Account.Role.END_USER and device.owner_id != account.pk: raise PermissionDenied("Device access denied.")
        if account.role == Account.Role.CARETAKER and not CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists(): raise PermissionDenied("Device access denied.")
        rows = VoiceRecording.objects.filter(device=device)
        return Response([{"id": row.pk, "recorded_at": row.recorded_at, "uploaded_at": row.uploaded_at} for row in rows[:100]])

class VoiceDownloadView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request, recording_id):
        account = account_for(request.user)
        recording = VoiceRecording.objects.select_related("device", "device__owner").filter(pk=recording_id).first()
        if not recording: raise Http404
        device = recording.device
        allowed = account.role == Account.Role.MAIN_USER or (account.role == Account.Role.END_USER and device.owner_id == account.pk) or (account.role == Account.Role.CARETAKER and CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists())
        if not allowed: raise PermissionDenied("Recording access denied.")
        try: return FileResponse(recording.audio_file.open("rb"), as_attachment=True, filename=recording.audio_file.name.rsplit("/", 1)[-1])
        except FileNotFoundError: raise Http404

class DeviceTelemetryHistoryView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request, device_id):
        account = account_for(request.user)
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device: raise ValidationError("Configured device not found.")
        if account.role == Account.Role.END_USER and device.owner_id != account.pk: raise PermissionDenied("Device access denied.")
        if account.role == Account.Role.CARETAKER and not CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists(): raise PermissionDenied("Device access denied.")
        rows = DeviceTelemetry.objects.filter(device=device).order_by("-received_at")[:100]
        return Response([{
            "payload": row.payload, "received_at": row.received_at,
            "longitude": row.longitude, "latitude": row.latitude,
            "fix": row.gps_fix, "battery": row.battery,
            "distance": row.distance, "rssi": row.rssi,
        } for row in rows])

class DeviceTelemetryView(APIView):
    authentication_classes = [DeviceCredentialAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        device = request.user.device
        payload = request.data
        if not isinstance(payload, dict):
            raise ValidationError("Telemetry must be a JSON object.")

        with transaction.atomic():
            telemetry = DeviceTelemetry.from_payload(device, payload)
            device.last_seen_at = telemetry.received_at
            event = payload.get("event")
            update_fields = ["last_seen_at", "updated_at"]
            if event:
                device.last_event = event
                device.last_event_at = telemetry.received_at
                update_fields += ["last_event", "last_event_at"]
            device.save(update_fields=update_fields)

            # Resolve recipients at delivery time so shift changes are respected.
            from messaging.tasks import dispatch_device_notification_task
            transaction.on_commit(
                lambda: dispatch_device_notification_task.delay(device.pk, payload)
            )

            telemetry_event = {
                "type": "telemetry.update",
                "device_id": device.device_id,
                "payload": telemetry.payload,
                "latitude": telemetry.latitude,
                "longitude": telemetry.longitude,
                "fix": telemetry.gps_fix,
                "battery": telemetry.battery,
                "distance": telemetry.distance,
                "rssi": telemetry.rssi,
                "received_at": telemetry.received_at.isoformat(),
            }
            transaction.on_commit(
                lambda: send_device_event(
                    f"device_location_{device.pk}", telemetry_event
                )
            )

        return Response({"accepted": True}, status=202)


class DeviceCommandPollView(APIView):
    authentication_classes = [DeviceCredentialAuthentication]
    permission_classes = [IsAuthenticated]
    def get(self, request):
        device = request.user.device
        now = timezone.now()
        with transaction.atomic():
            DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__lte=now).update(status=DeviceCommand.Status.TIMED_OUT, completed_at=now)
            command = DeviceCommand.objects.select_for_update().filter(device=device, status=DeviceCommand.Status.DELIVERED, expires_at__gt=now).order_by("created_at").first()
            if command is None:
                command = DeviceCommand.objects.select_for_update().filter(device=device, status=DeviceCommand.Status.PENDING, expires_at__gt=now).order_by("created_at").first()
            if not command: return Response({"command": None})
            command.attempts += 1
            command.last_sent_at = now
            command.status = DeviceCommand.Status.DELIVERED
            command.save(update_fields=["attempts", "last_sent_at", "status", "updated_at"])
        return Response({"command_id": str(command.command_id), "command": command.command, "payload": command.payload})

class DeviceCommandAckView(APIView):
    authentication_classes = [DeviceCredentialAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request, command_id):
        device = request.user.device
        success = request.data.get("success")
        if not isinstance(success, bool):
            raise ValidationError("success must be a JSON boolean.")

        now = timezone.now()
        with transaction.atomic():
            command = DeviceCommand.objects.select_for_update().filter(
                command_id=command_id,
                device=device,
                status=DeviceCommand.Status.DELIVERED,
                expires_at__gt=now,
            ).first()
            if not command:
                raise ValidationError("Pending command not found or expired.")

            command.status = (
                DeviceCommand.Status.SUCCEEDED
                if success else DeviceCommand.Status.FAILED
            )
            command.acknowledgment = request.data
            command.error_message = str(request.data.get("error", ""))
            command.completed_at = now
            command.save(update_fields=[
                "status", "acknowledgment", "error_message",
                "completed_at", "updated_at",
            ])

        return Response({
            "acknowledged": True,
            "command_id": str(command.command_id),
            "command": command.command,
            "success": success,
            "status": command.status,
            "workflow_status": device.workflow_status,
        })


class CaretakerAssignmentsView(APIView):
    permission_classes = [IsMainClient]
    def post(self, request):
        caretaker = Account.objects.filter(pk=request.data.get("caretaker_id"), role=Account.Role.CARETAKER).first()
        end_user = Account.objects.filter(pk=request.data.get("end_user_id"), role=Account.Role.END_USER).first()
        if not caretaker or not end_user: raise ValidationError("Valid caretaker_id and end_user_id are required.")
        CaretakerAssignment.objects.get_or_create(caretaker=caretaker, end_user=end_user)
        return Response({"assigned": True}, status=201)
    def delete(self, request):
        deleted, _ = CaretakerAssignment.objects.filter(caretaker_id=request.data.get("caretaker_id"), end_user_id=request.data.get("end_user_id")).delete()
        return Response({"deleted": bool(deleted)})
    def get(self, request):
        assignments = (
            CaretakerAssignment.objects
            .select_related(
                "caretaker__user",
                "end_user__user",
            )
            .order_by("end_user_id")
        )

        return Response([
            {
                "caretaker_id": assignment.caretaker_id,
                "caretaker_username": assignment.caretaker.user.username,
                "end_user_id": assignment.end_user_id,
                "end_user_username": assignment.end_user.user.username,
            }
            for assignment in assignments
        ])

class PendingDeactivationView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        qs = Account.objects.filter(
            role=Account.Role.CARETAKER,
            pending_deactivation=True
        ).select_related("user")

        results = []

        for caretaker in qs:
            end_users = CaretakerAssignment.objects.filter(
                caretaker=caretaker
            ).select_related("end_user__user")

            results.append({
                "account_id": caretaker.pk,
                "username": caretaker.user.username,
                "assigned_end_users": [
                    assignment.end_user.user.username
                    for assignment in end_users
                ],
            })

        return Response(results)

    def post(self, request, caretaker_id):
        approve = request.data.get("approve")

        if not isinstance(approve, bool):
            raise ValidationError("approve must be a JSON boolean.")

        with transaction.atomic():
            caretaker = Account.objects.select_for_update().filter(
                pk=caretaker_id,
                role=Account.Role.CARETAKER,
                pending_deactivation=True
            ).first()

            if not caretaker:
                raise ValidationError(
                    "Pending deactivation request not found."
                )

            if approve:
                caretaker.shift_active = False

            caretaker.pending_deactivation = False

            caretaker.save(update_fields=[
                "shift_active",
                "pending_deactivation"
            ])

        return Response({
            "approved": approve,
            "shift_active": caretaker.shift_active,
            "pending_deactivation": False
        })

class CaretakerShiftView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request):
        account = account_for(request.user)
    
        if account.role != Account.Role.CARETAKER:
            raise PermissionDenied("Caretaker account required.")
    
        action = request.data.get("action")
    
        if action not in ("activate", "deactivate"):
            raise ValidationError("action must be activate or deactivate.")
    
        with transaction.atomic():
            account = Account.objects.select_for_update().get(pk=account.pk)
    
            if action == "deactivate" and not account.shift_active:
                raise ValidationError("Your caretaker shift is not active.")
    
            assigned_ids = set(
                CaretakerAssignment.objects.filter(
                    caretaker=account
                ).values_list("end_user_id", flat=True)
            )
    
            list(
                Account.objects.select_for_update()
                .filter(pk__in=assigned_ids)
                .order_by("pk")
            )
    
            if action == "activate":
                account.shift_active = True
                account.pending_deactivation = False
                account.save(update_fields=[
                    "shift_active", "pending_deactivation"
                ])
    
                pending = Account.objects.select_for_update().filter(
                    role=Account.Role.CARETAKER,
                    pending_deactivation=True
                ).exclude(pk=account.pk)
    
                for leaving in pending:
                    leaving_ids = set(
                        CaretakerAssignment.objects.filter(
                            caretaker=leaving
                        ).values_list("end_user_id", flat=True)
                    )
    
                    covered = set(
                        CaretakerAssignment.objects.filter(
                            end_user_id__in=leaving_ids,
                            caretaker__shift_active=True
                        ).exclude(
                            caretaker=leaving
                        ).values_list("end_user_id", flat=True)
                    )
    
                    if leaving_ids.issubset(covered):
                        leaving.shift_active = False
                        leaving.pending_deactivation = False
                        leaving.save(update_fields=[
                            "shift_active", "pending_deactivation"
                        ])
    
                return Response({"shift_active": True})
    
            other_active_ids = set(
                CaretakerAssignment.objects.filter(
                    end_user_id__in=assigned_ids,
                    caretaker__shift_active=True
                ).exclude(
                    caretaker=account
                ).values_list("end_user_id", flat=True)
            )
    
            uncovered = sorted(assigned_ids - other_active_ids)
    
            if not uncovered:
                account.shift_active = False
                account.pending_deactivation = False
                account.save(update_fields=[
                    "shift_active", "pending_deactivation"
                ])
    
                return Response({"deactivated": True})
    
            # Avoid creating duplicate notifications for an existing request.
            already_pending = account.pending_deactivation
    
            account.pending_deactivation = True
            account.save(update_fields=["pending_deactivation"])
    
        if not already_pending:
            from messaging.tasks import notify_main_user_deactivation_task
    
            notify_main_user_deactivation_task.delay(
                account.pk,
                uncovered
            )
    
        return Response({
            "deactivated": False,
            "pending": True,
            "shift_active": True,
            "pending_deactivation": True,
            "uncovered_end_user_ids": uncovered
        }, status=202)

class TelegramRequestView(APIView):
    """Telegram management for the authenticated WAD account.

    Main User keeps immediate self-service ADD/REMOVE behavior.
    Caretakers and End Users create approval requests; execution happens
    only after approval, through the dedicated request endpoints below.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        account = account_for(request.user)
        linked_accounts = TelegramAccount.objects.filter(account=account).order_by("linked_at")
        requests_qs = TelegramAccountRequest.objects.filter(account=account).select_related(
            "telegram_account", "reviewed_by"
        )
        now = timezone.now()
        bot_username = getattr(settings, "TELEGRAM_BOT_USERNAME", "")
        request_data = []

        for item in requests_qs:
            link_url = None
            if (
                item.action == TelegramAccountRequest.Action.ADD
                and item.status == TelegramAccountRequest.Status.APPROVED
                and item.link_token
                and item.expires_at
                and item.expires_at > now
                and bot_username
            ):
                link_url = f"https://t.me/{bot_username}?start=link_{item.link_token}"

            request_data.append({
                "id": item.id,
                "action": item.action,
                "status": item.status,
                "telegram_account": item.telegram_account_id,
                "created_at": item.created_at,
                "reviewed_at": item.reviewed_at,
                "fulfilled_at": item.fulfilled_at,
                "link_url": link_url,
                "expires_at": item.expires_at,
            })

        return Response({
            "linked_accounts": TelegramAccountSerializer(linked_accounts, many=True).data,
            "requests": request_data,
        })

    def post(self, request):
        account = account_for(request.user)
        action = str(request.data.get("action", "")).upper()
        telegram_account_id = request.data.get("telegram_account_id")

        if action not in (TelegramAccountRequest.Action.ADD, TelegramAccountRequest.Action.REMOVE):
            raise ValidationError("Action must be ADD or REMOVE.")

        is_main_user = account.role == Account.Role.MAIN_USER

        # Main User self-service removal remains immediate.
        if action == TelegramAccountRequest.Action.REMOVE and is_main_user:
            if not telegram_account_id:
                raise ValidationError({"telegram_account_id": "This field is required for Main User self-service removal."})
            telegram_account = TelegramAccount.objects.filter(pk=telegram_account_id, account=account).first()
            if not telegram_account:
                raise ValidationError({"telegram_account_id": "Telegram account not found."})
            telegram_account.delete()
            return Response({"detail": "Telegram account removed.", "action": "REMOVE", "completed": True})

        # Other roles must not choose an account until a REMOVE request is approved.
        if action == TelegramAccountRequest.Action.REMOVE and telegram_account_id:
            raise ValidationError("Do not select a Telegram account until the removal request has been approved.")

        # Main User self-service ADD creates an immediately usable 10-minute link.
        if action == TelegramAccountRequest.Action.ADD and is_main_user:
            if not getattr(settings, "TELEGRAM_BOT_USERNAME", "") or not getattr(settings, "TELEGRAM_BOT_TOKEN", ""):
                return Response({"detail": "Telegram bot username/token is not configured."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            now = timezone.now()
            token = secrets.token_urlsafe(32)
            telegram_request = TelegramAccountRequest.objects.create(
                account=account,
                action=TelegramAccountRequest.Action.ADD,
                status=TelegramAccountRequest.Status.APPROVED,
                link_token=token,
                expires_at=now + timedelta(minutes=10),
                reviewed_by=account,
                reviewed_at=now,
            )
            link_url = f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start=link_{token}"
            return Response({
                "detail": "Telegram linking link generated.",
                "action": "ADD",
                "completed": False,
                "request_id": telegram_request.pk,
                "link_url": link_url,
                "expires_at": telegram_request.expires_at,
            }, status=status.HTTP_201_CREATED)

        # Caretaker/End User requests are individual and do not execute here.
        if TelegramAccountRequest.objects.filter(
            account=account,
            action=action,
            status=TelegramAccountRequest.Status.PENDING,
        ).exists():
            return Response({"detail": f"A {action.lower()} request is already pending."}, status=status.HTTP_409_CONFLICT)

        telegram_request = TelegramAccountRequest.objects.create(account=account, action=action)
        return Response({
            "detail": "Your request has been sent to Main User for approval.",
            "request": TelegramRequestSerializer(telegram_request).data,
        }, status=status.HTTP_201_CREATED)


class TelegramGenerateLinkView(APIView):
    """Generate or regenerate a temporary link for an approved ADD request."""
    permission_classes = [IsAuthenticated]

    def post(self, request, request_id):
        account = account_for(request.user)
        if not getattr(settings, "TELEGRAM_BOT_USERNAME", "") or not getattr(settings, "TELEGRAM_BOT_TOKEN", ""):
            return Response({"detail": "Telegram bot username/token is not configured."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        with transaction.atomic():
            telegram_request = TelegramAccountRequest.objects.select_for_update().filter(
                pk=request_id, account=account
            ).first()
            if not telegram_request:
                return Response({"detail": "Telegram request not found."}, status=status.HTTP_404_NOT_FOUND)
            if telegram_request.action != TelegramAccountRequest.Action.ADD:
                raise ValidationError("A linking link can only be generated for an ADD request.")
            if telegram_request.status != TelegramAccountRequest.Status.APPROVED:
                return Response({"detail": "This ADD request must be approved and unused before generating a link."}, status=status.HTTP_409_CONFLICT)

            token = secrets.token_urlsafe(32)
            expires_at = timezone.now() + timedelta(minutes=10)
            telegram_request.link_token = token
            telegram_request.expires_at = expires_at
            telegram_request.save(update_fields=["link_token", "expires_at"])

        link_url = f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start=link_{token}"
        return Response({
            "detail": "Telegram linking link generated. It expires in 10 minutes.",
            "request_id": telegram_request.pk,
            "link_url": link_url,
            "expires_at": expires_at,
        })


class TelegramRemoveAccountView(APIView):
    """Fulfil one approved REMOVE request by removing one chosen linked account."""
    permission_classes = [IsAuthenticated]

    def post(self, request, request_id):
        account = account_for(request.user)
        telegram_account_id = request.data.get("telegram_account_id")
        if not telegram_account_id:
            raise ValidationError({"telegram_account_id": "Select a linked Telegram account to remove."})

        with transaction.atomic():
            telegram_request = TelegramAccountRequest.objects.select_for_update().filter(
                pk=request_id, account=account
            ).first()
            if not telegram_request:
                return Response({"detail": "Telegram request not found."}, status=status.HTTP_404_NOT_FOUND)
            if telegram_request.action != TelegramAccountRequest.Action.REMOVE:
                raise ValidationError("This is not a REMOVE request.")
            if telegram_request.status != TelegramAccountRequest.Status.APPROVED:
                return Response({"detail": "This REMOVE request must be approved and unused."}, status=status.HTTP_409_CONFLICT)

            telegram_account = TelegramAccount.objects.select_for_update().filter(
                pk=telegram_account_id, account=account
            ).first()
            if not telegram_account:
                return Response({"detail": "The selected Telegram account was not found or is not yours."}, status=status.HTTP_404_NOT_FOUND)

            telegram_account.delete()
            telegram_request.status = TelegramAccountRequest.Status.FULFILLED
            telegram_request.fulfilled_at = timezone.now()
            telegram_request.link_token = None
            telegram_request.expires_at = None
            telegram_request.save(update_fields=["status", "fulfilled_at", "link_token", "expires_at"])

        return Response({
            "detail": "Telegram account removed. This approval has been fulfilled and cannot be reused.",
            "request_id": telegram_request.pk,
            "status": telegram_request.status,
            "fulfilled_at": telegram_request.fulfilled_at,
        })


class TelegramApprovalView(APIView):
    """Main User reviews individual Telegram ADD and REMOVE requests."""
    permission_classes = [IsAuthenticated, IsMainClient]

    def get(self, request, request_id=None):
        requests_qs = TelegramAccountRequest.objects.filter(
            status=TelegramAccountRequest.Status.PENDING
        ).select_related("account__user", "telegram_account").order_by("created_at")

        data = [{
            "id": item.id,
            "username": item.account.user.username,
            "account_id": item.account_id,
            "full_name": getattr(item.account, "full_name", ""),
            "action": item.action,
            "status": item.status,
            "telegram_account_id": item.telegram_account_id,
            "created_at": item.created_at,
        } for item in requests_qs]
        return Response({"requests": data})

    def post(self, request, request_id=None):
        if request_id is None:
            raise ValidationError("Request ID is required.")
        decision = str(request.data.get("decision", "")).upper()
        if decision not in ("APPROVE", "REJECT"):
            raise ValidationError("decision must be APPROVE or REJECT.")

        with transaction.atomic():
            telegram_request = TelegramAccountRequest.objects.select_for_update().filter(
                pk=request_id, status=TelegramAccountRequest.Status.PENDING
            ).first()
            if not telegram_request:
                return Response({"detail": "Pending Telegram request not found."}, status=status.HTTP_404_NOT_FOUND)

            telegram_request.status = (
                TelegramAccountRequest.Status.APPROVED
                if decision == "APPROVE"
                else TelegramAccountRequest.Status.REJECTED
            )
            telegram_request.reviewed_by = account_for(request.user)
            telegram_request.reviewed_at = timezone.now()
            telegram_request.save(update_fields=["status", "reviewed_by", "reviewed_at"])

        if decision == "APPROVE":
            detail = "Telegram request approved. The requester can now complete the approved action."
        else:
            detail = "Telegram request rejected."
        return Response({
            "detail": detail,
            "request_id": telegram_request.pk,
            "status": telegram_request.status,
        })


class ThresholdApprovalView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        qs = ThresholdChangeRequest.objects.filter(
            status=ThresholdChangeRequest.Status.PENDING
        ).select_related("device", "requested_by__user").order_by(
            "-created_at", "-pk"
        )

        # Defensive deduplication for requests created before the upsert
        # behavior was introduced: one latest row per requester and device.
        latest_by_requester_device = {}
        for item in qs:
            key = (item.device_id, item.requested_by_id)
            latest_by_requester_device.setdefault(key, item)

        return Response([
            {
                "id": item.pk,
                "device_id": item.device.device_id,
                "device_name": item.device.name,
                "requested_by": item.requested_by.user.username,
                "requester_role": item.requested_by.role,
                "requested_value": item.requested_value,
                "created_at": item.created_at,
            }
            for item in latest_by_requester_device.values()
        ])

    def post(self, request, request_id):
        approve = request.data.get("approve")
        if not isinstance(approve, bool):
            raise ValidationError("approve must be a JSON boolean.")

        with transaction.atomic():
            obj = (
                ThresholdChangeRequest.objects.select_for_update()
                .select_related("device")
                .filter(
                    pk=request_id,
                    status=ThresholdChangeRequest.Status.PENDING,
                )
                .first()
            )
            if not obj:
                raise ValidationError("Pending threshold request not found.")

            device = Device.objects.select_for_update().get(pk=obj.device_id)
            command = None
            if approve:
                now = timezone.now()
                DeviceCommand.objects.filter(
                    device=device,
                    status__in=[
                        DeviceCommand.Status.PENDING,
                        DeviceCommand.Status.DELIVERED,
                    ],
                    expires_at__lte=now,
                ).update(
                    status=DeviceCommand.Status.TIMED_OUT,
                    completed_at=now,
                )
                if DeviceCommand.objects.filter(
                    device=device,
                    status__in=[
                        DeviceCommand.Status.PENDING,
                        DeviceCommand.Status.DELIVERED,
                    ],
                    expires_at__gt=now,
                ).exists():
                    return Response(
                        {"detail": "A device command is already awaiting acknowledgement."},
                        status=status.HTTP_409_CONFLICT,
                    )

            obj.status = (
                ThresholdChangeRequest.Status.APPROVED
                if approve else ThresholdChangeRequest.Status.REJECTED
            )
            obj.reviewed_by = account_for(request.user)
            obj.reviewed_at = timezone.now()
            obj.save(update_fields=["status", "reviewed_by", "reviewed_at"])

            if approve:
                command = DeviceCommand.objects.create(
                    device=device,
                    command=DeviceCommand.CommandType.SET_THRESHOLD,
                    payload={"distance_threshold": obj.requested_value},
                    requested_by=obj.reviewed_by,
                    status=DeviceCommand.Status.DELIVERED,
                    attempts=1,
                    last_sent_at=now,
                )
                device.distance_threshold = obj.requested_value
                device.save(update_fields=["distance_threshold", "updated_at"])

                event = {
                    "type": "device.command",
                    "command_id": str(command.command_id),
                    "command": command.command,
                    "payload": command.payload,
                    "expires_at": command.expires_at.isoformat(),
                }
                transaction.on_commit(
                    lambda: send_device_event(f"comms_{device.pk}", event)
                )

        return Response({
            "status": obj.status,
            "detail": (
                "Threshold approved and command sent to the device."
                if approve else "Threshold change request rejected."
            ),
        })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    a = account_for(request.user)
    return Response({"id": a.pk, "username": request.user.username, "role": a.role, "shift_active": a.shift_active})



class LoginTokenView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        from django.contrib.auth import authenticate

        username = request.data.get("username")
        password = request.data.get("password")

        if not username or not password:
            raise ValidationError(
                "Username and password are required."
            )

        user = authenticate(
            request,
            username=username,
            password=password,
        )

        if not user:
            return Response(
                {"detail": "Invalid username or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            account = user.account
        except Account.DoesNotExist:
            raise PermissionDenied(
                "WAD account is not configured."
            )

        token, _ = Token.objects.get_or_create(user=user)

        return Response({
            "token": token.key,
            "user": {
                "account_id": account.pk,
                "username": user.username,
                "role": account.role,
                "shift_active": account.shift_active,
            },
        })


class MainClientUsersView(APIView):
    permission_classes = [IsMainClient]

    def get(self, request):
        qs = (
            Account.objects
            .filter(
                role__in=[
                    Account.Role.END_USER,
                    Account.Role.CARETAKER,
                ]
            )
            .select_related("user")
            .order_by("id")
        )

        return Response([
            {
                "account_id": account.pk,
                "username": account.user.username,
                "email": account.user.email,
                "role": account.role,
                "shift_active": account.shift_active,
                "pending_deactivation": account.pending_deactivation,
            }
            for account in qs
        ])



class SignupView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        username = request.data.get("username")
        password = request.data.get("password")
        email = request.data.get("email", "")
        full_name = request.data.get("full_name", "")
        role = request.data.get("role")

        if not isinstance(username, str) or not username.strip():
            raise ValidationError({
                "username": "Username is required."
            })

        if not isinstance(password, str) or not password:
            raise ValidationError({
                "password": "Password is required."
            })

        if not isinstance(email, str):
            raise ValidationError({
                "email": "Email must be a string."
            })

        if not isinstance(full_name, str):
            raise ValidationError({
                "full_name": "Full name must be a string."
            })

        username = username.strip()
        email = email.strip()
        full_name = full_name.strip()

        if role not in (
            Account.Role.END_USER,
            Account.Role.CARETAKER,
        ):
            raise ValidationError({
                "role": "You can only register as an End User or Caretaker."
            })

        if User.objects.filter(username=username).exists():
            raise ValidationError({
                "username": "This username is already taken."
            })

        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError

        try:
            validate_password(password)
        except DjangoValidationError as exc:
            raise ValidationError({
                "password": list(exc.messages)
            })

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                )

                account = Account.objects.create(
                    user=user,
                    role=role,
                    full_name=full_name,
                )

                token, _ = Token.objects.get_or_create(user=user)

        except IntegrityError:
            raise ValidationError({
                "username": "This username is already taken."
            })

        return Response(
            {
                "token": token.key,
                "user": {
                    "account_id": account.pk,
                    "username": user.username,
                    "email": user.email,
                    "full_name": account.full_name,
                    "role": account.role,
                    "shift_active": account.shift_active,
                },
            },
            status=status.HTTP_201_CREATED,
        )

class CaretakerDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        account = account_for(request.user)

        if account.role != Account.Role.CARETAKER:
            raise PermissionDenied("Caretaker account required.")

        assignments = (
            CaretakerAssignment.objects
            .filter(caretaker=account)
            .select_related("end_user__user")
            .order_by("end_user_id")
        )

        end_users = [assignment.end_user for assignment in assignments]

        devices_by_owner = {
            end_user.pk: []
            for end_user in end_users
        }

        if end_users:
            devices = (
                Device.objects
                .filter(owner__in=end_users)
                .select_related("owner__user")
                .order_by("id")
            )

            for device in devices:
                devices_by_owner[device.owner_id].append(device)

        result = []

        for end_user in end_users:
            result.append({
                "account_id": end_user.pk,
                "username": end_user.user.username,
                "full_name": end_user.full_name,
                "devices": DeviceSerializer(
                    devices_by_owner[end_user.pk],
                    many=True
                ).data,
            })

        return Response({
            "caretaker": {
                "account_id": account.pk,
                "username": request.user.username,
                "shift_active": account.shift_active,
                "pending_deactivation": account.pending_deactivation,
            },
            "end_users": result,
        })


class DeviceLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        username = str(
            request.data.get("username", "")
        ).strip().lower()

        password = request.data.get("password", "")

        if not username or not password:
            return Response({
                "error_code": "LOGIN_CREDENTIALS_REQUIRED",
                "detail": "Username and password are required.",
            }, status=status.HTTP_400_BAD_REQUEST)

        device = Device.objects.filter(
            Q(device_username=username) | Q(pending_device_username=username),
            registration_status=Device.RegistrationStatus.APPROVED,
        ).first()

        if not device:
            return Response({
                "error_code": "LOGIN_INVALID_CREDENTIALS",
                "detail": "Username or password is incorrect, or the device is not approved.",
            }, status=status.HTTP_401_UNAUTHORIZED)

        pending_credentials_match = bool(
            device.pending_device_username
            and username == device.pending_device_username
            and device.provisioning_credentials_acknowledged_at is not None
            and device.pending_device_password_hash
            and check_password(password, device.pending_device_password_hash)
        )
        active_password_hash = device.device_password_hash or device.credential_hash
        active_credentials_match = bool(
            username == device.device_username
            and (device.credentials_acknowledged_at is not None
                 or device.provisioning_credentials_acknowledged_at is not None)
            and active_password_hash
            and check_password(password, active_password_hash)
        )
        using_pending_credentials = pending_credentials_match
        if not pending_credentials_match and not active_credentials_match:
            return Response({
                "error_code": "LOGIN_INVALID_CREDENTIALS",
                "detail": "Username or password is incorrect, or the device is not approved.",
            }, status=status.HTTP_401_UNAUTHORIZED)

        now = timezone.now()

        access_token = secrets.token_urlsafe(32)
        refresh_token = secrets.token_urlsafe(48)

        access_expires_at = now + timedelta(
            seconds=settings.DEVICE_ACCESS_TOKEN_LIFETIME
        )

        refresh_expires_at = now + timedelta(
            seconds=settings.DEVICE_REFRESH_TOKEN_LIFETIME
        )

        with transaction.atomic():
            DeviceRefreshToken.objects.filter(
                device=device, revoked_at__isnull=True,
            ).update(revoked_at=now)

            if using_pending_credentials:
                device.device_username = device.pending_device_username
                device.device_password_hash = device.pending_device_password_hash
                device.credential_hash = device.pending_device_password_hash
                device.pending_device_username = ""
                device.pending_device_password_hash = ""
                device.credentials_acknowledged_at = now
            elif device.pending_device_username:
                # The still-valid old credentials succeeded before the device used
                # the staged bundle; cancel that unused staged provisioning.
                device.pending_device_username = ""
                device.pending_device_password_hash = ""
                device.provisioning_password_encrypted = ""
                device.provisioning_token_hash = ""
                device.provisioning_ack_token_hash = ""
                device.provisioning_token_expires_at = None
                device.provisioning_expires_at = None
                device.provisioning_credentials_acknowledged_at = None
                DeviceReprovisionRequest.objects.filter(
                    device=device, status=DeviceReprovisionRequest.Status.APPROVED,
                ).update(status=DeviceReprovisionRequest.Status.COMPLETED, completed_at=now)
                DeviceProvisioningSession.objects.filter(
                    device=device, status=DeviceProvisioningSession.Status.APPROVED,
                ).update(status=DeviceProvisioningSession.Status.COMPLETED, channel_name="")
            elif device.credentials_acknowledged_at is None:
                # Initial registration: first successful login activates the credentials.
                device.credentials_acknowledged_at = now

            if using_pending_credentials or device.credentials_acknowledged_at is not None:
                device.provisioning_token_hash = ""
                device.provisioning_ack_token_hash = ""
                device.provisioning_token_expires_at = None
                device.provisioning_expires_at = None
                device.provisioning_credentials_acknowledged_at = None

            device.access_token_hash = hash_device_token(
                access_token
            )
            device.token_expires_at = access_expires_at
            device.token_issued_at = now
            device.configured = True
            device.workflow_status = Device.WorkflowStatus.CONFIGURED
            device.last_seen_at = now

            device.save(update_fields=[
                "access_token_hash",
                "token_expires_at",
                "token_issued_at",
                "configured",
                "workflow_status",
                "device_username", "device_password_hash", "credential_hash",
                "pending_device_username", "pending_device_password_hash",
                "credentials_acknowledged_at", "provisioning_password_encrypted",
                "provisioning_token_hash",
                "provisioning_ack_token_hash", "provisioning_token_expires_at", "provisioning_expires_at",
                "provisioning_credentials_acknowledged_at",
                "last_seen_at",
                "updated_at",
            ])

            DeviceRefreshToken.objects.create(
                device=device,
                token_hash=hash_device_token(refresh_token),
                expires_at=refresh_expires_at,
            )
            open_failures = DeviceLoginFailure.objects.filter(
                device=device, status=DeviceLoginFailure.Status.OPEN
            )
            failure_ids = list(open_failures.values_list("id", flat=True))
            open_failures.update(status=DeviceLoginFailure.Status.RESOLVED, resolved_at=now)
            if failure_ids:
                DeviceReprovisionRequest.objects.filter(
                    login_failure_id__in=failure_ids,
                    status=DeviceReprovisionRequest.Status.APPROVED,
                ).update(status=DeviceReprovisionRequest.Status.COMPLETED, completed_at=now)
                DeviceProvisioningSession.objects.filter(
                    device=device, status=DeviceProvisioningSession.Status.APPROVED,
                ).update(status=DeviceProvisioningSession.Status.COMPLETED, channel_name="")

        return Response({
            "device_id": device.device_id,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": settings.DEVICE_ACCESS_TOKEN_LIFETIME,
        })