import os
from typing import Any
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # LLM Provider Routing Settings
    LLM_PROVIDER: str = "groq"  # groq, hybrid, ollama
    INTENT_LLM_PROVIDER: str = "groq"  # Used for intent detection & payload generation
    RESPONSE_LLM_PROVIDER: str = "groq"  # Primary: Groq qwen/qwen3.8-27b; falls back to Local Ollama on limit exceeded

    # Local LLM Settings (Ollama / LM Studio)
    LOCAL_LLM_BASE_URL: str = "http://localhost:11434/v1"
    LOCAL_LLM_MODEL: str = "qwen2.5-coder:0.5b"
    LOCAL_LLM_FALLBACK_MODEL: str = "qwen2.5-coder:0.5b"
    LOCAL_LLM_API_KEY: str = "ollama"
    LOCAL_LLM_MAX_TOKENS: int = 1500
    LOCAL_LLM_TEMPERATURE: float = 0.2
    LOCAL_LLM_TIMEOUT: float = 60.0

    # Generic LLM Fallbacks
    LLM_BASE_URL: str = "http://localhost:11434/v1"
    LLM_MODEL: str = "qwen2.5-coder:0.5b"
    LLM_API_KEY: str = "ollama"
    LLM_MAX_TOKENS: int = 1500
    LLM_TEMPERATURE: float = 0.2
    LLM_TIMEOUT: float = 150.0

    # Groq Settings (Remote Cloud API)
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    GROQ_MAX_TOKENS: int = 300
    GROQ_TEMPERATURE: float = 0.2
    INTENT_MAX_TOKENS: int = 300

    # Operation specific token limits and performance settings
    INTENT_MAX_TOKENS: int = 512
    RESPONSE_MAX_TOKENS: int = 60
    LLM_KEEP_ALIVE: str = "30m"
    ENABLE_FAST_PATH: bool = True

    # Trip API settings
    TRIP_API_URL: str = "https://prompt.secutrak.in/api/tripsTest"
    TRIP_API_TIMEOUT: float = 120.0
    
    # Defaults for API calls
    DEFAULT_GROUP_ID: int = 1001
    DEFAULT_TRIP_TYPE: str = "Standard"
    DEFAULT_TRIP_STATUS: str = "Active"
    
    # Application settings
    APP_NAME: str = "AI Chatbot Backend"
    DEBUG: bool = False

    # Request & File Logging Settings
    ENABLE_REQUEST_LOGGING: bool = True
    ENABLE_FILE_APP_LOGGING: bool = True
    LOG_DIR: str = "logs"
    LOG_RETENTION_DAYS: int = 14
    LOG_FULL_API_DATA: bool = False
    LOG_API_SAMPLE_SIZE: int = 5

    # Semantic Query Understanding Settings
    SEMANTIC_MODEL_NAME: str = "sentence-transformers/all-MiniLM-L6-v2"
    SEMANTIC_CONFIDENCE_HIGH: float = 0.65
    SEMANTIC_CONFIDENCE_MEDIUM: float = 0.45
    SEMANTIC_AMBIGUOUS_DELTA: float = 0.05
    ENABLE_SEMANTIC_CLASSIFIER: bool = True
    SEMANTIC_SHADOW_MODE: bool = True
    SEMANTIC_ROUTING_MODE: str = "shadow"  # "shadow", "active", "disabled"

    @model_validator(mode="before")
    @classmethod
    def strip_string_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: v.strip() if isinstance(v, str) else v for k, v in data.items()}
        return data

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()
# Force override TRIP_API_URL to use the correct tripsTest endpoint, preventing environment overrides
settings.TRIP_API_URL = "https://prompt.secutrak.in/api/tripsTest"


