def test_csp_allows_carto_tile_images(client):
    resp = client.get("/")
    assert "https://*.basemaps.cartocdn.com" in resp.headers["Content-Security-Policy"]


def test_html_response_carries_baseline_security_headers(client):
    resp = client.get("/")

    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "same-origin"
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]


def test_static_asset_response_carries_baseline_security_headers(client):
    resp = client.get("/static/style.css")

    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_json_response_carries_baseline_security_headers(client):
    resp = client.post("/sources/test-preview", data={"type": "greenhouse", "name": "Acme", "board_token": ""})

    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_error_response_carries_baseline_security_headers(client):
    resp = client.get("/sources/does-not-exist/edit")

    assert resp.status_code == 404
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_csp_excludes_google_domains_when_ga_unset(client):
    resp = client.get("/")

    csp = resp.headers["Content-Security-Policy"]
    assert "googletagmanager.com" not in csp
    assert "google-analytics.com" not in csp


def test_csp_allows_google_analytics_domains_when_ga_set(client, monkeypatch):
    monkeypatch.setenv("GA_MEASUREMENT_ID", "G-TEST12345")

    resp = client.get("/")

    csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com" in csp
    assert "connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com" in csp


# --- #332: HSTS, no-store, CSP backstops, Permissions-Policy, COOP ----------

import pytest as _pytest  # noqa: E402


@_pytest.fixture(autouse=True)
def _accept_the_test_client_host(monkeypatch):
    # Some tests below change PUBLIC_BASE_URL; keep TestClient's "testserver"
    # Host accepted so they exercise headers, not the Host allowlist.
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver,localhost")

def test_hsts_is_sent_when_the_public_url_is_https(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.com")
    resp = client.get("/")
    assert resp.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"


def test_hsts_is_not_sent_for_a_plain_http_install(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://192.168.1.10:32600")
    assert "Strict-Transport-Security" not in client.get("/").headers


def test_hsts_is_not_sent_without_a_public_url(client, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert "Strict-Transport-Security" not in client.get("/").headers


def test_hsts_never_preloads(client, monkeypatch):
    # preload is a one-way commitment for the whole registrable domain.
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobs.example.com")
    assert "preload" not in client.get("/").headers["Strict-Transport-Security"]


def test_authenticated_html_is_not_cacheable(client):
    assert client.get("/").headers["Cache-Control"] == "no-store"


def test_authenticated_json_is_not_cacheable(client):
    assert client.get("/run-status").headers["Cache-Control"] == "no-store"


def test_settings_export_is_not_cacheable(client):
    assert client.get("/settings/data/export").headers["Cache-Control"] == "no-store"


def test_users_page_with_invite_tokens_is_not_cacheable(client):
    assert client.get("/users").headers["Cache-Control"] == "no-store"


def test_login_page_is_not_cacheable(unauthed_client):
    assert unauthed_client.get("/login").headers["Cache-Control"] == "no-store"


def test_redirects_and_errors_are_not_cacheable(client, unauthed_client):
    assert unauthed_client.get("/jobs", follow_redirects=False).headers["Cache-Control"] == "no-store"
    assert client.get("/sources/does-not-exist/edit").headers["Cache-Control"] == "no-store"


def test_static_assets_keep_their_own_long_cache(client):
    cc = client.get("/static/style.css").headers["Cache-Control"]
    assert "max-age=604800" in cc
    assert "no-store" not in cc


def test_service_worker_keeps_no_cache(client):
    assert client.get("/sw.js").headers["Cache-Control"] == "no-cache"


def test_csp_forbids_base_tag_hijacking_and_foreign_form_targets(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "base-uri 'none'" in csp
    assert "form-action 'self'" in csp


def test_csp_keeps_its_existing_directives(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    for directive in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'",
                      "script-src 'self' 'unsafe-inline'"):
        assert directive in csp


def test_permissions_policy_disables_unused_powerful_features(client):
    pp = client.get("/").headers["Permissions-Policy"]
    for feature in ("camera=()", "microphone=()", "geolocation=()", "payment=()"):
        assert feature in pp


def test_cross_origin_opener_policy_is_same_origin(client):
    assert client.get("/").headers["Cross-Origin-Opener-Policy"] == "same-origin"


def test_new_headers_are_on_static_responses_too(client):
    resp = client.get("/static/style.css")
    assert "Permissions-Policy" in resp.headers
    assert "base-uri 'none'" in resp.headers["Content-Security-Policy"]
