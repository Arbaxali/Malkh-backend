from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "MALKH Business Platform API"
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    API_PREFIX: str = "/api/v1"
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000,https://malkh.me"

    # Database: PostgreSQL in production/Docker; SQLite fallback for local dev
    DATABASE_URL: str = "sqlite:///./malkh.db"
    REDIS_URL: str = ""

    # Security — always override in production via env vars
    SECRET_KEY: str = "dev-only-change-this-secret-key-before-production-deployment-malkh-2026"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 12
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Payment (Razorpay) — sandbox mode when empty
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""

    # Official WhatsApp Business Cloud API — sandbox mode when empty
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_VERIFY_TOKEN: str = ""
    WHATSAPP_APP_SECRET: str = ""
    WHATSAPP_API_VERSION: str = "v21.0"
    ADMIN_WHATSAPP_NUMBER: str = ""

    # Email (SMTP: Zoho Mail, Gmail App Password, Brevo, etc.) — sandbox mode when empty
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = "hello@malkh.me"
    SMTP_USE_TLS: bool = True
    ADMIN_NOTIFY_EMAIL: str = ""

    # S3-compatible storage (MinIO / AWS S3)
    S3_ENDPOINT_URL: str = ""
    S3_ACCESS_KEY: str = ""
    S3_SECRET_KEY: str = ""
    S3_BUCKET_NAME: str = "malkh-assets"
    UPLOAD_DIR: str = "./uploads"

    # Seed defaults (override in .env)
    ADMIN_EMAIL: str = "admin@malkh.me"
    ADMIN_PASSWORD: str = "Malkh@Admin2026!"
    SEED_PROSPECTS_CSV: str = "../MALKH_Bengaluru_Prospect_Database_Updated.csv"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def payment_sandbox_mode(self) -> bool:
        return not (self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET)

    @property
    def whatsapp_sandbox_mode(self) -> bool:
        return not (self.WHATSAPP_PHONE_NUMBER_ID and self.WHATSAPP_ACCESS_TOKEN)

    @property
    def email_sandbox_mode(self) -> bool:
        return not (self.SMTP_HOST and self.SMTP_USERNAME and self.SMTP_PASSWORD)


@lru_cache
def get_settings() -> Settings:
    return Settings()
