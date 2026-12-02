# =============================================================================
# Registra una tarea programada de Windows que arranca el bot + ngrok
# al encender el servidor (sin necesidad de iniciar sesion) y lo reinicia
# si se cae. Ejecutar UNA vez en PowerShell como Administrador:
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
# Para quitarla:
#   Unregister-ScheduledTask -TaskName BOT_ASSIGNMENTS -Confirm:$false
# =============================================================================
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "BOT_ASSIGNMENTS"
$Start = Join-Path $PSScriptRoot "start.ps1"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Start`"" `
    -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Trigger.Delay = "PT30S"   # dar tiempo a la red
$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger `
    -Principal $Principal -Settings $Settings -Force | Out-Null

Write-Host "Tarea '$TaskName' registrada. Arrancala ahora con:" -ForegroundColor Green
Write-Host "  Start-ScheduledTask -TaskName $TaskName"
Write-Host "Logs del bot en: $Root\logs"
