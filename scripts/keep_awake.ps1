# 시연 URL(무료 Render 서버)이 잠들지 않게 10분마다 /healthz 를 연다. 창을 닫으면 멈춘다.
param([string]$Url = "https://siso-demo.onrender.com/healthz", [int]$Minutes = 10)
$ErrorActionPreference = "Continue"
Write-Host "시연 URL 깨우기: $Url  ($Minutes 분마다, 창을 닫으면 멈춰요)"
while ($true) {
    $t = Get-Date -Format "MM-dd HH:mm:ss"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 120
        Write-Host ("{0}  {1}  {2:N1}초" -f $t, $r.StatusCode, $sw.Elapsed.TotalSeconds)
    } catch {
        Write-Host ("{0}  실패  {1:N1}초  {2}" -f $t, $sw.Elapsed.TotalSeconds, $_.Exception.Message) -ForegroundColor Yellow
    }
    Start-Sleep -Seconds ($Minutes * 60)
}