"""Fail-closed deployment defaults in the shipped compose files (#334)."""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILES = ["docker-compose.yml", "docker-compose.prod.yml"]


def _compose(name):
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_postgres_password_is_required_not_defaulted(name):
    services = _compose(name)["services"]
    pg = services["postgres"]["environment"]["POSTGRES_PASSWORD"]
    dsn = services["careerspyder"]["environment"]["DATABASE_URL"]
    for value in (pg, dsn):
        assert "${POSTGRES_PASSWORD:?" in value, value
        assert ":-" not in value.split("POSTGRES_PASSWORD", 1)[1].split("}", 1)[0]


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_app_port_binds_loopback_by_default(name):
    ports = _compose(name)["services"]["careerspyder"]["ports"]
    assert ports == ["${BIND_ADDRESS:-127.0.0.1}:32600:8080"]


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_app_container_is_hardened(name):
    app = _compose(name)["services"]["careerspyder"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app["cap_drop"] == ["ALL"]
    # Exactly what docker-entrypoint.sh needs: chown /app/config, then setpriv.
    assert set(app["cap_add"]) == {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID"}
    assert app["mem_limit"]
    assert app["pids_limit"] > 0


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_postgres_is_not_published_to_the_host(name):
    assert "ports" not in _compose(name)["services"]["postgres"]


def test_ci_smoke_test_provides_a_postgres_password():
    workflow = (ROOT / ".github/workflows/docker.yml").read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD=" in workflow


def test_env_example_documents_the_new_settings():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "BIND_ADDRESS" in text
    assert "POSTGRES_PASSWORD=" in text


def test_entrypoint_still_drops_root_before_starting_the_server():
    script = (ROOT / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert script.count("setpriv --reuid=1000 --regid=1000") == 2
