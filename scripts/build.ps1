param([string]$Python = '.venv\Scripts\python.exe')
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
& $Python -m PyInstaller --noconfirm packaging\PLCManager.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败' }
Copy-Item packaging\Install.ps1 dist\Install.ps1 -Force
Copy-Item README.md dist\README.md -Force
New-Item -ItemType Directory -Path dist\docs -Force | Out-Null
Copy-Item -Path docs\* -Destination dist\docs -Recurse -Force
Compress-Archive -Path dist\PLCManager,dist\Install.ps1,dist\README.md,dist\docs -DestinationPath dist\PLCManager-0.1.0-windows-x64.zip -Force
Get-FileHash dist\PLCManager-0.1.0-windows-x64.zip -Algorithm SHA256 |
    Format-List | Out-File dist\SHA256.txt -Encoding utf8
Write-Host 'Windows 分发包已生成。未进行代码签名。'
