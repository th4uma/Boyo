param([switch]$Deploy)
$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$base = Split-Path -Parent $repo
$local = Join-Path $base 'local'
$python = Join-Path $local 'environment\Scripts\python.exe'
$tools = Join-Path $local 'tmp\build-tools'
$work = Join-Path $local 'tmp\package-work'
$output = Join-Path $local 'tmp\package-output'

if (-not (Test-Path -LiteralPath $python)) { throw 'Existing Python environment is missing.' }
$env:TEMP = Join-Path $local 'tmp'
$env:TMP = $env:TEMP
$env:PYTHONPATH = $tools
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $local 'tmp\pyinstaller-cache'

& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) { throw 'Install requirements-build.txt into local/tmp/build-tools first.' }
& $python -m PyInstaller --noconfirm --distpath $output --workpath $work (Join-Path $repo 'Boyo.spec')
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }

$bundle = Join-Path $output 'Boyo'
if ($Deploy) {
    $exe = Join-Path $base 'Boyo.exe'
    if (Get-Process -Name Boyo -ErrorAction SilentlyContinue) { throw 'Close Boyo.exe before updating it.' }
    Copy-Item -LiteralPath (Join-Path $bundle 'app') -Destination $base -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $bundle 'Boyo.exe') -Destination $exe -Force
    Write-Host $exe
} else {
    Write-Host (Join-Path $bundle 'Boyo.exe')
}
