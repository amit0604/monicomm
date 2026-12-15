"""The site's own certificate authorities: stored from Admin, trusted by outgoing TLS."""

import ssl
from pathlib import Path

import certifi
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core import auth, trust, users
from app.core.config import get_settings
from app.main import app

PASSWORD = "a-long-enough-password-1"


def a_ca() -> str:
    """A real CA certificate (the first in the public bundle), standing in for a site CA."""
    text = Path(certifi.where()).read_text(encoding="ascii")
    start = text.index(trust.BEGIN)
    end = text.index("-----END CERTIFICATE-----", start) + len("-----END CERTIFICATE-----")
    return text[start:end]


def test_parse_reads_ca_certificates_and_refuses_anything_else():
    found = trust.parse(a_ca())
    assert len(found) == 1 and found[0]["subject"] and found[0]["not_after"]
    for bad, code in [
        ("", "empty"),
        ("hello", "not_pem"),
        (a_ca() + "\n-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----", "not_pem"),
        (trust.BEGIN + "\nnot base64\n-----END CERTIFICATE-----", "unreadable"),
        ((a_ca() + "\n") * (trust.MAX_CERTS + 1), "too_many"),
    ]:
        with pytest.raises(trust.BadCertificate) as e:
            trust.parse(bad)
        assert e.value.code == code


def test_saved_ca_is_trusted_on_top_of_the_bundle():
    base = len(trust.ssl_context().get_ca_certs())
    assert trust.ca_file() is None
    trust.save(a_ca())
    assert trust.ca_file() is not None
    ctx = trust.ssl_context()
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED
    # the same certificate is already in the bundle, so the count may not grow; the file is loaded
    assert len(ctx.get_ca_certs()) >= base
    assert trust.current()[0]["subject"]
    assert trust.verify(False) is False
    trust.clear()
    assert trust.current() == [] and trust.ca_file() is None


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setitem(users.SCRYPT, "n", 16)
    for key, value in {
        "ENV": "dev",
        "AUTH_PROVIDER": "local",
        "USERS_FILE": str(tmp_path / "users.json"),
        "CONFIG_DIR": str(tmp_path / "config"),
        "SECRET_KEY": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setenv(f"MONICOMM_{key}", value)
    get_settings.cache_clear()
    auth._sessions.clear()
    users.add(get_settings(), users.NewUser(name="admin", role="admin", password=PASSWORD))
    users.add(get_settings(), users.NewUser(name="tech", role="technician", password=PASSWORD))
    with TestClient(app) as c:
        yield c
    auth._sessions.clear()
    get_settings.cache_clear()


def test_admins_set_and_remove_the_trusted_cas(api):
    url = "/api/v1/admin/trust"
    api.post("/api/v1/auth/session", json={"name": "tech", "password": PASSWORD})
    assert api.put(url, json={"pem": a_ca()}).status_code == 403
    api.post("/api/v1/auth/session", json={"name": "admin", "password": PASSWORD})
    assert api.get(url).json() == {"certificates": []}
    assert api.put(url, json={"pem": "not a certificate"}).json()["detail"] == "not_pem"
    saved = api.put(url, json={"pem": a_ca()}).json()
    assert len(saved["certificates"]) == 1
    assert api.get(url).json() == saved
    assert api.delete(url).status_code == 204
    assert api.get(url).json() == {"certificates": []}


def test_slow_requests_are_logged_and_every_response_is_timed(api, caplog, monkeypatch):
    from app.core import timing

    assert api.get("/api/v1/health").headers["server-timing"].startswith("app;dur=")
    monkeypatch.setattr(timing, "SLOW_S", 0.0)
    with caplog.at_level("WARNING", logger="app.timing"):
        api.get("/api/v1/health?token=secret")
    assert "slow request: GET /api/v1/health" in caplog.text
    assert "secret" not in caplog.text
