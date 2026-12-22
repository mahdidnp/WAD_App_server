
from pathlib import Path

from rest_framework import serializers

from .models import RecordedVoice


ALLOWED_AUDIO_EXTENSIONS = {
    ".wav",
    ".mp3",
    ".ogg",
    ".oga",
    ".opus",
    ".m4a",
    ".aac",
    ".flac",
    ".webm",
    ".pcm",
}


class RecordedVoiceUploadSerializer(serializers.ModelSerializer):

    class Meta:
        model = RecordedVoice
        fields = ("audio_file",)

    def validate_audio_file(self, audio):
        if audio.size > 25 * 1024 * 1024:
            raise serializers.ValidationError(
                "Audio file exceeds the 25 MB upload limit."
            )

        extension = Path(audio.name).suffix.lower()

        if extension not in ALLOWED_AUDIO_EXTENSIONS:
            raise serializers.ValidationError(
                "Unsupported audio file extension."
            )

        content_type = getattr(audio, "content_type", "") or ""

        if (
            content_type
            and not content_type.startswith("audio/")
            and content_type != "application/octet-stream"
        ):
            raise serializers.ValidationError(
                "Uploaded file must be an audio file."
            )

        return audio

    def create(self, validated_data):
        audio = validated_data["audio_file"]

        return RecordedVoice.objects.create(
            device=self.context["device"],
            audio_file=audio,
            original_filename=Path(audio.name).name,
            mime_type=getattr(audio, "content_type", "") or "",
            file_size=audio.size,
        )


class RecordedVoiceSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(
        source="device.name",
        read_only=True,
    )

    device_id = serializers.CharField(
        source="device.device_id",
        read_only=True,
    )

    play_url = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = RecordedVoice
        fields = (
            "id",
            "device_name",
            "device_id",
            "original_filename",
            "mime_type",
            "file_size",
            "received_at",
            "play_url",
            "download_url",
        )

    def get_play_url(self, obj):
        return f"/recorded-voices/{obj.pk}/play/"

    def get_download_url(self, obj):
        return f"/recorded-voices/{obj.pk}/download/"
