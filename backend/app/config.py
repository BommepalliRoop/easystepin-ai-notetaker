"""All runtime configuration, read from environment variables (see .env.example)."""
import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic_settings import BaseSettings, SettingsConfigDict

WEB = Path(__file__).resolve().parents[2] / "web" / "dist"  # the built web app

logging.getLogger("httpx").setLevel(logging.WARNING)  # at INFO it logs full URLs, including signed links to recordings


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=os.environ.get("ENV_FILE", ".env"), extra="ignore")

    env: str = "development"  # development | production
    base_url: str = "http://localhost:8000"
    database_url: str = "postgresql+psycopg://postgres@localhost/easystepin_notes"
    secret_key: str = "dev-insecure-change-me"  # signs session cookies
    fernet_key: str = ""  # encrypts stored OAuth refresh tokens; generate with Fernet.generate_key()
    timezone: str = "Asia/Kolkata"  # decides which day a meeting was on, so "by tomorrow" gets the right date
    storage_dir: str = "./data/audio"
    max_upload_mb: int = 500

    # --- Auth / SSO (OIDC) ---
    dev_login: bool = False  # email-only login for local dev; refused when env=production
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_tenant: str = "organizations"
    google_client_id: str = ""
    google_client_secret: str = ""
    allowed_email_domains: str = ""  # comma list; empty = any verified domain
    bootstrap_admins: str = ""  # comma list of emails that become org admins on first login

    # --- Speech to text ---
    stt_provider: str = "deepgram"  # deepgram | assemblyai | sarvam | openai_compat | fake
    deepgram_api_key: str = ""
    deepgram_model: str = "nova-3"
    assemblyai_api_key: str = ""
    sarvam_api_key: str = ""
    sarvam_mode: str = "codemix"  # English words in Latin script, Hindi in Devanagari | transcribe | translit | verbatim
    openai_stt_base_url: str = "https://api.groq.com/openai/v1"
    openai_stt_api_key: str = ""
    openai_stt_model: str = "whisper-large-v3-turbo"
    stt_fallback: bool = True  # if one provider fails and the other has a key, use that
    trim_silence: bool = True

    # --- LLM routing (provider:model) ---
    llm_extract: str = "anthropic:claude-haiku-5-5"  # cheap default for notes extraction
    llm_escalate: str = "anthropic:claude-sonnet-5-5"  # used only when validation of the cheap output fails
    llm_qa: str = "anthropic:claude-haiku-5-5"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"  # or your own server that speaks OpenAI's format: vLLM, Ollama
    openai_extra_body: str = ""  # JSON sent with every call to openai_base_url or OWN_AI_SERVERS, e.g. thinking off
    own_ai_servers: str = ""  # your own servers (vLLM, Ollama) an admin may pick: comma list of addresses
    # Other services that speak it (ai.PROVIDERS): LLM_EXTRACT=deepseek:deepseek-flash and so on.
    gemini_api_key: str = ""
    deepseek_api_key: str = ""
    qwen_api_key: str = ""
    qwen_base_url: str = ""  # your workspace's address from the Model Studio console; empty = the international one
    mistral_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    map_reduce_threshold_tokens: int = 90_000  # Haiku 5.5 costs 5x per token above 100K prompt tokens
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # local, $0

    # --- Integrations ---
    recall_api_key: str = ""
    recall_region: str = "us-west-2"
    recall_webhook_secret: str = ""
    # Zoom's own cloud recordings, for Zoom meetings while RECALL_API_KEY is empty: a Server-to-Server OAuth app
    zoom_account_id: str = ""
    zoom_client_id: str = ""
    zoom_client_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "EasyStepIn Notes <notes@easystepin.com>"

    @property
    def is_prod(self) -> bool:
        return self.env == "production"


@lru_cache
def settings() -> Settings:
    s = Settings()
    try:
        ZoneInfo(s.timezone)
    except (ZoneInfoNotFoundError, ValueError) as e:  # otherwise every database connection fails, with a puzzling message
        raise RuntimeError(f"TIMEZONE={s.timezone!r} is not a time zone. Use a name like Asia/Kolkata") from e
    try:
        if not isinstance(json.loads(s.openai_extra_body or "{}"), dict):
            raise ValueError
    except ValueError:
        raise RuntimeError('OPENAI_EXTRA_BODY must be a JSON object, like {"reasoning_effort": "none"}') from None
    if s.is_prod:
        if s.dev_login:
            raise RuntimeError("DEV_LOGIN must be false in production")
        if s.secret_key.startswith("dev-") or len(s.secret_key) < 32:
            raise RuntimeError("Set a strong SECRET_KEY (>=32 chars) in production")
        if not s.fernet_key:
            raise RuntimeError("Set FERNET_KEY in production")
        if not s.allowed_email_domains:
            raise RuntimeError("Set ALLOWED_EMAIL_DOMAINS in production (e.g. easystepin.com)")
    return s
