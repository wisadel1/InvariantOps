from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.llm.factory import LLMConfigError, create_chat_model


def test_create_chat_model_gemini_missing_key_raises_without_secret_leak():
    settings = SimpleNamespace(
        llm_provider="gemini",
        llm_model="gemini-3.5-flash-lite",
        gemini_api_key="",
    )
    with pytest.raises(LLMConfigError, match="GEMINI_API_KEY"):
        create_chat_model(settings)


def test_create_chat_model_openai_compatible_missing_key_or_url_raises():
    with pytest.raises(LLMConfigError, match="OPENAI_API_KEY"):
        create_chat_model(
            SimpleNamespace(
                llm_provider="openai_compatible",
                llm_model="deepseek-chat",
                openai_api_key="",
                openai_base_url="https://api.deepseek.com/v1",
            )
        )
    with pytest.raises(LLMConfigError, match="OPENAI_BASE_URL"):
        create_chat_model(
            SimpleNamespace(
                llm_provider="openai_compatible",
                llm_model="deepseek-chat",
                openai_api_key="sk-test-secret",
                openai_base_url="",
            )
        )


def test_create_chat_model_invalid_provider_raises():
    with pytest.raises(LLMConfigError, match="不支持的 llm_provider"):
        create_chat_model(SimpleNamespace(llm_provider="unknown_vendor"))


def test_create_chat_model_constructs_gemini_and_openai_compatible_offline():
    gemini_model = create_chat_model(
        SimpleNamespace(
            llm_provider="gemini",
            llm_model="gemini-2.0-flash",
            gemini_api_key="fake-gemini-key",
            llm_temperature=0.0,
            llm_timeout_seconds=15.0,
        )
    )
    assert "GoogleGenerativeAI" in type(gemini_model).__name__

    openai_model = create_chat_model(
        SimpleNamespace(
            llm_provider="openai_compatible",
            llm_model="deepseek-chat",
            openai_api_key="fake-openai-key",
            openai_base_url="https://api.deepseek.com/v1",
            llm_temperature=0.0,
            llm_timeout_seconds=15.0,
        )
    )
    assert "ChatOpenAI" in type(openai_model).__name__


def test_fake_chat_model_works_offline():
    fake = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    resp = fake.invoke("hello")
    assert resp.content == "ok"
