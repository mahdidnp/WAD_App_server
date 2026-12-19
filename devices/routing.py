# from django.urls import re_path

# from . import consumers

# websocket_urlpatterns = [
#     re_path(r"^ws/device/provision/$", consumers.DeviceProvisioningConsumer.as_asgi()),
#     re_path(r"^ws/device/communication/$", consumers.DeviceCommunicationConsumer.as_asgi()),
# ]


from django.urls import re_path
from devices import consumers

websocket_urlpatterns = [
    re_path(
        r"^ws/device/provision/$",
        consumers.DeviceProvisioningConsumer.as_asgi(),
    ),
    re_path(
        r"^ws/device/communication/$",
        consumers.DeviceCommunicationConsumer.as_asgi(),
    ),
]
