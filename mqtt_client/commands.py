import json
import logging
import os
import uuid

import paho.mqtt.client as mqtt

log = logging.getLogger(__name__)


def publish_device_command(command):
    """
    Establish a short-lived MQTT connection and publish a command.

    This works independently of the MQTT listener process.
    """
    host = os.getenv("MQTT_BROKER_HOST", "localhost")
    port = int(os.getenv("MQTT_BROKER_PORT", "1883"))

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"django_command_{uuid.uuid4().hex[:12]}",
    )

    username = os.getenv("MQTT_USERNAME")
    password = os.getenv("MQTT_PASSWORD")

    if username:
        client.username_pw_set(username, password)

    try:
        client.connect(host, port, 60)
        client.loop_start()

        topic = f"devices/{command.device.device_id}/commands"

        message = {
            "command_id": str(command.command_id),
            "command": command.command,
            "payload": command.payload,
        }

        result = client.publish(
            topic,
            json.dumps(message),
            qos=1,
            retain=False,
        )

        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(
                f"MQTT publish failed with return code {result.rc}"
            )

        result.wait_for_publish(timeout=5)

        if not result.is_published():
            raise RuntimeError(
                "MQTT broker did not confirm the command publish."
            )

        log.info(
            "Published command=%s command_id=%s device=%s",
            command.command,
            command.command_id,
            command.device.device_id,
        )

    finally:
        try:
            client.disconnect()
        finally:
            client.loop_stop()