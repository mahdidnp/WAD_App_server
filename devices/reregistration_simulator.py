
import argparse
import json
import os
import urllib.error
import urllib.request
from datetime import datetime


def request(url, data):
    body = json.dumps(data).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            result = json.loads(response.read().decode())
            print(f"\nSERVER RESPONSE: HTTP {response.status}")
            print(json.dumps(result, indent=2))
            return response.status, result

    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", errors="replace")
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            result = {"detail": raw}

        print(f"\nSERVER RESPONSE: HTTP {error.code}")
        print(json.dumps(result, indent=2))
        return error.code, result


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--server", default="http://127.0.0.1:8000/api/")
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--device-type", default="WAD_DEVICE_A")
    parser.add_argument("--firmware", default="SIM-1.0")
    parser.add_argument("--device-api-key", default=os.environ.get("DEVICE_API_KEY", ""))

    args = parser.parse_args()
    base = args.server.rstrip("/") + "/"

    print("\n========== DEVICE LOGIN ==========")

    status, result = request(
        base + "auth/login/",
        {
            "username": args.username,
            "password": args.password,
        },
    )

    if status == 200:
        print("\nLogin successful. No login failure report needed.")
        return

    if status != 401:
        print("\nUnexpected login failure. Stopping.")
        return

    print("\n========== LOGIN FAILED ==========")
    print("Device is reporting a login failure.")

    print("\n========== DEVICE -> SERVER ==========")

    failure_data = {
        "device_id": args.device_id,
        "username": args.username,
        "device_type": args.device_type,
        "firmware_version": args.firmware,
    }

    print(json.dumps(failure_data, indent=2))

    report_request = urllib.request.Request(
        base + "devices/login-failures/report/",
        data=json.dumps(failure_data).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **({"X-Device-API-Key": args.device_api_key} if args.device_api_key else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(report_request, timeout=20) as response:
            status = response.status
            result = json.loads(response.read().decode())
            print(f"\nSERVER RESPONSE: HTTP {status}")
            print(json.dumps(result, indent=2))
    except urllib.error.HTTPError as error:
        status = error.code
        result = json.loads(error.read().decode() or "{}")
        print(f"\nSERVER RESPONSE: HTTP {status}")
        print(json.dumps(result, indent=2))

    if status == 202:
        print("\nLogin failure report accepted.")
        print("Timestamp:", datetime.now().astimezone().isoformat())
    else:
        print("\nLogin failure report failed. Check --device-api-key or DEVICE_API_KEY.")


if __name__ == "__main__":
    main()