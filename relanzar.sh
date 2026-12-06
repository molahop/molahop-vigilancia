#!/usr/bin/env bash
# Encadena la vigilancia: al acabar una ejecución, lanza la siguiente por
# workflow_dispatch (el cron horario queda de respaldo). Lo llama el job
# `relanzar` de .github/workflows/vigilancia.yml.
#
# Reglas (Marcos, 6-dic-2026):
#   1. Interruptor: VIGILANCIA_EXTERNA_ACTIVA tiene que ser «true» JUSTO ANTES de
#      relanzar. Se lee en vivo por la API; si el token no puede leerla, vale el
#      valor con el que arrancó esta ejecución (y la siguiente vuelve a
#      comprobarlo al arrancar: con «false» no hace nada ni relanza).
#   2. Nunca dos cadenas: si ya hay una ejecución esperando en la cola, NO se
#      relanza (esa ya sigue la cadena). Con concurrency, GitHub además solo
#      guarda una en espera: como mucho, una corriendo y una en cola.
#   3. Si el relanzamiento falla (3 intentos), aviso a Telegram: «cadena de
#      vigilancia rota». El cron horario sigue de respaldo.
#
# Entorno: GH_TOKEN, REPO, RUN_ID, ACTIVA_INICIO, TELEGRAM_BOT_TOKEN y
# TELEGRAM_ALERT_CHAT_ID (opcionales). WORKFLOW (por defecto vigilancia.yml),
# BUCLE_MIN (340), ESPERA_REINTENTO_S (20).
set -uo pipefail

WORKFLOW="${WORKFLOW:-vigilancia.yml}"
BUCLE_MIN="${BUCLE_MIN:-340}"
ESPERA="${ESPERA_REINTENTO_S:-20}"
: "${REPO:?falta REPO}" "${RUN_ID:?falta RUN_ID}"

avisar() {
  local txt="$1"
  if [ -z "${TELEGRAM_BOT_TOKEN:-}" ] || [ -z "${TELEGRAM_ALERT_CHAT_ID:-}" ]; then
    echo "::error::sin secrets de Telegram: no se puede avisar"; return 1
  fi
  # El token va por stdin (-K -), nunca en la línea de comandos ni en el log.
  printf 'url = "https://api.telegram.org/bot%s/sendMessage"\ndata-urlencode = "chat_id=%s"\ndata-urlencode = "text=%s"\n' \
    "$TELEGRAM_BOT_TOKEN" "$TELEGRAM_ALERT_CHAT_ID" "$txt" | curl -sS -m 15 -o /dev/null -f -K - \
    || { echo "::error::no se pudo avisar a Telegram"; return 1; }
}

# 1. Interruptor
if valor=$(gh api "repos/$REPO/actions/variables/VIGILANCIA_EXTERNA_ACTIVA" -q .value 2>/dev/null); then
  fuente="leído ahora"
else
  valor="${ACTIVA_INICIO:-}"; fuente="valor al arrancar esta ejecución (la API no deja leerlo)"
fi
echo "interruptor VIGILANCIA_EXTERNA_ACTIVA=$valor ($fuente)"
if [ "$valor" != "true" ]; then
  echo "cadena PARADA por el interruptor: no se relanza"
  exit 0
fi

# 2. ¿Ya hay una en cola? (pending = esperando por concurrency)
en_cola=0
for estado in pending queued waiting; do
  if n=$(gh api "repos/$REPO/actions/workflows/$WORKFLOW/runs?status=$estado&per_page=20" \
           -q "[.workflow_runs[] | select(.id != $RUN_ID)] | length" 2>/dev/null); then
    en_cola=$(( en_cola + n ))
  else
    # Sin poder mirar, se relanza igual: con concurrency una nueva en espera
    # sustituye a la anterior, así que nunca hay más de una en cola.
    echo "::warning::no se pudo consultar las ejecuciones en estado $estado; se relanza igual"
  fi
done
if [ "$en_cola" -gt 0 ]; then
  echo "ya hay $en_cola ejecución(es) en cola: esa sigue la cadena, no se relanza"
  exit 0
fi

# 3. Relanzar
for intento in 1 2 3; do
  if gh workflow run "$WORKFLOW" -R "$REPO" --ref main -f bucle_min="$BUCLE_MIN"; then
    echo "relanzada la siguiente ejecución (bucle de $BUCLE_MIN min)"
    exit 0
  fi
  echo "::warning::falló el relanzamiento (intento $intento)"
  [ "$intento" -lt 3 ] && sleep "$ESPERA"
done

echo "::error::cadena de vigilancia rota: no se pudo relanzar"
avisar "⛔ Vigilancia externa: cadena de vigilancia rota. No se pudo relanzar tras la ejecución $RUN_ID. Sigue el cron horario de respaldo (poco fiable). Mirar https://github.com/$REPO/actions"
exit 1
