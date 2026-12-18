# 발표 노트북: 공개 서버(https://siso-demo.onrender.com) 운영 화면을 '운영자'로 열기
#   앱·공유 링크와 같은 데이터에서 시소 넣기·승인 모두·행사 종료 같은 운영 조작을 할 수 있어요.
#   키는 이 폴더 .env 의 비밀 값(OPS_KEY 또는 SEOUL_API_KEY 등)으로 만들고, 저장소에는 두지 않아요.
param([string]$Base = 'https://siso-demo.onrender.com', [switch]$Print)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $Root '.env'
function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
if (-not (Test-Path $envFile)) { Say "  .env 가 없어요: $envFile" Red; exit 1 }
$vals = @{}
Get-Content $envFile -Encoding UTF8 | ForEach-Object {
  if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $vals[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'") }
}
$cands = @()
if ($vals['OPS_KEY']) { $cands += $vals['OPS_KEY'] }
foreach ($n in 'SEOUL_API_KEY', 'TMAP_APP_KEY', 'SEOUL_SUBWAY_API_KEY') {
  $v = $vals[$n]
  if ($v -and $v.Length -ge 8) {
    $h = New-Object System.Security.Cryptography.HMACSHA256 (, [Text.Encoding]::UTF8.GetBytes($v))
    $b = $h.ComputeHash([Text.Encoding]::UTF8.GetBytes('siso-ops-v1'))
    $cands += ((-join ($b | ForEach-Object { $_.ToString('x2') })).Substring(0, 24))
  }
}
if (-not $cands.Count) { Say '  .env 에 OPS_KEY · SEOUL_API_KEY · TMAP_APP_KEY 가 없어요.' Red; exit 1 }
Say ''; Say '  공개 서버 깨우는 중(쉬고 있었다면 30~60초)...' Cyan
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$key = $null
foreach ($k in $cands) {
  try {
    $r = Invoke-RestMethod -Uri "$Base/ops/key/check?k=$k" -TimeoutSec 90 -UseBasicParsing
    if ($r.ok) { $key = $k; break }
  } catch { Say "  연결 확인 실패: $($_.Exception.Message)" Yellow }
}
if (-not $key) {
  Say '  공개 서버가 이 노트북 키를 받지 않았어요(Render 의 키가 .env 와 다름).' Red
  Say '  Render > siso-demo > Environment 에 OPS_KEY 를 넣고, 이 .env 에도 같은 OPS_KEY 를 넣어 주세요.' Yellow
  exit 1
}
Start-Process "$Base/ops/key?k=$key"
if ($Print) { Start-Sleep -Seconds 2; Start-Process "$Base/ops/print" }
Say '  공개 서버 운영 화면(운영자)을 열었어요. 앱·공유 링크와 같은 데이터예요.' Green
exit 0
