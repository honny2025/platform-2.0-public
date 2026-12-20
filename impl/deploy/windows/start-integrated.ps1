# 一键启动融合平台（契约第 5 节的 start-integrated.ps1）
# 顺序：设备面（可选，-WithDevicePlane）→ 控制面（PG/Redis + 后端 8010 + worker + 前端 3000）→ 健康检查
#
# 用法：
#   powershell -File impl\deploy\windows\start-integrated.ps1
#   powershell -File impl\deploy\windows\start-integrated.ps1 -WithDevicePlane -Token <共享令牌>
# 状态：未实跑（宿主无运行中的 PostgreSQL/Redis、真实队列与手机节点），仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [switch]$WithDevicePlane,
  [string]$Token = "",
  [switch]$AllowDefaultToken,
  [switch]$SkipDocker,
  [switch]$NoWorker,
  [switch]$NoFrontend,
  [string]$DbPassword = "",
  [string]$ApiKey = ""
)

$ErrorActionPreference = "Stop"

if ($WithDevicePlane) {
  Write-Host "== 启动设备面（HTTP 8000 + UDP 37020）=="
  $dp = @{ ProjectRoot = $ProjectRoot }
  if ($Token) { $dp["Token"] = $Token }
  if ($AllowDefaultToken) { $dp["AllowDefaultToken"] = $true }
  & (Join-Path $PSScriptRoot "start-device-plane.ps1") @dp
}

Write-Host "== 启动控制面（后端 8010 / 前端 3000 / PG 5433 / Redis 6380）=="
$cp = @{ ProjectRoot = $ProjectRoot }
if ($SkipDocker) { $cp["SkipDocker"] = $true }
if ($NoWorker) { $cp["NoWorker"] = $true }
if ($NoFrontend) { $cp["NoFrontend"] = $true }
if ($DbPassword) { $cp["DbPassword"] = $DbPassword }
if ($ApiKey) { $cp["ApiKey"] = $ApiKey }
& (Join-Path $PSScriptRoot "start-control-plane.ps1") @cp

Write-Host ""
Write-Host "== 健康检查 =="
& (Join-Path $PSScriptRoot "health-check.ps1") -ProjectRoot $ProjectRoot
$code = $LASTEXITCODE
Write-Host ""
Write-Host "浏览器打开 http://127.0.0.1:3000 ；停止：powershell -File impl\deploy\windows\stop-integrated.ps1"
exit $code
