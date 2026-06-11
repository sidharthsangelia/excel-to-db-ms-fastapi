from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    database_url: str
    service_secret_key: str = "dev-insecure-key"
    allowed_origin: str = "http://localhost:3000"
    max_download_mb: int = 50


settings = Settings()