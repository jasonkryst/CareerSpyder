"""Stored-value validation at the routes and templates (#333)."""
import json

from app import db
from app.models import Job


def _seed_job(client, user_id, key="k1"):
    with client.app.state.pool.connection() as conn:
        db.save_jobs(conn, [Job(key=key, title="T", url="https://x.test/1", source_name="S")],
                     db.start_run(conn), user_id=user_id)


def test_notes_at_the_limit_are_saved(client, admin_user_id):
    _seed_job(client, admin_user_id)
    resp = client.post("/jobs/notes", data={"key": "k1", "notes": "n" * 5000},
                       headers={"Accept": "application/json"})
    assert resp.status_code == 200


def test_oversized_notes_are_rejected(client, admin_user_id):
    _seed_job(client, admin_user_id)
    resp = client.post("/jobs/notes", data={"key": "k1", "notes": "n" * 5001},
                       headers={"Accept": "application/json"})
    assert resp.status_code == 400
    with client.app.state.pool.connection() as conn:
        notes = conn.execute("SELECT notes FROM jobs WHERE key = 'k1'").fetchone()[0]
    assert notes is None


def test_oversized_location_override_is_rejected(client, admin_user_id):
    _seed_job(client, admin_user_id)
    resp = client.post("/jobs/location-override", data={"key": "k1", "location": "L" * 201})
    assert resp.status_code == 400


def test_oversized_duplicate_reference_is_rejected(client, admin_user_id):
    _seed_job(client, admin_user_id)
    resp = client.post("/jobs/duplicate", data={"key": "k1", "duplicate_of": "d" * 501})
    assert resp.status_code == 400


def test_import_replaces_an_invalid_source_id(client, admin_user_id):
    payload = {"sources": [{"type": "greenhouse", "id": "../../users/x", "name": "G", "board_token": "g"}]}
    resp = client.post(
        "/settings/data/import?force=1",
        files={"file": ("settings.json", json.dumps(payload), "application/json")},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    with client.app.state.pool.connection() as conn:
        ids = [s.id for s in db.list_sources(conn, admin_user_id)]
    assert len(ids) == 1
    assert ids[0] != "../../users/x"
    assert "/" not in ids[0]


def test_import_rejects_a_findly_javascript_url(client):
    payload = {"sources": [{"type": "findly", "name": "F", "org_id": "1",
                            "career_site_url": "javascript:alert(1)"}]}
    resp = client.post(
        "/settings/data/import?force=1",
        files={"file": ("settings.json", json.dumps(payload), "application/json")},
    )
    assert resp.status_code == 400


def test_external_link_macro_neutralizes_non_http_urls():
    from app.web.templating import templates
    tpl = templates.env.from_string(
        '{% from "_external_link.html" import external_link %}{{ external_link(u, "x") }}'
    )
    assert 'href="#"' in tpl.render(u="javascript:alert(1)")
    assert 'href="#"' in tpl.render(u=" JaVaScRiPt:alert(1)")
    assert 'href="https://ok.example/"' in tpl.render(u="https://ok.example/")


def test_dashboard_neutralizes_a_legacy_failed_source_javascript_url(client, admin_user_id):
    with client.app.state.pool.connection() as conn:
        run_id = db.start_run(conn, user_id=admin_user_id)
        conn.execute(
            "UPDATE runs SET finished_at = NOW(), failed_sources = %s WHERE id = %s",
            (json.dumps([{"name": "Legacy", "url": "javascript:alert(document.cookie)"}]), run_id),
        )
        conn.commit()
    body = client.get("/").text
    assert "javascript:alert" not in body
    assert "Legacy" in body
