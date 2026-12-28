from django.urls import path
from . import views
from django.urls import path, include

urlpatterns = [
    path("auth/token/", views.LoginTokenView.as_view(), name="api-token"),

    path("auth/me/", views.me, name="api-me"),
    
    path("devices/", views.DeviceListView.as_view(), name="api-device-list"),

    path("auth/signup/", views.SignupView.as_view(), name="api-signup"),

    path("caretaker/dashboard/", views.CaretakerDashboardView.as_view(), name="api-caretaker-dashboard"),

    path("users/<int:account_id>/profile/", views.UserProfileView.as_view(), name="api-user-profile"),

    path("admin/users/", views.MainClientUsersView.as_view(), name="api-main-users"),


    path("admin/devices/pending/", views.DeviceApprovalView.as_view(), name="api-pending-devices"),

    path("admin/devices/<str:device_id>/approve/", views.DeviceApprovalView.as_view(),name="api-device-approve"),

    path("admin/devices/<str:device_id>/reject/", views.DeviceRejectionView.as_view(), name="api-device-reject"),

    path("device/login/", views.DeviceLoginView.as_view(), name="api-device-login"),
    path("auth/login/", views.DeviceLoginView.as_view(), name="api-device-auth-login"),
    path("devices/login-failures/report/", views.DeviceLoginFailureReportView.as_view(), name="api-device-login-failure-report"),
    path("enduser/login-failures/", views.EndUserLoginFailuresView.as_view(), name="api-enduser-login-failures"),
    path("enduser/reprovision-requests/", views.EndUserReprovisionRequestView.as_view(), name="api-enduser-reprovision-request"),
    path("admin/devices/login-failures/", views.MainUserLoginFailuresView.as_view(), name="api-main-login-failures"),
    path("admin/devices/reprovision-requests/", views.MainUserReprovisionRequestsView.as_view(), name="api-main-reprovision-requests"),
    path("admin/devices/reprovision-requests/<int:request_id>/<str:action>/", views.MainUserReprovisionRequestsView.as_view(), name="api-main-reprovision-review"),
    path("provision/credentials/<str:device_id>/", views.DeviceProvisioningCredentialsView.as_view(), name="api-device-provision-credentials"),
    path("provision/credentials/<str:device_id>/ack/", views.DeviceCredentialAcknowledgmentView.as_view(), name="api-device-provision-ack"),
    path("auth/refresh/", views.DeviceRefreshTokenView.as_view(), name="api-device-refresh"),

    path("admin/devices/<str:device_id>/", views.DeviceDetailAdminView.as_view(), name="api-device-admin-detail"),
    
    path("admin/devices/<str:device_id>/assign/", views.DeviceAssignmentView.as_view(), name="api-device-assign"),
    
    path("devices/<str:device_id>/panic/", views.PanicNotificationView.as_view(), name="api-device-panic"),
    
    path("devices/<str:device_id>/telemetry/", views.DeviceTelemetryHistoryView.as_view(), name="api-device-telemetry-history"),
    
    path("devices/<str:device_id>/commands/", views.CommandCreateView.as_view(), name="api-command-create"),
    
    path("device/register/", views.DeviceBootstrapRegistrationView.as_view(), name="api-device-register"),
    
    path("device/voice-recordings/", views.DeviceVoiceUploadView.as_view(), name="api-device-voice-upload"),
    
    path("devices/<str:device_id>/voice-recordings/", views.DeviceVoiceListView.as_view(), name="api-device-voice-list"),
    
    path("voice-recordings/<int:recording_id>/download/", views.VoiceDownloadView.as_view(), name="api-voice-download"),
    
    path("device/telemetry/", views.DeviceTelemetryView.as_view(), name="api-device-telemetry"),
    
    path("device/commands/poll/", views.DeviceCommandPollView.as_view(), name="api-device-command-poll"),
    
    path("device/commands/<uuid:command_id>/ack/", views.DeviceCommandAckView.as_view(), name="api-device-command-ack"),
    
    path("admin/caretaker-assignments/", views.CaretakerAssignmentsView.as_view(), name="api-caretaker-assignments"),
    
    path("admin/caretaker-deactivations/", views.PendingDeactivationView.as_view(), name="api-pending-deactivations"),
    
    path("admin/caretaker-deactivations/<int:caretaker_id>/review/", views.PendingDeactivationView.as_view(), name="api-review-deactivation"),
    
    path("caretaker/shift/", views.CaretakerShiftView.as_view(), name="api-caretaker-shift"),
    
    path("telegram/", views.TelegramRequestView.as_view(), name="api-telegram"),
    path("telegram/requests/<int:request_id>/generate-link/", views.TelegramGenerateLinkView.as_view(), name="api-telegram-generate-link"),
    path("telegram/requests/<int:request_id>/remove/", views.TelegramRemoveAccountView.as_view(), name="api-telegram-remove-account"),
    
    path("admin/telegram-requests/", views.TelegramApprovalView.as_view(), name="api-telegram-requests"),
    
    path("admin/telegram-requests/<int:request_id>/review/", views.TelegramApprovalView.as_view(), name="api-telegram-review"),
    
    path("admin/threshold-requests/", views.ThresholdApprovalView.as_view(), name="api-threshold-requests"),
    
    path("admin/threshold-requests/<int:request_id>/review/", views.ThresholdApprovalView.as_view(), name="api-threshold-review"),

    path("admin/users/", views.MainClientUsersView.as_view(), name="api-main-users"),

    path("recorded-voices/", include("recorded_voices.urls")),
]