
import mimetypes

from django.http import FileResponse, Http404
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import DeviceBearerAuthentication
from .models import RecordedVoice
from users.models import Account
from .serializers import (
    RecordedVoiceSerializer,
    RecordedVoiceUploadSerializer,
)


class DeviceVoiceUploadView(APIView):
    authentication_classes = [DeviceBearerAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = RecordedVoiceUploadSerializer(
            data=request.data,
            context={"device": request.user.device},
        )

        serializer.is_valid(raise_exception=True)
        recording = serializer.save()

        return Response(
            {
                "uploaded": True,
                "recording": RecordedVoiceSerializer(recording).data,
            },
            status=status.HTTP_201_CREATED,
        )


def recordings_visible_to(account):
    queryset = RecordedVoice.objects.select_related("device", "device__owner")

    if account.role == Account.Role.MAIN_USER:
        pass
    elif account.role == Account.Role.END_USER:
        queryset = queryset.filter(device__owner=account)
    elif account.role == Account.Role.CARETAKER:
        queryset = queryset.filter(
            device__owner__caretaker_assignments_received__caretaker=account
        )
    else:
        return queryset.none()

    # Keep each device's recordings together, newest first within each device.
    return queryset.order_by("device_id", "-received_at", "-pk")


class RecordedVoiceListView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        account = getattr(request.user, "account", None)
        if not account:
            return Response(
                {"detail": "Application account not found."},
                status=status.HTTP_403_FORBIDDEN,
            )

        recordings = recordings_visible_to(account)
        serializer = RecordedVoiceSerializer(
            recordings,
            many=True,
            context={"request": request},
        )
        return Response(serializer.data)


class VoiceFileView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, recording_id, download=False):
        account = getattr(request.user, "account", None)
        if not account:
            raise Http404("Recording not found.")

        # Scope playback and downloads exactly like the list endpoint.
        recording = recordings_visible_to(account).filter(pk=recording_id).first()
        if not recording:
            raise Http404("Recording not found.")

        try:
            audio = recording.audio_file.open("rb")
        except (FileNotFoundError, ValueError):
            raise Http404("Audio file not found.")

        content_type = (
            recording.mime_type
            or mimetypes.guess_type(recording.audio_file.name)[0]
            or "application/octet-stream"
        )
        filename = recording.original_filename or "recording"

        return FileResponse(
            audio,
            as_attachment=download,
            filename=filename,
            content_type=content_type,
        )


class VoicePlaybackView(VoiceFileView):
    def get(self, request, recording_id):
        return super().get(request, recording_id, download=False)


class VoiceDownloadView(VoiceFileView):
    def get(self, request, recording_id):
        return super().get(request, recording_id, download=True)