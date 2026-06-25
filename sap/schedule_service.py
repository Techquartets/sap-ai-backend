"""
Rule schedule helpers: cron expression building, due-check logic, and execution.
"""
from datetime import datetime, time, timedelta, date
from uuid import uuid4
from django.utils import timezone
from .models import Rule, RuleExecution, RuleSchedule, RuleSimulation

import logging
import sys

logger = logging.getLogger(__name__)


def _configure_schedule_logger():
    """
    Django's default logging only emits WARNING+ to the console, so schedule
    INFO lines are silently dropped. Attach a stdout handler for runserver /
    management-command visibility.
    """
    if getattr(_configure_schedule_logger, '_done', False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter('[schedule] %(message)s'))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    _configure_schedule_logger._done = True


_configure_schedule_logger()

# Map day-of-week codes to Python weekday (Monday=0)
WEEKDAY_MAP = {
    'MON': 0, 'TUE': 1, 'WED': 2, 'THU': 3,
    'FRI': 4, 'SAT': 5, 'SUN': 6,
}

FREQUENCY_LABELS = {
    'DAILY': 'Daily',
    'WEEKLY': 'Weekly',
    'MONTHLY': 'Monthly',
}

def _parse_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()

def build_cron_expression(schedule_type, frequency=None, day_of_week=None, day_of_month=None, run_time=None):
    """Build a standard 5-field cron expression for documentation/storage."""
    if schedule_type == 'ONE_TIME':
        return ''

    minute = run_time.minute if run_time else 0
    hour = run_time.hour if run_time else 0

    if frequency == 'DAILY':
        return f'{minute} {hour} * * *'
    if frequency == 'WEEKLY' and day_of_week:
        cron_dow = {'SUN': 0, 'MON': 1, 'TUE': 2, 'WED': 3, 'THU': 4, 'FRI': 5, 'SAT': 6}
        return f'{minute} {hour} * * {cron_dow.get(day_of_week, 1)}'
    if frequency == 'MONTHLY' and day_of_month:
        return f'{minute} {hour} {day_of_month} * *'
    return f'{minute} {hour} * * *'

def _schedule_run_time(schedule):
    """Clock time for all runs — taken from when the schedule was created."""
    if schedule.created_at:
        return timezone.localtime(schedule.created_at).time().replace(microsecond=0)
    return timezone.localtime(timezone.now()).time().replace(microsecond=0)

def _at_run_time(run_date, run_time, tz):
    return timezone.make_aware(datetime.combine(run_date, run_time), tz)

def compute_next_run_at(schedule, after=None):
    """Compute the next run datetime for a schedule."""
    now = after or timezone.now()
    tz = timezone.get_current_timezone()
    run_time = _schedule_run_time(schedule)

    if schedule.schedule_type == 'ONE_TIME':
        if schedule.from_date:
            candidate = _at_run_time(schedule.from_date, run_time, tz)
            if candidate > now:
                return candidate
            if schedule.to_date:
                end = _at_run_time(
                    schedule.to_date,
                    time(23, 59, 59),
                    tz,
                )
                if now <= end:
                    return now
        return None

    if schedule.end_date and now.date() > schedule.end_date:
        return None

    local_now = timezone.localtime(now, tz)
    today = local_now.date()

    if schedule.frequency == 'DAILY':
        candidate = _at_run_time(today, run_time, tz)
        if candidate <= now:
            candidate = _at_run_time(today + timedelta(days=1), run_time, tz)
        if schedule.end_date and candidate.date() > schedule.end_date:
            return None
        return candidate

    if schedule.frequency == 'WEEKLY' and schedule.day_of_week:
        target_weekday = WEEKDAY_MAP.get(schedule.day_of_week, 0)
        days_ahead = (target_weekday - today.weekday()) % 7
        run_date = today + timedelta(days=days_ahead)
        candidate = _at_run_time(run_date, run_time, tz)
        if candidate <= now:
            run_date = run_date + timedelta(days=7)
            candidate = _at_run_time(run_date, run_time, tz)
        if schedule.end_date and candidate.date() > schedule.end_date:
            return None
        return candidate

    if schedule.frequency == 'MONTHLY' and schedule.day_of_month:
        import calendar
        year, month = today.year, today.month
        day = min(schedule.day_of_month, calendar.monthrange(year, month)[1])
        run_date = today.replace(day=day)
        candidate = _at_run_time(run_date, run_time, tz)
        if candidate <= now:
            month += 1
            if month > 12:
                month, year = 1, year + 1
            day = min(schedule.day_of_month, calendar.monthrange(year, month)[1])
            run_date = datetime(year, month, day).date()
            candidate = _at_run_time(run_date, run_time, tz)
        if schedule.end_date and candidate.date() > schedule.end_date:
            return None
        return candidate

    return None

def _initial_next_run_at(schedule):
    """
    Set the first run time for a newly created recurring schedule.
    Daily always runs immediately. Weekly/monthly only run immediately when
    today's weekday or day-of-month matches the schedule configuration.
    """
    if schedule.schedule_type != 'RECURRING':
        return compute_next_run_at(schedule)

    if schedule.frequency == 'DAILY':
        return timezone.now()

    created_local = timezone.localtime(schedule.created_at)
    today = created_local.date()

    if schedule.frequency == 'WEEKLY' and schedule.day_of_week:
        target_weekday = WEEKDAY_MAP.get(schedule.day_of_week, 0)
        if today.weekday() == target_weekday:
            return timezone.now()
        return compute_next_run_at(schedule)

    if schedule.frequency == 'MONTHLY' and schedule.day_of_month:
        if today.day == schedule.day_of_month:
            return timezone.now()
        return compute_next_run_at(schedule)

    return compute_next_run_at(schedule)

def is_schedule_due(schedule, now=None):
    """Return True if the schedule should run now."""
    now = now or timezone.now()

    if not schedule.is_active:
        return False

    if schedule.schedule_type == 'RECURRING' and schedule.end_date and now.date() > schedule.end_date:
        return False

    if schedule.next_run_at and now >= schedule.next_run_at:
        return True

    if schedule.schedule_type == 'ONE_TIME':
        if not schedule.from_date:
            return False
        run_time = _schedule_run_time(schedule)
        tz = timezone.get_current_timezone()
        start = _at_run_time(schedule.from_date, run_time, tz)
        if schedule.to_date:
            end = _at_run_time(schedule.to_date, time(23, 59, 59), tz)
            return start <= now <= end and schedule.last_run_at is None
        return now >= start and schedule.last_run_at is None

    return False

def _get_cds_params_for_rule(rule, schedule=None):
    """
    Reuse CDS parameter values from the most recent live simulation for this rule.
    Falls back to the latest simulation with stored params if no live run exists.
    """
    sims = RuleSimulation.objects.filter(rule=rule).order_by('-run_at')

    candidates = []
    if schedule and schedule.environment:
        candidates.append(
            sims.filter(mode='live', environment=schedule.environment)
            .exclude(dynamic_params={})
            .first()
        )
    candidates.append(sims.filter(mode='live').exclude(dynamic_params={}).first())
    candidates.append(sims.exclude(dynamic_params={}).first())

    for sim in candidates:
        if sim and sim.dynamic_params:
            return {
                str(k): v for k, v in sim.dynamic_params.items()
                if v not in (None, '')
            }

    return {}

def _resolve_parameter_values(rule_ids, environment, payload_params=None):
    """Build per-rule CDS parameter map for a new schedule."""
    if payload_params is not None:
        if isinstance(payload_params, dict):
            return payload_params
        raise ValueError('parameterValues must be an object')

    stub = type('_ScheduleStub', (), {'environment': environment})()
    resolved = {}
    missing = []

    for rule_id in rule_ids:
        try:
            rule = Rule.objects.get(id=rule_id)
        except Rule.DoesNotExist:
            missing.append(rule_id)
            continue

        params = _get_cds_params_for_rule(rule, stub)
        if params:
            resolved[str(rule_id)] = params
        else:
            missing.append(rule_id)

    if missing:
        raise ValueError(
            'No CDS parameters found for rule(s): '
            + ', '.join(missing)
            + '. Run a live simulation with CDS parameters before scheduling.'
        )

    return resolved

def _cds_params_for_scheduled_rule(schedule, rule):
    """Use stored schedule params, falling back to the latest simulation."""
    stored = schedule.parameter_values or {}
    if isinstance(stored, dict):
        for key in (rule.id, str(rule.id)):
            rule_params = stored.get(key)
            if isinstance(rule_params, dict) and rule_params:
                return rule_params
        if stored and not any(str(key).startswith('RULE') for key in stored):
            return stored
    return _get_cds_params_for_rule(rule, schedule)

def execute_scheduled_rules(schedule):
    """Run the scheduled action: fetch anomalies from SAP for each rule."""
    import json
    from django.test import RequestFactory
    from sap.views import get_detected_anomalies

    results = []
    factory = RequestFactory()

    for rule_id in schedule.rule_ids:
        try:
            rule = Rule.objects.get(id=rule_id)
        except Rule.DoesNotExist:
            results.append({'ruleId': rule_id, 'status': 'FAILED', 'error': 'Rule not found'})
            continue

        try:
            cds_params = _cds_params_for_scheduled_rule(schedule, rule)
            if not cds_params:
                raise ValueError(
                    'No CDS parameters found for this rule. '
                    'Run a live simulation with CDS parameters before scheduling.'
                )
            query_params = {
                'rule_id': rule_id,
                'persist': '1',
                'limit': '100',
                **cds_params,
            }
            request = factory.get('/sap/anomalies/detected/', query_params)
            response = get_detected_anomalies(request)
            payload = json.loads(response.content)

            if payload.get('status') != 'success':
                raise ValueError(payload.get('message', 'Anomaly fetch failed'))

            anomalies = payload.get('anomalies') or []

            case_ids = [a.get('caseId') for a in anomalies]
            logger.info(
                'Rule %s: %d anomaly(ies) — cases: %s',
                rule_id,
                len(anomalies),
                case_ids,
            )

            RuleExecution.objects.create(
                rule=rule,
                total_transactions_scanned=payload.get('total_records', 0),
                suspicious_transactions_count=len(anomalies),
                status='SUCCESS',
                error_message=f'Scheduled run in {schedule.environment}: {len(anomalies)} anomaly(ies)',
            )
            results.append({
                'ruleId': rule_id,
                'status': 'SUCCESS',
                'environment': schedule.environment,
                'anomalyCount': len(anomalies),
                'anomalies': anomalies,
            })
        except Exception as exc:
            logger.error('Rule %s failed: %s', rule_id, exc)
            RuleExecution.objects.create(
                rule=rule,
                status='FAILED',
                error_message=str(exc),
            )
            results.append({'ruleId': rule_id, 'status': 'FAILED', 'error': str(exc)})

    return results

def process_due_schedules():
    """Process all due schedules. Called by the cron management command."""
    _configure_schedule_logger()
    now = timezone.now()
    due_schedules = RuleSchedule.objects.filter(is_active=True)
    processed = []

    for schedule in due_schedules:
        if not is_schedule_due(schedule, now):
            continue

        logger.info('=' * 60)
        logger.info(
            'Running schedule %s | env=%s | rules=%s',
            schedule.id,
            schedule.environment,
            schedule.rule_ids,
        )

        run_results = execute_scheduled_rules(schedule)
        schedule.last_run_at = now

        success_count = sum(1 for r in run_results if r.get('status') == 'SUCCESS')
        failed_count = sum(1 for r in run_results if r.get('status') == 'FAILED')
        logger.info(
            'Schedule %s complete: %d succeeded, %d failed',
            schedule.id,
            success_count,
            failed_count,
        )
        logger.info('=' * 60)

        if schedule.schedule_type == 'ONE_TIME':
            schedule.is_active = False
            schedule.next_run_at = None
        else:
            schedule.next_run_at = compute_next_run_at(schedule, now + timedelta(seconds=1))
            if schedule.next_run_at is None:
                schedule.is_active = False

        schedule.save(update_fields=['last_run_at', 'next_run_at', 'is_active', 'updated_at'])
        processed.append({
            'scheduleId': schedule.id,
            'results': run_results,
        })

    return processed

def create_schedule_from_payload(payload):
    """Validate and persist a new RuleSchedule from API payload."""
    rule_ids = payload.get('ruleIds') or []
    schedule_type = payload.get('type', 'ONE_TIME')
    environment = (payload.get('environment') or '').strip()
    frequency = payload.get('frequency')
    day_of_week = payload.get('dayOfWeek')
    day_of_month = payload.get('dayOfMonth')
    from_date = payload.get('fromDate')
    to_date = payload.get('toDate')
    end_date = payload.get('endDate')

    if not rule_ids:
        raise ValueError('At least one rule is required')
    if not environment:
        raise ValueError('Target environment is required')

    if schedule_type == 'RECURRING':
        if frequency not in ('DAILY', 'WEEKLY', 'MONTHLY'):
            raise ValueError('Frequency must be Daily, Weekly, or Monthly')
        if frequency == 'WEEKLY' and not day_of_week:
            raise ValueError('Day of week is required for weekly schedules')
        if frequency == 'MONTHLY':
            if day_of_month is None:
                raise ValueError('Day of month is required for monthly schedules')
            if not (1 <= int(day_of_month) <= 31):
                raise ValueError('Day of month must be between 1 and 31')
    else:
        frequency = None
        day_of_week = None
        day_of_month = None

    payload_params = payload.get('parameterValues', payload.get('parameter_values'))
    parameter_values = _resolve_parameter_values(rule_ids, environment, payload_params)

    schedule_id = f"SCH-{uuid4().hex[:12].upper()}"
    creation_time = timezone.localtime(timezone.now()).time().replace(microsecond=0)
    cron_expression = build_cron_expression(
        schedule_type, frequency, day_of_week, day_of_month, run_time=creation_time,
    )

    schedule = RuleSchedule(
        id=schedule_id,
        rule_ids=rule_ids,
        schedule_type=schedule_type,
        environment=environment,
        frequency=frequency,
        day_of_week=day_of_week if frequency == 'WEEKLY' else None,
        day_of_month=int(day_of_month) if frequency == 'MONTHLY' and day_of_month is not None else None,
        from_date=_parse_date(from_date),
        to_date=_parse_date(to_date),
        end_date=_parse_date(end_date),
        cron_expression=cron_expression,
        parameter_values=parameter_values,
        is_active=True,
    )
    # Save first so created_at is set — all recurring runs use that clock time.
    schedule.save()
    schedule.next_run_at = _initial_next_run_at(schedule)
    schedule.save(update_fields=['next_run_at'])
    return schedule
