from django.urls import re_path
from devices import consumers

websocket_urlpatterns = [
    re_path(r"^ws/device/register/$", consumers.DeviceRegistrationConsumer.as_asgi()),
    re_path(r"^ws/device/communication/$", consumers.DeviceCommunicationConsumer.as_asgi()),
    re_path(r"^ws/device/location/(?P<device_id>[^/]+)/$", consumers.DeviceLocationConsumer.as_asgi()),
]