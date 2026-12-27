import os
from unittest.mock import AsyncMock

os.environ.setdefault("SMARTPOST_WEB_PIN", "246810")
os.environ.setdefault("SMARTPOST_WEB_SESSION_SECRET", "x" * 64)

from fastapi.testclient import TestClient
from app.core.config import resolve_path
from app.descarga import credentials
from app.web import server
from app.web.epresis_settings import WebCredentials

URL = "/api/settings/epresis"


def test_epresis_web(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SMARTPOST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(credentials.ENV_USER, "prueba")
    monkeypatch.setenv(credentials.ENV_PASSWORD, "clave-anterior")
    login = AsyncMock()
    monkeypatch.setattr(server, "check_login", login)
    app = server.create_app()
    cfg = {"paths": {"epresis_profile": "runtime/epresis"}}
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get(URL).status_code == client.post(URL, json={}).status_code == 401
        assert client.post("/api/auth/login", json={"pin":app.state.security.pin}).is_success
        status = client.get(URL)
        assert status.json() == {"user":"prueba", "configured":True}
        assert status.headers["cache-control"] == "no-store"
        default = resolve_path(cfg, "epresis_profile")
        assert client.post(URL,json={"user":"otra","password":""}).status_code == 400
        assert client.post(URL,json={"user":"prueba","password":""}).is_success
        login.assert_not_awaited()
        updated = {"user":"prueba","password":"clave-nueva-$-ñ"}
        assert client.post(URL, json=updated, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
        with app.state.manager.operation_lock:
            assert client.post(URL,json=updated).status_code == 409
        login.side_effect = RuntimeError(updated["password"])
        bad = client.post(URL,json=updated)
        assert bad.status_code == 422 and updated["password"] not in bad.text
        assert credentials.get_credentials() == ("prueba","clave-anterior")
        login.side_effect = None
        saved = client.post(URL,json=updated)
        assert saved.is_success and updated["password"] not in saved.text
        assert resolve_path(cfg,"epresis_profile") != default
        assert credentials.get_credentials() == ("prueba",updated["password"])
        assert "clave-nueva" not in (tmp_path/"web-epresis.enc").read_text()
        assert WebCredentials(app.state.security.session_secret).current()[:2] == credentials.get_credentials()
    assert credentials.get_credentials() == ("prueba","clave-anterior")
