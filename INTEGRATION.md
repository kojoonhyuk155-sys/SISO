# SISO_Integrated

> **팀 안에서만 쓰세요.** 이 폴더에는 API 키(`.env`)와 HTTPS 인증서·개인키(`certs/`), 체험 데이터 DB가 들어 있어요. 공개 GitHub, 단체 공개방, 누구나 열 수 있는 클라우드 링크에 올리지 마세요. 생활인구 원자료(`data/raw`)는 재배포 금지 자료라 팀 밖으로 보내면 안 돼요.

## 실행

SISO_Integrated 폴더에서 PowerShell로 실행한다. 통합 검증에 사용한 Python 버전은 3.14.3이고, 3.12에서도 테스트 66개가 통과한다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

현재 PC에 만들어 둔 가상환경을 사용할 경우 마지막 명령부터 실행한다. 브라우저에서 [이용자 홈](http://127.0.0.1:8000), [사장님용](http://127.0.0.1:8000/owner), [SISO 운영(노트북 전용)](http://127.0.0.1:8000/ops)을 열 수 있다. 휴대폰 시연은 [기존 README](README.md)의 HTTPS 절차를 따른다.

FastAPI가 Jinja2와 정적 CSS를 직접 제공하므로 프런트엔드 번들 빌드가 필요 없다. Jinja 템플릿 컴파일과 기존 테스트는 아래 명령으로 확인한다.

```powershell
.\.venv\Scripts\python.exe -c "from app.main import templates; [templates.env.get_template(name) for name in templates.env.list_templates()]"
.\.venv\Scripts\python.exe -m pytest -q
```

## 검증 결과

- Jinja 템플릿 25개 컴파일 및 기존 테스트 63개 통과. 테스트 실행 중 Starlette의 테스트 클라이언트 사용 중단 예정 경고가 한 건 표시됐다.
- Chrome 390px·1440px에서 주요 화면 11개의 가로 넘침을 검사하고 TMAP 렌더링, 유형·거리 필터와 목록 전환, QR 이미지 해독, 예약, 영수증 제출·점주 승인·시소 사용을 확인했다. 브라우저 검증은 복제한 임시 DB에서 진행했다.
- 휴대폰 실기기의 카메라·GPS는 이번 검증 범위에 포함되지 않았다.

## 분석 및 화면 대응

| 프로젝트 | 기술 스택과 주요 구조 |
| --- | --- |
| Original (`SISO_MVP`) | FastAPI·Jinja2·SQLModel·SQLite. `app/`에 라우트·서비스·외부 API·템플릿·CSS·지도 어댑터, `data/`에 DB와 자료, `scripts/`에 데이터 처리, `tests/`에 회귀 테스트가 있다. |
| `SISO_Flask_v5_2` | Flask·React·TypeScript·Vite·Tailwind. `backend/`에 시연용 API와 데이터, `frontend/src/`에 화면·아이콘, `frontend/public/`에 이미지, `static/`에 빌드된 CSS·JS가 있다. |

| V5.2 화면 | 연결한 Original 동선 |
| --- | --- |
| 홈·지도·매장 | `/`의 행사·잔액·빠른 메뉴, `/map` → `/#now`의 실제 지도와 제휴점 필터, `/store/{id}`의 매장 상세·예약·리뷰 |
| QR·영수증·적립 | `/verify`, `/receipt`의 업로드·확인·점주 승인·결과 조회 |
| 월렛·결제 | `/wallet`의 잔액·원장·제휴점 할인권·교통 모의 결제 |
| 야경명소·예약·마이 | `/app/spots`와 명소 상세·방문 인증, 매장 상세 안의 예약, `/app/me`의 활동·예약 내역 |
| 사장님·운영 | `/owner`의 점포별 수요·'우리 동네 수요' 지도·예약·승인·정산, `/ops`(노트북 전용)의 시연 조작·성과·정산·규칙·부정 방지·점포 점수 |

## 변경 파일

| 디렉터리 | 파일 |
| --- | --- |
| `app/templates/` | `base.html`, `home.html`, `store.html`, `verify.html`, `receipt.html`, `receipt_confirm.html`, `receipt_result.html`, `wallet.html`, `spots.html`, `spot.html`, `me.html`, `owner.html`, `ops.html`, `_ops_tabs.html` |
| `app/templates/components/` | `_shell.html`, `_icons.html`, `_verification.html` |
| `tests/` | `test_integrated_ui.py` (아래 탭·휴대폰 전환 버튼·마이 링크) |
| `app/static/css/` | `v52.css`, `explore.css`, `verification.css`, `dashboards.css` |
| `app/static/images/` | `siso-night.webp`, `siso-view.webp` |
| 프로젝트 루트 | `INTEGRATION.md` |

## 유지된 기능과 미적용 항목

- Original의 Python 라우트·서비스·인증·페이백 계산 및 정산·DB·데이터 처리 스크립트·지도 어댑터를 그대로 사용한다. 최초 복제 DB는 Original과 SHA-256이 일치한다.
- TMAP 벡터·래스터와 Leaflet 대체 경로, 실시간 데이터 제공자와 기존 대체 데이터 경로를 유지했다. 지도 위 매장·따릉이·지하철 정보와 운영 상권 레이어도 기존 연결을 사용한다.
- V5.2의 약도, 가상 매장 데이터·매장 사진, 모의 인증/승인, 시연 계좌·복합 결제는 대응하는 Original 데이터나 기능이 없어 미적용했다. V5.2의 홈·야경 배경 이미지는 장식용으로 적용했다.
- 예약은 Original처럼 매장 상세에서 처리한다. 새 예약 페이지, 주변 매장 텍스트 검색, 운영 조회 기간 기능은 추가하지 않았다. 팀 사용용 원본 데이터, 체험 DB, `.env`(API 키), `certs/`(이 노트북 IP용 인증서)가 들어 있다. Git 이력과 재생성 가능한 캐시는 넣지 않았다.

## 2026-12-16 보완

- 아래 탭을 '홈·이벤트·인증·월렛·마이'로 바꿨다. 지도 탭 자리에 이벤트(`/app/events`)를 넣었고, 지도는 홈과 '혜택 지도' 바로가기, `/map` → `/#now`로 그대로 간다. 점포 상세에서는 홈 탭이 선택된다.
- 휴대폰 너비(768px 미만)의 이용자 화면에서는 헤더의 '고객 앱·사장님·운영' 전환 버튼을 숨긴다. '운영' 버튼은 노트북(localhost)에서 열었을 때만 보인다. 휴대폰에서는 '마이' 화면 맨 아래 '사장님 화면' 링크로 간다. `/ops`는 그대로 노트북에서만 열린다.
- `.env`와 `certs/`(192.168.219.103, localhost용)를 넣었다. IP가 바뀌면 `scripts/make_cert.py`로 다시 만든다.

## 12/16 운영자 대시보드 정리

- 운영자 대시보드(`/admin`, `admin.html`)를 없앴다.
- 상권 야간 수요 지도는 사장님 화면 '우리 동네 수요'로 옮겼다. 내 가게를 가운데 두고 확대 15에서 시작한다. 다른 제휴점은 공개 정보(이름·골목·지금 페이백률)만 보인다(`/owner/layers/live.json`).
- 성과 지표·재원·예산·정산·단계별 전환·규칙·부정 방지·점포별 A·B·C·S는 `/ops`(노트북 전용)의 탭으로 옮겼다(`_ops_tabs.html`). 화면 제목은 'SISO 운영 (노트북 전용)'.
- 예전 `/admin` 주소는 노트북이면 `/ops?tab=perf`, 그 밖이면 `/owner`로 넘어간다. 예전 `/admin/*` 조작(규칙·예산·수수료·혼잡도·행사·초기화)은 노트북에서만 되고 결과는 `/ops`로 돌아온다.
