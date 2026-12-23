import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ENV_PREFIX = "UMSEITIG_"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class FileSecretsSource(PydanticBaseSettingsSource):
    """Reads `UMSEITIG_<FIELD>_FILE` env variables; the file content is the value."""

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        path = os.environ.get(f"{ENV_PREFIX}{field_name.upper()}_FILE")
        value = Path(path).read_text().rstrip("\r\n") if path else None
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name, field in self.settings_cls.model_fields.items():
            value, key, _ = self.get_field_value(field, name)
            if value is not None:
                values[key] = value
        return values


class Settings(BaseSettings):
    # hide_input_in_errors keeps a too-short secret out of the error text (and docker logs)
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, hide_input_in_errors=True)

    secret_key: SecretStr = Field(min_length=32)
    data_dir: Path = Path("/data")
    import_dir: Path = Path("/import")
    export_dir: Path = Path("/export")
    database_url: str = ""
    base_url: str | None = None
    poll_seconds: int = Field(3, gt=0)
    load_pause_seconds: int = Field(60, gt=0)
    stable_seconds: int = Field(10, ge=0)  # 0 is valid: no quiet time needed
    import_polling: bool = False  # check the import folders every poll_seconds, do not watch them
    decode_timeout_seconds: int = Field(300, gt=0)
    max_file_mb: int = Field(300, gt=0)
    max_megapixels: int = Field(200, gt=0)
    exiftool: str = "exiftool"
    trusted_proxies: Annotated[list[str], NoDecode] = []
    static_dir: Path | None = None
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_scopes: str = "openid profile email groups"
    oidc_groups_claim: str = "groups"
    oidc_admin_groups: Annotated[list[str], NoDecode] = []
    oidc_editor_groups: Annotated[list[str], NoDecode] = []
    oidc_viewer_groups: Annotated[list[str], NoDecode] = []
    oidc_button_label: str = ""
    metrics_token: SecretStr | None = None
    # the bundled model server: both together make the default reader_1, see ai/readers_config.py
    model_url: str | None = None
    model_name: str | None = None
    # sent as a bearer token to UMSEITIG_MODEL_URL
    model_api_key: SecretStr | None = None
    # the image has it; without the file no rotation is suggested
    orientation_model: Path = Path("/app/models/orientation.onnx")
    places_db: Path = Path("/app/data/places.sqlite")  # absent: place lookup finds nothing

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, FileSecretsSource(settings_cls), env_settings)

    @field_validator(
        "trusted_proxies",
        "oidc_admin_groups",
        "oidc_editor_groups",
        "oidc_viewer_groups",
        mode="before",
    )
    @classmethod
    def _split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [p.strip() for p in value.split(",") if p.strip()]
        return value

    @model_validator(mode="after")
    def _derive_database_url(self) -> Settings:
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir}/umseitig.db"
        return self

    @model_validator(mode="after")
    def _check_oidc_issuer(self) -> Settings:
        if self.oidc_issuer:
            url = urlparse(self.oidc_issuer)
            loopback = url.scheme == "http" and url.hostname in LOCAL_HOSTS
            if (url.scheme != "https" and not loopback) or not url.hostname:
                raise ValueError(
                    "UMSEITIG_OIDC_ISSUER must be an https URL (http only for localhost)"
                )
        return self

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer and self.oidc_client_id and self.base_url)

    @property
    def oidc_redirect_uri(self) -> str:
        return f"{(self.base_url or '').rstrip('/')}/api/v1/auth/oidc/callback"

    @property
    def secure_cookies(self) -> bool:
        return not (self.base_url or "").lower().startswith("http://")

    def oidc_warning(self) -> str | None:
        if self.oidc_enabled or not (self.oidc_issuer or self.oidc_client_id):
            return None
        return (
            "OIDC is not enabled: it needs UMSEITIG_OIDC_ISSUER, UMSEITIG_OIDC_CLIENT_ID and "
            "UMSEITIG_BASE_URL together."
        )

    def plain_http_warning(self) -> str | None:
        if self.secure_cookies:
            return None
        host = urlparse(self.base_url or "").hostname
        if host in LOCAL_HOSTS:
            return None
        return (
            f"UMSEITIG_BASE_URL {self.base_url} uses plain HTTP: cookies are sent without the "
            "Secure flag and credentials travel unencrypted. Use HTTPS outside localhost."
        )

    def places_warning(self) -> str | None:
        if self.places_db.is_file():
            return None
        return (
            f"no place database at {self.places_db} (UMSEITIG_PLACES_DB): place lookup finds "
            "nothing. See the section Place database in docs/operations.md."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
