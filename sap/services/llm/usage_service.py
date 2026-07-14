from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from sap.models import LLMSettings, LLMUsage, PlatformLLMBudget, SecurityUser, UserLLMUsage
from sap.services.llm.pricing import calculate_cost
from sap.services import notification_service


def record_llm_usage(
    *,
    user,
    provider,
    model,
    agent_name,
    prompt_tokens,
    completion_tokens,
    total_tokens,
    latency_ms,
    success=True,
):
    """
    Records one LLM request.
    Called after EVERY successful LLM response.
    """
    del latency_ms  # reserved for future analytics

    settings = LLMSettings.get_settings()
    if not settings.llm_enabled:
        return None

    is_byol = settings.billing_mode == "byol"
    cost = calculate_cost(provider, model, prompt_tokens, completion_tokens)
    now = timezone.now()
    month = now.month
    year = now.year

    with transaction.atomic():
        usage = LLMUsage.objects.create(
            user=user,
            provider=provider,
            model=model,
            agent_name=agent_name or "",
            prompt_tokens=int(prompt_tokens or 0),
            completion_tokens=int(completion_tokens or 0),
            total_tokens=int(total_tokens or 0),
            cost=cost,
            success=success,
        )

        if not is_byol:
            platform_budget, _ = PlatformLLMBudget.objects.select_for_update().get_or_create(
                month=month,
                year=year,
                defaults={"current_spend": Decimal("0")},
            )
            platform_budget.current_spend = (
                Decimal(platform_budget.current_spend) + Decimal(cost)
            )
            platform_budget.save(update_fields=["current_spend"])

        if user is not None:
            user_usage, _ = UserLLMUsage.objects.select_for_update().get_or_create(
                user=user,
                month=month,
                year=year,
                defaults={
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "total_cost": Decimal("0"),
                    "request_count": 0,
                },
            )
            user_usage.prompt_tokens += int(prompt_tokens or 0)
            user_usage.completion_tokens += int(completion_tokens or 0)
            user_usage.total_tokens += int(total_tokens or 0)
            user_usage.total_cost = Decimal(user_usage.total_cost) + Decimal(cost)
            user_usage.request_count += 1
            user_usage.save()

            if not is_byol:
                _check_user_allocation_notification(settings, user_usage)
        else:
            user_usage = None

        if not is_byol:
            _check_platform_budget_notifications(settings, platform_budget)

    return usage


def _check_platform_budget_notifications(settings, platform_budget):
    monthly_budget = Decimal(settings.monthly_budget or 0)
    if monthly_budget <= 0:
        return

    warning_threshold = Decimal(settings.warning_threshold or 0)
    hard_limit = Decimal(settings.hard_limit or monthly_budget)
    current_spend = Decimal(platform_budget.current_spend)

    warning_spend = monthly_budget * warning_threshold
    if current_spend >= warning_spend and not platform_budget.warning_notification_sent:
        notification_service.notify_llm_budget_warning(platform_budget, settings)
        platform_budget.warning_notification_sent = True
        platform_budget.save(update_fields=["warning_notification_sent"])

    if current_spend >= hard_limit and not platform_budget.limit_notification_sent:
        notification_service.notify_llm_budget_exhausted(platform_budget, settings)
        platform_budget.limit_notification_sent = True
        platform_budget.save(update_fields=["limit_notification_sent"])


def _check_user_allocation_notification(settings, user_usage):
    monthly_budget = Decimal(settings.monthly_budget or 0)
    if monthly_budget <= 0:
        return

    active_users_count = SecurityUser.objects.filter(
        status="Active",
        is_locked=False,
    ).count()
    if active_users_count <= 0:
        return

    oversubscription = Decimal(settings.oversubscription_factor or 1)
    recommended_allocation = (monthly_budget / Decimal(active_users_count)) * oversubscription

    if (
        Decimal(user_usage.total_cost) >= recommended_allocation
        and not user_usage.recommended_allocation_notification_sent
    ):
        notification_service.notify_user_recommended_allocation_exhausted(
            user_usage,
            recommended_allocation,
        )
        user_usage.recommended_allocation_notification_sent = True
        user_usage.save(update_fields=["recommended_allocation_notification_sent"])
