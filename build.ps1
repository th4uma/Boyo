[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$local = Join-Path (Split-Path -Parent $repo) 'local'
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

Write-Host (Join-Path $output 'Boyo\Boyo.exe')
