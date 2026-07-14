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

# Deploy UI uses QAS; live simulations use QA — treat as the same environment.
ENVIRONMENT_ALIASES = {
    'QA': ('QA', 'QAS'),
    'QAS': ('QA', 'QAS'),
}

def _environment_lookup_values(environment):
    """Return equivalent environment codes for DB lookups."""
    if not environment:
        return []
    key = str(environment).upper().strip()
    aliases = ENVIRONMENT_ALIASES.get(key)
    if aliases:
        return list(aliases)
    return [key]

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

def _parse_time(value):
    if not value:
        return None
    if hasattr(value, 'hour'):
        return value.replace(microsecond=0)
    text = str(value).strip()
    for fmt in ('%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(text, fmt).time().replace(microsecond=0)
        except ValueError:
            continue
    raise ValueError('executionTime must be HH:MM or HH:MM:SS')

def _schedule_run_time(schedule):
    """Clock time for all runs — stored execution_time or creation time."""
    if schedule.execution_time:
        return schedule.execution_time.replace(microsecond=0)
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
        if not schedule.from_date:
            return timezone.now()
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

    if not schedule.is_active or schedule.is_archived:
        return False

    if schedule.schedule_type == 'RECURRING' and schedule.end_date and now.date() > schedule.end_date:
        return False

    if schedule.next_run_at and now >= schedule.next_run_at:
        return True

    if schedule.schedule_type == 'ONE_TIME':
        if not schedule.from_date:
            return schedule.last_run_at is None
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
    When a target environment is set, only that environment is used — no fallback
    to other environments. Returns empty dict when none exist (user must enter values).
    """
    sims = RuleSimulation.objects.filter(rule=rule).order_by('-run_at')

    if schedule and schedule.environment:
        env_values = _environment_lookup_values(schedule.environment)
        sim = (
            sims.filter(mode='live', environment__in=env_values)
            .exclude(dynamic_params={})
            .first()
        )
        if sim and sim.dynamic_params:
            return {
                str(k): v for k, v in sim.dynamic_params.items()
                if v not in (None, '')
            }
        return {}

    sim = sims.filter(mode='live').exclude(dynamic_params={}).first()
    if sim and sim.dynamic_params:
        return {
            str(k): v for k, v in sim.dynamic_params.items()
            if v not in (None, '')
        }

    return {}

def _get_cds_parameter_definitions(rule):
    """Return CDS parameter metadata (VIEW + LIST) for a rule."""
    defs = rule.dynamic_parameters
    if isinstance(defs, dict) and defs.get('LIST'):
        return defs

    from sap.views import extract_dynamic_parameters_from_cds
    extracted = extract_dynamic_parameters_from_cds(rule.cds_code)
    return extracted or {'LIST': [], 'VIEW': None}

def get_schedule_parameter_preview(rule_ids, environment):
    """
    Build editable CDS parameter preview per rule, pre-filled from the latest
    live simulation for the target environment when available.
    """
    stub = type('_ScheduleStub', (), {'environment': environment})()
    preview = {}

    for rule_id in rule_ids:
        try:
            rule = Rule.objects.get(id=rule_id)
        except Rule.DoesNotExist:
            preview[str(rule_id)] = {
                'ruleId': rule_id,
                'ruleName': rule_id,
                'viewName': None,
                'parameters': [],
                'hasLiveSimulationValues': False,
                'error': 'Rule not found',
            }
            continue

        defs = _get_cds_parameter_definitions(rule)
        sim_values = _get_cds_params_for_rule(rule, stub)
        parameters = []
        for param in defs.get('LIST', []):
            name = param.get('name')
            if not name:
                continue
            parameters.append({
                'name': name,
                'type': param.get('type', ''),
                'label': param.get('label', name),
                'value': sim_values.get(name, ''),
            })

        preview[str(rule_id)] = {
            'ruleId': rule.id,
            'ruleName': rule.name,
            'viewName': defs.get('VIEW'),
            'parameters': parameters,
            'hasLiveSimulationValues': bool(sim_values),
        }

    return preview

def _normalize_parameter_values_payload(payload_params, rule_ids):
    """Validate user-supplied CDS parameter values for schedule creation."""
    if not isinstance(payload_params, dict):
        raise ValueError('parameterValues must be an object')

    resolved = {}
    errors = []

    for rule_id in rule_ids:
        key = str(rule_id)
        try:
            rule = Rule.objects.get(id=rule_id)
        except Rule.DoesNotExist:
            errors.append(f'Rule not found: {rule_id}')
            continue

        param_defs = _get_cds_parameter_definitions(rule).get('LIST', [])
        rule_params = payload_params.get(rule_id) or payload_params.get(key) or {}
        if not isinstance(rule_params, dict):
            raise ValueError(f'parameterValues for {rule_id} must be an object')

        if not param_defs:
            if rule_params:
                resolved[key] = {
                    str(k): v for k, v in rule_params.items()
                    if v not in (None, '')
                }
            continue

        missing = [
            param.get('label') or param.get('name')
            for param in param_defs
            if not rule_params.get(param.get('name'))
        ]
        if missing:
            errors.append(
                f'{rule.name}: missing CDS parameters: {", ".join(missing)}'
            )
            continue

        resolved[key] = {
            param['name']: rule_params[param['name']]
            for param in param_defs
            if param.get('name')
        }

    if errors:
        raise ValueError('; '.join(errors))

    return resolved

def _resolve_parameter_values(rule_ids, environment, payload_params=None):
    """Build per-rule CDS parameter map for a new schedule."""
    if payload_params is not None:
        return _normalize_parameter_values_payload(payload_params, rule_ids)

    stub = type('_ScheduleStub', (), {'environment': environment})()
    resolved = {}
    missing = []

    for rule_id in rule_ids:
        try:
            rule = Rule.objects.get(id=rule_id)
        except Rule.DoesNotExist:
            missing.append(rule_id)
            continue

        param_defs = _get_cds_parameter_definitions(rule).get('LIST', [])
        if not param_defs:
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

            case_ids = list(dict.fromkeys(
                a.get('caseId') for a in anomalies if a.get('caseId')
            ))
            logger.info(
                'Rule %s: %d anomaly hit(s), %d unique case(s) — cases: %s',
                rule_id,
                len(anomalies),
                len(case_ids),
                case_ids,
            )

            RuleExecution.objects.create(
                rule=rule,
                schedule=schedule,
                environment=schedule.environment,
                total_transactions_scanned=payload.get('total_records', 0),
                suspicious_transactions_count=len(case_ids),
                case_ids=case_ids,
                status='SUCCESS',
                error_message=f'Scheduled run in {schedule.environment}: {len(anomalies)} anomaly(ies)',
            )
            results.append({
                'ruleId': rule_id,
                'status': 'SUCCESS',
                'environment': schedule.environment,
                'anomalyCount': len(case_ids),
                'caseIds': case_ids,
                'anomalies': anomalies,
            })
        except Exception as exc:
            logger.error('Rule %s failed: %s', rule_id, exc)
            RuleExecution.objects.create(
                rule=rule,
                schedule=schedule,
                environment=schedule.environment,
                status='FAILED',
                error_message=str(exc),
            )
            results.append({'ruleId': rule_id, 'status': 'FAILED', 'error': str(exc)})

    return results

def process_due_schedules():
    """Process all due schedules. Called by the cron management command."""
    _configure_schedule_logger()
    now = timezone.now()
    due_schedules = RuleSchedule.objects.filter(is_active=True, is_archived=False)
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

        if failed_count > 0:
            from sap.services.notification_service import notify_schedule_failed
            failed_results = [r for r in run_results if r.get('status') == 'FAILED']
            notify_schedule_failed(schedule, failed_results)

        processed.append({
            'scheduleId': schedule.id,
            'results': run_results,
        })

    return processed

def _schedule_status_label(schedule):
    if schedule.is_archived:
        return 'Archived'
    if not schedule.is_active:
        return 'Completed' if schedule.schedule_type == 'ONE_TIME' else 'Inactive'
    if schedule.next_run_at:
        return 'Active'
    return 'Pending'

def _schedule_frequency_label(schedule):
    if schedule.schedule_type == 'ONE_TIME':
        return 'One-time'
    return FREQUENCY_LABELS.get(schedule.frequency, schedule.frequency or '—')

def schedule_to_enriched_dict(schedule):
    rule_map = {
        r.id: r.name
        for r in Rule.objects.filter(id__in=schedule.rule_ids or [])
    }
    rule_names = [rule_map.get(rid, rid) for rid in (schedule.rule_ids or [])]
    data = schedule.to_dict()
    data.update({
        'name': schedule.name,
        'ruleNames': rule_names,
        'rulesDisplay': ', '.join(rule_names) if rule_names else '—',
        'status': _schedule_status_label(schedule),
        'frequencyLabel': _schedule_frequency_label(schedule),
    })
    return data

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
    execution_time = _parse_time(payload.get('executionTime'))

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
    creation_time = execution_time or timezone.localtime(timezone.now()).time().replace(microsecond=0)
    cron_expression = build_cron_expression(
        schedule_type, frequency, day_of_week, day_of_month, run_time=creation_time,
    )

    schedule = RuleSchedule(
        id=schedule_id,
        name=(payload.get('name') or '').strip(),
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
        execution_time=creation_time,
        parameter_values=parameter_values,
        is_active=True,
    )
    # Save first so created_at is set — recurring runs use execution_time when set.
    schedule.save()
    schedule.next_run_at = _initial_next_run_at(schedule)
    schedule.save(update_fields=['next_run_at'])
    return schedule

def update_schedule_from_payload(schedule, payload):
    """Update an existing schedule (frequency, environment, execution time, archive)."""
    if payload.get('archive'):
        if schedule.is_archived:
            raise ValueError('Schedule is already archived')
        schedule.is_archived = True
        schedule.is_active = False
        schedule.next_run_at = None
        schedule.archived_at = timezone.now()
        schedule.save()
        return schedule

    if 'isActive' in payload:
        if schedule.is_archived:
            raise ValueError('Cannot change status of an archived schedule')
        want_active = bool(payload.get('isActive'))
        if want_active and not schedule.is_active:
            schedule.is_active = True
            schedule.next_run_at = _initial_next_run_at(schedule)
            schedule.save()
            return schedule
        if not want_active and schedule.is_active:
            schedule.is_active = False
            schedule.next_run_at = None
            schedule.save()
            return schedule

    schedule_type = payload.get('type', schedule.schedule_type)
    frequency = payload.get('frequency', schedule.frequency)
    day_of_week = payload.get('dayOfWeek', schedule.day_of_week)
    day_of_month = payload.get('dayOfMonth', schedule.day_of_month)
    from_date = payload.get('fromDate', schedule.from_date)
    to_date = payload.get('toDate', schedule.to_date)
    execution_time_raw = payload.get('executionTime')

    if 'endDate' in payload:
        end_date = _parse_date(payload.get('endDate')) if payload.get('endDate') else None
    else:
        end_date = schedule.end_date

    if 'environment' in payload:
        environment = (payload.get('environment') or '').strip()
        if not environment:
            raise ValueError('Target environment is required')
        schedule.environment = environment

    if 'parameterValues' in payload or 'parameter_values' in payload:
        payload_params = payload.get('parameterValues', payload.get('parameter_values'))
        schedule.parameter_values = _normalize_parameter_values_payload(
            payload_params, schedule.rule_ids or []
        )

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

    if execution_time_raw is not None:
        schedule.execution_time = _parse_time(execution_time_raw)

    schedule.schedule_type = schedule_type
    schedule.frequency = frequency
    schedule.day_of_week = day_of_week if frequency == 'WEEKLY' else None
    schedule.day_of_month = (
        int(day_of_month) if frequency == 'MONTHLY' and day_of_month is not None else None
    )
    schedule.from_date = _parse_date(from_date)
    schedule.to_date = _parse_date(to_date)
    schedule.end_date = _parse_date(end_date)

    run_time = _schedule_run_time(schedule)
    schedule.cron_expression = build_cron_expression(
        schedule.schedule_type,
        schedule.frequency,
        schedule.day_of_week,
        schedule.day_of_month,
        run_time=run_time,
    )

    if schedule.is_active and not schedule.is_archived:
        schedule.next_run_at = _initial_next_run_at(schedule)
    elif schedule.end_date and schedule.next_run_at:
        next_run = compute_next_run_at(schedule)
        if next_run is None:
            schedule.is_active = False
            schedule.next_run_at = None

    schedule.save()
    return schedule
