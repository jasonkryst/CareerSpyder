import secrets

import pytest
from fastapi.testclient import TestClient

from app.web.config_checks import (
    public_base_url,
    session_cookie_secure,
    validate_secret_key,
)


@pytest.mark.parametrize("key", [
    "", "dev-insecure-secret-change-me", "change-me-generate-a-real-secret", "change-me", "short-key",
])
def test_weak_secret_keys_are_rejected(key):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_secret_key(key)


def test_a_generated_secret_key_is_accepted():
    validate_secret_key(secrets.token_hex(32))


def test_public_base_url_strips_trailing_slash_and_blank(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.com/")
    assert public_base_url() == "https://jobs.example.com"
    monkeypatch.setenv("PUBLIC_BASE_URL", "  ")
    assert public_base_url() is None


@pytest.mark.parametrize("base,expected", [
    ("https://jobs.example.com", True), ("http://nas.local:32600", False), (None, False),
])
def test_session_cookie_is_secure_only_for_https_deployments(base, expected):
    assert session_cookie_secure(base) is expected


def test_app_refuses_to_start_with_a_placeholder_secret_key(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "change-me-generate-a-real-secret")
    from app.web.main import app
    with pytest.raises(RuntimeError, match="SECRET_KEY"), TestClient(app):
        pass


# --- #330: the plaintext bootstrap password doesn't outlive startup ---------

def test_admin_password_is_removed_from_the_environment_after_startup(client):
    import os
    assert "ADMIN_PASSWORD" not in os.environ


def test_admin_can_still_sign_in_after_the_env_password_is_removed(client):
    # `client` is logged in as the seeded admin; a second sign-in still works.
    resp = client.post("/login", data={"username": "admin", "password": "password123"}, follow_redirects=False)
    assert resp.status_code == 303


# --- #334: ALLOWED_HOSTS defaults from PUBLIC_BASE_URL ---------------------

from app.web.config_checks import resolve_allowed_hosts  # noqa: E402


def test_explicit_allowed_hosts_win():
    assert resolve_allowed_hosts("jobs.example.com, localhost", "https://other.example") == [
        "jobs.example.com", "localhost",
    ]


def test_unset_allowed_hosts_derive_from_the_public_url():
    assert resolve_allowed_hosts("", "https://Jobs.Example.com:8443") == [
        "jobs.example.com", "localhost", "127.0.0.1",
    ]


def test_unset_everything_keeps_accepting_any_host():
    assert resolve_allowed_hosts("", None) == ["*"]


def test_whitespace_only_allowed_hosts_counts_as_unset():
    assert resolve_allowed_hosts("  ,  ", "https://jobs.example.com") == [
        "jobs.example.com", "localhost", "127.0.0.1",
    ]


def test_unparseable_public_url_falls_back_to_any_host():
    assert resolve_allowed_hosts("", "not a url") == ["*"]


def test_forged_host_is_rejected_when_only_public_url_is_set(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.com")
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    assert client.get("/login", headers={"Host": "evil.example"}).status_code == 400


def test_public_host_and_healthcheck_host_are_accepted(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.com")
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    assert client.get("/login", headers={"Host": "jobs.example.com"}).status_code in (200, 303)
    assert client.get("/login", headers={"Host": "localhost:8080"}).status_code in (200, 303)


def test_explicit_allowed_hosts_apply_without_a_restart(client, monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "only.example")
    assert client.get("/login", headers={"Host": "testserver"}).status_code == 400
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    assert client.get("/login", headers={"Host": "testserver"}).status_code in (200, 303)


def test_any_host_is_accepted_without_public_url_or_allowed_hosts(client, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    assert client.get("/login", headers={"Host": "anything.example"}).status_code in (200, 303)
