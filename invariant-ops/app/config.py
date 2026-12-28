from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Unified LLM configuration
    llm_provider: str = "gemini"
    llm_model: str | None = None
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 30.0
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str | None = None
    openai_base_url: str | None = None

    # Java campus-coupon Agent API
    java_agent_api_key: str = ""
    java_api_base_url: str = "http://localhost:8080"
    java_api_default_timeout_seconds: float = 5.0
    java_api_verify_timeout_seconds: float = 15.0
    java_api_post_timeout_seconds: float = 10.0
    java_api_max_response_bytes: int = 512 * 1024
    java_api_get_max_retries: int = 2

    # InvariantOps external API key
    invariantops_api_key: str | None = None
    alert_webhook_token: str | None = None
    alert_cooldown_seconds: float = 30.0

    # Local SQLite persistence
    incident_db_path: str = "data/invariant_ops.db"
    checkpoint_db_path: str = "data/checkpoints.db"

    # Legacy direct DB/Redis settings retained strictly as optional for deprecated adapters/tests.
    redis_url: str | None = None
    mysql_host: str | None = None
    mysql_port: int | None = None
    mysql_user: str | None = None
    mysql_password: str | None = None
    mysql_database: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
