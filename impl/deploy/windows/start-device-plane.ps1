# 启动设备面（edge-cluster-server，HTTP 8000 + UDP 37020）
#
# 用法：
#   powershell -File impl\deploy\windows\start-device-plane.ps1 -Token <共享令牌>
#   powershell -File impl\deploy\windows\start-device-plane.ps1 -AllowDefaultToken   # 仅本地演示
#
# 设备面默认拒绝用 config.toml 里的 local-demo-not-for-production 启动（security.allow_default_token=false），
# 所以必须给一个自己的令牌；手机端 Agent 要用同一个令牌。
# 状态：未实跑（无真实手机节点），仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [string]$Token = "",
  [switch]$Release,
  [switch]$AllowDefaultToken
)

$ErrorActionPreference = "Stop"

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
$server = Join-Path $ProjectRoot "impl\device-plane\server-rust"
$edgeVars = Read-EnvFile (Join-Path $server ".env.edge")
$runDir = Join-Path $ProjectRoot "impl\deploy\.run"
if (-not (Test-Path $runDir)) { New-Item -ItemType Directory -Path $runDir | Out-Null }

# Start-Process 带 -RedirectStandard* 时会强制 UseShellExecute=false，
# PowerShell 5.1 在这种模式下重建环境变量字典，遇到仅大小写不同的同名键
# （本机同时有 HTTPS_PROXY 与 https_proxy，常见于装了代理客户端的机器）
# 会抛 "Item has already been added"，导致进程根本起不来。
# 这里在启动前把重复的小写键删掉，只保留大写那份。
foreach ($dup in @("http_proxy", "https_proxy", "no_proxy", "all_proxy")) {
  if (Test-Path ("env:" + $dup)) { Remove-Item ("env:" + $dup) -Force -ErrorAction SilentlyContinue }
}

if (-not $Token -and $edgeVars.ContainsKey("EDGE_SERVER__TOKEN")) { $Token = $edgeVars["EDGE_SERVER__TOKEN"] }
if (-not $Token) { $Token = $env:EDGE_SERVER__TOKEN }
if (-not $env:EDGE_SERVER__HOST -and $edgeVars.ContainsKey("EDGE_SERVER__HOST")) { $env:EDGE_SERVER__HOST = $edgeVars["EDGE_SERVER__HOST"] }
if (-not $Token -and -not $AllowDefaultToken) {
  throw "必须提供共享令牌：-Token <令牌> 或环境变量 EDGE_SERVER__TOKEN。本地演示可加 -AllowDefaultToken。"
}
if ($Token) { $env:EDGE_SERVER__TOKEN = $Token }
if ($AllowDefaultToken) { $env:EDGE_SECURITY__ALLOW_DEFAULT_TOKEN = "true" }

# 优先用已编译好的二进制（交付包/克隆后已 build 过的情况），没有再退回 cargo。
# 之前无条件 `cargo run` 会走 debug 编译：既慢（首次数分钟）又可能因为工具链缺失直接失败。
$serverBin = $null
foreach ($rel in @("target\release\edge-cluster-server.exe", "target\debug\edge-cluster-server.exe")) {
  $cand = Join-Path $server $rel
  if (Test-Path $cand) { $serverBin = $cand; break }
}
if ($serverBin) {
  $startArgs = @{
    FilePath = $serverBin
    WorkingDirectory = $server
    PassThru = $true
    WindowStyle = "Hidden"
    RedirectStandardOutput = (Join-Path $runDir "device-plane.out.log")
    RedirectStandardError = (Join-Path $runDir "device-plane.err.log")
  }
  Write-Host ("使用已编译二进制：" + $serverBin)
} else {
  $cargoArgs = @("run")
  if ($Release) { $cargoArgs += "--release" }
  $startArgs = @{
    FilePath = "cargo"
    ArgumentList = $cargoArgs
    WorkingDirectory = $server
    PassThru = $true
    WindowStyle = "Hidden"
    RedirectStandardOutput = (Join-Path $runDir "device-plane.out.log")
    RedirectStandardError = (Join-Path $runDir "device-plane.err.log")
  }
  Write-Host "未找到已编译二进制，改用 cargo run（首次会先编译，较慢）"
}
$proc = Start-Process @startArgs
Set-Content -Path (Join-Path $runDir "device-plane.pid") -Value $proc.Id
Write-Host ("设备面已启动 PID=" + $proc.Id + "（首次运行会先编译）")

$healthUrl = "http://127.0.0.1:8000/api/v1/system/health"
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
  try {
    $headers = @{}
    if ($Token) { $headers["X-Auth-Token"] = $Token }
    $resp = Invoke-RestMethod -Uri $healthUrl -Headers $headers -TimeoutSec 3
    $ok = $true
    Write-Host ("健康检查通过: " + ($resp | ConvertTo-Json -Compress))
    break
  } catch {
    Start-Sleep -Seconds 2
  }
}
if (-not $ok) {
  Write-Host ("健康检查未通过（可能仍在编译），请看 " + (Join-Path $runDir "device-plane.err.log"))
}
Write-Host "在控制面「评测目标」页新增 edge_cluster 目标：base_url 填 http://<本机局域网IP>:8000（不含 /api/v1），令牌填同一个共享令牌。"
