import logging
import time
import requests
from celery import shared_task
from django.utils import timezone

from devices.models import Device
from messaging.models import NotificationLog 
from messaging.providers import telegram as tg

logger = logging.getLogger(__name__)


def _retry_notification(task, device_id, text, notification_log, error, countdown=60):
    """
    Retry a temporary Telegram failure without creating another log entry.
    Leave the log as failed if the retry limit has been reached.
    """
    notification_log.error = str(error)

    if task.request.retries >= task.max_retries:
        notification_log.status = "failed"
        notification_log.save(update_fields=["status", "error"])
        logger.error(
            "Telegram retries exhausted for device=%s: %s",
            device_id,
            error,
        )
        return

    notification_log.status = "queued"
    notification_log.save(update_fields=["status", "error"])

    raise task.retry(
        exc=error,
        countdown=countdown,
        args=(device_id, text, notification_log.pk),
    )

"""Side-effect-free Celery task used by the performance test command."""





@shared_task(ignore_result=False)
def performance_probe_task(enqueued_at: float):
    """Return queue wait and execution time without touching application data."""
    started_at = time.time()
    # Keep the task intentionally small: this measures worker scheduling and
    # dispatch overhead rather than a particular application workload.
    finished_at = time.time()
    return {
        "queue_wait_ms": max(0.0, (started_at - float(enqueued_at)) * 1000.0),
        "runtime_ms": (finished_at - started_at) * 1000.0,
    }