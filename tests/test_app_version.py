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
    assert "새 앱 1.0.2이 있어요" in old and 'href="/install"' in old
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
