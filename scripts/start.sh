#!/usr/bin/env bash
# =============================================================================
# Arranca el bot (uvicorn) + tunel ngrok en Linux/macOS.
#   bash scripts/start.sh
# Primera vez: crea .venv e instala dependencias automaticamente.
# Ctrl+C detiene ngrok y el bot.
# =============================================================================
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  echo "No existe .env. Copia .env.example a .env y completa los valores." >&2
  exit 1
fi
set -a; # shellcheck disable=SC1091
. ./.env; set +a
PORT="${PORT:-8000}"

if [ ! -x .venv/bin/python ]; then
  echo "Creando entorno virtual .venv ..."
  python3 -m venv .venv
fi
REQ_HASH="$(sha256sum requirements.txt | cut -d' ' -f1)"
if [ ! -f .venv/.requirements.hash ] || [ "$(cat .venv/.requirements.hash)" != "$REQ_HASH" ]; then
  echo "Instalando dependencias ..."
  .venv/bin/python -m pip install --upgrade pip -q
  .venv/bin/python -m pip install -r requirements.txt -q
  echo "$REQ_HASH" > .venv/.requirements.hash
fi

NGROK="$(command -v ngrok || true)"
[ -z "$NGROK" ] && [ -x ./ngrok ] && NGROK=./ngrok
if [ -z "$NGROK" ]; then
  echo "ngrok no encontrado. Instalalo: https://ngrok.com/download" >&2
  exit 1
fi

mkdir -p logs
LOG="logs/bot-$(date +%Y%m%d-%H%M%S).log"
# Un solo worker: la deduplicacion de eventos de Slack vive en memoria.
.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port "$PORT" --workers 1 >"$LOG" 2>&1 &
BOT_PID=$!
trap 'echo "Deteniendo el bot ..."; kill $BOT_PID 2>/dev/null || true' EXIT

for _ in $(seq 1 30); do
  sleep 1
  kill -0 $BOT_PID 2>/dev/null || break
  curl -fs "http://127.0.0.1:$PORT/health" >/dev/null && { OK=1; break; }
done
if [ "${OK:-0}" != 1 ]; then
  echo "El bot no arranco. Ultimas lineas de $LOG:" >&2
  tail -n 30 "$LOG" >&2
  exit 1
fi
echo "Bot escuchando en http://127.0.0.1:$PORT  (logs: $LOG)"

ARGS=(http "$PORT" --log=stdout --log-level=warn)
if [ -n "${NGROK_DOMAIN:-}" ]; then
  ARGS+=("--url=https://$NGROK_DOMAIN")
  echo "Request URL para Slack: https://$NGROK_DOMAIN/slack/events"
else
  echo "Sin NGROK_DOMAIN: la URL publica cambia en cada arranque. Mirala en http://127.0.0.1:4040"
fi
"$NGROK" "${ARGS[@]}"
