"""시연 운영 보조(/ops): 노트북에서만 쓰는 도구. 계정에 시소 넣기·빼기, 데모 계정과 접속 링크, 시나리오 버튼."""
from __future__ import annotations

import secrets
import socket
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app.models import Checkin, Ledger, OpsLog, Receipt, Setting, StepLog, User
from app.services import SisoError, get_event, log_step

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
ADJUST_KIND = "adjust"  # 장부 종류: 운영 조정(시연). 적립·사용 통계에 섞이지 않는다
JOIN_TTL = timedelta(hours=12)


def is_local(host: str | None) -> bool:
    from app import public
    if public.on():  # 인터넷 공개 시연: 프록시 뒤라 접속 주소를 믿지 않는다
        return False
    return (host or "") in LOCAL_HOSTS


def lan_ip() -> str:
    """지금 와이파이 IP. 외부로 패킷을 보내지 않는 UDP connect로 기본 경로의 주소를 읽는다."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def app_url(path: str = "/") -> str:
    return f"https://{lan_ip()}:8443{path}"


def qr_svg(data: str) -> str:
    import qrcode
    import qrcode.image.svg

    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    svg = img.to_string(encoding="unicode")
    return svg[svg.find("<svg"):]


def record(session: Session, action: str, detail: str = "", ledger_id: int | None = None) -> OpsLog:
    log = OpsLog(action=action, detail=detail, ledger_id=ledger_id)
    session.add(log)
    session.commit()
    return log


def adjust(session: Session, user: User, amount: int, memo: str) -> Ledger:
    if not amount:
        raise SisoError("넣거나 뺄 시소를 적어 주세요.")
    if user.balance + amount < 0:
        raise SisoError(f"{user.name} 잔액 {user.balance:,}보다 많이 뺄 수 없어요.")
    memo = (memo or "").strip()[:40]
    entry = Ledger(user_id=user.id, kind=ADJUST_KIND, amount=amount,
                   memo=f"운영 조정(시연){' · ' + memo if memo else ''}")
    user.balance += amount
    session.add_all([user, entry])
    session.commit()
    session.refresh(entry)
    record(session, "시소 조정", f"{user.name} {amount:+,}{' · ' + memo if memo else ''}", entry.id)
    return entry


def undo_last_adjust(session: Session) -> str:
    log = session.exec(select(OpsLog).where(OpsLog.ledger_id.is_not(None), OpsLog.undone == False)  # noqa: E712
                       .order_by(OpsLog.id.desc())).first()
    if not log:
        raise SisoError("되돌릴 운영 조정이 없어요.")
    entry = session.get(Ledger, log.ledger_id)
    if entry:
        user = session.get(User, entry.user_id)
        if user.balance - entry.amount < 0:
            raise SisoError(f"{user.name}가 이미 시소를 써서 되돌릴 수 없어요.")
        user.balance -= entry.amount
        session.add(user)
        session.delete(entry)
    log.undone = True
    session.add(log)
    session.commit()
    record(session, "되돌리기", log.detail)
    return log.detail


def create_demo_user(session: Session, name: str) -> User:
    name = (name or "").strip()[:20] or f"데모 {len(session.exec(select(User.id)).all()) + 1}"
    user = User(name=name, token=secrets.token_hex(16))
    session.add(user)
    session.commit()
    session.refresh(user)
    record(session, "데모 계정 만들기", name)
    return user


def join_code(session: Session, user: User) -> str:
    """휴대폰을 이 계정에 붙이는 일회성 코드(12시간)."""
    code = secrets.token_urlsafe(9)
    exp = int((datetime.now() + JOIN_TTL).timestamp())
    session.add(Setting(key=f"join:{code}", value=f"{user.id}|{exp}"))
    session.commit()
    return code


def redeem_join(session: Session, code: str) -> User | None:
    row = session.get(Setting, f"join:{code}")
    if not row:
        return None
    uid, exp = row.value.split("|")
    if datetime.now().timestamp() > int(exp):
        session.delete(row)
        session.commit()
        return None
    return session.get(User, int(uid))


def rename(session: Session, user: User, name: str) -> None:
    name = (name or "").strip()[:20]
    if not name:
        raise SisoError("별명을 적어 주세요.")
    old = user.name
    user.name = name
    session.add(user)
    session.commit()
    record(session, "별명 바꾸기", f"{old} → {name}")


def demo_checkin(session: Session, user: User) -> None:
    event = get_event(session)
    session.add(Checkin(user_id=user.id, event_id=event.id, qr_code=event.qr_code, lat=event.lat, lng=event.lng,
                        demo_location=True))
    session.commit()
    log_step(session, user.id, "checkin", "운영 보조: 데모 위치")
    record(session, "관람 인증 처리", user.name)


def accounts(session: Session) -> list[dict]:
    users = [u for u in session.exec(select(User).order_by(User.id)).all() if not u.token.startswith("sample-")]
    last = {}
    for l in session.exec(select(StepLog).order_by(StepLog.at)).all():
        last[l.user_id] = l
    out = []
    for u in users:
        l = last.get(u.id)
        out.append(dict(user=u, last_at=l.at if l else None, last=l.step if l else "",
                        pending=len(session.exec(select(Receipt.id).where(Receipt.user_id == u.id,
                                                                         Receipt.status == "pending")).all())))
    return out
