$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (!(Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv before running this installer.' }
uv sync --frozen --python 3.12
if ($LASTEXITCODE -ne 0) { throw 'Workbench dependency installation failed.' }
$vendorRoot = Join-Path $PSScriptRoot 'vendor\TT_AutoManga'
if (!(Test-Path -LiteralPath $vendorRoot)) {
    git clone https://github.com/TTDiang2/TT_AutoManga.git $vendorRoot
    if ($LASTEXITCODE -ne 0) { throw 'Could not clone AutoManga.' }
    git -C $vendorRoot checkout 3ad631803871016e5b6c5c3c69dd59f9491f521a
    if ($LASTEXITCODE -ne 0) { throw 'Could not select verified AutoManga revision.' }
}
Push-Location -LiteralPath $vendorRoot
try {
    if (!(Test-Path -LiteralPath '.venv312\Scripts\python.exe')) {
        uv venv --python 3.12 .venv312
        if ($LASTEXITCODE -ne 0) { throw 'AutoManga environment creation failed.' }
    }
    uv pip install --python .venv312/Scripts/python.exe -r backend/requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'AutoManga dependency installation failed.' }
    & (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'tools\patch_vendor.py')
    if ($LASTEXITCODE -ne 0) { throw 'AutoManga integration patch failed.' }
    Push-Location frontend
    try {
        npm.cmd ci --ignore-scripts --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
        npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'AutoManga frontend build failed.' }
    } finally { Pop-Location }
} finally { Pop-Location }
Write-Output 'Installation complete. Open start.cmd.'
