# 启动融合平台控制面：PostgreSQL/Redis + 后端(8010) + Celery worker + 前端(3000)
# 端口规划（契约第 1 节）：后端 8010、前端 3000、PG 5433、Redis 6380；设备面另占 8000 + UDP 37020。
#
# 用法：
#   powershell -File impl\deploy\windows\start-control-plane.ps1
#   powershell -File impl\deploy\windows\start-control-plane.ps1 -SkipDocker -NoFrontend
#   powershell -File impl\deploy\windows\start-control-plane.ps1 -DbPassword <口令> -ApiKey <密钥>
#
# 脚本只做启动与健康检查，不改配置；进程 PID 写到 impl\deploy\.run\，日志同目录。
# 状态：未实跑（宿主无运行中的 PostgreSQL/Redis 与真实队列），仅通过 PowerShell 语法解析校验。
param(
  [string]$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path,
  [string]$Python = "",
  [int]$BackendPort = 8010,
  [int]$FrontendPort = 3000,
  [string]$DbPassword = "",
  [string]$ApiKey = "",
  [switch]$SkipDocker,
  [switch]$NoWorker,
  [switch]$NoFrontend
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
$controlPlane = Join-Path $ProjectRoot "impl\control-plane"
$backend = Join-Path $controlPlane "backend"
$backendVars = Read-EnvFile (Join-Path $backend ".env")
$frontend = Join-Path $controlPlane "frontend"
$compose = Join-Path $controlPlane "docker-compose.yml"
$runDir = Join-Path $ProjectRoot "impl\deploy\.run"
if (-not (Test-Path $runDir)) { New-Item -ItemType Directory -Path $runDir | Out-Null }

# Start-Process 带 -RedirectStandard* 时会强制 UseShellExecute=false，
# PowerShell 5.1 在这种模式下重建环境变量字典，遇到仅大小写不同的同名键
# （本机同时有 HTTPS_PROXY 与 https_proxy，常见于装了代理客户端的机器）
# 会抛 "Item has already been added"，导致后端/worker/前端全部起不来。
# 这里在启动前把重复的小写键删掉，只保留大写那份。
foreach ($dup in @("http_proxy", "https_proxy", "no_proxy", "all_proxy")) {
  if (Test-Path ("env:" + $dup)) { Remove-Item ("env:" + $dup) -Force -ErrorAction SilentlyContinue }
}

if (-not $DbPassword -and $env:POSTGRES_PASSWORD) { $DbPassword = $env:POSTGRES_PASSWORD }
if (-not $DbPassword -and $backendVars.ContainsKey("POSTGRES_PASSWORD")) { $DbPassword = $backendVars["POSTGRES_PASSWORD"] }
if (-not $DbPassword) { throw "Set POSTGRES_PASSWORD in backend/.env before startup" }
$env:POSTGRES_PASSWORD = $DbPassword
# 1) 数据库与队列
if (-not $SkipDocker) {
  Write-Host "[1/4] 启动 PostgreSQL(5433) 与 Redis(6380) ..."
  docker compose -f $compose up -d postgres redis
  if ($LASTEXITCODE -ne 0) {
    throw "docker compose 启动失败。若本机已有 PostgreSQL/Redis，可加 -SkipDocker 并用环境变量 DATABASE_URL / REDIS_URL 指向它们。"
  }
} else {
  Write-Host "[1/4] 跳过 Docker，使用外部 PostgreSQL / Redis"
}

# 2) 解释器与连接参数（宿主机直连 compose 的 PG 时口令必须一致）
if (-not $Python) {
  $venv = Join-Path $backend ".venv\Scripts\python.exe"
  if (Test-Path $venv) {
    $Python = $venv
  } else {
    # 很多机器装了 Python 但没加进 PATH（只有 py 启动器或装在 LOCALAPPDATA 下），
    # 直接用 "python" 会报「找不到命令」。这里按常见位置兜底找一遍。
    $candidates = @()
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) { $candidates += $pyCmd.Source }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) { $candidates += $pyLauncher.Source }
    $localPy = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path $localPy) {
      $candidates += (Get-ChildItem $localPy -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like "Python3*" } |
        Sort-Object Name -Descending |
        ForEach-Object { Join-Path $_.FullName "python.exe" })
    }
    $candidates += @("C:\Python313\python.exe", "C:\Python312\python.exe", "C:\Python311\python.exe")
    foreach ($c in $candidates) {
      if ($c -and (Test-Path $c)) { $Python = $c; break }
    }
    if (-not $Python) {
      throw "找不到 Python 解释器。请安装 Python 3.10+，或用 -Python <python.exe 完整路径> 指定。"
    }
    Write-Host ("  提示：backend\.venv 不存在，正在用系统 Python " + $Python + "。若报缺依赖，先执行：")
    Write-Host ("    & `"" + $Python + "`" -m pip install -r `"" + (Join-Path $backend "requirements.txt") + "`"")
  }
}
if (-not $ApiKey -and $env:WQBENCH_API_KEY) { $ApiKey = $env:WQBENCH_API_KEY }
if (-not $ApiKey -and $backendVars.ContainsKey("WQBENCH_API_KEY")) { $ApiKey = $backendVars["WQBENCH_API_KEY"] }
$authState = "未启用（仅建议本机开发）"
if ($ApiKey) { $authState = "已启用" }
$env:WQBENCH_DB_USER = "wqbench"
$env:WQBENCH_DB_NAME = "wqbench"
$env:WQBENCH_DB_PASSWORD = $DbPassword
$env:REDIS_URL = "redis://127.0.0.1:6380/0"
$env:CELERY_BROKER_URL = "redis://127.0.0.1:6380/0"
$env:CELERY_RESULT_BACKEND = "redis://127.0.0.1:6380/1"
$env:WQBENCH_API_KEY = $ApiKey
Write-Host ("[2/4] Python: " + $Python + "；API Key 鉴权: " + $authState)

# 3) 后端与 worker
$backendStart = @{
  FilePath = $Python
  ArgumentList = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort")
  WorkingDirectory = $backend
  PassThru = $true
  WindowStyle = "Hidden"
  RedirectStandardOutput = (Join-Path $runDir "backend.out.log")
  RedirectStandardError = (Join-Path $runDir "backend.err.log")
}
$backendProc = Start-Process @backendStart
Set-Content -Path (Join-Path $runDir "backend.pid") -Value $backendProc.Id
Write-Host ("[3/4] 后端已启动 PID=" + $backendProc.Id + " http://127.0.0.1:" + $BackendPort)

if (-not $NoWorker) {
  $workerStart = @{
    FilePath = $Python
    ArgumentList = @("-m", "celery", "-A", "app.tasks.celery_app", "worker", "--loglevel=info", "--pool=threads", "--concurrency=4")
    WorkingDirectory = $backend
    PassThru = $true
    WindowStyle = "Hidden"
    RedirectStandardOutput = (Join-Path $runDir "worker.out.log")
    RedirectStandardError = (Join-Path $runDir "worker.err.log")
  }
  $workerProc = Start-Process @workerStart
  Set-Content -Path (Join-Path $runDir "worker.pid") -Value $workerProc.Id
  Write-Host ("      Celery worker 已启动 PID=" + $workerProc.Id + "（--pool=threads --concurrency=4）")
}

# 健康检查：契约 3.6 的 /api/v1/system/health 免鉴权
$healthUrl = "http://127.0.0.1:" + $BackendPort + "/api/v1/system/health"
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
  try {
    $resp = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 3
    $ok = $true
    Write-Host ("      健康检查通过: " + ($resp | ConvertTo-Json -Compress))
    break
  } catch {
    Start-Sleep -Seconds 1
  }
}
if (-not $ok) {
  Write-Host ("      健康检查未通过，请看 " + (Join-Path $runDir "backend.err.log"))
}

# 4) 前端
if (-not $NoFrontend) {
  $frontStart = @{
    FilePath = "npm.cmd"
    ArgumentList = @("run", "dev", "--", "--port", "$FrontendPort", "--strictPort")
    WorkingDirectory = $frontend
    PassThru = $true
    WindowStyle = "Hidden"
    RedirectStandardOutput = (Join-Path $runDir "frontend.out.log")
    RedirectStandardError = (Join-Path $runDir "frontend.err.log")
  }
  $frontProc = Start-Process @frontStart
  Set-Content -Path (Join-Path $runDir "frontend.pid") -Value $frontProc.Id
  Write-Host ("[4/4] 前端已启动 PID=" + $frontProc.Id + " http://127.0.0.1:" + $FrontendPort)
} else {
  Write-Host "[4/4] 跳过前端"
}

Write-Host ""
Write-Host "停止：powershell -File impl\deploy\windows\stop-all.ps1"
