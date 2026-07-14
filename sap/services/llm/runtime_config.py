import contextvars
from dataclasses import dataclass
from typing import Optional

from sap.models import LLMSettings
from sap.services.llm.pricing import normalize_provider


class LLMConfigError(Exception):
    """Raised when admin LLM settings cannot produce a runnable configuration."""


_runtime_config_var = contextvars.ContextVar("llm_runtime_config", default=None)
_invocation_user_var = contextvars.ContextVar("llm_invocation_user", default=None)


@dataclass(frozen=True)
class LLMInvocationTokens:
    runtime_config_token: contextvars.Token
    user_token: contextvars.Token


@dataclass(frozen=True)
class LLMRuntimeConfig:
    billing_mode: str
    provider: str
    model: str
    api_key: Optional[str] = None
    temperature: Optional[float] = None

    @property
    def uses_customer_api_key(self) -> bool:
        return self.billing_mode == "byol"


def build_runtime_config(settings=None) -> LLMRuntimeConfig:
    """Build an explicit runtime configuration object from database settings."""
    settings = settings or LLMSettings.get_settings()
    settings = (
        LLMSettings.objects.select_related("active_byol_budget")
        .filter(pk=settings.pk)
        .first()
        or settings
    )

    if settings.billing_mode == "byol":
        byol = settings.active_byol_budget
        if not byol:
            raise LLMConfigError(
                "Customer-managed mode is enabled but no active BYOL configuration is set."
            )
        api_key = byol.get_api_key()
        if not api_key:
            raise LLMConfigError(
                "The active BYOL configuration does not have an API key."
            )

        return LLMRuntimeConfig(
            billing_mode="byol",
            provider=normalize_provider(byol.provider),
            model=(byol.model or "").strip(),
            api_key=api_key,
        )

    provider = normalize_provider(settings.selected_provider)
    model = (settings.selected_model or "").strip() or "gpt-5.4"
    return LLMRuntimeConfig(
        billing_mode="platform",
        provider=provider,
        model=model,
        api_key=None,
    )


def get_runtime_config():
    return _runtime_config_var.get()


def get_invocation_user():
    return _invocation_user_var.get()


def prepare_llm_invocation_context(*, user, llm_settings, agent_name):
    """
    Bind database-backed runtime config to the request context.
    Must be called before importing/instantiating agent LLM clients.
    """
    del agent_name  # kept for call-site clarity; agents pass their own name to wrap_llm
    runtime_config = build_runtime_config(llm_settings)
    return LLMInvocationTokens(
        runtime_config_token=_runtime_config_var.set(runtime_config),
        user_token=_invocation_user_var.set(user),
    )


def reset_llm_invocation_context(tokens):
    _runtime_config_var.reset(tokens.runtime_config_token)
    _invocation_user_var.reset(tokens.user_token)
