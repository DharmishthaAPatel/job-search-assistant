from __future__ import annotations

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Arcade
    arcade_api_key: str

    # LLM provider
    llm_provider: str = "anthropic"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-6"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"

    # Google Sheets — omit SPREADSHEET_ID to let the agent create one automatically
    spreadsheet_id: str = ""
    sheet_name: str = "Interview Pipeline"

    # Runtime identity (the Google account Arcade acts on behalf of)
    user_id: str

    @model_validator(mode="after")
    def check_llm_key(self) -> Settings:
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        if self.llm_provider == "openai" and not self.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        return self


settings = Settings()
