"""selfdrived no toca la red ORBIT.

selfdrived corre en SCHED_FIFO 53 a 100 Hz. Un cliente MQTT dentro (el antiguo espejo de
alertas) heredaba esa prioridad y su firma del JWT cogia el GIL ~100 ms: el bucle se paraba y
salia "System Lagging". Los eventos ya salen por la telemetria v2, desde el manager.

    Fuente ............... ningun import (tampoco dentro de funciones) de paho ni de un
                           openpilot.orbit.*_mqtt (conexion_mqtt y el antiguo espejo).
    Importacion .......... importar el modulo no arrastra paho ni conexion_mqtt.
"""
import ast
import subprocess
import sys
from pathlib import Path

from openpilot.common.basedir import BASEDIR

SELFDRIVED = Path(BASEDIR) / "selfdrive" / "selfdrived" / "selfdrived.py"


def _prohibido(nombre: str) -> bool:
  return (nombre == "paho" or nombre.startswith("paho.")
          or (nombre.startswith("openpilot.orbit.") and nombre.endswith("_mqtt")))


def test_selfdrived_no_importa_red_orbit():
  malos = []
  for nodo in ast.walk(ast.parse(SELFDRIVED.read_text())):
    if isinstance(nodo, ast.Import):
      malos += [(nodo.lineno, a.name) for a in nodo.names if _prohibido(a.name)]
    elif isinstance(nodo, ast.ImportFrom) and nodo.level == 0 and nodo.module:
      malos += [(nodo.lineno, f"{nodo.module}.{a.name}") for a in nodo.names
                if _prohibido(nodo.module) or _prohibido(f"{nodo.module}.{a.name}")]
  assert not malos, f"selfdrived.py importa red ORBIT: {malos}"


def test_importar_selfdrived_no_arrastra_paho():
  vigilados = ("paho", "paho.mqtt.client", "openpilot.orbit.conexion_mqtt")
  codigo = f"import sys, openpilot.selfdrive.selfdrived.selfdrived\nprint([m for m in {vigilados!r} if m in sys.modules])"
  r = subprocess.run([sys.executable, "-c", codigo], cwd=BASEDIR, capture_output=True, text=True, timeout=120)
  assert r.returncode == 0, r.stderr
  assert r.stdout.strip().splitlines()[-1] == "[]", r.stdout
