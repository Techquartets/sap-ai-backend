"""
APScheduler integration — runs due rule schedules in-process with Django.
"""
import logging
import os
import sys

from apscheduler.schedulers.background import BackgroundScheduler
from django.db import close_old_connections

logger = logging.getLogger(__name__)

_scheduler = None


def _run_due_schedules():
    close_old_connections()
    from sap.schedule_service import process_due_schedules
    try:
        processed = process_due_schedules()
        if processed:
            logger.info('APScheduler processed %s due schedule(s)', len(processed))
    except Exception:
        logger.exception('APScheduler failed to process due schedules')


def start_scheduler():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    _scheduler = BackgroundScheduler(timezone='UTC')
    _scheduler.add_job(
        _run_due_schedules,
        'interval',
        seconds=60,
        id='process_rule_schedules',
        replace_existing=True,
        max_instances=1,
    )
    _scheduler.start()
    logger.info('APScheduler started (interval: 60s)')
    return _scheduler


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info('APScheduler stopped')
    _scheduler = None


def should_start_scheduler():
    """Avoid starting during migrations, shell, or the Django autoreloader parent."""
    if 'migrate' in sys.argv or 'makemigrations' in sys.argv:
        return False
    if 'test' in sys.argv:
        return False
    if os.environ.get('RUN_MAIN') != 'true':
        return False
    return True
