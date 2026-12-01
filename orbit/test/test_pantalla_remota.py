"""Pantalla remota, lado manager (spec 2026-12-01, secciones 4 y 6)."""
import json

import pytest

from openpilot.orbit import mqtt_comandos, pantalla_remota as pr
from openpilot.orbit.command_spec import COMMANDS, Phase, validar_args
from openpilot.orbit.pantalla_contrato import TOPIC_SCR, TOPIC_SCRIN, desempaquetar
from openpilot.orbit.test.test_mando_v1_por_router import DONGLE, _comandos, _Mensaje, _ParamsFalsos

TK = "0123456789abcdef0123456789abcdef"
SID = "a1b2c3d4"


class Reloj:
  def __init__(self):
    self.t = 1000.0

  def __call__(self):
    return self.t


def _p(**d):
  base = {"v": 1, "tk": TK, "k": "vivo"}
  base.update(d)
  return json.dumps(base).encode()


def _ses(params=None, tipo="tici"):
  r = Reloj()
  return pr.SesionPantalla(reloj=r, params=params or _ParamsFalsos(), tipo_dispositivo=lambda: tipo), r


def _avisos(s):
  fuera = []
  while not s.salida.empty():
    fuera.append(s.salida.get_nowait())
  return fuera


# ---------------------------------------------------------------- validacion

@pytest.mark.parametrize("payload", [
  _p(tk="f" * 32),                        # token distinto
  _p(tk=TK[:-1]),                         # token corto
  _p(tk=TK.upper()),                      # no es hex minuscula
  _p(v=2),
  _p(v=True),
  _p(k="otro"),
  b"no json",
  b"[1,2]",
  _p(pad="x" * 9000),                     # > 8 KB
  _p(k="ev", ev=[["d", 0.5, 0.5, 0]] * 65),
  _p(k="ev", ev=[]),
  _p(k="ev", ev=[["x", 0.5, 0.5, 0]]),
  _p(k="ev", ev=[["d", 1.5, 0.5, 0]]),
  _p(k="ev", ev=[["d", 0.5, -0.1, 0]]),
  _p(k="ev", ev=[["d", True, 0.5, 0]]),
  _p(k="ev", ev=[["d", 0.5, 0.5, -1]]),
  _p(k="ev", ev=[["d", 0.5, 0.5, 1.5]]),
  _p(k="ev", ev=[["d", 0.5, 0.5]]),
  b'{"v":1,"tk":"' + TK.encode() + b'","k":"ev","ev":[["d",NaN,0.5,0]]}',
  b'{"v":1,"tk":"' + TK.encode() + b'","k":"ev","ev":[["d",Infinity,0.5,0]]}',
  _p(k="ack", n=True),
  _p(k="ack", n=-1),
  _p(k="cfg"),
  _p(k="cfg", q="ultra"),
  _p(k="cfg", sup="auto"),
])
def test_entradas_invalidas(payload):
  assert pr.validar_entrada(payload, TK) is None


def test_entradas_validas():
  assert pr.validar_entrada(_p(), TK) == {"k": "vivo"}
  assert pr.validar_entrada(_p(k="ack", n=3), TK) == {"k": "ack", "n": 3}
  ev = [["d", 0, 1, 0], ["m", 0.5, 0.25, 10], ["u", 1.0, 0.0, 20]]
  assert pr.validar_entrada(_p(k="ev", ev=ev), TK) == {"k": "ev", "ev": ev}
  assert pr.validar_entrada(_p(k="ev", ev=[["d", 0.1, 0.1, 0]] * 64), TK) is not None
  assert pr.validar_entrada(_p(k="cfg", q="alta"), TK) == {"k": "cfg", "q": "alta"}
  assert pr.validar_entrada(_p(k="fin"), TK) == {"k": "fin"}
  assert pr.validar_entrada(_p(), "") is None   # sin sesion nada vale


# ---------------------------------------------------------------- ciclo de vida

def test_inicio_auto_y_sustitucion():
  s, _ = _ses(tipo="tici")
  assert s.iniciar(SID, TK) == "espejo"
  assert _avisos(s) == [("inicio", SID, "espejo", "normal")]
  s2, _ = _ses(tipo="mici")
  assert s2.iniciar(SID, TK, "auto", "alta") == "grande"
  assert s.iniciar("bbbbbbbb", "e" * 32, "grande", "ahorro") == "grande"
  assert _avisos(s) == [("fin", SID, "espejo", "reemplazada", False), ("inicio", "bbbbbbbb", "grande", "ahorro")]
  s.entrada(_p())                     # el token viejo ya no vale
  assert _avisos(s) == []


def test_entradas_y_fin():
  s, _ = _ses()
  s.iniciar(SID, TK)
  _avisos(s)
  s.entrada(_p(k="ack", n=1))
  s.entrada(_p(k="ev", ev=[["d", 0.5, 0.5, 0]]))
  s.entrada(_p(k="cfg", sup="grande"))
  s.entrada(_p(k="fin"))
  assert _avisos(s) == [("ack", SID, 1), ("ev", SID, [["d", 0.5, 0.5, 0]]), ("inicio", SID, "grande", "normal"),
                        ("fin", SID, "grande", "parada", False)]
  assert not s.activa


def test_caducidad_y_duracion_maxima():
  s, r = _ses()
  s.iniciar(SID, TK)
  r.t += 14
  s.entrada(_p())
  r.t += 14
  s.tick()
  assert s.activa
  r.t += 2
  s.tick()
  assert not s.activa and _avisos(s)[-1][3] == "caducada"

  s.iniciar(SID, TK)
  for _ in range(2 * 3600 // 10 + 1):
    r.t += 10
    s.entrada(_p())
    s.tick()
  assert not s.activa and _avisos(s)[-1][3] == "duracion_maxima"


def test_remoto_off():
  params = _ParamsFalsos()
  s, r = _ses(params=params)
  s.iniciar(SID, TK)
  s.tick()
  params.valores["OrbitRemoteOff"] = True
  r.t += 0.6
  s.tick()
  assert not s.activa and _avisos(s)[-1][3] == "remoto_off"


def test_detener_con_sid_ajeno_no_cierra():
  s, _ = _ses()
  s.iniciar(SID, TK)
  assert not s.detener("parada", sid="ffffffff")
  assert s.detener("parada", sid=SID)


# ---------------------------------------------------------------- PantallaSender

class Cliente:
  def __init__(self):
    self.pub = []
    self.conectado = True

  def is_connected(self):
    return self.conectado

  def publish(self, topic, payload, qos=0, retain=False):
    assert topic == TOPIC_SCR.format(DONGLE) and qos == 0 and retain is False
    self.pub.append(desempaquetar(payload))

    class R:
      rc = 0
    return R()


def _sender(seguro=True):
  s, r = _ses()
  c = Cliente()
  ctl, ui = [], []

  def abrir():
    return (lambda t: ctl.append(json.loads(t))), (lambda: [ui.pop(0) for _ in range(len(ui))])

  ps = pr.PantallaSender(c, DONGLE, sesion_=s, reloj=r, abrir_cereal=abrir)
  ps.enlace_seguro = seguro
  return ps, s, r, c, ctl, ui


def _frame(sid=SID, jpeg=b"\xff\xd8x", sv=False):
  return (sid, 1080, 540, "grande", jpeg, "", sv)


def _cabs(c, k):
  return [cab for cab, _ in c.pub if cab["k"] == k]


def test_sender_inicio_frames_y_control_de_flujo():
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK, "grande")
  ps._paso()
  assert ctl == [{"k": "inicio", "sid": SID, "sup": "grande", "q": "normal"}]
  assert _cabs(c, "e")[0]["e"] == "activa"
  for i in range(3):
    ui.append(_frame(jpeg=b"J%d" % i))
    ps._paso()
  assert [cab["n"] for cab in _cabs(c, "f")] == [1, 2]   # el 3 espera al ack
  ui.append(_frame(jpeg=b"J3"))
  ui.append(_frame(jpeg=b"J4"))
  ps._paso()
  assert len(_cabs(c, "f")) == 2
  s.entrada(_p(k="ack", n=9))         # n mayor que lo publicado: se ignora
  ps._paso()
  assert len(_cabs(c, "f")) == 2
  s.entrada(_p(k="ack", n=1))
  ps._paso()
  f = c.pub[-1]
  assert f[0]["n"] == 3 and f[1] == b"J4"   # solo el mas reciente; los intermedios se tiran
  assert f[0]["sid"] == SID and (f[0]["w"], f[0]["h"]) == (1080, 540)
  ui.append(_frame(sid="otro0000"))   # fotograma de otra sesion: ignorado
  ps._paso()
  assert len(_cabs(c, "f")) == 3


def test_sender_ev_y_vivo_sin_token():
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK)
  ps._paso()
  s.entrada(_p(k="ev", ev=[["d", 0.25, 0.75, 0]]))
  ui.append(_frame(jpeg=b""))   # latido
  r.t += 2.1
  ps._paso()
  assert {"k": "ev", "sid": SID, "ev": [["d", 0.25, 0.75, 0]]} in ctl
  assert {"k": "vivo", "sid": SID} in ctl
  assert TK not in json.dumps(ctl)


def test_sender_estados():
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK)
  ps._paso()
  r.t += 3.1
  ui.append(_frame(jpeg=b""))
  s.entrada(_p())
  ps._paso()
  assert [e["e"] for e in _cabs(c, "e")] == ["activa", "activa"]
  ui.append(_frame())
  ps._paso()
  r.t += 2
  s.entrada(_p())
  ps._paso()
  assert len(_cabs(c, "e")) == 2      # hubo fotograma en los ultimos 3 s
  # ui callada 10 s: error una sola vez, la sesion sigue
  r.t += 8.5
  s.entrada(_p())
  ps._paso()
  r.t += 1
  ps._paso()
  errores = [e for e in _cabs(c, "e") if e["e"] == "error"]
  assert [e["motivo"] for e in errores] == ["ui_sin_respuesta"] and s.activa
  # error de la ui: estado error y fin de sesion
  ui.append((SID, 0, 0, "grande", b"", "superficie_no_disponible", False))
  ps._paso()
  ultimo = _cabs(c, "e")[-1]
  assert (ultimo["e"], ultimo["motivo"], ultimo["sid"]) == ("error", "superficie_no_disponible", SID)
  assert not s.activa and ctl[-1] == {"k": "fin", "sid": SID}


def test_sender_fin_y_reemplazada():
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK)
  s.iniciar("cccccccc", TK)
  ps._paso()
  fin = [e for e in _cabs(c, "e") if e["e"] == "fin"]
  assert (fin[0]["sid"], fin[0]["motivo"]) == (SID, "reemplazada")
  s.detener()
  ps._paso()
  assert (_cabs(c, "e")[-1]["e"], _cabs(c, "e")[-1]["motivo"]) == ("fin", "parada")


def test_sender_no_publica_en_legacy_ni_desconectado():
  ps, s, r, c, ctl, ui = _sender(seguro=False)
  s.iniciar(SID, TK)
  ps._paso()
  ui.append(_frame())
  ps._paso()
  assert c.pub == []
  ps.enlace_seguro = True
  c.conectado = False
  ps._paso()
  assert c.pub == []
  c.conectado = True
  ps._paso()
  assert len(_cabs(c, "f")) == 1   # el pendiente se conservo


def test_sender_hilo_arranca_y_para():
  ps, s, *_ = _sender()
  ps.start()
  ps.stop()
  assert not ps.thread.is_alive()


def test_cereal_real():
  """Los nombres de campo del struct y los sockets de verdad (prefijo aislado del conftest)."""
  import cereal.messaging as messaging
  enviar, leer = pr._abrir_cereal()
  pm = messaging.PubMaster(["orbitPantalla"])
  sub = messaging.sub_sock("orbitPantallaCtl", conflate=False, timeout=1000)
  import time
  time.sleep(0.1)
  m = messaging.new_message("orbitPantalla")
  m.orbitPantalla.sid = SID
  m.orbitPantalla.ancho = 10
  m.orbitPantalla.jpeg = b"abc"
  leidos = []
  for _ in range(50):
    pm.send("orbitPantalla", m.to_bytes())
    m.clear_write_flag()
    time.sleep(0.02)
    leidos = leer()
    if leidos:
      break
  assert leidos[0] == (SID, 10, 0, "", b"abc", "", False)
  enviar('{"k":"vivo"}')
  assert json.loads(messaging.recv_one(sub).orbitPantallaCtl.json) == {"k": "vivo"}


# ---------------------------------------------------------------- verbo screen

class _Cmd:
  def __init__(self, **args):
    _, _, self.args = validar_args(COMMANDS["screen"], args)


@pytest.fixture
def c(monkeypatch):
  s, _ = _ses(tipo="mici")
  monkeypatch.setattr(mqtt_comandos, "sesion_pantalla", lambda: s)
  com = _comandos(params=_ParamsFalsos())
  com._destino = type("D", (), {"enlace": mqtt_comandos.conexion_mqtt.ENLACE_FUNNEL})()
  com._s = s
  return com


def test_screen_registrado(c):
  assert "screen" in c.router.registered_verbs()


def test_screen_start_stop(c):
  assert c._h_screen(_Cmd(action="start", sid=SID, token=TK)) == (Phase.APPLIED, "OK", "surface=grande")
  assert c._s.activa
  assert c._h_screen(_Cmd(action="stop", sid=SID))[0] == Phase.APPLIED
  assert not c._s.activa


@pytest.mark.parametrize("args", [
  {"action": "start", "sid": "abc", "token": TK},
  {"action": "start", "sid": "G" * 8, "token": TK},
  {"action": "start", "sid": "a" * 17, "token": TK},
  {"action": "start", "sid": SID},
  {"action": "start", "sid": SID, "token": TK[:31]},
  {"action": "stop", "sid": "xyz"},
])
def test_screen_args_invalidos(c, args):
  assert c._h_screen(_Cmd(**args))[:2] == (Phase.REJECTED, "RANGE")
  assert not c._s.activa


def test_screen_legacy_rechaza(c):
  c._destino = None
  assert c._h_screen(_Cmd(action="start", sid=SID, token=TK))[:2] == (Phase.REJECTED, "INSECURE_LINK")
  assert not c._s.activa and c._s.salida.empty()


def test_screen_por_el_router_lleva_detail(c):
  from openpilot.orbit.command_spec import ahora_epoch_ms
  sobre = json.dumps({"v": 2, "id": "scr-1", "seq": 1, "verb": "screen", "ts_ms": ahora_epoch_ms(), "ttl_ms": 10000,
                      "mode": "observador", "actor": {}, "args": {"action": "start", "sid": SID, "token": TK}})
  c.on_message(None, None, _Mensaje(f"orbit/v2/cmd/{DONGLE}", sobre))
  c.router.drenar()
  acks = [json.loads(p) for t, p, *_ in c.mqttc.publicados if "/ack/" in t]
  assert (acks[-1]["phase"], acks[-1]["detail"]) == (Phase.APPLIED, "surface=grande")


def test_scrin_va_a_la_sesion(c):
  c._s.iniciar(SID, TK)
  _avisos(c._s)
  c.on_message(None, None, _Mensaje(TOPIC_SCRIN.format(DONGLE), _p(k="ack", n=0)))
  assert _avisos(c._s) == [("ack", SID, 0)]
  c.on_message(None, None, _Mensaje(TOPIC_SCRIN.format(DONGLE), b"\xff" * 10))   # basura: ni lanza


def test_sender_no_se_bloquea_si_se_pierden_los_fotogramas_en_vuelo():
  """Con la ventana llena y sin ack durante ACK_PERDIDO_S, lo que iba en vuelo se da por
  perdido (p. ej. la app reconecto su MQTT): si no, el comma esperaria para siempre y la app
  veria la ultima imagen congelada sin ningun error (el estado `activa` la mantiene viva)."""
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK, "grande")
  ps._paso()
  for i in range(2):
    ui.append(_frame(jpeg=b"J%d" % i))
    ps._paso()
  assert [cab["n"] for cab in _cabs(c, "f")] == [1, 2]
  ui.append(_frame(jpeg=b"J2"))
  r.t += pr.ACK_PERDIDO_S - 0.1
  s.entrada(_p(k="vivo"))   # la app sigue viva, pero sus acks no llegan
  ps._paso()
  assert len(_cabs(c, "f")) == 2          # aun dentro del plazo: espera
  r.t += 0.2
  ps._paso()
  f = c.pub[-1]
  assert f[0]["k"] == "f" and f[0]["n"] == 3 and f[1] == b"J2"


def test_sender_marca_solo_ver_en_fotogramas_y_activa():
  """En marcha la ui marca soloVer: la cabecera del fotograma y el estado activa llevan sv=1."""
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK, "grande")
  ps._paso()
  ui.append(_frame(jpeg=b"J0"))
  ps._paso()
  assert "sv" not in _cabs(c, "f")[-1]
  ui.append(_frame(jpeg=b"J1", sv=True))
  ps._paso()
  assert _cabs(c, "f")[-1]["sv"] == 1
  r.t += pr.ACTIVA_CADA_S + 0.1
  ui.append(_frame(jpeg=b"", sv=True))   # latido en marcha
  s.entrada(_p())
  ps._paso()
  assert _cabs(c, "e")[-1]["e"] == "activa" and _cabs(c, "e")[-1]["sv"] == 1


def test_sender_reenvia_inicio_si_la_ui_se_reinicia():
  """Sin nada de la ui durante UI_REINICIADA_S, `inicio` (no `vivo`) cada 2 s hasta que vuelva."""
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK, "espejo", "alta")
  ps._paso()
  ctl.clear()
  inicio = {"k": "inicio", "sid": SID, "sup": "espejo", "q": "alta"}
  for _ in range(2):          # la ui contesta: vivo normal
    r.t += pr.VIVO_UI_CADA_S
    ui.append(_frame(jpeg=b""))
    s.entrada(_p())
    ps._paso()
  assert ctl == [{"k": "vivo", "sid": SID}] * 2
  ctl.clear()
  for _ in range(4):          # la ui calla (se reinicio)
    r.t += pr.VIVO_UI_CADA_S
    s.entrada(_p())
    ps._paso()
  assert ctl == [{"k": "vivo", "sid": SID}, inicio, inicio, inicio], ctl
  ctl.clear()
  ui.append(_frame(jpeg=b""))  # vuelve
  r.t += pr.VIVO_UI_CADA_S
  s.entrada(_p())
  ps._paso()
  assert ctl == [{"k": "vivo", "sid": SID}]


def test_dos_senders_el_que_pierde_la_sesion_deja_de_publicar():
  """Reinicio del hilo del manager: el otro sender se lleva el aviso de fin de la cola compartida."""
  ps, s, r, c, ctl, ui = _sender()
  s.iniciar(SID, TK, "grande")
  ps._paso()
  assert ps._sid == SID
  s.detener()
  s.salida.get_nowait()        # el aviso de fin se lo come el otro sender
  ui.append(_frame(jpeg=b"J0"))
  ps._paso()
  assert ps._sid == "" and _cabs(c, "f") == []


def test_debug_redacta_el_token():
  sobre = json.dumps({"v": 2, "verb": "screen", "args": {"action": "start", "sid": SID, "token": TK}})
  red = mqtt_comandos.redactar_token(sobre)
  assert TK not in red and '"token": "***"' in red and SID in red
  assert mqtt_comandos.redactar_token("hola") == "hola"


def test_scrin_ignorado_en_legacy_tras_funnel(c, monkeypatch):
  c._s.iniciar(SID, TK)
  _avisos(c._s)
  monkeypatch.setattr(c, "_sin_ordenes", lambda: True)
  c.on_message(None, None, _Mensaje(TOPIC_SCRIN.format(DONGLE), _p(k="ack", n=0)))
  assert _avisos(c._s) == []
