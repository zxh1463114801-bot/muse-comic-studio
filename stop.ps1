$ErrorActionPreference = 'Stop'
$services = @(
    @{ name = 'studio'; executable = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'); marker = 'studio.app:app' },
    @{ name = 'automanga'; executable = (Join-Path $PSScriptRoot 'vendor\TT_AutoManga\.venv312\Scripts\python.exe'); marker = 'backend.main' }
)
foreach ($service in $services) {
    $pidFile = Join-Path $PSScriptRoot "data\logs\$($service.name).pid"
    if (!(Test-Path -LiteralPath $pidFile)) { continue }
    $serviceId = [int](Get-Content -LiteralPath $pidFile)
    $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $serviceId"
    if ($candidate -and $candidate.ExecutablePath -eq $service.executable -and $candidate.CommandLine.Contains($service.marker)) {
        # Windows venv launchers create one base-Python child. Verify both its parent and
        # expected base interpreter before stopping it; never terminate unrelated Python.
        $venvConfig = Join-Path (Split-Path (Split-Path $service.executable)) 'pyvenv.cfg'
        $baseLine = Get-Content -LiteralPath $venvConfig | Where-Object { $_ -like 'home = *' } | Select-Object -First 1
        $basePython = Join-Path ($baseLine -replace '^home = ', '') 'python.exe'
        $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $serviceId"
        foreach ($child in $children) {
            if ($child.ExecutablePath -eq $basePython -and $child.CommandLine.Contains($service.marker)) {
                Stop-Process -Id $child.ProcessId
            }
        }
        Stop-Process -Id $serviceId -ErrorAction SilentlyContinue
        Write-Output "Stopped $($service.name)"
    }
    Remove-Item -LiteralPath $pidFile
}
