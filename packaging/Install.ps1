# 为当前用户安装便携包，创建桌面快捷方式；不需要管理员权限。
param([string]$Destination = (Join-Path $env:LOCALAPPDATA 'Programs\PLCManager'))
$ErrorActionPreference = 'Stop'
$packageRoot = Join-Path $PSScriptRoot 'PLCManager'
if (-not (Test-Path -LiteralPath (Join-Path $packageRoot 'PLCManager.exe'))) {
    throw '安装包不完整，缺少 PLCManager.exe。请先完整解压 ZIP。'
}
if (Test-Path -LiteralPath (Join-Path $Destination 'PLCManager.exe')) {
    throw '目标目录已有安装。请关闭程序并选择新目录，避免覆盖运行中的文件。'
}
New-Item -ItemType Directory -Path $Destination -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $packageRoot 'PLCManager.exe') -Destination $Destination
Copy-Item -LiteralPath (Join-Path $packageRoot '_internal') -Destination $Destination -Recurse
$shortcutPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'PLC Manager.lnk'
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $Destination 'PLCManager.exe'
$shortcut.WorkingDirectory = $Destination
$shortcut.Save()
Write-Host ('安装完成：' + $Destination)
Write-Host '程序默认使用模拟环境。需要 Git for Windows 才能归档版本。'
