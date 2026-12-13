import secrets
import hmac
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from django.http import FileResponse, Http404
from rest_framework.views import APIView
from rest_framework.authtoken.models import Token
from devices.models import Device, DeviceCommand, DeviceTelemetry, ThresholdChangeRequest, VoiceRecording
from users.models import Account, CaretakerAssignment
from messaging.models import TelegramAccount, TelegramAccountRequest
from .authentication import DeviceCredentialAuthentication, normalize_device_username
from .permissions import IsMainClient
from .serializers import DeviceSerializer, CommandSerializer, TelegramAccountSerializer, TelegramRequestSerializer
from django.db import IntegrityError
from django.shortcuts import render
from django.conf import settings


User = get_user_model()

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

class DeviceBootstrapRegistrationView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    def post(self, request):
        from django.conf import settings
        supplied = str(request.data.get("registration_key", ""))
        expected = getattr(settings, "DEVICE_REGISTRATION_KEY", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            raise PermissionDenied("Invalid registration key.")
        device_id = str(request.data.get("device_id", "")).strip()
        if not device_id or len(device_id) > 64: raise ValidationError("Valid device_id is required.")
        normalized = normalize_device_username(device_id)
        if not normalized:
            raise ValidationError("device_id must contain letters or digits.")
        existing = next((d for d in Device.objects.all().only("id", "device_id") if normalize_device_username(d.device_id) == normalized), None)
        if existing and existing.device_id != device_id: raise ValidationError("This device identifier is already registered in another format.")
        device, created = Device.objects.get_or_create(device_id=device_id)
        return Response({"registered": True, "device_id": device.device_id, "device_username": normalized, "configured": device.configured}, status=201 if created else 200)

class DeviceProvisionView(APIView):
    permission_classes = [IsMainClient]
    def post(self, request):
        device_id = str(request.data.get("device_id", "")).strip()
        name = str(request.data.get("name", "")).strip()
        if not device_id or not name: raise ValidationError("device_id and name are required.")
        normalized_username = normalize_device_username(device_id)
        if not normalized_username:
            raise ValidationError("device_id must contain letters or digits.")
        duplicate = next((d for d in Device.objects.all().only("id", "device_id") if normalize_device_username(d.device_id) == normalized_username and d.device_id != device_id), None)
        if duplicate:
            raise ValidationError("This device identifier is already registered in another format.")
        device, created = Device.objects.get_or_create(device_id=device_id, defaults={"name": name})
        if not created and device.configured: raise ValidationError("Device is already configured.")
        secret = secrets.token_urlsafe(32)
        device.name = name
        device.configured = True
        device.credential_hash = make_password(secret)
        device.save(update_fields=["name", "configured", "credential_hash", "updated_at"])
        return Response({"device": DeviceSerializer(device).data, "device_username": normalized_username, "device_secret": secret}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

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
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device: raise ValidationError("Configured device not found.")
        if account.role == Account.Role.END_USER and device.owner_id != account.pk: raise PermissionDenied("Device access denied.")
        if account.role == Account.Role.CARETAKER and not CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists(): raise PermissionDenied("Device access denied.")
        qs = DeviceCommand.objects.filter(device=device).order_by("-created_at")[:100]
        return Response(CommandSerializer(qs, many=True).data)
    def post(self, request, device_id):
        account = account_for(request.user)
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device: raise ValidationError("Configured device not found.")
        if not can_control(account, device): raise PermissionDenied("These controls are managed by the assigned caretaker or Main Client.")
        DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__lte=timezone.now()).update(status=DeviceCommand.Status.TIMED_OUT, completed_at=timezone.now())
        command_type = request.data.get("command")
        allowed = {x for x, _ in DeviceCommand.CommandType.choices}
        if command_type not in allowed: raise ValidationError("Unsupported command.")
        if command_type in {"IDENTIFY", "CUSTOM"} and account.role != Account.Role.MAIN_USER:
            raise PermissionDenied("Only the Main Client can send this command.")
        payload = request.data.get("payload") or {}
        if command_type == "SET_THRESHOLD":
            value = payload.get("distance_threshold")
            if not isinstance(value, int) or value <= 0: raise ValidationError("distance_threshold must be a positive integer.")
            if account.role == Account.Role.END_USER:
                ThresholdChangeRequest.objects.create(device=device, requested_by=account, requested_value=value)
                return Response({"detail": "Threshold change submitted for Main Client approval."}, status=202)
            payload = {"distance_threshold": value}
        try:
            command = DeviceCommand.objects.create(device=device, command=command_type, payload=payload, requested_by=account)
        except Exception as exc:
            from django.db import IntegrityError
            if isinstance(exc, IntegrityError):
                return Response({"detail": "This device already has an unprocessed command."}, status=409)
            raise
        if command_type == "SET_THRESHOLD":
            device.distance_threshold = payload["distance_threshold"]
            device.save(update_fields=["distance_threshold", "updated_at"])
        return Response(CommandSerializer(command).data, status=201)



class PanicNotificationView(APIView):
    """Silent panic is available to End Users even while a caretaker is assigned."""
    permission_classes = [IsAuthenticated]
    def post(self, request, device_id):
        account = account_for(request.user)
        device = Device.objects.filter(device_id=device_id, configured=True).first()
        if not device: raise ValidationError("Configured device not found.")
        allowed = account.role == Account.Role.MAIN_USER
        if account.role == Account.Role.END_USER:
            allowed = device.owner_id == account.pk
        elif account.role == Account.Role.CARETAKER:
            allowed = account.shift_active and CaretakerAssignment.objects.filter(caretaker=account, end_user=device.owner).exists()
        if not allowed: raise PermissionDenied("You are not authorized to send a panic notification for this device.")
        payload = {"event": "silent_panic", "initiated_by": request.user.username, "device_id": device.device_id}
        with transaction.atomic():
            DeviceTelemetry.objects.create(device=device, payload=payload)
            from messaging.tasks import dispatch_device_notification_task
            transaction.on_commit(lambda: dispatch_device_notification_task.delay(device.pk, payload))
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
        return Response([{"payload": row.payload, "received_at": row.received_at} for row in rows])

class DeviceTelemetryView(APIView):
    authentication_classes = [DeviceCredentialAuthentication]
    permission_classes = [IsAuthenticated]
    def post(self, request):
        device = request.user.device
        payload = request.data
        if not isinstance(payload, dict): raise ValidationError("Telemetry must be a JSON object.")
        with transaction.atomic():
            DeviceTelemetry.objects.create(device=device, payload=payload)
            device.last_seen_at = timezone.now()
            device.save(update_fields=["last_seen_at", "updated_at"])
            # Resolve recipients at delivery time so shift changes are respected.
            from messaging.tasks import dispatch_device_notification_task
            transaction.on_commit(lambda: dispatch_device_notification_task.delay(device.pk, payload))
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
        command = DeviceCommand.objects.filter(command_id=command_id, device=device, status=DeviceCommand.Status.DELIVERED).first()
        if not command: raise ValidationError("Pending command not found.")
        success = request.data.get("success")
        if not isinstance(success, bool): raise ValidationError("success must be a JSON boolean.")
        command.status = DeviceCommand.Status.SUCCEEDED if success else DeviceCommand.Status.FAILED
        command.acknowledgment = request.data
        command.error_message = str(request.data.get("error", ""))
        command.completed_at = timezone.now()
        command.save(update_fields=["status", "acknowledgment", "error_message", "completed_at", "updated_at"])
        return Response({"acknowledged": True})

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
        qs = Account.objects.filter(role=Account.Role.CARETAKER, pending_deactivation=True).select_related("user")
        return Response([{"account_id": a.pk, "username": a.user.username, "assigned_end_user_ids": list(CaretakerAssignment.objects.filter(caretaker=a).values_list("end_user_id", flat=True))} for a in qs])
    def post(self, request, caretaker_id):
        caretaker = Account.objects.filter(pk=caretaker_id, role=Account.Role.CARETAKER, pending_deactivation=True).first()
        if not caretaker: raise ValidationError("Pending deactivation request not found.")
        approve = request.data.get("approve")
        if not isinstance(approve, bool): raise ValidationError("approve must be a JSON boolean.")
        if approve:
            caretaker.shift_active = False
            caretaker.pending_deactivation = False
        else:
            caretaker.pending_deactivation = False
        caretaker.save(update_fields=["shift_active", "pending_deactivation"])
        return Response({"approved": approve, "shift_active": caretaker.shift_active})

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
            assigned_ids = set(CaretakerAssignment.objects.filter(caretaker=account).values_list("end_user_id", flat=True))
            # Serialize shift transitions for overlapping End User assignments.
            list(Account.objects.select_for_update().filter(pk__in=assigned_ids).order_by("pk"))
            if action == "activate":
                account.shift_active = True
                account.pending_deactivation = False
                account.save(update_fields=["shift_active", "pending_deactivation"])
                # New coverage can satisfy previously pending departures.
                pending = Account.objects.select_for_update().filter(role=Account.Role.CARETAKER, pending_deactivation=True).exclude(pk=account.pk)
                for leaving in pending:
                    leaving_ids = set(CaretakerAssignment.objects.filter(caretaker=leaving).values_list("end_user_id", flat=True))
                    covered = set(CaretakerAssignment.objects.filter(end_user_id__in=leaving_ids, caretaker__shift_active=True).exclude(caretaker=leaving).values_list("end_user_id", flat=True))
                    if leaving_ids.issubset(covered):
                        leaving.shift_active = False
                        leaving.pending_deactivation = False
                        leaving.save(update_fields=["shift_active", "pending_deactivation"])
                return Response({"shift_active": True})

            other_active_ids = set(CaretakerAssignment.objects.filter(
                end_user_id__in=assigned_ids, caretaker__shift_active=True
            ).exclude(caretaker=account).values_list("end_user_id", flat=True))
            uncovered = sorted(assigned_ids - other_active_ids)
            if not uncovered:
                account.shift_active = False
                account.pending_deactivation = False
                account.save(update_fields=["shift_active", "pending_deactivation"])
                return Response({"deactivated": True})
            account.pending_deactivation = True
            account.save(update_fields=["pending_deactivation"])
        from messaging.tasks import notify_main_user_deactivation_task
        notify_main_user_deactivation_task.delay(account.pk, uncovered)
        return Response({"deactivated": False, "pending": True, "uncovered_end_user_ids": uncovered}, status=202)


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
        qs = ThresholdChangeRequest.objects.filter(status="PENDING").select_related("device", "requested_by__user")
        return Response([{"id": x.pk, "device_id": x.device.device_id, "requested_by": x.requested_by.user.username, "requested_value": x.requested_value, "created_at": x.created_at} for x in qs])
    def post(self, request, request_id):
        approve = request.data.get("approve")
        if not isinstance(approve, bool): raise ValidationError("approve must be a JSON boolean.")
        with transaction.atomic():
            obj = ThresholdChangeRequest.objects.select_for_update().select_related("device").filter(pk=request_id, status="PENDING").first()
            if not obj: raise ValidationError("Pending threshold request not found.")
            device = Device.objects.select_for_update().get(pk=obj.device_id)
            if approve:
                now = timezone.now()
                DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__lte=now).update(status=DeviceCommand.Status.TIMED_OUT, completed_at=now)
                if DeviceCommand.objects.filter(device=device, status__in=[DeviceCommand.Status.PENDING, DeviceCommand.Status.DELIVERED], expires_at__gt=now).exists():
                    return Response({"detail": "A device command is already awaiting acknowledgement."}, status=409)
            obj.status = "APPROVED" if approve else "REJECTED"
            obj.reviewed_by = account_for(request.user)
            obj.reviewed_at = timezone.now()
            obj.save()
            if approve:
                device.distance_threshold = obj.requested_value
                device.save(update_fields=["distance_threshold", "updated_at"])
                DeviceCommand.objects.create(device=device, command=DeviceCommand.CommandType.SET_THRESHOLD, payload={"distance_threshold": obj.requested_value}, requested_by=obj.reviewed_by)
        return Response({"status": obj.status})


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