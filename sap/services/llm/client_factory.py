import os
from typing import Optional

from sap.services.llm.pricing import normalize_provider
from sap.services.llm.runtime_config import LLMRuntimeConfig


def _resolve_api_key(config: LLMRuntimeConfig, provider: str) -> str:
    if config.api_key:
        return config.api_key

    env_key = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
    api_key = (os.getenv(env_key) or "").strip()
    if not api_key:
        raise RuntimeError(
            f"Platform-managed {provider} mode requires {env_key} to be configured."
        )
    return api_key


def build_llm_from_config(
    config: LLMRuntimeConfig,
    *,
    default_temperature: float,
    explicit_temperature: Optional[float] = None,
):
    provider = normalize_provider(config.provider)

    temperature = (
        explicit_temperature
        if explicit_temperature is not None
        else config.temperature
        if config.temperature is not None
        else default_temperature
    )

    if provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as e:
            raise RuntimeError(
                "Anthropic provider selected but langchain-anthropic is not installed."
            ) from e

        kwargs = {
            "model": config.model,
            "api_key": _resolve_api_key(config, provider),
        }

        if explicit_temperature is not None or config.temperature is not None:
            kwargs["temperature"] = temperature

        return ChatAnthropic(**kwargs)

    if provider == "gemini":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as e:
            raise RuntimeError(
                "Gemini provider selected but langchain-google-genai is not installed."
            ) from e

        kwargs = {
            "model": config.model,
            "google_api_key": _resolve_api_key(config, provider),
        }

        if explicit_temperature is not None or config.temperature is not None:
            kwargs["temperature"] = temperature

        return ChatGoogleGenerativeAI(**kwargs)

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=config.model,
        api_key=_resolve_api_key(config, provider),
        temperature=temperature,
    )


def build_llm_from_env(*, default_temperature: float):
    """Standalone agent fallback when no backend runtime config is bound."""
    raw_provider = (os.getenv("LLM_PROVIDER") or "gpt").strip().lower()
    provider = "anthropic" if raw_provider in {"claude", "anthropic"} else "openai"
    explicit_temp = os.getenv("LLM_TEMPERATURE")
    temperature = float(explicit_temp) if explicit_temp else default_temperature

    if provider == "anthropic":
        model = os.getenv("CLAUDE_MODEL", "claude-opus-4-7")
        config = LLMRuntimeConfig(
            billing_mode="platform",
            provider=provider,
            model=model,
            api_key=None,
            temperature=float(explicit_temp) if explicit_temp else None,
        )
        return build_llm_from_config(
            config,
            default_temperature=default_temperature,
            explicit_temperature=float(explicit_temp) if explicit_temp else None,
        )

    model = os.getenv("OPENAI_MODEL", "gpt-5.4")
    config = LLMRuntimeConfig(
        billing_mode="platform",
        provider=provider,
        model=model,
        api_key=None,
    )
    return build_llm_from_config(config, default_temperature=default_temperature)
