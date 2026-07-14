from decimal import Decimal

from sap.models import LLMModelPricing

DEFAULT_PRICING = {
    ("openai", "gpt-5.4"): {
        "prompt_price_per_1m": Decimal("3.000000"),
        "completion_price_per_1m": Decimal("12.000000"),
    },
    ("anthropic", "claude-opus-4-7"): {
        "prompt_price_per_1m": Decimal("15.000000"),
        "completion_price_per_1m": Decimal("75.000000"),
    },
}


def normalize_provider(provider):
    value = (provider or "").strip().lower()
    if value in {"claude", "anthropic"}:
        return "anthropic"
    if value in {"gpt", "openai"}:
        return "openai"
    if value in {"gemini", "google", "google-ai", "google-genai"}:
        return "gemini"
    return value or "openai"


def get_model_pricing(provider, model):
    provider_key = normalize_provider(provider)
    model_key = (model or "").strip()

    pricing = (
        LLMModelPricing.objects.filter(
            provider=provider_key,
            model=model_key,
            is_active=True,
        ).first()
    )
    if pricing:
        return pricing

    defaults = DEFAULT_PRICING.get((provider_key, model_key))
    if defaults:
        return defaults

    return {
        "prompt_price_per_1m": Decimal("0"),
        "completion_price_per_1m": Decimal("0"),
    }


def calculate_cost(provider, model, prompt_tokens, completion_tokens):
    pricing = get_model_pricing(provider, model)

    if isinstance(pricing, LLMModelPricing):
        prompt_rate = pricing.prompt_price_per_1m
        completion_rate = pricing.completion_price_per_1m
    else:
        prompt_rate = pricing["prompt_price_per_1m"]
        completion_rate = pricing["completion_price_per_1m"]

    prompt_tokens = Decimal(max(int(prompt_tokens or 0), 0))
    completion_tokens = Decimal(max(int(completion_tokens or 0), 0))

    prompt_cost = (prompt_tokens / Decimal("1000000")) * prompt_rate
    completion_cost = (completion_tokens / Decimal("1000000")) * completion_rate
    return prompt_cost + completion_cost
