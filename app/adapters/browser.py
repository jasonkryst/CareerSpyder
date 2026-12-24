import os

from playwright.sync_api import sync_playwright

from app.security.egress_proxy import EgressProxy
from app.security.ssrf_guard import assert_safe_url, cap_html, install_ssrf_guard

# The only variables the browser process inherits (#330). Playwright would
# otherwise hand Chromium the app's whole environment -- SECRET_KEY,
# SMTP_PASSWORD, DATABASE_URL, GITHUB_TOKEN... -- while it renders pages any
# member can choose, with the sandbox usually off. An allowlist (not a
# blocklist) so a secret added later can't leak by default. The Windows names
# only matter for local development.
_BROWSER_ENV_ALLOWLIST = frozenset({
    "PATH", "HOME", "USER", "LANG", "LANGUAGE", "TZ", "TMPDIR",
    "PLAYWRIGHT_BROWSERS_PATH", "DISPLAY", "FONTCONFIG_PATH", "FONTCONFIG_FILE",
    "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "COMSPEC", "PATHEXT",
})


def browser_env() -> dict[str, str]:
    """The scrubbed environment for a Chromium launch (#330)."""
    return {
        name: value for name, value in os.environ.items()
        if name.upper() in _BROWSER_ENV_ALLOWLIST or name.upper().startswith("LC_")
    }


def chromium_launch_kwargs(proxy_url: str | None = None) -> dict:
    """Keyword arguments for every ``chromium.launch()``.

    ``env`` is always the scrubbed environment (#330). ``proxy_url`` is the
    running ``EgressProxy`` the browser must send all traffic through (#327);
    ``<-loopback>`` removes Chromium's built-in loopback bypass so even
    127.0.0.1 goes via the proxy, which refuses it. Playwright launches
    Chromium with its sandbox off by default; opt in with
    ``CHROMIUM_SANDBOX=1`` where the container runtime supports it (audit
    finding M8). See SECURITY.md for details."""
    kwargs: dict = {"env": browser_env()}
    if proxy_url is not None:
        kwargs["proxy"] = {"server": proxy_url, "bypass": "<-loopback>"}
    if os.environ.get("CHROMIUM_SANDBOX", "").lower() in ("1", "true"):
        kwargs["chromium_sandbox"] = True
    return kwargs


def render_html(url: str) -> str:
    assert_safe_url(url)
    with EgressProxy() as proxy, sync_playwright() as p:
        browser = p.chromium.launch(**chromium_launch_kwargs(proxy_url=proxy.url))
        try:
            # Some sites block on the literal "HeadlessChrome" UA token (e.g. OSF
            # HealthCare's Jibe-hosted career site returns a bare 403 for it), so
            # spoof a normal Chrome UA rather than let Playwright's default through.
            probe = browser.new_page()
            user_agent = probe.evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
            probe.close()

            page = browser.new_page(user_agent=user_agent, service_workers="block")
            install_ssrf_guard(page)
            page.goto(url, wait_until="networkidle", timeout=30000)
            return cap_html(page.content())
        finally:
            browser.close()
