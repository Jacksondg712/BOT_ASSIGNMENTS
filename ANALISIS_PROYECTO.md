# BOT_ASSIGNMENTS — Análisis completo del proyecto

> Documento generado a partir de una revisión completa del código, configuración y despliegue del repositorio [`Jacksondg712/BOT_ASSIGNMENTS`](https://github.com/Jacksondg712/BOT_ASSIGNMENTS).

## 1. Propósito del proyecto

Automatiza la **reasignación de leads/accounts (Salesforce)** y **contactos (Apollo.io)** a partir de un formulario de Slack (Slack Workflow). Un único endpoint HTTP recibe el evento de Slack, clasifica la solicitud según el campo `Tipo de Solicitud` del formulario y la enruta al bot correspondiente, que valida reglas de negocio antes de ejecutar el cambio de owner y responde en el hilo de Slack con el resultado.

Son, en esencia, **3 piezas**:

1. **Router raíz** ([`main.py`](main.py)) — clasifica y despacha.
2. **BOT_SLACK_SALESFORCE** — reasignación de Leads/Accounts en Salesforce.
3. **BOT_SLACK_APOLLO** — reasignación de contactos (y accounts) en Apollo.io.

---

## 2. Arquitectura y flujo de datos

```
Slack Workflow (formulario "Reasignación")
        │  evento "message" (Events API)
        ▼
POST /slack/events  (alias: /events)
        │
        ▼
┌───────────────────────────────────────────────────────────┐
│                     main.py  (router raíz)                  │
│  1. Verifica firma HMAC de Slack (SLACK_SIGNING_SECRET)     │
│  2. Responde url_verification challenge (antes de validar)  │
│  3. Filtra subtypes ruidosos (message_deleted/changed)      │
│  4. Extrae texto del mensaje (text + blocks)                │
│  5. Detecta ruta por contenido del texto normalizado:        │
│       "reasignacion lead account"        -> Salesforce      │
│       "reasignacion de contacto apollo"  -> Apollo          │
│  6. Extrae Slack ID del solicitante ("Solicitud enviada por")│
│  7. Despacha como BackgroundTasks (respuesta 200 inmediata)  │
└───────────────────────────────────────────────────────────┘
        │                                   │
        ▼                                   ▼
┌────────────────────────┐        ┌──────────────────────────┐
│ BOT_SLACK_SALESFORCE     │        │ BOT_SLACK_APOLLO          │
│ services/reassignment.py │        │ services/reassignment.py  │
│  - detecta equipo (SDR,  │        │  - resuelve owner por      │
│    Partnership, BD, CS)  │        │    email de Slack o        │
│  - valida Tasks/Activity │        │    override OWNER_NAME/    │
│  - valida Opportunities  │        │    OWNER_EMAIL              │
│  - actualiza OwnerId     │        │  - valida status/actividad │
│    via Salesforce REST   │        │  - actualiza owner_id via   │
│                           │        │    Apollo REST API          │
└────────────────────────┘        └──────────────────────────┘
        │                                   │
        └───────────────┬───────────────────┘
                         ▼
              Reacciones + mensaje en el hilo de Slack
              👀 procesando → ✅ éxito / ❌ error
```

Ambos bots comparten utilidades en [`shared/`](shared) (cliente Slack y loader de config), pero cada uno tiene su **propio** `config.py`, `.env`, cliente HTTP del sistema externo (Salesforce/Apollo) y reglas de negocio, totalmente independientes entre sí.

---

## 3. Estructura de carpetas

```
BOT_ASSIGNMENTS/
├── main.py                        # Router raíz (punto de entrada unificado)
├── app_config.json                # Config NO sensible (channel IDs, thresholds, URLs)
├── requirements.txt                # Dependencias del router raíz / despliegue unificado
├── vercel.json                     # {} — Vercel autodetecta el runtime Python
├── api/
│   └── index.py                    # Entry point serverless de Vercel (envuelve main:app)
├── shared/
│   ├── app_config.py                # Loader de app_config.json (por sección)
│   └── slack_service.py             # Wrapper Slack SDK único, usado por ambos bots
├── BOT_SLACK_SALESFORCE/
│   ├── main.py                      # App FastAPI standalone (despliegue independiente)
│   ├── config.py                    # Settings (env vars + app_config.json["salesforce"])
│   ├── fco_titles.json              # Títulos permitidos para "Assigned To" del FCO (SDR)
│   ├── slack_formatter.py           # Formatea resultados como Slack Block Kit
│   ├── models/schemas.py            # Pydantic: SalesforceUser, SalesforceRequestResult
│   ├── services/
│   │   ├── reassignment.py          # Reglas de negocio por equipo (SDR/Partnership/BD/CS)
│   │   └── salesforce_client.py     # Cliente REST/SOAP de Salesforce (auth + SOQL)
│   ├── utils/url_parser.py          # Extrae Lead/Account ID desde URLs de Salesforce
│   └── tests/                       # test_detect_team, test_owner_email_resolution,
│                                     # test_reassignment_validators
├── BOT_SLACK_APOLLO/
│   ├── main.py                      # App FastAPI standalone (despliegue independiente)
│   ├── config.py                    # Settings (env vars + app_config.json["apollo"])
│   ├── models/schemas.py            # Pydantic: ApolloUser, ReassignmentResult
│   ├── services/
│   │   ├── reassignment.py          # Reglas de negocio (status, actividad, overrides)
│   │   └── apollo_client.py         # Cliente REST de Apollo.io (users, contacts, accounts)
│   ├── utils/url_parser.py          # Extrae contact/account ID desde URLs de Apollo
│   └── tests/                       # test_owner_email_override, test_url_parser
├── .env.example                     # Plantilla de variables de entorno (secretos)
├── ngrok.exe                        # Binario para exponer el server local en pruebas
└── README_DESPLIEGUE_UNIFICADO.md   # Notas de despliegue del router raíz
```

> Nota: `BOT_SLACK_SALESFORCE/` y `BOT_SLACK_APOLLO/` también incluyen su propio `ngrok.exe` y `.gitignore` — son consistentes con que en algún momento se desplegaron **por separado**, antes de unificarse bajo el router raíz.

---

## 4. Router raíz — `main.py`

Archivo: [`main.py`](main.py)

- Expone `POST /slack/events` y el alias `POST /events` (para compatibilidad si la Request URL de Slack ya apuntaba ahí).
- Expone `GET /health` con un mapa informativo de a qué bot enruta cada tipo de solicitud.
- **Verificación de firma**: usa `slack_sdk.signature.SignatureVerifier`. El secreto se resuelve con [`_get_slack_signing_secret`](main.py#L154), tomando el de Salesforce (o el de Apollo como fallback) — ambos bots comparten siempre el mismo Slack App, por lo que ambos `.env` deben tener el mismo `SLACK_SIGNING_SECRET`.
- **Filtrado de eventos**:
  - Responde el `url_verification` challenge **antes** de validar firma (necesario para poder registrar la URL en Slack incluso sin las env vars configuradas todavía).
  - Descarta `message_deleted` y `message_changed` (este último cubre ediciones y el *unfurl* de links — sin este filtro, el unfurl del link de Salesforce/Apollo dispararía un segundo procesamiento del mismo formulario).
  - Si se detectó una ruta válida en el texto, acepta cualquier `subtype` (para soportar los subtypes no estándar que a veces usan los Slack Workflows). Si no se detectó ruta, solo acepta `subtype` `None` o `bot_message`.
  - Ignora respuestas dentro de un hilo (`thread_ts != ts`), para no reprocesar respuestas del propio bot o de terceros.
- **Extracción de texto**: concatena `event["text"]` con todo el texto recursivamente extraído de `event["blocks"]` (incluye menciones de usuario `<@ID>` reconstruidas desde `user_id`).
- **Detección de ruta** ([`_detect_request_route`](main.py#L183)): normaliza (sin acentos, minúsculas, solo alfanumérico) y busca las dos frases clave:
  - `"reasignacion lead account"` → Salesforce
  - `"reasignacion de contacto apollo"` → Apollo
  - Si aparecen **ambas** en el mismo texto, se considera solicitud ambigua y se descarta (log de warning, no se procesa nada).
- **Extracción del solicitante**: busca primero la línea `Solicitud enviada por: <@ID>`; si no la encuentra, usa la primera mención `<@ID>` del texto como fallback; si tampoco hay, cae al `event["user"]` (usuario que efectivamente posteó el mensaje).
- **Despacho**: cada ruta llama a `handle_request` del bot correspondiente como `BackgroundTasks`, de modo que Slack recibe el `200 OK` de inmediato (Slack reintenta si no responde en ~3s).

---

## 5. BOT_SLACK_SALESFORCE

Archivo principal: [`BOT_SLACK_SALESFORCE/services/reassignment.py`](BOT_SLACK_SALESFORCE/services/reassignment.py)

### 5.1 Detección de equipo y tipo de solicitud

- `detect_team`: primero busca el campo explícito `Área` / `B2B Area` en el formulario; si no, busca alias sueltos en el texto normalizado (`sdr`, `partnership`, `bussines development`/`business development`, `customer success`, `e-mkt`/`emkt`/`e mkt`).
- Equipos que **sí** disparan reasignación: `SDR`, `Partnership`, `Business Development`, `Customer Success`. `E-mkt` se reconoce pero no tiene lógica de reasignación asociada (cae en "equipo no soportado").
- `detect_request_type`: solo procesa si el texto contiene `"reasignacion lead account"`.

### 5.2 Resolución del owner solicitante

El owner "nuevo" **siempre** se resuelve por el email real del solicitante en Slack (`slack_svc.get_user_email` → requiere scope `users:read.email`), nunca por el nombre visible (evita errores por apodos). Se busca luego ese email como usuario activo (`IsActive = true`) en Salesforce.

### 5.3 Reglas de negocio por equipo

**Equipo SDR** ([`_handle_sdr_record`](BOT_SLACK_SALESFORCE/services/reassignment.py#L316)):
- Solo aplica a objetos `Lead` y `Account`.
- Bloquea si el Account tiene una Opportunity `Closed Won` en el último año, o una Opportunity abierta con Close Date futuro creada por **otro** usuario (si la creó el propio solicitante, se permite).
- Bloquea si el owner actual tiene actividad (Task) en los últimos `activity_window_days` (30 días por defecto).
- Camino A (preferido): Task `Prospecting` en estado *Complete* + Task `First Contact Out` creadas por el **mismo usuario**, donde el *Assigned To* del FCO debe estar activo y tener uno de los títulos permitidos en [`fco_titles.json`](BOT_SLACK_SALESFORCE/fco_titles.json).
- Camino B (alternativo): Task `First Contact In` creada por el **mismo SDR solicitante**.
- Ventanas de tiempo distintas: `Prospecting` usa `activity_window_days_prospecting` (37 días por defecto, configurable), el resto usa `activity_window_days` (30 días).

**Equipos Partnership / Business Development / Customer Success** ([`_handle_non_sdr_record`](BOT_SLACK_SALESFORCE/services/reassignment.py#L481)):
- Mismos bloqueos de Opportunity y de actividad reciente del owner actual.
- Requiere Task `Prospecting` (Complete/Completed) **y** Task `Meeting Scheduled` (Complete/Completed o Not Started), **ambas asignadas al owner solicitante** (no basta con que existan, deben tener `OwnerId` = usuario solicitante).
- Caso especial: si ambas tareas (Prospecting y Meeting) están en `Not Started`, se rechaza explícitamente (no se asigna).

En ambos casos, si el registro ya pertenece al owner solicitado, se marca `processed` sin llamar al API de update (evita un PATCH innecesario).

### 5.4 Cliente Salesforce — `services/salesforce_client.py`

- Autenticación configurable: **OAuth Password Flow** (si hay `client_id`+`client_secret`) o **SOAP Login** (fallback, usando XML crudo con `xml.etree.ElementTree`).
- Reintenta automáticamente ante `401` (token expirado): limpia la sesión en memoria y reautentica una vez.
- Todas las consultas usan SOQL (`query_all`, con paginación vía `nextRecordsUrl`), con *quoting* manual de strings (`_soql_quote`) para evitar inyección SOQL básica.
- `get_task_type_field`: detecta dinámicamente si el campo "Type of Task" en `Task` es un campo custom (`Type_of_Task__c`, `Task_Type__c`) o el estándar `Type`, vía `describe` del objeto — hace el bot resiliente a diferencias de configuración del org de Salesforce.
- `resolve_object_type`: infiere el objeto (`Lead`/`Account`) por el prefijo del Salesforce ID (`00Q`=Lead, `001`=Account) si no viene explícito en la URL.

### 5.5 Parsing de URLs — `utils/url_parser.py`

Soporta URLs Lightning (`/lightning/r/{Object}/{Id}`) y Classic (`/{Id}` de 15-18 caracteres), validando que el host termine en `salesforce.com` o `force.com`.

---

## 6. BOT_SLACK_APOLLO

Archivo principal: [`BOT_SLACK_APOLLO/services/reassignment.py`](BOT_SLACK_APOLLO/services/reassignment.py)

### 6.1 Flujo

- Solo dispara si el texto contiene `"Tipo de Solicitud: Reasignacion de contacto Apollo"` (normalizado).
- `build_apollo_reassignment_config` fija `mode="records_by_requester_email"` y `allowed_record_types=("contact",)` — **actualmente este bot solo procesa contactos**, aunque el código soporta genéricamente `account` también (links de account se detectan pero se ignoran, reportando cuántos se ignoraron en el mensaje final).
- Extrae links de Apollo (`contacts`/`people`/`accounts`/`organizations`/`companies`, con hash-routing `app.apollo.io/#/...`) vía [`utils/url_parser.py`](BOT_SLACK_APOLLO/utils/url_parser.py).

### 6.2 Resolución del owner

Por defecto, igual que Salesforce: por el email de Slack del solicitante, buscando el usuario correspondiente en Apollo. Adicionalmente soporta **overrides manuales** en el texto del formulario:
- Campo explícito `OWNER_NAME:` / `OWNER_EMAIL:`.
- O heurística sobre el campo `Observaciones` del formulario, si contiene un nombre de owner "creíble" (no vacío, sin URLs/emails, no es una etiqueta de otro campo del formulario).

### 6.3 Validaciones antes de reasignar (`_evaluate_and_reassign`)

Para cada contacto (o account permitido):
1. No debe estar marcado *Don't Contact* / *Do not call* / *unsubscribed* / *opt out* (detección genérica recorriendo todo el payload de Apollo buscando esos términos en claves con valor truthy).
2. No debe tener status *Active Opportunity Really*.
3. Si es un contacto, la **empresa asociada** no debe tener status bloqueante: *Do not contact*, *Active Opportunity Really* o *Active*.
4. No debe tener *Last Ownership Assignment Date* dentro de los últimos `inactivity_threshold_days` (30 días por defecto).
5. Si ya pertenece al nuevo owner, se omite (no se llama al API).

Estas validaciones usan un recorrido genérico del JSON (`_walk_payload`) buscando por *nombre de campo normalizado*, lo que hace el bot tolerante a variaciones de esquema de Apollo, a costa de ser menos explícito/legible.

### 6.4 Cliente Apollo — `services/apollo_client.py`

- `get_all_users` pagina hasta 20 páginas de 100 usuarios (máx. 2000) para poder buscar por email/nombre/id en memoria — no hay endpoint de búsqueda exacta por email en Apollo, así que se trae todo el listado y se filtra localmente.
- `update_owner`: `PATCH /contacts/{id}` o `/accounts/{id}` con `{"owner_id": ...}`.
- La única validación de actividad activa es por `Last Ownership Assignment Date` (ver §6.3). El código muerto que existía para validar "actividad reciente del owner" por otra vía (`get_activities`, `owner_has_activity`/`owner_has_recent_main_activity`, `is_inactive` y sus helpers de tokenización) fue **eliminado** por no estar en uso.

---

## 7. Componentes compartidos — `shared/`

- **`app_config.py`**: lee `app_config.json` (ubicado en la raíz del repo) y devuelve la sección pedida (`"apollo"` o `"salesforce"`), tolerando archivo faltante o JSON inválido (devuelve `{}` con un warning en el log, nunca revienta el arranque).
- **`slack_service.py`**: wrapper sobre `AsyncWebClient` con:
  - `get_user_email` (requiere scope `users:read.email`).
  - `add_reaction` / `remove_reaction` (idempotentes: ignoran `already_reacted` / `no_reaction`).
  - `post_message` / `post_blocks`.
  - `has_bot_reply_in_thread` / `already_finalized`: mecanismo de **idempotencia** — antes de reprocesar un formulario, se verifica si ya tiene reacción final (✅/❌) o si el bot ya respondió en el hilo (comparando `bot_id`, para no confundirse con la respuesta automática del propio Slack Workflow "Tu solicitud fue recibida...").

`BOT_SLACK_APOLLO/services/reassignment.py`, `BOT_SLACK_APOLLO/main.py` y `BOT_SLACK_SALESFORCE/services/reassignment.py` importan esta clase directamente desde `shared.slack_service` (con fallback de `sys.path` para cuando cada bot corre standalone) e inyectan su propio `settings.slack_bot_token` al instanciarla — ya **no existe** una copia local de `slack_service.py` por bot.

---

## 8. Configuración: secretos vs. no-sensible

El proyecto separa explícitamente:

| Tipo | Dónde vive | Ejemplos |
|---|---|---|
| **Secretos** | Variables de entorno (`.env` local / Environment Variables en Vercel) | `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `APOLLO_API_KEY`, `SALESFORCE_CLIENT_ID/SECRET`, `SALESFORCE_USERNAME/PASSWORD/SECURITY_TOKEN` |
| **No sensible** | [`app_config.json`](app_config.json) (raíz del repo) | `request_channel_id` (solo Apollo), `base_url`, `activity_window_days`, `inactivity_threshold_days`, overrides de test |

Cada bot tiene su **propio `.env`** (`BOT_SLACK_APOLLO/.env`, `BOT_SLACK_SALESFORCE/.env`), ambos excluidos de git (ver `.gitignore`). El repo trae [`.env.example`](.env.example) como plantilla única en la raíz con **todas** las variables (compartidas + de ambos sistemas externos).

> Nota: la sección `"salesforce"` de `app_config.json` ya no incluye `request_channel_id`/`test_channel_id` — se eliminaron porque el bot Salesforce nunca los leía (ni el router raíz ni su `main.py` standalone filtran por canal). El campo `apollo.account_email` sigue vacío y sin uso confirmado; no se tocó por no estar dentro del alcance de esta limpieza.

---

## 9. Despliegue en Vercel

### 9.1 Resumen del setup

El repositorio está vinculado directamente a un **proyecto de Vercel** (deploy por Git integration: cada push a `main` en GitHub dispara un build/deploy automático). Componentes relevantes:

- **[`vercel.json`](vercel.json)**: contenido `{}` — no hay configuración explícita de builds/routes/functions; Vercel usa su **auto-detección** para proyectos Python (detecta `api/*.py` como Serverless Functions vía el runtime `@vercel/python`).
- **[`api/index.py`](api/index.py)**: es el **entry point real** que Vercel invoca. Es un wrapper defensivo:
  1. Agrega la raíz del repo a `sys.path` para poder importar `main`.
  2. Intenta `from main import app`.
  3. **Si falla el import** (por ejemplo, falta una dependencia o hay un error de sintaxis), en vez de que el deploy quede en un 500 opaco, crea una app FastAPI mínima que responde con el **traceback completo** en cualquier ruta (`GET/POST/PUT/DELETE/PATCH` en `/` y `/{path:path}`). Esto es deliberado: facilita depurar errores de import directamente pegando la URL en el navegador, sin necesitar acceso a los logs de Vercel.
- **[`requirements.txt`](requirements.txt)** en la raíz: es el que Vercel usa para instalar dependencias del build (Vercel busca `requirements.txt` en la raíz del proyecto). Contiene FastAPI, uvicorn, slack-sdk, httpx, pydantic, etc. — nota que `uvicorn` normalmente no es necesario en el entorno serverless de Vercel (Vercel invoca la app ASGI directamente), pero no genera conflicto, solo peso extra en el build.

### 9.2 Flujo de request en producción (Vercel)

```
Slack Events API → https://<dominio-vercel>/slack/events  (o /events)
        │
        ▼
Vercel enruta automáticamente cualquier request a /api/* según
convención de carpeta, PERO como no hay vercel.json con rewrites,
Vercel también sirve la función de api/index.py para rutas que
coinciden con las que expone la app FastAPI (Vercel Python runtime
monta el ASGI app completo, respetando las rutas internas de FastAPI:
/health, /slack/events, /events).
        │
        ▼
api/index.py → importa main.app (FastAPI) → procesa igual que local
```

En otras palabras: **no hace falta** que la URL de Slack apunte a `/api/index`; Vercel expone las rutas tal como las define la app FastAPI internamente (`/slack/events`, `/events`, `/health`), gracias a que `api/index.py` re-exporta el objeto `app` completo.

### 9.3 Variables de entorno requeridas en Vercel

Configurar en **Project Settings → Environment Variables** (no se suben `.env` a git):

```
SLACK_BOT_TOKEN=xoxb-...
SLACK_SIGNING_SECRET=...
APOLLO_API_KEY=...

# Salesforce — Opción A (OAuth, recomendado)
SALESFORCE_CLIENT_ID=...
SALESFORCE_CLIENT_SECRET=...
SALESFORCE_USERNAME=...
SALESFORCE_PASSWORD=...
SALESFORCE_SECURITY_TOKEN=...

# Salesforce — Opción B (SOAP, alternativa si no se usa OAuth)
# Mismas SALESFORCE_USERNAME/PASSWORD/SECURITY_TOKEN, sin CLIENT_ID/SECRET
```

Consideraciones importantes:
- **`SLACK_SIGNING_SECRET` debe ser el mismo valor** en el contexto que usan ambos bots (el router raíz instancia **un solo** `SignatureVerifier`, tomando el de Salesforce con fallback al de Apollo — ver [§4](#4-router-raíz--mainpy)). Esto es intencional: ambos bots comparten siempre el mismo Slack App, así que basta con definir las variables una sola vez con los mismos valores en ambos `.env`.
- El **scope de Slack `users:read.email`** es obligatorio en el Slack App — sin él, `get_user_email` falla y ambos bots reportan error de "no se pudo obtener el email del solicitante".
- `app_config.json` **no** se configura por variables de entorno — se edita directamente en el repo y se despliega vía git push (cambiar un `request_channel_id` o un `activity_window_days` implica un commit + deploy, no un cambio de env var en el dashboard de Vercel).

### 9.4 Registrar la Request URL en Slack

En la configuración del Slack App (Event Subscriptions):

```
https://<dominio-de-produccion-vercel>/slack/events
```

Al guardar, Slack envía el `url_verification` challenge — el router lo responde **antes** de validar la firma (ver §4), por lo que funciona incluso en el primer deploy sin variables de entorno configuradas todavía. Una vez las env vars estén cargadas, las siguientes requests sí exigen firma válida.

### 9.5 Desarrollo local / pruebas con ngrok

Cada carpeta (`raíz`, `BOT_SLACK_APOLLO`, `BOT_SLACK_SALESFORCE`) incluye su propio `ngrok.exe` — indica que el flujo de prueba local típico es:

```bash
# Levantar el router unificado
uvicorn main:app --host 0.0.0.0 --port 8000

# En otra terminal, exponerlo públicamente para que Slack pueda llegar
ngrok.exe http 8000
```

Y apuntar temporalmente la Request URL del Slack App a la URL de ngrok mientras se prueba, antes de mergear a `main` y dejar que Vercel tome el deploy de producción.

### 9.6 Despliegue de los bots por separado (legado)

Cada bot (`BOT_SLACK_APOLLO/main.py`, `BOT_SLACK_SALESFORCE/main.py`) sigue siendo una app FastAPI standalone funcional — útil si en algún momento se necesita desacoplar el despliegue (por ejemplo, si un bot requiere un plan/región distinta en Vercel, o si se quiere aislar fallos). El [README_DESPLIEGUE_UNIFICADO.md](README_DESPLIEGUE_UNIFICADO.md) aclara que, usando el router raíz, **no es necesario** desplegar esos `main.py` por separado — es la vía recomendada actual.

---

## 10. Git / control de versiones

- Remote: `https://github.com/Jacksondg712/BOT_ASSIGNMENTS.git`
- Rama principal: `main` (sincronizada con `origin/main`)
- Existe una rama de respaldo: `respaldo-antes-de-eliminar-e517c06` (snapshot previo a alguna limpieza/eliminación de código).
- Historial reciente refleja iteración activa sobre reglas de negocio y *hardening* de la idempotencia/manejo de errores:
  - `feat: permitir reasignacion de Account si el solicitante creo la oportunidad futura`
  - `fix: has_bot_reply_in_thread no confundir Slack Workflow reply con nuestro bot`
  - `fix: prevenir race condition de eventos duplicados de Slack con _PROCESSING_KEYS`
  - `feat(salesforce): agregar camino B de validacion SDR con First Contact In`
  - `fix: manejar CancelledError de Vercel y agregar logging detallado a Salesforce`

Esto confirma que el entorno serverless de Vercel (que puede cancelar tareas en background al finalizar la función) fue una fuente real de bugs — de ahí el manejo explícito de `asyncio.CancelledError` en `BOT_SLACK_APOLLO/main.py` (`asyncio.shield` para garantizar que la reacción de error se postee incluso si Vercel corta la ejecución).

---

## 11. Testing

- `BOT_SLACK_APOLLO/tests/`: `test_owner_email_override.py`, `test_url_parser.py`
- `BOT_SLACK_SALESFORCE/tests/`: `test_detect_team.py`, `test_owner_email_resolution.py`, `test_reassignment_validators.py`

Cubren principalmente parsing/detección y validadores puros — no hay tests de integración end-to-end contra las APIs externas (Salesforce/Apollo) ni contra Slack, lo cual es razonable dado que ambos requieren credenciales reales, pero implica que los flujos completos (`_process_request`, `handle_request`) solo se validan manualmente o en producción.

---

## 12. Puntos de atención / posibles mejoras

Resueltos en esta revisión (2026-09-23):

1. ✅ **`salesforce.request_channel_id`/`test_channel_id` vacíos y sin uso** — eliminados de `app_config.json` (sección `salesforce`) y de `BOT_SLACK_SALESFORCE/config.py`. Ningún flujo (router raíz ni `main.py` standalone) los leía.
2. ✅ **Duplicación de `slack_service.py`** — se eliminaron las copias locales (`BOT_SLACK_APOLLO/services/slack_service.py`, `BOT_SLACK_SALESFORCE/services/slack_service.py`, que en realidad eran subclases delgadas que solo inyectaban el token). Ahora `reassignment.py` de cada bot y `BOT_SLACK_APOLLO/main.py` importan `SlackService` directamente de `shared/slack_service.py` y la instancian con `SlackService(settings.slack_bot_token)`.
3. ✅ **Código muerto de actividad de owner en `apollo_client.py`** — eliminados `get_activities`, `is_inactive`, `owner_has_activity`, `owner_has_recent_main_activity` y sus helpers privados (`_extract_activity_datetime`, `_extract_activity_owner_tokens`, `_is_task_activity`, `_build_owner_match_tokens`, `_tokenize_match_value`), confirmados sin uso en `reassignment.py`. Se eliminó también `tests/test_activity_validation.py` (solo cubría ese código) y los stubs correspondientes en el `FakeApollo` de `test_owner_email_override.py`.
5. ✅ **`SignatureVerifier` único en el router raíz** — se confirmó que ambos bots siempre comparten el mismo Slack App, así que se simplificó `_get_slack_signing_secret` en `main.py`: ya no compara ni loguea un warning por posible mismatch entre secretos, solo usa el de Salesforce con fallback al de Apollo.

> Todos los tests existentes (14 en Apollo, 47 en Salesforce) siguen pasando tras estos cambios, y se verificó que tanto el router unificado (`main.py`) como los dos `main.py` standalone importan correctamente.

Pendientes (no se tocaron en esta pasada):

4. **`uvicorn` en `requirements.txt` de Vercel** — no aporta nada en el runtime serverless; no rompe nada, pero se puede quitar para builds más livianos.
6. **Sin tests de integración** para los flujos completos (`_process_request`) — quedan cubiertos solo por pruebas manuales en producción/ngrok.

---

*Generado automáticamente a partir del estado del repositorio al 2026-09-23. Sección 12 actualizada tras la limpieza de los puntos 1, 2, 3 y 5.*
