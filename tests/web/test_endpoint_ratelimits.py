"""Per-user rate limits on expensive / outbound endpoints (#325, #329)."""
from unittest.mock import patch

import pytest

from app.models import Job
from app.web import routes_jobs, routes_sources

_PREVIEW_FORM = {
    "type": "greenhouse", "name": "Acme", "board_token": "acme",
    "include_keywords": "", "exclude_keywords": "",
}


# --- /sources/report-unsupported (#325) -------------------------------------

def _report(client, url="https://unknown.example.com/careers"):
    return client.post("/sources/report-unsupported", json={"url": url})


def test_report_unsupported_is_rate_limited_per_user(client):
    fake = {"issue_url": None, "new_issue_url": "https://github.com/x/y/issues/new"}
    with patch("app.web.routes_sources.report_unsupported", return_value=fake) as rep:
        for _ in range(routes_sources.REPORT_LIMIT):
            assert _report(client).status_code == 200
        resp = _report(client)
    assert resp.status_code == 429
    assert "detail" in resp.json()
    assert rep.call_count == routes_sources.REPORT_LIMIT


def test_report_limit_is_per_user(client, member_client):
    fake = {"issue_url": None, "new_issue_url": "https://github.com/x/y/issues/new"}
    with patch("app.web.routes_sources.report_unsupported", return_value=fake):
        for _ in range(routes_sources.REPORT_LIMIT):
            _report(member_client)
        assert _report(member_client).status_code == 429
        assert _report(client).status_code == 200


def test_member_never_files_with_the_server_token(member_client, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "server-token")

    def boom(*a, **k):
        raise AssertionError("a member must not trigger an API call")

    with patch("app.platform_detector.requests.post", side_effect=boom):
        resp = _report(member_client)
    assert resp.status_code == 200
    assert resp.json()["issue_url"] is None
    assert resp.json()["new_issue_url"].startswith("https://github.com/")


def test_admin_files_with_the_server_token(client, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "server-token")
    fake = {"issue_url": "https://github.com/x/y/issues/9", "new_issue_url": None}
    with patch("app.web.routes_sources.report_unsupported", return_value=fake) as rep:
        _report(client)
    assert rep.call_args.kwargs["use_token"] is True


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "https://x.example/" + "a" * 600, "ftp://x.example"])
def test_report_rejects_invalid_urls_with_400(client, bad):
    assert _report(client, bad).status_code == 400


# --- /sources/test-preview (#329) -------------------------------------------

def test_preview_is_rate_limited_per_user(client):
    jobs = [Job(key="k", title="T", url="https://x.test/1", source_name="Acme")]
    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": lambda s: jobs}) as _:
        for _i in range(routes_sources.PREVIEW_LIMIT):
            assert client.post("/sources/test-preview", data=_PREVIEW_FORM).status_code == 200
        resp = client.post("/sources/test-preview", data=_PREVIEW_FORM)
    assert resp.status_code == 429
    # The form's JS shows result.error, so the 429 must use that key.
    assert "error" in resp.json()


def test_preview_limit_does_not_run_the_adapter(client):
    calls = []
    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": lambda s: calls.append(1) or []}):
        for _ in range(routes_sources.PREVIEW_LIMIT + 3):
            client.post("/sources/test-preview", data=_PREVIEW_FORM)
    assert len(calls) == routes_sources.PREVIEW_LIMIT


def test_preview_limit_is_per_user(client, member_client):
    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": lambda s: []}):
        for _ in range(routes_sources.PREVIEW_LIMIT):
            member_client.post("/sources/test-preview", data=_PREVIEW_FORM)
        assert member_client.post("/sources/test-preview", data=_PREVIEW_FORM).status_code == 429
        assert client.post("/sources/test-preview", data=_PREVIEW_FORM).status_code == 200


# --- /sources/detect-platform (#329) ----------------------------------------

def test_detect_platform_is_rate_limited_per_user(client):
    from app.platform_detector import DetectionResult
    result = DetectionResult(platform_type=None, confidence=None, fields={}, message="none")
    with patch("app.web.routes_sources.detect", return_value=result) as det:
        for _ in range(routes_sources.DETECT_LIMIT):
            assert client.post("/sources/detect-platform", json={"url": "https://x.example"}).status_code == 200
        resp = client.post("/sources/detect-platform", json={"url": "https://x.example"})
    assert resp.status_code == 429
    assert "detail" in resp.json()
    assert det.call_count == routes_sources.DETECT_LIMIT


# --- /jobs/location-override (#329) -----------------------------------------

def test_location_override_is_rate_limited_per_user(client, admin_user_id):
    from app import db
    with client.app.state.pool.connection() as conn:
        db.save_jobs(conn, [Job(key="k1", title="T", url="https://x.test/1", source_name="S")],
                     db.start_run(conn), user_id=admin_user_id)

    class _Geo:
        name = "fake"

        def geocode(self, location):
            return None  # unresolvable -> 400, but it still costs a lookup

    with patch("app.web.routes_jobs.get_geocoder", return_value=_Geo()):
        for i in range(routes_jobs.LOCATION_OVERRIDE_LIMIT):
            resp = client.post("/jobs/location-override", data={"key": "k1", "location": f"Nowhere {i}"})
            assert resp.status_code == 400
        resp = client.post("/jobs/location-override", data={"key": "k1", "location": "Nowhere again"})
    assert resp.status_code == 429
    assert "detail" in resp.json()


def test_clearing_a_location_override_is_not_rate_limited(client, admin_user_id):
    from app import db
    with client.app.state.pool.connection() as conn:
        db.save_jobs(conn, [Job(key="k1", title="T", url="https://x.test/1", source_name="S")],
                     db.start_run(conn), user_id=admin_user_id)
    for _ in range(routes_jobs.LOCATION_OVERRIDE_LIMIT + 2):
        assert client.post("/jobs/location-override", data={"key": "k1", "location": ""}).status_code == 200
