import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def publisher(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "deploy/cloudflare_publish.py"
    spec = importlib.util.spec_from_file_location("cloudflare_publish", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    token = tmp_path / "management-token"
    token.write_text("fake-management-secret")
    token.chmod(0o600)
    monkeypatch.setattr(module, "TOKEN", token)
    monkeypatch.setattr(module, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(module, "CONNECTOR_TOKEN", tmp_path / "connector-token")
    return module


def setup_api(module, monkeypatch, *, records=None, healthy=True):
    calls = []

    def api(method, path, token, payload=None):
        calls.append((method, path, payload))
        if path.startswith("/zones?"):
            return [{"id": "zone", "account": {"id": "account"}}]
        if "/dns_records?" in path:
            return records or []
        if path.endswith("/token"):
            return "fake-connector-secret"
        if method == "GET" and "/cfd_tunnel?" in path:
            return []
        if method == "POST" and path.endswith("/cfd_tunnel"):
            return {"id": "tunnel"}
        if method == "PUT" and path.endswith("/configurations"):
            return {}
        if method == "GET" and path.endswith("/cfd_tunnel/tunnel"):
            return {"status": "healthy" if healthy else "down"}
        if method == "POST" and path.endswith("/dns_records"):
            return {"id": "record"}
        raise AssertionError((method, path))

    monkeypatch.setattr(module, "api", api)
    return calls


def test_prepare_does_not_touch_dns_or_print_secrets(publisher, monkeypatch, capsys):
    calls = setup_api(publisher, monkeypatch)
    monkeypatch.setattr("sys.argv", ["publish", "prepare"])
    publisher.main()
    assert publisher.CONNECTOR_TOKEN.read_text() == "fake-connector-secret"
    assert publisher.CONNECTOR_TOKEN.stat().st_mode & 0o777 == 0o600
    assert not any(method != "GET" and "/dns_records" in path for method, path, _ in calls)
    assert "secret" not in capsys.readouterr().out


def test_existing_unrelated_dns_is_never_overwritten(publisher, monkeypatch):
    calls = setup_api(publisher, monkeypatch, records=[{"type": "A", "content": "192.0.2.10"}])
    monkeypatch.setattr("sys.argv", ["publish", "prepare"])
    with pytest.raises(RuntimeError, match="overwrite"):
        publisher.main()
    assert all(method == "GET" for method, _, _ in calls)


def test_dns_is_not_published_until_tunnel_is_healthy(publisher, monkeypatch):
    publisher.STATE.write_text(
        json.dumps(
            {"hostname": publisher.HOST, "account_id": "account", "zone_id": "zone", "tunnel_id": "tunnel"}
        )
    )
    calls = setup_api(publisher, monkeypatch, healthy=False)
    monkeypatch.setattr("sys.argv", ["publish", "publish"])
    with pytest.raises(RuntimeError, match="not healthy"):
        publisher.main()
    assert all(method == "GET" for method, _, _ in calls)


def test_publish_creates_only_the_requested_proxied_hostname(publisher, monkeypatch):
    publisher.STATE.write_text(
        json.dumps(
            {"hostname": publisher.HOST, "account_id": "account", "zone_id": "zone", "tunnel_id": "tunnel"}
        )
    )
    calls = setup_api(publisher, monkeypatch)
    monkeypatch.setattr("sys.argv", ["publish", "publish"])
    publisher.main()
    writes = [(path, payload) for method, path, payload in calls if method != "GET"]
    assert len(writes) == 1
    assert writes[0][0] == "/zones/zone/dns_records"
    assert writes[0][1]["name"] == "www.utosoftware.com"
    assert writes[0][1]["proxied"] is True
