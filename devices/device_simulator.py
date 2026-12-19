
import argparse
import asyncio
import json
import random
import sys
import urllib.error
import urllib.request

from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import websockets


def log(message):
    print(
        f"\n[{datetime.now().astimezone().isoformat(timespec='seconds')}] "
        f"{message}",
        flush=True,
    )


def ws_url_from_http(http_url, path):
    parts = urlparse(http_url.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"

    return f"{scheme}://{parts.netloc}{path}"


class DeviceAPI:
    def __init__(
        self,
        base_url,
        username=None,
        password=None,
        provisioning_token=None,
    ):
        self.base_url = base_url.rstrip("/") + "/"
        self.headers = {
            "Accept": "application/json",
        }

        if username and password:
            import base64

            credentials = f"{username}:{password}".encode()
            encoded = base64.b64encode(credentials).decode()

            self.headers["Authorization"] = (
                f"Basic {encoded}"
            )

        if provisioning_token:
            self.headers["X-Provisioning-Token"] = (
                provisioning_token
            )

    def request(self, method, endpoint, data=None):
        url = urljoin(self.base_url, endpoint)

        headers = dict(self.headers)
        body = None

        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"

        log(f"DEVICE -> SERVER: HTTP {method} {url}")

        if data is not None:
            print("REQUEST BODY:")
            print(json.dumps(data, indent=2))

        request = urllib.request.Request(
            url=url,
            data=body,
            headers=headers,
            method=method,
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=15,
            ) as response:
                raw = response.read().decode("utf-8")
                result = json.loads(raw) if raw else {}

                log(
                    f"SERVER -> DEVICE: HTTP {response.status}"
                )
                print("RESPONSE BODY:")
                print(json.dumps(result, indent=2))

                return result

        except urllib.error.HTTPError as error:
            raw = error.read().decode(
                "utf-8",
                errors="replace",
            )

            log(f"SERVER -> DEVICE: HTTP {error.code}")
            print(raw)
            raise

        except urllib.error.URLError as error:
            log(f"HTTP CONNECTION ERROR: {error.reason}")
            raise


def make_identify_ack():
    return {
        "success": True,
        "simulated": True,
        "message": "IDENTIFY simulated successfully",
        "executed_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }


async def handle_provisioning_command(
    data,
    provisioning_api,
):
    command = data.get("command")
    command_id = data.get("command_id")

    log("PROVISIONING WEBSOCKET COMMAND RECEIVED")

    print("Command ID:", command_id)
    print("Command:", command)
    print(
        "Payload:",
        json.dumps(data.get("payload", {}), indent=2),
    )

    if command != "IDENTIFY":
        log("No acknowledgement will be sent for this command.")
        return

    log("SIMULATING IDENTIFY OPERATION")

    acknowledgment = make_identify_ack()

    endpoint = (
        f"device/commands/{command_id}/identify-ack/"
    )

    log("DEVICE -> SERVER: HTTP IDENTIFY ACKNOWLEDGEMENT")

    await asyncio.to_thread(
        provisioning_api.request,
        "POST",
        endpoint,
        acknowledgment,
    )

    log("IDENTIFY acknowledgement accepted by server.")


async def wait_for_provisioning(
    server,
    provisioning_token,
):
    uri = (
        ws_url_from_http(
            server,
            "/ws/device/provision/",
        )
        + f"?token={provisioning_token}"
    )

    log(f"DEVICE -> PROVISIONING WS: {uri}")

    provisioning_api = DeviceAPI(
        server,
        provisioning_token=provisioning_token,
    )

    async with websockets.connect(uri) as ws:
        log("Provisioning WebSocket connected.")
        log("Waiting for IDENTIFY commands or approval credentials.")

        async for message in ws:
            data = json.loads(message)

            log("SERVER -> DEVICE: PROVISIONING WS MESSAGE")
            print(json.dumps(data, indent=2))

            message_type = data.get("type")

            if message_type == "command":
                await handle_provisioning_command(
                    data,
                    provisioning_api,
                )

            elif message_type == "provision":
                log("DEVICE APPROVED. CREDENTIALS RECEIVED.")

                print("Device ID:", data.get("device_id"))
                print("Username:", data.get("device_username"))
                print("Password:", data.get("password"))

                return data

            elif message_type == "provisioning_connected":
                log("Provisioning connection confirmed.")

    return None


async def handle_main_command(data, device_api):
    command = data.get("command")
    command_id = data.get("command_id")

    log("MAIN WEBSOCKET COMMAND RECEIVED")

    print("Command ID:", command_id)
    print("Command:", command)
    print(
        "Payload:",
        json.dumps(data.get("payload", {}), indent=2),
    )

    log(f"SIMULATING COMMAND: {command}")

    # The simulator only acknowledges IDENTIFY.
    if command == "IDENTIFY":
        acknowledgment = make_identify_ack()

        endpoint = (
            f"device/commands/{command_id}/ack/"
        )

        log("DEVICE -> SERVER: HTTP IDENTIFY ACKNOWLEDGEMENT")

        await asyncio.to_thread(
            device_api.request,
            "POST",
            endpoint,
            acknowledgment,
        )

        log("IDENTIFY acknowledgement accepted by server.")

    else:
        log(
            "Command received. No acknowledgement is sent "
            "for this command in the simulator."
        )


async def receive_main_commands(ws, device_api):
    try:
        async for message in ws:
            data = json.loads(message)

            log("SERVER -> DEVICE: MAIN WEBSOCKET MESSAGE")
            print(json.dumps(data, indent=2))

            if data.get("type") == "command":
                await handle_main_command(
                    data,
                    device_api,
                )

    except websockets.exceptions.ConnectionClosed as error:
        log(f"Main WebSocket receive connection closed: {error}")


async def run_main_communication(
    server,
    access_token,
    device_api,
    telemetry_interval,
):
    uri = (
        ws_url_from_http(
            server,
            "/ws/device/communication/",
        )
        + f"?token={access_token}"
    )

    log(f"DEVICE -> MAIN WS: {uri}")

    async with websockets.connect(uri) as ws:
        log("Main communication WebSocket connected.")

        receiver = asyncio.create_task(
            receive_main_commands(ws, device_api)
        )

        sequence = 0

        try:
            while True:
                sequence += 1

                telemetry = {
                    "type": "telemetry",
                    "payload": {
                        "event": "simulator_heartbeat",
                        "simulated": True,
                        "sequence": sequence,
                        "timestamp": datetime.now(
                            timezone.utc
                        ).isoformat(),
                        "sensors": {
                            "distance_cm": random.randint(
                                20,
                                150,
                            ),
                            "battery_percent": random.randint(
                                85,
                                100,
                            ),
                        },
                    },
                }

                log(
                    f"DEVICE -> SERVER: MAIN WS TELEMETRY "
                    f"#{sequence}"
                )

                print(json.dumps(telemetry, indent=2))

                await ws.send(json.dumps(telemetry))

                await asyncio.sleep(telemetry_interval)

        finally:
            receiver.cancel()

            try:
                await receiver
            except asyncio.CancelledError:
                pass


async def run_flow(args):
    registration_api = DeviceAPI(args.server)

    registration_payload = {
        "mac_address": args.mac.lower(),
        "name": args.name or args.mac,
        "firmware_version": args.firmware,
    }

    log("STARTING DEVICE REGISTRATION")

    registration = await asyncio.to_thread(
        registration_api.request,
        "POST",
        "device/register/",
        registration_payload,
    )

    if not registration.get("registered"):
        log("Registration was not accepted.")
        return

    device_id = registration.get("device_id", args.mac)
    provisioning_token = registration.get(
        "provisioning_token"
    )

    print("Device ID:", device_id)

    if not provisioning_token:
        log(
            "Server did not return a provisioning token. "
            "Cannot open provisioning WebSocket."
        )
        return

    # 1. Open and hold the provisioning WebSocket.
    provision = await wait_for_provisioning(
        args.server,
        provisioning_token,
    )

    if not provision:
        log("Provisioning connection ended without credentials.")
        return

    username = provision.get("device_username")
    password = provision.get("password")

    if not username or not password:
        log("Provisioning credentials are incomplete.")
        return

    # 2. Login through the HTTP API.
    login_api = DeviceAPI(args.server)

    log("DEVICE -> SERVER: HTTP DEVICE LOGIN")

    login = await asyncio.to_thread(
        login_api.request,
        "POST",
        "device/login/",
        {
            "username": username,
            "password": password,
        },
    )

    access_token = login.get("access_token")
    refresh_token = login.get("refresh_token")

    if not access_token or not refresh_token:
        log("Login response did not contain both tokens.")
        return

    log("DEVICE LOGIN SUCCESSFUL")

    print("Access token:", access_token)
    print("Refresh token:", refresh_token)

    # Basic authentication is used only for the HTTP
    # IDENTIFY acknowledgement endpoint after login.
    device_api = DeviceAPI(
        args.server,
        username=username,
        password=password,
    )

    # 3. Open the main communication WebSocket.
    await run_main_communication(
        args.server,
        access_token,
        device_api,
        args.telemetry_interval,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Standalone WAD device simulator"
    )

    parser.add_argument(
        "--server",
        default="http://127.0.0.1:8000/api/",
    )

    subparsers = parser.add_subparsers(
        dest="mode",
        required=True,
    )

    register_parser = subparsers.add_parser("register")

    register_parser.add_argument(
        "--mac",
        required=True,
    )

    register_parser.add_argument(
        "--name",
        default=None,
    )

    register_parser.add_argument(
        "--firmware",
        default="SIM-1.0",
    )

    register_parser.add_argument(
        "--telemetry-interval",
        type=float,
        default=5,
    )

    args = parser.parse_args()

    try:
        asyncio.run(run_flow(args))

    except KeyboardInterrupt:
        log("Simulator stopped by user.")

    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        websockets.exceptions.WebSocketException,
        ValueError,
    ) as error:
        log(f"SIMULATOR ERROR: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
