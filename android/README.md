# SISO 안드로이드 앱 (고객 · 사장님 · 카운터)

노트북에서 켠 SISO 웹 서버 화면을 앱으로 감싼 WebView 앱 3개예요. 화면과 기능은 모두 웹 서버에서 나오고, 앱은 서버 주소 설정, 인증서 확인, 카메라·사진·위치 권한, 뒤로 가기 메뉴를 맡아요.

| 앱 | 이름 | 처음 여는 화면 | 화면 방향 |
|---|---|---|---|
| `SISO-customer-1.0.1.apk` | SISO | `/customer` (없으면 `/`) | 세로 |
| `SISO-owner-1.0.1.apk` | SISO 사장님 | `/owner` | 자유 |
| `SISO-counter-1.0.1.apk` | SISO 카운터 | `/counter` (없으면 `/owner/counter`) | 가로 고정, 전체 화면, 화면 꺼짐 방지 |

시소 페이와 카운터 결제는 모두 **시연용 모의 결제**예요. 실제 돈이 나가지 않아요.

## 설치

빌드된 APK는 `apk\` 폴더에 있어요.

**USB로 설치** (휴대폰에서 개발자 옵션 → USB 디버깅을 켠 뒤)

```powershell
$adb = "$env:ANDROID_HOME\platform-tools\adb.exe"
& $adb install -r apk\SISO-customer-1.0.1.apk
& $adb install -r apk\SISO-owner-1.0.1.apk
& $adb install -r apk\SISO-counter-1.0.1.apk
```

**파일로 설치**: APK를 휴대폰에 보내고(메신저·USB 복사 등) 파일을 누른 뒤, '알 수 없는 앱 설치'를 허용해요.

**QR로 설치 (1.0.1부터)**: 노트북 서버의 `/install` 페이지(운영 화면 '앱 설치 QR')에서 APK를 내려받아 설치해요. 설치한 뒤 같은 페이지의 '앱 열고 자동 설정'을 누르면 서버 주소가 저절로 들어가요.
- 링크 형식: `siso-customer://setup?server=10.237.59.21:8443` (사장님 `siso-owner://`, 카운터 `siso-counter://`).
- `server`는 `IP:포트` 또는 `localhost:포트`만 받아요. 다른 값은 무시해요.
- 이미 다른 주소가 저장돼 있으면 '이 서버로 바꿀까요?'를 한 번 물어요.
- 인증서는 링크로 미리 믿지 않아요. 첫 화면을 열 때 지문 확인 창에서 '믿기'를 눌러야 해요.
- 노트북 쪽: `scripts\copy_apks.py`로 `apk\`의 APK를 서버의 `data\apk\`로 복사해 둬요.

## 처음 실행

1. 노트북에서 서버를 켜요(HTTPS 8443). 노트북 IP는 PowerShell `ipconfig`의 IPv4 주소예요.
2. 앱을 열면 **서버 주소** 화면이 나와요. `10.237.59.21:8443`처럼 IP:포트를 넣어요(https가 기본).
   - `http://IP:8000`도 되지만, 카메라(QR·바코드 스캔)와 위치는 https에서만 돼요.
3. **노트북 인증서 확인** 창이 뜨면, 지문이 노트북 인증서와 같은지 보고 **'이 노트북 인증서 믿기'**를 눌러요.
   - 노트북에서 지문 보기: `python -c "from cryptography import x509; from cryptography.hazmat.primitives import hashes; c=x509.load_pem_x509_certificate(open('certs/siso.crt','rb').read()); print(':'.join('%02X'%b for b in c.fingerprint(hashes.SHA256())))"`
   - 인증서를 다시 만들면(IP가 바뀔 때 등) 지문이 바뀌어서 앱이 다시 물어봐요.
   - 설정한 서버 말고 다른 주소의 인증서 오류는 항상 막아요.
4. 앱 3개는 주소와 인증서를 따로 저장하니 각각 한 번씩 해 줘요.

**주소 바꾸기**: 앱 아이콘을 길게 누르고 '서버 주소 설정'을 누르거나, 첫 화면에서 뒤로 가기를 눌러 나오는 메뉴(새로고침 · 서버 주소 바꾸기 · 앱 나가기)를 써요.

**와이파이가 막힐 때 (USB로 시연)**: 휴대폰을 USB로 연결하고 `adb reverse tcp:8443 tcp:8443`을 실행한 뒤, 앱 주소를 `localhost:8443`으로 넣어요. 끝나면 `adb reverse --remove-all`.

**연결이 안 되면**: 같은 와이파이(핫스팟)인지, 노트북 서버가 켜져 있는지, 노트북 방화벽(McAfee 등)이 python 또는 8000·8443 포트를 허용하는지 확인해요.

## 다시 빌드

필요한 것: JDK 17, Android SDK(platform 35, build-tools 35.0.0). `local.properties`에 `sdk.dir`을 적어요(git에는 안 올라가요).

```powershell
$env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-17.0.20.101-hotspot"
.\gradlew.bat collectApks
```

`collectApks`가 세 앱의 debug APK를 만들고 `apk\SISO-<역할>-<버전>.apk`로 복사해요. 폴더 경로에 한글이 있어 빌드 출력은 `%USERPROFILE%\.gradle\siso-android-builds\` 아래에 만들어져요.

Android Studio에서는 이 폴더를 열고, Build Variants에서 `customerDebug` / `ownerDebug` / `counterDebug`를 골라 실행하면 돼요.

## 구조

- `app/build.gradle.kts`: 앱 3개(flavor)의 이름, 아이콘 색, 시작 주소, 화면 방향
- `Server.kt`: 서버 주소 저장, 인증서 지문(SHA-256) 고정과 확인 창
- `SetupActivity.kt`: 서버 주소 입력과 연결 테스트
- `MainActivity.kt`: WebView(권한, 파일 선택, 위치, 링크, 알림창, 오류 화면, 뒤로 가기 메뉴, 카운터 전체 화면)
- 앱 밖으로 나가는 링크(따릉이, 문화포털, 전화 등)는 휴대폰 브라우저나 앱으로 열려요.
- 앱의 User-Agent 끝에 `SISOApp/1.0 (customer|owner|counter)`가 붙어요.
