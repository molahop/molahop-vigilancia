"""Tests de la vigilancia externa. Sin red: HTTP y Telegram son dobles.

    python3 -m unittest discover -s tests -v

Las URLs de aquí son de mentira (.invalid): las de verdad van en secrets.
"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

RUTA = Path(__file__).resolve().parents[1] / "vigilar.py"
_spec = importlib.util.spec_from_file_location("vigilar_test", RUTA)
vg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vg)

OK_LAT = json.dumps({"ok": True, "vencidos": [], "latidos": []})
URLS = {"VIGILANCIA_URL_HOPPY": "https://panel.ejemplo.invalid/api/health",
        "VIGILANCIA_URL_BOT": "https://bot.ejemplo.invalid/health",
        "VIGILANCIA_URL_LATIDOS": "https://panel.ejemplo.invalid/api/latidos"}


class Red:
    def __init__(self):
        self.respuestas = {}
        self.pedidas = []

    def __call__(self, url, cab=None):
        self.pedidas.append((url, cab))
        for clave, r in self.respuestas.items():
            if clave in url:
                return r
        if "latidos" in url:
            return 200, OK_LAT
        if "health" in url:
            return 200, '{"status":"ok"}'
        return 200, "<html>"


class Tg:
    def __init__(self, ok=True):
        self.ok, self.textos = ok, []

    def __call__(self, token, chat, texto):
        self.textos.append(texto)
        return self.ok


class Pase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.estado = os.path.join(self.tmp.name, "estado.json")
        self.red, self.tg, self.t = Red(), Tg(), 1_800_000_000.0
        self.env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ALERT_CHAT_ID": "-1", "MONITOR_LATIDOS_TOKEN": "lat", **URLS}

    def tearDown(self):
        self.tmp.cleanup()

    def pase(self, minutos=10):
        self.t += minutos * 60
        return vg.main(["--estado", self.estado], get=self.red, emisor=self.tg, entorno=self.env,
                       reloj=lambda: self.t)

    def test_todo_bien_no_avisa_y_manda_ua_y_token(self):
        self.assertEqual(self.pase(), 0)
        self.assertEqual(self.tg.textos, [])
        lat = [c for u, c in self.red.pedidas if "latidos" in u][0]
        self.assertEqual(lat, {"Authorization": "Bearer lat"})

    def test_ua_de_navegador(self):
        self.assertIn("Mozilla/5.0", vg.UA)
        self.assertIn("Chrome/", vg.UA)

    def test_un_fallo_no_avisa_dos_si_y_luego_recupera(self):
        self.red.respuestas["bot.ejemplo.invalid"] = (0, "URLError")
        self.pase()
        self.assertEqual(self.tg.textos, [])
        self.pase()
        self.assertEqual(len(self.tg.textos), 1)
        self.assertIn("CAÍDO · bot de WhatsApp: sin respuesta (URLError)", self.tg.textos[0])
        self.pase()  # sigue caído: no repite
        self.assertEqual(len(self.tg.textos), 1)
        del self.red.respuestas["bot.ejemplo.invalid"]
        self.pase()
        self.assertIn("RECUPERADO · bot", self.tg.textos[1])
        self.assertIn("tras 30 min", self.tg.textos[1])
        self.pase()
        self.assertEqual(len(self.tg.textos), 2)

    def test_fallo_suelto_no_avisa_ni_al_volver(self):
        self.red.respuestas["panel.ejemplo.invalid/api/health"] = (502, "")
        self.pase()
        del self.red.respuestas["panel.ejemplo.invalid/api/health"]
        self.pase()
        self.assertEqual(self.tg.textos, [])

    def test_status_distinto_de_ok_es_fallo(self):
        self.assertFalse(vg.evaluar("status_ok", 200, '{"status":"degraded"}')[0])
        self.assertFalse(vg.evaluar("status_ok", 200, "<html>")[0])
        self.assertFalse(vg.evaluar("html", 503, "")[0])
        self.assertTrue(vg.evaluar("html", 200, "")[0])

    def test_latidos_vencidos_y_uno_nuevo_despues(self):
        lat = lambda v: (200, json.dumps({"ok": False, "vencidos": v,
                                          "latidos": [{"nombre": n, "ultima_ok": "2026-12-03T04:52:00Z"} for n in v]}))
        self.red.respuestas["latidos"] = lat(["cron-a"])
        self.pase(); self.pase()
        self.assertIn("vencidos: cron-a (último OK: 2026-12-03T04:52:00Z)", self.tg.textos[0])
        self.pase()
        self.assertEqual(len(self.tg.textos), 1)
        self.red.respuestas["latidos"] = lat(["cron-a", "cron-b"])
        self.pase()
        self.assertIn("Latido vencido también: cron-b", self.tg.textos[1])
        self.pase()
        self.assertEqual(len(self.tg.textos), 2)
        self.red.respuestas["latidos"] = (200, OK_LAT)
        self.pase()
        self.assertIn("RECUPERADO · latidos", self.tg.textos[2])

    def test_latidos_401_es_fallo(self):
        self.red.respuestas["latidos"] = (401, "")
        self.pase(); self.pase()
        self.assertIn("latidos de los crons: HTTP 401", self.tg.textos[0])

    def test_sin_token_de_latidos_no_se_comprueba(self):
        self.env["MONITOR_LATIDOS_TOKEN"] = ""
        self.pase()
        self.assertFalse(any("latidos" in u for u, _ in self.red.pedidas))

    def test_telegram_caido_sale_1_y_reintenta(self):
        self.red.respuestas["https://molahop.com/"] = (0, "timeout")
        self.tg.ok = False
        self.assertEqual(self.pase(), 0)
        self.assertEqual(self.pase(), 1)
        self.tg.ok = True
        self.assertEqual(self.pase(), 0)
        self.assertEqual(len(self.tg.textos), 2)  # el fallido y el reintento
        self.assertIn("CAÍDO · molahop.com", self.tg.textos[1])

    def test_estado_perdido_o_roto_empieza_de_cero(self):
        Path(self.estado).write_text("{roto")
        self.assertEqual(self.pase(), 0)
        self.assertEqual(json.loads(Path(self.estado).read_text())["checks"]["web"], {"fallos": 0, "avisado": False})

    def test_no_imprime_tokens(self):
        import io, contextlib
        self.red.respuestas["bot.ejemplo.invalid"] = (0, "x")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.env = {"TELEGRAM_BOT_TOKEN": "SECRETO1", "TELEGRAM_ALERT_CHAT_ID": "SECRETO2", "MONITOR_LATIDOS_TOKEN": "SECRETO3", **URLS}
            self.pase(); self.pase()
        self.assertNotIn("SECRETO", buf.getvalue())
        self.assertNotIn("SECRETO", Path(self.estado).read_text())

    def test_log_publico_sin_detalle_ni_urls(self):
        import io, contextlib
        lat = (200, json.dumps({"ok": False, "vencidos": ["cron-a"],
                                "latidos": [{"nombre": "cron-a", "ultima_ok": "2026-12-03"}]}))
        self.red.respuestas["latidos"] = lat
        self.red.respuestas["bot.ejemplo.invalid"] = (502, "")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.pase(); self.pase()
        salida = buf.getvalue()
        self.assertEqual(len(self.tg.textos), 2)  # el detalle sí va a Telegram
        self.assertIn("cron-a", "".join(self.tg.textos))
        for oculto in ("cron-a", "502", "ejemplo.invalid", "http"):
            self.assertNotIn(oculto, salida)
        self.assertIn("bot      MAL", salida)
        self.assertNotIn("cron-a", Path(self.estado).read_text().replace('"vencidos_avisados": ["cron-a"]', ""))
        self.assertNotIn("detalle", Path(self.estado).read_text())

    def test_url_sin_configurar_es_fallo_y_se_avisa(self):
        del self.env["VIGILANCIA_URL_BOT"]
        self.pase(); self.pase()
        self.assertFalse(any("bot.ejemplo" in u for u, _ in self.red.pedidas))
        self.assertIn("CAÍDO · bot de WhatsApp: sin URL (secret VIGILANCIA_URL_BOT vacío)", self.tg.textos[0])

    def test_en_el_codigo_solo_la_url_publica(self):
        import re
        urls = set(re.findall(r"https?://[^\s\"'%)]+", RUTA.read_text()))
        self.assertEqual(urls - {"https://api.telegram.org/bot"}, {"https://molahop.com/"})


if __name__ == "__main__":
    unittest.main()


class Bucle(unittest.TestCase):
    """--bucle-min: varios pases en una ejecución (el cron de GitHub se retrasa horas)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.estado = os.path.join(self.tmp.name, "estado.json")
        self.red, self.tg = Red(), Tg()
        self.t = [1_800_000_000.0]
        self.env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ALERT_CHAT_ID": "-1", **URLS}

    def tearDown(self):
        self.tmp.cleanup()

    def correr(self, minutos, intervalo=600, coste_pase=5):
        def reloj():
            return self.t[0]

        def get(url, cab=None):
            self.t[0] += coste_pase / 3  # cada petición tarda algo
            return self.red(url, cab)

        def dormir(s):
            self.dormidas.append(s)
            self.t[0] += s

        self.dormidas = []
        return vg.main(["--estado", self.estado, "--bucle-min", str(minutos), "--intervalo-s", str(intervalo)],
                       get=get, emisor=self.tg, entorno=self.env, reloj=reloj, dormir=dormir)

    def pases(self):
        return sum(1 for u, _ in self.red.pedidas if u == "https://molahop.com/")

    def test_sin_bucle_un_solo_pase(self):
        self.assertEqual(0, vg.main(["--estado", self.estado], get=self.red, emisor=self.tg, entorno=self.env,
                                    reloj=lambda: self.t[0], dormir=lambda s: self.fail("no debe dormir")))
        self.assertEqual(1, self.pases())

    def test_una_hora_cada_10_min_son_6_pases_y_no_se_pasa_del_limite(self):
        inicio = self.t[0]
        self.assertEqual(0, self.correr(60))
        self.assertEqual(6, self.pases())
        self.assertLessEqual(self.t[0] - inicio, 60 * 60, "no sigue más allá de --bucle-min")
        for s in self.dormidas:
            self.assertGreater(s, 590)  # el intervalo descuenta lo que tardó el pase

    def test_cubre_casi_6_horas(self):
        self.correr(340)
        self.assertEqual(34, self.pases())

    def test_la_caida_avisa_en_el_segundo_pase_dentro_del_mismo_proceso(self):
        self.red.respuestas["bot.ejemplo"] = (502, "")
        self.correr(30)
        caidas = [t for t in self.tg.textos if "CAÍDO" in t]
        self.assertEqual(1, len(caidas), self.tg.textos)
        self.assertIn("bot de WhatsApp", caidas[0])

    def test_telegram_caido_en_un_pase_hace_salir_1_aunque_sigan_pases(self):
        self.red.respuestas["bot.ejemplo"] = (502, "")
        self.tg.ok = False
        self.assertEqual(1, self.correr(30))
        self.assertGreaterEqual(self.pases(), 3)
