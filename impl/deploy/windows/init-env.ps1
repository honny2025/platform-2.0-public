# 生成本机运行所需的随机密钥与共享令牌（幂等：已存在则跳过，不覆盖）
#
# 用法：
#   powershell -File impl\deploy\windows\init-env.ps1
#   powershell -File impl\deploy\windows\init-env.ps1 -Force      # 覆盖已有文件（旧令牌会失效）
#
# 写出两个文件（都不进 git、不进包）：
#   impl\control-plane\backend\.env          控制面 SECRET_KEY / WQBENCH_API_KEY
#   impl\device-plane\server-rust\.env.edge  设备面共享令牌（手机端 Agent 必须用同一个）
# 状态：未实跑，仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [switch]$Force,
  [switch]$WithApiKey
)

$ErrorActionPreference = "Stop"

function New-RandomHex([int]$Bytes) {
  $buffer = New-Object byte[] $Bytes
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($buffer)
  $rng.Dispose()
  return (($buffer | ForEach-Object { $_.ToString("x2") }) -join "")
}

function Write-EnvFile([string]$Path, [string[]]$Lines) {
  # 防御：PowerShell 的 @("A=" + $x, "B=" + $y) 会因为 + 与 , 的优先级
  # 把整个东西当成「字符串 + 数组」压成一个元素，写出来就是一行空格分隔的坏文件。
  # 这里按行强制拆开并逐行校验，不让坏内容落盘。
  $rows = @()
  foreach ($line in $Lines) {
    foreach ($part in ([string]$line -split "\s+(?=[A-Z0-9_]+=)")) {
      $t = $part.Trim()
      if ($t) { $rows += $t }
    }
  }
  foreach ($r in $rows) {
    if ($r -notmatch '^[A-Za-z0-9_]+=') {
      throw "init-env 内部错误：生成的行不是 KEY=VALUE 形式 -> [$r]"
    }
  }
  $text = ($rows -join [Environment]::NewLine) + [Environment]::NewLine
  [System.IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

$backendEnv = Join-Path $ProjectRoot "impl\control-plane\backend\.env"
$edgeEnv = Join-Path $ProjectRoot "impl\device-plane\server-rust\.env.edge"

if ($Force -or -not (Test-Path $backendEnv)) {
  $secret = New-RandomHex 32
  $apiKey = ""
  if ($WithApiKey) { $apiKey = New-RandomHex 24 }
  # 用 "$var" 插值而不是 "=" + $var：后者在 @() 里会被压成单个元素。
  Write-EnvFile $backendEnv @(
    "POSTGRES_PASSWORD=$(New-RandomHex 24)"
    "SECRET_KEY=$secret"
    "WQBENCH_SECRET_KEY=$secret"
    "WQBENCH_API_KEY=$apiKey"
    "WQBENCH_DOCS_PUBLIC=false"
  )
  Write-Host ("已生成 " + $backendEnv + "（API Key 鉴权: " + $(if ($apiKey) { "已启用" } else { "未启用" }) + "）")
} else {
  Write-Host ("已存在，跳过 " + $backendEnv)
}

if ($Force -or -not (Test-Path $edgeEnv)) {
  $edgeToken = New-RandomHex 24
  Write-EnvFile $edgeEnv @(
    "EDGE_SERVER__TOKEN=$edgeToken"
    "EDGE_SERVER__HOST=127.0.0.1"
  )
  Write-Host ("已生成 " + $edgeEnv + "（手机端 Agent 必须用同一个令牌）")
} else {
  Write-Host ("已存在，跳过 " + $edgeEnv)
}

Write-Host ""
Write-Host "下一步："
Write-Host "  powershell -File impl\deploy\windows\start-device-plane.ps1"
Write-Host "  powershell -File impl\deploy\windows\start-control-plane.ps1"
Write-Host "密钥与令牌只写在本机文件里：不要提交、不要写进聊天消息、不要进包。"
