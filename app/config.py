from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str
    gemini_model: str = "gemini-3.5-flash-lite"
    java_agent_api_key: str
    java_api_base_url: str = "http://localhost:8080"
    alert_webhook_token: str | None = None
    alert_cooldown_seconds: float = 30.0
    incident_db_path: str = "data/incidents.db"

    redis_url: str

    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_database: str

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
