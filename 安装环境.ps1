$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$localRoot = Join-Path (Split-Path -Parent $repoRoot) 'local'
New-Item -ItemType Directory -Path (Join-Path $localRoot 'tmp'),(Join-Path $localRoot 'cache\pip') -Force | Out-Null
$env:TEMP = Join-Path $localRoot 'tmp'
$env:TMP = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $localRoot 'cache\pip'
$env:PYTHONPYCACHEPREFIX = Join-Path $localRoot 'cache\pycache'
$environment = Join-Path $localRoot 'environment'
$pythonPath = Join-Path $environment 'Scripts\python.exe'
$probe = "import struct,sys;sys.exit(0 if sys.version_info[:2]==(3,11) and struct.calcsize('P')==8 else 1)"
if (-not (Test-Path -LiteralPath $pythonPath)) {
    if (Test-Path -LiteralPath $environment) {
        throw '现有开发环境不完整。请先将 local/environment 移到备份位置，再重新安装；不要删除 local/data、settings 或 models。'
    }
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($py) {
        & $py.Source -3.11 -I -c $probe
        if ($LASTEXITCODE -ne 0) { throw '请先安装 64 位 CPython 3.11。' }
        & $py.Source -3.11 -m venv $environment
    } elseif ($python -and $python.Source -notlike '*\WindowsApps\*') {
        & $python.Source -I -c $probe
        if ($LASTEXITCODE -ne 0) { throw '请先安装 64 位 CPython 3.11。' }
        & $python.Source -m venv $environment
    } else {
        throw '请先安装 64 位 CPython 3.11：https://www.python.org/downloads/windows/'
    }
    if ($LASTEXITCODE -ne 0) { throw '创建开发环境失败。' }
}
# Reuse a working environment, including one created by earlier Boyo versions.
# A venv is not a portable application. A damaged or moved one is recreated explicitly.
& $pythonPath -I -c $probe
if ($LASTEXITCODE -ne 0) { throw '开发环境不可用。请备份旧 local/environment 后重新运行本脚本；便携版不需要此操作。' }
& $pythonPath -m pip --isolated install --index-url https://pypi.org/simple --cache-dir $env:PIP_CACHE_DIR --disable-pip-version-check --retries 2 -r (Join-Path $repoRoot 'requirements-lock.txt') -r (Join-Path $repoRoot 'requirements-learning.txt')
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败。请检查网络和磁盘空间。若提示哈希不符，请勿跳过校验。' }
& $pythonPath -m pip check
if ($LASTEXITCODE -ne 0) { throw '已安装依赖不兼容，未继续安装模型。' }
$env:PYTHONPATH = Join-Path $repoRoot 'src'
& $pythonPath -m boyo.model_setup --home $localRoot
if ($LASTEXITCODE -ne 0) { throw '本地视觉权重下载失败；可重新运行本脚本续用缓存。' }
Write-Host '安装完成。双击 启动Boyo.cmd。'
