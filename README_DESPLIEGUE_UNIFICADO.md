# Despliegue unificado Slack Salesforce/Apollo

Este punto de entrada permite desplegar la carpeta raiz y usar un solo endpoint de Slack:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

En Slack, configura la Request URL de Events como:

```text
https://TU-DOMINIO/slack/events
```

El router lee el campo `Tipo de Solicitud` del formulario:

- `Reasignacion Lead/Account` -> `BOT_SLACK_SALESFORCE`
- `Reasignacion de contacto Apollo` -> `BOT_SLACK_APOLLO`

El owner se resuelve desde el campo del formulario:

```text
Solicitud enviada por: @usuario
```

El bot toma el Slack ID mencionado, consulta su email real en Slack y busca el usuario por email en Salesforce o Apollo. Esto evita errores cuando el nombre visible en Slack es un apodo.

Las solicitudes que no coincidan con los tipos soportados, o que sean rechazadas por validaciones de Salesforce/Apollo, se copian al canal de revision manual:

```text
C0B4PUF4GTV
```

Notas de configuracion:

- Mantener un solo `.env` en la carpeta raiz del proyecto para tokens, secretos y credenciales.
- Mantener `settings.json` en la carpeta raiz para canales, URLs base y reglas operativas.
- Si ambos flujos usan el mismo formulario/canal de Slack, el `.env` raiz debe tener un `SLACK_SIGNING_SECRET` y un `SLACK_BOT_TOKEN` con permisos para reaccionar, leer email de usuario y responder en el canal.
- El bot necesita el scope de Slack `users:read.email`.
- Puedes cambiar el canal manual con `SLACK_MANUAL_REVIEW_CHANNEL_ID`.
- No es necesario desplegar `BOT_SLACK_SALESFORCE/main.py` ni `BOT_SLACK_APOLLO/main.py` por separado cuando se usa el router raiz.
