# backend/app/config.py
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str
    frontend_url: str = "http://localhost:3000"
    gemini_model_name: str = "gemini-2.5-flash"


settings = Settings()  # raises at import time if GEMINI_API_KEY is missing - fail fast, not on first request
