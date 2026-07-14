import time

from sap.services.llm.pricing import normalize_provider
from sap.services.llm.usage_service import record_llm_usage


def _handle_llm_invoke_error(exc, llm):
    try:
        from sap.services.llm.byol_errors import handle_byol_llm_error
        from sap.services.llm.runtime_config import get_runtime_config

        runtime_config = get_runtime_config()
        if runtime_config is None or not runtime_config.uses_customer_api_key:
            return

        provider, model = get_provider_and_model(llm)
        handle_byol_llm_error(exc, provider=provider, model=model)
    except ImportError:
        return


def extract_token_counts(response):
    usage_meta = getattr(response, "usage_metadata", None) or {}
    if usage_meta:
        prompt = (
            usage_meta.get("input_tokens")
            or usage_meta.get("prompt_tokens")
            or 0
        )
        completion = (
            usage_meta.get("output_tokens")
            or usage_meta.get("completion_tokens")
            or 0
        )
        total = usage_meta.get("total_tokens") or (prompt + completion)
        return int(prompt), int(completion), int(total)

    response_metadata = getattr(response, "response_metadata", None) or {}
    token_usage = response_metadata.get("token_usage") or response_metadata.get("usage") or {}
    prompt = (
        token_usage.get("prompt_tokens")
        or token_usage.get("input_tokens")
        or 0
    )
    completion = (
        token_usage.get("completion_tokens")
        or token_usage.get("output_tokens")
        or 0
    )
    total = token_usage.get("total_tokens") or (prompt + completion)
    return int(prompt), int(completion), int(total)


def get_provider_and_model(llm):
    model = getattr(llm, "model_name", None) or getattr(llm, "model", "unknown")
    class_name = type(llm).__name__.lower()
    if "anthropic" in class_name:
        provider = "anthropic"
    else:
        provider = "openai"
    return normalize_provider(provider), str(model)


def record_from_response(response, llm, user, agent_name, latency_ms, success=True):
    if user is None:
        return

    prompt_tokens, completion_tokens, total_tokens = extract_token_counts(response)
    if prompt_tokens == 0 and completion_tokens == 0 and total_tokens == 0:
        return

    provider, model = get_provider_and_model(llm)
    record_llm_usage(
        user=user,
        provider=provider,
        model=model,
        agent_name=agent_name or "",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        latency_ms=latency_ms,
        success=success,
    )


class TrackedStructuredWrapper:
    def __init__(self, structured_llm, base_llm, user, agent_name):
        self._structured = structured_llm
        self._base_llm = base_llm
        self._user = user
        self._agent_name = agent_name

    def invoke(self, *args, **kwargs):
        start = time.perf_counter()
        try:
            result = self._structured.invoke(*args, **kwargs)
        except Exception as exc:
            _handle_llm_invoke_error(exc, self._base_llm)
            raise
        latency_ms = int((time.perf_counter() - start) * 1000)

        if isinstance(result, dict) and result.get("raw") is not None:
            record_from_response(
                result["raw"],
                self._base_llm,
                self._user,
                self._agent_name,
                latency_ms,
                success=True,
            )
        return result

    def __getattr__(self, name):
        return getattr(self._structured, name)


class TrackedLLMWrapper:
    def __init__(self, llm, user, agent_name):
        self._llm = llm
        self._user = user
        self._agent_name = agent_name

    def invoke(self, *args, **kwargs):
        start = time.perf_counter()
        try:
            response = self._llm.invoke(*args, **kwargs)
        except Exception as exc:
            _handle_llm_invoke_error(exc, self._llm)
            raise
        latency_ms = int((time.perf_counter() - start) * 1000)
        record_from_response(
            response,
            self._llm,
            self._user,
            self._agent_name,
            latency_ms,
            success=True,
        )
        return response

    def with_structured_output(self, *args, **kwargs):
        structured = self._llm.with_structured_output(*args, **kwargs)
        return TrackedStructuredWrapper(
            structured, self._llm, self._user, self._agent_name
        )

    def __getattr__(self, name):
        return getattr(self._llm, name)


def wrap_llm(llm, *, user, agent_name):
    return TrackedLLMWrapper(llm, user, agent_name)
