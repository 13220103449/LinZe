# 林泽（LinZe）轻量反向连接执行节点一键安装脚本（Windows PowerShell，无需公网 IP / 端口映射）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\install_node.ps1 -Hub https://linze.dhmip.cn -Invite lz_join_xxx [-Transport auto] [-HubFallbacks "https://backup.example.com"] [-InstallTask]
param(
  [Parameter(Mandatory=$true)][string]$Hub,
  [string]$Invite = "",
  [string]$HubFallbacks = "",
  [ValidateSet("auto","ws","poll")][string]$Transport = "auto",
  [string]$InstallDir = "$env:USERPROFILE\LinZe",
  [string]$Branch = "main",
  [string]$Egress = "unknown",
  [string]$Physical = "unknown",
  [switch]$InstallTask
)

$ErrorActionPreference = "Stop"
$Repo = "https://github.com/13220103449/LinZe.git"

$Py = Get-Command python -ErrorAction SilentlyContinue
if (-not $Py) { $Py = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $Py) { throw "未找到 Python 3.10+，请先安装 Python（勾选 Add Python to PATH）。" }
Write-Host "[1/4] 使用 Python: $($Py.Source)"

if (Test-Path "$InstallDir\.git") {
  Write-Host "[2/4] 更新已有林泽目录: $InstallDir ($Branch)"
  git -C $InstallDir fetch origin $Branch
  git -C $InstallDir checkout $Branch
  git -C $InstallDir pull --ff-only origin $Branch
} else {
  Write-Host "[2/4] 克隆林泽仓库: $Repo ($Branch) -> $InstallDir"
  if ((Test-Path $InstallDir) -and ((Get-ChildItem -Force $InstallDir | Measure-Object).Count -gt 0)) {
    throw "目标目录 $InstallDir 非空且不是 Git 仓库，已拒绝覆盖（LZ-14）。"
  }
  git clone -b $Branch $Repo $InstallDir
}

$LogDir = "$env:USERPROFILE\.linze"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$CfgPath = "$LogDir\worker.json"

$Args = @("-m", "muse", "worker", "--hub", $Hub, "--worker-config", $CfgPath, "--transport", $Transport, "--egress", $Egress, "--physical", $Physical)
if ($HubFallbacks -ne "") { $Args += @("--hub-fallbacks", $HubFallbacks) }
if ($Invite -ne "") { $Args += @("--invite", $Invite) }

Write-Host "[3/4] 配对并验证反向连接（优先 WSS，自动回退 HTTPS 长轮询，无需公网 IP）..."
Push-Location $InstallDir
$OnceOut = & $Py.Source @Args --once
if ($LASTEXITCODE -ne 0) {
  Pop-Location
  Write-Error "Worker 自检失败（退出码 $LASTEXITCODE）：$OnceOut"
  exit 1
}
$RunArgs = @("-m","muse","worker","--hub",$Hub,"--worker-config",$CfgPath,"--transport",$Transport)
if ($HubFallbacks -ne "") { $RunArgs += @("--hub-fallbacks", $HubFallbacks) }

if ($InstallTask) {
  $Action = New-ScheduledTaskAction -Execute $Py.Source -Argument ($RunArgs -join " ") -WorkingDirectory $InstallDir
  $Trigger = New-ScheduledTaskTrigger -AtLogOn
  Register-ScheduledTask -TaskName "LinZeWorker" -Action $Action -Trigger $Trigger -Force | Out-Null
  Start-ScheduledTask -TaskName "LinZeWorker"
  Write-Host "[4/4] 已注册并启动 Windows 计划任务 LinZeWorker（登录自启）"
} else {
  Start-Process -FilePath $Py.Source -ArgumentList $RunArgs -WorkingDirectory $InstallDir -WindowStyle Hidden -RedirectStandardOutput "$LogDir\worker.log" -RedirectStandardError "$LogDir\worker.err.log"
  Write-Host "[4/4] 已在后台启动林泽 Worker（可加 -InstallTask 启用登录自启），日志: $LogDir\worker.log"
}
Pop-Location
