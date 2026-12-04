# Secrets y variables

Settings → Secrets and variables → Actions. Aquí solo van los **nombres**: los
valores no se escriben en ningún fichero del repo ni en el chat.

## Secrets

| Nombre | Qué es | Obligatorio |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Token del bot de Telegram que manda los avisos (el mismo que usan los avisos del servidor). | Sí |
| `TELEGRAM_ALERT_CHAT_ID` | Id del grupo de Telegram donde llegan los avisos. | Sí |
| `VIGILANCIA_URL_HOPPY` | URL completa del health de Hoppy. Debe responder 200 con `"status":"ok"`. | Sí |
| `VIGILANCIA_URL_BOT` | URL completa del health del bot de WhatsApp. Debe responder 200 con `"status":"ok"`. | Sí |
| `VIGILANCIA_URL_LATIDOS` | URL completa del endpoint de latidos de Hoppy (JSON con `ok`, `vencidos` y `latidos`). | Sí, si se pone el token de latidos |
| `MONITOR_LATIDOS_TOKEN` | Token de solo lectura del endpoint de latidos; el mismo valor que tiene Hoppy en su entorno. Va como `Authorization: Bearer`. Si falta, el check de latidos no se hace. | No |

## Variables

| Nombre | Valor | Para qué |
|---|---|---|
| `VIGILANCIA_EXTERNA_ACTIVA` | `true` | Interruptor: sin ella el job no corre. |
