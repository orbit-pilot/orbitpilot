"""Pantalla remota, lado ui (selfdrive/ui/orbit_pantalla.py + orbit_superficie.py).

Cada caso corre la ui real en un proceso aparte (`BIG` se lee al importar application.py y
gui_app es un singleton con una ventana). El guion hace de manager: publica `orbitPantallaCtl`
por un PubMaster real y lee `orbitPantalla` con un sub_sock, dentro del OPENPILOT_PREFIX del
conftest. ServerMonitor es el real pero sin red (se sustituyen sus sondeos).

Si ORBIT_PANTALLA_MUESTRAS apunta a un directorio, se guardan alli JPEG de muestra.
"""
import os
import subprocess
import sys

from openpilot.common.basedir import BASEDIR

PRELUDIO = r'''
import gc
import io
import json
import os
import time
import pyray as rl
rl.set_config_flags(rl.ConfigFlags.FLAG_WINDOW_HIDDEN)
from PIL import Image

from openpilot.common.params import Params
from openpilot.system.version import terms_version, training_version, terms_version_sp, sunnylink_consent_declined
p = Params()
p.put("DongleId", "0123456789abcdef")
p.put("HasAcceptedTerms", terms_version)
p.put("HasAcceptedTermsSP", terms_version_sp)
p.put("CompletedTrainingVersion", training_version)
p.put("CompletedSunnylinkConsentVersion", sunnylink_consent_declined)

from openpilot.selfdrive.ui.widgets import orbit_server
orbit_server.read_funnel = lambda: ("", 8443)   # sin red: con ip vacia los sondeos fallan al momento
orbit_server.read_broker = lambda: ("", 1883)

import cereal.messaging as messaging
from openpilot.system.ui.lib.application import gui_app, MouseEvent, MousePos
from openpilot.system.ui.widgets import Widget
from openpilot.selfdrive.ui.ui_state import ui_state, device
gui_app.init_window("test pantalla")
ui_state.update_params()
if gui_app.big_ui():
  from openpilot.selfdrive.ui.layouts.main import MainLayout
  fisica = MainLayout()
else:
  from openpilot.selfdrive.ui.mici.layouts.main import MiciMainLayout
  fisica = MiciMainLayout()

from openpilot.selfdrive.ui.orbit_pantalla import PantallaRemota
pantalla = PantallaRemota()
gui_app.add_post_frame_hook(pantalla.gancho)
ctl = messaging.PubMaster(["orbitPantallaCtl"])
sub = messaging.sub_sock("orbitPantalla", conflate=False)
MUESTRAS = os.environ.get("ORBIT_PANTALLA_MUESTRAS", "")
SID = "0123abcd4567ef89"
_gen = gui_app.render()
_ultimo_vivo = [0.0]
recibidos = []


def enviar(d):
  msg = messaging.new_message("orbitPantallaCtl")
  msg.orbitPantallaCtl.json = json.dumps(d)
  ctl.send("orbitPantallaCtl", msg)


def frame():
  next(_gen)
  ui_state.update()
  pantalla.dibujar_indicador()
  if pantalla.sid is not None and time.monotonic() - _ultimo_vivo[0] > 2:
    _ultimo_vivo[0] = time.monotonic()
    enviar({"k": "vivo", "sid": pantalla.sid})
  for m in messaging.drain_sock(sub):
    op = m.orbitPantalla
    recibidos.append((op.sid, op.seq, op.ancho, op.alto, op.superficie, bytes(op.jpeg), op.estado))


def esperar(cond, timeout=40.0, que=""):
  fin = time.monotonic() + timeout
  while time.monotonic() < fin:
    frame()
    if cond():
      return
  raise AssertionError("timeout esperando " + que)


def jpegs():
  return [r for r in recibidos if r[5]]


def nuevo_jpeg(timeout=20.0):
  n = len(jpegs())
  esperar(lambda: len(jpegs()) > n, timeout, "un fotograma nuevo")
  r = jpegs()[-1]
  return r, Image.open(io.BytesIO(r[5])).convert("RGB")


def toque(x, y, ancho, alto):
  enviar({"k": "ev", "sid": SID, "ev": [["d", x / ancho, y / alto, 0], ["u", x / ancho, y / alto, 60]]})


def centro(rect):
  return rect.x + rect.width / 2, rect.y + rect.height / 2


def guarda(nombre, r):
  if MUESTRAS:
    with open(os.path.join(MUESTRAS, nombre), "wb") as f:
      f.write(r[5])


class Marca(Widget):
  """Pinta de rojo SOLO el cuarto superior izquierdo: delata un fotograma volteado."""
  def _render(self, rect):
    rl.draw_rectangle_rec(rl.Rectangle(rect.x, rect.y, rect.width / 2, rect.height / 2), rl.RED)


def rojo(px):
  return px[0] > 200 and px[1] < 60 and px[2] < 60


def medidas():
  c, e = pantalla.ms_captura, pantalla.ms_codificacion
  print("MEDIDAS captura=%.1fms (n=%d) codificacion=%.1fms (n=%d)" % (c[0] / max(c[1], 1), c[1], e[0] / max(e[1], 1), e[1]), flush=True)
'''

GRANDE = PRELUDIO + r'''
from openpilot.selfdrive.ui.orbit_superficie import SuperficieGrande
assert not gui_app.big_ui() and (gui_app.width, gui_app.height) == (536, 240)
for _ in range(5):
  frame()
pila_fisica = list(gui_app._nav_stack)

enviar({"k": "inicio", "sid": SID, "sup": "grande", "q": "normal"})
esperar(lambda: pantalla.superficie is not None, que="superficie")
sup = pantalla.superficie
assert isinstance(sup, SuperficieGrande) and sup.monitores, sup.monitores
assert not any(m.pausado for m in sup.monitores)
# OrbitSplash encima unos segundos; despues, el MainLayout grande arriba de SU pila
esperar(lambda: type(sup.pila[-1]).__name__ == "MainLayout", que="fin del splash")
t0 = time.monotonic()
esperar(lambda: time.monotonic() - t0 > 1.5, que="cascada de entrada del home")
r, im = nuevo_jpeg()
r, im = nuevo_jpeg()
assert r[0] == SID and r[4] == "grande" and (r[2], r[3]) == (1080, 540) and im.size == (1080, 540), r[:5]
guarda("grande_home.jpg", r)
# la ui fisica no se entero de nada
assert gui_app._nav_stack == pila_fisica and (gui_app.width, gui_app.height) == (536, 240)
assert not gui_app.big_ui() and "big_ui" not in gui_app.__dict__

# Orientacion: una marca roja arriba a la izquierda en la pila virtual
marca = Marca()
sup.pila.append(marca)
r, im = nuevo_jpeg()
assert rojo(im.getpixel((100, 60))) and not rojo(im.getpixel((100, 480))) and not rojo(im.getpixel((900, 60))), \
  (im.getpixel((100, 60)), im.getpixel((100, 480)))
# Con la marca sola arriba la imagen no cambia: latido (jpeg vacio) en vez de fotogramas
n = len(recibidos)
esperar(lambda: any(not x[5] and not x[6] for x in recibidos[n:]), timeout=10, que="latido")
assert all(not x[5] for x in recibidos[n:]), "fotogramas identicos no se reenvian"
sup.pila.remove(marca)
r, im = nuevo_jpeg()

# Toques: ajustes -> panel Toggles -> IsMetric (un Param real)
from openpilot.selfdrive.ui.layouts.sidebar import SETTINGS_BTN
from openpilot.selfdrive.ui.layouts.main import MainState
from openpilot.selfdrive.ui.layouts.settings import settings as OP
grande = sup.layout
toque(*centro(SETTINGS_BTN), 2160, 1080)
esperar(lambda: grande._current_mode == MainState.SETTINGS, timeout=10, que="ajustes grandes")
ajustes = grande._layouts[MainState.SETTINGS]
esperar(lambda: ajustes._panels[OP.PanelType.TOGGLES].button_rect.width > 0, timeout=10, que="rail de ajustes")
time.sleep(0.4)   # animacion del panel
toque(*centro(ajustes._panels[OP.PanelType.TOGGLES].button_rect), 2160, 1080)
esperar(lambda: ajustes._current_panel == OP.PanelType.TOGGLES, timeout=10, que="panel toggles")
toggles = ajustes._panels[OP.PanelType.TOGGLES].instance
esperar(lambda: "IsMetric" in toggles._tile_rects, timeout=10, que="baldosas")
time.sleep(0.4)
antes = p.get_bool("IsMetric")
toque(*centro(toggles._tile_rects["IsMetric"][0]), 2160, 1080)
esperar(lambda: p.get_bool("IsMetric") != antes, timeout=10, que="IsMetric cambiado")
r, im = nuevo_jpeg()
guarda("grande_ajustes.jpg", r)
assert gui_app._nav_stack == pila_fisica
medidas()

# fin: monitores de la superficie en pausa, sin sesion
enviar({"k": "fin", "sid": SID})
esperar(lambda: pantalla.sid is None, timeout=5, que="fin")
assert all(m.pausado for m in sup.monitores)
print("GRANDE_OK", flush=True)
rl.close_window()
os._exit(0)
'''

ESPEJO = PRELUDIO + r'''
from openpilot.selfdrive.ui.layouts.main import MainState
from openpilot.selfdrive.ui.layouts.sidebar import SETTINGS_BTN
assert gui_app.big_ui() and (gui_app.width, gui_app.height) == (2160, 1080)
assert gui_app._render_texture is None
esperar(lambda: gui_app._nav_stack[-1] is fisica, que="fin del splash fisico")

enviar({"k": "inicio", "sid": SID, "sup": "espejo", "q": "normal"})
esperar(lambda: pantalla.sid == SID, timeout=5, que="inicio")
assert gui_app._render_texture is not None and gui_app._textura_captura_propia
r, im = nuevo_jpeg()
r, im = nuevo_jpeg()
assert r[4] == "espejo" and im.size == (1080, 540), (r[:5], im.size)
guarda("espejo_grande.jpg", r)
assert pantalla.superficie is None   # el espejo no construye la interfaz virtual

# Orientacion: marca roja arriba a la izquierda en la pila fisica
marca = Marca()
gui_app.push_widget(marca)
r, im = nuevo_jpeg()
assert rojo(im.getpixel((100, 60))) and not rojo(im.getpixel((100, 480))), (im.getpixel((100, 60)), im.getpixel((100, 480)))
gui_app.pop_widget()

# Un toque del movil abre ajustes en la ui fisica
assert fisica._current_mode == MainState.HOME
toque(*centro(SETTINGS_BTN), 2160, 1080)
esperar(lambda: fisica._current_mode == MainState.SETTINGS, timeout=10, que="ajustes fisicos")
medidas()

enviar({"k": "fin", "sid": SID})
esperar(lambda: pantalla.sid is None, timeout=5, que="fin")
assert gui_app._render_texture is None and not gui_app._textura_captura_propia
for _ in range(5):
  frame()
print("ESPEJO_OK", flush=True)
rl.close_window()
os._exit(0)
'''

FUGAS = PRELUDIO + r'''
for _ in range(5):
  frame()   # el sub_sock se resincroniza con el publicador nuevo antes del primer mensaje
enviar({"k": "inicio", "sid": SID, "sup": "grande", "q": "normal"})
esperar(lambda: pantalla.superficie is not None and type(pantalla.superficie.pila[-1]).__name__ == "MainLayout", que="superficie")
pantalla._periodo = 0.0   # capturar en cada frame


class Cambia(Widget):
  """Algo distinto en cada frame para que cada captura se codifique y publique."""
  n = 0
  def _render(self, rect):
    Cambia.n += 1
    rl.draw_rectangle(int(Cambia.n * 7 % 2000), 300, 60, 60, rl.GREEN)


pantalla.superficie.pila.append(Cambia())


def tanda(n):
  for i in range(n):
    if i % 5 == 0:
      enviar({"k": "ev", "sid": SID, "ev": [["d", 0.9, 0.9, 0], ["m", 0.91, 0.9, 10], ["u", 0.91, 0.9, 20]]})
    frame()
    time.sleep(0.02)   # deja al codificador vaciar la cola


tanda(30)   # calentar: cachés de texto, texturas, imports perezosos
gc.collect()
gc.disable()
c0 = pantalla.ms_captura[1]
e0 = pantalla.ms_codificacion[1]
tanda(50)
basura = gc.collect()
gc.enable()
assert pantalla.ms_captura[1] - c0 >= 50, pantalla.ms_captura
assert pantalla.ms_codificacion[1] - e0 >= 20, pantalla.ms_codificacion
assert basura == 0, basura
print("FUGAS_OK", flush=True)
rl.close_window()
os._exit(0)
'''

ROBUSTEZ = PRELUDIO + r'''
for _ in range(5):
  frame()
pila_fisica = list(gui_app._nav_stack)
enviar({"k": "inicio", "sid": SID, "sup": "grande", "q": "ahorro"})
esperar(lambda: pantalla.superficie is not None, que="superficie")
nuevo_jpeg()


class Revienta(Widget):
  def _render(self, rect):
    rl.begin_scissor_mode(0, 0, 100, 100)
    raise RuntimeError("fallo forzado")


pantalla.superficie.pila.append(Revienta())
esperar(lambda: any(x[6] == "superficie_no_disponible" for x in recibidos), timeout=10, que="estado de error")
assert pantalla.sid is None and "grande" in pantalla.deshabilitadas
# gui_app y raylib restaurados
assert gui_app._nav_stack == pila_fisica and (gui_app.width, gui_app.height) == (536, 240)
assert "big_ui" not in gui_app.__dict__ and not gui_app.big_ui() and gui_app._mouse_events is not pantalla.superficie.eventos
assert rl.get_mouse_wheel_move() == 0 and not rl.is_mouse_button_down(rl.MouseButton.MOUSE_BUTTON_LEFT)
f0 = gui_app.frame
for _ in range(20):
  frame()
assert gui_app.frame >= f0 + 19

# La superficie grande queda deshabilitada; el espejo de la ui fisica sigue funcionando
n = len(recibidos)
enviar({"k": "inicio", "sid": SID, "sup": "grande", "q": "normal"})
esperar(lambda: any(x[6] == "superficie_no_disponible" for x in recibidos[n:]), timeout=10, que="sigue deshabilitada")
enviar({"k": "inicio", "sid": SID, "sup": "espejo", "q": "normal"})
r, im = nuevo_jpeg()
assert r[4] == "espejo" and im.size == (536, 240), (r[:5], im.size)
guarda("espejo_mici.jpg", r)
# la ui fisica pinta de verdad: el fotograma no es negro
assert max(im.convert("L").getextrema()) > 40
enviar({"k": "fin", "sid": SID})
esperar(lambda: pantalla.sid is None, timeout=5, que="fin")
print("ROBUSTEZ_OK", flush=True)
rl.close_window()
os._exit(0)
'''


def _corre(guion, marca, big=False):
  env = dict(os.environ, OFFSCREEN="1", SCALE="1.0")
  env.pop("BIG", None)
  if big:
    env["BIG"] = "1"
  r = subprocess.run([sys.executable, "-c", guion], cwd=BASEDIR, env=env, capture_output=True, text=True, timeout=300)
  assert r.returncode == 0 and marca in r.stdout, (r.stdout[-3000:] + r.stderr[-6000:])
  return r.stdout


def test_grande_en_mici_fotogramas_y_toques_que_cambian_un_param():
  print(_corre(GRANDE, "GRANDE_OK"))


def test_espejo_en_ui_grande():
  print(_corre(ESPEJO, "ESPEJO_OK", big=True))


def test_sin_ciclos_con_gc_apagado():
  _corre(FUGAS, "FUGAS_OK")


def test_fallo_de_la_superficie_no_tumba_la_ui():
  _corre(ROBUSTEZ, "ROBUSTEZ_OK")


class _SchedFalso:
  """os.sched_* falso: apunta cada llamada (hilo, funcion, args) y simula un hilo en FIFO 53."""
  SCHED_FIFO, SCHED_OTHER = 1, 0

  def __init__(self):
    import threading
    self._threading = threading
    self.llamadas: list = []
    self.politica = {}

  def sched_param(self, p):
    return ("param", p)

  def _apunta(self, *c):
    self.llamadas.append((self._threading.get_ident(),) + c)

  def sched_getscheduler(self, pid):
    self._apunta("get")
    return self.politica.get(self._threading.get_ident(), self.SCHED_FIFO)

  def sched_getparam(self, pid):
    self._apunta("getparam")
    return ("param", 53)

  def sched_setscheduler(self, pid, pol, param):
    self._apunta("set", pol, param)
    self.politica[self._threading.get_ident()] = pol

  def sched_setaffinity(self, pid, nucleos):
    self._apunta("afinidad", frozenset(nucleos))


def test_prioridad_baja_y_restaura_en_el_comma(monkeypatch):
  import threading
  import time
  from openpilot.selfdrive.ui import orbit_pantalla as op

  falso = _SchedFalso()
  monkeypatch.setattr(op, "_sched", falso)
  monkeypatch.setattr(op, "ES_COMMA", True)
  pantalla = op.PantallaRemota()

  # el codificador baja al arrancar, desde su propio hilo y fuera del nucleo 5
  fin = time.monotonic() + 5
  while not any(c[0] == pantalla._hilo.ident for c in falso.llamadas) and time.monotonic() < fin:
    time.sleep(0.01)
  del_codificador = [c[1:] for c in falso.llamadas if c[0] == pantalla._hilo.ident]
  assert del_codificador == [("set", 0, ("param", 0)), ("afinidad", frozenset({0, 1, 2, 3}))], del_codificador

  yo = threading.get_ident()
  orden = []

  def capturar_ok():
    orden.append(("captura", falso.politica.get(yo, 1)))
    return b"\0" * 16, 2, 2

  def capturar_mal():
    orden.append(("captura", falso.politica.get(yo, 1)))
    raise RuntimeError("fallo forzado")

  for capturar in (capturar_ok, capturar_mal):
    falso.llamadas.clear()
    orden.clear()
    falso.politica[yo] = 1   # FIFO, como el hilo de render en el comma
    pantalla.sid, pantalla.sup, pantalla._ultimo_vivo, pantalla._ultima_captura = "0123abcd", "espejo", time.monotonic(), 0.0
    monkeypatch.setattr(pantalla, "_capturar", capturar)
    pantalla.gancho()
    mias = [c[1:] for c in falso.llamadas if c[0] == yo]
    assert mias == [("get",), ("getparam",), ("set", 0, ("param", 0)), ("set", 1, ("param", 53))], (capturar.__name__, mias)
    assert orden == [("captura", 0)]   # la captura corre en SCHED_OTHER
    assert falso.politica[yo] == 1     # y se vuelve exactamente a FIFO 53

  # en PC no se toca nada
  monkeypatch.setattr(op, "ES_COMMA", False)
  falso.llamadas.clear()
  assert op.bajar_prioridad() is None and falso.llamadas == []


# ---------------------------------------------------------------- sin ventana (en proceso)

class _PmFalso:
  def __init__(self):
    self.enviados: list = []

  def send(self, servicio, msg):
    op = msg.orbitPantalla
    self.enviados.append((op.seq, bytes(op.jpeg), op.estado, op.soloVer))


def _pantalla_sin_ventana(monkeypatch):
  from openpilot.selfdrive.ui import orbit_pantalla as op
  pantalla = op.PantallaRemota()
  pantalla._pm = _PmFalso()
  return op, pantalla


def _espera(cond, timeout=5.0):
  import time
  fin = time.monotonic() + timeout
  while not cond() and time.monotonic() < fin:
    time.sleep(0.01)
  assert cond()


def _gancho_con(pantalla, monkeypatch, datos=b"\x10" * 16):
  import time
  monkeypatch.setattr(pantalla, "_capturar", lambda: (datos, 2, 2))
  pantalla._ultima_captura = 0.0
  pantalla._ultimo_vivo = time.monotonic()
  pantalla.gancho()


def test_en_marcha_solo_ver(monkeypatch):
  """En marcha ningun toque remoto llega a la interfaz (ni espejo ni grande) y los
  fotogramas salen con soloVer. Parado, los toques entran como MouseEventRemoto."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.lib.application import MouseEventRemoto, gui_app
  op, pantalla = _pantalla_sin_ventana(monkeypatch)

  class _Sup:
    eventos: list = []

    def inyectar(self, ev):
      self.eventos.append(ev)

  pantalla.superficie = _Sup()
  pantalla.sid = "0123abcd"
  lote = [["d", 0.5, 0.5, 0], ["m", 0.6, 0.5, 10], ["u", 0.6, 0.5, 20]]
  raton = gui_app._mouse
  raton._events.clear()

  monkeypatch.setattr(ui_state, "started", True)
  for sup in ("grande", "espejo"):
    pantalla.sup = sup
    pantalla._toques(lote)
  assert pantalla.superficie.eventos == [] and len(raton._events) == 0
  _gancho_con(pantalla, monkeypatch)
  _espera(lambda: pantalla._pm.enviados)
  assert pantalla._pm.enviados[-1][1] and pantalla._pm.enviados[-1][3] is True

  monkeypatch.setattr(ui_state, "started", False)
  pantalla.sup = "grande"
  pantalla._toques(lote)
  pantalla.sup = "espejo"
  pantalla._toques(lote)
  eventos = pantalla.superficie.eventos + list(raton._events)
  raton._events.clear()
  assert len(eventos) == 6 and all(type(e) is MouseEventRemoto for e in eventos)
  _gancho_con(pantalla, monkeypatch, b"\x20" * 16)
  _espera(lambda: len(pantalla._pm.enviados) >= 2)
  assert pantalla._pm.enviados[-1][3] is False


def test_fotograma_completo_cada_6_s_con_la_pantalla_quieta(monkeypatch):
  import time
  op, pantalla = _pantalla_sin_ventana(monkeypatch)
  pantalla.sid, pantalla.sup = "0123abcd", "grande"
  _gancho_con(pantalla, monkeypatch)
  _espera(lambda: len(pantalla._pm.enviados) == 1)
  # misma imagen: solo latido (jpeg vacio) aunque pase el latido
  pantalla._ultimo_envio -= op.LATIDO_S
  _gancho_con(pantalla, monkeypatch)
  _espera(lambda: len(pantalla._pm.enviados) == 2)
  assert pantalla._pm.enviados[-1][1] == b""
  # misma imagen, pero COMPLETO_S sin fotograma completo: se manda entero, con seq nuevo
  pantalla._ultimo_completo = time.monotonic() - op.COMPLETO_S
  _gancho_con(pantalla, monkeypatch)
  _espera(lambda: len(pantalla._pm.enviados) == 3)
  seq, jpeg, _, _ = pantalla._pm.enviados[-1]
  assert jpeg and seq == 2


def test_jpeg_grande_se_recodifica_o_se_descarta(monkeypatch):
  """msgq aborta (SIGABRT) con mensajes > 1/3 de la cola: ningun JPEG > MAX_JPEG sale."""
  import io
  import os
  from PIL import Image
  op, pantalla = _pantalla_sin_ventana(monkeypatch)
  w, h = 2160, 1080
  ruido = os.urandom(w * h * 4)

  def tam(q):
    buf = io.BytesIO()
    Image.frombuffer("RGBX", (w, h), ruido, "raw", "RGBX", 0, -1).save(buf, "JPEG", quality=q)
    return buf.tell()

  for q in (95, 75):
    assert tam(q) > op.MAX_JPEG   # el ruido a esta calidad no cabe
    jpeg = pantalla._codificar(ruido, w, h, q)
    if tam(q - op.BAJADA_CALIDAD) <= op.MAX_JPEG:
      assert jpeg is not None and len(jpeg) <= op.MAX_JPEG and Image.open(io.BytesIO(jpeg)).size == (w, h)
    else:
      assert jpeg is None
  assert pantalla._codificar(b"\x40" * (w * h * 4), w, h, 95) is not None   # lo normal pasa tal cual

  # por el hilo codificador: un fotograma que no cabe ni recodificado no se publica
  pantalla._cola.put(("0123abcd", 1, w, h, "grande", ruido, 100, 0, "", False))
  pantalla._cola.put(("0123abcd", 2, 2, 2, "grande", b"\x10" * 16, 65, 0, "", False))
  _espera(lambda: any(e[0] == 2 for e in pantalla._pm.enviados))
  assert all(len(e[1]) <= op.MAX_JPEG for e in pantalla._pm.enviados)
  if tam(100 - op.BAJADA_CALIDAD) > op.MAX_JPEG:
    assert [e[0] for e in pantalla._pm.enviados] == [2]
