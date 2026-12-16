from __future__ import annotations

from pathlib import Path

import pytest

from nexora.core.config import DEFAULT_DATABASE_URL, ConfigError, DatabaseSettings, load_settings


def test_defaults_without_file() -> None:
    settings = load_settings()
    assert settings.environment == "production"
    assert settings.database.url.get_secret_value() == DEFAULT_DATABASE_URL
    assert settings.api.host == "127.0.0.1"
    assert settings.api.port == 8100


def test_toml_file_is_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "nexora.toml"
    cfg.write_text('[api]\nport = 9000\n[logging]\nlevel = "DEBUG"\n', encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    settings = load_settings()
    assert settings.api.port == 9000
    assert settings.logging.level == "DEBUG"


def test_env_overrides_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "nexora.toml"
    cfg.write_text("[api]\nport = 9000\n", encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("NEXORA_API__PORT", "9100")
    assert load_settings().api.port == 9100


def test_missing_explicit_file_is_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(tmp_path / "nope.toml"))
    with pytest.raises(ConfigError, match="nicht gefunden"):
        load_settings()


def test_unknown_key_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "nexora.toml"
    cfg.write_text("[api]\nprot = 9000\n", encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    with pytest.raises(ConfigError, match=r"api\.prot"):
        load_settings()


def test_broken_toml_is_config_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "nexora.toml"
    cfg.write_text("[api\nport = ", encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    with pytest.raises(ConfigError):
        load_settings()


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.10.5", "::"])  # noqa: S104
def test_api_must_listen_on_loopback(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXORA_API__HOST", host)
    with pytest.raises(ConfigError, match="Loopback"):
        load_settings()


def test_wrong_driver_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXORA_DATABASE__URL", "postgresql://u:geheim@db/x")
    with pytest.raises(ConfigError, match="asyncpg") as info:
        load_settings()
    assert "geheim" not in str(info.value)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+asyncpg://u:geheim@db:5432/x", "postgresql+asyncpg://u:***@db:5432/x"),
        (
            "postgresql+asyncpg://u@/x?host=/run/postgresql",
            "postgresql+asyncpg://u@/x?host=/run/postgresql",
        ),
        ("postgresql+asyncpg://db/x", "postgresql+asyncpg://db/x"),
    ],
)
def test_masked_url(url: str, expected: str) -> None:
    assert DatabaseSettings.model_validate({"url": url}).masked_url() == expected


def test_secret_not_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXORA_DATABASE__URL", "postgresql+asyncpg://u:geheim@db/x")
    settings = load_settings()
    assert "geheim" not in repr(settings)
