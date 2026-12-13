$ErrorActionPreference = "Stop"

Push-Location $PSScriptRoot\..
try {
    $bridge = Start-Process -PassThru -FilePath "py" -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port 8000" -NoNewWindow
    $fake = Start-Process -PassThru -FilePath "py" -ArgumentList "-m uvicorn tests.fake_camera.fake_camera:app --host 127.0.0.1 --port 8010" -NoNewWindow
    Write-Host "Bridge: http://127.0.0.1:8000/ui/"
    Write-Host "Fake camera: http://127.0.0.1:8010"
    Write-Host "Press Ctrl+C to stop."
    try {
        Wait-Process -Id $bridge.Id, $fake.Id
    } finally {
        Stop-Process -Id $bridge.Id, $fake.Id -ErrorAction SilentlyContinue
    }
} finally {
    Pop-Location
}
