from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validate process settings and store credentials as masked Pydantic secret values.

    Each setting is the upper-case environment variable of the same name, and
    .env.example explains what each one does. Defaults suit local
    development; production refuses to start until the unsafe ones are set.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite+aiosqlite:///./careline.db"
    livekit_url: str = "wss://example.livekit.cloud"
    livekit_api_key: SecretStr = SecretStr("dev-key")
    livekit_api_secret: SecretStr = SecretStr("dev-secret-at-least-32-characters")
    openai_api_key: SecretStr = SecretStr("")
    careline_agent_name: str = "careline-agent"
    careline_voice_model: str = "gpt-live-1"
    careline_voice: str = "marin"
    careline_backend_model: str = "gpt-5.6-luna"
    careline_triage_model: str = "gpt-6-luna"
    careline_max_tool_steps: Annotated[int, Field(ge=1, le=10)] = 6
    caller_lookup_hmac_secret: SecretStr = SecretStr("")
    # Route facility consultations to this test number when an override is configured.
    facility_contact_phone_override: Annotated[str | None, Field(pattern=r"^\+234\d{10}$")] = None
    # Call the selected facility over SIP before the workflow records any disclosure.
    facility_calling_enabled: bool = False
    livekit_sip_outbound_trunk_id: str = ""
    livekit_sip_outbound_number: Annotated[str, Field(pattern=r"^\+234\d{10}$")] = "+2348012345678"
    facility_registry_path: str = "data/facility_registry.json"
    spoken_places_path: str = "data/spoken_places.json"
    # Use the static spoken-place lookup and straight-line estimates for local routing.
    routing_provider: Literal["static", "google"] = "static"
    google_maps_api_key: SecretStr = SecretStr("")
    # Enable outbound callback dispatch in the jobs process. Disabled callbacks remain queued.
    telephony_callback_enabled: bool = False
    callback_dispatch_poll_seconds: Annotated[float, Field(ge=0.5, le=300)] = 10.0
    callback_dispatch_batch_size: Annotated[int, Field(ge=1, le=100)] = 10
    callback_max_dials: Annotated[int, Field(ge=1, le=10)] = 3
    callback_retry_minutes: Annotated[float, Field(ge=1, le=1_440)] = 15.0
    # Keep the default delivery lease longer than the provider's ten-second HTTP timeout.
    outbox_lease_seconds: Annotated[float, Field(ge=1, le=300)] = 60.0
    outbox_delivery_enabled: bool = True
    outbox_delivery_poll_seconds: Annotated[float, Field(ge=0.25, le=300)] = 1.0
    outbox_delivery_batch_size: Annotated[int, Field(ge=1, le=500)] = 25
    outbox_delivery_concurrency: Annotated[int, Field(ge=1, le=25)] = 4
    outbox_retry_delay_seconds: Annotated[float, Field(ge=0, le=60)] = 1.0
    outbox_retry_max_delay_seconds: Annotated[float, Field(ge=0, le=300)] = 60.0
    retention_enabled: bool = True
    retention_poll_seconds: Annotated[float, Field(ge=30, le=86_400)] = 3_600.0
    retention_batch_size: Annotated[int, Field(ge=1, le=5_000)] = 500
    retention_outbox_days: Annotated[int, Field(ge=1, le=365)] = 30
    database_pool_size: Annotated[int, Field(ge=1, le=100)] = 10
    database_max_overflow: Annotated[int, Field(ge=0, le=200)] = 20
    database_pool_timeout_seconds: Annotated[float, Field(ge=1, le=300)] = 30.0
    database_connect_timeout_seconds: Annotated[float, Field(ge=1, le=120)] = 10.0
    # When SMS delivery is disabled, the service still stores new texts in the outbox.
    sms_provider: Literal["sendchamp", "termii"] = "sendchamp"
    sms_api_url: str = "https://sandbox-api.sendchamp.com/api/v1/sms/send"
    sms_api_token: SecretStr = SecretStr("")
    sms_sender_id: Annotated[str, Field(min_length=2, max_length=20)] = "CareLine"
    sms_route: Literal["dnd", "non_dnd", "international"] = "non_dnd"
    termii_api_url: str = "https://api.ng.termii.com/api/sms/send"
    termii_api_key: SecretStr = SecretStr("")
    termii_sender_id: Annotated[str, Field(min_length=3, max_length=11)] = "CareLine"
    termii_channel: Literal["dnd", "generic"] = "dnd"
    sms_max_attempts: Annotated[int, Field(ge=1, le=10)] = 3
    redis_url: str = ""
    auto_create_schema: bool = True

    @property
    def has_livekit_credentials(self) -> bool:
        """Check whether the LiveKit URL and credentials have been set to usable values."""

        if self.livekit_url == "wss://example.livekit.cloud":
            return False
        if self.livekit_api_key.get_secret_value() == "dev-key":
            return False
        if self.livekit_api_secret.get_secret_value() == "dev-secret-at-least-32-characters":
            return False
        return True

    @property
    def livekit_http_url(self) -> str:
        """Convert the WebSocket URL for use by the LiveKit HTTP API client."""

        if self.livekit_url.startswith("wss://"):
            return "https://" + self.livekit_url.removeprefix("wss://")
        return self.livekit_url

    @model_validator(mode="after")
    def reject_unsafe_production_defaults(self) -> Settings:
        """Validate the production settings before the worker or jobs process starts."""

        if self.routing_provider == "google":
            if not self.google_maps_api_key.get_secret_value():
                raise ValueError("ROUTING_PROVIDER=google requires GOOGLE_MAPS_API_KEY")
        if self.environment != "production":
            return self
        errors: list[str] = []
        if not self.caller_lookup_hmac_secret.get_secret_value():
            errors.append("CALLER_LOOKUP_HMAC_SECRET for keyed caller identity")
        if not self.has_livekit_credentials:
            errors.append("real LiveKit credentials")
        if not self.telephony_callback_enabled:
            errors.append("TELEPHONY_CALLBACK_ENABLED=true so callbacks ring the caller")
        # Require a live facility consultation in production.
        if not self.facility_calling_enabled:
            errors.append("FACILITY_CALLING_ENABLED=true so facilities are called before handoff")
        if not self.livekit_sip_outbound_trunk_id:
            errors.append("LIVEKIT_SIP_OUTBOUND_TRUNK_ID for facility calls")
        if self.livekit_sip_outbound_number == "+2348012345678":
            errors.append("a real LIVEKIT_SIP_OUTBOUND_NUMBER")
        if self.facility_contact_phone_override:
            errors.append("FACILITY_CONTACT_PHONE_OVERRIDE must be empty in production")
        if self.routing_provider != "google":
            errors.append("ROUTING_PROVIDER=google so travel is worked out from real maps")
        if not self.openai_api_key.get_secret_value():
            errors.append("OPENAI_API_KEY")
        if not self.database_url.startswith("postgresql+asyncpg://"):
            errors.append("a postgresql+asyncpg DATABASE_URL")
        if self.auto_create_schema:
            errors.append("AUTO_CREATE_SCHEMA=false with migrations applied")
        if not self.outbox_delivery_enabled:
            errors.append("OUTBOX_DELIVERY_ENABLED=true so texts are sent")
        if self.sms_provider == "sendchamp":
            if not self.sms_api_token.get_secret_value():
                errors.append("SMS_API_TOKEN")
        if self.sms_provider == "termii":
            if not self.termii_api_key.get_secret_value():
                errors.append("TERMII_API_KEY")
        if errors:
            raise ValueError("Production configuration requires " + ", ".join(errors))
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache the validated settings for this process."""

    return Settings()
