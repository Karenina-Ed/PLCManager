param([string]$Python = '.venv\Scripts\python.exe', [string]$OutputDir = 'dist')
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$outputRoot = [System.IO.Path]::GetFullPath((Join-Path $repo $OutputDir))
if (-not $outputRoot.StartsWith($repo.TrimEnd('\') + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw '构建输出必须位于项目目录内。'
}
& $Python -m PyInstaller --noconfirm --distpath $outputRoot packaging\PLCManager.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败' }
Copy-Item packaging\Install.ps1 (Join-Path $outputRoot 'Install.ps1') -Force
Copy-Item README.md (Join-Path $outputRoot 'README.md') -Force
New-Item -ItemType Directory -Path (Join-Path $outputRoot 'docs') -Force | Out-Null
Copy-Item -Path docs\* -Destination (Join-Path $outputRoot 'docs') -Recurse -Force
& $Python scripts\package_distribution.py $outputRoot
if ($LASTEXITCODE -ne 0) { throw '分发包压缩失败，请检查文件占用。' }
Write-Host 'Windows 分发包已生成。未进行代码签名。'
