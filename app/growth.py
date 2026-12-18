"""SISO 수익·입점(12/18 v7): 사장님 요금제와 근거, 시소 핫딜, 홈 배너(서울시 협찬·가게 광고), 지역별 페이백.

숫자 근거는 MARKET·PLAN_BASIS 에 출처와 함께 적었다. 서울시 홍보비·광고 단가는 '가정' 값이다.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from sqlmodel import Session, select

from app import pay as sp
from app import services as sv
from app.models import HotdealVoucher, Ledger, MallOrder, StepLog, Store, User

# ── 1·2. 시장 조사 ────────────────────────────────────────────
# 가맹점 수는 시점이 서로 달라(2025 상반기·2026) 대략의 비중으로만 본다.
CARD_MERCHANTS = 3_194_000  # 신용카드 가맹점 전체(금융위원회, 2025 상반기 우대수수료 선정 결과)
MARKET = [
    dict(name="토스플레이스(토스 프론트)", stores=500_000, at="2026.9", src="토스피드 '2분에 1대씩 늘어나는 단말기'",
         note="포스 월 이용료 0원·약정 없음. 홍대 상권 가게 3곳 중 1곳"),
    dict(name="네이버페이 커넥트", stores=83_713, at="2026.6 말 실제 설치", src="MTN 2026.10.12",
         note="발표는 10만 곳, 실제 결제 발생 설치 기준 8.4만 곳"),
    dict(name="그 밖의 VAN·카드 단말기", stores=CARD_MERCHANTS - 500_000 - 83_713, at="2025 상반기 기준 나머지",
         note="기존 밴 대리점 단말기·포스"),
]
for _m in MARKET:
    _m["share"] = _m["stores"] / CARD_MERCHANTS

RESTAURANT = dict(  # 2025 외식업체 경영실태조사(농림축산식품부·한국농촌경제연구원, 2026.3 발표, 2024년 실적)
    sales=255_260_000, op_margin=0.087, visitors_per_day=53, food_cost=0.407, kiosk=0.13, delivery_app=0.30,
    src="농림축산식품부 「2025 외식업체 경영실태조사」",
)
MONTHLY_PROFIT = round(RESTAURANT["sales"] * RESTAURANT["op_margin"] / 12)  # 약 185만 원
TICKET = round(RESTAURANT["sales"] / (RESTAURANT["visitors_per_day"] * 365))  # 객단가 약 1.3만 원
CONTRIB = round(TICKET * 0.4)  # 손님 1명 공헌이익(변동비 60%, payback.VARIABLE_COST_RATE)

# 사장님이 이미 쓰는 서비스의 비용(3만 원 결제 1건 기준 비교용)
FEES = [
    dict(name="배달앱 중개수수료(상위 35%)", bp=780, src="배달플랫폼-입점업체 상생협의체 상생안(7.8%·6.8%·2%)"),
    dict(name="배달앱 중개수수료(중간 구간)", bp=680, src="같은 상생안"),
    dict(name="네이버 주문관리 수수료(영세)", bp=200, src="네이버파이낸셜(연매출 3억 이하 2.0%)"),
    dict(name="SISO 성과 수수료(베이직)", bp=150, src="SISO 요금제, SISO 경유 결제에만", siso=True),
    dict(name="SISO 성과 수수료(스탠다드·프로)", bp=100, src="SISO 요금제", siso=True),
    dict(name="카드 우대수수료(영세, 신용)", bp=40, src="금융위원회 2025 우대수수료율(연매출 3억 이하 0.40%)"),
]

APPEALS = [
    ("손님을 데려와요", "토스·네이버 단말기는 결제·리뷰 도구예요. 시소는 행사 관람객을 끝난 뒤 2시간 동안 근처 한산한 골목 가게로 보내요."),
    ("단말기를 바꾸지 않아요", "지금 쓰는 토스·네이버·밴 단말기 그대로 두고, 영수증 인증과 카운터(아무 태블릿·휴대폰)만 더해요."),
    ("한산할 때만 더 줘요", "붐빌 땐 페이백이 낮고 빈자리가 많을 때만 올라가요. 저수요 가산은 공공·행사 재원이 내요(가게 부담 상한 5%)."),
    ("쓴 만큼만 내요", "베이직은 등록비·월 이용료 0원, SISO로 온 결제에만 1.5%. 배달앱 중개수수료(2~7.8%)보다 낮아요."),
    ("리뷰 이벤트를 대신해요", "'리뷰 쓰면 음료' 대신 대가 표시된 SISO 리뷰 가산. 리뷰 대가 주류 제공(과태료 최대 2,000만 원) 걱정이 없어요."),
    ("핫딜로 첫 방문", "음료·사이드 하나를 시소 핫딜로 걸면, 원가 부담은 작고 새 손님은 가게를 알게 돼요."),
]

PLANS = {
    "basic": dict(name="베이직", join=0, monthly=0, fee_bp=150, deals=1, banner_days=0,
                  for_="연매출 3억 이하 영세 가게(전체 카드가맹점의 약 72%)",
                  perks=["지도·점포 상세 노출", "영수증 인증·카운터", "핫딜 1개", "첫 4주 수수료 면제"]),
    "standard": dict(name="스탠다드", join=30_000, monthly=9_900, fee_bp=100, deals=3, banner_days=0,
                     for_="손님을 더 모으고 싶은 일반 가게",
                     perks=["베이직 전부", "수수료 1.0%", "핫딜 3개", "지도 '추천' 표시", "우리 동네 수요 리포트"]),
    "pro": dict(name="프로(홍보형)", join=50_000, monthly=29_000, fee_bp=100, deals=99, banner_days=7,
                for_="프랜차이즈·연매출 5억 초과·행사장 바로 앞 가게",
                perks=["스탠다드 전부", "핫딜 무제한", "홈 배너 광고 월 7일", "행사 주최 측 공동 프로모션"]),
}
PLAN_BASIS = {
    "basic": [
        "토스 포스는 월 이용료 0원·약정 없음 → 시소도 시작 비용 0원이어야 비교에서 지지 않아요.",
        "카드 우대수수료 영세 구간(연매출 3억 이하) 230.4만 곳 = 신용카드 가맹점 319.4만 곳의 약 72%.",
        "수수료 1.5%는 SISO로 온 결제에만. 네이버 주문관리 영세 2.0%보다 낮게.",
    ],
    "standard": [
        f"월 9,900원 = 외식업 평균 월 영업이익 약 {MONTHLY_PROFIT // 10_000}만 원(연매출 2억 5,526만 × 영업이익률 8.7% ÷ 12)의 0.5%.",
        f"객단가 약 {TICKET:,}원(연매출 ÷ 하루 53명 × 365일), 손님 1명 공헌이익 약 {CONTRIB:,}원 → 새 손님 2명이면 월 이용료를 넘어요.",
        "등록비 30,000원 = 현장 키트 실비(계산대·테이블 QR 스탠드 2개, 포스터, 메뉴 사진 등록). 영세 가게는 면제.",
    ],
    "pro": [
        "월 29,000원 = 배달앱 상위 구간(7.8%)으로 3만 원 주문 약 12건에 내는 중개수수료(건당 2,340원).",
        "홈 배너 광고 단건가 하루 5,000원 × 7일 = 35,000원 상당을 포함.",
        "등록비 50,000원 = 스탠다드 키트 + 배너 문구·사진 제작.",
    ],
}
SMALL_BIZ_JOIN_FREE = True  # 영세(연매출 3억 이하)는 스탠다드 등록비 면제


def plan_of(store: Store) -> dict:
    return dict(PLANS.get(store.plan or "basic", PLANS["basic"]), key=store.plan or "basic")


def set_plan(session: Session, store: Store, key: str) -> None:
    if key not in PLANS:
        raise sv.SisoError("요금제를 골라 주세요.")
    store.plan = key
    session.add(store)
    session.commit()


def fee_rows(amount: int = 30_000) -> list[dict]:
    return [dict(f, won=amount * f["bp"] // 10_000) for f in FEES]


# ── 3. 시소 핫딜: 마일리지로 가게 음료·안주·사이드 교환권 사기 ────────────
# 가게는 메뉴 하나를 내주고(원가 부담), 손님이 낸 시소는 SISO 수익이 된다(가게 보전 없음).
# 주류는 넣지 않는다(리뷰·이벤트 대가 주류 무상 제공 규정 위험).
# 핫딜 할인율(12/18 v9): 정가 구간별 최대 할인율. 구간 안에서는 정가가 오를수록 선형으로 낮아진다.
# 정가 2천~5천 원 40%→35%, 5천~1만 원 35%→30%, 1만~1만5천 원 30%→25%. 시소 가격은 10시소 단위 올림.
HOTDEAL_BANDS = [  # (정가 시작, 정가 끝, 시작 할인율 bp, 끝 할인율 bp)
    (2_000, 5_000, 4_000, 3_500),
    (5_000, 10_000, 3_500, 3_000),
    (10_000, 15_000, 3_000, 2_500),
]


def hotdeal_max_off_bp(list_price: int) -> int:
    """정가에 맞는 최대 할인율(bp). 2천 원 밑은 40%, 1만5천 원 위는 25%."""
    lo, hi = HOTDEAL_BANDS[0], HOTDEAL_BANDS[-1]
    if list_price <= lo[0]:
        return lo[2]
    if list_price >= hi[1]:
        return hi[3]
    for a, b, oa, ob in HOTDEAL_BANDS:
        if a <= list_price <= b:
            return round(oa + (ob - oa) * (list_price - a) / (b - a))
    return hi[3]


def hotdeal_price(list_price: int) -> int:
    """핫딜 시소 가격 = 정가 × (1 − 최대 할인율), 10시소 단위 올림(실제 할인율은 최대치 이하)."""
    raw = list_price * (10_000 - hotdeal_max_off_bp(list_price)) / 10_000
    return int(-(-raw // 10) * 10)


def _deal(key, store_id, title, kind, list_price, stock):
    return dict(key=key, store_id=store_id, title=title, kind=kind, list_price=list_price,
                siso=hotdeal_price(list_price), max_off_bp=hotdeal_max_off_bp(list_price), stock=stock)


HOTDEALS = [
    _deal("hd-01", 7, "아메리카노 1잔", "음료", 4_000, 20),
    _deal("hd-02", 3, "음료 1캔", "음료", 2_000, 30),
    _deal("hd-03", 1, "계란말이 1접시", "안주", 12_000, 10),
    _deal("hd-04", 6, "감자튀김", "안주", 9_000, 12),
    _deal("hd-05", 9, "볶음밥 1인분 추가", "사이드", 3_000, 15),
    _deal("hd-06", 11, "모둠튀김 3종", "사이드", 4_000, 15),
    _deal("hd-07", 14, "어묵탕 하프", "안주", 7_500, 10),
    _deal("hd-08", 13, "크로플 1개", "사이드", 5_500, 12),
]
HOTDEAL_KINDS = ("음료", "안주", "사이드")
HOTDEAL_RULE = "이 가게에서 식사·음료를 주문할 때 함께 써요 · 1인 하루 1장(같은 핫딜) · 오늘 자정까지"


def _day(now: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(now.date(), time.min)
    return start, start + timedelta(days=1)


def _expire(session: Session, now: datetime) -> None:
    for v in session.exec(select(HotdealVoucher).where(HotdealVoucher.status == "active")).all():
        if v.expires_at <= now:
            v.status = "expired"
            session.add(v)
    session.commit()


def hotdeals(session: Session, user: User | None, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    start, end = _day(now)
    today = session.exec(select(HotdealVoucher).where(HotdealVoucher.created_at >= start,
                                                      HotdealVoucher.created_at < end)).all()
    stores = {s.id: s for s in session.exec(select(Store)).all()}
    out = []
    for d in HOTDEALS:
        st = stores.get(d["store_id"])
        if not st:
            continue
        sold = sum(1 for v in today if v.deal_key == d["key"])
        mine = next((v for v in today if v.deal_key == d["key"] and user and v.user_id == user.id), None)
        out.append(dict(d, store=st, store_name=st.name, alley=st.alley, left=max(0, d["stock"] - sold), sold=sold,
                        off=round((1 - d["siso"] / d["list_price"]) * 100), mine=mine,
                        ends=(end - now)))
    return out


def deal(key: str) -> dict | None:
    return next((d for d in HOTDEALS if d["key"] == key), None)


def buy_hotdeal(session: Session, user: User, key: str, now: datetime | None = None) -> HotdealVoucher:
    now = now or datetime.now()
    d = deal(key)
    if not d:
        raise sv.SisoError("없는 핫딜이에요.")
    st = session.get(Store, d["store_id"])
    if not st:
        raise sv.SisoError("가게를 찾을 수 없어요.")
    row = next(r for r in hotdeals(session, user, now) if r["key"] == key)
    if row["mine"]:
        raise sv.SisoError("오늘 이 핫딜은 이미 샀어요. 월렛 '내 쿠폰'에서 열 수 있어요.")
    if row["left"] <= 0:
        raise sv.SisoError("오늘 준비한 수량이 다 나갔어요.")
    if sp.available(session, user) < d["siso"]:
        raise sv.SisoError(f"시소가 모자라요. {d['siso']:,}시소가 필요해요.")
    _, end = _day(now)
    rng = random.SystemRandom()
    code = f"{rng.randint(0, 999_999):06d}"
    v = HotdealVoucher(user_id=user.id, deal_key=key, store_id=st.id, title=d["title"], siso=d["siso"],
                       list_price=d["list_price"], code=code, created_at=now, expires_at=end)
    user.balance -= d["siso"]
    session.add_all([v, user, Ledger(user_id=user.id, kind="hotdeal", amount=-d["siso"], at=now, store_id=st.id,
                                     memo=f"핫딜 · {st.name} {d['title']}")])
    session.commit()
    session.refresh(v)
    sv.log_step(session, user.id, "hotdeal", f"{st.name} {d['title']} · {d['siso']}시소")
    return v


def vouchers(session: Session, user_id: int, now: datetime | None = None) -> list[HotdealVoucher]:
    _expire(session, now or datetime.now())
    return list(session.exec(select(HotdealVoucher).where(HotdealVoucher.user_id == user_id)
                             .order_by(HotdealVoucher.created_at.desc())).all())


def use_voucher(session: Session, voucher: HotdealVoucher, store_id: int | None = None,
                now: datetime | None = None) -> HotdealVoucher:
    now = now or datetime.now()
    _expire(session, now)
    session.refresh(voucher)
    if store_id is not None and voucher.store_id != store_id:
        raise sv.SisoError("다른 가게 핫딜이에요.")
    if voucher.status == "used":
        raise sv.SisoError("이미 쓴 핫딜이에요.")
    if voucher.status != "active":
        raise sv.SisoError("기간이 지난 핫딜이에요.")
    voucher.status, voucher.used_at = "used", now
    session.add(voucher)
    session.commit()
    sv.log_step(session, voucher.user_id, "hotdeal_use", f"{voucher.title} #{voucher.id}")
    return voucher


def store_hotdeals(session: Session, store: Store, now: datetime | None = None) -> dict:
    """사장님: 우리 가게 핫딜·오늘 판매·사용·원가 부담 추정(식재료비 비중 40.7%)."""
    now = now or datetime.now()
    _expire(session, now)
    start, end = _day(now)
    mine = [d for d in HOTDEALS if d["store_id"] == store.id]
    vs = list(session.exec(select(HotdealVoucher).where(HotdealVoucher.store_id == store.id)
                           .order_by(HotdealVoucher.created_at.desc())).all())
    today = [v for v in vs if start <= v.created_at < end]
    used = [v for v in vs if v.status == "used"]
    return dict(deals=mine, today=today, sold_today=len(today), used=len(used), active=[v for v in vs if v.status == "active"],
                cost=round(sum(v.list_price for v in used) * RESTAURANT["food_cost"]), recent=vs[:15],
                customers=len({v.user_id for v in vs}))


# ── 3-2. 시소몰 특가(12/18 v8): 온라인 쇼핑몰 입점 ─────────────────────
# 캐시워크 '캐시딜'처럼, 입점한 온라인 쇼핑몰의 특가 상품을 모은 시소(1시소 = 1원)로 산다.
# 쇼핑몰은 특가로 새 손님을 얻고, SISO는 판매가의 입점 수수료를 받는다(정산 때 뗌). 수수료율은 가정 값.
MALL_FEE_BP = 1_000  # 입점 수수료 10%(가정: 오픈마켓 판매수수료 대략 6~15% 사이)
# 12/18 v9-2: 시소몰 노출 등급별 시소 사용 비율(기획안 '등급별 할인율' 표).
# 입점 쇼핑몰이 기준가 대비 더 깎아 줄수록 앱 위쪽에 노출되고, 그만큼 시소로 낼 수 있는 몫이 커진다.
# 나머지는 원화(등록 카드, 모의). 일반 등록은 표의 '0% 이상' 안에서 시연 값 5%.
MALL_TIERS = [
    dict(key="time", name="타임딜·메인 특가", rate="30% 이상", rule="기준가 대비 30% 이상 + 기간 동안 모든 채널 최저가",
         note="수량·기간 제한, 행사 전후 가격 모니터링"),
    dict(key="pick", name="추천·기획전", rate="10~20%", rule="기준가 대비 10~20% 이상", note="노출 대가로 광고비 단가를 높게"),
    dict(key="basic", name="일반 등록", rate="0% 이상", rule="기준가 이하(0% 이상)", note="가격 경쟁력 비율 75% 이상 유지"),
]
MALL_TIER = {t["key"]: t for t in MALL_TIERS}
MALL_ITEMS = [
    dict(key="m-01", title="서울 로컬 원두 드립백 10개입", cat="식품", emoji="☕", seller="골목 로스터리 온라인관",
         list_price=15_000, price=6_900, stock=30, tier="time", siso_bp=3_000),
    dict(key="m-05", title="보조배터리 10,000mAh", cat="디지털", emoji="🔋", seller="디지털 특가관",
         list_price=29_000, price=13_900, stock=10, tier="time", siso_bp=3_000),
    dict(key="m-02", title="광장시장 빈대떡 밀키트 2인", cat="식품", emoji="🥞", seller="서울 전통시장관",
         list_price=14_000, price=6_500, stock=20, tier="pick", siso_bp=2_000),
    dict(key="m-03", title="산지직송 감귤 2kg", cat="식품", emoji="🍊", seller="산지직송관",
         list_price=16_000, price=8_900, stock=25, tier="pick", siso_bp=1_000),
    dict(key="m-04", title="핸드크림 3종 세트", cat="생활", emoji="🧴", seller="소상공인 뷰티관",
         list_price=18_000, price=7_900, stock=20, tier="basic", siso_bp=500),
    dict(key="m-06", title="서울 야경 엽서 8종", cat="굿즈", emoji="🌃", seller="서울 굿즈관",
         list_price=8_000, price=2_900, stock=40, tier="basic", siso_bp=500),
]
MALL_CATS = ("식품", "생활", "디지털", "굿즈")
# 12/18 v9: 숙박 같은 '제휴 상품'은 결제 금액의 30%까지만 시소로(시소몰은 위 노출 등급별 비율), 나머지는 원화(등록 카드, 모의)로 낸다.
# 시소는 골목 가게 페이백에서 나온 돈이라, 온라인·숙박 판매자에게 시소만 받게 하지 않고 원화 매출을 함께 보장한다.
PARTNER_SISO_BP = 3_000
MALL_RULE = "하루 수량 한정 · 1인 하루 1개(같은 상품) · 상품 노출 등급에 따라 가격의 5~30%까지 시소, 나머지는 등록 카드 · 배송은 입점 쇼핑몰이 해요"


def siso_cap(price: int, bp: int = PARTNER_SISO_BP) -> int:
    """가격 중 시소로 낼 수 있는 최대치(10시소 단위 버림)."""
    return price * bp // 10_000 // 10 * 10


def split_partner(session: Session, user: User, price: int, want: int | None = None, bp: int = PARTNER_SISO_BP) -> dict:
    """제휴 상품 결제 나누기: 시소(상한 bp·잔액 안에서) + 카드(나머지)."""
    cap = siso_cap(price, bp)
    avail = sp.available(session, user)
    siso = min(cap, avail) if want is None else max(0, min(int(want), cap, avail))
    card_amt = price - siso
    card = sp.default_card(session, user.id)
    if card_amt > 0 and not card:
        raise sv.SisoError("나머지 금액을 낼 결제 카드가 없어요. 월렛 '내 카드'에서 등록해 주세요.")
    return dict(price=price, cap=cap, siso=siso, card=card_amt, card_label=sp.card_label(card) if card else "")


def mall_item(key: str) -> dict | None:
    return next((m for m in MALL_ITEMS if m["key"] == key), None)


def mall_items(session: Session, user: User | None, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    start, end = _day(now)
    today = session.exec(select(MallOrder).where(MallOrder.created_at >= start, MallOrder.created_at < end)).all()
    out = []
    for m in MALL_ITEMS:
        sold = sum(1 for o in today if o.item_key == m["key"])
        mine = next((o for o in today if o.item_key == m["key"] and user and o.user_id == user.id), None)
        out.append(dict(m, sold=sold, left=max(0, m["stock"] - sold), mine=mine, cap=siso_cap(m["price"], m["siso_bp"]),
                        off=round((1 - m["price"] / m["list_price"]) * 100), tier_name=MALL_TIER[m["tier"]]["name"],
                        siso_pct=m["siso_bp"] // 100))
    return out


def buy_mall(session: Session, user: User, key: str, now: datetime | None = None) -> MallOrder:
    now = now or datetime.now()
    m = mall_item(key)
    if not m:
        raise sv.SisoError("없는 상품이에요.")
    row = next(r for r in mall_items(session, user, now) if r["key"] == key)
    if row["mine"]:
        raise sv.SisoError("오늘 이 상품은 이미 샀어요. 월렛 '시소몰 주문'에서 볼 수 있어요.")
    if row["left"] <= 0:
        raise sv.SisoError("오늘 준비한 수량이 다 나갔어요.")
    pay = split_partner(session, user, m["price"], bp=m["siso_bp"])
    o = MallOrder(user_id=user.id, item_key=key, title=m["title"], seller=m["seller"], price=m["price"],
                  list_price=m["list_price"], fee=m["price"] * MALL_FEE_BP // 10_000, created_at=now,
                  siso=pay["siso"], card=pay["card"], card_label=pay["card_label"])
    user.balance -= pay["siso"]
    session.add_all([o, user])
    if pay["siso"]:
        session.add(Ledger(user_id=user.id, kind="mall", amount=-pay["siso"], at=now, memo=f"시소몰 · {m['title']}"))
    session.commit()
    session.refresh(o)
    sv.log_step(session, user.id, "mall", f"{m['title']} · {m['price']:,}원(시소 {pay['siso']:,} + 카드 {pay['card']:,})")
    return o


def mall_orders(session: Session, user_id: int) -> list[MallOrder]:
    return list(session.exec(select(MallOrder).where(MallOrder.user_id == user_id)
                             .order_by(MallOrder.created_at.desc())).all())


# ── 4. 홈 배너: 서울시 협찬 행사(홍보비를 받았다고 가정) · 가게 광고 · 핫딜 ──────────
SPONSOR_DAILY = 50_000  # 서울시 협찬 슬라이드 1칸 하루 홍보비(가정)
STORE_AD_DAILY = 5_000  # 가게 배너 광고 하루 단가(프로 요금제는 월 7일 포함)
_Y = 2026
BANNERS = [
    dict(key="sl-light", kind="seoul", title="서울빛초롱축제", sub="청계광장 일대 · 18:00~22:00 · 무료",
         start=date(_Y, 12, 11), end=date(_Y, 12, 31), lat=37.5690, lng=126.9780, tone="ember",
         body="청계광장 분수대부터 삼일교까지 약 1.2km 물길을 따라 이어지는 빛 축제예요."),
    dict(key="sl-gwh", kind="seoul", title="서울라이트 광화문 · 광화문 마켓", sub="광화문광장 · ~1.10 · 무료",
         start=date(_Y, 12, 11), end=date(_Y + 1, 1, 10), lat=37.5720, lng=126.9769, tone="navy",
         body="광화문 외벽 미디어파사드와 크리스마스 마켓. 광화문역 9번 출구."),
    dict(key="sl-xmas", kind="seoul", title="로맨틱 한강 크리스마스마켓", sub="뚝섬한강공원 · 12.24~12.27 · 14:00~21:00",
         start=date(_Y, 12, 24), end=date(_Y, 12, 27), lat=37.5296, lng=127.0670, tone="green",
         body="뚝섬한강공원 청담대교 하부와 자벌레(한강플플) 일대의 겨울 마켓."),
    dict(key="sl-con", kind="seoul", title="서울콘(SeoulCon)", sub="DDP 일대 · 12.29~1.1",
         start=date(_Y, 12, 29), end=date(_Y + 1, 1, 1), lat=37.5671, lng=127.0095, tone="violet",
         body="DDP 일대 서울윈터페스티벌 행사. 끝난 뒤 근처 골목 가게로 이어 가요."),
    dict(key="ad-store", kind="store", title="신당 골목 · 오늘 19시까지 +1%p", sub="한산한 시간 가게 직접 가산",
         start=date(_Y, 1, 1), end=date(_Y + 1, 12, 31), store_id=9, tone="brand",
         body="이 가게가 한산한 시간에 직접 거는 페이백 가산이에요."),
    dict(key="ad-deal", kind="deal", title="시소 핫딜 · 음료·사이드 900시소부터", sub="모은 시소로 오늘만",
         start=date(_Y, 1, 1), end=date(_Y + 1, 12, 31), tone="ember", href="/app/hotdeal",
         body=""),
    dict(key="ad-mall", kind="mall", title="시소몰 특가 · 모은 시소로 온라인 쇼핑", sub="원두·밀키트·감귤 최대 64% 싸게",
         start=date(_Y, 1, 1), end=date(_Y + 1, 12, 31), tone="navy", href="/app/mall",
         body=""),
]
# 배너 사진(12/18 v8): 위키미디어 공용의 자유 이용 사진(퍼블릭 도메인·CC0·CC BY·CC BY-SA·공공누리 제1유형). 화면에 출처를 적는다.
BANNER_PHOTOS = {
    "sl-light": ("/static/images/banners/sl-light.webp", "사진 Bp456x · 퍼블릭 도메인 · 위키미디어 공용(2011 서울빛초롱축제)"),
    "sl-gwh": ("/static/images/banners/sl-gwh.webp", "사진 서울관광재단 · 공공누리 제1유형 · 위키미디어 공용"),
    "sl-xmas": ("/static/images/banners/sl-xmas.webp", "사진 Motoko C. K. · CC BY 4.0 · 위키미디어 공용(뚝섬한강공원)"),
    "sl-con": ("/static/images/banners/sl-con.webp", "사진 lumoplank · CC0 · 위키미디어 공용(DDP)"),
    "ad-store": ("/static/images/banners/ad-store.webp", "사진 Bgag · CC0 · 위키미디어 공용(골목 시장 풍경)"),
    "ad-deal": ("/static/images/banners/ad-deal.webp", "사진 Rystheguy · CC BY-SA 4.0 · 위키미디어 공용"),
    "ad-mall": ("/static/images/banners/ad-mall.webp", "사진 Karl Fredrickson · CC0 · 위키미디어 공용"),
}
BANNER_LABEL = {"seoul": "서울시 협찬", "store": "광고", "deal": "SISO 핫딜", "mall": "시소몰 특가"}
FESTIVAL = "2026 서울윈터페스티벌(12.11~2027.1.31) · 서울시"


def banner(key: str) -> dict | None:
    return next((b for b in BANNERS if b["key"] == key), None)


def banners(session: Session, now: datetime | None = None) -> list[dict]:
    """지금 걸 슬라이드. 기간이 아닌 서울시 행사는 다음 행사가 앞에 오도록 '곧 열려요'로 둔다(최대 2개)."""
    now = now or datetime.now()
    d = now.date()
    live, soon = [], []
    for b in BANNERS:
        b = dict(b, label=BANNER_LABEL[b["kind"]])
        b["photo"], b["credit"] = BANNER_PHOTOS.get(b["key"], ("", ""))
        if b["kind"] == "store":
            st = session.get(Store, b["store_id"])
            if not st:
                continue
            b["title"] = f"{st.name} · 페이백 직접 가산"
            b["sub"] = f"{st.alley} · 한산한 시간 {st.promo_from}~{st.promo_to}시"
        if b["start"] <= d <= b["end"]:
            live.append(b)
        elif d < b["start"]:
            soon.append(dict(b, soon=True))
    return live + sorted(soon, key=lambda b: b["start"])[:2]


def banner_href(b: dict) -> str:
    return f"/go/banner/{b['key']}"


def banner_target(b: dict) -> str:
    if b.get("href"):
        return b["href"]
    if b["kind"] == "store":
        return f"/store/{b['store_id']}"
    return f"/app/promo/{b['key']}"


def log_banner(session: Session, user_id: int, key: str) -> None:
    sv.log_step(session, user_id, "ad_click", key)


def revenue(session: Session, now: datetime | None = None) -> dict:
    """운영: SISO 수익(가정 포함). 핫딜 시소·서울시 협찬·가게 광고·요금제."""
    now = now or datetime.now()
    deal_siso = -sum(l.amount for l in session.exec(select(Ledger).where(Ledger.kind == "hotdeal")).all())
    clicks: dict[str, int] = {}
    for s in session.exec(select(StepLog).where(StepLog.step == "ad_click")).all():
        clicks[s.detail or ""] = clicks.get(s.detail or "", 0) + 1
    live = banners(session, now)
    sponsor = [b for b in live if b["kind"] == "seoul" and not b.get("soon")]
    stores = session.exec(select(Store)).all()
    by_plan = {k: sum(1 for s in stores if (s.plan or "basic") == k) for k in PLANS}
    monthly = sum(PLANS[k]["monthly"] * n for k, n in by_plan.items())
    mall = session.exec(select(MallOrder)).all()
    from app import stay as st  # 순환 import 피하기(stay 가 growth 를 쓴다)
    return dict(**st.revenue(session), deal_siso=deal_siso, deal_count=len(session.exec(select(HotdealVoucher.id)).all()),
                mall_count=len(mall), mall_sales=sum(o.price for o in mall), mall_fee=sum(o.fee for o in mall),
                mall_fee_bp=MALL_FEE_BP,
                sponsor_daily=SPONSOR_DAILY * len(sponsor), sponsor_n=len(sponsor),
                store_ads=sum(1 for b in live if b["kind"] == "store"), store_ad_daily=STORE_AD_DAILY,
                clicks=clicks, click_total=sum(clicks.values()), by_plan=by_plan, monthly=monthly,
                banners=live)


# ── 5. 지역별 페이백(지도 탭) ───────────────────────────────────
def regions(rows: list[dict]) -> list[dict]:
    """제휴점 행(_store_rows)을 골목(지역)별로 묶는다: 평균·최고 페이백률, 가게 수, 가운데 좌표."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["alley"], []).append(r)
    out = []
    for name, rs in by.items():
        n = len(rs)
        avg = lambda k: sum(r.get(k, 0) for r in rs) / n  # noqa: E731
        basis = dict(base_bp=round(avg("base_bp")), low_bp=round(avg("low_bp")), after_bp=round(avg("after_bp")),
                     promo_bp=round(avg("promo_bp")), a=round(avg("a"), 2), b=round(avg("b"), 2), c=round(avg("c"), 2),
                     s=round(avg("s"), 2), franchise=sum(1 for r in rs if r.get("franchise")))
        out.append(dict(basis, name=name, n=len(rs), avg_bp=round(sum(r["rate_bp"] for r in rs) / len(rs)),
                        max_bp=max(r["rate_bp"] for r in rs), best_bp=max(r["best_bp"] for r in rs),
                        lat=sum(r["lat"] for r in rs) / len(rs), lng=sum(r["lng"] for r in rs) / len(rs),
                        cats=sorted({r["category"] for r in rs}), ids=[r["id"] for r in rs]))
    return sorted(out, key=lambda x: (-x["avg_bp"], x["name"]))


# ── 6. 시소 쓰기·모으기 분류(12/18 v9) ─────────────────────────────
# 기능이 늘어(핫딜·시소몰·숙박) 복잡해지지 않게, 쓰는 곳을 '어디서·무엇을'과 '시소로 낼 수 있는 몫'으로 4갈래로 묶는다.
USE_GROUPS = [
    dict(key="store", title="가게에서 결제", icon="shop", where="제휴 골목 가게 카운터",
         rule="시소 먼저 · 모자라면 등록 카드", items=[
             dict(href="/pay", icon="scan", name="시소 페이", desc="결제 바코드를 카운터에 보여 주면 끝", tag="시소 100%"),
             dict(href="/wallet#coupons", icon="receipt", name="가게 쿠폰", desc="가게 이름이 적힌 시소 쿠폰을 미리 만들기", tag="시소 100%"),
         ]),
    dict(key="deal", title="할인 상품 사기", icon="tag", where="SISO가 특가를 붙인 상품",
         rule="핫딜은 시소로 · 시소몰은 등급별 5~30% 시소", items=[
             dict(href="/app/hotdeal", icon="tag", name="시소 핫딜", desc="골목 가게 메뉴 · 정가 구간별 최대 40% 할인", tag="시소 100%"),
             dict(href="/app/mall", icon="bag", name="시소몰 특가", desc="입점 온라인몰 특가 · 집으로 배송", tag="시소 최대 30%"),
         ]),
    dict(key="book", title="예약하기", icon="calendar", where="날짜를 정해 두고 쓰는 곳",
         rule="숙박은 30%까지 시소 · 가게 예약은 페이백 가산", items=[
             dict(href="/app/stay", icon="bed", name="숙박 예약", desc="행사·골목 근처에서 묵기 · 늦은 체크인", tag="시소 30%까지"),
             dict(href="/app/map", icon="calendar", name="가게 예약", desc="예약하고 가면 페이백 +0.5%p", tag="+0.5%p"),
         ]),
    dict(key="move", title="집까지 이동", icon="car", where="서울 안 이동",
         rule="시소 먼저 · 모자라면 등록 카드", items=[
             dict(href="/taxi", icon="car", name="SISO 제휴 택시", desc="서울 택시 · 출발·도착이 서울 안", tag="시소 100%"),
             dict(href="/bike", icon="bike", name="따릉이", desc="대여소에서 바로 타고 반납하면 결제", tag="시소 100%"),
         ]),
]
USE_PATHS = ("/app/use", "/pay", "/app/hotdeal", "/app/mall", "/app/stay", "/taxi", "/bike")

EARN_ITEMS = [
    dict(href="/verify", icon="scan", name="관람 QR 인증", desc="행사장 QR · 첫 관람 +500시소 · 끝난 뒤 2시간 페이백 +2%p"),
    dict(href="/receipt", icon="receipt", name="영수증 인증", desc="제휴 가게 결제 영수증 · 지금 페이백률만큼 시소"),
    dict(href="/app/spots", icon="moon", name="야경명소 방문", desc="현장 QR과 위치로 인증 · 명소당 +500시소(하루 2곳)"),
    dict(href="/app/events", icon="star", name="오늘 서울 행사", desc="서울 문화행사 정보로 관람 인증할 행사 찾기"),
]
EARN_PATHS = ("/app/earn", "/verify", "/receipt", "/app/spots", "/spot", "/app/events", "/app/promo")
