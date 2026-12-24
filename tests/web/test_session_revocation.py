from fastapi.testclient import TestClient

from app import db
from app.web.auth import generate_reset_token


def _second_browser(client) -> TestClient:
    other = TestClient(client.app)
    other.cookies.set("session", client.cookies.get("session"))
    return other


def test_changing_password_logs_out_other_sessions(member_client):
    other = _second_browser(member_client)
    assert other.get("/jobs", follow_redirects=False).status_code == 200
    resp = member_client.post("/settings/account/password", data={
        "current_password": "member123", "new_password": "newpass123", "new_password_confirm": "newpass123",
    }, follow_redirects=False)
    assert resp.status_code == 303
    stale = other.get("/jobs", follow_redirects=False)
    assert stale.status_code == 303 and stale.headers["location"] == "/login"
    assert member_client.get("/jobs", follow_redirects=False).status_code == 200


def test_password_reset_logs_out_existing_sessions(member_client, member_user_id):
    with member_client.app.state.pool.connection() as conn:
        user = db.get_user_by_id_with_hash(conn, member_user_id)
    token = generate_reset_token(member_client.app.state.secret_key, user["id"], user["email"], user["password_hash"])
    anon = TestClient(member_client.app)
    anon.post("/reset-password", data={"token": token, "password": "resetpass1", "password_confirm": "resetpass1"})
    resp = member_client.get("/jobs", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


def test_stale_session_login_form_shows_form_not_redirect(member_client, member_user_id):
    # A session whose password fingerprint is stale (password changed on another
    # client) must not redirect GET /login to "/" -- request.state.user is None
    # for it (set by UserContextMiddleware after the fingerprint check), even
    # though the raw session cookie still carries a user_id.
    from app.web.auth import hash_password

    other = _second_browser(member_client)
    with member_client.app.state.pool.connection() as conn:
        db.update_password(conn, member_user_id, hash_password("changed12345"))
    resp = other.get("/login", follow_redirects=False)
    assert resp.status_code == 200


def test_legacy_session_without_fingerprint_is_logged_out(member_client, member_user_id, monkeypatch):
    # A cookie minted before this change carries only user_id (same encoding
    # as starlette.middleware.sessions: base64(json) signed with TimestampSigner).
    import base64
    import json

    from itsdangerous import TimestampSigner
    signer = TimestampSigner(member_client.app.state.secret_key)
    legacy = signer.sign(base64.b64encode(json.dumps({"user_id": member_user_id}).encode())).decode()
    other = TestClient(member_client.app)
    other.cookies.set("session", legacy)
    resp = other.get("/jobs", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


# --- #326: server-side revocation --------------------------------------------

def _sign_in(app, username="member1", password="member123") -> TestClient:
    c = TestClient(app)
    resp = c.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert resp.status_code == 303
    return c


def test_a_cookie_captured_before_logout_is_rejected_after_it(member_client):
    stolen = _second_browser(member_client)  # attacker's copy of the cookie
    assert stolen.get("/jobs", follow_redirects=False).status_code == 200
    member_client.post("/logout", follow_redirects=False)
    replay = stolen.get("/jobs", follow_redirects=False)
    assert replay.status_code == 303 and replay.headers["location"] == "/login"


def test_logging_out_on_one_device_keeps_other_devices_signed_in(member_client):
    laptop = _sign_in(member_client.app)
    member_client.post("/logout", follow_redirects=False)
    assert laptop.get("/jobs", follow_redirects=False).status_code == 200


def test_sign_out_other_devices_keeps_the_current_one(member_client):
    phone = _sign_in(member_client.app)
    laptop = _sign_in(member_client.app)
    resp = member_client.post("/settings/account/sessions/revoke-others", follow_redirects=False)
    assert resp.status_code == 303
    assert member_client.get("/jobs", follow_redirects=False).status_code == 200
    for other in (phone, laptop):
        r = other.get("/jobs", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_sign_out_other_devices_requires_post(member_client):
    assert member_client.get("/settings/account/sessions/revoke-others").status_code == 405


def test_sign_out_other_devices_requires_sign_in(unauthed_client):
    resp = unauthed_client.post("/settings/account/sessions/revoke-others", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


def test_account_page_shows_the_other_session_count(member_client):
    _sign_in(member_client.app)
    _sign_in(member_client.app)
    page = member_client.get("/settings/account").text
    assert "Sign out of all other devices" in page
    assert "2 other" in page


def test_a_forged_cookie_with_a_made_up_session_id_is_rejected(member_client, member_user_id):
    import base64
    import json

    from itsdangerous import TimestampSigner

    from app.web.auth import password_fingerprint
    with member_client.app.state.pool.connection() as conn:
        user = db.get_user_by_id_with_hash(conn, member_user_id)
    payload = {"user_id": member_user_id, "pw_fp": password_fingerprint(user["password_hash"]),
               "sid": "made-up-session-id-0000000000000000000"}
    signer = TimestampSigner(member_client.app.state.secret_key)
    forged = signer.sign(base64.b64encode(json.dumps(payload).encode())).decode()
    other = TestClient(member_client.app)
    other.cookies.set("session", forged)
    assert other.get("/jobs", follow_redirects=False).status_code == 303


def test_server_side_session_lifetime_is_enforced(member_client, member_user_id):
    with member_client.app.state.pool.connection() as conn:
        conn.execute("UPDATE user_sessions SET created_at = NOW() - INTERVAL '8 days' WHERE user_id = %s",
                     (member_user_id,))
        conn.commit()
    assert member_client.get("/jobs", follow_redirects=False).status_code == 303


def test_idle_timeout_is_opt_in(member_client, member_user_id, monkeypatch):
    with member_client.app.state.pool.connection() as conn:
        conn.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '3 hours' WHERE user_id = %s",
                     (member_user_id,))
        conn.commit()
    assert member_client.get("/jobs", follow_redirects=False).status_code == 200
    with member_client.app.state.pool.connection() as conn:
        conn.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '3 hours' WHERE user_id = %s",
                     (member_user_id,))
        conn.commit()
    monkeypatch.setenv("SESSION_IDLE_HOURS", "2")
    assert member_client.get("/jobs", follow_redirects=False).status_code == 303


def test_deactivating_a_user_ends_their_sessions(client, member_user_id_for_admin):
    from app.web.auth import hash_password  # noqa: F401
    member = _sign_in(client.app, "member2", "member123")
    client.post(f"/users/{member_user_id_for_admin}/deactivate", follow_redirects=False)
    with client.app.state.pool.connection() as conn:
        assert db.count_user_sessions(conn, member_user_id_for_admin) == 0
    assert member.get("/jobs", follow_redirects=False).status_code == 303


def test_each_sign_in_gets_a_new_session_id(member_client):
    first = member_client.cookies.get("session")
    member_client.post("/logout", follow_redirects=False)
    member_client.post("/login", data={"username": "member1", "password": "member123"}, follow_redirects=False)
    assert member_client.cookies.get("session") != first
