"""Application bootstrap settings and directory layout."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=Path("/data"))
    port: int = Field(default=8080, ge=1, le=65535)
    log_level: str = Field(default="INFO")
    immich_url: str = Field(default="")
    immich_api_key: str = Field(default="")
    frontend_dist_dir: Path = Field(default=Path("/app/frontend/dist"))
    allow_mock_tv: bool = Field(default=False)

    # Optional bootstrap Home Assistant / MQTT integration seeds
    mqtt_enabled: bool = Field(default=False)
    mqtt_host: str = Field(default="")
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_username: str = Field(default="")
    mqtt_password: str = Field(default="")
    mqtt_discovery_prefix: str = Field(default="homeassistant")
    mqtt_base_topic: str = Field(default="frame_the_immich")

    ha_enabled: bool = Field(default=False)
    ha_url: str = Field(default="")
    ha_token: str = Field(default="")
    public_base_url: str = Field(default="")
    # Extra comma-separated hostnames allowed in the Host header (e.g. a reverse-proxy domain)
    allowed_hosts: str = Field(default="")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "frame_the_immich.db"

    @property
    def tokens_dir(self) -> Path:
        return self.data_dir / "tokens"

    @property
    def previews_dir(self) -> Path:
        return self.data_dir / "previews"

    @property
    def snapshots_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def queue_dir(self) -> Path:
        return self.data_dir / "queue"

    @property
    def database_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path}"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tokens_dir.mkdir(parents=True, exist_ok=True)
        self.previews_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.queue_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Create a fresh Settings instance from the current environment."""
    return Settings()
