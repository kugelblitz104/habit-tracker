from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

load_dotenv()


class Settings(BaseSettings):
    database_url: str = ""
    sqlalchemy_echo: bool = False

    # JWT signing key. Required: there is no default, so a missing or blank
    # SECRET_KEY in environment fails at startup.
    secret_key: str = Field(min_length=1)

    # Comma-separated origins allowed to call the API from a browser.
    cors_origins: str = ""

    # extra="ignore": the shared .env may hold tooling vars that aren't app
    # settings, so ignore unknown keys instead of failing to start.
    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=False, extra="ignore"
    )

    algorithm: str = "HS256"

    access_token_expiry_minutes: int = 30
    refresh_token_expiry_days: int = 7
    # Password-reset links are short-lived (they arrive by email immediately).
    reset_token_expiry_minutes: int = 30

    # --- Password-reset email delivery ---------------------------------------
    # Sent through Resend. When resend_api_key is blank (local dev), send_email()
    # logs the reset link instead of sending, so the whole flow is testable
    # offline. email_from must be on a domain verified in Resend.
    resend_api_key: str = ""
    email_from: str = "Habit Tracker <noreply@localhost>"

    # When false, /auth/register returns 403 unless the user table is empty
    # (so a fresh instance can still create its first account).
    registration_enabled: bool = True

    # Header holding the client IP, for a proxy that sets it on every request
    # and overwrites any client-sent copy (Railway: X-Real-IP). Blank uses the
    # socket peer, which uvicorn rewrites from X-Forwarded-For per
    # FORWARDED_ALLOW_IPS.
    client_ip_header: str = ""

    # Added to every limit in rate_limits.toml; the e2e suite registers an account
    # per test and needs far more than 5 an hour.
    rate_limit_extra: int = 0

    # Frontend page the reset link points at; the emailed URL is
    # f"{reset_url_base}?token=...". Set to the deployed frontend in prod.
    reset_url_base: str = "http://localhost:3000/reset-password"

    # This API's own public address, which connected apps sign in to. Blank uses
    # the domain Railway assigns, or localhost outside Railway. Changing it means
    # every app has to be connected again.
    api_url: str = ""
    railway_public_domain: str = ""

    @property
    def public_api_url(self) -> str:
        if self.api_url:
            return self.api_url.rstrip("/")
        if self.railway_public_domain:
            return f"https://{self.railway_public_domain}"
        return "http://localhost:8080"

    @property
    def web_url(self) -> str:
        """The web app's address, taken from the reset page that it serves."""
        parts = urlsplit(self.reset_url_base)
        return f"{parts.scheme}://{parts.netloc}"

    # Fernet key (urlsafe base64, 32 bytes) used to encrypt integration PATs at
    # rest. Leave blank to derive a stable key from secret_key (works with no
    # extra config; note that rotating secret_key then invalidates stored PATs,
    # so users would re-enter them). Generate a dedicated key with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    integration_encryption_key: str = ""

    # --- Web Push (VAPID) ----------------------------------------------------
    # Blank disables reminders entirely: the scheduler does not start and
    # GET /push/vapid-public-key returns 404, so the front-end hides the
    # feature.
    vapid_private_key: str = ""
    vapid_subject: str = ""


settings = Settings()  # pyright: ignore[reportCallIssue]  # fields come from the environment
