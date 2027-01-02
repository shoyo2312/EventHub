from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://eventhub:eventhub@localhost:5432/eventhub"
    redis_url: str = "redis://localhost:6379/0"
    # Connections per process. When all are busy, a request waits 3 seconds, then gets a 503.
    db_pool_size: int = Field(default=15, gt=0)

    app_env: Literal["development", "production"] = "development"
    # The commit the image was built from (Dockerfile ARG RELEASE), shown by /health/live.
    release: str = "dev"

    # Error reports (app/observability.py). Empty: none are sent, dev only. The environment
    # tells staging from production, which both run with APP_ENV=production.
    sentry_dsn: str = ""
    sentry_environment: str = "development"
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0, le=1)

    # No default: a secret published in the repo would let anyone sign admin tokens.
    jwt_secret: str = Field(min_length=32)
    jwt_expires_seconds: int = 7 * 86400  # customers: long enough to queue and pay (#22)
    jwt_staff_expires_seconds: int = 12 * 3600  # organizers and admins hold more power

    # The website (web/). Every link in an email starts here.
    frontend_url: str = "http://localhost:3000"
    # Posters: S3 API. MinIO from docker-compose.yml in dev, Cloudflare R2 in production.
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_bucket: str = ""
    # Public root of the bucket, no trailing slash: poster URLs are built from it.
    media_base_url: str = ""

    # Empty smtp_host: emails are logged instead of sent.
    smtp_host: str = ""
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = "EventHub <no-reply@eventhub.local>"
    # A mailbox someone reads: replies to our emails go there, and the website shows it. The domain
    # of mail_from only sends. Customers who are owed money reply with their account number.
    support_email: str = Field(default="", pattern=r"^([^\s@<>]+@[^\s@<>]+)?$")
    # Signs Resend's webhooks (whsec_...), which report addresses that cannot receive email.
    # Empty rejects every one.
    resend_webhook_secret: str = ""

    # Cloudflare Turnstile (app/captcha.py). Empty: registering needs no CAPTCHA, dev only.
    turnstile_secret_key: str = ""
    # Its public half, which the website shows the CAPTCHA with. Not in the list below, so that a
    # server without it still starts; but nobody can register there from the website.
    turnstile_site_key: str = ""

    # The terms and privacy policy the website shows now. Change it together with their text:
    # every customer is then asked to accept again (roadmap 3.6).
    terms_version: str = Field(default="dev", max_length=50)

    # Waiting room (US-31): customers let in per second, per show. Tune to what holds can absorb.
    queue_admit_per_second: int = Field(default=20, gt=0)
    # How long public pages (show list, event page, seat map) are served from Redis, and then by
    # Cloudflare: a seat map can be twice this old. 0 disables both.
    cache_ttl_seconds: int = 2

    # SePay (docs.sepay.vn). An empty webhook secret rejects every webhook.
    sepay_webhook_secret: str = ""
    # Empty: reconciliation cannot ask SePay, so overdue payments are only extended, then expired.
    sepay_api_token: str = ""
    sepay_api_url: str = "https://userapi.sepay.vn/v2"
    # The bank account customers transfer to. bank_code is the bank's name, as they read it.
    bank_code: str = "MBBank"
    # The same bank's 6-digit NAPAS number, inside the QR we make: 970418 BIDV, 970422 MB.
    # No default: the wrong one sends money to another bank. Empty: orders carry no qr_content.
    bank_bin: str = Field(default="", pattern=r"^([0-9]{6})?$")
    bank_account_number: str = ""
    bank_account_name: str = "EVENTHUB"

    @field_validator("media_base_url", "frontend_url")
    @classmethod
    def _no_trailing_slash(cls, url: str) -> str:
        return url.rstrip("/")  # URLs are built as f"{base}/{path}"

    @model_validator(mode="after")
    def _production_needs_real_settings(self):
        # Without these, webhooks are rejected, reconciliation expires paid orders unchecked,
        # and ticket emails are only logged, yet marked sent, or refused for an unverified sender.
        # Without smtp_user, app/mailer.py neither logs in nor encrypts: it starts TLS to log in.
        required = (
            "sepay_webhook_secret",
            "sepay_api_token",
            "bank_account_number",
            "bank_bin",
            "bank_code",
            "smtp_host",
            "smtp_user",
            "smtp_password",
            "resend_webhook_secret",
            "mail_from",
            "s3_endpoint_url",
            "s3_access_key_id",
            "s3_secret_access_key",
            "s3_bucket",
            "media_base_url",
            "turnstile_secret_key",
            "sentry_dsn",
            "terms_version",
        )
        missing = [name.upper() for name in required if not getattr(self, name)]
        # Their defaults are for development: another bank's name, and a port no email goes out by.
        missing += [n.upper() for n in ("bank_code", "smtp_port") if n not in self.model_fields_set]
        if not self.frontend_url.startswith("https://"):  # email links must not go to localhost
            missing.append("FRONTEND_URL (https://...)")
        if self.mail_from == type(self).model_fields["mail_from"].default:  # dev's .local sender
            missing.append("MAIL_FROM (a sender on your verified domain)")
        if self.sentry_environment != "staging" and not self.support_email:  # nobody replies there
            missing.append("SUPPORT_EMAIL (a mailbox someone reads)")
        if self.terms_version == type(self).model_fields["terms_version"].default:
            missing.append("TERMS_VERSION (the version of the published terms)")
        if self.turnstile_secret_key.startswith(("1x", "2x", "3x")):  # 1x... accepts any token
            missing.append("TURNSTILE_SECRET_KEY (not one of Cloudflare's test keys)")
        if self.app_env == "production" and missing:
            raise ValueError(f"APP_ENV=production requires {', '.join(missing)}")
        return self


settings = Settings()
