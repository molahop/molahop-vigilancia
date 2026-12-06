"""Tests de relanzar.sh (la cadena de la vigilancia). Sin red: `gh` y `curl` son dobles.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "relanzar.sh"

# gh de mentira. Lo controlan ficheros en $D:
#   var        valor de la variable; si no existe, la API responde 403
#   cola_<st>  nº de ejecuciones (distintas de la actual) en ese estado; «error» = falla
#   fallos_run nº de `gh workflow run` que fallan antes de funcionar
GH = r"""#!/usr/bin/env bash
echo "gh $*" >> "$D/llamadas"
case "$1 $2" in
  "api repos/x/y/actions/variables/VIGILANCIA_EXTERNA_ACTIVA")
    [ -f "$D/var" ] || { echo "HTTP 403" >&2; exit 1; }
    cat "$D/var"; exit 0 ;;
esac
if [ "$1" = api ]; then
  st=$(printf '%s' "$2" | sed -n 's/.*status=\([a-z]*\).*/\1/p')
  f="$D/cola_$st"
  [ -f "$f" ] || { echo 0; exit 0; }
  [ "$(cat "$f")" = error ] && { echo "HTTP 500" >&2; exit 1; }
  cat "$f"; exit 0
fi
if [ "$1 $2" = "workflow run" ]; then
  n=$(cat "$D/fallos_run" 2>/dev/null || echo 0)
  if [ "$n" -gt 0 ]; then echo $((n-1)) > "$D/fallos_run"; echo "HTTP 502" >&2; exit 1; fi
  echo relanzado >> "$D/relanzados"; exit 0
fi
exit 2
"""

CURL = r"""#!/usr/bin/env bash
cat > "$D/telegram"
echo "curl $*" >> "$D/llamadas"
[ -f "$D/telegram_falla" ] && exit 22
exit 0
"""


class Relanzar(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        bin_ = self.d / "bin"
        bin_.mkdir()
        for nombre, cuerpo in (("gh", GH), ("curl", CURL)):
            p = bin_ / nombre
            p.write_text(cuerpo)
            p.chmod(p.stat().st_mode | stat.S_IEXEC)
        self.env = {"PATH": f"{bin_}:/usr/bin:/bin", "D": str(self.d), "REPO": "x/y", "RUN_ID": "123",
                    "ACTIVA_INICIO": "true", "ESPERA_REINTENTO_S": "0",
                    "TELEGRAM_BOT_TOKEN": "tok-secreto-123", "TELEGRAM_ALERT_CHAT_ID": "-100"}

    def tearDown(self):
        self._tmp.cleanup()

    def _poner(self, nombre: str, valor: str):
        (self.d / nombre).write_text(valor)

    def _correr(self):
        return subprocess.run(["bash", str(SCRIPT)], env=self.env, capture_output=True, text=True, timeout=30)

    def _relanzados(self) -> int:
        f = self.d / "relanzados"
        return len(f.read_text().splitlines()) if f.exists() else 0

    def test_activa_y_sin_cola_relanza_una_vez(self):
        self._poner("var", "true")
        r = self._correr()
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)
        self.assertEqual(1, self._relanzados())
        self.assertIn("leído ahora", r.stdout)
        self.assertFalse((self.d / "telegram").exists())

    def test_interruptor_en_false_leido_en_vivo_no_relanza(self):
        self._poner("var", "false")  # aunque la ejecución arrancara con true
        r = self._correr()
        self.assertEqual(0, r.returncode)
        self.assertIn("PARADA por el interruptor", r.stdout)
        self.assertEqual(0, self._relanzados())

    def test_sin_permiso_para_leer_la_variable_usa_la_del_arranque(self):
        self.env["ACTIVA_INICIO"] = "false"
        r = self._correr()
        self.assertEqual(0, r.returncode)
        self.assertIn("valor al arrancar", r.stdout)
        self.assertEqual(0, self._relanzados())
        self.env["ACTIVA_INICIO"] = "true"
        self.assertEqual(0, self._correr().returncode)
        self.assertEqual(1, self._relanzados())

    def test_con_una_en_cola_no_relanza(self):
        self._poner("var", "true")
        for estado in ("pending", "queued", "waiting"):
            with self.subTest(estado=estado):
                for e in ("pending", "queued", "waiting"):
                    (self.d / f"cola_{e}").unlink(missing_ok=True)
                self._poner(f"cola_{estado}", "1")
                r = self._correr()
                self.assertEqual(0, r.returncode)
                self.assertIn("en cola", r.stdout)
                self.assertEqual(0, self._relanzados())

    def test_la_consulta_excluye_la_ejecucion_actual(self):
        self._poner("var", "true")
        self._correr()
        llamadas = (self.d / "llamadas").read_text()
        self.assertIn("select(.id != 123)", llamadas)

    def test_si_no_puede_mirar_la_cola_relanza_igual(self):
        self._poner("var", "true")
        self._poner("cola_pending", "error")
        r = self._correr()
        self.assertEqual(0, r.returncode)
        self.assertEqual(1, self._relanzados())

    def test_un_fallo_pasajero_se_reintenta_sin_avisar(self):
        self._poner("var", "true")
        self._poner("fallos_run", "2")
        r = self._correr()
        self.assertEqual(0, r.returncode, r.stdout)
        self.assertEqual(1, self._relanzados())
        self.assertFalse((self.d / "telegram").exists())

    def test_si_no_se_puede_relanzar_avisa_cadena_rota(self):
        self._poner("var", "true")
        self._poner("fallos_run", "3")
        r = self._correr()
        self.assertEqual(1, r.returncode)
        self.assertEqual(0, self._relanzados())
        aviso = (self.d / "telegram").read_text()
        self.assertIn("cadena de vigilancia rota", aviso)
        self.assertIn("chat_id=-100", aviso)
        # El token va por stdin, nunca en argv ni en la salida.
        llamadas = (self.d / "llamadas").read_text()
        self.assertNotIn("tok-secreto-123", llamadas)
        self.assertNotIn("tok-secreto-123", r.stdout + r.stderr)

    def test_si_telegram_tambien_falla_lo_dice_en_el_log(self):
        self._poner("var", "true")
        self._poner("fallos_run", "3")
        self._poner("telegram_falla", "x")
        r = self._correr()
        self.assertEqual(1, r.returncode)
        self.assertIn("no se pudo avisar a Telegram", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
