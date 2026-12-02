"""Developer mode (SELLBIRD_DEV_MODE): the dashboard through a public tunnel.

Off by default. On, only the configured hostnames are added; the token,
the single-Origin rule and the cross-site checks all still apply.
"""

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
from sellbird import dashboard_auth as auth

TUNNEL = "demo-tunnel.ngrok-free.dev"


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(dash, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(dash, "DB_PATH", tmp_path / "data" / "sellbird.db")
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")
    yield {"token": dash.token_store.get()}
    auth.configure_dev_mode({})


def _get(token, host, origin=None, path="/api/companies"):
    headers = {"Host": host}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if origin:
        headers["Origin"] = origin
    with TestClient(dash.app, base_url="http://127.0.0.1:5555") as c:
        return c.get(path, headers=headers)


def test_off_by_default_refuses_the_tunnel(env):
    auth.configure_dev_mode({})
    assert _get(env["token"], TUNNEL).status_code == 400


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off"])
def test_falsy_values_keep_it_off(value):
    assert auth.configure_dev_mode({"SELLBIRD_DEV_MODE": value}) == ()


def test_on_accepts_ngrok_by_default(env):
    assert auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "true"}) == auth.DEFAULT_DEV_HOSTS
    r = _get(env["token"], TUNNEL, origin=f"https://{TUNNEL}")
    assert r.status_code == 200


def test_static_shell_loads_through_the_tunnel(env):
    auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "1"})
    assert _get(None, TUNNEL, path="/").status_code == 200


def test_token_still_required(env):
    auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "1"})
    assert _get(None, TUNNEL, origin=f"https://{TUNNEL}").status_code == 401
    assert _get("x" * 43, TUNNEL, origin=f"https://{TUNNEL}").status_code == 401


def test_other_origins_still_refused(env):
    auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "1"})
    for origin in ("https://evil.example", "https://other.ngrok-free.dev"):
        assert _get(env["token"], TUNNEL, origin=origin).status_code == 403


def test_explicit_hosts_replace_the_defaults(env):
    hosts = auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "on",
                                     "SELLBIRD_DEV_HOSTS": f" {TUNNEL.upper()} "})
    assert hosts == (TUNNEL,)
    assert _get(env["token"], TUNNEL).status_code == 200
    assert _get(env["token"], "other.ngrok-free.dev").status_code == 400
    assert _get(env["token"], "127.0.0.1:5555").status_code == 200  # loopback unchanged


@pytest.mark.parametrize("host", ["ngrok-free.dev", "evil.example", "demo-tunnel.ngrok-free.dev.evil.example",
                                  "xngrok-free.dev"])
def test_wildcard_needs_a_real_subdomain(env, host):
    auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "1"})
    assert not auth.is_dev_host(host)


@pytest.mark.parametrize("hosts", ["*", "*.com", "localhost", "127.0.0.1", "*.localhost",
                                   "bad host.example", "http://x.ngrok-free.dev"])
def test_unusable_patterns_raise(hosts):
    with pytest.raises(ValueError):
        auth.configure_dev_mode({"SELLBIRD_DEV_MODE": "1", "SELLBIRD_DEV_HOSTS": hosts})
    assert auth.configure_dev_mode({}) == ()
