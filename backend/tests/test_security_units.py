from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pyotp
import pytest

from nexora.cli import EXIT_ERROR, EXIT_OK, main
from nexora.security import passwords, tokens, totp
from nexora.security.ratelimit import RateLimiter
from nexora.security.secretbox import (
    DecryptionError,
    MasterKeyError,
    SecretBox,
    generate_master_key,
    load_master_key,
)
from tests.conftest import TEST_MASTER_KEY

# ------------------------------------------------------------------ Secretbox


def test_secretbox_roundtrip_and_binding() -> None:
    box = SecretBox(os.urandom(32))
    nonce, ct = box.encrypt(b"geheim", b"id-1|totp")
    assert box.decrypt(nonce, ct, b"id-1|totp") == b"geheim"
    with pytest.raises(DecryptionError):
        box.decrypt(nonce, ct, b"id-2|totp")  # an anderen Datensatz gebunden
    tampered = bytes([ct[0] ^ 1]) + ct[1:]
    with pytest.raises(DecryptionError):
        box.decrypt(nonce, tampered, b"id-1|totp")


def test_secretbox_wrong_key() -> None:
    nonce, ct = SecretBox(os.urandom(32)).encrypt(b"x", b"a")
    with pytest.raises(DecryptionError):
        SecretBox(os.urandom(32)).decrypt(nonce, ct, b"a")


def test_nonces_are_unique() -> None:
    box = SecretBox(os.urandom(32))
    assert len({box.encrypt(b"x", b"a")[0] for _ in range(200)}) == 200


def _key_file(tmp_path: Path, content: str, mode: int) -> Path:
    path = tmp_path / "master.key"
    path.write_text(content, encoding="ascii")
    path.chmod(mode)
    return path


def test_load_master_key_ok(tmp_path: Path) -> None:
    key = generate_master_key()
    assert load_master_key(_key_file(tmp_path, key + "\n", 0o440)) == base64.b64decode(key)


@pytest.mark.parametrize("mode", [0o644, 0o460, 0o604, 0o666])
def test_load_master_key_rejects_open_permissions(tmp_path: Path, mode: int) -> None:
    with pytest.raises(MasterKeyError, match="zu offene Rechte"):
        load_master_key(_key_file(tmp_path, generate_master_key(), mode))


@pytest.mark.parametrize("content", ["kein-base64!!", base64.b64encode(b"zu-kurz").decode(), ""])
def test_load_master_key_rejects_invalid_content(tmp_path: Path, content: str) -> None:
    with pytest.raises(MasterKeyError):
        load_master_key(_key_file(tmp_path, content, 0o400))


def test_load_master_key_missing(tmp_path: Path) -> None:
    with pytest.raises(MasterKeyError, match="nicht gefunden"):
        load_master_key(tmp_path / "fehlt.key")


# ------------------------------------------------------------------ Passwörter


def test_password_hash_and_verify() -> None:
    hashed = passwords.hash_password("Ein-Sicheres-Passwort-1")
    assert hashed.startswith("$argon2id$")
    assert passwords.verify_password(hashed, "Ein-Sicheres-Passwort-1") == (True, False)
    assert passwords.verify_password(hashed, "falsch") == (False, False)
    assert passwords.verify_password("kein-hash", "x") == (False, False)
    assert passwords.verify_password(None, "x") == (False, False)


def test_password_unicode_normalization() -> None:
    # "é" als ein Zeichen und als e + Akzent gelten als dasselbe Passwort.
    hashed = passwords.hash_password("Café-Sicheres-Wort-12")
    assert passwords.verify_password(hashed, "Café-Sicheres-Wort-12")[0]


def test_password_rehash_detected() -> None:
    from argon2 import PasswordHasher

    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("Altes-Passwort-123")
    assert passwords.verify_password(weak, "Altes-Passwort-123") == (True, True)


@pytest.mark.parametrize("candidate", ["            ", "x" * 129, "Passwort12345", "abababababab"])
def test_password_policy_rejects(candidate: str) -> None:
    with pytest.raises(passwords.PasswordPolicyError):
        passwords.validate_password(candidate)


def test_password_policy_accepts_passphrase() -> None:
    passwords.validate_password("drei kleine Haeuser am See", "anna")


# ---------------------------------------------------------------------- Tokens


def test_tokens() -> None:
    token = tokens.new_token()
    assert len(token) >= 43
    assert tokens.hash_token(token) == tokens.hash_token(token)
    assert tokens.tokens_equal("abc", "abc") and not tokens.tokens_equal("abc", "abd")
    code = tokens.new_recovery_code()
    assert len(code) == 14 and code.count("-") == 2
    assert tokens.hash_recovery_code(code.upper()) == tokens.hash_recovery_code(code)


# ------------------------------------------------------------------------ TOTP


def test_totp_window_and_replay() -> None:
    secret = totp.generate_secret()
    now = 1_800_000_000.0
    current = int(now // 30)
    code_now = pyotp.TOTP(secret).at(now)
    assert totp.verify(secret, code_now, None, now=now) == current
    assert totp.verify(secret, code_now, current, now=now) is None  # Wiederverwendung
    previous = pyotp.TOTP(secret).at(now - 30)
    assert totp.verify(secret, previous, None, now=now) == current - 1
    too_old = pyotp.TOTP(secret).at(now - 90)
    assert totp.verify(secret, too_old, None, now=now) is None
    assert totp.verify(secret, "12345", None, now=now) is None
    assert totp.verify(secret, f"{code_now[:3]} {code_now[3:]}", None, now=now) == current


# ---------------------------------------------------------------- Ratenlimit


def test_rate_limiter_window() -> None:
    now = [0.0]
    limiter = RateLimiter(3, 10, clock=lambda: now[0])
    assert all(limiter.allow("k") for _ in range(3))
    assert not limiter.allow("k")
    assert limiter.retry_after("k") > 0
    assert limiter.allow("anderer-schluessel")
    now[0] = 10.5
    assert limiter.allow("k")
    limiter.reset("k")
    assert limiter.retry_after("k") == 0


def test_rate_limiter_bounded_memory() -> None:
    now = [0.0]
    limiter = RateLimiter(1, 10, clock=lambda: now[0], max_keys=5)
    for i in range(20):
        now[0] += 0.01
        limiter.allow(f"k{i}")
    assert len(limiter._hits) <= 5


# ------------------------------------------------------------------------- CLI


def _config(tmp_path: Path, dsn: str) -> Path:
    url = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    cfg = tmp_path / "nexora.toml"
    cfg.write_text(
        f'environment = "test"\n[database]\nurl = "{url}"\n'
        f'[security]\nmaster_key_file = "{TEST_MASTER_KEY}"\n[logging]\nformat = "text"\n',
        encoding="utf-8",
    )
    return cfg


def test_cli_create_admin_and_reset(
    fresh_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(_config(tmp_path, fresh_db)))
    assert main(["migrate"]) == EXIT_OK
    capsys.readouterr()

    assert main(["create-admin", "--username", "root-admin"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "root-admin" in out and "Startpasswort" in out

    assert main(["create-admin", "--if-no-users"]) == EXIT_OK
    assert "kein Administrator" in capsys.readouterr().out
    assert main(["create-admin"]) == EXIT_ERROR
    assert "bereits Benutzer" in capsys.readouterr().err
    assert main(["create-admin", "--username", "zweiter", "--force"]) == EXIT_OK
    capsys.readouterr()

    assert main(["reset-password", "root-admin", "--disable-totp"]) == EXIT_OK
    assert "Neues Startpasswort" in capsys.readouterr().out
    assert main(["reset-password", "gibtsnicht"]) == EXIT_ERROR
    assert "nicht gefunden" in capsys.readouterr().err

    assert main(["create-admin", "--username", "Böse Name", "--force"]) == EXIT_ERROR
    capsys.readouterr()

    assert main(["status"]) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["database_revision"] == "0011_access_passwords"


def test_totp_qr_is_standalone_svg() -> None:
    """Ein SVG in <img> braucht den Namensraum, sonst bleibt der QR-Code leer."""
    import base64

    from nexora.security.totp import qr_svg_data_uri

    uri = qr_svg_data_uri("otpauth://totp/Nexora:admin?secret=JBSWY3DPEHPK3PXP&issuer=Nexora")
    assert uri.startswith("data:image/svg+xml;base64,")
    svg = base64.b64decode(uri.split(",", 1)[1]).decode()
    assert svg.startswith("<svg") and 'xmlns="http://www.w3.org/2000/svg"' in svg
    assert "<path" in svg and "class=" not in svg
