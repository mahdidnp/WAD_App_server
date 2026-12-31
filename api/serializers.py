from rest_framework import serializers
from devices.models import Device, DeviceCommand, ThresholdChangeRequest
from messaging.models import TelegramAccount, TelegramAccountRequest
from users.models import Account, CaretakerAssignment


class DeviceSerializer(serializers.ModelSerializer):
    commands_disabled = serializers.SerializerMethodField()
    owner_username = serializers.CharField(source="owner.user.username", read_only=True, allow_null=True)
    def get_commands_disabled(self, obj):
        if not obj.owner_id:
            return False
        return CaretakerAssignment.objects.filter(end_user_id=obj.owner_id).exists()

    class Meta:
        model = Device
        fields = (
            "id",
            "commands_disabled",
            "device_id",
            "name", "owner",
            "owner_username",
            "configured",
            "last_seen_at",
            "last_event",
            "last_event_at",
            "distance_threshold",
            "mac_address",
            "reported_name",
            "firmware_version",
            "registration_status",
            "workflow_status")

        read_only_fields = ("id", "configured", "last_seen_at")

class CommandSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeviceCommand
        fields = (
            "command_id",
            "device",
            "command", 
            "payload",
            "status",
            "created_at",
            "completed_at",
            "acknowledgment",
            "error_message")

        read_only_fields = fields

class TelegramAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = TelegramAccount
        fields = ("id", "chat_id", "display_name", "linked_at")
        read_only_fields = fields

class TelegramRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = TelegramAccountRequest
        fields = (
            "id",
            "action",
            "status",
            "telegram_account",
            "display_name",
            "created_at",
            "reviewed_at",
            "fulfilled_at")

        read_only_fields = fields