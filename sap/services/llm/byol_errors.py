"""BYOL LLM provider error classification and admin notifications."""

from sap.services import notification_service


def _error_text(exc) -> str:
    parts = [str(exc)]
    for attr in ("message", "body", "text"):
        value = getattr(exc, attr, None)
        if value:
            parts.append(str(value))
    response = getattr(exc, "response", None)
    if response is not None:
        parts.append(str(response))
        status_code = getattr(response, "status_code", None)
        if status_code is not None:
            parts.append(str(status_code))
    if exc.__cause__:
        parts.append(str(exc.__cause__))
    return " ".join(parts).lower()


def _status_code(exc):
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status
    response = getattr(exc, "response", None)
    if response is not None:
        return getattr(response, "status_code", None)
    return None


def classify_llm_provider_error(exc):
    """
    Classify a provider API failure for BYOL mode.

    Returns ``credits_exhausted`` or ``None``.
    """
    text = _error_text(exc)
    status = _status_code(exc)

    if status == 402:
        return "credits_exhausted"

    credits_patterns = (
        "insufficient_quota",
        "credit balance",
        "billing hard limit",
        "exceeded your current quota",
        "payment required",
        "insufficient credits",
        "out of credits",
        "quota exceeded",
        "spending limit",
        "account is not active",
        "billing",
    )
    if any(pattern in text for pattern in credits_patterns):
        return "credits_exhausted"

    if status == 429 and any(
        pattern in text for pattern in ("quota", "billing", "credit", "insufficient")
    ):
        return "credits_exhausted"

    return None


def handle_byol_llm_error(exc, *, provider, model):
    """Send a deduplicated admin notification for a BYOL provider failure."""
    if classify_llm_provider_error(exc) == "credits_exhausted":
        notification_service.notify_byol_credits_exhausted(
            provider=provider,
            model=model,
            detail=str(exc),
        )