# """Run isolated MQTT, Celery, PostgreSQL and command-flow load tests.

# Examples:
#     python manage.py performance_test --test telemetry --devices 100 --duration 60 --interval 5 --payload-size 256
#     python manage.py performance_test --test all --devices 50 --duration 30 --interval 2

# For command-flow tests, keep ``python manage.py run_mqtt`` running in another
# terminal. For Celery tests, keep a Celery worker running as well.
# """

# from __future__ import annotations

# import csv
# import json
# import logging
# import math
# import os
# import platform
# import resource
# import statistics
# import threading
# import time
# import uuid
# from collections import defaultdict
# from datetime import timedelta
# from pathlib import Path

# import paho.mqtt.client as mqtt
# from django.conf import settings
# from django.contrib.auth import get_user_model
# from django.core.management.base import BaseCommand, CommandError
# from django.db import connection, transaction
# from django.utils import timezone

# log = logging.getLogger(__name__)


# class Measurements:
#     """Thread-safe counters and latency samples for one run/mode."""

#     def __init__(self):
#         self._lock = threading.Lock()
#         self.counters = defaultdict(int)
#         self.latencies = defaultdict(list)
#         self.errors = []

#     def increment(self, name: str, amount: int = 1):
#         with self._lock:
#             self.counters[name] += amount

#     def observe(self, name: str, milliseconds: float):
#         with self._lock:
#             self.latencies[name].append(max(0.0, float(milliseconds)))

#     def error(self, message: str):
#         with self._lock:
#             self.errors.append(str(message))
#             self.counters["errors"] += 1

#     @staticmethod
#     def _percentile(values, percentile):
#         if not values:
#             return None
#         ordered = sorted(values)
#         index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
#         return ordered[index]

#     def as_dict(self):
#         with self._lock:
#             counters = dict(self.counters)
#             samples = {key: list(value) for key, value in self.latencies.items()}
#             errors = list(self.errors)

#         latency_summary = {}
#         for name, values in samples.items():
#             latency_summary[name] = {
#                 "count": len(values),
#                 "min_ms": min(values) if values else None,
#                 "mean_ms": statistics.fmean(values) if values else None,
#                 "p50_ms": self._percentile(values, 0.50),
#                 "p95_ms": self._percentile(values, 0.95),
#                 "p99_ms": self._percentile(values, 0.99),
#                 "max_ms": max(values) if values else None,
#             }

#         return {"counters": counters, "latencies": latency_summary, "errors": errors}


# class SimulatedESP:
#     """One simulated ESP MQTT connection."""

#     def __init__(self, device_id, broker, port, username, password, metrics, auto_ack=False):
#         self.device_id = device_id
#         self.metrics = metrics
#         self.auto_ack = auto_ack
#         self.connected = threading.Event()
#         self.subscribed = threading.Event()
#         self._publish_started = {}
#         self._lock = threading.Lock()
#         # Keep IDs below the common MQTT 3.1.1 23-character client-ID limit.
#         client_id = f"pt-{device_id[-8:]}-{uuid.uuid4().hex[:6]}"[:23]
#         self.client = mqtt.Client(
#             callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
#             client_id=client_id,
#             clean_session=True,
#         )
#         if username:
#             self.client.username_pw_set(username, password)
#         self.client.on_connect = self._on_connect
#         self.client.on_subscribe = self._on_subscribe
#         self.client.on_disconnect = self._on_disconnect
#         self.client.on_publish = self._on_publish
#         self.client.on_message = self._on_message
#         self.broker = broker
#         self.port = port

#     def _on_connect(self, client, userdata, flags, reason_code, properties):
#         if reason_code == 0:
#             self.connected.set()
#             client.subscribe(f"devices/{self.device_id}/commands", qos=1)
#             self.metrics.increment("mqtt_connections_succeeded")
#         else:
#             self.metrics.error(f"MQTT connection rejected for {self.device_id}: {reason_code}")

#     def _on_subscribe(self, client, userdata, mid, reason_code_list, properties):
#         self.subscribed.set()

#     def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
#         self.connected.clear()

#     def _on_publish(self, client, userdata, mid, reason_code, properties):
#         self.metrics.increment("mqtt_publish_acks")
#         with self._lock:
#             started = self._publish_started.pop(mid, None)
#         if started is not None:
#             self.metrics.observe("mqtt_publish_ack", (time.perf_counter() - started) * 1000)

#     def _on_message(self, client, userdata, message):
#         if not self.auto_ack:
#             return
#         try:
#             command = json.loads(message.payload.decode("utf-8"))
#             ack = {
#                 "command_id": command["command_id"],
#                 "command": command["command"],
#                 "status": "SUCCESS",
#                 "message": "Performance-test simulated ESP acknowledgment",
#             }
#             result = client.publish(
#                 f"devices/{self.device_id}/acknowledges",
#                 json.dumps(ack, separators=(",", ":")),
#                 qos=1,
#                 retain=False,
#             )
#             if result.rc != mqtt.MQTT_ERR_SUCCESS:
#                 raise RuntimeError(f"ack publish rc={result.rc}")
#             self.metrics.increment("command_acknowledgments_published")
#         except Exception as exc:
#             self.metrics.error(f"Could not acknowledge command for {self.device_id}: {exc}")

#     def connect(self, timeout=10):
#         started = time.perf_counter()
#         self.client.connect(self.broker, self.port, keepalive=30)
#         self.client.loop_start()
#         if not self.connected.wait(timeout):
#             raise TimeoutError(f"Timed out connecting simulated device {self.device_id}")
#         if not self.subscribed.wait(timeout):
#             raise TimeoutError(f"Timed out subscribing simulated device {self.device_id}")
#         self.metrics.observe("mqtt_connect", (time.perf_counter() - started) * 1000)

#     def publish(self, topic, payload, qos=1):
#         started = time.perf_counter()
#         result = self.client.publish(topic, payload, qos=qos, retain=False)
#         if result.rc != mqtt.MQTT_ERR_SUCCESS:
#             self.metrics.increment("mqtt_publish_errors")
#             self.metrics.error(f"MQTT publish failed for {self.device_id}: rc={result.rc}")
#             return
#         with self._lock:
#             self._publish_started[result.mid] = started
#         self.metrics.increment("mqtt_messages_published")

#     def disconnect(self):
#         try:
#             self.client.disconnect()
#         finally:
#             self.client.loop_stop()
#             self.connected.clear()


# class TelemetryObserver:
#     """Independent subscriber measuring broker delivery to a test observer."""

#     def __init__(self, broker, port, username, password, topic, metrics):
#         self.metrics = metrics
#         self.ready = threading.Event()
#         self.client = mqtt.Client(
#             callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
#             client_id=f"pt-observer-{uuid.uuid4().hex[:8]}",
#             clean_session=True,
#         )
#         if username:
#             self.client.username_pw_set(username, password)
#         self.client.on_connect = self._on_connect
#         self.client.on_subscribe = self._on_subscribe
#         self.client.on_message = self._on_message
#         self.broker = broker
#         self.port = port
#         self.topic = topic

#     def _on_connect(self, client, userdata, flags, reason_code, properties):
#         if reason_code == 0:
#             client.subscribe(self.topic, qos=1)
#         else:
#             self.metrics.error(f"Observer MQTT connection rejected: {reason_code}")

#     def _on_subscribe(self, client, userdata, mid, reason_code_list, properties):
#         self.ready.set()

#     def _on_message(self, client, userdata, message):
#         self.metrics.increment("telemetry_observer_received")
#         try:
#             payload = json.loads(message.payload.decode("utf-8"))
#             sent_ns = int(payload.get("sent_at_ns", 0))
#             if sent_ns:
#                 self.metrics.observe(
#                     "telemetry_broker_delivery",
#                     (time.monotonic_ns() - sent_ns) / 1_000_000,
#                 )
#         except (ValueError, TypeError, json.JSONDecodeError):
#             self.metrics.increment("telemetry_observer_invalid_payloads")

#     def start(self):
#         self.client.connect(self.broker, self.port, keepalive=30)
#         self.client.loop_start()
#         if not self.ready.wait(10):
#             raise TimeoutError("Timed out connecting telemetry observer")
#         # Allow the SUBSCRIBE packet to reach the broker before publishers start.
#         time.sleep(0.2)

#     def stop(self):
#         try:
#             self.client.disconnect()
#         finally:
#             self.client.loop_stop()


# class Command(BaseCommand):
#     help = "Run isolated MQTT, Celery, PostgreSQL and device-command performance tests."

#     TESTS = ("connections", "telemetry", "celery", "commands", "database", "all")

#     def add_arguments(self, parser):
#         parser.add_argument("--test", choices=self.TESTS, default="all")
#         parser.add_argument("--devices", type=int, default=100)
#         parser.add_argument("--duration", type=float, default=60.0, help="Duration per test mode, in seconds")
#         parser.add_argument("--interval", type=float, default=5.0, help="Telemetry/Celery interval, in seconds")
#         parser.add_argument("--payload-size", type=int, default=256, help="Approximate telemetry JSON size in bytes")
#         parser.add_argument("--reconnects", type=int, default=1, help="Reconnect cycles in connections mode")
#         parser.add_argument("--output-dir", default=None, help="Report directory (default: BASE_DIR/performance_reports)")
#         parser.add_argument("--celery-wait", type=float, default=15.0, help="Maximum seconds to wait for Celery results")
#         parser.add_argument("--command-wait", type=float, default=10.0, help="Maximum seconds to wait for command acknowledgments")

#     def handle(self, *args, **options):
#         if options["devices"] < 1:
#             raise CommandError("--devices must be at least 1")
#         if options["duration"] <= 0:
#             raise CommandError("--duration must be greater than 0")
#         if options["interval"] <= 0:
#             raise CommandError("--interval must be greater than 0")
#         if options["payload_size"] < 64:
#             raise CommandError("--payload-size must be at least 64 bytes")
#         if options["reconnects"] < 0:
#             raise CommandError("--reconnects cannot be negative")

#         self.run_id = uuid.uuid4().hex[:12]
#         self.prefix = f"perf-{self.run_id}-"
#         self.broker = os.getenv("MQTT_BROKER_HOST", "localhost")
#         self.port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
#         self.username = os.getenv("MQTT_USERNAME")
#         self.password = os.getenv("MQTT_PASSWORD")
#         self.devices_count = options["devices"]
#         self.duration = options["duration"]
#         self.interval = options["interval"]
#         self.payload_size = options["payload_size"]
#         self.output_dir = Path(options["output_dir"]) if options["output_dir"] else Path(settings.BASE_DIR) / "performance_reports"
#         self.results = {}
#         self.report_started_at = timezone.now().isoformat()
#         self.created_user_id = None
#         self.created_account_id = None

#         self.stdout.write(f"Performance run: {self.run_id}")
#         self.stdout.write(f"Mosquitto target: {self.broker}:{self.port}")
#         self.stdout.write(f"Devices: {self.devices_count}; duration per mode: {self.duration}s")

#         try:
#             selected = self.TESTS[:-1] if options["test"] == "all" else (options["test"],)
#             for mode in selected:
#                 self.stdout.write(self.style.MIGRATE_HEADING(f"Starting {mode} test"))
#                 metrics = Measurements()
#                 before = self._system_snapshot()
#                 started = time.perf_counter()
#                 try:
#                     getattr(self, f"_run_{mode}")(metrics, options)
#                 except Exception as exc:
#                     metrics.error(f"{mode} test aborted: {type(exc).__name__}: {exc}")
#                     log.exception("Performance mode %s failed", mode)
#                 elapsed = time.perf_counter() - started
#                 after = self._system_snapshot()
#                 self.results[mode] = {
#                     "duration_seconds": elapsed,
#                     **metrics.as_dict(),
#                     "system": self._system_delta(before, after),
#                 }
#                 self.stdout.write(
#                     f"{mode}: {metrics.counters.get('errors', 0)} error(s), "
#                     f"{metrics.counters.get('mqtt_messages_published', 0)} MQTT message(s) published"
#                 )
#         finally:
#             self._cleanup()

#         report = {
#             "run_id": self.run_id,
#             "started_at": self.report_started_at,
#             "configuration": {
#                 "test": options["test"],
#                 "devices": self.devices_count,
#                 "duration_seconds_per_mode": self.duration,
#                 "interval_seconds": self.interval,
#                 "payload_size_bytes_target": self.payload_size,
#                 "mqtt_broker": f"{self.broker}:{self.port}",
#             },
#             "modes": self.results,
#             "database_snapshot": self._database_snapshot(),
#         }
#         self.output_dir.mkdir(parents=True, exist_ok=True)
#         json_path = self.output_dir / f"performance-{self.run_id}.json"
#         csv_path = self.output_dir / f"performance-{self.run_id}.csv"
#         json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
#         self._write_csv(csv_path, report)
#         self.stdout.write(self.style.SUCCESS(f"JSON report: {json_path}"))
#         self.stdout.write(self.style.SUCCESS(f"CSV report:  {csv_path}"))

#     def _device_ids(self, label=""):
#         return [f"{self.prefix}{label}{index:04d}" for index in range(self.devices_count)]

#     def _clients(self, metrics, auto_ack=False, label=""):
#         clients = []
#         for device_id in self._device_ids(label):
#             client = SimulatedESP(
#                 device_id, self.broker, self.port, self.username, self.password,
#                 metrics, auto_ack=auto_ack,
#             )
#             clients.append(client)
#         return clients

#     def _connect_clients(self, clients, metrics):
#         connected = []
#         errors = []
#         lock = threading.Lock()

#         def connect_one(client):
#             try:
#                 client.connect()
#                 with lock:
#                     connected.append(client)
#             except Exception as exc:
#                 metrics.error(f"Could not connect {client.device_id}: {exc}")
#                 with lock:
#                     errors.append(client)

#         threads = [threading.Thread(target=connect_one, args=(client,), daemon=True) for client in clients]
#         for thread in threads:
#             thread.start()
#         for thread in threads:
#             thread.join(timeout=15)
#         for thread in threads:
#             if thread.is_alive():
#                 metrics.error("A simulated-client connection thread did not finish")
#         metrics.increment("simulated_devices_requested", len(clients))
#         metrics.increment("simulated_devices_connected", len(connected))
#         return connected

#     def _disconnect_clients(self, clients):
#         for client in clients:
#             try:
#                 client.disconnect()
#             except Exception as exc:
#                 log.warning("Error disconnecting simulated client %s: %s", client.device_id, exc)

#     def _run_connections(self, metrics, options):
#         clients = self._clients(metrics, label="conn-")
#         connected = self._connect_clients(clients, metrics)
#         try:
#             for cycle in range(options["reconnects"]):
#                 self._disconnect_clients(connected)
#                 metrics.increment("mqtt_disconnects", len(connected))
#                 time.sleep(min(self.interval, 1.0))
#                 connected = self._connect_clients(clients, metrics)
#                 metrics.increment("mqtt_reconnect_cycles")
#             time.sleep(self.duration)
#         finally:
#             self._disconnect_clients(clients)
#             metrics.increment("mqtt_disconnects", len(clients))

#     def _telemetry_payload(self, device_id, sequence):
#         base = {
#             "run_id": self.run_id,
#             "device_id": device_id,
#             "sequence": sequence,
#             "sent_at_ns": time.monotonic_ns(),
#             "temperature": 23.5,
#             "status": "performance-test",
#         }
#         encoded = json.dumps(base, separators=(",", ":"))
#         padding_length = max(0, self.payload_size - len(encoded.encode("utf-8")))
#         base["padding"] = "x" * padding_length
#         return json.dumps(base, separators=(",", ":"))

#     def _run_telemetry(self, metrics, options):
#         clients = self._clients(metrics, label="tel-")
#         connected = self._connect_clients(clients, metrics)
#         topic = f"devices/+/{'data'}/perf/{self.run_id}"
#         observer = TelemetryObserver(
#             self.broker, self.port, self.username, self.password, topic, metrics
#         )
#         try:
#             observer.start()
#             started = time.monotonic()
#             sequence = 0
#             while time.monotonic() - started < self.duration:
#                 tick_started = time.monotonic()
#                 for client in connected:
#                     sequence += 1
#                     payload = self._telemetry_payload(client.device_id, sequence)
#                     client.publish(
#                         f"devices/{client.device_id}/data/perf/{self.run_id}",
#                         payload,
#                         qos=1,
#                     )
#                     metrics.observe("telemetry_payload_size", len(payload.encode("utf-8")))
#                 remaining = self.interval - (time.monotonic() - tick_started)
#                 if remaining > 0:
#                     time.sleep(min(remaining, max(0.0, self.duration - (time.monotonic() - started))))
#             # Allow QoS1 delivery and observer callbacks to drain.
#             time.sleep(1.0)
#         finally:
#             observer.stop()
#             self._disconnect_clients(clients)
#         sent = metrics.counters.get("mqtt_messages_published", 0)
#         received = metrics.counters.get("telemetry_observer_received", 0)
#         metrics.counters["telemetry_observer_missing"] = max(0, sent - received)
#         metrics.counters["telemetry_messages_per_second"] = round(sent / max(self.duration, 0.001), 2)

#     def _run_celery(self, metrics, options):
#         from devices.tasks import performance_probe_task

#         pending = []
#         started = time.monotonic()
#         next_dispatch = started
#         while time.monotonic() - started < self.duration:
#             now = time.time()
#             for _ in range(self.devices_count):
#                 result = performance_probe_task.apply_async(args=[now])
#                 pending.append(result)
#                 metrics.increment("celery_tasks_submitted")
#             next_dispatch += self.interval
#             time.sleep(max(0.0, next_dispatch - time.monotonic()))

#         deadline = time.monotonic() + options["celery_wait"]
#         remaining = set(range(len(pending)))
#         while remaining and time.monotonic() < deadline:
#             completed = []
#             for index in remaining:
#                 result = pending[index]
#                 if result.ready():
#                     try:
#                         value = result.get(timeout=0)
#                         metrics.observe("celery_queue_wait", value["queue_wait_ms"])
#                         metrics.observe("celery_task_runtime", value["runtime_ms"])
#                         metrics.increment("celery_tasks_completed")
#                     except Exception as exc:
#                         metrics.error(f"Celery task {result.id} failed: {exc}")
#                     completed.append(index)
#             remaining.difference_update(completed)
#             if remaining:
#                 time.sleep(0.1)
#         metrics.increment("celery_tasks_not_finished", len(remaining))

#     def _create_command_fixtures(self):
#         from devices.models import Account, Device, DeviceCommand

#         User = get_user_model()
#         user = User.objects.create_user(
#             username=f"perf_{self.run_id}",
#             email=f"perf_{self.run_id}@invalid.example",
#             password=None,
#         )
#         self.created_user_id = user.pk
#         account = Account.objects.create(user=user)
#         self.created_account_id = account.pk
#         now = timezone.now()
#         devices = [
#             Device(
#                 device_id=device_id,
#                 name="Performance test device",
#                 owner=account,
#                 claimed_at=now,
#                 fw_version="performance-test",
#             )
#             for device_id in self._device_ids("cmd-")
#         ]
#         Device.objects.bulk_create(devices)
#         created_devices = list(Device.objects.filter(device_id__startswith=f"{self.prefix}cmd-"))
#         commands = [
#             DeviceCommand(
#                 device=device,
#                 command=DeviceCommand.CommandType.UNCLAIM,
#                 requested_by=account,
#                 notification_chat_id=None,
#                 expires_at=now + timedelta(minutes=10),
#             )
#             for device in created_devices
#         ]
#         DeviceCommand.objects.bulk_create(commands)
#         return created_devices, list(DeviceCommand.objects.filter(device__device_id__startswith=f"{self.prefix}cmd-"))

#     def _run_commands(self, metrics, options):
#         from devices.models import DeviceCommand
#         from mqtt_client.commands import publish_device_command

#         devices, commands = self._create_command_fixtures()
#         clients = self._clients(metrics, auto_ack=True, label="cmd-")
#         self._connect_clients(clients, metrics)
#         try:
#             for command in commands:
#                 started = time.perf_counter()
#                 try:
#                     # Exercises the same MQTT publisher used by the Celery task.
#                     publish_device_command(command)
#                     metrics.observe("command_publish", (time.perf_counter() - started) * 1000)
#                     metrics.increment("commands_published")
#                 except Exception as exc:
#                     metrics.error(f"Command publish failed for {command.command_id}: {exc}")

#             deadline = time.monotonic() + options["command_wait"]
#             while time.monotonic() < deadline:
#                 statuses = dict(
#                     DeviceCommand.objects.filter(
#                         device__device_id__startswith=f"{self.prefix}cmd-"
#                     ).values_list("command_id", "status")
#                 )
#                 if statuses and all(status != DeviceCommand.Status.PENDING for status in statuses.values()):
#                     break
#                 time.sleep(0.1)

#             final_statuses = list(
#                 DeviceCommand.objects.filter(
#                     device__device_id__startswith=f"{self.prefix}cmd-"
#                 ).values_list("status", flat=True)
#             )
#             metrics.increment("commands_succeeded", final_statuses.count(DeviceCommand.Status.SUCCEEDED))
#             metrics.increment("commands_failed", final_statuses.count(DeviceCommand.Status.FAILED))
#             metrics.increment("commands_still_pending", final_statuses.count(DeviceCommand.Status.PENDING))
#             if final_statuses.count(DeviceCommand.Status.PENDING):
#                 metrics.error(
#                     "Some commands were not acknowledged by the Django MQTT listener. "
#                     "Ensure `python manage.py run_mqtt` is running and subscribed."
#                 )
#         finally:
#             self._disconnect_clients(clients)

#     def _run_database(self, metrics, options):
#         from devices.models import Device

#         now = timezone.now()
#         rows = [
#             Device(
#                 device_id=device_id,
#                 name="Performance database fixture",
#                 fw_version="performance-test",
#                 last_seen_at=now,
#             )
#             for device_id in self._device_ids("db-")
#         ]
#         started = time.perf_counter()
#         Device.objects.bulk_create(rows, batch_size=500)
#         metrics.observe("database_bulk_insert", (time.perf_counter() - started) * 1000)
#         metrics.increment("database_rows_inserted", len(rows))

#         deadline = time.monotonic() + self.duration
#         while time.monotonic() < deadline:
#             started = time.perf_counter()
#             count = Device.objects.filter(device_id__startswith=f"{self.prefix}db-").count()
#             metrics.observe("database_count_query", (time.perf_counter() - started) * 1000)
#             metrics.increment("database_rows_counted", count)

#             started = time.perf_counter()
#             updated = Device.objects.filter(device_id__startswith=f"{self.prefix}db-").update(last_seen_at=timezone.now())
#             metrics.observe("database_bulk_update", (time.perf_counter() - started) * 1000)
#             metrics.increment("database_rows_updated", updated)
#             time.sleep(min(self.interval, max(0.0, deadline - time.monotonic())))

#     def _cleanup(self):
#         """Delete only rows bearing this run's unpredictable device/user prefix."""
#         try:
#             from devices.models import Account, Device
#             from messaging.models import NotificationLog

#             device_qs = Device.objects.filter(device_id__startswith=self.prefix)
#             device_ids = list(device_qs.values_list("pk", flat=True))
#             if device_ids:
#                 NotificationLog.objects.filter(device_id__in=device_ids).delete()
#                 device_qs.delete()
#             if self.created_account_id:
#                 Account.objects.filter(pk=self.created_account_id).delete()
#             if self.created_user_id:
#                 get_user_model().objects.filter(pk=self.created_user_id).delete()
#             if device_ids:
#                 self.stdout.write(f"Cleaned up {len(device_ids)} test device record(s).")
#         except Exception:
#             log.exception("Performance-test cleanup failed for run %s", self.run_id)
#             self.stderr.write(self.style.ERROR("WARNING: performance-test cleanup failed; inspect test-prefixed rows."))

#     @staticmethod
#     def _proc_memory_bytes():
#         try:
#             with open("/proc/self/statm", "r", encoding="ascii") as handle:
#                 resident_pages = int(handle.read().split()[1])
#             return resident_pages * os.sysconf("SC_PAGE_SIZE")
#         except (OSError, ValueError, IndexError):
#             return None

#     def _system_snapshot(self):
#         usage = resource.getrusage(resource.RUSAGE_SELF)
#         return {
#             "process_cpu_seconds": time.process_time(),
#             "process_rss_bytes": self._proc_memory_bytes(),
#             "max_rss_kb": usage.ru_maxrss,
#             "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None,
#         }

#     @staticmethod
#     def _system_delta(before, after):
#         return {
#             "process_cpu_seconds": round(after["process_cpu_seconds"] - before["process_cpu_seconds"], 4),
#             "process_rss_before_bytes": before["process_rss_bytes"],
#             "process_rss_after_bytes": after["process_rss_bytes"],
#             "max_rss_kb": after["max_rss_kb"],
#             "load_average_before": before["load_average"],
#             "load_average_after": after["load_average"],
#             "platform": platform.platform(),
#         }

#     @staticmethod
#     def _database_snapshot():
#         if connection.vendor != "postgresql":
#             return {"available": False, "reason": "Database is not PostgreSQL"}
#         try:
#             with connection.cursor() as cursor:
#                 cursor.execute(
#                     """SELECT numbackends, xact_commit, xact_rollback,
#                               tup_inserted, tup_updated, tup_deleted
#                        FROM pg_stat_database
#                        WHERE datname = current_database()"""
#                 )
#                 row = cursor.fetchone()
#                 cursor.execute(
#                     """SELECT
#                            COUNT(*) FILTER (WHERE granted),
#                            COUNT(*) FILTER (WHERE NOT granted)
#                        FROM pg_locks"""
#                 )
#                 lock_row = cursor.fetchone()
#                 cursor.execute(
#                     """SELECT
#                            COUNT(*) FILTER (WHERE state = 'active'),
#                            COUNT(*) FILTER (WHERE wait_event_type = 'Lock')
#                        FROM pg_stat_activity
#                        WHERE datname = current_database()"""
#                 )
#                 activity_row = cursor.fetchone()
#             if row is None:
#                 return {"available": False, "reason": "No pg_stat_database row returned"}
#             return {
#                 "available": True,
#                 "numbackends": row[0],
#                 "transactions_committed": row[1],
#                 "transactions_rolled_back": row[2],
#                 "tuples_inserted": row[3],
#                 "tuples_updated": row[4],
#                 "tuples_deleted": row[5],
#                 "granted_locks": lock_row[0],
#                 "waiting_locks": lock_row[1],
#                 "active_queries": activity_row[0],
#                 "queries_waiting_on_locks": activity_row[1],
#             }
#         except Exception as exc:
#             return {"available": False, "reason": str(exc)}

#     @staticmethod
#     def _write_csv(path, report):
#         with path.open("w", newline="", encoding="utf-8") as handle:
#             writer = csv.writer(handle)
#             writer.writerow(["mode", "section", "metric", "value", "unit"])
#             for mode, data in report["modes"].items():
#                 writer.writerow([mode, "summary", "duration_seconds", data["duration_seconds"], "seconds"])
#                 for metric, value in data.get("counters", {}).items():
#                     unit = "messages/second" if metric.endswith("_per_second") else "count"
#                     writer.writerow([mode, "counter", metric, value, unit])
#                 for metric, values in data.get("latencies", {}).items():
#                     for stat, value in values.items():
#                         writer.writerow([mode, "latency", f"{metric}.{stat}", value, "milliseconds" if stat.endswith("_ms") else "count"])
#                 for metric, value in data.get("system", {}).items():
#                     writer.writerow([mode, "system", metric, value, "bytes/seconds/platform-dependent"])
#                 for index, error in enumerate(data.get("errors", []), start=1):
#                     writer.writerow([mode, "error", f"error_{index}", error, "text"])
#             for metric, value in report.get("database_snapshot", {}).items():
#                 writer.writerow(["all", "postgresql", metric, value, "count"])

"""Run isolated MQTT, Celery, PostgreSQL and command-flow load tests.

Examples:
    python manage.py performance_test --test telemetry --devices 100 --duration 60 --interval 5 --payload-size 256
    python manage.py performance_test --test all --devices 50 --duration 30 --interval 2

For command-flow tests, keep ``python manage.py run_mqtt`` running in another
terminal. For Celery tests, keep a Celery worker running as well.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import platform
import resource
import statistics
import threading
import time
import uuid
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

import paho.mqtt.client as mqtt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

log = logging.getLogger(__name__)


class Measurements:
    """Thread-safe counters and latency samples for one run/mode."""

    def __init__(self):
        self._lock = threading.Lock()
        self.counters = defaultdict(int)
        self.latencies = defaultdict(list)
        self.errors = []

    def increment(self, name: str, amount: int = 1):
        with self._lock:
            self.counters[name] += amount

    def observe(self, name: str, milliseconds: float):
        with self._lock:
            self.latencies[name].append(max(0.0, float(milliseconds)))

    def error(self, message: str):
        with self._lock:
            self.errors.append(str(message))
            self.counters["errors"] += 1

    @staticmethod
    def _percentile(values, percentile):
        if not values:
            return None
        ordered = sorted(values)
        index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
        return ordered[index]

    def as_dict(self):
        with self._lock:
            counters = dict(self.counters)
            samples = {key: list(value) for key, value in self.latencies.items()}
            errors = list(self.errors)

        latency_summary = {}
        for name, values in samples.items():
            latency_summary[name] = {
                "count": len(values),
                "min_ms": min(values) if values else None,
                "mean_ms": statistics.fmean(values) if values else None,
                "p50_ms": self._percentile(values, 0.50),
                "p95_ms": self._percentile(values, 0.95),
                "p99_ms": self._percentile(values, 0.99),
                "max_ms": max(values) if values else None,
            }

        return {"counters": counters, "latencies": latency_summary, "errors": errors}


class SimulatedESP:
    """One simulated ESP MQTT connection."""

    def __init__(self, device_id, broker, port, username, password, metrics, auto_ack=False):
        self.device_id = device_id
        self.metrics = metrics
        self.auto_ack = auto_ack
        self.connected = threading.Event()
        self.subscribed = threading.Event()
        self._publish_started = {}
        self._lock = threading.Lock()
        # Keep IDs below the common MQTT 3.1.1 23-character client-ID limit.
        client_id = f"pt-{device_id[-8:]}-{uuid.uuid4().hex[:6]}"[:23]
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=True,
        )
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self._on_connect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_disconnect = self._on_disconnect
        self.client.on_publish = self._on_publish
        self.client.on_message = self._on_message
        self.broker = broker
        self.port = port

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            self.connected.set()
            client.subscribe(f"devices/{self.device_id}/commands", qos=1)
            self.metrics.increment("mqtt_connections_succeeded")
        else:
            self.metrics.error(f"MQTT connection rejected for {self.device_id}: {reason_code}")

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties):
        self.subscribed.set()

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        self.connected.clear()

    def _on_publish(self, client, userdata, mid, reason_code, properties):
        self.metrics.increment("mqtt_publish_acks")
        with self._lock:
            started = self._publish_started.pop(mid, None)
        if started is not None:
            self.metrics.observe("mqtt_publish_ack", (time.perf_counter() - started) * 1000)

    def _on_message(self, client, userdata, message):
        if not self.auto_ack:
            return
        try:
            command = json.loads(message.payload.decode("utf-8"))
            ack = {
                "command_id": command["command_id"],
                "command": command["command"],
                "status": "SUCCESS",
                "message": "Performance-test simulated ESP acknowledgment",
            }
            result = client.publish(
                f"devices/{self.device_id}/acknowledges",
                json.dumps(ack, separators=(",", ":")),
                qos=1,
                retain=False,
            )
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"ack publish rc={result.rc}")
            self.metrics.increment("command_acknowledgments_published")
        except Exception as exc:
            self.metrics.error(f"Could not acknowledge command for {self.device_id}: {exc}")

    def connect(self, timeout=10):
        started = time.perf_counter()
        self.client.connect(self.broker, self.port, keepalive=30)
        self.client.loop_start()
        if not self.connected.wait(timeout):
            raise TimeoutError(f"Timed out connecting simulated device {self.device_id}")
        if not self.subscribed.wait(timeout):
            raise TimeoutError(f"Timed out subscribing simulated device {self.device_id}")
        self.metrics.observe("mqtt_connect", (time.perf_counter() - started) * 1000)

    def publish(self, topic, payload, qos=1):
        started = time.perf_counter()
        result = self.client.publish(topic, payload, qos=qos, retain=False)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            self.metrics.increment("mqtt_publish_errors")
            self.metrics.error(f"MQTT publish failed for {self.device_id}: rc={result.rc}")
            return
        with self._lock:
            self._publish_started[result.mid] = started
        self.metrics.increment("mqtt_messages_published")

    def disconnect(self):
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()
            self.connected.clear()


class TelemetryObserver:
    """Independent subscriber measuring broker delivery to a test observer."""

    def __init__(self, broker, port, username, password, topic, metrics):
        self.metrics = metrics
        self.ready = threading.Event()
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"pt-observer-{uuid.uuid4().hex[:8]}",
            clean_session=True,
        )
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self._on_connect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message
        self.broker = broker
        self.port = port
        self.topic = topic

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe(self.topic, qos=1)
        else:
            self.metrics.error(f"Observer MQTT connection rejected: {reason_code}")

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties):
        self.ready.set()

    def _on_message(self, client, userdata, message):
        self.metrics.increment("telemetry_observer_received")
        try:
            payload = json.loads(message.payload.decode("utf-8"))
            sent_ns = int(payload.get("sent_at_ns", 0))
            if sent_ns:
                self.metrics.observe(
                    "telemetry_broker_delivery",
                    (time.monotonic_ns() - sent_ns) / 1_000_000,
                )
        except (ValueError, TypeError, json.JSONDecodeError):
            self.metrics.increment("telemetry_observer_invalid_payloads")

    def start(self):
        self.client.connect(self.broker, self.port, keepalive=30)
        self.client.loop_start()
        if not self.ready.wait(10):
            raise TimeoutError("Timed out connecting telemetry observer")
        # Allow the SUBSCRIBE packet to reach the broker before publishers start.
        time.sleep(0.2)

    def stop(self):
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()


class Command(BaseCommand):
    help = "Run isolated component tests or an end-to-end ESP-to-Celery telemetry pipeline test."

    TESTS = ("connections", "telemetry", "celery", "commands", "database", "pipeline", "all")

    def add_arguments(self, parser):
        parser.add_argument("--test", choices=self.TESTS, default="all")
        parser.add_argument("--devices", type=int, default=100)
        parser.add_argument("--duration", type=float, default=60.0, help="Duration per test mode, in seconds")
        parser.add_argument("--interval", type=float, default=5.0, help="Telemetry/Celery interval, in seconds")
        parser.add_argument("--payload-size", type=int, default=256, help="Approximate telemetry JSON size in bytes")
        parser.add_argument("--reconnects", type=int, default=1, help="Reconnect cycles in connections mode")
        parser.add_argument("--output-dir", default=None, help="Report directory (default: BASE_DIR/performance_reports)")
        parser.add_argument("--celery-wait", type=float, default=15.0, help="Maximum seconds to wait for Celery results")
        parser.add_argument("--command-wait", type=float, default=10.0, help="Maximum seconds to wait for command acknowledgments")

    def handle(self, *args, **options):
        if options["devices"] < 1:
            raise CommandError("--devices must be at least 1")
        if options["duration"] <= 0:
            raise CommandError("--duration must be greater than 0")
        if options["interval"] <= 0:
            raise CommandError("--interval must be greater than 0")
        if options["payload_size"] < 64:
            raise CommandError("--payload-size must be at least 64 bytes")
        if options["reconnects"] < 0:
            raise CommandError("--reconnects cannot be negative")

        self.run_id = uuid.uuid4().hex[:12]
        self.prefix = f"perf-{self.run_id}-"
        self.broker = os.getenv("MQTT_BROKER_HOST", "localhost")
        self.port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
        self.username = os.getenv("MQTT_USERNAME")
        self.password = os.getenv("MQTT_PASSWORD")
        self.devices_count = options["devices"]
        self.duration = options["duration"]
        self.interval = options["interval"]
        self.payload_size = options["payload_size"]
        self.output_dir = Path(options["output_dir"]) if options["output_dir"] else Path(settings.BASE_DIR) / "performance_reports"
        self.results = {}
        self.report_started_at = timezone.now().isoformat()
        self.created_user_ids = []
        self.created_account_ids = []

        self.stdout.write(f"Performance run: {self.run_id}")
        self.stdout.write(f"Mosquitto target: {self.broker}:{self.port}")
        self.stdout.write(f"Devices: {self.devices_count}; duration per mode: {self.duration}s")

        try:
            selected = self.TESTS[:-1] if options["test"] == "all" else (options["test"],)
            for mode in selected:
                self.stdout.write(self.style.MIGRATE_HEADING(f"Starting {mode} test"))
                metrics = Measurements()
                before = self._system_snapshot()
                started = time.perf_counter()
                try:
                    getattr(self, f"_run_{mode}")(metrics, options)
                except Exception as exc:
                    metrics.error(f"{mode} test aborted: {type(exc).__name__}: {exc}")
                    log.exception("Performance mode %s failed", mode)
                elapsed = time.perf_counter() - started
                after = self._system_snapshot()
                self.results[mode] = {
                    "duration_seconds": elapsed,
                    **metrics.as_dict(),
                    "system": self._system_delta(before, after),
                }
                self.stdout.write(
                    f"{mode}: {metrics.counters.get('errors', 0)} error(s), "
                    f"{metrics.counters.get('mqtt_messages_published', 0)} MQTT message(s) published"
                )
        finally:
            self._cleanup()

        report = {
            "run_id": self.run_id,
            "started_at": self.report_started_at,
            "configuration": {
                "test": options["test"],
                "devices": self.devices_count,
                "duration_seconds_per_mode": self.duration,
                "interval_seconds": self.interval,
                "payload_size_bytes_target": self.payload_size,
                "mqtt_broker": f"{self.broker}:{self.port}",
            },
            "modes": self.results,
            "database_snapshot": self._database_snapshot(),
        }
        self.output_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.output_dir / f"performance-{self.run_id}.json"
        csv_path = self.output_dir / f"performance-{self.run_id}.csv"
        json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        self._write_csv(csv_path, report)
        self.stdout.write(self.style.SUCCESS(f"JSON report: {json_path}"))
        self.stdout.write(self.style.SUCCESS(f"CSV report:  {csv_path}"))

    def _device_ids(self, label=""):
        return [f"{self.prefix}{label}{index:04d}" for index in range(self.devices_count)]

    def _clients(self, metrics, auto_ack=False, label=""):
        clients = []
        for device_id in self._device_ids(label):
            client = SimulatedESP(
                device_id, self.broker, self.port, self.username, self.password,
                metrics, auto_ack=auto_ack,
            )
            clients.append(client)
        return clients

    def _connect_clients(self, clients, metrics):
        connected = []
        errors = []
        lock = threading.Lock()

        def connect_one(client):
            try:
                client.connect()
                with lock:
                    connected.append(client)
            except Exception as exc:
                metrics.error(f"Could not connect {client.device_id}: {exc}")
                with lock:
                    errors.append(client)

        threads = [threading.Thread(target=connect_one, args=(client,), daemon=True) for client in clients]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        for thread in threads:
            if thread.is_alive():
                metrics.error("A simulated-client connection thread did not finish")
        metrics.increment("simulated_devices_requested", len(clients))
        metrics.increment("simulated_devices_connected", len(connected))
        return connected

    def _disconnect_clients(self, clients):
        for client in clients:
            try:
                client.disconnect()
            except Exception as exc:
                log.warning("Error disconnecting simulated client %s: %s", client.device_id, exc)

    def _run_connections(self, metrics, options):
        clients = self._clients(metrics, label="conn-")
        connected = self._connect_clients(clients, metrics)
        try:
            for cycle in range(options["reconnects"]):
                self._disconnect_clients(connected)
                metrics.increment("mqtt_disconnects", len(connected))
                time.sleep(min(self.interval, 1.0))
                connected = self._connect_clients(clients, metrics)
                metrics.increment("mqtt_reconnect_cycles")
            time.sleep(self.duration)
        finally:
            self._disconnect_clients(clients)
            metrics.increment("mqtt_disconnects", len(clients))

    def _telemetry_payload(self, device_id, sequence):
        base = {
            "run_id": self.run_id,
            "device_id": device_id,
            "sequence": sequence,
            "sent_at_ns": time.monotonic_ns(),
            "temperature": 23.5,
            "status": "performance-test",
        }
        encoded = json.dumps(base, separators=(",", ":"))
        padding_length = max(0, self.payload_size - len(encoded.encode("utf-8")))
        base["padding"] = "x" * padding_length
        return json.dumps(base, separators=(",", ":"))

    def _run_telemetry(self, metrics, options):
        clients = self._clients(metrics, label="tel-")
        connected = self._connect_clients(clients, metrics)
        topic = f"devices/+/{'data'}/perf/{self.run_id}"
        observer = TelemetryObserver(
            self.broker, self.port, self.username, self.password, topic, metrics
        )
        try:
            observer.start()
            started = time.monotonic()
            sequence = 0
            while time.monotonic() - started < self.duration:
                tick_started = time.monotonic()
                for client in connected:
                    sequence += 1
                    payload = self._telemetry_payload(client.device_id, sequence)
                    client.publish(
                        f"devices/{client.device_id}/data/perf/{self.run_id}",
                        payload,
                        qos=1,
                    )
                    metrics.observe("telemetry_payload_size", len(payload.encode("utf-8")))
                remaining = self.interval - (time.monotonic() - tick_started)
                if remaining > 0:
                    time.sleep(min(remaining, max(0.0, self.duration - (time.monotonic() - started))))
            # Allow QoS1 delivery and observer callbacks to drain.
            time.sleep(1.0)
        finally:
            observer.stop()
            self._disconnect_clients(clients)
        sent = metrics.counters.get("mqtt_messages_published", 0)
        received = metrics.counters.get("telemetry_observer_received", 0)
        metrics.counters["telemetry_observer_missing"] = max(0, sent - received)
        metrics.counters["telemetry_messages_per_second"] = round(sent / max(self.duration, 0.001), 2)

    def _run_celery(self, metrics, options):
        from devices.tasks import performance_probe_task

        pending = []
        started = time.monotonic()
        next_dispatch = started
        while time.monotonic() - started < self.duration:
            now = time.time()
            for _ in range(self.devices_count):
                result = performance_probe_task.apply_async(args=[now])
                pending.append(result)
                metrics.increment("celery_tasks_submitted")
            next_dispatch += self.interval
            time.sleep(max(0.0, next_dispatch - time.monotonic()))

        deadline = time.monotonic() + options["celery_wait"]
        remaining = set(range(len(pending)))
        while remaining and time.monotonic() < deadline:
            completed = []
            for index in remaining:
                result = pending[index]
                if result.ready():
                    try:
                        value = result.get(timeout=0)
                        metrics.observe("celery_queue_wait", value["queue_wait_ms"])
                        metrics.observe("celery_task_runtime", value["runtime_ms"])
                        metrics.increment("celery_tasks_completed")
                    except Exception as exc:
                        metrics.error(f"Celery task {result.id} failed: {exc}")
                    completed.append(index)
            remaining.difference_update(completed)
            if remaining:
                time.sleep(0.1)
        metrics.increment("celery_tasks_not_finished", len(remaining))

    def _create_command_fixtures(self):
        from devices.models import Account, Device, DeviceCommand

        User = get_user_model()
        user = User.objects.create_user(
            username=f"perf_{self.run_id}",
            email=f"perf_{self.run_id}@invalid.example",
            password=None,
        )
        self.created_user_ids.append(user.pk)
        account = Account.objects.create(user=user)
        self.created_account_ids.append(account.pk)
        now = timezone.now()
        devices = [
            Device(
                device_id=device_id,
                name="Performance test device",
                owner=account,
                claimed_at=now,
                fw_version="performance-test",
            )
            for device_id in self._device_ids("cmd-")
        ]
        Device.objects.bulk_create(devices)
        created_devices = list(Device.objects.filter(device_id__startswith=f"{self.prefix}cmd-"))
        commands = [
            DeviceCommand(
                device=device,
                command=DeviceCommand.CommandType.UNCLAIM,
                requested_by=account,
                notification_chat_id=None,
                expires_at=now + timedelta(minutes=10),
            )
            for device in created_devices
        ]
        DeviceCommand.objects.bulk_create(commands)
        return created_devices, list(DeviceCommand.objects.filter(device__device_id__startswith=f"{self.prefix}cmd-"))

    def _run_commands(self, metrics, options):
        from devices.models import DeviceCommand
        from mqtt_client.commands import publish_device_command

        devices, commands = self._create_command_fixtures()
        clients = self._clients(metrics, auto_ack=True, label="cmd-")
        self._connect_clients(clients, metrics)
        try:
            for command in commands:
                started = time.perf_counter()
                try:
                    # Exercises the same MQTT publisher used by the Celery task.
                    publish_device_command(command)
                    metrics.observe("command_publish", (time.perf_counter() - started) * 1000)
                    metrics.increment("commands_published")
                except Exception as exc:
                    metrics.error(f"Command publish failed for {command.command_id}: {exc}")

            deadline = time.monotonic() + options["command_wait"]
            while time.monotonic() < deadline:
                statuses = dict(
                    DeviceCommand.objects.filter(
                        device__device_id__startswith=f"{self.prefix}cmd-"
                    ).values_list("command_id", "status")
                )
                if statuses and all(status != DeviceCommand.Status.PENDING for status in statuses.values()):
                    break
                time.sleep(0.1)

            final_statuses = list(
                DeviceCommand.objects.filter(
                    device__device_id__startswith=f"{self.prefix}cmd-"
                ).values_list("status", flat=True)
            )
            metrics.increment("commands_succeeded", final_statuses.count(DeviceCommand.Status.SUCCEEDED))
            metrics.increment("commands_failed", final_statuses.count(DeviceCommand.Status.FAILED))
            metrics.increment("commands_still_pending", final_statuses.count(DeviceCommand.Status.PENDING))
            if final_statuses.count(DeviceCommand.Status.PENDING):
                metrics.error(
                    "Some commands were not acknowledged by the Django MQTT listener. "
                    "Ensure `python manage.py run_mqtt` is running and subscribed."
                )
        finally:
            self._disconnect_clients(clients)

    def _create_pipeline_fixtures(self):
        """Create real Device rows with no Telegram destination.

        The normal telemetry task will therefore execute its real no-chat
        notification path and persist NotificationLog records without making
        an external Telegram API request.
        """
        from devices.models import Account, Device

        User = get_user_model()
        user = User.objects.create_user(
            username=f"perf_pipe_{self.run_id}",
            email=f"perf_pipe_{self.run_id}@invalid.example",
            password=None,
        )
        self.created_user_ids.append(user.pk)
        account = Account.objects.create(user=user)
        self.created_account_ids.append(account.pk)

        now = timezone.now()
        device_ids = self._device_ids("pipe-")
        Device.objects.bulk_create([
            Device(
                device_id=device_id,
                name="Performance pipeline device",
                owner=account,
                claimed_at=now,
                fw_version="performance-test",
            )
            for device_id in device_ids
        ], batch_size=500)
        devices = list(Device.objects.filter(device_id__in=device_ids).order_by("device_id"))
        return devices

    @staticmethod
    def _notification_log_queryset(device_pks):
        """Return logs for only the pipeline fixtures, tolerating model naming."""
        from messaging.models import NotificationLog

        # The project's cleanup path already relates NotificationLog.device_id
        # to Device primary keys. Keep this query scoped to this run's fixtures.
        return NotificationLog.objects.filter(device_id__in=device_pks)

    def _run_pipeline(self, metrics, options):
        """Exercise ESP -> Mosquitto -> run_mqtt -> Celery -> notification task.

        Unlike the standalone telemetry test, this mode measures the real
        Django listener and send_telegram_task outcome. Test accounts have no
        Telegram chat ID, so the task records its normal dropped/no-chat result
        instead of sending a real Telegram message.
        """
        from messaging.models import NotificationLog

        devices = self._create_pipeline_fixtures()
        device_pks = [device.pk for device in devices]
        device_ids = [device.device_id for device in devices]
        clients = self._clients(metrics, label="pipe-")

        # Baseline is zero for these newly created devices, but take a scoped
        # snapshot so the report remains correct if model hooks create logs.
        baseline_log_ids = set(
            self._notification_log_queryset(device_pks).values_list("pk", flat=True)
        )
        connected = self._connect_clients(clients, metrics)
        if len(connected) != len(clients):
            metrics.error(
                f"Only {len(connected)}/{len(clients)} simulated ESP clients connected"
            )

        topic_suffix = f"perf/{self.run_id}"
        expected = 0
        sequence = 0
        first_round_published_at = {}
        started = time.monotonic()
        wall_started = timezone.now()
        try:
            # One round per interval: every connected ESP sends one telemetry
            # event, exactly as the real listener's devices/<id>/data/# route
            # expects. The listener must be running in another terminal.
            while time.monotonic() - started < self.duration:
                tick_started = time.monotonic()
                for client in connected:
                    sequence += 1
                    payload_obj = {
                        "run_id": self.run_id,
                        "device_id": client.device_id,
                        "sequence": sequence,
                        "sent_at_ns": time.monotonic_ns(),
                        "temperature": 23.5,
                        "status": "performance-test",
                        "padding": "x" * max(0, self.payload_size - 180),
                    }
                    payload = json.dumps(payload_obj, separators=(",", ":"))
                    first_round_published_at.setdefault(client.device_id, timezone.now())
                    before = metrics.counters.get("mqtt_messages_published", 0)
                    client.publish(
                        f"devices/{client.device_id}/data/{topic_suffix}",
                        payload,
                        qos=1,
                    )
                    if metrics.counters.get("mqtt_messages_published", 0) > before:
                        expected += 1
                    metrics.observe("pipeline_payload_size", len(payload.encode("utf-8")))
                remaining = self.interval - (time.monotonic() - tick_started)
                if remaining > 0:
                    time.sleep(min(remaining, max(0.0, self.duration - (time.monotonic() - started))))

            metrics.increment("pipeline_messages_published", expected)
            metrics.increment("pipeline_devices_with_fixtures", len(devices))
            metrics.increment("pipeline_connected_devices", len(connected))

            # Wait for the actual notification task to persist its outcome.
            # A notification log is written for each handled telemetry event
            # when the test account has no Telegram chat configured.
            deadline = time.monotonic() + options["celery_wait"]
            observed_ids = set()
            while time.monotonic() < deadline:
                observed_ids = set(
                    self._notification_log_queryset(device_pks)
                    .exclude(pk__in=baseline_log_ids)
                    .values_list("pk", flat=True)
                )
                if len(observed_ids) >= expected:
                    break
                time.sleep(0.2)

            logs = list(
                self._notification_log_queryset(device_pks)
                .exclude(pk__in=baseline_log_ids)
            )
            completed = len(logs)
            metrics.increment("pipeline_notification_logs_created", completed)
            metrics.increment("pipeline_messages_not_accounted_for", max(0, expected - completed))
            metrics.increment("pipeline_unexpected_extra_notification_logs", max(0, completed - expected))
            metrics.increment("pipeline_notifications_per_second", round(completed / max(self.duration, 0.001)))

            # Summarize status/outcome fields without assuming a particular
            # enum or field spelling in NotificationLog.
            field_names = {field.name for field in NotificationLog._meta.get_fields()}
            outcome_field = next((name for name in ("status", "result", "state") if name in field_names), None)
            if outcome_field:
                outcomes = {}
                for value in logs:
                    key = str(getattr(value, outcome_field, "unknown"))
                    outcomes[key] = outcomes.get(key, 0) + 1
                for outcome, count in outcomes.items():
                    safe_key = "".join(ch if ch.isalnum() else "_" for ch in outcome.lower())[:40]
                    metrics.increment(f"pipeline_notification_outcome_{safe_key}", count)

            # Approximate first-event end-to-end latency using the first log
            # timestamp per device. This spans MQTT listener + Celery queue +
            # task execution + DB persistence, not Telegram network delivery.
            created_field = next((name for name in ("created_at", "created", "timestamp") if name in field_names), None)
            if created_field:
                first_log_by_device = {}
                for log_row in logs:
                    device_fk_id = getattr(log_row, "device_id", None)
                    created_at = getattr(log_row, created_field, None)
                    if device_fk_id is not None and created_at is not None:
                        previous = first_log_by_device.get(device_fk_id)
                        if previous is None or created_at < previous:
                            first_log_by_device[device_fk_id] = created_at
                for device in devices:
                    first_log = first_log_by_device.get(device.pk)
                    published_at = first_round_published_at.get(device.device_id)
                    if first_log and published_at:
                        metrics.observe(
                            "pipeline_first_notification_completion",
                            max(0.0, (first_log - published_at).total_seconds() * 1000),
                        )

            if completed == 0:
                metrics.error(
                    "No NotificationLog records were created. Verify run_mqtt is running, "
                    "Celery worker is running, and telemetry topics/payloads match the listener."
                )
            elif completed < expected:
                metrics.error(
                    f"Only {completed}/{expected} telemetry events reached notification-log persistence "
                    f"within --celery-wait={options['celery_wait']}s."
                )
        finally:
            self._disconnect_clients(clients)

    def _run_database(self, metrics, options):
        from devices.models import Device

        now = timezone.now()
        rows = [
            Device(
                device_id=device_id,
                name="Performance database fixture",
                fw_version="performance-test",
                last_seen_at=now,
            )
            for device_id in self._device_ids("db-")
        ]
        started = time.perf_counter()
        Device.objects.bulk_create(rows, batch_size=500)
        metrics.observe("database_bulk_insert", (time.perf_counter() - started) * 1000)
        metrics.increment("database_rows_inserted", len(rows))

        deadline = time.monotonic() + self.duration
        while time.monotonic() < deadline:
            started = time.perf_counter()
            count = Device.objects.filter(device_id__startswith=f"{self.prefix}db-").count()
            metrics.observe("database_count_query", (time.perf_counter() - started) * 1000)
            metrics.increment("database_rows_counted", count)

            started = time.perf_counter()
            updated = Device.objects.filter(device_id__startswith=f"{self.prefix}db-").update(last_seen_at=timezone.now())
            metrics.observe("database_bulk_update", (time.perf_counter() - started) * 1000)
            metrics.increment("database_rows_updated", updated)
            time.sleep(min(self.interval, max(0.0, deadline - time.monotonic())))

    def _cleanup(self):
        """Delete only rows bearing this run's unpredictable device/user prefix."""
        try:
            from devices.models import Account, Device
            from messaging.models import NotificationLog

            device_qs = Device.objects.filter(device_id__startswith=self.prefix)
            device_ids = list(device_qs.values_list("pk", flat=True))
            if device_ids:
                NotificationLog.objects.filter(device_id__in=device_ids).delete()
                device_qs.delete()
            if self.created_account_ids:
                Account.objects.filter(pk__in=self.created_account_ids).delete()
            if self.created_user_ids:
                get_user_model().objects.filter(pk__in=self.created_user_ids).delete()
            if device_ids:
                self.stdout.write(f"Cleaned up {len(device_ids)} test device record(s).")
        except Exception:
            log.exception("Performance-test cleanup failed for run %s", self.run_id)
            self.stderr.write(self.style.ERROR("WARNING: performance-test cleanup failed; inspect test-prefixed rows."))

    @staticmethod
    def _proc_memory_bytes():
        try:
            with open("/proc/self/statm", "r", encoding="ascii") as handle:
                resident_pages = int(handle.read().split()[1])
            return resident_pages * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            return None

    def _system_snapshot(self):
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return {
            "process_cpu_seconds": time.process_time(),
            "process_rss_bytes": self._proc_memory_bytes(),
            "max_rss_kb": usage.ru_maxrss,
            "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None,
        }

    @staticmethod
    def _system_delta(before, after):
        return {
            "process_cpu_seconds": round(after["process_cpu_seconds"] - before["process_cpu_seconds"], 4),
            "process_rss_before_bytes": before["process_rss_bytes"],
            "process_rss_after_bytes": after["process_rss_bytes"],
            "max_rss_kb": after["max_rss_kb"],
            "load_average_before": before["load_average"],
            "load_average_after": after["load_average"],
            "platform": platform.platform(),
        }

    @staticmethod
    def _database_snapshot():
        if connection.vendor != "postgresql":
            return {"available": False, "reason": "Database is not PostgreSQL"}
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT numbackends, xact_commit, xact_rollback,
                              tup_inserted, tup_updated, tup_deleted
                       FROM pg_stat_database
                       WHERE datname = current_database()"""
                )
                row = cursor.fetchone()
                cursor.execute(
                    """SELECT
                           COUNT(*) FILTER (WHERE granted),
                           COUNT(*) FILTER (WHERE NOT granted)
                       FROM pg_locks"""
                )
                lock_row = cursor.fetchone()
                cursor.execute(
                    """SELECT
                           COUNT(*) FILTER (WHERE state = 'active'),
                           COUNT(*) FILTER (WHERE wait_event_type = 'Lock')
                       FROM pg_stat_activity
                       WHERE datname = current_database()"""
                )
                activity_row = cursor.fetchone()
            if row is None:
                return {"available": False, "reason": "No pg_stat_database row returned"}
            return {
                "available": True,
                "numbackends": row[0],
                "transactions_committed": row[1],
                "transactions_rolled_back": row[2],
                "tuples_inserted": row[3],
                "tuples_updated": row[4],
                "tuples_deleted": row[5],
                "granted_locks": lock_row[0],
                "waiting_locks": lock_row[1],
                "active_queries": activity_row[0],
                "queries_waiting_on_locks": activity_row[1],
            }
        except Exception as exc:
            return {"available": False, "reason": str(exc)}

    @staticmethod
    def _write_csv(path, report):
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["mode", "section", "metric", "value", "unit"])
            for mode, data in report["modes"].items():
                writer.writerow([mode, "summary", "duration_seconds", data["duration_seconds"], "seconds"])
                for metric, value in data.get("counters", {}).items():
                    unit = "messages/second" if metric.endswith("_per_second") else "count"
                    writer.writerow([mode, "counter", metric, value, unit])
                for metric, values in data.get("latencies", {}).items():
                    for stat, value in values.items():
                        writer.writerow([mode, "latency", f"{metric}.{stat}", value, "milliseconds" if stat.endswith("_ms") else "count"])
                for metric, value in data.get("system", {}).items():
                    writer.writerow([mode, "system", metric, value, "bytes/seconds/platform-dependent"])
                for index, error in enumerate(data.get("errors", []), start=1):
                    writer.writerow([mode, "error", f"error_{index}", error, "text"])
            for metric, value in report.get("database_snapshot", {}).items():
                writer.writerow(["all", "postgresql", metric, value, "count"])