"""앱 버전 안내·화면 버전·정적 파일 캐시 버전."""
import json
import re

import pytest

from app import install as inst
from app import version as appver
from tests.test_pamphlet_qr import client  # noqa: F401

OLD_UA = "Mozilla/5.0 (Linux; Android 14) Chrome/130 Mobile Safari/537.36 SISOApp/1.0 (customer)"
NEW_UA = "Mozilla/5.0 (Linux; Android 14) Chrome/130 Mobile Safari/537.36 SISOApp/1.0.2 (customer)"
COUNTER_OLD = "Mozilla/5.0 (Linux; Android 14) Chrome/130 Safari/537.36 SISOApp/1.0 (counter)"


@pytest.fixture
def apks(tmp_path, monkeypatch):
    for k in ("customer", "owner", "counter"):
        (tmp_path / f"{k}.apk").write_bytes(b"PK")
    (tmp_path / "versions.json").write_text(json.dumps({k: {"version": "1.0.2"} for k in ("customer", "owner", "counter")}),
                                            encoding="utf-8")
    monkeypatch.setattr(inst, "APK_DIR", tmp_path)


def test_ua_parse():
    assert appver.app_in(OLD_UA) == ("1.0", "customer")
    assert appver.app_in(NEW_UA) == ("1.0.2", "customer")
    assert appver.app_in("Mozilla/5.0 Chrome") is None
    assert appver._tuple("1.0.10") > appver._tuple("1.0.2") > appver._tuple("1.0.1") > appver._tuple("1.0")


def test_screen_version_format():
    assert re.fullmatch(r"\d{4}(-[0-9a-f]{4,12})?", appver.SCREEN)
    assert appver.STATIC_V and " " not in appver.STATIC_V


def test_update_band_only_for_old_app(client, apks):  # noqa: F811
    old = client.get("/customer", headers={"user-agent": OLD_UA}).text
    assert "새 앱 1.0.2이 있어요" in old and '/install" target="_blank"' in old
    assert "새 앱" not in client.get("/customer", headers={"user-agent": NEW_UA}).text
    assert "새 앱" not in client.get("/customer").text  # 앱 밖 브라우저
    assert "새 앱 1.0.2이 있어요" in client.get("/counter", headers={"user-agent": COUNTER_OLD}).text


def test_no_band_without_apks(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inst, "APK_DIR", tmp_path)  # 공개 서버처럼 APK가 없으면 띠를 보이지 않는다
    assert "새 앱" not in client.get("/customer", headers={"user-agent": OLD_UA}).text


def test_install_shows_latest_and_mine(client, apks):  # noqa: F811
    page = client.get("/install", headers={"user-agent": OLD_UA}).text
    assert "최신 버전 1.0.2" in page and "이 기기는 1.0이에요" in page
    assert "이 기기는 최신 버전이에요" in client.get("/install", headers={"user-agent": NEW_UA}).text


@pytest.mark.parametrize("mode", ["local", "public"])
def test_screen_version_and_static_query(client, monkeypatch, mode):  # noqa: F811
    if mode == "public":
        monkeypatch.setenv("PUBLIC_DEMO", "1")
    else:
        monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    for u in ("/app/me", "/counter", "/owner", "/ops?tab=perf"):
        page = client.get(u).text
        assert f"화면 버전 {appver.SCREEN}" in page, u
        assert f"style.css?v={appver.STATIC_V}" in page
        assert not re.search(r"/static/[^\"']+\.(css|js)\?v=\d+\"", page)


def test_camdiag_records_and_counter_controls(client):  # noqa: F811
    from app import main
    main.CAM_DIAG.clear()
    ua = "Mozilla/5.0 (Linux; Android 13; SM-X200 Build/TP1A; wv) AppleWebKit/537.36 Chrome/130 Safari/537.36 SISOApp/1.0 (counter)"
    r = client.post("/counter/api/camdiag", headers={"user-agent": ua},
                    json={"cams": ["camera2 0, facing back", "camera2 1, facing front"], "chosen": "camera2 0, facing back",
                          "settings": {"w": 640, "h": 480}, "vw": 0, "vh": 0, "black": True})
    assert r.json()["ok"]
    rows = client.get("/ops/camdiag").json()
    assert rows[0]["webview"] and rows[0]["app"] == "1.0 counter" and rows[0]["black"] and len(rows[0]["cams"]) == 2
    assert "SM-X200" in rows[0]["android"]
    assert client.post("/counter/api/camdiag", content=b"[1,2]", headers={"content-type": "application/json"}).json()["ok"] is False


def test_install_links_use_http_pair(client, apks, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    from fastapi.testclient import TestClient
    from app.main import app as _app
    with TestClient(_app, base_url="https://172.30.1.22:8443", client=("172.30.1.50", 50000)) as tab:
        r = tab.get("/install", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "http://172.30.1.22:8000/install"
        page = tab.get("/counter", headers={"user-agent": COUNTER_OLD}).text
        assert 'href="http://172.30.1.22:8000/install"' in page
    with TestClient(_app, base_url="http://172.30.1.22:8000", client=("172.30.1.50", 50000)) as tab:
        page = tab.get("/install").text
        assert 'href="http://172.30.1.22:8000/install/customer.apk"' in page and "siso-customer://setup?server=172.30.1.22:8443" in page


def test_install_public_keeps_relative(client, apks, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    from fastapi.testclient import TestClient
    from app.main import app as _app
    with TestClient(_app, base_url="https://siso-demo.onrender.com") as c:
        r = c.get("/install", follow_redirects=False)
        assert r.status_code == 200 and 'href="/install/customer.apk"' in r.text


def test_band_versions_and_close(client, monkeypatch):  # noqa: F811
    """1.0.3 앱이면 띠 없음, 더 낮으면 띠(닫기 버튼 포함), UA 없으면 띠 없음. 앱 요청은 /ops/appseen 에 남는다."""
    from app import install as inst
    apps = [dict(key="customer", name="SISO", desc="", ready=True, size_mb=2, version="1.0.3")]
    monkeypatch.setattr(inst, "apps", lambda: [dict(a) for a in apps])
    same = client.get("/customer", headers={"user-agent": "Mozilla/5.0 wv SISOApp/1.0.3 (customer)"})
    assert 'id="appUpd"' not in same.text and same.headers["cache-control"] == "no-cache"
    old = client.get("/customer", headers={"user-agent": "Mozilla/5.0 wv SISOApp/1.0.2 (customer)"}).text
    assert 'id="appUpd"' in old and 'data-v="1.0.3"' in old and "app-upd-x" in old and "이 앱 1.0.2" in old
    assert 'id="appUpd"' not in client.get("/customer", headers={"user-agent": "Mozilla/5.0"}).text
    seen = client.get("/ops/appseen").json()
    assert seen["latest"]["customer"] == "1.0.3" and seen["seen"][0]["app"] == "1.0.2 customer"
