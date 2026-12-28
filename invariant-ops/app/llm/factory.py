from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel


class LLMConfigError(ValueError):
    """Raised when LLM provider configuration is invalid or missing credentials."""


def create_chat_model(settings: Any) -> BaseChatModel:
    """Unified LangChain BaseChatModel factory.

    Supports:
    - llm_provider == "gemini" -> ChatGoogleGenerativeAI
    - llm_provider == "openai_compatible" -> ChatOpenAI
    """
    provider = (getattr(settings, "llm_provider", "gemini") or "gemini").strip().lower()
    model_name = (
        getattr(settings, "llm_model", None)
        or getattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    )
    temperature = float(getattr(settings, "llm_temperature", 0.0))
    timeout = float(getattr(settings, "llm_timeout_seconds", 30.0))

    if provider == "gemini":
        api_key = (getattr(settings, "gemini_api_key", None) or "").strip()
        if not api_key:
            raise LLMConfigError("LLM_CONFIG_ERROR: provider=gemini 缺少 GEMINI_API_KEY")
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model_name,
            google_api_key=api_key,
            temperature=temperature,
            timeout=timeout,
        )

    if provider == "openai_compatible":
        api_key = (getattr(settings, "openai_api_key", None) or "").strip()
        base_url = (getattr(settings, "openai_base_url", None) or "").strip()
        if not api_key:
            raise LLMConfigError(
                "LLM_CONFIG_ERROR: provider=openai_compatible 缺少 OPENAI_API_KEY"
            )
        if not base_url:
            raise LLMConfigError(
                "LLM_CONFIG_ERROR: provider=openai_compatible 缺少 OPENAI_BASE_URL"
            )
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=model_name,
            api_key=api_key,
            base_url=base_url,
            temperature=temperature,
            timeout=timeout,
        )

    raise LLMConfigError(
        f"LLM_CONFIG_ERROR: 不支持的 llm_provider={provider!r}（仅支持 gemini / openai_compatible）"
    )
