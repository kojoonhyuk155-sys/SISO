"""벡터 지도(Tmapv3) 주소, 홈 화면에 추가(PWA), /ops 예시 데이터."""
from sqlmodel import Session, select

from app.models import Ledger, Receipt, User
from tests.test_flow import client  # noqa: F401
from tests.test_ops_transit import local  # noqa: F401


def test_vector_map_first_then_v2(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TMAP_APP_KEY", "test-key-123")
    monkeypatch.delenv("TMAP_VECTOR", raising=False)
    html = client.get("/owner?store=1").text
    assert 'data-tmap3-src="https://apis.openapi.sk.com/tmap/vectorjs?version=1&amp;appKey=test-key-123"' in html
    assert 'data-tmap-src="https://apis.openapi.sk.com/tmap/jsv2?' in html  # v3 실패 시 v2
    monkeypatch.setenv("TMAP_VECTOR", "0")
    assert "data-tmap3-src" not in client.get("/owner?store=1").text
    js = client.get("/static/js/map_adapter.js").text
    assert "tmap3Engine" in js and "maxPitch: 0" in js and "setBearing(0)" in js and "realToScreen" in js


def test_pwa_manifest_icons_and_sw(client):  # noqa: F811
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    data = m.json()
    assert data["display"] == "standalone" and data["short_name"] == "SISO"
    for icon in data["icons"]:
        r = client.get(icon["src"])
        assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/static/icons/apple-touch-icon.png").status_code == 200
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"] and "caches" not in sw.text
    home = client.get("/").text
    assert 'rel="manifest"' in home and 'apple-touch-icon' in home and 'id="a2hs"' in home
    assert 'id="a2hs"' not in client.get("/owner?store=1").text  # 사장님·운영 화면에는 안내 없음


def test_sample_data_on_off(local):  # noqa: F811
    local.get("/ops")
    with Session(local.engine) as s:
        real_users = len(s.exec(select(User)).all())
    r = local.post("/ops/scenario", data={"action": "sample_on"})
    assert "예시 데이터 120명분" in r.text and "들어 있음 · 120명" in r.text
    assert "예시 이용자" not in r.text.split("<h2>계정</h2>")[1].split("앱 접속 QR")[0]  # 계정 목록에는 안 보인다
    with Session(local.engine) as s:
        samples = s.exec(select(User).where(User.token.startswith("sample-"))).all()
        assert len(samples) == 120
        rs = s.exec(select(Receipt).where(Receipt.approval_no.startswith("SAMPLE"))).all()
        assert rs and all(r.status == "approved" for r in rs)
        assert all(l.memo.startswith("예시 데이터") for l in s.exec(select(Ledger)).all() if l.user_id in {u.id for u in samples})
    admin = local.get("/ops?tab=perf").text
    assert "예시 데이터 포함" in admin
    assert "예시 데이터 포함" in local.get("/owner?store=1").text
    r = local.post("/ops/scenario", data={"action": "sample_off"})
    assert "120명분을 뺐어요" in r.text
    with Session(local.engine) as s:
        assert len(s.exec(select(User)).all()) == real_users
        assert not s.exec(select(Receipt).where(Receipt.approval_no.startswith("SAMPLE"))).all()
    assert "예시 데이터 포함" not in local.get("/ops?tab=perf").text


def test_sample_kpis_near_plan_targets():
    """예시 데이터는 기획안 8 목표 근처(전환 30%, 체류 60분, 사용률 50%, 비용 대비 이익 1.5~2배)."""
    from datetime import datetime
    from sqlmodel import SQLModel, create_engine
    from app import finance as fin, sample
    from app.seed import seed
    e = create_engine("sqlite://")
    SQLModel.metadata.create_all(e)
    with Session(e) as s:
        seed(s)
        sample.seed(s)
        k = fin.kpis(s, datetime.now())
    assert 0.27 <= k["conversion"]["value"] <= 0.33
    assert 50 <= k["dwell"]["value"] <= 70
    assert 0.42 <= k["use_rate"]["value"] <= 0.58
    assert 1.4 <= k["roi"]["value"] <= 2.3


def test_owner_settlement_not_bare_negative(client):  # noqa: F811
    html = client.get("/owner?store=1").text
    assert "이번 달 정산 예정" in html and "계산 보기" in html and ("받을 돈" in html or "낼 돈(부담)" in html)


def test_pretendard_served_locally(client):  # noqa: F811
    css = client.get("/static/style.css").text
    assert '@font-face { font-family: "Pretendard"' in css and "/static/fonts/Pretendard-Regular.subset.woff2" in css
    for name in ("Pretendard-Regular.subset.woff2", "Pretendard-Bold.subset.woff2"):
        r = client.get(f"/static/fonts/{name}")
        assert r.status_code == 200 and r.content[:4] == b"wOF2"
    assert "SIL Open Font License" in client.get("/static/fonts/Pretendard-LICENSE.txt").text
