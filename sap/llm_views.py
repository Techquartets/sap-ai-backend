import json
from decimal import Decimal, InvalidOperation
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from sap.models import BYOLLMBudget, LLMModelPricing, LLMSettings, PlatformLLMBudget
from sap.services import notification_service
from sap.services.llm.pricing import normalize_provider
from sap.views import _admin_required_response

def _parse_decimal(value, field_name):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid decimal value for {field_name}")

def _selected_model_pricing(settings):
    provider = normalize_provider(settings.selected_provider)
    model = (settings.selected_model or "").strip()
    if not model:
        return None

    pricing = LLMModelPricing.objects.filter(provider=provider, model=model).first()
    return pricing.to_dict() if pricing else None

def _upsert_selected_model_pricing(settings, prompt_price, completion_price):
    provider = normalize_provider(settings.selected_provider)
    model = (settings.selected_model or "").strip()
    if not model:
        return None

    pricing, _ = LLMModelPricing.objects.get_or_create(
        provider=provider,
        model=model,
        defaults={
            "prompt_price_per_1m": prompt_price,
            "completion_price_per_1m": completion_price,
            "is_active": True,
        },
    )
    pricing.prompt_price_per_1m = prompt_price
    pricing.completion_price_per_1m = completion_price
    pricing.is_active = True
    pricing.save()
    return pricing

def _validate_byol_model_in_pricing(provider, model):
    provider_key = normalize_provider(provider)
    model_key = (model or "").strip()
    if not model_key:
        raise ValueError("model is required")

    pricing = LLMModelPricing.objects.filter(
        provider=provider_key,
        model=model_key,
        is_active=True,
    ).first()
    if not pricing:
        raise ValueError(
            f"Model '{model_key}' is not available for provider '{provider_key}'. "
            "Choose a model from Model & Pricing."
        )
    return pricing

@csrf_exempt
@require_http_methods(["GET", "PUT"])
def llm_settings_api(request):
    denied = _admin_required_response(request)
    if denied:
        return denied

    if request.method == "GET":
        settings = LLMSettings.get_settings()
        model_pricing = [row.to_dict() for row in LLMModelPricing.objects.all()]
        byol_budgets = [row.to_dict() for row in BYOLLMBudget.objects.all()]

        from django.utils import timezone
        now = timezone.now()
        platform_budget = PlatformLLMBudget.objects.filter(
            month=now.month,
            year=now.year,
        ).first()

        return JsonResponse(
            {
                "status": "success",
                "settings": settings.to_dict(),
                "modelPricing": model_pricing,
                "selectedModelPricing": _selected_model_pricing(settings),
                "byolBudgets": byol_budgets,
                "platformBudget": platform_budget.to_dict() if platform_budget else None,
            }
        )

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    settings = LLMSettings.get_settings()
    selected_pricing = None

    try:
        if "billingMode" in body:
            billing_mode = body["billingMode"]
            if billing_mode not in dict(LLMSettings.BILLING_MODE_CHOICES):

                return JsonResponse(
                    {"status": "error", "message": "Invalid billing mode"},
                    status=400,
                )
            settings.billing_mode = billing_mode
            if billing_mode == "byol":
                notification_service.clear_byol_alert_cache()

        for json_key, field_name in (
            ("monthlyBudget", "monthly_budget"),
            ("hardLimit", "hard_limit"),
            ("oversubscriptionFactor", "oversubscription_factor"),
        ):
            if json_key in body:
                setattr(settings, field_name, _parse_decimal(body[json_key], json_key))

        if "warningThresholdPercent" in body:
            percent = _parse_decimal(body["warningThresholdPercent"], "warningThresholdPercent")
            settings.warning_threshold = percent / Decimal("100")
        elif "warningThreshold" in body:
            threshold = _parse_decimal(body["warningThreshold"], "warningThreshold")
            settings.warning_threshold = (
                threshold / Decimal("100") if threshold > 1 else threshold
            )

        if "selectedProvider" in body:
            settings.selected_provider = normalize_provider(body["selectedProvider"])
        if "selectedModel" in body:
            settings.selected_model = (body["selectedModel"] or "").strip()
        if "activeByolBudgetId" in body:
            budget_id = body["activeByolBudgetId"]
            if budget_id is None:
                settings.active_byol_budget = None
            else:
                try:
                    settings.active_byol_budget = BYOLLMBudget.objects.get(id=budget_id)
                except BYOLLMBudget.DoesNotExist:
                    return JsonResponse(
                        {"status": "error", "message": "Active BYOL configuration not found"},
                        status=400,
                    )
            notification_service.clear_byol_alert_cache()

        if "llmEnabled" in body:
            settings.llm_enabled = bool(body["llmEnabled"])

        settings.save()

        if "promptPricePer1m" in body and "completionPricePer1m" in body:
            selected_pricing = _upsert_selected_model_pricing(
                settings,
                _parse_decimal(body["promptPricePer1m"], "promptPricePer1m"),
                _parse_decimal(body["completionPricePer1m"], "completionPricePer1m"),
            )

    except ValueError as exc:
        return JsonResponse({"status": "error", "message": str(exc)}, status=400)

    response = {
        "status": "success",
        "settings": settings.to_dict(),
        "selectedModelPricing": (
            selected_pricing.to_dict()
            if selected_pricing
            else _selected_model_pricing(settings)
        ),
    }
    return JsonResponse(response)

@csrf_exempt
@require_http_methods(["POST"])
def create_llm_model_pricing(request):
    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    provider = normalize_provider(body.get("provider"))
    model = (body.get("model") or "").strip()
    if not model:
        return JsonResponse({"status": "error", "message": "model is required"}, status=400)

    pricing = LLMModelPricing.objects.create(
        provider=provider,
        model=model,
        prompt_price_per_1m=_parse_decimal(
            body.get("promptPricePer1m", 0),
            "promptPricePer1m",
        ),
        completion_price_per_1m=_parse_decimal(
            body.get("completionPricePer1m", 0),
            "completionPricePer1m",
        ),
        is_active=bool(body.get("isActive", True)),
    )

    return JsonResponse(
        {
            "status": "success",
            "modelPricing": pricing.to_dict(),
        }
    )

@csrf_exempt
@require_http_methods(["PUT", "DELETE"])
def llm_model_pricing_detail(request, pricing_id):
    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        pricing = LLMModelPricing.objects.get(id=pricing_id)
    except LLMModelPricing.DoesNotExist:
        return JsonResponse({"status": "error", "message": "Model pricing not found"}, status=404)

    if request.method == "DELETE":
        pricing.delete()
        return JsonResponse({"status": "success", "message": "Model pricing deleted"})

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    if "provider" in body:
        pricing.provider = normalize_provider(body["provider"])
    if "model" in body:
        pricing.model = (body["model"] or "").strip()
    if "promptPricePer1m" in body:
        pricing.prompt_price_per_1m = _parse_decimal(
            body["promptPricePer1m"],
            "promptPricePer1m",
        )
    if "completionPricePer1m" in body:
        pricing.completion_price_per_1m = _parse_decimal(
            body["completionPricePer1m"],
            "completionPricePer1m",
        )
    if "isActive" in body:
        pricing.is_active = bool(body["isActive"])
    pricing.save()
    return JsonResponse({"status": "success", "modelPricing": pricing.to_dict()})

@csrf_exempt
@require_http_methods(["POST"])
def create_byol_budget(request):
    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    provider = normalize_provider(body.get("provider"))
    model = (body.get("model") or "").strip()
    if not model:
        return JsonResponse({"status": "error", "message": "model is required"}, status=400)

    try:
        pricing = _validate_byol_model_in_pricing(provider, model)
    except ValueError as exc:
        return JsonResponse({"status": "error", "message": str(exc)}, status=400)

    budget = BYOLLMBudget(
        provider=pricing.provider,
        model=pricing.model,
    )
    budget.set_api_key(body.get("apiKey"))
    budget.save()
    notification_service.clear_byol_alert_cache()

    if body.get("setAsActive", True):
        settings = LLMSettings.get_settings()
        settings.active_byol_budget = budget
        settings.save(update_fields=["active_byol_budget"])

    return JsonResponse({"status": "success", "byolBudget": budget.to_dict()})

@csrf_exempt
@require_http_methods(["PUT", "DELETE"])
def byol_budget_detail(request, budget_id):
    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        budget = BYOLLMBudget.objects.get(id=budget_id)
    except BYOLLMBudget.DoesNotExist:
        return JsonResponse({"status": "error", "message": "BYOL budget not found"}, status=404)

    if request.method == "DELETE":
        settings = LLMSettings.get_settings()
        if settings.active_byol_budget_id == budget.id:
            settings.active_byol_budget = None
            settings.save(update_fields=["active_byol_budget"])
        budget.delete()
        return JsonResponse({"status": "success", "message": "BYOL budget deleted"})

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    if "provider" in body:
        budget.provider = normalize_provider(body["provider"])
    if "model" in body:
        budget.model = (body["model"] or "").strip()
    if body.get("apiKey"):
        budget.set_api_key(body["apiKey"])

    try:
        pricing = _validate_byol_model_in_pricing(budget.provider, budget.model)
    except ValueError as exc:
        return JsonResponse({"status": "error", "message": str(exc)}, status=400)

    budget.provider = pricing.provider
    budget.model = pricing.model
    budget.save()
    notification_service.clear_byol_alert_cache()

    if body.get("setAsActive"):
        settings = LLMSettings.get_settings()
        settings.active_byol_budget = budget
        settings.save(update_fields=["active_byol_budget"])

    return JsonResponse({"status": "success", "byolBudget": budget.to_dict()})

