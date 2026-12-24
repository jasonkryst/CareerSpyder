import asyncio
from unittest.mock import patch

from app.models import Job


def test_preview_returns_jobs_from_adapter(client):
    fake_jobs = [Job(key="k1", title="Backend Engineer", url="https://x.test/1", source_name="Acme")]

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": lambda source: fake_jobs}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })

    assert resp.status_code == 200
    body = resp.json()
    assert body["jobs"] == [{"title": "Backend Engineer", "url": "https://x.test/1"}]


def test_preview_returns_error_on_adapter_failure(client):
    def failing_adapter(source):
        raise RuntimeError("boom")

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": failing_adapter}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })

    assert resp.status_code == 200
    assert resp.json()["error"]  # generic user-facing message, not raw exception text


def test_preview_returns_error_on_invalid_form(client):
    resp = client.post("/sources/test-preview", data={"type": "greenhouse", "name": "Acme"})
    assert resp.status_code == 200
    assert "error" in resp.json()


def test_preview_neutralizes_a_javascript_url(client):
    """The results table (#37) renders job.url as a clickable <a href> in
    the browser, so a scraped url with an unsafe scheme must be neutralized
    server-side before it reaches the client — same treatment as /jobs."""
    fake_jobs = [Job(key="k1", title="Backend Engineer", url="javascript:alert(1)", source_name="Acme")]

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": lambda source: fake_jobs}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })

    assert resp.status_code == 200
    assert resp.json()["jobs"] == [{"title": "Backend Engineer", "url": "#"}]


def test_preview_semaphore_limits_concurrent_playwright_launches():
    from app.web.routes_sources import _preview_semaphore

    assert isinstance(_preview_semaphore, asyncio.Semaphore)
    assert _preview_semaphore._value <= 3


def test_preview_reports_blocked_urls_without_internal_details(client):
    from app.security.ssrf_guard import UnsafeUrlError

    def blocked(source):
        raise UnsafeUrlError("URL resolves to a disallowed address: 10.0.0.5")

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": blocked}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })
    error = resp.json()["error"]
    assert "10.0.0.5" not in error
    assert "private or internal" in error


def test_preview_reports_an_oversized_page_clearly(client):
    from app.security.ssrf_guard import ResponseTooLargeError

    def too_big(source):
        raise ResponseTooLargeError("Response body exceeded 10485760 bytes")

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": too_big}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })
    assert resp.status_code == 200
    assert "too large" in resp.json()["error"]


def test_preview_reports_a_too_slow_page_clearly(client):
    from app.security.ssrf_guard import ResponseDeadlineError

    def too_slow(source):
        raise ResponseDeadlineError("Request did not finish within 60s")

    with patch("app.web.routes_sources.ADAPTERS", {"greenhouse": too_slow}):
        resp = client.post("/sources/test-preview", data={
            "type": "greenhouse", "name": "Acme", "board_token": "acme",
            "include_keywords": "", "exclude_keywords": "",
        })
    assert "took too long" in resp.json()["error"]
