"""공개 시연 모드(PUBLIC_DEMO=1): 인터넷에 올린 시연 URL에서 심사위원·참가자가 로그인 없이 써 보게 한다.

- 첫 화면(/)은 시연 안내 페이지, 고객 앱은 /customer
- 운영 보조(/ops)는 성과·정산·규칙·점포 점수 읽기 전용. 데이터를 바꾸는 요청은 모두 403
  (프록시 뒤에서는 접속 주소를 믿을 수 없으므로 X-Forwarded-For와 상관없이 '노트북 전용'을 끈다)
- 방문자별 '내 체험 처음부터'(내 기록만 지움), 결제·영수증 금액·횟수 상한(가안)
기본은 꺼짐이라 노트북 시연 동작은 그대로다.
"""
from __future__ import annotations

import os
from datetime import datetime, time

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

MAX_AMOUNT = 300_000         # 결제·영수증 1건 최대 금액(원, 가안)
MAX_RECEIPTS_PER_DAY = 10    # 방문자 1명이 하루에 올릴 수 있는 영수증(가안)
MAX_COUNTER_TRIES_PER_DAY = 20  # '카운터에서 결제해 보기'로 만드는 결제 건(가안)
SAMPLE_CODE = "EVENT_01"
PUBLIC_URL = "https://siso-demo.onrender.com"  # 앱 1.0.4의 기본 서버(SISO_Android Server.PUBLIC_BASE와 같게)
TRY_STORE_ID = 1             # 혼자 결제 체험에 쓰는 시연 가게
TRY_AMOUNT = 32_000


def on() -> bool:
    return os.getenv("PUBLIC_DEMO", "").strip().lower() in ("1", "true", "yes", "on")


def is_mobile(ua: str) -> bool:
    ua = (ua or "").lower()
    return any(k in ua for k in ("android", "iphone", "ipad", "mobile"))


def _today_start(now: datetime) -> datetime:
    return datetime.combine(now.date(), time.min)


def receipts_today(session: Session, user_id: int, now: datetime) -> int:
    from app.models import Receipt
    return len(session.exec(select(Receipt.id).where(Receipt.user_id == user_id,
                                                     Receipt.created_at >= _today_start(now))).all())


def why_numbers() -> dict | None:
    """'왜 SISO인가' 근거: DDP 주변 23개 상권 2025년 외식 야간(17~24시) 추정매출 쏠림.
    data/derived/area_scores_2025.csv(서울시 상권분석서비스 OA-15572·15577·15560으로 계산)에서 읽는다."""
    import csv
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "data" / "derived" / "area_scores_2025.csv"
    try:
        with p.open(encoding="utf-8") as f:
            sales = sorted((int(float(r["night_sales_2025"])) for r in csv.DictReader(f)), reverse=True)
    except (OSError, KeyError, ValueError):
        return None
    total = sum(sales)
    if not total or len(sales) < 15:
        return None
    return dict(n=len(sales), total_eok=round(total / 1e8), top3=round(100 * sum(sales[:3]) / total, 1),
                bottom12=round(100 * sum(sales[-12:]) / total, 1))


WARM_EVERY = 120  # 초. 혼잡도 캐시(300초)보다 짧게


def _warm_once() -> None:
    from app.providers import citydata, seoul
    from app.providers.places import places
    for job in (lambda: citydata.get_congestion("보통"), seoul.bikes.get, seoul.subway.get, seoul.events.get, places.get):
        try:
            job()
        except Exception:  # 실시간 API가 안 돼도 화면은 모의·저장값으로 그린다
            pass


def start_warmer() -> None:
    """공개 시연: 실시간 데이터를 백그라운드에서 미리 받아 두어, 손님 화면이 외부 API 응답을 기다리지 않게 한다."""
    import threading
    import time as _t

    def loop():
        while True:
            _warm_once()
            _t.sleep(WARM_EVERY)
    threading.Thread(target=loop, name="siso-warmer", daemon=True).start()


def seed_sample(session: Session) -> int:
    """공개 시연: 예시 데이터(하루치, '예시 데이터' 표시)가 없으면 넣어 운영 성과·정산이 비어 보이지 않게 한다."""
    from app import sample
    if sample.count(session):
        return 0
    return sample.seed(session)


def restart_visitor(session: Session, user) -> int:
    """이 방문자의 체험 기록만 지운다(다른 사람 데이터는 그대로). 지운 줄 수를 돌려준다."""
    n = 0
    for table in SQLModel.metadata.sorted_tables:
        if table.name == "user" or "user_id" not in table.c:
            continue
        n += session.execute(text(f'DELETE FROM "{table.name}" WHERE user_id = :u'), {"u": user.id}).rowcount or 0
    user.balance = 0
    session.add(user)
    session.commit()
    from app import services as sv
    sv.welcome(session, user)  # 처음처럼 시작 시소·모의 카드
    return n


# ── 공개 서버 운영자 키(12/18 v5): 발표 노트북만 공개 서버 운영 화면을 조작(읽기 전용 해제) ─────────
# 키는 저장소에 두지 않는다. Render 와 노트북 .env 에 이미 있는 비밀 값(SEOUL_API_KEY 등)에서 HMAC 으로 만든다.
# 노트북에서는 scripts/open_ops_public.ps1 이 같은 방법으로 키를 만들어 /ops/key?k=... 로 연다.
OPS_COOKIE = "siso_ops"
_OPS_SALT = b"siso-ops-v1"


def _ops_secrets() -> list[str]:
    import hashlib
    import hmac
    out = []
    explicit = os.getenv("OPS_KEY", "").strip()
    if explicit:
        out.append(explicit)
    for name in ("SEOUL_API_KEY", "TMAP_APP_KEY", "SEOUL_SUBWAY_API_KEY"):
        v = os.getenv(name, "").strip()
        if len(v) >= 8:
            out.append(hmac.new(v.encode(), _OPS_SALT, hashlib.sha256).hexdigest()[:24])
    return out


def ops_cookie_for(key: str) -> str:
    import hashlib
    return hashlib.sha256(("siso-ops-cookie:" + key).encode()).hexdigest()


def ops_key_ok(key: str) -> bool:
    import hmac
    key = (key or "").strip()
    return bool(key) and any(hmac.compare_digest(key, k) for k in _ops_secrets())


def is_operator(request) -> bool:
    """공개 서버에서 운영자 키로 들어온 브라우저인가(쿠키)."""
    import hmac
    if not on():
        return False
    c = request.cookies.get(OPS_COOKIE, "")
    return bool(c) and any(hmac.compare_digest(c, ops_cookie_for(k)) for k in _ops_secrets())
