# 시연장에서: 지금 주소·네트워크 확인 → 서버가 꺼져 있으면 켜기 → 휴대폰에서 열 주소 크게 보여 주기 → QR 인쇄 화면
# SISO_시연_시작.bat 이 부른다.
#   기본값      : 이 폴더 서버가 이미 켜져 있으면 그대로 두고 상태만 보여 줘요. 꺼져 있으면 켜요.
#   -Restart    : 이 폴더 서버(uvicorn app.main)를 껐다 켜요.
#   -NewCert    : 인증서를 백업하고 다시 만들어요(휴대폰 앱마다 '믿기'를 다시 눌러야 해요).
#   -Stop       : 이 폴더 서버만 꺼요 (SISO_서버_끄기.bat).
#   시험용      : -HttpPort 8003 -HttpsPort 8445 -CertDir 폴더 -NoBrowser
param(
    [int]$HttpPort = 8000,
    [int]$HttpsPort = 8443,
    [string]$CertDir = "",
    [switch]$NoBrowser,
    [switch]$Restart,
    [switch]$NewCert,
    [switch]$Stop
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not $CertDir) { $CertDir = Join-Path $Root "certs" }
$CertDir = [IO.Path]::GetFullPath($CertDir)
$Hotspot = "192.168.137.1"   # 윈도우 '모바일 핫스팟'을 켜면 노트북이 쓰는 주소

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
function Fail($text) { Say ""; Say "  !! $text" Red; Say ""; exit 1 }

# ---------- 이 폴더의 서버(uvicorn app.main) 찾기·끄기 ----------
function Get-Proc($id) { Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction SilentlyContinue }
function Test-Ours($p) {
    # 가상환경 python 은 진짜 python 을 자식으로 띄운다. 자신이나 부모가 이 폴더 .venv 의 python 이면 우리 서버.
    if (-not $p -or $p.CommandLine -notmatch "uvicorn" -or $p.CommandLine -notmatch "app\.main:app") { return $false }
    foreach ($q in @($p, (Get-Proc $p.ParentProcessId))) {
        if ($q -and $q.ExecutablePath -and $q.ExecutablePath.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}
# 포트 상태: "free" / "ours" / "다른 프로그램 이름"
function Get-PortState([int]$port) {
    $ids = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object OwningProcess | Select-Object -Unique)
    if (-not $ids.Count) { return "free" }
    foreach ($id in $ids) {
        $p = Get-Proc $id
        if (-not (Test-Ours $p)) { if ($p) { return "$($p.Name) (PID $id)" } else { return "PID $id" } }
    }
    return "ours"
}
function Stop-OurServer([int]$port) {
    $state = Get-PortState $port
    if ($state -eq "free") { return }
    if ($state -ne "ours") { Fail "포트 $port 를 다른 프로그램이 쓰고 있어요: $state. 끄지 않고 멈췄어요." }
    foreach ($id in (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object OwningProcess | Select-Object -Unique)) {
        $p = Get-Proc $id
        $parent = Get-Proc $p.ParentProcessId
        Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        if ($parent -and (Test-Ours $parent)) { Stop-Process -Id $parent.ProcessId -Force -ErrorAction SilentlyContinue }
        Say "     포트 $port 서버를 껐어요 (PID $id)"
    }
    for ($i = 0; $i -lt 20 -and (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 250 }
}

if ($Stop) {
    Say ""; Say "  SISO 서버 끄기 ($HttpPort, $HttpsPort)" Cyan
    Stop-OurServer $HttpPort; Stop-OurServer $HttpsPort
    Say "  다 껐어요." Green; Say ""
    exit 0
}

if (-not (Test-Path $Py)) { Fail "가상환경(.venv)이 없어요. 처음_실행하기.md 의 설치 순서를 먼저 해 주세요." }

# ---------- 1. 지금 주소·네트워크 ----------
$skip = "vEthernet|VirtualBox|VMware|Hyper-V|WSL|Loopback|Bluetooth|Npcap|Tailscale|ZeroTier"
$addrs = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notmatch "^(127\.|169\.254\.)" -and $_.InterfaceAlias -notmatch $skip })
$ips = @($addrs | ForEach-Object IPAddress | Select-Object -Unique)
# 대표 주소: 인터넷으로 나가는 쪽 어댑터(운영 화면 QR 도 이 주소를 써요)
$route = Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
$main = $null
if ($route) { $main = ($addrs | Where-Object InterfaceIndex -eq $route.InterfaceIndex | Select-Object -First 1).IPAddress }
if (-not $main -and $ips.Count) { $main = $ips[0] }

$ssid = $null
try {
    $line = (netsh wlan show interfaces) | Where-Object { $_ -match "^\s*SSID\s*:" } | Select-Object -First 1
    if ($line) { $ssid = ($line -split ":", 2)[1].Trim() }
} catch {}
$profiles = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceAlias -notmatch $skip })

Say ""; Say "  SISO 시연 시작" Cyan; Say ""
Say "  1) 지금 노트북 주소"
if (-not $ips.Count) { Say "     (와이파이·랜·핫스팟 주소가 없어요. 이 노트북에서만 열려요)" Yellow }
foreach ($a in $addrs) {
    $mark = if ($a.IPAddress -eq $main) { "  ← 대표" } elseif ($a.IPAddress -eq $Hotspot) { "  ← 모바일 핫스팟" } else { "" }
    Say ("     {0,-16} {1}{2}" -f $a.IPAddress, $a.InterfaceAlias, $mark)
}
Say ("     와이파이 이름: " + $(if ($ssid) { $ssid } else { "(와이파이 연결 안 됨)" }))
$public = $false
foreach ($p in $profiles) {
    $cat = switch ("$($p.NetworkCategory)") { "Public" { "공용" } "Private" { "개인" } "DomainAuthenticated" { "회사" } default { "$($p.NetworkCategory)" } }
    $color = if ("$($p.NetworkCategory)" -eq "Public") { $public = $true; "Yellow" } else { "Gray" }
    Say "     네트워크 종류: $($p.InterfaceAlias) ($($p.Name)) = $cat" $color
}
if ($public) {
    Say "     → '공용'이면 휴대폰이 노트북에 못 붙을 수 있어요." Yellow
    Say "       설정 > 네트워크 및 인터넷 > Wi-Fi > 연결된 와이파이 > '개인 네트워크'로 바꿔 주세요." Yellow
}

# ---------- 2. 인증서 ----------
Say ""; Say "  2) 인증서"
$crt = Join-Path $CertDir "siso.crt"; $key = Join-Path $CertDir "siso.key"
$remade = $false
if ($NewCert -or -not ((Test-Path $crt) -and (Test-Path $key))) {
    $have = @()
    if (Test-Path $crt) {
        $have = @(& $Py scripts\make_cert.py --dir $CertDir --show | Where-Object { $_ })
        $bk = Join-Path $Root ("data\backup_certs_" + (Get-Date -Format yyyyMMdd_HHmmss))
        New-Item -ItemType Directory -Force $bk | Out-Null
        Copy-Item (Join-Path $CertDir "*") $bk
        Say "     예전 인증서 백업: $bk"
    }
    $all = @($have + $ips + $Hotspot | Where-Object { $_ -and $_ -ne "127.0.0.1" } | Select-Object -Unique)
    & $Py scripts\make_cert.py --dir $CertDir @all | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "인증서를 만들지 못했어요." }
    $remade = $true
    Say "     인증서를 새로 만들었어요." Yellow
} else {
    Say "     지금 인증서를 그대로 써요. 휴대폰 앱은 '믿기'를 다시 안 물어요." Green
    $have = @(& $Py scripts\make_cert.py --dir $CertDir --show | Where-Object { $_ })
    $notIn = @($ips | Where-Object { $have -notcontains $_ })
    if ($notIn.Count) { Say "     (인증서에 없는 주소: $($notIn -join ', ') - 앱은 괜찮고, 휴대폰 브라우저는 경고에서 '계속'을 누르면 돼요)" }
}

# ---------- 3. 서버 ----------
Say ""; Say "  3) 서버 ($HttpPort, $HttpsPort)"
if ($Restart) { Stop-OurServer $HttpPort; Stop-OurServer $HttpsPort }
elseif ($remade) { Stop-OurServer $HttpsPort }   # 새 인증서는 https 를 새로 켜야 적용돼요
$logs = Join-Path $Root "logs"; New-Item -ItemType Directory -Force $logs | Out-Null
$env:SISO_HTTP_PORT = "$HttpPort"; $env:SISO_HTTPS_PORT = "$HttpsPort"   # 설치 페이지가 http·https 포트 짝을 알게
$common = @("-m", "uvicorn", "app.main:app", "--host", "0.0.0.0")
$jobs = @(
    @{ Port = $HttpPort; Args = @("--port", "$HttpPort") },
    @{ Port = $HttpsPort; Args = @("--port", "$HttpsPort", "--ssl-keyfile", "`"$key`"", "--ssl-certfile", "`"$crt`"") }
)
foreach ($j in $jobs) {
    $state = Get-PortState $j.Port
    if ($state -eq "ours") { Say "     $($j.Port): 이미 켜져 있어요. 그대로 둬요." Green; continue }
    if ($state -ne "free") { Fail "포트 $($j.Port) 를 다른 프로그램이 쓰고 있어요: $state. 끄지 않고 멈췄어요." }
    $p = Start-Process $Py -ArgumentList ($common + $j.Args) -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$logs\server_$($j.Port).out.log" -RedirectStandardError "$logs\server_$($j.Port).log"
    Say "     $($j.Port): 켰어요 (PID $($p.Id), 로그 logs\server_$($j.Port).log)" Yellow
}

# ---------- 4. 열리는지 확인 ----------
Say ""; Say "  4) 열리는지 확인"
function Wait-Ok($url) {
    $code = "000"
    for ($i = 0; $i -lt 40; $i++) {
        $code = & curl.exe -sk -o NUL -w "%{http_code}" --max-time 3 $url 2>$null
        if ($code -eq "200") { return "200" }
        Start-Sleep -Milliseconds 500
    }
    return $code
}
$urls = @("http://localhost:$HttpPort/customer", "https://localhost:$HttpsPort/install")
if ($main) { $urls += "http://${main}:$HttpPort/install" }
$ok = $true
foreach ($u in $urls) {
    $c = Wait-Ok $u
    if ($c -eq "200") { Say "     OK   $u" Green } else { Say "     실패 $u ($c) - logs\ 를 봐 주세요." Red; $ok = $false }
}

# ---------- 5. 크게 보여 주기 ----------
$ipShow = if ($main) { $main } else { "localhost" }
$bar = "  " + ("=" * 66)
Say ""; Say $bar Cyan; Say ""
Say "     휴대폰 크롬에서 먼저 열어 보기 (열리면 와이파이 OK)" White
Say "       http://${ipShow}:$HttpPort/install" Yellow
Say ""
Say "     앱 주소 (고객)            https://${ipShow}:$HttpsPort/customer" White
Say "     사장님 /owner   카운터 /counter" Gray
if ($remade) {
    Say ""
    Say "     인증서를 새로 만들었어요 → 휴대폰 앱에서 '믿기'를 한 번 더 눌러 주세요" Magenta
}
Say ""
Say "     휴대폰에서 안 열리면" White
Say "       1. 와이파이를 '개인 네트워크'로, McAfee 방화벽에서 python 허용" Gray
Say "       2. 그래도 안 되면 노트북 '모바일 핫스팟'을 켜고 휴대폰을 붙이기 (노트북 $Hotspot)" Gray
Say "       3. 아니면 USB 로 연결 (adb reverse tcp:$HttpsPort tcp:$HttpsPort)" Gray
Say ""; Say $bar Cyan; Say ""
if (-not $ok) { exit 1 }

# ---------- 6. QR 인쇄 화면 ----------
if (-not $NoBrowser) {
    # 12/18 v5: 앱(1.0.4)과 공유 링크는 공개 서버를 쓰므로, 운영 화면도 공개 서버를 운영자로 연다(같은 데이터).
    # 인터넷이 안 되면 이 노트북 운영 화면(/ops/print)을 연다.
    & (Join-Path $PSScriptRoot "open_ops_public.ps1") -Print
    if ($LASTEXITCODE -ne 0) { Say "     공개 서버 운영 화면을 못 열어서 노트북 운영 화면을 열어요." Yellow; Start-Process "http://localhost:$HttpPort/ops/print" }
}
