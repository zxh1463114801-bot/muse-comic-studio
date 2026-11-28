$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Net.Http
$localHandler = New-Object System.Net.Http.HttpClientHandler
$localHandler.UseProxy = $false
$localClient = New-Object System.Net.Http.HttpClient($localHandler)
$localClient.Timeout = [TimeSpan]::FromSeconds(2)
function Get-LocalHealth([string]$url) {
    $jsonText = $localClient.GetStringAsync($url).GetAwaiter().GetResult()
    return $jsonText | ConvertFrom-Json
}
$studioRoot = $PSScriptRoot
$logRoot = Join-Path $studioRoot 'data\logs'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$pythonPath = Join-Path $studioRoot '.venv\Scripts\python.exe'
$vendorRoot = Join-Path $studioRoot 'vendor\TT_AutoManga'
$vendorPython = Join-Path $vendorRoot '.venv312\Scripts\python.exe'
if (!(Test-Path -LiteralPath $pythonPath)) {
    throw 'Python environment missing. Run install.ps1 first.'
}

$services = @(
    @{ name = 'studio'; port = 8765; executable = $pythonPath; root = $studioRoot; arguments = '-m uvicorn studio.app:app --host 127.0.0.1 --port 8765' },
    @{ name = 'automanga'; port = 5180; executable = $vendorPython; root = $vendorRoot; arguments = '-m backend.main 5180' }
)
foreach ($service in $services) {
    if (!(Test-Path -LiteralPath $service.executable)) {
        Write-Warning "Optional service missing: $($service.name)"
        continue
    }
    $serviceUrl = "http://127.0.0.1:$($service.port)/api/health"
    $running = $false
    try {
        $healthResult = Get-LocalHealth $serviceUrl
        $running = $healthResult.status -eq 'ok'
    } catch {}
    if (!$running) {
        $serviceProcess = Start-Process -FilePath $service.executable -ArgumentList $service.arguments `
            -WorkingDirectory $service.root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logRoot "$($service.name).out.log") `
            -RedirectStandardError (Join-Path $logRoot "$($service.name).err.log")
        $serviceProcess.Id | Set-Content -LiteralPath (Join-Path $logRoot "$($service.name).pid")
        for ($attempt = 0; $attempt -lt 40; $attempt++) {
            Start-Sleep -Milliseconds 500
            try {
                $healthResult = Get-LocalHealth $serviceUrl
                if ($healthResult.status -eq 'ok') { $running = $true; break }
            } catch {}
            if ($serviceProcess.HasExited) { break }
        }
        if (!$running) {
            throw "Failed starting $($service.name). See data\logs\$($service.name).err.log"
        }
    }
    Write-Output "$($service.name): http://127.0.0.1:$($service.port)"
}
if (!$env:MUSE_STUDIO_NO_BROWSER) {
    Start-Process 'http://127.0.0.1:8765'
}
$localClient.Dispose()
