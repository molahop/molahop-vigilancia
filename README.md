# molahop-vigilancia

Vigilancia externa de MolaHop desde GitHub Actions: comprueba cada 10 minutos
desde fuera la web, Hoppy, el bot de WhatsApp y los latidos de los crons, y avisa
por Telegram si algo falla dos pases seguidos y cuando se recupera.

Es un repo **público** a propósito: así los minutos de Actions no cuentan. Por eso:

- En el código solo hay una URL, la de la web pública (`https://molahop.com/`).
  Todo lo demás (URLs internas, tokens, chat id) son **secrets** del repo: ver
  [SECRETS.md](SECRETS.md).
- Los logs de Actions también son públicos: `vigilar.py` solo imprime
  `nombre OK/MAL` y cuántos avisos mandó. El detalle va solo a Telegram.
- No hay disparador `pull_request`: nadie de fuera puede lanzar el workflow.

## Ficheros

- `.github/workflows/vigilancia.yml`: se lanza cada hora (`7 * * * *`) y cada
  ejecución da vueltas ~5 h 40 min comprobando cada 10 min (`--bucle-min 340`);
  `concurrency` impide dos a la vez. El cron de GitHub en un repo poco activo se
  retrasa horas: así basta con que arranque de vez en cuando. Estado entre
  ejecuciones en `actions/cache`. El job `mantener-vivo` hace un commit en
  `.keepalive` si el último tiene más de 30 días, para que GitHub no desactive
  el cron por inactividad (60 días). El job `relanzar` encadena: al acabar,
  lanza la siguiente por `workflow_dispatch` (el cron queda de respaldo).
- `relanzar.sh`: la cadena. Lee el interruptor `VIGILANCIA_EXTERNA_ACTIVA` justo
  antes, no relanza si ya hay una ejecución en cola y, si no consigue relanzar,
  avisa a Telegram («cadena de vigilancia rota»). **Parar la cadena**: poner la
  variable a `false` o cancelar la ejecución en curso.
- `vigilar.py`: la lógica (solo biblioteca estándar de Python 3).
- `tests/`: pruebas sin red (`gh`, `curl`, HTTP y Telegram son dobles): `python3 -m unittest discover -s tests -v`.

## Puesta en marcha

1. Crear los secrets de [SECRETS.md](SECRETS.md).
2. Crear la **variable** del repo `VIGILANCIA_EXTERNA_ACTIVA=true`. Sin ella el job
   no corre.
3. Lanzarlo una vez a mano con `bucle_min = 0` (Actions → Vigilancia externa →
   Run workflow) y mirar que el log dice `OK` en cada check.

Si una URL falta, ese check cuenta como caído y llega el aviso a Telegram (no se
salta en silencio). Sin `MONITOR_LATIDOS_TOKEN`, el check de latidos no se hace.

## Cosas a saber

- **GitHub desactiva los workflows programados de un repo público tras 60 días
  sin actividad** (manda un correo antes). `mantener-vivo` lo evita; si aun así
  pasara, se reactiva desde la pestaña Actions. Quien vigila al vigilante es el parte diario del
  servidor: cuenta los pases de las últimas 24 h y marca ⛔ si son 0.
- Si Telegram no responde, el run sale en rojo y GitHub manda su correo de fallo
  como segundo canal; el aviso se reintenta en el pase siguiente.
