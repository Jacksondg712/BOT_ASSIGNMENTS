# =============================================================================
# Trae los ultimos cambios de git y reinicia el bot si corre como tarea.
#   powershell -ExecutionPolicy Bypass -File scripts\update.ps1
# Las dependencias se reinstalan solas en start.ps1 si cambia requirements.txt.
# =============================================================================
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

git pull --ff-only
if ($LASTEXITCODE -ne 0) { throw "git pull fallo (hay cambios locales?)" }

$Task = Get-ScheduledTask -TaskName "BOT_ASSIGNMENTS" -ErrorAction SilentlyContinue
if ($Task) {
    Stop-ScheduledTask -TaskName "BOT_ASSIGNMENTS"
    # Matar procesos hijos que puedan quedar vivos
    Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*uvicorn main:app*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-ScheduledTask -TaskName "BOT_ASSIGNMENTS"
    Write-Host "Actualizado y reiniciado." -ForegroundColor Green
} else {
    Write-Host "Actualizado. Reinicia scripts\start.ps1 manualmente." -ForegroundColor Yellow
}
