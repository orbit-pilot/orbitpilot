"""Lo que concede autoridad sobre los actuadores exige un toque FISICO (diseno de la pantalla
remota, seccion 6): un MouseEventRemoto (toque del movil) no acepta la peticion de modo ni
cambia SteerTorqueMode desde los selectores; el mismo toque fisico, si.

Cada UI en su proceso (`BIG` se lee al importar application.py). Los toques se ponen en
`gui_app._mouse_events`, que es lo que lee Widget._process_mouse_events en cada frame.
"""
import os
import subprocess
import sys

import pytest

from openpilot.common.basedir import BASEDIR

PRELUDIO = r'''
import json
import pyray as rl
rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)

from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.orbit.command_spec import ahora_mono
from openpilot.system.ui.lib.application import gui_app, MouseEvent, MouseEventRemoto, MousePos

prefijo = OpenpilotPrefix()
prefijo.__enter__()
p = Params()
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.widgets import Widget

gui_app.init_window("test toque fisico")
ui_state.update_params()
rt = rl.load_render_texture(gui_app.width, gui_app.height)
pila = gui_app._nav_stack


class Base(Widget):
  def __init__(self, hijo=None):
    super().__init__()
    self.hijo = hijo
    self.rect_hijo = rl.Rectangle(0, 100, gui_app.width, 300)

  def _render(self, rect):
    rl.draw_rectangle_rec(rect, rl.DARKGRAY)
    if self.hijo is not None:
      self.hijo.set_parent_rect(rect)
      self.hijo.render(self.rect_hijo)


def frames(n=10, eventos=()):
  for i in range(n):
    gui_app._mouse_events = list(eventos) if i == 0 else []
    ui_state.update()
    for tick in gui_app._nav_stack_ticks:
      tick()
    rl.begin_drawing()
    rl.begin_texture_mode(rt)
    rl.clear_background(rl.BLACK)
    for w in pila[-gui_app._nav_stack_widgets_to_render:]:
      w.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    rl.end_texture_mode()
    rl.end_drawing()
  assert gui_app._solo_fisico == 0


def toque(x, y, remoto, n=10):
  # apoyar y levantar en frames distintos, como el tactil a 60 Hz
  cls = MouseEventRemoto if remoto else MouseEvent
  t = rl.get_time()
  frames(1, [cls(MousePos(x, y), 0, True, False, True, t)])
  frames(n, [cls(MousePos(x, y), 0, False, True, False, t + 0.05)])


def centro(r):
  return r.x + r.width / 2, r.y + r.height / 2


def modo():
  return p.get("SteerTorqueMode", return_default=True)
'''

GRANDE = PRELUDIO + r'''
from openpilot.selfdrive.ui.widgets import orbit_aviso_peticion_modo as aviso_mod
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.orbit_sub_layouts.steer_mode import SteerModeRows, MODO_A_INDICE
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog

filas = SteerModeRows()
base = Base(filas._selector)
gui_app.push_widget(base)
aviso = aviso_mod.instalar()
aviso_mod.REFRESCO_S = 0.0
frames(3)

# Aviso de peticion de modo: Aceptar remoto no acepta; el mismo toque fisico, si.
p.put("OrbitSteerModeRequest", json.dumps({"v": 1, "id": "r1", "mode": 1, "apply_target": None,
                                          "deadline_mono": ahora_mono() + 60}), True)
frames()
assert pila[-1] is aviso and aviso._aceptar.enabled and aviso._aceptar.rect.width > 0
toque(*centro(aviso._aceptar.rect), remoto=True)
assert pila[-1] is aviso and modo() == 0 and p.get("OrbitCmdResult") is None
toque(*centro(aviso._aceptar.rect), remoto=False)
assert pila[-1] is not aviso and modo() == 1, (pila, modo())
assert json.loads(p.get("OrbitCmdResult"))["phase"] == "applied"
p.remove("OrbitCmdResult")
# Rechazar sigue valiendo en remoto (no concede nada)
p.put("OrbitSteerModeRequest", json.dumps({"v": 1, "id": "r2", "mode": 2, "apply_target": None,
                                          "deadline_mono": ahora_mono() + 60}), True)
frames()
toque(*centro(aviso._rechazar.rect), remoto=True)
assert pila[-1] is not aviso and json.loads(p.get("OrbitCmdResult"))["phase"] == "rejected" and modo() == 1

# Selector grande: volver a Comma es un paso aparte (fisico); despues, remoto no abre el dialogo de Jetson
p.put("SteerTorqueMode", 0, True)
filas.sync()
frames()
assert pila[-1] is base
accion = filas._selector.action_item
def boton(i):   # MultipleButtonActionSP: botones pegados desde rect.x
  return accion.rect.x + (i + 0.5) * accion.button_width, accion.rect.y + accion.rect.height / 2
jetson = MODO_A_INDICE[1]
toque(*boton(jetson), remoto=True)
assert pila[-1] is base and modo() == 0
toque(*boton(jetson), remoto=False)
dlg = pila[-1]
assert isinstance(dlg, ConfirmDialog) and dlg._solo_toque_fisico, pila
frames()
# Abierto fisicamente, el movil tampoco lo confirma
toque(*centro(dlg._confirm_button.rect), remoto=True)
assert pila[-1] is dlg and modo() == 0
toque(*centro(dlg._confirm_button.rect), remoto=False)
assert pila[-1] is base and modo() == 1, (pila, modo())
print("GRANDE_OK", flush=True)
'''

MICI = PRELUDIO + r'''
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.orbit_volante import VolanteLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.orbit_widgets import PaginaConfirmacion
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationCircleButton
from openpilot.selfdrive.ui.widgets import orbit_aviso_peticion_modo as aviso_mod

volante = VolanteLayoutMici()
jetson = volante._botones[1]
assert jetson._solo_toque_fisico and not volante._botones[0]._solo_toque_fisico
# La baldosa real del selector (su callback es el de VolanteLayoutMici), pintada a la vista:
# en el scroller horizontal queda fuera de los 536 px.
base = Base(jetson)
base.rect_hijo = rl.Rectangle(20, 30, 402, 180)
gui_app.push_widget(base)
frames(30)
toque(*centro(jetson.rect), remoto=True, n=30)
assert pila[-1] is base and modo() == 0, pila
toque(*centro(jetson.rect), remoto=False, n=30)
pag = pila[-1]
assert isinstance(pag, PaginaConfirmacion) and pag._solo_toque_fisico, pila
assert modo() == 0
gui_app.pop_widget()

# El aviso mici: el deslizador de aceptar es solo-fisico, el gesto atras (rechazar) no
aviso = aviso_mod.instalar()
aviso_mod.REFRESCO_S = 0.0
p.put("OrbitSteerModeRequest", json.dumps({"v": 1, "id": "m1", "mode": 1, "apply_target": None,
                                          "deadline_mono": ahora_mono() + 60}), True)
frames(120)
pag = aviso._pagina
assert pila[-1] is pag and not pag._solo_toque_fisico
assert [it for it in pag._scroller._items if isinstance(it, BigConfirmationCircleButton)][0]._solo_toque_fisico

# Un circulo de confirmar solo-fisico: el movil no abre su deslizador; el dedo si, y el
# deslizador que abre hereda la marca.
pulsado = []
circ = BigConfirmationCircleButton("desliza", gui_app.texture("icons_mici/setup/driver_monitoring/dm_check.png", 64, 64),
                                   lambda: pulsado.append(1))
circ._solo_toque_fisico = True
base = Base(circ)
base.rect_hijo = rl.Rectangle(100, 20, 180, 180)
gui_app.push_widget(base)
frames(120)
toque(*centro(circ.rect), remoto=True, n=30)
assert pila[-1] is base, pila
toque(*centro(circ.rect), remoto=False, n=30)
assert pila[-1] is not base and pila[-1]._solo_toque_fisico and type(pila[-1]).__name__ == "BigConfirmationDialog", pila
print("MICI_OK", flush=True)
'''


@pytest.mark.parametrize("big", [True, False], ids=["grande", "mici"])
def test_toque_remoto_no_concede_autoridad(big):
  env = dict(os.environ, OFFSCREEN="1", SCALE="1.0")
  env.pop("BIG", None)
  if big:
    env["BIG"] = "1"
  guion, marca = (GRANDE, "GRANDE_OK") if big else (MICI, "MICI_OK")
  r = subprocess.run([sys.executable, "-c", guion + "\nimport os\nos._exit(0)\n"], cwd=BASEDIR, env=env,
                     capture_output=True, text=True, timeout=300)
  assert r.returncode == 0 and marca in r.stdout, (r.stdout[-3000:] + r.stderr[-6000:])
