"""공개 시연 다듬기: 영수증 '사장님 화면에서 승인해 보기', 예시 데이터 자동, 왜 SISO인가·비교, PC 왼쪽 패널,
OCR 안내, 공개용 가게 이름, 계산식 접기, 운영 제목. 노트북 시연(PUBLIC_DEMO 없음)은 그대로인지도 본다."""
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import public, sample
from app.models import Receipt, Store, User
from app.seed import PUBLIC_NAMES, STORES, seed
from tests.test_pamphlet_qr import client  # noqa: F401


@pytest.fixture
def pub(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "1")


def _receipt(client):  # noqa: F811
    client.get("/customer")
    r = client.post("/receipt/submit", data={"store_id": "9", "amount": "40000", "approval_no": "99990001",
                                              "paid_at": "2026-12-18T20:00", "crew_size": "1"}, follow_redirects=False)
    return r.headers["location"]


def test_why_numbers_match_plan():
    w = public.why_numbers()
    assert w == dict(n=23, total_eok=3063, top3=60.4, bottom12=6.3)


def test_receipt_pending_owner_button_only_public(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    url = _receipt(client)
    assert "사장님 화면에서 승인해 보기" not in client.get(url).text
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    page = client.get(url).text
    assert "사장님 화면에서 승인해 보기" not in page  # 공개 주소도 휴대폰 앱 화면 그대로(승인은 시작 화면 '사장님으로 들어가기')
    assert "/api/receipt/" in page  # 승인되면 저절로 바뀌는 폴링


def test_receipt_photo_notice(client, pub):  # noqa: F811
    page = client.get("/receipt").text
    assert "미리 채워 둬요" not in page and "예시" not in page  # 공개 주소도 앱 화면 그대로


def test_receipt_confirm_checks_off_by_default(client, pub):  # noqa: F811
    client.get("/customer")
    page = client.post("/receipt/ocr", data={"store_id": "9"}).text
    assert 'name="pay_method"' in page and "상품권으로 낸 금액은" in page
    assert 'id="r3" >' in page or 'id="r3">' in page


def test_why_siso_on_guide_ops_and_pc_panel(client, pub):  # noqa: F811
    for url in ("/guide", "/ops?tab=perf"):
        page = client.get(url).text
        assert "왜 SISO인가" in page and "3,063억" in page and "60.4%" in page and "6.3%" in page
        assert "보완" in page and "OA-15572" in page
    pc = client.get("/phone?u=/customer").text
    assert "왜 SISO인가" not in pc and "← 처음으로" in pc and "샘플 인증부터" not in pc  # 왼쪽 패널은 처음으로 버튼만
    assert "(보기 전용)" in client.get("/ops").text.split("</title>")[0]


def test_local_mode_unchanged(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    assert "왜 SISO인가" not in client.get("/phone?u=/customer").text
    assert "(노트북 전용)" in client.get("/ops").text.split("</title>")[0]
    with Session(client.engine) as s:
        assert s.exec(select(Store).where(Store.name == "시장국수 4")).one()


def test_store_formula_folded(client, pub):  # noqa: F811
    page = client.get("/store/9").text
    assert "왜 이 페이백률인가요?" not in page and "S = 0.5A" not in page  # 점포 상세에서는 뺐다(수정 목록 2)


def _fresh_engine():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(e)
    return e


def test_public_names_and_sample_seed(pub):
    e = _fresh_engine()
    with Session(e) as s:
        seed(s)
        names = [x.name for x in s.exec(select(Store)).all()]
        assert names == [PUBLIC_NAMES[row[0]] for row in STORES]
        assert not any(n[-1].isdigit() for n in names) and len(set(names)) == len(names)
        n = public.seed_sample(s)
        assert n > 0 and sample.count(s) == n
        assert s.exec(select(Receipt)).first() is not None
        assert public.seed_sample(s) == 0  # 두 번 넣지 않는다
        assert s.exec(select(User).where(User.token.startswith("sample-"))).first()


@pytest.mark.parametrize("mode", ["local", "public"])
def test_no_siyeon_word_on_screens(client, monkeypatch, mode):  # noqa: F811
    if mode == "public":
        monkeypatch.setenv("PUBLIC_DEMO", "1")
    else:
        monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    client.get("/customer")
    for code in ("EVENT_01", "EVENT_02", "EVENT_03"):
        client.post("/api/checkin", json={"qr": code})
    urls = ["/", "/phone", "/customer", "/owner", "/owner?store=9", "/counter", "/counter?store=1", "/ops", "/ops?tab=perf",
            "/ops?tab=rules", "/ops?tab=stores", "/ops/print", "/install", "/verify", "/wallet", "/pay", "/receipt",
            "/store/9", "/app/events", "/app/me", "/map"]
    for u in urls:
        r = client.get(u)
        body = r.text.split("<script")[0] + "".join(x.split("</script>", 1)[-1] for x in r.text.split("<script")[1:])
        # PC 휴대폰 틀 옆 '시연 보조 버튼' 상자는 사용자 요청으로 '시연'을 밝혀 쓴다(앱 화면 밖)
        visible = __import__("re").sub(r"<!--.*?-->|\{#.*?#\}|<div class=\"bridge\".*?</div>",
                                       "", body, flags=__import__("re").S)
        assert "시연" not in visible, (mode, u)


def test_old_db_words_fixed():
    from app.db import _fix_old_words
    from app.models import Ledger
    e = _fresh_engine()
    with Session(e) as s:
        s.add(Ledger(user_id=1, kind="adjust", amount=1, memo="운영 조정(시연) · x"))
        s.commit()
    _fix_old_words(e)
    with Session(e) as s:
        assert s.exec(select(Ledger)).one().memo == "운영 조정 · x"


@pytest.mark.parametrize("mode", ["local", "public"])
def test_no_immersion_breaking_words(client, monkeypatch, mode):  # noqa: F811
    """흐름 화면에는 모의·가안·가상·예시·체험판·MVP 표시를 두지 않는다(운영·사장님의 '예시 데이터' 표시와 공개 체험 안내 한 줄은 예외)."""
    import re as _re
    if mode == "public":
        monkeypatch.setenv("PUBLIC_DEMO", "1")
    else:
        monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    client.get("/customer")
    client.post("/api/checkin", json={"qr": "EVENT_01"})
    url = client.post("/taxi/call", data=dict(origin="event", dest="place:2", region="서울"), follow_redirects=False).headers["location"]
    pages = ["/customer", "/app/events", "/app/me", "/wallet", "/pay", "/pay/show", "/receipt", "/verify", "/store/9", "/spots",
             "/taxi", url, "/bike", "/counter", "/counter?store=1&tab=pay", "/owner", "/ops?tab=perf", "/ops?tab=rules", "/install", "/phone"]
    for u in pages:
        body = client.get(u).text
        body = _re.sub(r"(?s)<script.*?</script>|<!--.*?-->", "", body)
        body = body.replace("예시 데이터", "")  # 운영·사장님 화면의 예시 데이터 표시는 남긴다
        for w in ("모의", "가안", "가상", "예시", "체험판", "MVP", "실제 돈이", "실제 택시", "데모"):
            i = body.find(w)
            assert i < 0, (mode, u, w, body[max(0, i - 60):i + 40])


def test_edit_list_1217(client):  # noqa: F811
    """수정 목록: 점포 상세는 페이백률·예약·리뷰만, 예약·리뷰 혜택은 정보 버튼 안, 계산 내역은 금액·전체 페이백률·시소만 펼쳐 두고
    나머지는 '자세히 보기', 회색 설명은 hints.js(ⓘ)로, 앱 안에서는 홈 화면 추가 안내를 띄우지 않음, 화면에 '가안' 0건."""
    from datetime import datetime as _dt, timedelta as _td
    client.get("/customer")
    client.post("/api/checkin", json={"qr": "EVENT_01"})
    page = client.get("/store/9").text
    assert "페이백률 분해" not in page and "왜 이 페이백률인가요" not in page
    assert "조건 충족 시 페이백률" in page and 'id="reserve"' in page and 'id="reviews"' in page
    assert 'aria-controls="resvInfo"' in page and 'id="resvInfo" hidden' in page and "인 이상 크루" in page
    assert '<span class="tag">예약 가산' not in page and '<span class="tag">리뷰 가산' not in page
    assert 'id="reviewInfo" hidden' in page and "/static/hints.js" in page
    paid = (_dt.now() - _td(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/receipt/submit", data=dict(store_id="9", amount="40000", paid_at=paid, approval_no="X-1217"),
                    follow_redirects=False)
    res = client.get(r.headers["location"]).text
    head, more = res.split('<details class="calc-more">', 1)
    calc = head.split("<h2>계산 내역</h2>", 1)[1]
    assert "결제 금액" in calc and "전체 페이백률" in calc and "받을 시소" in calc and "저수요" not in calc
    assert "자세히 보기" in more and "한산 가산" in more and "관람 후 가산" in more and "가게 선택 가산" in more
    for u in ("/customer", "/store/9", "/wallet", "/owner?store=9", "/counter?store=9", "/ops", "/"):
        assert "가안" not in client.get(u).text, u
    assert "SISOApp" in client.get("/customer").text  # 앱 안에서는 홈 화면 추가 안내를 건너뜀


def test_first_guide_per_visitor_and_reopen(client):  # noqa: F811
    """사용법 안내: 이 기기·이 계정에서 처음이면 뜨고(키에 계정 번호), '사용법'·'사용법 다시 보기'(?guide=1)로 다시 연다."""
    home = client.get("/customer").text
    assert 'id="firstGuide" hidden data-user="' in home and "'siso_guide_' + g.dataset.user" in home
    assert 'href="/customer?guide=1" id="fgOpen"' in home and "guide=1" in home
    assert 'href="/customer?guide=1">사용법 다시 보기' in client.get("/app/me").text
    assert "fg-open')) box.hidden = false" in home  # 홈 화면 추가 안내가 사용법 위에 겹치지 않게


def test_onboarding_cards_match_rates(client):  # noqa: F811
    """첫 방문 소개 4장: 마일리지 소개, 기존 고정 적립과의 차이(상황별 페이백률, 실제 규칙 값), 시소 쓰는 곳, 4단계 사용법."""
    from app import payback as pb
    home = client.get("/customer").text
    for s in ("가게 결제 마일리지", "정해진 페이백 비율만큼", "시소처럼", ">시간</text>", ">참여</text>", ">수요</text>", ">페이백</text>", "ob-plank", "이름이 SISO인 이유", "Seoul In, Seoul Out", "서울 골목 가게 결제로 받고",
              "제휴 가게 결제", "시소 페이 바코드로 바로 결제", "SISO 제휴 택시", "야경명소 방문", "교통 지원", "온라인 입점 상품", "가게 메뉴 할인 프로모션", "숙박 예약", "4단계면",
              "건너뛰기", 'id="obTrack"', "1 / 4", "4 / 4"):
        assert s in home, s
    g = lambda bp: "%g" % (bp / 100)
    ex = pb.EXAMPLE_AMOUNT * pb.BASE_BP['indie'] // 10000
    assert ex == 1_600  # 재계산 v2: 4만 원 × 기본 4%
    for s in (f"{g(pb.BASE_BP['indie'])}%", f"{ex:,}시소", f"최대 +{g(pb.LOW_DEMAND_MAX_BP)}%p", f"관람 후 +{g(pb.AFTER_BP)}%p",
              f"행사 연계 +{g(pb.AFTER_LINKED_BP)}%p", f"4인 크루 +{g(pb.ACTION_BP)}%p", f"0~{g(pb.PROMO_MAX_BP)}%p",
              f"{g(pb.CAP_LINKED_BP)}%"):
        assert s in home, s
    for old in ("예약·크루·리뷰", "8.5%", "6.18%"):
        assert old not in home, old
    for bad in ("가안", "모의", "체험판", "시연"):
        assert bad not in home.split('id="firstGuide"')[1].split("</script>")[0], bad

def test_public_phone_frame_mobile_hint(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, public
    monkeypatch.setattr(public, "on", lambda: True)
    monkeypatch.setitem(main.templates.env.globals, "public_demo", lambda: True)
    h = TestClient(main.app).get("/phone?u=/customer").text
    assert "휴대폰으로 열면" in h and "실제 앱처럼 체험할 수 있어요" in h
    assert 'class="mob-qr"' in h and "<svg" in h and 'href="/install"' in h
    monkeypatch.setattr(public, "on", lambda: False)
    monkeypatch.setitem(main.templates.env.globals, "public_demo", lambda: False)
    assert 'class="mob-qr"' not in TestClient(main.app).get("/phone?u=/customer").text
