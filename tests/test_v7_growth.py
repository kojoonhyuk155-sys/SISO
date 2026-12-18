"""12/18 v7: 사장님 요금제(근거)·시소 핫딜·홈 배너(서울시 협찬·광고)·지도 탭(지역별 페이백)."""
from datetime import datetime

from sqlmodel import Session, select

from app import growth as gr
from app.models import HotdealVoucher, Ledger, StepLog, Store, User
from tests.test_flow import client  # noqa: F401
from tests.test_ops_transit import local  # noqa: F401


def _me(c):
    with Session(c.engine) as s:
        return s.exec(select(User).where(User.token == c.cookies.get("siso_uid"))).one()


def _give(c, n):
    with Session(c.engine) as s:
        u = s.exec(select(User).where(User.token == c.cookies.get("siso_uid"))).one()
        u.balance = n
        s.add(u)
        s.commit()


def test_map_tab_and_regions(client):  # noqa: F811
    t = client.get("/app/map").text
    assert 'href="/app/map" class="on"' in t and 'id="rsheet"' in t and 'id="regStrip"' in t
    for alley in ("을지로4가", "광장시장", "신당", "창신"):
        assert f'data-reg="{alley}"' in t
    assert "지역별 페이백" in t and "SisoMap.create('payMap'" in t
    # 지역 순서: 평균 페이백률 높은 순
    rows = [dict(alley=a, rate_bp=b, best_bp=b, lat=0, lng=0, category="주점", id=i)
            for i, (a, b) in enumerate([("가", 300), ("가", 500), ("나", 350), ("다", 200)])]
    regs = gr.regions(rows)
    assert [r["name"] for r in regs] == ["가", "나", "다"] and regs[0]["avg_bp"] == 400 and regs[0]["max_bp"] == 500
    assert 'data-reg="신당"' in client.get("/app/map?region=신당").text


def test_home_banners_rotate_seoul_and_ads(client):  # noqa: F811
    t = client.get("/customer").text
    assert 'id="bannerTrack"' in t and 'class="banner-dots"' in t and "오늘의 행사" in t
    assert "서울시 협찬" in t and "광고" in t and "/go/banner/" in t
    assert "setInterval(() => { if (Date.now() - hold > 7000" in t  # 자동으로 넘어감
    with Session(client.engine) as s:
        live = gr.banners(s, datetime(2026, 12, 25, 20))
    kinds = [b["kind"] for b in live]
    assert "seoul" in kinds and "store" in kinds and "deal" in kinds
    assert any(b["key"] == "sl-xmas" and not b.get("soon") for b in live)  # 12.24~27 한강 크리스마스마켓
    r = client.get("/go/banner/sl-light", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app/promo/sl-light"
    assert "끝나고 들르기 좋은 제휴점" in client.get("/app/promo/sl-light").text
    with Session(client.engine) as s:
        assert s.exec(select(StepLog).where(StepLog.step == "ad_click")).first().detail == "sl-light"


def test_hotdeal_buy_use_and_siso_revenue(local):  # noqa: F811
    client = local
    client.get("/")
    t = client.get("/app/hotdeal").text
    assert "모은 시소로 오늘만 핫딜" in t and "hd-01" in t and "주류" in t
    r = client.post("/app/hotdeal/hd-01/buy", follow_redirects=False)
    assert "err=" in r.headers["location"]  # 시소 모자람
    _give(client, 5000)
    r = client.post("/app/hotdeal/hd-01/buy", follow_redirects=False)
    assert r.headers["location"].startswith("/wallet/hotdeal/")
    assert _me(client).balance == 5000 - 2540  # 12/18 v9: 정가 4,000원 → 최대 36.7% 할인 → 2,540시소
    v = client.get(r.headers["location"]).text
    assert "아메리카노 1잔" in v and "직원 확인" in v
    again = client.post("/app/hotdeal/hd-01/buy", follow_redirects=False)
    assert "err=" in again.headers["location"]  # 1인 하루 1장
    assert "핫딜 쿠폰" in client.get("/wallet").text
    with Session(client.engine) as s:
        hv = s.exec(select(HotdealVoucher)).one()
        assert s.exec(select(Ledger).where(Ledger.kind == "hotdeal")).one().amount == -2540
        code, store_id = hv.code, hv.store_id
    # 사장님 화면에서 번호로 사용 처리
    o = client.get(f"/owner?store={store_id}").text
    assert "시소 핫딜" in o and "사용 처리" in o
    client.post("/owner/hotdeal/use", data={"store_id": store_id, "code": code})
    with Session(client.engine) as s:
        assert s.exec(select(HotdealVoucher)).one().status == "used"
    # 운영: 핫딜 시소가 SISO 수익
    p = client.get("/ops?tab=perf").text
    assert "SISO 수익" in p and "시소 핫딜 판매 (1장)" in p and "2,540원" in p


def test_owner_plans_with_basis(client):  # noqa: F811
    t = client.get("/owner/plans?store=1").text
    for part in ("왜 시소인가요", "토스플레이스", "네이버페이 커넥트", "베이직", "스탠다드", "프로", "9,900", "이 값의 근거",
                 "외식업체 경영실태조사", "3만 원 결제 1건"):
        assert part in t, part
    client.post("/owner/plan/1", data={"plan": "standard"})
    with Session(client.engine) as s:
        assert s.get(Store, 1).plan == "standard"
    assert "스탠다드" in client.get("/owner?store=1").text
    assert gr.MONTHLY_PROFIT // 10_000 == 185 and 13_000 <= gr.TICKET <= 13_300
    assert abs(sum(m["share"] for m in gr.MARKET) - 1) < 1e-9
