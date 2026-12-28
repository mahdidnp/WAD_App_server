import argparse
import asyncio
import json
import os
import random
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from dotenv import load_dotenv
import websockets

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def log(message):
    print(f"\n[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}", flush=True)


def ws_url_from_http(http_url, path):
    parts = urlparse(http_url.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}{path}"


class DeviceAPI:
    def __init__(self, base_url, headers=None):
        self.base_url = base_url.rstrip("/") + "/"
        self.headers = {"Accept": "application/json", **(headers or {})}

    def request(self, method, endpoint, data=None, allow_http_errors=False):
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
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read().decode("utf-8")
                result = json.loads(raw) if raw else {}
                log(f"SERVER -> DEVICE: HTTP {response.status}")
                print("RESPONSE BODY:")
                print(json.dumps(result, indent=2))
                return result
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8", errors="replace")
            log(f"SERVER -> DEVICE: HTTP {error.code}: {raw}")
            if allow_http_errors:
                try:
                    result = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    result = {"detail": raw}
                result["_http_status"] = error.code
                return result
            raise


def identify_ack(command_id):
    return {
        "type": "identify_ack", "command_id": command_id, "success": True,
        "message": "IDENTIFY simulated successfully",
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }


async def refresh_or_login(api, refresh_token, username, password):
    """Recover credentials exclusively through the public HTTP API."""
    refresh_result = await asyncio.to_thread(
        api.request, "POST", "auth/refresh/",
        {"refresh_token": refresh_token}, True,
    )
    if not refresh_result.get("_http_status"):
        access_token = refresh_result.get("access_token")
        if not access_token:
            raise RuntimeError("Refresh API response did not contain an access token.")
        log("Refresh token accepted; received a new access token.")
        return access_token, refresh_token

    error_code = refresh_result.get("error_code")
    if error_code in ("REFRESH_TOKEN_EXPIRED", "REFRESH_TOKEN_REVOKED"):
        log(f"Refresh token recovery required ({error_code}); logging in through API.")
    elif error_code == "REFRESH_TOKEN_INVALID":
        raise RuntimeError("Refresh token is invalid; refusing automatic password fallback.")
    else:
        raise RuntimeError(f"Refresh API failed: {refresh_result}")

    login = await asyncio.to_thread(
        api.request, "POST", "auth/login/",
        {"username": username, "password": password, "device_id": device_id},
    )
    access_token = login.get("access_token")
    new_refresh_token = login.get("refresh_token")
    if not access_token or not new_refresh_token:
        raise RuntimeError("Login API response did not contain both tokens.")
    log("Device login successful; received new access and refresh tokens.")
    return access_token, new_refresh_token


async def run_main_communication(server, device_id, access_token, refresh_token,
                                 username, password, telemetry_interval):
    uri = ws_url_from_http(server, "/ws/device/communication/")
    headers = {"Authorization": f"Bearer {access_token}", "X-Device-ID": device_id}
    api = DeviceAPI(server, headers={"Authorization": f"Bearer {access_token}"})
    device_state = {"alarm": False, "tracking": False, "distance_threshold_m": None}

    log(f"DEVICE -> COMMUNICATION WS: {uri}")
    async with websockets.connect(uri, additional_headers=headers) as ws:
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
        log("SERVER -> DEVICE: COMMUNICATION WS MESSAGE")
        print(json.dumps(first, indent=2))

        async def refresh_session():
            nonlocal access_token, refresh_token
            access_token, refresh_token = await refresh_or_login(
                api, refresh_token, username, password,
            )
            api.headers["Authorization"] = f"Bearer {access_token}"
            await ws.send(json.dumps({"type": "authenticate", "access_token": access_token}))
            auth_result = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            log("SERVER -> DEVICE: WEBSOCKET REAUTHENTICATION RESPONSE")
            print(json.dumps(auth_result, indent=2))
            if auth_result.get("type") != "authentication_successful":
                raise RuntimeError(f"WebSocket reauthentication failed: {auth_result}")

        if first.get("error_code") == "ACCESS_TOKEN_EXPIRED":
            await refresh_session()
        elif first.get("error_code"):
            raise RuntimeError(f"Communication authentication failed: {first}")
        elif first.get("type") != "connection_established":
            raise RuntimeError(f"Unexpected communication WebSocket response: {first}")

        async def acknowledge_command(message):
            command_id = message.get("command_id")
            command = message.get("command")
            if not command_id:
                log(f"IGNORING COMMAND WITHOUT command_id: {message}")
                return

            log(f"SIMULATING DEVICE COMMAND: {command}")
            success = True
            result = "simulated"
            error = None

            if command == "ALARM_ON":
                device_state["alarm"] = True
                log("SIMULATED STATE: alarm=ON")
            elif command == "ALARM_OFF":
                device_state["alarm"] = False
                log("SIMULATED STATE: alarm=OFF")
            elif command == "TRACKING_ON":
                device_state["tracking"] = True
                log("SIMULATED STATE: tracking=ON")
            elif command == "TRACKING_OFF":
                device_state["tracking"] = False
                log("SIMULATED STATE: tracking=OFF")
            elif command == "SILENT":
                log("SIMULATED PANIC ACTION: SILENT alert triggered")
            elif command == "SET_THRESHOLD":
                payload = message.get("payload") or {}
                value = payload.get("distance_threshold")
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    device_state["distance_threshold_m"] = value
                    log(f"SIMULATED STATE: distance threshold set to {value} meter(s)")
                else:
                    success = False
                    result = "invalid_threshold"
                    error = "SET_THRESHOLD requires a positive integer distance_threshold in meters."
                    log(f"INVALID SET_THRESHOLD PAYLOAD: {payload}")
            else:
                success = False
                result = "unsupported_command"
                error = f"Unsupported command: {command}"
                log(f"UNSUPPORTED DEVICE COMMAND: {command}")

            acknowledgment = {
                "success": success,
                "result": result,
                "simulated_state": dict(device_state),
            }
            if error:
                acknowledgment["error"] = error

            response = await asyncio.to_thread(
                api.request,
                "POST",
                f"device/commands/{command_id}/ack/",
                acknowledgment,
                True,
            )

            # If the HTTP access token expired between heartbeats, refresh it
            # and retry the same acknowledgement once.
            if response.get("_http_status") == 401 and response.get("error_code") == "ACCESS_TOKEN_EXPIRED":
                await refresh_session()
                response = await asyncio.to_thread(
                    api.request,
                    "POST",
                    f"device/commands/{command_id}/ack/",
                    acknowledgment,
                    True,
                )

            if response.get("_http_status"):
                raise RuntimeError(f"Command acknowledgement failed: {response}")

            log("DEVICE -> SERVER: COMMAND ACKNOWLEDGEMENT ACCEPTED")
            print(json.dumps(response, indent=2))

        sequence = 0
        loop = asyncio.get_running_loop()
        next_telemetry_at = loop.time()

        # Keep receiving continuously so pushed commands are handled even
        # between telemetry heartbeats.
        while True:
            now = loop.time()
            if now >= next_telemetry_at:
                sequence += 1
                telemetry = {
                    "type": "telemetry",
                    "payload": {
                        "event": "simulator_heartbeat",
                        "simulated": True,
                        "sequence": sequence,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "sensors": {
                            "distance_cm": random.randint(20, 150),
                            "battery_percent": random.randint(85, 100),
                        },
                    },
                }
                log(f"DEVICE -> SERVER: TELEMETRY #{sequence}")
                print(json.dumps(telemetry, indent=2))
                await ws.send(json.dumps(telemetry))
                next_telemetry_at = loop.time() + telemetry_interval

            timeout = max(0.1, next_telemetry_at - loop.time())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            except asyncio.TimeoutError:
                continue

            response = json.loads(raw)
            log("SERVER -> DEVICE: COMMUNICATION WS MESSAGE")
            print(json.dumps(response, indent=2))

            if response.get("type") == "command":
                await acknowledge_command(response)
            elif response.get("type") == "telemetry_acknowledged":
                log("Telemetry accepted by server.")
            elif response.get("error_code") == "ACCESS_TOKEN_EXPIRED":
                await refresh_session()
                # Retry the latest heartbeat after successful reauthentication.
                if sequence:
                    retry = {
                        "type": "telemetry",
                        "payload": {
                            "event": "simulator_heartbeat",
                            "simulated": True,
                            "sequence": sequence,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "sensors": {
                                "distance_cm": random.randint(20, 150),
                                "battery_percent": random.randint(85, 100),
                            },
                        },
                    }
                    await ws.send(json.dumps(retry))
            elif response.get("error_code"):
                raise RuntimeError(f"Communication WebSocket error: {response}")
            elif response.get("type") == "authentication_successful":
                log("WebSocket authentication refreshed successfully.")
            else:
                log(f"Ignoring unexpected WebSocket message: {response}")


async def report_login_failure(args, device_id, username, error):
    log("DEVICE LOGIN FAILED; reporting the incident to the server.")
    if not args.api_key:
        log("Cannot report login failure: DEVICE_API_KEY is missing.")
        return
    report_headers = {"X-Device-API-Key": args.api_key}
    report_api = DeviceAPI(args.server, report_headers)
    await asyncio.to_thread(
        report_api.request,
        "POST",
        "devices/login-failures/report/",
        {
            "device_id": device_id,
            "username": username,
            "device_type": args.device_type,
            "firmware_version": args.firmware,
            "error_code": error.get("error_code", "LOGIN_INVALID_CREDENTIALS") if isinstance(error, dict) else "LOGIN_INVALID_CREDENTIALS",
        },
    )
    log("Login failure report accepted by the server.")


async def run_flow(args):
    device_id = args.mac.strip().lower()

    # Existing, already-provisioned devices should use this mode so the
    # simulator does not start a new registration/re-registration workflow.
    if args.communication_only:
        if not args.username or not args.password:
            raise ValueError("--communication-only requires --username and --password.")
        login_api = DeviceAPI(args.server)
        login = await asyncio.to_thread(
            login_api.request,
            "POST",
            "auth/login/",
            {"username": args.username, "password": args.password, "device_id": device_id},
            True,
        )
        if login.get("_http_status") == 401:
            await report_login_failure(args, device_id, args.username, login)
            return
        if login.get("_http_status"):
            raise RuntimeError(f"Device login failed: {login}")
        access_token = login.get("access_token")
        refresh_token = login.get("refresh_token")
        if not access_token or not refresh_token:
            raise RuntimeError("Login response did not contain both access and refresh tokens.")
        log("DEVICE LOGIN SUCCESSFUL; starting communication-only mode.")
        await run_main_communication(
            args.server, device_id, access_token, refresh_token,
            args.username, args.password, args.telemetry_interval,
        )
        return

    if not args.api_key:
        raise ValueError("Provide --api-key (or set DEVICE_API_KEY) for device registration and provisioning.")

    registration_uri = ws_url_from_http(args.server, "/ws/device/register/")
    headers = {"X-Device-ID": device_id}
    if args.api_key:
        headers["X-API-Key"] = args.api_key
    api = DeviceAPI(args.server)

    log("STARTING DEVICE REGISTRATION")
    log(f"DEVICE -> REGISTRATION WS: {registration_uri}")
    provisioning_token = None
    async with websockets.connect(registration_uri, additional_headers=headers) as ws:
        registration_message = {
            "type": "register", "device_id": device_id,
            "serial_number": "SIM-FUTURE-SERIAL-0001",
            "device_type": args.device_type, "firmware_version": args.firmware,
        }
        log("DEVICE -> SERVER: REGISTRATION JSON")
        print(json.dumps(registration_message, indent=2))
        await ws.send(json.dumps(registration_message))

        log("Waiting for administrator identification and approval...")
        async for raw in ws:
            message = json.loads(raw)
            log("SERVER -> DEVICE: REGISTRATION WS MESSAGE")
            print(json.dumps(message, indent=2))
            kind = message.get("type")
            if kind == "registration_pending":
                log("Registration accepted. Waiting for approval.")
            elif kind == "command" and message.get("command") == "IDENTIFY":
                log("SIMULATING IDENTIFY: buzzer and LEDs activated")
                await ws.send(json.dumps(identify_ack(message.get("command_id"))))
                log("IDENTIFY acknowledgement sent over registration WebSocket.")
            elif kind == "registration_approved":
                provisioning_token = message.get("provisioning_token")
                log("Registration approved. Closing registration WebSocket.")
                break
            elif kind == "error":
                raise RuntimeError(message.get("message", "Registration WebSocket error"))

    if not provisioning_token:
        log("Registration WebSocket closed without an approval token.")
        return

    credential_headers = {
        "X-Device-ID": device_id, "X-Provisioning-Token": provisioning_token,
    }
    provisioning_api = DeviceAPI(args.server, credential_headers)
    credentials_endpoint = f"provision/credentials/{device_id}/"

    # GET can be retried with the same token until the device ACKs receipt.
    credentials = await asyncio.to_thread(provisioning_api.request, "GET", credentials_endpoint)
    username = credentials.get("username")
    password = credentials.get("password")
    if not username or not password:
        raise RuntimeError("Credential response did not contain username and password.")

    await asyncio.to_thread(
        provisioning_api.request, "POST", credentials_endpoint + "ack/",
        {"device_id": device_id, "status": "credentials_received"},
    )
    log("Credential delivery acknowledged. Provisioning token is now consumed.")

    login_api = DeviceAPI(args.server)
    login = await asyncio.to_thread(
        login_api.request, "POST", "auth/login/",
        {"username": username, "password": password, "device_id": device_id},
        True,
    )
    if login.get("_http_status") == 401:
        await report_login_failure(args, device_id, username, login)
        return
    if login.get("_http_status"):
        raise RuntimeError(f"Device login failed: {login}")
    access_token = login.get("access_token")
    refresh_token = login.get("refresh_token")
    if not access_token or not refresh_token:
        raise RuntimeError("Login response did not contain access and refresh tokens.")
    log("DEVICE AUTHENTICATION SUCCESSFUL")
    print("Device ID:", device_id)
    print("Username:", username)
    print("Access token:", access_token)
    print("Refresh token:", refresh_token)

    await run_main_communication(
        args.server, device_id, access_token, refresh_token,
        username, password, args.telemetry_interval,
    )


def main():
    parser = argparse.ArgumentParser(description="WAD device registration and communication simulator")
    parser.add_argument("--server", default="http://127.0.0.1:8000/api/")
    parser.add_argument("--mac", required=True)
    parser.add_argument("--api-key", default=os.environ.get("DEVICE_API_KEY") or os.environ.get("DEVICE_REGISTRATION_KEY", ""))
    parser.add_argument("--device-type", default="WAD_DEVICE_A")
    parser.add_argument("--firmware", default="SIM-1.0")
    parser.add_argument("--telemetry-interval", type=float, default=5)
    parser.add_argument(
        "--communication-only",
        action="store_true",
        help="Connect an already-provisioned device without starting registration.",
    )
    parser.add_argument("--username", default=os.environ.get("DEVICE_USERNAME", ""))
    parser.add_argument("--password", default=os.environ.get("DEVICE_PASSWORD", ""))
    args = parser.parse_args()
    try:
        asyncio.run(run_flow(args))
    except KeyboardInterrupt:
        log("Simulator stopped by user.")
    except (urllib.error.HTTPError, urllib.error.URLError, websockets.exceptions.WebSocketException, ValueError, RuntimeError) as error:
        log(f"SIMULATOR ERROR: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()