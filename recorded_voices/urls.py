
from django.urls import path

from . import views


urlpatterns = [
    path("upload/", views.DeviceVoiceUploadView.as_view(), name="recorded-voice-upload"),

    path("", views.MainUserVoiceListView.as_view(), name="recorded-voice-list"),

    path("<int:recording_id>/play/", views.VoicePlaybackView.as_view(), name="recorded-voice-play"),

    path("<int:recording_id>/download/", views.VoiceDownloadView.as_view(), name="recorded-voice-download"),
]
