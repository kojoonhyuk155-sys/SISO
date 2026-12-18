from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, create_engine

from app.models import Setting

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)

# 동시 접속(예: 투표 시간 100명)에서 멈추지 않게: 연결 풀을 요청 처리 스레드 수(40)보다 넉넉히 두고,
# SQLite 쓰기 잠금은 바로 실패하지 않고 기다리게 한다.
engine = create_engine(f"sqlite:///{DATA_DIR / 'siso.db'}", connect_args={"check_same_thread": False, "timeout": 30},
                       pool_size=60, max_overflow=40, pool_timeout=60)


def init_db(eng=None) -> None:
    eng = eng or engine
    SQLModel.metadata.create_all(eng)
    _add_missing_columns(eng)
    _fix_old_words(eng)


# 화면에 보이는 저장 문구에서 '시연'을 뺀다(예전 버전이 남긴 기존 행). 몇 번 실행해도 같다.
OLD_WORDS = [("ledger", "memo", "운영 조정(시연)", "운영 조정"),
             ("steplog", "detail", "시연 행사(위치 검사 생략)", "팜플렛 행사(위치 검사 생략)"),
             # 화면에서 몰입을 깨는 표시 빼기(모의·가상): 예전 버전이 저장한 문구
             ("ledger", "memo", "(모의)", ""), ("steplog", "detail", "(모의)", ""),
             ("steplog", "detail", "가상 행사(위치 검사 생략)", "팜플렛 행사(위치 검사 생략)"),
             ("event", "venue", " (가상)", ""), ("taxiride", "company", "(가상)", ""),
             ("taxiride", "driver", " 기사(가상)", " 기사님"), ("paycard", "nickname", "(모의)", ""),
             # 12/19: 실제 서비스처럼 '시연' 빼기
             ("paycard", "nickname", "시연용 카드", "생활비 카드"), ("ledger", "memo", "시연 시작 시소", "가입 축하 시소")]


def _fix_old_words(eng) -> None:
    insp = inspect(eng)
    todo = [w for w in OLD_WORDS if insp.has_table(w[0]) and w[1] in {c["name"] for c in insp.get_columns(w[0])}]
    with eng.begin() as conn:  # 검사는 먼저 끝낸다(같은 연결을 쓰는 풀에서 검사가 갱신을 되돌리지 않게)
        for table, col, old, new in todo:
            conn.execute(text(f"UPDATE {table} SET {col} = REPLACE({col}, :old, :new) WHERE {col} LIKE :pat"),
                         dict(old=old, new=new, pat=f"%{old}%"))


def _add_missing_columns(eng) -> None:
    """새 버전에서 늘어난 열을 기존 DB에 더한다(시연 데이터를 지우지 않고 서버를 바꿀 수 있게)."""
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(eng.dialect)}"
                if default is not None:
                    ddl += f" DEFAULT {int(default) if isinstance(default, bool) else repr(default)}"
                conn.execute(text(ddl))


def get_session():
    with Session(engine) as session:
        yield session


def get_setting(session: Session, key: str, default: str) -> str:
    row = session.get(Setting, key)
    return row.value if row else default


def set_setting(session: Session, key: str, value: str) -> None:
    row = session.get(Setting, key)
    if row:
        row.value = value
    else:
        row = Setting(key=key, value=value)
    session.add(row)
    session.commit()
