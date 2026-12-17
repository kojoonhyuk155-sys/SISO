import os

# 테스트는 실제 API를 부르지 않는다. load_dotenv는 이미 있는 환경변수를 덮어쓰지 않으므로 빈 값으로 막아 둔다.
for _k in ("SEOUL_API_KEY", "SEOUL_SUBWAY_API_KEY", "ADMIN_PIN"):
    os.environ[_k] = ""
