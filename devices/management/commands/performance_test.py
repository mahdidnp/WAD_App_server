import time
import requests
from django.core.management.base import BaseCommand, CommandError

class Command(BaseCommand):
    help = "Exercise the ESP HTTP telemetry and command-polling API (requires a configured device)."
    def add_arguments(self, parser):
        parser.add_argument("--base-url", required=True, help="For example https://server.example.com")
        parser.add_argument("--device-id", required=True)
        parser.add_argument("--device-secret", required=True)
        parser.add_argument("--count", type=int, default=20)
        parser.add_argument("--timeout", type=float, default=10)
    def handle(self, *args, **o):
        if o["count"] < 1: raise CommandError("--count must be positive")
        base = o["base_url"].rstrip("/")
        auth = (o["device_id"], o["device_secret"])
        telemetry_url = base + "/api/device/telemetry/"
        poll_url = base + "/api/device/commands/poll/"
        latencies = []
        accepted = 0
        for n in range(o["count"]):
            payload = {"event": "performance_test", "sequence": n, "distance": 100 + n}
            started = time.perf_counter()
            response = requests.post(telemetry_url, json=payload, auth=auth, timeout=o["timeout"])
            latencies.append((time.perf_counter() - started) * 1000)
            if response.status_code != 202:
                raise CommandError(f"Telemetry request {n} failed: HTTP {response.status_code} {response.text[:300]}")
            accepted += 1
            requests.get(poll_url, auth=auth, timeout=o["timeout"])
        latencies.sort()
        avg = sum(latencies) / len(latencies)
        p95 = latencies[min(len(latencies)-1, int(len(latencies)*0.95))]
        self.stdout.write(self.style.SUCCESS(f"Accepted telemetry: {accepted}/{o['count']}"))
        self.stdout.write(f"HTTP telemetry latency ms: avg={avg:.2f}, min={latencies[0]:.2f}, max={latencies[-1]:.2f}, p95={p95:.2f}")
        self.stdout.write("This measures HTTP API latency, not Celery/Telegram delivery latency. Run a worker and inspect NotificationLog for end-to-end delivery tests.")
