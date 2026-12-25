from unittest.mock import MagicMock

import pytest

from app.adapters import browser
from app.adapters.browser import chromium_launch_kwargs

_SECRETS = {
    "SECRET_KEY": "s3cret-key",
    "SMTP_PASSWORD": "smtp-pass",
    "DATABASE_URL": "postgresql://u:dbpass@postgres/db",
    "GITHUB_TOKEN": "ghp_token",
    "ADMIN_PASSWORD": "admin-pass",
    "ADMIN_PASSWORD_HASH": "$2b$12$hash",
    "CARTO_API_KEY": "carto-key",
    "POSTGRES_PASSWORD": "pg-pass",
}


@pytest.mark.parametrize(
    "value,sandbox",
    [("1", True), ("true", True), ("True", True), ("0", False), ("", False)],
)
def test_chromium_sandbox_is_opt_in(monkeypatch, value, sandbox):
    monkeypatch.setenv("CHROMIUM_SANDBOX", value)
    kwargs = chromium_launch_kwargs()
    assert kwargs.get("chromium_sandbox", False) is sandbox
    assert ("chromium_sandbox" in kwargs) is sandbox


def test_chromium_sandbox_defaults_to_off_when_unset(monkeypatch):
    monkeypatch.delenv("CHROMIUM_SANDBOX", raising=False)
    assert "chromium_sandbox" not in chromium_launch_kwargs()


# --- #330: the browser process never sees the app's secrets ----------------

def test_launch_env_contains_none_of_the_app_secrets(monkeypatch):
    for name, value in _SECRETS.items():
        monkeypatch.setenv(name, value)
    env = chromium_launch_kwargs()["env"]
    for name, value in _SECRETS.items():
        assert name not in env
        assert value not in env.values()


def test_launch_env_drops_unknown_variables_by_default(monkeypatch):
    monkeypatch.setenv("SOME_FUTURE_API_KEY", "leak-me")
    assert "SOME_FUTURE_API_KEY" not in chromium_launch_kwargs()["env"]


def test_launch_env_keeps_what_chromium_needs(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HOME", "/app")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/app/pw-browsers")
    monkeypatch.setenv("TZ", "America/Chicago")
    env = chromium_launch_kwargs()["env"]
    assert env["PATH"] == "/usr/bin"
    assert env["HOME"] == "/app"
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == "/app/pw-browsers"
    assert env["TZ"] == "America/Chicago"


def test_launch_env_values_are_all_strings(monkeypatch):
    env = chromium_launch_kwargs()["env"]
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())


def test_render_html_launches_with_the_scrubbed_env(monkeypatch):
    from unittest.mock import MagicMock

    from app.adapters import browser
    monkeypatch.setenv("SECRET_KEY", "s3cret-key")
    p = MagicMock()
    page = p.chromium.launch.return_value.new_page.return_value
    page.evaluate.return_value = "UA"
    page.content.return_value = "<html></html>"
    cm = MagicMock()
    cm.__enter__.return_value = p
    monkeypatch.setattr(browser, "sync_playwright", lambda: cm)
    monkeypatch.setattr(browser, "assert_safe_url", lambda url: None)
    browser.render_html("https://example.test/")
    env = p.chromium.launch.call_args.kwargs["env"]
    assert "SECRET_KEY" not in env


def test_infor_launches_through_the_shared_launch_kwargs():
    import inspect

    from app.adapters import infor
    # Infor has its own launch site; it must use the same scrubbed kwargs.
    assert "chromium_launch_kwargs(" in inspect.getsource(infor.default_page_iterator)


# --- #327: every Chromium launch goes through the pinned egress proxy --------

def test_launch_kwargs_route_everything_through_the_proxy():
    kwargs = browser.chromium_launch_kwargs(proxy_url="http://127.0.0.1:5555")
    # "<-loopback>" removes Chromium's implicit loopback bypass, so even
    # http://127.0.0.1/ reaches the proxy (and is refused there).
    assert kwargs["proxy"] == {"server": "http://127.0.0.1:5555", "bypass": "<-loopback>"}


def test_render_html_launches_behind_a_running_egress_proxy(monkeypatch):
    seen = {}
    p = MagicMock()

    def launch(**kwargs):
        seen.update(kwargs)
        # The proxy must be listening while the browser runs.
        port = int(kwargs["proxy"]["server"].rsplit(":", 1)[1])
        import socket
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return p.browser

    p.chromium.launch.side_effect = launch
    p.browser.new_page.return_value.evaluate.return_value = "Mozilla HeadlessChrome"
    p.browser.new_page.return_value.content.return_value = "<html></html>"
    cm = MagicMock()
    cm.__enter__.return_value = p
    monkeypatch.setattr(browser, "sync_playwright", lambda: cm)
    monkeypatch.setattr(browser, "assert_safe_url", lambda url: None)
    browser.render_html("https://example.test/")
    assert seen["proxy"]["server"].startswith("http://127.0.0.1:")


def test_infor_launches_behind_the_egress_proxy():
    import inspect

    from app.adapters import infor
    src = inspect.getsource(infor.default_page_iterator)
    assert "EgressProxy()" in src
    assert "chromium_launch_kwargs(proxy_url=" in src
