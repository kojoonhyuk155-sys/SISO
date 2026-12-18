"""吏???대뙌?? ?ㅺ? ?놁쑝硫?Leaflet留? ?ㅺ? ?덉쑝硫?TMAP ?ㅽ겕由쏀듃 二쇱냼媛 ?섏씠吏???ㅼ뼱媛꾨떎."""
import pytest

from tests.test_flow import client  # noqa: F401  (?쎌뒪泥??ъ궗??

MAP_PAGES = ["/app/map", "/app/spots", "/store/1", "/owner?store=1"]


@pytest.mark.parametrize("path", MAP_PAGES)
def test_map_pages_use_adapter_without_tmap(client, monkeypatch, path):  # noqa: F811
    monkeypatch.delenv("TMAP_APP_KEY", raising=False)
    client.get("/")
    html = client.get(path).text
    assert "/static/js/map_adapter.js" in html and "leaflet.js" in html
    assert "apis.openapi.sk.com/tmap" not in html and "data-tmap-src" not in html
    assert "openstreetmap.org/{z}" not in html  # 湲곕낯 OSM ??????CARTO(?대뙌????


@pytest.mark.parametrize("path", MAP_PAGES)
def test_map_pages_include_tmap_when_key(client, monkeypatch, path):  # noqa: F811
    monkeypatch.setenv("TMAP_APP_KEY", "test-key-123")
    client.get("/")
    html = client.get(path).text
    assert 'data-tmap-src="https://apis.openapi.sk.com/tmap/jsv2?version=1&amp;appKey=test-key-123"' in html
    assert "leaflet.js" in html  # ?ㅽ뙣쨌吏???????泥?吏??

def test_non_map_page_has_no_tmap(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TMAP_APP_KEY", "test-key-123")
    assert "data-tmap-src" not in client.get("/wallet").text


def test_adapter_has_fallback_and_https_mode(client):  # noqa: F811
    js = client.get("/static/js/map_adapter.js").text
    assert "httpsMode: true" in js and "TIMEOUT_MS" in js and "leafletEngine" in js and "smap-soft" in js


def test_home_is_the_map(client):  # noqa: F811
    r = client.get("/map", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/app/map"  # 12/18 v7: 아래 탭 '지도'

    html = client.get("/").text
    assert 'id="homeMap"' not in html and "주변 페이백 지도" not in html  # 12/18 v8: 홈 수요 지도 뺌, 지도 탭으로
    assert 'href="/app/map"' in html and "/verify" in html  # 아래 탭 '지도'(지역별 페이백)
    assert 'id="payMap"' in client.get("/app/map").text


def test_owner_demand_map(client):  # noqa: F811
    html = client.get("/owner?store=1").text
    assert "우리 동네 수요" in html and "m.glow(" in html and "keepLoading" in html and 'id="ownMap"' in html
    assert "/owner/layers/live.json" in html and "miniMap" not in html
    js = client.get("/static/js/map_adapter.js").text
    assert "glowLayer" in js and "smap-loading" in js and "minZoom" in js
