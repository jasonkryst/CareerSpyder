"""Confirmation flow for digest recipients (#335)."""
from unittest.mock import patch

from app import db, digest_recipients


def _prefs(client, *emails):
    return client.post(
        "/settings/preferences",
        data={"email_to": list(emails), "email_days": ["mon"]},
        follow_redirects=False,
    )


def test_member_adding_an_address_triggers_one_confirmation_email(member_client, member_user_id):
    with patch("app.digest_recipients.emailer.send_email") as send:
        assert _prefs(member_client, "member1@test.local", "friend@example.com").status_code == 303
    send.assert_called_once()
    kwargs = send.call_args.kwargs
    assert kwargs["email_to"] == ["friend@example.com"]
    assert "http://testserver/digest-recipients/confirm?token=" in kwargs["html_body"]
    assert "member1" in kwargs["html_body"]


def test_saving_again_within_a_day_does_not_resend(member_client):
    with patch("app.digest_recipients.emailer.send_email") as send:
        _prefs(member_client, "friend@example.com")
        _prefs(member_client, "friend@example.com")
    assert send.call_count == 1


def test_own_address_needs_no_confirmation(member_client):
    with patch("app.digest_recipients.emailer.send_email") as send:
        _prefs(member_client, "member1@test.local")
    send.assert_not_called()


def test_admin_addresses_need_no_confirmation(client):
    with patch("app.digest_recipients.emailer.send_email") as send:
        _prefs(client, "anyone@example.com")
    send.assert_not_called()


def test_no_confirmation_without_public_base_url(member_client, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    with patch("app.digest_recipients.emailer.send_email") as send:
        assert _prefs(member_client, "friend@example.com").status_code == 303
    send.assert_not_called()


def test_confirmations_per_user_are_capped(member_client):
    from app.web import routes_settings
    with patch("app.digest_recipients.emailer.send_email") as send:
        for batch in range(4):
            addrs = [f"p{batch}x{i}@example.com" for i in range(routes_settings.MAX_DIGEST_RECIPIENTS)]
            _prefs(member_client, *addrs)
    assert send.call_count == digest_recipients.MAX_CONFIRMATIONS_PER_DAY


def test_preferences_page_marks_pending_addresses(member_client):
    with patch("app.digest_recipients.emailer.send_email"):
        _prefs(member_client, "member1@test.local", "friend@example.com")
    page = member_client.get("/settings/preferences").text
    assert "Awaiting confirmation" in page
    assert "friend@example.com" in page


def test_import_does_not_make_an_address_deliverable(member_client, member_user_id):
    import json
    payload = {"sources": [], "preferences": {"email_to": ["friend@example.com"]}}
    with patch("app.digest_recipients.emailer.send_email") as send:
        member_client.post(
            "/settings/data/import?force=1",
            files={"file": ("s.json", json.dumps(payload), "application/json")},
        )
    with member_client.app.state.pool.connection() as conn:
        assert db.get_verified_recipients(conn, member_user_id) == set()
    send.assert_called_once()  # but it does start the confirmation


def _token(app, user_id, email="friend@example.com"):
    return digest_recipients.make_token(app.state.secret_key, user_id, email)


def test_confirm_link_shows_a_button_and_does_not_verify_on_get(unauthed_client, member_user_id_for_admin):
    token = _token(unauthed_client.app, member_user_id_for_admin)
    resp = unauthed_client.get(f"/digest-recipients/confirm?token={token}")
    assert resp.status_code == 200
    assert 'method="post"' in resp.text
    assert "friend@example.com" in resp.text
    with unauthed_client.app.state.pool.connection() as conn:
        # Link scanners that prefetch the URL must not confirm the address.
        assert db.get_verified_recipients(conn, member_user_id_for_admin) == set()


def test_confirm_post_verifies_the_address(unauthed_client, member_user_id_for_admin):
    token = _token(unauthed_client.app, member_user_id_for_admin)
    resp = unauthed_client.post("/digest-recipients/confirm", data={"token": token})
    assert resp.status_code == 200
    with unauthed_client.app.state.pool.connection() as conn:
        assert db.get_verified_recipients(conn, member_user_id_for_admin) == {"friend@example.com"}


def test_confirm_rejects_a_bad_token(unauthed_client):
    assert unauthed_client.get("/digest-recipients/confirm?token=nope").status_code == 400
    assert unauthed_client.post("/digest-recipients/confirm", data={"token": "nope"}).status_code == 400


def test_confirm_rejects_a_token_for_a_deleted_user(unauthed_client):
    token = _token(unauthed_client.app, "00000000-0000-0000-0000-000000000000")
    assert unauthed_client.post("/digest-recipients/confirm", data={"token": token}).status_code == 400


def test_confirm_page_escapes_the_address(unauthed_client, member_user_id_for_admin):
    token = _token(unauthed_client.app, member_user_id_for_admin, 'x"<script>@example.com')
    resp = unauthed_client.get(f"/digest-recipients/confirm?token={token}")
    assert "<script>@" not in resp.text
