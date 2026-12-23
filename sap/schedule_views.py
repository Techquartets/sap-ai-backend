"""
Rule schedule APIs and due-job execution helpers.
"""
from __future__ import annotations

import json
from datetime import datetime

import requests
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import Rule, RuleSchedule
from .services.anomaly_detection import AnomalyDetectionError, run_rule_odata_detection


def _parse_run_at(value):
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        dt = parse_datetime(text)
        if dt is None:
            # Accept "YYYY-MM-DDTHH:MM" without seconds / timezone
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def execute_schedule(schedule: RuleSchedule) -> dict:
    """
    Run one schedule: call OData with persist=True, update schedule status.
    """
    schedule.refresh_from_db()
    if schedule.status not in ("PENDING", "RUNNING"):
        return {"skipped": True, "reason": f"status is {schedule.status}"}

    rule = schedule.rule
    if rule.status != "ACTIVE":
        schedule.status = "FAILED"
        schedule.error_message = f"Rule is {rule.status}, expected ACTIVE"
        schedule.finished_at = timezone.now()
        schedule.result_summary = {"error": schedule.error_message}
        schedule.save(
            update_fields=["status", "error_message", "finished_at", "result_summary", "updated_at"]
        )
        return {"success": False, "error": schedule.error_message}

    schedule.status = "RUNNING"
    schedule.started_at = timezone.now()
    schedule.error_message = ""
    schedule.save(update_fields=["status", "started_at", "error_message", "updated_at"])

    params = dict(schedule.params or {})
    limit = params.pop("limit", 100)
    for key in ("rule_id", "sim_id", "persist", "odata_endpoint", "environment"):
        params.pop(key, None)

    try:
        result = run_rule_odata_detection(
            rule.id,
            params,
            persist=True,
            limit=limit,
        )
        summary = {
            "count": result.get("count", 0),
            "created": result.get("created", 0),
            "updated": result.get("updated", 0),
            "skipped": result.get("skipped", 0),
            "errors": result.get("errors", 0),
            "total_records": result.get("total_records", 0),
            "odata": result.get("odata"),
            "environment": schedule.environment,
        }
        schedule.status = "COMPLETED"
        schedule.result_summary = summary
        schedule.error_message = ""
        schedule.finished_at = timezone.now()
        schedule.save(
            update_fields=[
                "status",
                "result_summary",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )
        return {"success": True, "scheduleId": schedule.id, "summary": summary}
    except AnomalyDetectionError as exc:
        schedule.status = "FAILED"
        schedule.error_message = exc.message
        schedule.result_summary = {"error": exc.message, **exc.extra}
        schedule.finished_at = timezone.now()
        schedule.save(
            update_fields=[
                "status",
                "error_message",
                "result_summary",
                "finished_at",
                "updated_at",
            ]
        )
        return {"success": False, "error": exc.message}
    except requests.exceptions.RequestException as exc:
        schedule.status = "FAILED"
        schedule.error_message = str(exc)
        schedule.result_summary = {"error": str(exc), "type": "sap_connection_error"}
        schedule.finished_at = timezone.now()
        schedule.save(
            update_fields=[
                "status",
                "error_message",
                "result_summary",
                "finished_at",
                "updated_at",
            ]
        )
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        schedule.status = "FAILED"
        schedule.error_message = str(exc)
        schedule.result_summary = {"error": str(exc)}
        schedule.finished_at = timezone.now()
        schedule.save(
            update_fields=[
                "status",
                "error_message",
                "result_summary",
                "finished_at",
                "updated_at",
            ]
        )
        return {"success": False, "error": str(exc)}


def run_due_schedules(limit: int = 50) -> dict:
    """Pick PENDING one-time schedules whose run_at <= now and execute them."""
    now = timezone.now()
    due_ids = list(
        RuleSchedule.objects.filter(
            status="PENDING",
            schedule_type="ONE_TIME",
            run_at__lte=now,
        )
        .order_by("run_at")
        .values_list("id", flat=True)[:limit]
    )

    results = []
    for schedule_id in due_ids:
        with transaction.atomic():
            schedule = (
                RuleSchedule.objects.select_for_update()
                .filter(id=schedule_id, status="PENDING")
                .first()
            )
            if not schedule:
                continue
            results.append(execute_schedule(schedule))

    return {
        "due": len(due_ids),
        "processed": len(results),
        "results": results,
    }


@csrf_exempt
@require_http_methods(["GET", "POST"])
def schedules_list(request):
    if request.method == "GET":
        qs = RuleSchedule.objects.select_related("rule").all()
        rule_id = request.GET.get("rule_id", "").strip()
        status = request.GET.get("status", "").strip()
        active = request.GET.get("active", "").strip().lower()
        if rule_id:
            qs = qs.filter(rule_id=rule_id)
        if status:
            qs = qs.filter(status=status.upper())
        if active in ("true", "1", "yes"):
            qs = qs.filter(status__in=["PENDING", "RUNNING"])
        elif active in ("false", "0", "no"):
            qs = qs.exclude(status__in=["PENDING", "RUNNING"])
        data = [s.to_dict() for s in qs[:200]]
        return JsonResponse({"status": "success", "count": len(data), "data": data})

    # POST — create one-time schedule(s)
    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    rule_ids = body.get("ruleIds") or body.get("rule_ids") or []
    if isinstance(rule_ids, str):
        rule_ids = [rule_ids]
    if not rule_ids and body.get("ruleId"):
        rule_ids = [body["ruleId"]]

    schedule_type = (body.get("scheduleType") or body.get("type") or "ONE_TIME").upper()
    if schedule_type != "ONE_TIME":
        return JsonResponse(
            {
                "status": "error",
                "message": "Only ONE_TIME schedules are supported currently",
            },
            status=400,
        )

    environment = (body.get("environment") or "").strip()
    if not environment:
        return JsonResponse(
            {"status": "error", "message": "environment is required"},
            status=400,
        )

    schedule_now = bool(body.get("scheduleNow") or body.get("schedule_now"))

    if schedule_now:
        # Immediately due in Asia/Kolkata (TIME_ZONE); runner can pick it up right away
        run_at = timezone.now()
    else:
        run_at = _parse_run_at(body.get("runAt") or body.get("run_at"))
        if not run_at:
            return JsonResponse(
                {
                    "status": "error",
                    "message": "runAt is required (ISO datetime, e.g. 2026-09-20T09:30:00)",
                },
                status=400,
            )

        if run_at <= timezone.now():
            return JsonResponse(
                {"status": "error", "message": "runAt must be in the future"},
                status=400,
            )

    if not rule_ids:
        return JsonResponse(
            {"status": "error", "message": "At least one ruleId is required"},
            status=400,
        )

    params = body.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    created = []
    errors = []

    for rule_id in rule_ids:
        rule = Rule.objects.filter(id=rule_id).first()
        if not rule:
            errors.append({"ruleId": rule_id, "message": "Rule not found"})
            continue
        if rule.status != "ACTIVE":
            errors.append(
                {
                    "ruleId": rule_id,
                    "message": f"Rule must be ACTIVE (current: {rule.status})",
                }
            )
            continue

        schedule = RuleSchedule.objects.create(
            rule=rule,
            schedule_type="ONE_TIME",
            run_at=run_at,
            environment=environment,
            status="PENDING",
            params=params,
        )
        created.append(schedule.to_dict())

    if not created and errors:
        return JsonResponse(
            {"status": "error", "message": "No schedules created", "errors": errors},
            status=400,
        )

    return JsonResponse(
        {
            "status": "success",
            "message": f"Created {len(created)} schedule(s)",
            "data": created,
            "errors": errors,
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(["POST"])
def cancel_schedule(request, schedule_id):
    try:
        schedule = RuleSchedule.objects.get(id=schedule_id)
    except RuleSchedule.DoesNotExist:
        return JsonResponse({"status": "error", "message": "Schedule not found"}, status=404)

    if schedule.status != "PENDING":
        return JsonResponse(
            {
                "status": "error",
                "message": f"Cannot cancel schedule in status {schedule.status}",
            },
            status=400,
        )

    schedule.status = "CANCELLED"
    schedule.finished_at = timezone.now()
    schedule.save(update_fields=["status", "finished_at", "updated_at"])
    return JsonResponse(
        {"status": "success", "message": "Schedule cancelled", "data": schedule.to_dict()}
    )


@csrf_exempt
@require_http_methods(["POST"])
def run_due_schedules_api(request):
    """Manual trigger for due schedules (also available as management command)."""
    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        body = {}
    limit = int(body.get("limit", 50) or 50)
    result = run_due_schedules(limit=limit)
    return JsonResponse({"status": "success", **result})
