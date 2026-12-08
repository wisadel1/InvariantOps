from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
	gemini_api_key: str
	gemini_model: str = "gemini-3.5-flash-lite"
	java_agent_api_key: str
	
	redis_url: str
	
	mysql_host: str
	mysql_port: int
	mysql_user: str
	mysql_password: str
	mysql_database: str
	
	model_config = SettingsConfigDict(
		env_file = ".env",
		env_file_encoding = "utf-8",
		extra = "ignore"
	)
	
settings = Settings()