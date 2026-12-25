# 在桌面创建「A股量化终端」快捷方式（由 创建桌面快捷方式.bat 调用）
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root '启动终端.bat'
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'A股量化终端.lnk'

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $target
$lnk.WorkingDirectory = $root
$lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,14"
$lnk.Description = 'A股行情分析 / 策略回测 / 参数寻优 / 批量选股（本地离线终端）'
$lnk.Save()

Write-Output "已创建：$lnkPath"
Write-Output "指向：$target"
