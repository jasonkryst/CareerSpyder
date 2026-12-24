"""Per-account and per-target throttles on unauthenticated auth endpoints (#331)."""
from unittest.mock import patch

from app.web import ratelimit


def _login(client, username, password, ip):
    # Each attempt comes from a different peer address, as in a distributed
    # guessing attack: the per-IP limit alone would never trip.
    with patch.object(ratelimit, "_client_ip", return_value=ip):
        return client.post(
            "/login", data={"username": username, "password": password}, follow_redirects=False,
        )


def test_failed_logins_from_many_ips_lock_the_username(unauthed_client):
    for i in range(ratelimit.LOGIN_USER_MAX):
        assert _login(unauthed_client, "admin", "wrong-password", f"198.51.100.{i}").status_code == 401
    resp = _login(unauthed_client, "admin", "wrong-password", "203.0.113.200")
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers


def test_username_lock_also_blocks_the_right_password(unauthed_client):
    for i in range(ratelimit.LOGIN_USER_MAX):
        _login(unauthed_client, "admin", "wrong-password", f"198.51.100.{i}")
    assert _login(unauthed_client, "admin", "password123", "203.0.113.200").status_code == 429


def test_username_lock_is_case_insensitive(unauthed_client):
    for i in range(ratelimit.LOGIN_USER_MAX):
        _login(unauthed_client, "ADMIN" if i % 2 else "admin", "wrong", f"198.51.100.{i}")
    assert _login(unauthed_client, "Admin", "wrong", "203.0.113.200").status_code == 429


def test_successful_logins_do_not_count_toward_the_username_lock(unauthed_client):
    for i in range(ratelimit.LOGIN_USER_MAX + 2):
        resp = _login(unauthed_client, "admin", "password123", f"198.51.100.{i}")
        assert resp.status_code == 303
        unauthed_client.post("/logout")


def test_username_lock_is_per_username(unauthed_client):
    for i in range(ratelimit.LOGIN_USER_MAX):
        _login(unauthed_client, "admin", "wrong", f"198.51.100.{i}")
    # A different (unknown) username is not affected by admin's lock.
    assert _login(unauthed_client, "someone-else", "wrong", "203.0.113.200").status_code == 401


def test_unknown_usernames_are_throttled_too(unauthed_client):
    # Otherwise the 429-vs-401 difference would reveal which usernames exist.
    for i in range(ratelimit.LOGIN_USER_MAX):
        _login(unauthed_client, "ghost", "wrong", f"198.51.100.{i}")
    assert _login(unauthed_client, "ghost", "wrong", "203.0.113.200").status_code == 429


def _recover(client, email, ip):
    with patch.object(ratelimit, "_client_ip", return_value=ip):
        return client.post("/account-recovery", data={"email": email})


def test_recovery_emails_to_one_address_are_capped_across_ips(unauthed_client):
    sent = []
    with patch("app.web.routes_auth._send_recovery_email", side_effect=lambda *a: sent.append(a)):
        for i in range(ratelimit.RECOVERY_EMAIL_MAX + 3):
            resp = _recover(unauthed_client, "admin@test.local", f"198.51.100.{i}")
            assert resp.status_code == 200
    assert len(sent) == ratelimit.RECOVERY_EMAIL_MAX


def test_recovery_cap_answers_identically_when_limited(unauthed_client):
    with patch("app.web.routes_auth._send_recovery_email"):
        first = _recover(unauthed_client, "admin@test.local", "198.51.100.1")
        for i in range(ratelimit.RECOVERY_EMAIL_MAX + 1):
            last = _recover(unauthed_client, "admin@test.local", f"198.51.100.{i + 2}")
    assert last.status_code == first.status_code == 200
    assert last.text == first.text


def test_recovery_cap_is_per_address_and_case_insensitive(unauthed_client):
    sent = []
    with patch("app.web.routes_auth._send_recovery_email", side_effect=lambda *a: sent.append(a)):
        for i in range(ratelimit.RECOVERY_EMAIL_MAX):
            _recover(unauthed_client, "ADMIN@test.local", f"198.51.100.{i}")
        _recover(unauthed_client, "admin@test.local", "203.0.113.1")
    assert len(sent) == ratelimit.RECOVERY_EMAIL_MAX
