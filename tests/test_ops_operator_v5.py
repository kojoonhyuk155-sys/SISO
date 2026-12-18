"""12/18 v5: 공개 서버 운영 화면은 누구나 읽기만, 발표 노트북(운영자 키)은 조작까지(앱·공유 링크와 같은 데이터)."""
import hashlib
import hmac

from fastapi.testclient import TestClient

from app.main import app
from tests.test_flow import client  # noqa: F401

SECRET = "test-seoul-key-123456"


def _key(secret=SECRET):
    return hmac.new(secret.encode(), b"siso-ops-v1", hashlib.sha256).hexdigest()[:24]


def _pub(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    monkeypatch.setenv("SISO_NO_WARMER", "1")
    monkeypatch.setenv("SEOUL_API_KEY", SECRET)
    return TestClient(app, base_url="https://siso-demo.onrender.com")  # with 없이: 시작 시 시드·깨우기 안 돌림


def test_public_ops_read_only_without_key(client, monkeypatch):  # noqa: F811
    c = _pub(monkeypatch)
    t = c.get("/ops").text
    assert "보기 전용" in t and "시나리오 버튼" not in t
    assert c.post("/ops/scenario", data={"action": "end_event"}, follow_redirects=False).status_code == 403
    assert c.get("/ops/key?k=wrong").status_code == 403
    assert c.get("/ops/key/check?k=wrong").json() == {"ok": False}


def test_operator_key_unlocks_public_ops(client, monkeypatch):  # noqa: F811
    c = _pub(monkeypatch)
    assert c.get(f"/ops/key/check?k={_key()}").json() == {"ok": True}
    r = c.get(f"/ops/key?k={_key()}", follow_redirects=False)
    assert r.status_code == 303 and "siso_ops" in r.headers.get("set-cookie", "")
    t = c.get("/ops").text
    assert "공개 서버 · 운영자" in t and "시나리오 버튼" in t and "https://siso-demo.onrender.com/customer" in t
    assert "https://siso-demo.onrender.com/install" in t
    r = c.post("/ops/scenario", data={"action": "congestion", "level": "붐빔"}, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    assert "/ops/key/out" in t
    c.get("/ops/key/out")
    assert c.post("/ops/scenario", data={"action": "end_event"}, follow_redirects=False).status_code == 403


def test_operator_key_from_other_secret_and_explicit(client, monkeypatch):  # noqa: F811
    c = _pub(monkeypatch)
    monkeypatch.setenv("TMAP_APP_KEY", "another-secret-9999")
    assert c.get(f"/ops/key/check?k={_key('another-secret-9999')}").json()["ok"]
    monkeypatch.setenv("OPS_KEY", "my-explicit-ops-key")
    assert c.get("/ops/key/check?k=my-explicit-ops-key").json()["ok"]
    monkeypatch.delenv("SEOUL_API_KEY")
    monkeypatch.delenv("TMAP_APP_KEY")
    monkeypatch.delenv("OPS_KEY")
    assert not c.get(f"/ops/key/check?k={_key()}").json()["ok"]  # 비밀 값이 없으면 어떤 키도 안 받음
