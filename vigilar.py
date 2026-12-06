#!/usr/bin/env python3
"""Vigilancia externa de MolaHop desde GitHub Actions (repo PUBLICO).

La lanza .github/workflows/vigilancia.yml cada 10 min (o cuando GitHub pueda:
los cron de Actions se retrasan y a veces se saltan pases). Mira desde FUERA lo
que el servidor no puede avisar de si mismo y los latidos de los crons:

  web       https://molahop.com/          200 tras redirecciones
  hoppy     secret VIGILANCIA_URL_HOPPY    200 y "status":"ok"
  bot       secret VIGILANCIA_URL_BOT      200 y "status":"ok"
  latidos   secret VIGILANCIA_URL_LATIDOS  (+ MONITOR_LATIDOS_TOKEN)
            200, JSON con "ok"; falla si hay alguno vencido

REPO PUBLICO: aqui no hay ni una URL interna, ni nombres de maquina, ni tokens,
ni chat ids. Todo eso llega por secrets (ver SECRETS.md). Y los logs de Actions
tambien son publicos: por stdout solo sale "nombre OK/MAL", nunca el detalle
(codigos, nombres de crons vencidos): el detalle va SOLO a Telegram.

Avisa a Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_ALERT_CHAT_ID) cuando un check
falla DOS pases seguidos, otra vez si en latidos aparece un vencido nuevo, y
cuando se recupera (solo si se habia avisado de la caida). Una URL sin
configurar cuenta como fallo (se avisa), no se salta en silencio. Excepcion:
sin MONITOR_LATIDOS_TOKEN el check de latidos no se hace.

El estado entre pases es un JSON pequeno (`--estado`), que el workflow guarda
con actions/cache. Si se pierde, se empieza de cero.

User-Agent de navegador normal: un UA vacio o de script lo puede rechazar el
proxy delante de los servicios.

Salida: 0 aunque algo este caido (eso va por Telegram); 1 solo si NO se pudo
avisar a Telegram de algo que habia que avisar, para que el run salga en rojo
y GitHub mande su correo como segundo canal. Nunca imprime tokens ni URLs.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TIMEOUT = 20
FALLOS_PARA_AVISAR = 2

# (nombre, URL fija o None, variable de entorno con la URL, tipo). Solo la web
# publica va en el codigo; el resto llega por secrets.
CHECKS = (
    ("web", "https://molahop.com/", None, "html"),
    ("hoppy", None, "VIGILANCIA_URL_HOPPY", "status_ok"),
    ("bot", None, "VIGILANCIA_URL_BOT", "status_ok"),
    ("latidos", None, "VIGILANCIA_URL_LATIDOS", "latidos"),
)
NOMBRE = {"web": "molahop.com", "hoppy": "Hoppy", "bot": "bot de WhatsApp",
          "latidos": "latidos de los crons"}


# ── HTTP ────────────────────────────────────────────────────────────────────

def http_get(url: str, cabeceras: dict | None = None) -> tuple[int, str]:
    """(código, cuerpo). Código 0 = no hubo respuesta (DNS, TLS, timeout)."""
    h = {"User-Agent": UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
         "Accept-Language": "es-ES,es;q=0.9"}
    h.update(cabeceras or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=TIMEOUT) as r:
            return r.status, r.read(512 * 1024).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:
        return 0, type(e).__name__


def evaluar(tipo: str, codigo: int, cuerpo: str) -> tuple[bool, str, list[str]]:
    """(ok, detalle, vencidos)."""
    if codigo == 0:
        return False, "sin respuesta (%s)" % cuerpo, []
    if codigo != 200:
        return False, "HTTP %d" % codigo, []
    if tipo == "html":
        return True, "", []
    try:
        d = json.loads(cuerpo)
    except ValueError:
        return False, "200 pero no es JSON", []
    if tipo == "status_ok":
        return (d.get("status") == "ok"), ("" if d.get("status") == "ok" else "status=%r" % d.get("status")), []
    vencidos = [str(x) for x in d.get("vencidos") or []]
    if not isinstance(d.get("ok"), bool):
        return False, "respuesta de latidos sin 'ok'", []
    if d["ok"]:
        return True, "", []
    edades = {l.get("nombre"): l for l in d.get("latidos") or [] if isinstance(l, dict)}
    partes = []
    for n in vencidos:
        l = edades.get(n) or {}
        partes.append("%s (último OK: %s)" % (n, l.get("ultima_ok") or "nunca"))
    return False, "vencidos: " + ", ".join(partes), vencidos


def comprobar(get=http_get, token: str = "", entorno=None) -> dict[str, dict]:
    env = os.environ if entorno is None else entorno
    out = {}
    for nombre, fija, variable, tipo in CHECKS:
        if nombre == "latidos" and not token:
            continue  # sin MONITOR_LATIDOS_TOKEN: check apagado (aún sin instalar)
        url = fija or env.get(variable, "").strip()
        if not url:
            # Sin URL no se salta en silencio: cuenta como fallo y se avisa.
            out[nombre] = {"ok": False, "detalle": "sin URL (secret %s vacío)" % variable, "vencidos": []}
            continue
        cab = {"Authorization": "Bearer " + token} if nombre == "latidos" else None
        codigo, cuerpo = get(url, cab)
        ok, detalle, vencidos = evaluar(tipo, codigo, cuerpo)
        out[nombre] = {"ok": ok, "detalle": detalle, "vencidos": vencidos}
    return out


# ── Estado y transiciones ───────────────────────────────────────────────────

def decidir(estado: dict, resultados: dict, ahora: float) -> tuple[dict, list[str]]:
    """(estado nuevo, mensajes a mandar). Puro: sin red."""
    nuevo = {"version": 1, "checks": {}}
    mensajes = []
    previo_checks = (estado or {}).get("checks") or {}
    for nombre, r in resultados.items():
        p = dict(previo_checks.get(nombre) or {})
        fallos = int(p.get("fallos") or 0)
        avisado = bool(p.get("avisado"))
        vencidos_avisados = list(p.get("vencidos_avisados") or [])
        if r["ok"]:
            if avisado:
                desde = p.get("desde")
                dur = " tras %d min" % ((ahora - desde) // 60) if desde else ""
                mensajes.append("✅ RECUPERADO · %s%s" % (NOMBRE[nombre], dur))
            nuevo["checks"][nombre] = {"fallos": 0, "avisado": False}
            continue
        fallos += 1
        desde = p.get("desde") or ahora
        # Sin "detalle" en el estado: la caché no guarda más de lo necesario.
        c = {"fallos": fallos, "avisado": avisado, "desde": desde,
             "vencidos_avisados": vencidos_avisados}
        if not avisado and fallos >= FALLOS_PARA_AVISAR:
            mensajes.append("🚨 CAÍDO · %s: %s\n(%d comprobaciones seguidas desde GitHub Actions)"
                            % (NOMBRE[nombre], r["detalle"], fallos))
            c["avisado"] = True
            c["vencidos_avisados"] = list(r["vencidos"])
        elif avisado and r["vencidos"]:
            nuevos = [v for v in r["vencidos"] if v not in vencidos_avisados]
            if nuevos:
                mensajes.append("🚨 Latido vencido también: %s\n%s" % (", ".join(nuevos), r["detalle"]))
                c["vencidos_avisados"] = sorted(set(vencidos_avisados) | set(nuevos))
        nuevo["checks"][nombre] = c
    # Un check que deja de comprobarse (p. ej. latidos sin token) se olvida.
    return nuevo, mensajes


# ── Telegram ────────────────────────────────────────────────────────────────

def enviar_telegram(token: str, chat: str, texto: str) -> bool:
    datos = urllib.parse.urlencode({"chat_id": chat, "text": texto, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=datos, method="POST",
                                 headers={"User-Agent": UA})
    for intento in range(3):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                if json.loads(r.read().decode() or "{}").get("ok"):
                    return True
        except urllib.error.HTTPError as e:
            print("Telegram HTTP %d" % e.code, file=sys.stderr)
            if 400 <= e.code < 500 and e.code != 429:
                return False
        except Exception as e:
            print("Telegram: %s" % type(e).__name__, file=sys.stderr)
        time.sleep(3 * (intento + 1))
    return False


def un_pase(ruta_estado: str, get, emisor, env, ahora: float) -> int:
    """Una comprobación completa: lee el estado, mira, avisa y guarda. 0/1 como main."""
    try:
        with open(ruta_estado, encoding="utf-8") as f:
            estado = json.load(f)
    except (OSError, ValueError):
        estado = {}
    resultados = comprobar(get, env.get("MONITOR_LATIDOS_TOKEN", "").strip(), env)
    nuevo, mensajes = decidir(estado, resultados, ahora)
    # Log PUBLICO: solo nombre y OK/MAL. El detalle va únicamente a Telegram.
    print(datetime.fromtimestamp(ahora, timezone.utc).strftime("-- %H:%M UTC"))
    for n, r in resultados.items():
        print("%-8s %s" % (n, "OK" if r["ok"] else "MAL"))
    token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_ALERT_CHAT_ID", "").strip()
    sin_entregar = 0
    for m in mensajes:
        texto = m + "\n" + datetime.fromtimestamp(ahora, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if not (token and chat and emisor(token, chat, texto)):
            sin_entregar += 1
    print("avisos: %d, sin entregar: %d" % (len(mensajes), sin_entregar), flush=True)
    if sin_entregar:
        # Sin entregar: se deja el estado ANTERIOR para que el siguiente pase lo reintente.
        print("::error::%d aviso(s) sin entregar a Telegram" % sin_entregar)
        nuevo = estado or {}
    with open(ruta_estado, "w", encoding="utf-8") as f:
        json.dump(nuevo, f, ensure_ascii=False)
    return 1 if sin_entregar else 0


def main(argv=None, get=http_get, emisor=enviar_telegram, entorno=None, reloj=time.time,
         dormir=time.sleep) -> int:
    """Un pase, o varios seguidos con --bucle-min.

    Con --bucle-min N el proceso comprueba cada --intervalo-s segundos durante N
    minutos. Así no dependemos de que el cron de GitHub arranque a su hora: en
    un repo nuevo o con poca actividad se retrasa HORAS (el 5/6-dic-2026 hubo 5
    pases en 27 h). Una sola ejecución cubre casi 6 h, y el workflow se lanza
    cada hora con `concurrency`, así que en cuanto termina una entra la
    siguiente sin solaparse.
    """
    p = argparse.ArgumentParser()
    p.add_argument("--estado", required=True, help="fichero JSON del estado entre pases")
    p.add_argument("--bucle-min", type=float, default=0, help="minutos dando vueltas (0 = un pase)")
    p.add_argument("--intervalo-s", type=float, default=600, help="segundos entre pases dentro del bucle")
    a = p.parse_args(argv)
    env = os.environ if entorno is None else entorno
    inicio = reloj()
    fin = inicio + a.bucle_min * 60
    peor = 0
    while True:
        peor = max(peor, un_pase(a.estado, get, emisor, env, reloj()))
        siguiente = reloj() + a.intervalo_s
        if a.bucle_min <= 0 or siguiente > fin:
            return peor
        dormir(max(0.0, siguiente - reloj()))


if __name__ == "__main__":
    sys.exit(main())
