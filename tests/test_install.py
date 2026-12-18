"""안드로이드 앱 설치 페이지(/install)와 APK 내려받기."""
import json

import pytest
from fastapi.testclient import TestClient

from app import install as inst
from app.main import app
from tests.test_flow import client  # noqa: F401

ANDROID = "Mozilla/5.0 (Linux; Android 16; SM-S908N) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1"


@pytest.fixture
def apks(tmp_path, monkeypatch):
    monkeypatch.setattr(inst, "APK_DIR", tmp_path)
    for role in ("customer", "owner"):
        (tmp_path / f"{role}.apk").write_bytes(b"PK\x03\x04" + role.encode() * 100)
    (tmp_path / "versions.json").write_text(json.dumps({"customer": {"version": "1.0.1"}, "owner": {"version": "1.0.1"}}))
    (tmp_path.parent / "secret.apk").write_bytes(b"nope")
    return tmp_path


def test_install_page_android(client, apks):  # noqa: F811
    r = client.get("/install", headers={"user-agent": ANDROID})
    assert r.status_code == 200
    t = r.text
    assert "SISO 사장님" in t and "SISO 카운터" in t and "대부분은 이것만 설치하면 돼요" in t
    assert '/install/customer.apk" download' in t and '/install/owner.apk" download' in t
    assert 'href="http://' in t  # 노트북 서버는 인증서 경고 없는 http 짝 주소로 받는다
    assert "아직 준비 안 됨" in t  # 카운터 APK는 없다
    assert "siso-customer://setup?server=" in t and "세부정보 → 그래도 설치" in t
    assert 'href="/customer"' in t  # 앱 없이 웹으로 열기(작게)
    assert "모의" not in t and "실제 돈이 나가지 않아요" not in t


def test_install_page_iphone_shows_web(client, apks):  # noqa: F811
    t = client.get("/install", headers={"user-agent": IPHONE}).text
    assert "앱 없이 웹으로 열기" in t and "/install/customer.apk" not in t


def test_install_page_deep_link_follows_request_host(client, apks):  # noqa: F811
    t = client.get("http://localhost:8002/install", headers={"user-agent": ANDROID}).text
    assert "siso-customer://setup?server=localhost:8444" in t
    t = client.get("http://10.0.0.5:8000/install", headers={"user-agent": ANDROID}).text
    assert "siso-owner://setup?server=10.0.0.5:8443" in t


def test_port_pair_from_env(client, apks, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SISO_HTTP_PORT", "8003")
    monkeypatch.setenv("SISO_HTTPS_PORT", "8445")
    t = client.get("http://localhost:8003/install", headers={"user-agent": ANDROID}).text
    assert "siso-customer://setup?server=localhost:8445" in t
    assert inst.http_port(8445, "https") == 8003


def test_apk_download_headers(client, apks):  # noqa: F811
    r = client.get("/install/customer.apk")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'filename="SISO-customer-1.0.1.apk"' in r.headers["content-disposition"]
    assert r.content.startswith(b"PK")


@pytest.mark.parametrize("path", ["/install/counter.apk", "/install/admin.apk", "/install/customer",
                                  "/install/..%2Fsecret.apk", "/install/%2E%2E%2Fsecret.apk",
                                  "/install/..%5Csecret.apk", "/install/customer.apk%00.apk"])
def test_apk_unknown_or_traversal_404(client, apks, path):  # noqa: F811
    r = client.get(path)
    assert r.status_code == 404 and b"nope" not in r.content


def test_valid_server():
    assert inst.valid_server("10.237.59.21:8443") == "10.237.59.21:8443"
    assert inst.valid_server("LOCALHOST:8444") == "localhost:8444"
    for bad in ("evil.com:8443", "10.0.0.1", "10.0.0.1:abc", "10.0.0.1:0", "300.1.1.1:80", "a:b:c", "10.0.0.1:8443/x"):
        assert inst.valid_server(bad) is None


def test_ops_shows_install_qr(client, apks):  # noqa: F811
    with TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost:8000") as local:
        t = local.get("/ops").text
        assert "앱 설치 QR" in t and ":8000/install</code>" in t and "SISO 카운터" in t
        p = local.get("/ops/print").text
        assert "SISO 앱 설치하기" in p and ":8000/install" in p
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://localhost:8444") as local:
        assert ":8002/install</code>" in local.get("/ops").text  # https 8444로 연 운영 화면 → 짝인 http 8002
