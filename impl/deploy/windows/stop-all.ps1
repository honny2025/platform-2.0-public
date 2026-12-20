# 停止融合平台本机进程（按 impl\deploy\.run\*.pid），可选停掉 compose 里的 PG/Redis
#
# 用法：
#   powershell -File impl\deploy\windows\stop-all.ps1
#   powershell -File impl\deploy\windows\stop-all.ps1 -KeepDocker
# 状态：未实跑，仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [switch]$KeepDocker
)

$ErrorActionPreference = "Continue"
$runDir = Join-Path $ProjectRoot "impl\deploy\.run"
$names = @("frontend", "worker", "backend", "device-plane")

foreach ($name in $names) {
  $pidFile = Join-Path $runDir ($name + ".pid")
  if (-not (Test-Path $pidFile)) { continue }
  $text = Get-Content -Path $pidFile -Raw -ErrorAction SilentlyContinue
  if (-not $text) { continue }
  $target = 0
  if (-not [int]::TryParse($text.Trim(), [ref]$target)) { continue }
  $proc = Get-Process -Id $target -ErrorAction SilentlyContinue
  if ($proc) {
    Write-Host ("停止 " + $name + " PID=" + $target)
    Stop-Process -Id $target -Force -ErrorAction SilentlyContinue
  } else {
    Write-Host ($name + " 已经不在运行")
  }
  Set-Content -Path $pidFile -Value ""
}

if (-not $KeepDocker) {
  $compose = Join-Path $ProjectRoot "impl\control-plane\docker-compose.yml"
  if (Test-Path $compose) {
    Write-Host "停止 PostgreSQL / Redis 容器（保留数据卷）"
    if (-not $env:POSTGRES_PASSWORD) { $env:POSTGRES_PASSWORD = "unused-for-stop" }
    docker compose -f $compose stop postgres redis
  }
}
Write-Host "完成。数据卷未删除；如需彻底清理请手工执行 docker compose down。"
