from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    token: str = Field(index=True, unique=True)  # 기기 쿠키 값
    balance: int = 0
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class Event(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    venue: str
    lat: float
    lng: float
    qr_code: str
    end_at: NaiveDatetime
    radius_m: int = 1000
    demo: bool = False  # 시연용 가상 행사(팜플렛 QR): 관람 인증 때 위치·시간 검사를 하지 않는다


class Store(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    alley: str  # 골목(권역) 이름
    category: str  # 음식점·주점·카페
    lat: float
    lng: float
    seats: int
    is_franchise: bool = False
    quarterly_night_sales: int  # 점포당 분기 야간 매출(원)
    sales_area: Optional[str] = None  # 매출 값을 가져온 상권(상권분석서비스 상권명)
    sales_source: str = "기획안 3-1 그래프 값 기반 예시"
    reservations: Optional[int] = None  # 오늘 예약 건수, 자료 없으면 None
    vacancy: str = "보통"  # 점주 입력 빈자리: 많음·보통·없음
    opt_reservation: bool = False
    opt_crew: bool = False
    opt_review: bool = False  # v2부터 가산 없음(가게 선택 가산으로 대체)
    monthly_bonus_cap: int = 300_000  # 점포 월 가산 상한(시소), 가안
    promo_bp: int = 0  # 점포가 한산 시간대에 직접 거는 가산(점포 부담), 최대 1.5%p
    promo_from: int = 17  # 직접 가산 시작 시(포함)
    promo_to: int = 19  # 직접 가산 끝 시(제외)
    plan: str = "basic"  # SISO 요금제(12/18 v7): basic·standard·pro (app/growth.py PLANS)


class Checkin(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    event_id: int
    qr_code: str
    lat: float
    lng: float
    demo_location: bool = False
    at: NaiveDatetime = Field(default_factory=datetime.now)
    reward: int = 0  # 이 인증으로 준 관람 적립(시소). 이용자당 첫 관람 인증 1회만 > 0


class Receipt(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    store_id: int = Field(index=True)
    amount: int
    approval_no: str = Field(index=True)
    paid_at: NaiveDatetime
    photo_path: Optional[str] = None
    review_photo: Optional[str] = None  # 12/19: 리뷰 화면을 카메라로 찍어 올린 사진
    status: str = "pending"  # pending·approved·rejected·refunded
    used_reservation: bool = False
    crew_size: int = 1
    wrote_review: bool = False
    after_applied: bool = False
    checkin_id: Optional[int] = None
    breakdown_json: str = "{}"
    scores_json: str = "{}"
    rate_bp: int = 0
    siso: int = 0
    bonus_siso: int = 0
    multi_bonus: int = 0
    public_siso: Optional[int] = 0  # 적립 중 공공 지원분(1인 월 2.5만 원 한도 계산용)
    base_only_reason: Optional[str] = None
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    decided_at: Optional[NaiveDatetime] = None


class Ledger(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    kind: str  # earn·bonus·use·clawback
    amount: int  # 적립·보너스는 +, 사용·회수는 −
    memo: str
    receipt_id: Optional[int] = None
    store_id: Optional[int] = None
    at: NaiveDatetime = Field(default_factory=datetime.now)


class StepLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    step: str  # checkin·map_view·store_view·receipt_submit·earn·use
    detail: Optional[str] = None
    at: NaiveDatetime = Field(default_factory=datetime.now)


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str


class Reservation(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    store_id: int = Field(index=True)
    party_size: int = 2
    visit_at: NaiveDatetime
    status: str = "booked"  # booked·visited·cancelled
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class Review(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    store_id: int = Field(index=True)
    rating: int = 5
    text: str = ""
    rewarded: bool = False  # SISO 리뷰 가산을 받은(받을) 리뷰인지: 화면에 '대가 표시'
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class SpotVisit(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    spot_id: int
    spot_name: str
    lat: float
    lng: float
    demo_location: bool = False
    siso: int = 0
    at: NaiveDatetime = Field(default_factory=datetime.now)


class CongestionLog(SQLModel, table=True):
    """혼잡도 값이 바뀐 시각 기록(사장님 화면 페이백률 변화 그래프용)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    level: str
    source: str
    at: NaiveDatetime = Field(default_factory=datetime.now)

class TransitCard(SQLModel, table=True):
    """교통카드 등록(모의): 카드 번호 전체는 받지 않고 별칭과 끝 4자리만 둔다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    card_type: str = "티머니"  # 티머니·캐시비·후불 교통카드
    nickname: str
    last4: str
    auto_pay: bool = True  # 교통 결제 시 시소 먼저 차감(가안)
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class OpsLog(SQLModel, table=True):
    """시연 운영 보조(/ops) 실행 기록."""
    id: Optional[int] = Field(default=None, primary_key=True)
    action: str
    detail: str = ""
    ledger_id: Optional[int] = None  # 운영 조정이면 되돌리기용
    undone: bool = False
    at: NaiveDatetime = Field(default_factory=datetime.now)

# ── 시소 페이 · 가게 쿠폰 · 카운터 (모두 시연용 모의 결제: 실제 돈·카드사·PG 연동 없음) ──────────
class PayCard(SQLModel, table=True):
    """시소 페이 결제 카드(모의). 카드사·별칭·끝 4자리만 둔다. 전체 번호·유효기간·CVC·비밀번호는 받지도 두지도 않는다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    company: str
    nickname: str = ""
    last4: str
    is_default: bool = False
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class Coupon(SQLModel, table=True):
    """가게 크레딧 쿠폰. 만들 때는 잔액에서 '예약'만 하고, 가게가 코드를 승인할 때 시소가 빠진다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    store_id: int = Field(index=True)
    amount: int
    status: str = "active"  # active·used·cancelled
    payment_id: Optional[int] = None
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    used_at: Optional[NaiveDatetime] = None


class PayCode(SQLModel, table=True):
    """일회용 결제 코드(12자리 숫자, 3분). kind: pay(시소 페이)·coupon(쿠폰)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    kind: str
    user_id: int = Field(index=True)
    coupon_id: Optional[int] = None
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    expires_at: NaiveDatetime
    used_at: Optional[NaiveDatetime] = None
    payment_id: Optional[int] = None


class CounterOrder(SQLModel, table=True):
    """카운터 주문(테이블 단위). 직접 입력 금액 결제도 주문 하나로 다룬다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    store_id: int = Field(index=True)
    table_no: str
    items_json: str = "[]"
    total: int = 0
    paid: int = 0
    status: str = "cooking"  # cooking·served·paid·cancelled
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class Payment(SQLModel, table=True):
    """카운터 결제 한 건(분할 결제면 여러 건). method: siso_pay·coupon·card·cash. 모두 모의."""
    id: Optional[int] = Field(default=None, primary_key=True)
    store_id: int = Field(index=True)
    order_id: Optional[int] = Field(default=None, index=True)
    order_allocations: str = "[]"
    method: str
    amount: int  # 이 결제로 낸 금액(시소 + 카드·현금)
    siso: int = 0  # 시소로 낸 부분
    card: int = 0  # 카드(모의)로 낸 부분
    card_label: str = ""
    user_id: Optional[int] = None
    coupon_id: Optional[int] = None
    receipt_id: Optional[int] = None  # 카드 부분 페이백(자동 영수증)
    status: str = "paid"  # paid·cancelled
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    cancelled_at: Optional[NaiveDatetime] = None


class Waiting(SQLModel, table=True):
    """웨이팅. 별명과 인원만 받는다(전화번호 없음)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    store_id: int = Field(index=True)
    number: int
    nickname: str
    party_size: int = 2
    status: str = "waiting"  # waiting·called·seated·cancelled
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    called_at: Optional[NaiveDatetime] = None


class TaxiRide(SQLModel, table=True):
    """SISO 제휴 택시 호출(모의): 실제 호출·배차·결제 없음. 사업구역·출발/도착 서울 여부로 시소 사용 가능을 정한다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    status: str = "assigned"  # assigned · arriving · onboard · arrived · paid · cancelled
    region: str = "서울"  # 택시 사업구역: 서울 · 경기
    company: str = ""
    plate: str = ""  # 뒷자리 가림
    driver: str = ""
    eta_min: int = 5
    o_name: str = ""
    o_lat: float = 0.0
    o_lng: float = 0.0
    d_name: str = ""
    d_lat: float = 0.0
    d_lng: float = 0.0
    o_in: bool = True
    d_in: bool = True
    siso_ok: bool = True
    reason: str = ""
    road_m: int = 0
    minutes: int = 0
    fare: int = 0
    siso_used: int = 0
    card_used: int = 0
    card_label: str = ""
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    paid_at: Optional[NaiveDatetime] = None


class BikeRide(SQLModel, table=True):
    """따릉이 타기: 이용권 → 대여 → 주행(빨리 가기) → 반납 → 정산·결제. 실제 대여·잠금 해제·결제 없음."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    status: str = "riding"  # riding · returned · paid · cancelled
    pass_key: str = "1h"
    pass_name: str = ""
    base_fee: int = 0
    allowed_min: int = 60
    bike_no: str = ""
    start_name: str = ""
    start_lat: float = 0.0
    start_lng: float = 0.0
    end_name: str = ""
    end_lat: float = 0.0
    end_lng: float = 0.0
    ride_min: int = 0  # 주행 시간(분, 빨리 가기로 늘어남)
    over_fee: int = 0
    total: int = 0
    siso_used: int = 0
    card_used: int = 0
    card_label: str = ""
    started_at: NaiveDatetime = Field(default_factory=datetime.now)
    returned_at: Optional[NaiveDatetime] = None
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    paid_at: Optional[NaiveDatetime] = None


class HotdealVoucher(SQLModel, table=True):
    """시소 핫딜(12/18 v7): 마일리지(시소)로 산 가게 음료·안주·사이드 교환권. 낸 시소는 SISO 수익(가게 보전 없음)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    deal_key: str = Field(index=True)
    store_id: int = Field(index=True)
    title: str
    siso: int  # 낸 시소
    list_price: int = 0  # 가게 메뉴 가격(원)
    code: str = Field(index=True)  # 6자리 교환 번호
    status: str = "active"  # active·used·expired
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    expires_at: NaiveDatetime = Field(default_factory=datetime.now)
    used_at: Optional[NaiveDatetime] = None


class MallOrder(SQLModel, table=True):
    """시소몰 특가(12/18 v8): 입점한 온라인 쇼핑몰 특가 상품을 시소로 산 주문. SISO는 판매가의 입점 수수료를 받는다."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    item_key: str = Field(index=True)
    title: str
    seller: str = ""
    price: int = 0  # 특가(원) = 낸 시소
    list_price: int = 0  # 정가(원)
    fee: int = 0  # SISO 입점 수수료(원)
    status: str = "ordered"  # ordered(주문 완료·배송 준비)
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
    siso: int = 0  # 12/18 v9: 낸 시소(가격의 30%까지)
    card: int = 0  # 나머지 카드(모의) 금액
    card_label: str = ""


class StayBooking(SQLModel, table=True):
    """시소로 숙박 예약(12/18 v9): 행사·골목에서 늦게까지 머문 뒤 근처에 묵기. 시소는 30%까지, 나머지는 카드(모의)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    stay_key: str = Field(index=True)
    name: str
    room: str = ""
    check_in: date
    nights: int = 1
    guests: int = 2
    total: int = 0  # 숙박 요금(원)
    siso: int = 0
    card: int = 0
    card_label: str = ""
    fee: int = 0  # SISO 예약 수수료(원, 가정)
    code: str = ""  # 예약 번호
    status: str = "booked"  # booked | cancelled
    created_at: NaiveDatetime = Field(default_factory=datetime.now)
