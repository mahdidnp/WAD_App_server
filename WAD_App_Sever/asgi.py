"""
ASGI config for WAD_App_Sever project.
"""

import os

from django.core.asgi import get_asgi_application
from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from channels.routing import ProtocolTypeRouter, URLRouter

os.environ.setdefault(
    'DJANGO_SETTINGS_MODULE',
    'WAD_App_Sever.settings'
)

# Initialize Django before importing routing (which imports models).
django_application = get_asgi_application()

# Serve static files through Django when running Daphne in development.
http_application = ASGIStaticFilesHandler(django_application)

from devices.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter({
    "http": http_application,
    "websocket": URLRouter(websocket_urlpatterns),
})


# import os

# from django.core.asgi import get_asgi_application
# from channels.routing import ProtocolTypeRouter, URLRouter

# os.environ.setdefault(
#     "DJANGO_SETTINGS_MODULE",
#     "WAD_App_Sever.settings",
# )

# # Initialize Django before importing consumers.
# django_application = get_asgi_application()

# from devices.routing import websocket_urlpatterns

# application = ProtocolTypeRouter({
#     "http": django_application,
#     "websocket": URLRouter(websocket_urlpatterns),
# })
