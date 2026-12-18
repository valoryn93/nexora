"""Konfiguration von Nexora.

Quellen in absteigender Priorität:

1. Umgebungsvariablen mit Präfix ``NEXORA_`` (verschachtelt über ``__``,
   z. B. ``NEXORA_DATABASE__URL``)
2. TOML-Datei (Standard: ``/etc/nexora/nexora.toml``, überschreibbar mit
   ``NEXORA_CONFIG_FILE``)
3. Eingebaute Standardwerte

Die Konfigurationsdatei enthält keine Geheimnisse. Die Datenbank wird über den
Unix-Socket mit Peer-Authentifizierung angesprochen, daher steht im
Standard-DSN kein Passwort.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

DEFAULT_CONFIG_FILE = Path("/etc/nexora/nexora.toml")
CONFIG_FILE_ENV = "NEXORA_CONFIG_FILE"

DEFAULT_DATABASE_URL = "postgresql+asyncpg://nexora-api@/nexora?host=/run/postgresql"


class ConfigError(Exception):
    """Die Konfiguration ist unvollständig oder ungültig."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DatabaseSettings(_Section):
    url: SecretStr = SecretStr(DEFAULT_DATABASE_URL)
    pool_size: int = Field(default=5, ge=1, le=50)
    max_overflow: int = Field(default=5, ge=0, le=50)
    connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    statement_timeout_ms: int = Field(default=30_000, ge=1_000, le=600_000)

    @field_validator("url")
    @classmethod
    def _require_asyncpg(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if not raw.startswith("postgresql+asyncpg://"):
            raise ValueError("database.url muss mit 'postgresql+asyncpg://' beginnen")
        return value

    def masked_url(self) -> str:
        """DSN ohne Passwort, geeignet für Logs und Diagnoseausgaben."""
        parts = urlsplit(self.url.get_secret_value())
        netloc = parts.netloc
        if "@" in netloc:
            userinfo, host = netloc.rsplit("@", 1)
            user = userinfo.split(":", 1)[0]
            netloc = f"{user}:***@{host}" if ":" in userinfo else f"{user}@{host}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


class ApiSettings(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8100, ge=1, le=65535)
    # Adressen, deren X-Forwarded-*-Header vertraut wird (Reverse Proxy Caddy).
    forwarded_allow_ips: str = "127.0.0.1"

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        # Die API wird ausschließlich über Caddy erreicht und darf nicht im Netz lauschen.
        if value not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("api.host muss eine Loopback-Adresse sein (Zugriff nur über Caddy)")
        return value


class SecuritySettings(_Section):
    # 32 zufällige Bytes, Base64-kodiert; Rechte höchstens 0440 (root:nexora-secrets).
    master_key_file: Path = Path("/etc/nexora/secrets/master.key")
    session_idle_minutes: int = Field(default=30, ge=5, le=1440)
    session_absolute_hours: int = Field(default=12, ge=1, le=168)
    login_max_failures: int = Field(default=10, ge=3, le=100)
    lockout_minutes: int = Field(default=15, ge=1, le=1440)
    # Anmeldeversuche je Client-IP innerhalb des Fensters
    login_rate_limit: int = Field(default=30, ge=5, le=1000)
    login_rate_window_seconds: int = Field(default=300, ge=10, le=3600)
    totp_issuer: str = Field(default="Nexora", min_length=1, max_length=64)


class JobSettings(_Section):
    poll_interval_seconds: float = Field(default=2.0, ge=0.1, le=60)
    # Ein Job gilt als verwaist, wenn sein Worker die Lease so lange nicht verlängert.
    lease_seconds: int = Field(default=60, ge=10, le=3600)
    heartbeat_seconds: int = Field(default=15, ge=1, le=600)
    reaper_interval_seconds: int = Field(default=30, ge=1, le=600)
    scheduler_interval_seconds: int = Field(default=30, ge=1, le=600)
    shutdown_grace_seconds: int = Field(default=60, ge=1, le=3600)
    # Abgeschlossene Jobs samt Protokoll werden danach gelöscht.
    retention_days: int = Field(default=180, ge=1, le=3650)


class DiscoverySettings(_Section):
    # Zeitlimit je API-Anfrage an Proxmox VE / PBS
    request_timeout_seconds: float = Field(default=20.0, ge=1, le=300)
    # Obergrenze einer Antwort (Schutz vor Speicherüberlauf)
    max_response_bytes: int = Field(default=16 * 1024 * 1024, ge=65536, le=256 * 1024 * 1024)
    # Nur für Tests: Verbindungen zu Loopback-Adressen erlauben
    allow_loopback: bool = False


class SshSettings(_Section):
    connect_timeout_seconds: float = Field(default=15.0, ge=1, le=120)
    command_timeout_seconds: float = Field(default=120.0, ge=5, le=1800)
    # Obergrenze je Befehlsausgabe (Paketliste großer Systeme: einige 100 KiB)
    max_output_bytes: int = Field(default=16 * 1024 * 1024, ge=65536, le=256 * 1024 * 1024)
    # Vom Installer geschrieben; liefert die Adresse von Nexora für das Setup-Skript
    install_conf: Path = Path("/etc/nexora/install.conf")


class SnmpSettings(_Section):
    # Zeitlimit je SNMP-Anfrage (UDP) und Anzahl Wiederholungen
    timeout_seconds: float = Field(default=3.0, ge=0.5, le=30)
    retries: int = Field(default=1, ge=0, le=5)


class ScanSettings(_Section):
    # Wartezeit je Port und gleichzeitige Verbindungsversuche beim Netzwerkscan
    port_timeout_seconds: float = Field(default=0.8, ge=0.1, le=10)
    concurrency: int = Field(default=256, ge=1, le=1024)


class ReportSettings(_Section):
    # Ablage der PDF-Berichte (muss für den Worker beschreibbar sein)
    directory: Path = Path("/var/lib/nexora/reports")
    # Berichte älter als diese Anzahl Tage werden gelöscht (0 = nie)
    retention_days: int = Field(default=90, ge=0, le=3650)


class UpdateSettings(_Section):
    """Updates aus GitHub-Releases (siehe nexora.update)."""

    # owner/name des Repositorys; steht bewusst in der Datei (root), nicht in der Datenbank
    repository: str = "valoryn93/nexora"
    # Auftragsordner (schreibt die API) und Statusordner (schreibt nur der Root-Updater)
    request_dir: Path = Path("/var/lib/nexora/update-request")
    state_dir: Path = Path("/var/lib/nexora-update")
    timeout_seconds: float = Field(default=20.0, ge=1, le=120)
    max_download_bytes: int = Field(
        default=512 * 1024 * 1024, ge=1024 * 1024, le=4 * 1024 * 1024 * 1024
    )
    install_timeout_seconds: int = Field(default=3600, ge=60, le=6 * 3600)
    # Liefert dem Root-Updater den Token (läuft als Dienstbenutzer, siehe install.sh)
    token_command: list[str] = ["/usr/local/sbin/nexora-manage", "update-token"]

    @field_validator("repository")
    @classmethod
    def _repository_format(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}", value):
            raise ValueError("erwartet owner/name, z. B. valoryn93/nexora")
        return value


class LoggingSettings(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    format: Literal["json", "text"] = "json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXORA_",
        env_nested_delimiter="__",
        extra="forbid",
        frozen=True,
    )

    environment: Literal["production", "development", "test"] = "production"
    database: DatabaseSettings = DatabaseSettings()
    api: ApiSettings = ApiSettings()
    security: SecuritySettings = SecuritySettings()
    jobs: JobSettings = JobSettings()
    discovery: DiscoverySettings = DiscoverySettings()
    ssh: SshSettings = SshSettings()
    snmp: SnmpSettings = SnmpSettings()
    scan: ScanSettings = ScanSettings()
    reports: ReportSettings = ReportSettings()
    update: UpdateSettings = UpdateSettings()
    logging: LoggingSettings = LoggingSettings()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        config_file = _resolve_config_file()
        if config_file is not None:
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=config_file))
        return tuple(sources)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def _resolve_config_file() -> Path | None:
    explicit = os.environ.get(CONFIG_FILE_ENV)
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"Konfigurationsdatei nicht gefunden: {path}")
        return path
    if DEFAULT_CONFIG_FILE.is_file():
        return DEFAULT_CONFIG_FILE
    return None


def load_settings() -> Settings:
    """Lädt und validiert die Konfiguration; Fehler werden als ConfigError gemeldet."""
    from pydantic import ValidationError

    try:
        return Settings()
    except ValidationError as exc:
        # Nur Ort und Meldung ausgeben, niemals den Eingabewert (könnte ein Secret sein).
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"Ungültige Konfiguration: {details}") from None
    except (OSError, ValueError) as exc:
        # z. B. eine syntaktisch fehlerhafte TOML-Datei
        raise ConfigError(f"Konfiguration kann nicht gelesen werden: {exc}") from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
