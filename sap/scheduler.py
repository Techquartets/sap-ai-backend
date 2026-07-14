"""
APScheduler integration — runs due rule schedules in-process with Django.
"""
import logging
import os
import sys
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)

_scheduler = None
_last_tick_at = None

HEALTH_CHECK_SECONDS = 120
STALE_TICK_THRESHOLD_SECONDS = 180


def is_scheduler_healthy():
    if _scheduler is None or not _scheduler.running:
        return False
    if _last_tick_at is None:
        return False
    return (timezone.now() - _last_tick_at) <= timedelta(
        seconds=STALE_TICK_THRESHOLD_SECONDS
    )


def _run_due_schedules():
    global _last_tick_at
    close_old_connections()
    from sap.schedule_service import process_due_schedules

    try:
        processed = process_due_schedules()
        _last_tick_at = timezone.now()
        if is_scheduler_healthy():
            from sap.services.notification_service import mark_scheduler_recovered

            mark_scheduler_recovered()
        if processed:
            logger.info("APScheduler processed %s due schedule(s)", len(processed))
    except Exception:
        logger.exception("APScheduler failed to process due schedules")
        _last_tick_at = timezone.now()


def _check_scheduler_health():
    """Detect when the scheduler should be running but has stopped or stalled."""
    close_old_connections()

    from sap.models import RuleSchedule
    from sap.services.notification_service import is_scheduler_alert_active

    if is_scheduler_alert_active():
        return

    has_active_schedules = RuleSchedule.objects.filter(
        is_active=True,
        is_archived=False,
    ).exists()

    if not has_active_schedules:
        return

    now = timezone.now()
    scheduler_down = _scheduler is None or not _scheduler.running
    tick_stale = (
        _last_tick_at is None
        or (now - _last_tick_at) > timedelta(seconds=STALE_TICK_THRESHOLD_SECONDS)
    )

    if not scheduler_down and not tick_stale:
        return

    reason = (
        "The rule scheduler process has stopped unexpectedly."
        if scheduler_down
        else "The rule scheduler has not processed schedules recently and may be stalled."
    )

    try:
        from sap.services.notification_service import notify_scheduler_stopped

        notify_scheduler_stopped(reason=reason)
        logger.warning("Scheduler health alert sent: %s", reason)
    except Exception:
        logger.exception("Failed to send scheduler stopped notification")


def start_scheduler():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(
        _run_due_schedules,
        "interval",
        seconds=60,
        id="process_rule_schedules",
        replace_existing=True,
        max_instances=1,
    )
    _scheduler.add_job(
        _check_scheduler_health,
        "interval",
        seconds=HEALTH_CHECK_SECONDS,
        id="scheduler_health_check",
        replace_existing=True,
        max_instances=1,
    )
    _scheduler.start()
    logger.info("APScheduler started (interval: 60s, health check: %ss)", HEALTH_CHECK_SECONDS)
    return _scheduler


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("APScheduler stopped")
    _scheduler = None


def should_start_scheduler():
    """Avoid starting during migrations, shell, or the Django autoreloader parent."""
    if "migrate" in sys.argv or "makemigrations" in sys.argv:
        return False
    if "test" in sys.argv:
        return False
    if os.environ.get("RUN_MAIN") != "true":
        return False
    return True
