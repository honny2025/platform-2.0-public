# 一键停止融合平台（契约第 5 节的 stop-integrated.ps1）：等价于 stop-all.ps1
# 状态：未实跑，仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [switch]$KeepDocker
)

$ErrorActionPreference = "Continue"
$opts = @{ ProjectRoot = $ProjectRoot }
if ($KeepDocker) { $opts["KeepDocker"] = $true }
& (Join-Path $PSScriptRoot "stop-all.ps1") @opts
exit $LASTEXITCODE
