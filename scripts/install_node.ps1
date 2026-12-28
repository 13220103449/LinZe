# 林泽（LinZe）轻量反向连接执行节点一键安装脚本（Windows PowerShell，无需公网 IP / 端口映射）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\install_node.ps1 -Hub https://linze.dhmip.cn -Invite lz_join_xxx
param(
  [Parameter(Mandatory=$true)][string]$Hub,
  [string]$Invite = "",
  [string]$InstallDir = "$env:USERPROFILE\LinZe",
  [string]$Branch = "v2",
  [string]$Egress = "unknown",
  [string]$Physical = "unknown"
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
  git clone -b $Branch $Repo $InstallDir
}

$LogDir = "$env:USERPROFILE\.linze"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$CfgPath = "$LogDir\worker.json"

$Args = @("-m", "muse", "worker", "--hub", $Hub, "--worker-config", $CfgPath, "--egress", $Egress, "--physical", $Physical)
if ($Invite -ne "") { $Args += @("--invite", $Invite) }

Write-Host "[3/4] 配对并验证反向连接（无需公网 IP）..."
Push-Location $InstallDir
& $Py.Source @Args --once
Start-Process -FilePath $Py.Source -ArgumentList @("-m","muse","worker","--hub",$Hub,"--worker-config",$CfgPath) -WorkingDirectory $InstallDir -WindowStyle Hidden -RedirectStandardOutput "$LogDir\worker.log" -RedirectStandardError "$LogDir\worker.err.log"
Pop-Location
Write-Host "[4/4] 已在后台启动林泽 Worker，日志: $LogDir\worker.log"
