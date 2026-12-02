# =============================================================================
# Arranca el bot (uvicorn) + tunel ngrok en Windows.
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# Primera vez: crea .venv e instala dependencias automaticamente.
# Ctrl+C detiene ngrok y el bot.
# =============================================================================
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# --- 1. Cargar .env al entorno del proceso ---
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) {
    Write-Host "No existe .env. Copia .env.example a .env y completa los valores." -ForegroundColor Red
    exit 1
}
foreach ($line in Get-Content $EnvFile) {
    $t = $line.Trim()
    if ($t -eq "" -or $t.StartsWith("#") -or -not $t.Contains("=")) { continue }
    $k, $v = $t.Split("=", 2)
    $v = $v.Trim().Trim('"').Trim("'")
    [Environment]::SetEnvironmentVariable($k.Trim(), $v, "Process")
}
$Port = if ($env:PORT) { $env:PORT } else { "8000" }

# --- 2. Entorno virtual + dependencias ---
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Creando entorno virtual .venv ..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
    if (-not (Test-Path $Python)) { throw "No se pudo crear .venv. Instala Python 3.11+ y agregalo al PATH." }
}
$ReqHash = (Get-FileHash requirements.txt).Hash
$Stamp = Join-Path $Root ".venv\.requirements.hash"
if (-not (Test-Path $Stamp) -or (Get-Content $Stamp) -ne $ReqHash) {
    Write-Host "Instalando dependencias ..." -ForegroundColor Cyan
    & $Python -m pip install --upgrade pip -q
    & $Python -m pip install -r requirements.txt -q
    if ($LASTEXITCODE -ne 0) { throw "Fallo pip install" }
    Set-Content $Stamp $ReqHash
}

# --- 3. Localizar ngrok (PATH o ngrok.exe en la raiz) ---
$Ngrok = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
if (-not $Ngrok -and (Test-Path (Join-Path $Root "ngrok.exe"))) { $Ngrok = Join-Path $Root "ngrok.exe" }
if (-not $Ngrok) {
    Write-Host "ngrok no encontrado. Instalalo con: winget install ngrok.ngrok  (o deja ngrok.exe en la raiz)" -ForegroundColor Red
    exit 1
}

# --- 4. Arrancar el bot en segundo plano ---
New-Item -ItemType Directory -Force (Join-Path $Root "logs") | Out-Null
$Stamp2 = Get-Date -Format "yyyyMMdd-HHmmss"
$OutLog = Join-Path $Root "logs\bot-$Stamp2.log"
$ErrLog = Join-Path $Root "logs\bot-$Stamp2.err.log"

# Un solo worker: la deduplicacion de eventos de Slack vive en memoria.
$Bot = Start-Process -FilePath $Python `
    -ArgumentList "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", $Port, "--workers", "1" `
    -WorkingDirectory $Root -NoNewWindow -PassThru `
    -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog

# Esperar a que /health responda
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    if ($Bot.HasExited) { break }
    try { Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 2 | Out-Null; $ok = $true; break } catch {}
}
if (-not $ok) {
    Write-Host "El bot no arranco. Revisa $ErrLog" -ForegroundColor Red
    Get-Content $ErrLog -Tail 30
    if (-not $Bot.HasExited) { Stop-Process -Id $Bot.Id -Force }
    exit 1
}
Write-Host "Bot escuchando en http://127.0.0.1:$Port  (logs: $ErrLog)" -ForegroundColor Green

# --- 5. Tunel ngrok en primer plano ---
$NgrokArgs = @("http", $Port, "--log=stdout", "--log-level=warn")
if ($env:NGROK_DOMAIN) {
    $NgrokArgs += "--url=https://$($env:NGROK_DOMAIN)"
    Write-Host "Request URL para Slack: https://$($env:NGROK_DOMAIN)/slack/events" -ForegroundColor Green
} else {
    Write-Host "Sin NGROK_DOMAIN: la URL publica cambia en cada arranque. Mirala en http://127.0.0.1:4040" -ForegroundColor Yellow
}
try {
    & $Ngrok @NgrokArgs
} finally {
    Write-Host "Deteniendo el bot ..." -ForegroundColor Cyan
    if (-not $Bot.HasExited) { Stop-Process -Id $Bot.Id -Force }
}
