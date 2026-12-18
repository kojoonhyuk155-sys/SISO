# SISO 본선 MVP

2026 서울 야간경제 활성화 해커톤 본선 시연용 웹앱이다. 행사 관람 인증부터 저수요 골목 선택, 영수증 인증, 시소 적립·사용까지 한 동선으로 보여 준다.
FastAPI, Jinja2, 순수 JS, SQLite로 만들었다. 페이백률은 모두 기획안 가안이다.

## 공개 시연 URL(Render)

- `render.yaml`(Blueprint)로 무료 웹 서비스 하나를 만든다. 브랜치 `feature/public-demo`, 환경변수 `PUBLIC_DEMO=1`.
- 키(`TMAP_APP_KEY`, `SEOUL_API_KEY`, `SEOUL_SUBWAY_API_KEY`)는 Render 화면에서만 넣는다. 없어도 모의 값으로 돌아간다.
- 공개 모드: 첫 화면은 시연 안내(3분 체험), 로그인 없음, 운영 화면은 읽기 전용, 결제는 모두 모의, 방문자별 '내 체험 처음부터'.
- 무료 플랜은 15분 쓰지 않으면 잠들고(첫 접속 약 1분), 다시 시작하면 DB가 시드 상태로 새로 만들어진다.
- 상태 확인: `/healthz`
- 데이터 출처: 서울 열린데이터광장 상권분석서비스(OA-15572·15577·15560)·야경명소(OA-22579)·문화행사(OA-15486) 파생 자료만 저장소에 있다(`data/raw/SOURCES.md`). 생활인구 원자료는 올리지 않는다.

## PyCharm에서 실행

1. PyCharm에서 **File → Open**으로 `C:\Users\kojoo\Desktop\SISO_MVP` 폴더를 연다.
2. 인터프리터는 `.venv\Scripts\python.exe`(Python 3.12)를 쓴다. 자동으로 잡히지 않으면 **Settings → Project → Python Interpreter → Add Interpreter → Existing**에서 이 파일을 고른다.
3. 오른쪽 위 실행 구성에서 **SISO**를 고르고 ▶를 누른다. `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`이 실행된다.
4. 브라우저에서 http://localhost:8000 을 연다.
5. 테스트는 실행 구성 **Tests**로 돌린다(`pytest -q`).

터미널에서 실행할 때는 아래처럼 한다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

가상환경을 새로 만들 때는 아래처럼 한다.

```powershell
& "C:\Users\kojoo\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 휴대폰으로 시연

### 1. 연결
- 노트북과 휴대폰을 같은 와이파이에 연결한다.
- 노트북 IP는 PowerShell에서 `ipconfig`를 실행해 'IPv4 주소'로 확인한다(예: 192.168.0.12).
- 처음 실행할 때 Windows 방화벽 창이 뜨면 **개인 네트워크** 허용을 눌러야 휴대폰에서 접속된다.
- **행사장 와이파이가 기기끼리 접속을 막는 경우**(공용 와이파이에 흔함): 노트북 **설정 → 네트워크 및 인터넷 → 모바일 핫스팟**을 켜고 휴대폰을 노트북 핫스팟에 연결한다. 핫스팟에서는 노트북 IP가 보통 `192.168.137.1`이다. IP가 바뀌면 아래 인증서와 QR을 다시 만든다.

### 2. HTTPS로 실행(휴대폰 카메라 QR 스캔·위치 확인용)
휴대폰 브라우저는 HTTPS에서만 카메라와 위치를 허용한다. 노트북에서 쓰는 자체 서명 인증서를 만든다.

```powershell
.\.venv\Scripts\python.exe scripts\make_cert.py
```

- `certs\siso.crt`, `certs\siso.key`가 생긴다(커밋하지 않음). localhost, 127.0.0.1, 지금 노트북 IP가 들어간다. 와이파이나 핫스팟을 바꿔 IP가 달라지면 다시 실행한다.
- PyCharm 실행 구성 **SISO (HTTPS)**로 실행한다(포트 8443). 기존 **SISO**(http, 8000)도 그대로 쓸 수 있다.
- 휴대폰에서 `https://노트북IP:8443`으로 접속한다. 자체 인증서라 보안 경고가 나온다.
  - **안드로이드 크롬**: '연결이 비공개로 설정되어 있지 않습니다' → **고급** → **(IP)(으)로 이동(안전하지 않음)**
  - **아이폰 사파리**: '이 연결은 비공개 연결이 아닙니다' → **자세한 정보 보기** → **이 웹 사이트 방문** → 한 번 더 **웹 사이트 방문**
- 경고를 넘기면 QR 인증 화면의 **카메라로 스캔**과 **내 위치로 확인**이 동작한다(처음에 카메라·위치 권한을 허용).

### 3. HTTPS가 안 될 때
- http(`http://노트북IP:8000`)로 접속하면 실시간 카메라와 위치가 막힌다. 그때는 **QR 사진 찍어서 읽기**(사진을 찍으면 그 사진에서 QR을 읽음), **데모 QR 코드 입력**, **데모 위치(DDP) 사용**을 쓴다.

### 4. 인쇄물
```powershell
.\.venv\Scripts\python.exe scripts\make_print.py
```
- `docs\print\관람QR.png`: 관람 인증 QR(값 `SISO-DDP-SEOULLIGHT`). 부스에 붙여 두고 휴대폰으로 스캔한다.
- `docs\print\앱접속QR.png`: 앱 접속 주소 QR(기본은 `https://지금 IP:8443`). IP가 바뀌면 다시 만든다. 주소를 직접 주려면 `make_print.py https://192.168.137.1:8443`처럼 넘긴다.
## 시연 순서 (핵심 동선)

1. `/` 홈: 오늘 행사와 시소 잔액을 보여 준다.
2. `/verify` 관람 QR 인증: QR과 위치를 확인하면 애프터 이벤트 2시간이 시작된다.
3. `/map` 페이백률 지도: 행사장 1km 안 제휴점을 페이백률 색으로 보여 준다.
4. `/store/{id}` 점포 상세: 기본 + 3%p×S + 행동 가산 + 애프터 = 합계로 나누고, A·B·C 근거를 보여 준다.
5. `/receipt` 영수증 인증: 사진을 올리면 데모 OCR이 금액·승인번호·시각을 채운다. 확인 후 제출한다.
6. `/owner` 점주 화면(다른 기기나 탭에서): 요청을 승인한다.
7. `/receipt/{id}` 결과 화면이 자동으로 '40,000원 × 6.4% = 2,560시소'처럼 바뀐다.
8. `/wallet` 시소 월렛: 제휴점 할인권으로 모의 사용한다. 교통은 'PoC 후'로 표시만 한다.
9. `/ops` SISO 운영(노트북 전용): 성과·정산, 규칙·부정 방지, 점포별 S, 단계별 전환을 탭으로 보여 준다. (예전 `/admin` 운영 대시보드는 12/16에 없앴고, 상권 지도는 사장님 화면 '우리 동네 수요'로 옮겼다.)

시연 모드(`/ops` 시연 조작 탭)
- **행사 종료를 지금으로**: 종료 후 2시간 동안 행사장 반경 안 B = 1이 되는 것을 보여 준다.
- **데이터 초기화**: 인증·영수증·시소 내역을 지우고 처음 상태로 돌린다.
- **혼잡도 모의 값**: 여유·보통·약간 붐빔·붐빔 중에서 고른다. `.env`에 `SEOUL_API_KEY`가 있으면 실시간 값을 우선 쓴다.

## 산식 (app/payback.py, 모두 가안)

- 기본: 개인 2%, 프랜차이즈 1.5%
- 저수요 가산: 3%p × S, S = 0.5A + 0.3B + 0.2C
  - A = 1 − (점포당 분기 야간 매출의 백분위, 시드 점포 전체 기준)
  - B = DDP 15분 혼잡도(여유 1, 보통 0.67, 약간 붐빔 0.33, 붐빔 0). 실시간 장소 반경(가안 500m) 밖이면 0.5, 행사 종료 후 2시간 동안 행사장 반경 안이면 1
  - C = 1 − 예약÷좌석. 예약 자료가 없으면 점주 입력 빈자리(많음 1, 보통 0.5, 없음 0)
- 행동 가산: 예약, 4인 이상 크루, 리뷰 각 0.5%p(점포가 켠 것만)
- 애프터 이벤트: 관람 인증 후 2시간, 행사장 1km 안 제휴점 +2%p. 같은 시간 안에 2곳 이상 결제하면 1,000시소 추가
- 상한: 평소 6.5%, 애프터 8.5%. 일 예산이나 점포 월 상한을 넘으면 기본만 지급
- 같은 승인번호는 1회만 지급하고, 환불 처리 시 회수한다. 1시소 = 1원, 원 단위 버림
- SISO 수수료 1.5%는 대시보드 집계용이다

## 데이터

- 원자료는 `data/raw/`에 있다(git 제외). 출처와 기간은 `data/raw/SOURCES.md`에 있다.
- `scripts/download_raw.py`: 서울 열린데이터광장 파일 내려받기
- `scripts/build_area_scores.py`: 추정매출·점포로 DDP 주변 23개 상권 점포당 야간 매출을 계산한다(기획안 3-1 수치 재현). 시드 점포의 A는 가장 가까운 상권 값을 쓴다.
- `scripts/fetch_realtime.py`: `.env`에 키를 넣으면 실시간 도시데이터·따릉이·문화행사·지하철 도착정보를 `data/realtime/`에 저장한다.
- `.env.example`을 `.env`로 복사하고 키를 넣는다. `.env`는 커밋하지 않는다.

## 구조

```
app/main.py          라우트(화면 1~9)
app/services.py      점수 계산, 영수증 제출·승인·환불, 시소 사용, 단계 기록
app/payback.py       페이백 산식
app/models.py        SQLModel 테이블
app/db.py            SQLite(data/siso.db)
app/seed.py          행사·가상 제휴점 15곳·데모 이용자
app/providers/       citydata.py(실시간 혼잡도), ocr.py(데모 OCR, 실제 OCR로 교체 가능)
app/templates/       Jinja2 화면
app/static/          CSS
tests/               산식·업무 규칙·핵심 동선·대시보드 테스트
```

점포 이름과 좌표는 모두 시연용 가상 값이다. 실제 상호가 아니다.
