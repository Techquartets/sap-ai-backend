from sap.models import Notification, SecurityUser
from sap.services.notification_sse import hub

ADMIN_ANALYST_ROLES = ["Admin", "Analyst"]
SCHEDULER_ALERT_CACHE_KEY = "sap:scheduler_stopped_alert"
BYOL_INVALID_API_KEY_CACHE_KEY = "sap:byol_invalid_api_key_alert"
BYOL_CREDITS_EXHAUSTED_CACHE_KEY = "sap:byol_credits_exhausted_alert"
BYOL_ALERT_COOLDOWN_SECONDS = 3600


def _push_sse(notification):
    hub.publish(notification.recipient_id, notification.to_dict())


def is_scheduler_alert_active():
    from django.core.cache import cache

    return bool(cache.get(SCHEDULER_ALERT_CACHE_KEY))


def mark_scheduler_alert_active():
    from django.core.cache import cache

    cache.set(SCHEDULER_ALERT_CACHE_KEY, True, timeout=None)


def mark_scheduler_recovered():
    from django.core.cache import cache

    cache.delete(SCHEDULER_ALERT_CACHE_KEY)


def notify_user(
    user: SecurityUser,
    title: str,
    message: str,
    notification_type: str,
    severity="INFO",
    link="",
    metadata=None,
):
    notification = Notification.objects.create(
        recipient=user,
        title=title,
        message=message,
        notification_type=notification_type,
        severity=severity,
        link=link,
        metadata=metadata or {},
    )
    _push_sse(notification)
    return notification


def notify_role(
    role,
    title,
    message,
    notification_type,
    severity="INFO",
    link="",
    metadata=None,
):
    users = SecurityUser.objects.filter(
        role=role,
        status="Active",
        is_locked=False,
    )

    notifications = []
    for user in users:
        notifications.append(
            notify_user(
                user=user,
                title=title,
                message=message,
                notification_type=notification_type,
                severity=severity,
                link=link,
                metadata=metadata,
            )
        )
    return notifications


def notify_roles(
    roles,
    title,
    message,
    notification_type,
    severity="INFO",
    link="",
    metadata=None,
):
    users = SecurityUser.objects.filter(
        role__in=roles,
        status="Active",
        is_locked=False,
    ).distinct()

    notifications = []
    for user in users:
        notifications.append(
            notify_user(
                user=user,
                title=title,
                message=message,
                notification_type=notification_type,
                severity=severity,
                link=link,
                metadata=metadata,
            )
        )
    return notifications


def notify_schedule_failed(schedule, failed_results):
    schedule_name = getattr(schedule, "name", None) or str(schedule.id)
    rule_ids = [r.get("ruleId", "?") for r in failed_results]
    errors = [r.get("error", "Unknown error") for r in failed_results]

    notify_roles(
        roles=ADMIN_ANALYST_ROLES,
        title="Scheduled job failed",
        message=(
            f'Schedule "{schedule_name}" failed to execute {len(failed_results)} rule(s): '
            f'{", ".join(rule_ids)}.'
        ),
        notification_type="SCHEDULE_FAILED",
        severity="WARNING",
        link="/schedules",
        metadata={
            "scheduleId": schedule.id,
            "scheduleName": schedule_name,
            "failedRules": rule_ids,
            "errors": errors,
        },
    )


def notify_scheduler_stopped(reason="The rule scheduler is not running."):
    if is_scheduler_alert_active():
        return []

    mark_scheduler_alert_active()
    return notify_roles(
        roles=ADMIN_ANALYST_ROLES,
        title="Scheduler stopped",
        message=reason,
        notification_type="SCHEDULER_STOPPED",
        severity="CRITICAL",
        link="/schedules",
        metadata={"reason": reason},
    )


def notify_critical_case_assigned(recipient: SecurityUser, case_id, case_title=None):
    title = "Critical case assigned to you"
    message = (
        f"Case {case_id}"
        + (f" — {case_title}" if case_title else "")
        + " has been assigned to you for immediate review."
    )

    return notify_user(
        user=recipient,
        title=title,
        message=message,
        notification_type="CASE_ASSIGNED",
        severity="CRITICAL",
        link=f"/cases?case={case_id}",
        metadata={
            "caseId": case_id,
            "assigneeId": recipient.id,
            "assignee": recipient.to_dict()["name"],
        },
    )


def notify_all_active_users(
    title,
    message,
    notification_type,
    severity="INFO",
    link="",
    metadata=None,
):
    users = SecurityUser.objects.filter(
        status="Active",
        is_locked=False,
    )
    notifications = []
    for user in users:
        notifications.append(
            notify_user(
                user=user,
                title=title,
                message=message,
                notification_type=notification_type,
                severity=severity,
                link=link,
                metadata=metadata,
            )
        )
    return notifications


def notify_llm_budget_warning(platform_budget, settings):
    monthly_budget = float(settings.monthly_budget or 0)
    current_spend = float(platform_budget.current_spend or 0)
    pct = round((current_spend / monthly_budget) * 100, 1) if monthly_budget else 0

    return notify_all_active_users(
        title="LLM budget warning",
        message=(
            f"Platform LLM spend has reached {pct}% of the monthly budget "
            f"(${current_spend:.2f} of ${monthly_budget:.2f})."
        ),
        notification_type="LLM_BUDGET_WARNING",
        severity="WARNING",
        metadata={
            "month": platform_budget.month,
            "year": platform_budget.year,
            "currentSpend": current_spend,
            "monthlyBudget": monthly_budget,
            "warningThreshold": float(settings.warning_threshold or 0),
        },
    )


def notify_llm_budget_exhausted(platform_budget, settings):
    monthly_budget = float(settings.monthly_budget or 0)
    hard_limit = float(settings.hard_limit or monthly_budget)
    current_spend = float(platform_budget.current_spend or 0)

    return notify_all_active_users(
        title="LLM budget exhausted",
        message=(
            f"Platform LLM spend has reached the hard limit "
            f"(${current_spend:.2f} of ${hard_limit:.2f})."
        ),
        notification_type="LLM_BUDGET_EXHAUSTED",
        severity="CRITICAL",
        metadata={
            "month": platform_budget.month,
            "year": platform_budget.year,
            "currentSpend": current_spend,
            "hardLimit": hard_limit,
        },
    )


def clear_byol_alert_cache():
    from django.core.cache import cache

    cache.delete(BYOL_INVALID_API_KEY_CACHE_KEY)
    cache.delete(BYOL_CREDITS_EXHAUSTED_CACHE_KEY)


def notify_byol_invalid_api_key(*, provider, model, detail=""):
    from django.core.cache import cache

    if cache.get(BYOL_INVALID_API_KEY_CACHE_KEY):
        return []

    cache.set(
        BYOL_INVALID_API_KEY_CACHE_KEY,
        True,
        timeout=BYOL_ALERT_COOLDOWN_SECONDS,
    )
    provider_label = "Anthropic" if provider == "anthropic" else "OpenAI"
    return notify_role(
        role="Admin",
        title="BYOL API key invalid",
        message=(
            f"The customer-managed {provider_label} API key for model "
            f'"{model}" was rejected. Update the key in LLM Configurations.'
        ),
        notification_type="BYOL_INVALID_API_KEY",
        severity="CRITICAL",
        metadata={
            "provider": provider,
            "model": model,
            "detail": detail[:500],
        },
    )


def notify_byol_credits_exhausted(*, provider, model, detail=""):
    from django.core.cache import cache

    if cache.get(BYOL_CREDITS_EXHAUSTED_CACHE_KEY):
        return []

    cache.set(
        BYOL_CREDITS_EXHAUSTED_CACHE_KEY,
        True,
        timeout=BYOL_ALERT_COOLDOWN_SECONDS,
    )
    provider_label = "Anthropic" if provider == "anthropic" else "OpenAI"
    return notify_role(
        role="Admin",
        title="BYOL credits exhausted",
        message=(
            f"The customer-managed {provider_label} account for model "
            f'"{model}" has no remaining credits or quota. Add credits with '
            f"your provider or switch LLM configuration."
        ),
        notification_type="BYOL_CREDITS_EXHAUSTED",
        severity="CRITICAL",
        metadata={
            "provider": provider,
            "model": model,
            "detail": detail[:500],
        },
    )


def notify_user_recommended_allocation_exhausted(user_usage, recommended_allocation):
    user_name = user_usage.user.to_dict()["name"]
    total_cost = float(user_usage.total_cost or 0)
    recommended = float(recommended_allocation or 0)

    return notify_role(
        role="Admin",
        title="User exceeded recommended LLM allocation",
        message=(
            f"{user_name} has used ${total_cost:.2f}, exceeding the recommended "
            f"monthly allocation of ${recommended:.2f}."
        ),
        notification_type="LLM_USER_ALLOCATION_EXHAUSTED",
        severity="WARNING",
        metadata={
            "userId": user_usage.user_id,
            "userName": user_name,
            "month": user_usage.month,
            "year": user_usage.year,
            "totalCost": total_cost,
            "recommendedAllocation": recommended,
        },
    )
