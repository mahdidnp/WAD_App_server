
import argparse
import asyncio
import hashlib
import json
import random
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin

import websockets


def log(message):
    print(
        f"\n[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}",
        flush=True,
    )


def generate_username(device_id):
    normalized = device_id.replace(":", "").replace("-", "").strip().lower()
    seed = f"wad-device-username:{normalized}".encode("utf-8")
    random_part = hashlib.sha256(seed).hexdigest()[:20]
    return f"wad_{random_part}"


class DeviceAPI:
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/") + "/"

    def post(self, endpoint, data, allow_http_errors=False):
        url = urljoin(self.base_url, endpoint)
        body = json.dumps(data).encode("utf-8")

        request = urllib.request.Request(
            url,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        log(f"DEVICE -> SERVER: HTTP POST {url}")
        print("REQUEST BODY:")
        print(json.dumps(data, indent=2))

        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                result = json.loads(response.read().decode("utf-8"))
                log(f"SERVER -> DEVICE: HTTP {response.status}")
                print(json.dumps(result, indent=2))
                return result

        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8", errors="replace")
            log(f"SERVER -> DEVICE: HTTP {error.code}: {raw}")

            if allow_http_errors:
                try:
                    result = json.loads(raw)
                except json.JSONDecodeError:
                    result = {"detail": raw}

                result["_http_status"] = error.code
                return result

            raise


def websocket_url(server):
    parts = urlparse(server)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}/ws/device/communication/"


async def login(api, username, password):
    result = await asyncio.to_thread(
        api.post,
        "auth/login/",
        {"username": username, "password": password},
    )

    access_token = result.get("access_token")
    refresh_token = result.get("refresh_token")

    if not access_token or not refresh_token:
        raise RuntimeError("Login response did not contain both tokens.")

    log("Device authentication successful.")
    return access_token, refresh_token


async def refresh_tokens(api, refresh_token, username, password):
    result = await asyncio.to_thread(
        api.post,
        "auth/refresh/",
        {"refresh_token": refresh_token},
        True,
    )

    if not result.get("_http_status"):
        access_token = result.get("access_token")

        if not access_token:
            raise RuntimeError("Refresh response did not contain an access token.")

        log("Access token refreshed.")
        return access_token, refresh_token

    error_code = result.get("error_code")

    if error_code in ("REFRESH_TOKEN_EXPIRED", "REFRESH_TOKEN_REVOKED"):
        log("Refresh token expired/revoked. Logging in again.")
        return await login(api, username, password)

    raise RuntimeError(f"Token refresh failed: {result}")


async def run_simulator(args):
    device_id = args.device_id.strip().lower()
    username = args.username or generate_username(device_id)

    api = DeviceAPI(args.server)

    log("STARTING TELEMETRY SIMULATOR")
    log(f"Device ID: {device_id}")
    log(f"Username: {username}")

    access_token, refresh_token = await login(
        api, username, args.password
    )

    uri = websocket_url(args.server)

    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Device-ID": device_id,
    }

    log(f"DEVICE -> COMMUNICATION WS: {uri}")

    async with websockets.connect(
        uri,
        additional_headers=headers,
    ) as ws:

        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))

        log("SERVER -> DEVICE: CONNECTION RESPONSE")
        print(json.dumps(first, indent=2))

        if first.get("error_code"):
            raise RuntimeError(f"WebSocket authentication failed: {first}")

        if first.get("type") != "connection_established":
            raise RuntimeError(f"Unexpected response: {first}")

        sequence = 0

        while True:
            sequence += 1

            import random as _r
            events = ["MOVEMENT_DETECTED", "DISTANCE_BREACHED", "BREACH_CLEARED"]
            event = _r.choice(events)

            telemetry = {
                "type": "telemetry",
                "payload": {
                    "event": event,
                    "battery": _r.randint(70, 100),
                    "gps": {
                        "fix": True,
                        # "lat": round(35.6892 + _r.uniform(-0.01, 0.01), 6),
                        # "lon": round(51.3890 + _r.uniform(-0.01, 0.01), 6),
                        "lat": 38.4408322,
                        "lon": 45.7725057 ,
                    },
                    "rssi": _r.randint(-80, -50),
                    "distance": _r.randint(50, 200),
                    "alarm": event == "DISTANCE_BREACHED",
                },
            }

            log(f"DEVICE -> SERVER: TELEMETRY #{sequence}")
            print(json.dumps(telemetry, indent=2))

            await ws.send(json.dumps(telemetry))

            response = json.loads(
                await asyncio.wait_for(ws.recv(), timeout=15)
            )

            if response.get("error_code") == "ACCESS_TOKEN_EXPIRED":

                access_token, refresh_token = await refresh_tokens(
                    api, refresh_token, username, args.password
                )

                await ws.send(json.dumps({
                    "type": "authenticate",
                    "access_token": access_token,
                }))

                auth_result = json.loads(
                    await asyncio.wait_for(ws.recv(), timeout=10)
                )

                if auth_result.get("type") != "authentication_successful":
                    raise RuntimeError(
                        f"Reauthentication failed: {auth_result}"
                    )

                log("WebSocket reauthentication successful.")

                # Retry the exact telemetry message.
                await ws.send(json.dumps(telemetry))

                response = json.loads(
                    await asyncio.wait_for(ws.recv(), timeout=15)
                )

            log("SERVER -> DEVICE: TELEMETRY RESPONSE")
            print(json.dumps(response, indent=2))

            if response.get("type") != "telemetry_acknowledged":
                raise RuntimeError(f"Telemetry rejected: {response}")

            log(f"Telemetry #{sequence} accepted.")

            await asyncio.sleep(args.interval)


def main():
    parser = argparse.ArgumentParser(
        description="WAD standalone telemetry simulator"
    )

    parser.add_argument(
        "--device-id",
        "--mac",
        dest="device_id",
        required=True,
        help="Registered device MAC address",
    )

    parser.add_argument(
        "--password",
        required=True,
        help="Device password",
    )

    parser.add_argument(
        "--username",
        default=None,
        help="Device username (generated from MAC if omitted)",
    )

    parser.add_argument(
        "--server",
        default="http://127.0.0.1:8000/api/",
    )

    parser.add_argument(
        "--interval",
        type=float,
        default=5,
        help="Telemetry interval in seconds",
    )

    args = parser.parse_args()

    if args.interval <= 0:
        parser.error("--interval must be greater than zero")

    try:
        asyncio.run(run_simulator(args))

    except KeyboardInterrupt:
        log("Telemetry simulator stopped by user.")

    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        websockets.exceptions.WebSocketException,
        ValueError,
        RuntimeError,
        asyncio.TimeoutError,
    ) as error:
        log(f"SIMULATOR ERROR: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
