from __future__ import annotations

from datetime import datetime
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
    opt_review: bool = False
    monthly_bonus_cap: int = 300_000  # 점포 월 가산 상한(시소), 가안
    promo_bp: int = 0  # 점포가 한산 시간대에 직접 거는 가산(점포 부담), 최대 1.5%p
    promo_from: int = 17  # 직접 가산 시작 시(포함)
    promo_to: int = 19  # 직접 가산 끝 시(제외)


class Checkin(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    event_id: int
    qr_code: str
    lat: float
    lng: float
    demo_location: bool = False
    at: NaiveDatetime = Field(default_factory=datetime.now)


class Receipt(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    store_id: int = Field(index=True)
    amount: int
    approval_no: str = Field(index=True)
    paid_at: NaiveDatetime
    photo_path: Optional[str] = None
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
