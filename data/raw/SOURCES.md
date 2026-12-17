# 원자료 출처

모두 2026-12-15에 내려받았다. 받은 파일은 원본 그대로 `data/raw/<데이터셋ID>/`에 있다(zip은 같은 폴더에 압축만 풀어 둠).
다시 받으려면 `scripts/download_raw.py`를 쓴다.

| 데이터셋 | ID | 출처 | 원본 URL | 내려받은 파일 | 기간·범위 |
|---|---|---|---|---|---|
| 서울시 상권분석서비스(추정매출-상권) | OA-15572 | 서울 열린데이터광장 | https://data.seoul.go.kr/dataList/OA-15572/S/1/datasetView.do | 서울시 상권분석서비스(추정매출-상권)_2025년.zip (포털 수정일 2026.05.18) | 2025년 1~4분기 |
| 〃 | OA-15572 | 서울 열린데이터광장 | 〃 | 서울시 상권분석서비스(추정매출-상권)_2024년.zip (포털 수정일 2025.03.14) | 2024년 1~4분기 |
| 서울시 상권분석서비스(점포-상권) | OA-15577 | 서울 열린데이터광장 | https://data.seoul.go.kr/dataList/OA-15577/S/1/datasetView.do | 서울시 상권분석서비스(점포-상권)_2025년.zip (포털 수정일 2026.05.21) | 2025년 1~4분기 |
| 서울시 상권분석서비스(영역-상권) | OA-15560 | 서울 열린데이터광장 | https://data.seoul.go.kr/dataList/OA-15560/S/1/datasetView.do | 서울시 상권분석서비스(영역-상권).zip (SHP, 좌표계 Korea 2000 중부원점 TM, 포털 수정일 2023.10.23) | 상권 경계·중심점 |
| 서울시 야경명소 정보 | OA-22579 | 서울 열린데이터광장 | https://data.seoul.go.kr/dataList/OA-22579/S/1/datasetView.do | 서울시 야경명소 정보.csv (시트 'CSV 내려받기', 전체) | 51곳, 최종 수정 2026-03-16 |
| 서울시 문화행사 정보 | OA-15486 | 서울 열린데이터광장 | https://data.seoul.go.kr/dataList/OA-15486/S/1/datasetView.do | 서울시 문화행사 정보.csv (시트 'CSV 내려받기', 전체) | 19,867건, 시작일 2021-12-15~2027-02-12 (DDP 개최 369건). 원본은 CP949이며 깨진 바이트가 1곳 있음 |
| [내국인] 서울 생활인구(250m 격자) | OA-22784 | 서울특별시·KT, 서울시 통신데이터 (서울 열린데이터광장 제공) | https://data.seoul.go.kr/dataList/OA-22784/S/1/datasetView.do | 250_LOCAL_RESD_202611.zip | 2026년 11월 1개월 |

## 파생 자료

- `data/derived/area_scores_2025.csv`, `area_summary_2025.txt`: `scripts/build_area_scores.py`가 OA-15572·OA-15577·OA-15560으로 계산한 DDP 주변 23개 상권의 2025년 외식 10업종 야간(17~24시) 매출, 유사업종 점포 수(4개 분기 평균), 점포당 매출, 백분위(A), 상권 중심 좌표.

## 인증키가 필요한 API (아직 받지 않음)

`.env`에 키를 넣고 `scripts/fetch_realtime.py`를 실행하면 `data/realtime/`에 저장된다.

| 데이터 | ID | 출처 | 필요한 키 |
|---|---|---|---|
| 서울시 실시간 도시데이터 | OA-21285 | 서울 열린데이터광장 | SEOUL_API_KEY |
| 서울시 공공자전거(따릉이) 실시간 대여정보 | OA-15493 | 서울 열린데이터광장 | SEOUL_API_KEY |
| 서울시 문화행사 정보 API | OA-15486 | 서울 열린데이터광장 | SEOUL_API_KEY |
| 서울시 지하철 실시간 도착정보 | OA-12764 | 서울 열린데이터광장 | SEOUL_SUBWAY_API_KEY (실시간 지하철 인증키 별도) |
