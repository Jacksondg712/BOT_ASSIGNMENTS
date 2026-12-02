# Despliegue en servidor propio con ngrok

Reemplaza el despliegue en Vercel. El bot corre como proceso FastAPI/uvicorn en el
servidor y ngrok expone `http://127.0.0.1:8000` a internet para que Slack le envíe eventos.

```
Slack Events API ──HTTPS──► ngrok (dominio estático) ──► 127.0.0.1:8000 (uvicorn main:app)
```

## 1. Requisitos en el servidor

| Herramienta | Windows | Linux |
|---|---|---|
| Git | `winget install Git.Git` | `sudo apt install git` |
| Python 3.11+ | `winget install Python.Python.3.12` | `sudo apt install python3 python3-venv` |
| ngrok v3 | `winget install ngrok.ngrok` | https://ngrok.com/download |

En https://dashboard.ngrok.com:
1. Copia tu **authtoken** (Getting Started → Your Authtoken).
2. Crea tu **dominio estático gratuito** (Domains → New Domain), p. ej. `mi-bot.ngrok-free.app`.
   Sin él la URL cambia en cada reinicio y habría que actualizar Slack cada vez.

## 2. Clonar y configurar

```powershell
git clone https://github.com/Jacksondg712/BOT_ASSIGNMENTS.git
cd BOT_ASSIGNMENTS
Copy-Item .env.example .env
notepad .env
```

Completa en `.env` los mismos valores que tienes en Vercel (Project Settings → Environment Variables):
`SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `APOLLO_API_KEY`, `SALESFORCE_BASE_URL`,
credenciales de Salesforce, más `NGROK_AUTHTOKEN` y `NGROK_DOMAIN`.

> **Importante:** `SALESFORCE_BASE_URL` es obligatorio — `app_config.json` sólo trae un placeholder.
> Deja comentados los `*_TEST_OWNER_*`; si se activan, todas las reasignaciones van a ese owner.

Solo hace falta **un** `.env` en la raíz. (Los `.env` dentro de `BOT_SLACK_*` siguen funcionando
y tienen prioridad si existen, pero en el servidor no deberían crearse.)

## 3. Arrancar

**Windows**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

**Linux**
```bash
bash scripts/start.sh
```

La primera vez crea `.venv` e instala dependencias. Luego arranca el bot, espera a que
`/health` responda y abre el túnel. Muestra la Request URL para Slack.
`Ctrl+C` detiene todo. Logs del bot en `logs/`. Panel de ngrok en http://127.0.0.1:4040.

## 4. Apuntar Slack al servidor

Slack App → **Event Subscriptions** → Request URL:

```
https://TU-DOMINIO.ngrok-free.app/slack/events
```

Debe quedar en **Verified**. Mientras ambos (Vercel y servidor) estén activos, sólo procesa
el que tenga la Request URL, así que el cambio es instantáneo y reversible.
Una vez verificado, puedes pausar el proyecto en Vercel.

## 5. Arranque automático (Windows)

En PowerShell **como Administrador**, una sola vez:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
Start-ScheduledTask -TaskName BOT_ASSIGNMENTS
```

Crea una tarea programada que arranca al encender el equipo (sin iniciar sesión) y se
reintenta si falla. Desactiva la suspensión del equipo (Configuración → Energía → Nunca).

En Linux, usa un servicio systemd con `ExecStart=/ruta/BOT_ASSIGNMENTS/scripts/start.sh`
y `Restart=always`.

## 6. Actualizar a una nueva versión

```powershell
powershell -ExecutionPolicy Bypass -File scripts\update.ps1
```

Hace `git pull`, y si existe la tarea programada la reinicia. Las dependencias se
reinstalan solas si cambió `requirements.txt`.

## 7. Verificación rápida

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod https://TU-DOMINIO.ngrok-free.app/health
```

## Notas

- El bot escucha sólo en `127.0.0.1`; el único acceso externo es el túnel de ngrok.
- Se usa **un solo worker** de uvicorn: la deduplicación de eventos repetidos de Slack
  vive en memoria del proceso.
- `api/index.py` y `vercel.json` se mantienen sólo por si se quiere volver a Vercel; no
  se usan en este despliegue.
