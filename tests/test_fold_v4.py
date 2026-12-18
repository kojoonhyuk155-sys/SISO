"""12/18 v4: 고객 앱의 긴 목록은 접었다 펴기(더 보기 ↓ / 접기 ↑)."""
from pathlib import Path

from tests.test_flow import client  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def test_fold_script_loaded_and_long_lists_marked(client):  # noqa: F811
    home = client.get("/customer").text
    assert "/static/fold.js" in home
    assert 'id="sheetFold"' in home and "e.preventDefault()" in home  # 제휴점 목록: 아래쪽 접기, 끌기·누르기 겹침 막기
    assert client.get("/app/events").text.count('data-fold="4"') == 2
    assert 'data-fold="8"' in client.get("/app/spots").text
    assert 'data-fold="6"' in client.get("/wallet").text
    assert client.get("/app/me").text.count("data-fold=") >= 5


def test_fold_css_hides_rest():
    css = (ROOT / "app/static/style.css").read_text(encoding="utf-8")
    assert ".fold-hide { display: none !important; }" in css and ".fold-btn[hidden]" in css
    js = (ROOT / "app/static/fold.js").read_text(encoding="utf-8")
    assert "개 더 보기" in js and "접기" in js


def test_phone_frame_screen_is_390_wide(client):  # noqa: F811
    t = client.get("/phone?u=/customer").text
    assert ".phone iframe { width: 390px; height: 844px;" in t and "phoneFit" in t
    assert "in-phone-frame" in client.get("/customer").text  # 틀 안에서는 스크롤 막대 숨김
