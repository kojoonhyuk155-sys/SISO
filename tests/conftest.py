import os

# 테스트는 실제 API를 부르지 않는다. load_dotenv는 이미 있는 환경변수를 덮어쓰지 않으므로 빈 값으로 막아 둔다.
for _k in ("SEOUL_API_KEY", "SEOUL_SUBWAY_API_KEY", "ADMIN_PIN"):
    os.environ[_k] = ""

# 시작 시소·모의 카드(시연 편의)는 기존 테스트에서 끈다. 켠 동작은 test_v8_ui_mall.test_welcome 에서 본다.
os.environ["SISO_START_SISO"] = "0"
os.environ["SISO_START_CARD"] = "0"
