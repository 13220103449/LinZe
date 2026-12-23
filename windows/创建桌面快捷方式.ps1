$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = $ws.CreateShortcut((Join-Path $desktop "林泽.lnk"))
$lnk.TargetPath = (Join-Path $PSScriptRoot "启动林泽客户端.bat")
$lnk.WorkingDirectory = $PSScriptRoot
$lnk.Description = "林泽 LinZe AI 私人智能体"
$lnk.Save()
Write-Host "已在桌面创建「林泽」快捷方式！"
