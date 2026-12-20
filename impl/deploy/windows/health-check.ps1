# 健康检查（契约第 5 节的 health-check.ps1）：后端 8010 / 前端 3000 / 设备面 8000 / PG 5433 / Redis 6380
# 只读探测，不启动任何进程；共享令牌只从 .env.edge 或环境变量读取，绝不打印。
# 状态：未实跑（宿主没有运行中的服务），仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [int]$BackendPort = 8010,
  [int]$FrontendPort = 3000,
  [int]$DevicePort = 8000,
  [int]$PostgresPort = 5433,
  [int]$RedisPort = 6380,
  [switch]$RequireDevicePlane,
  [switch]$RequireDatabase
)

$ErrorActionPreference = "Continue"
$failed = 0

function Test-Http([string]$Name, [string]$Url, [hashtable]$Headers) {
  try {
    $resp = Invoke-WebRequest -Uri $Url -Headers $Headers -UseBasicParsing -TimeoutSec 5
    if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) {
      Write-Host ("PASS  " + $Name + "  " + $Url + "  HTTP " + $resp.StatusCode)
      return $true
    }
    Write-Host ("FAIL  " + $Name + "  " + $Url + "  HTTP " + $resp.StatusCode)
    return $false
  } catch {
    Write-Host ("FAIL  " + $Name + "  " + $Url + "  " + $_.Exception.Message)
    return $false
  }
}

function Test-Tcp([string]$Name, [string]$HostName, [int]$Port) {
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $async = $client.BeginConnect($HostName, $Port, $null, $null)
    if ($async.AsyncWaitHandle.WaitOne(1500) -and $client.Connected) {
      Write-Host ("PASS  " + $Name + "  " + $HostName + ":" + $Port)
      return $true
    }
    Write-Host ("FAIL  " + $Name + "  " + $HostName + ":" + $Port + "  连接超时")
    return $false
  } catch {
    Write-Host ("FAIL  " + $Name + "  " + $HostName + ":" + $Port + "  " + $_.Exception.Message)
    return $false
  } finally {
    $client.Close()
  }
}

function Read-EnvFile([string]$Path) {
  $map = @{}
  if (-not (Test-Path $Path)) { return $map }
  foreach ($line in Get-Content -Path $Path) {
    $text = $line.Trim()
    if (-not $text -or $text.StartsWith("#")) { continue }
    $index = $text.IndexOf("=")
    if ($index -lt 1) { continue }
    $map[$text.Substring(0, $index).Trim()] = $text.Substring($index + 1).Trim()
  }
  return $map
}

# 1) 控制面后端：契约 3.6 的 /api/v1/system/health 免鉴权
if (-not (Test-Http "控制面后端" ("http://127.0.0.1:" + $BackendPort + "/api/v1/system/health") @{})) { $failed++ }

# 2) 前端
if (-not (Test-Http "控制面前端" ("http://127.0.0.1:" + $FrontendPort + "/") @{})) { $failed++ }

# 3) 设备面：带共享令牌（只读，不打印）
$edgeVars = Read-EnvFile (Join-Path $ProjectRoot "impl\device-plane\server-rust\.env.edge")
$token = ""
if ($edgeVars.ContainsKey("EDGE_SERVER__TOKEN")) { $token = $edgeVars["EDGE_SERVER__TOKEN"] }
if (-not $token) { $token = $env:EDGE_SERVER__TOKEN }
$headers = @{}
if ($token) { $headers["X-Auth-Token"] = $token }
$deviceOk = Test-Http "设备面" ("http://127.0.0.1:" + $DevicePort + "/api/v1/system/health") $headers
if (-not $deviceOk) {
  if ($RequireDevicePlane) { $failed++ } else { Write-Host "SKIP  设备面未启动（只有用手机集群时才需要；加 -RequireDevicePlane 可作为必检项）" }
}

# 4) 数据库与队列
$pgOk = Test-Tcp "PostgreSQL" "127.0.0.1" $PostgresPort
$redisOk = Test-Tcp "Redis" "127.0.0.1" $RedisPort
if ($RequireDatabase) {
  if (-not $pgOk) { $failed++ }
  if (-not $redisOk) { $failed++ }
} elseif (-not $pgOk -or -not $redisOk) {
  Write-Host "SKIP  PostgreSQL / Redis 未监听（用 -SkipDocker 启动时由外部提供；加 -RequireDatabase 可作为必检项）"
}

Write-Host ""
if ($failed -gt 0) {
  Write-Host ("健康检查未通过，失败项 " + $failed)
  exit 1
}
Write-Host "健康检查通过"
exit 0
