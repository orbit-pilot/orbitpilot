"""Pantalla remota, lado manager: sesion, validacion de entradas y puente cereal <-> MQTT.

Contrato: docs/superpowers/specs/2026-12-01-orbit-pantalla-remota-design.md, secciones 3, 4 y 6.

    handle_screen (worker del router) --.                       .-- orbitPantallaCtl --> ui
                                         >-- SesionPantalla -- cola -- PantallaSender
    on_message scrin (hilo de paho) ----'     (lock)             '-- orbitPantalla <-- ui
                                                                  '-- orbit/v2/scr/<d> --> app

Solo PantallaSender toca cereal (msgq no es thread-safe). Los demas hilos dejan avisos en
la cola de la sesion. El token se valida aqui y NUNCA sale de este modulo (ni a la ui ni
al log).
"""
import hmac
import json
import math
import queue
import threading
import time

import cereal.messaging as messaging
from openpilot.common.swaglog import cloudlog
from openpilot.orbit.command_spec import ahora_epoch_ms
from openpilot.orbit.mando_local import remoto_apagado
from openpilot.orbit.pantalla_contrato import (CALIDAD_DEFECTO, CALIDADES, MAX_ENTRADA, MAX_EVENTOS, SUPERFICIES,
                                               TOPIC_SCR, empaquetar, superficie_auto)

CADUCIDAD_S = 15.0
DURACION_MAXIMA_S = 2 * 3600.0
REMOTO_OFF_CADA_S = 0.5      # el interruptor tiene que cortar en <= 1 s
VIVO_UI_CADA_S = 2.0
ACTIVA_CADA_S = 3.0
UI_SIN_RESPUESTA_S = 10.0
UI_REINICIADA_S = 4.0        # ui callada: pudo reiniciarse (sid None, ignora `vivo`): se le reenvia `inicio`
VENTANA_ACKS = 2             # se publica el fotograma n solo si n - ultimo_ack <= 2
ACK_PERDIDO_S = 2.0          # ventana llena y sin ack: lo que iba en vuelo se da por perdido
PERIODO_S = 0.05             # ~20 Hz
LOG_DESCARTE_CADA_S = 10.0

TIPOS_ENTRADA = ("vivo", "ack", "ev", "cfg", "fin")
FASES_EV = ("d", "m", "u")
_HEX = frozenset("0123456789abcdef")


def es_hex(texto, minimo: int, maximo: int) -> bool:
  return isinstance(texto, str) and minimo <= len(texto) <= maximo and set(texto) <= _HEX


def _numero(x) -> bool:
  return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


def _entero(x) -> bool:
  return not isinstance(x, bool) and isinstance(x, int)


_ultimo_log = [0.0]


def _descartar(motivo: str) -> None:
  """Log de descarte con limite de ritmo. Nunca lleva el token ni el payload."""
  ahora = time.monotonic()
  if ahora - _ultimo_log[0] >= LOG_DESCARTE_CADA_S:
    _ultimo_log[0] = ahora
    cloudlog.warning(f"[Orbit] pantalla remota: entrada descartada ({motivo})")


def _eventos_validos(ev) -> list | None:
  if not isinstance(ev, list) or not ev or len(ev) > MAX_EVENTOS:
    return None
  fuera = []
  for e in ev:
    if not isinstance(e, list) or len(e) != 4:
      return None
    fase, x, y, t = e
    if fase not in FASES_EV or not _numero(x) or not _numero(y) or not _entero(t):
      return None
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0) or t < 0:
      return None
    fuera.append([fase, x, y, t])
  return fuera


def validar_entrada(payload, token: str) -> dict | None:
  """Entrada de orbit/v2/scrin/<d> (seccion 4.4). Devuelve el dict validado o None.

  Nunca lanza. `token` es el de la sesion activa ("" si no hay: entonces nada vale).
  """
  try:
    if not isinstance(payload, (bytes, bytearray)) or len(payload) > MAX_ENTRADA:
      return _descartar("tamano") or None
    if not es_hex(token, 32, 32):
      return None   # sin sesion: no se loguea, es lo normal tras cerrar
    try:
      d = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
      return _descartar("json") or None
    if not isinstance(d, dict) or d.get("v") != 1 or isinstance(d.get("v"), bool):
      return _descartar("formato") or None
    tk = d.get("tk")
    if not es_hex(tk, 32, 32) or not hmac.compare_digest(tk.encode(), token.encode()):
      return _descartar("token") or None
    k = d.get("k")
    if k not in TIPOS_ENTRADA:
      return _descartar("tipo") or None
    if k == "ack":
      n = d.get("n")
      if not _entero(n) or n < 0:
        return _descartar("ack") or None
      return {"k": k, "n": n}
    if k == "ev":
      ev = _eventos_validos(d.get("ev"))
      if ev is None:
        return _descartar("ev") or None
      return {"k": k, "ev": ev}
    if k == "cfg":
      fuera = {"k": k}
      if "q" in d:
        if d["q"] not in CALIDADES:
          return _descartar("cfg") or None
        fuera["q"] = d["q"]
      if "sup" in d:
        if d["sup"] not in SUPERFICIES:
          return _descartar("cfg") or None
        fuera["sup"] = d["sup"]
      if len(fuera) == 1:
        return _descartar("cfg") or None
      return fuera
    return {"k": k}
  except Exception:
    cloudlog.exception("[Orbit] pantalla remota: validar_entrada fallo")
    return None


def _tipo_hw() -> str:
  from openpilot.system.hardware import HARDWARE
  return HARDWARE.get_device_type()


class SesionPantalla:
  """Estado de la UNICA sesion de pantalla del coche. Thread-safe.

  Los avisos para el PantallaSender van a `self.salida` como tuplas:
    ("inicio", sid, sup, q)            arranque o reconfiguracion
    ("ev", sid, eventos)               toques ya validados
    ("ack", sid, n)                    fotograma pintado en la app
    ("fin", sid, sup, motivo, error)   fin (error=True: estado "error" en vez de "fin")
  """

  def __init__(self, reloj=time.monotonic, params=None, tipo_dispositivo=_tipo_hw):
    self._lock = threading.Lock()
    self._reloj = reloj
    self._params = params
    self._tipo = tipo_dispositivo
    # ponytail: tope fijo; si el sender no corre, los avisos sobrantes se tiran
    self.salida: queue.Queue = queue.Queue(maxsize=512)
    self._sid = ""
    self._token = ""
    self._sup = ""
    self._q = CALIDAD_DEFECTO
    self._t_inicio = 0.0
    self._t_entrada = 0.0
    self._t_remoto = -1e9

  def _avisar(self, aviso) -> None:
    try:
      self.salida.put_nowait(aviso)
    except queue.Full:
      _descartar("cola llena")

  def _terminar(self, motivo: str, error: bool = False) -> None:
    """Con el lock cogido."""
    if self._sid:
      self._avisar(("fin", self._sid, self._sup, motivo, error))
      cloudlog.warning(f"[Orbit] pantalla remota: sesion {self._sid} termina ({motivo})")
    self._sid = ""
    self._token = ""

  @property
  def activa(self) -> bool:
    with self._lock:
      return bool(self._sid)

  @property
  def sid(self) -> str:
    with self._lock:
      return self._sid

  def iniciar(self, sid: str, token: str, superficie: str = "auto", calidad: str = CALIDAD_DEFECTO) -> str:
    """Abre (o sustituye) la sesion. Devuelve la superficie efectiva."""
    sup = superficie_auto(self._tipo()) if superficie == "auto" else superficie
    if sup not in SUPERFICIES:
      raise ValueError(f"superficie {superficie!r}")
    q = calidad if calidad in CALIDADES else CALIDAD_DEFECTO
    with self._lock:
      self._terminar("reemplazada")
      ahora = self._reloj()
      self._sid, self._token, self._sup, self._q = sid, token, sup, q
      self._t_inicio = self._t_entrada = ahora
      self._avisar(("inicio", sid, sup, q))
    cloudlog.warning(f"[Orbit] pantalla remota: sesion {sid} abierta (sup={sup} q={q})")
    return sup

  def detener(self, motivo: str = "parada", sid: str | None = None, error: bool = False) -> bool:
    """Cierra la sesion activa (solo si coincide `sid`, cuando se da). True si cerro algo."""
    with self._lock:
      if not self._sid or (sid is not None and sid != self._sid):
        return False
      self._terminar(motivo, error)
      return True

  def reemitir(self) -> None:
    """Vuelve a avisar del inicio (un PantallaSender nuevo no sabe que hay sesion)."""
    with self._lock:
      if self._sid:
        self._avisar(("inicio", self._sid, self._sup, self._q))

  def entrada(self, payload) -> None:
    """Hilo de paho. Valida y deja el aviso en la cola. Nunca lanza."""
    try:
      with self._lock:
        token, sid = self._token, self._sid
      d = validar_entrada(payload, token)
      if d is None:
        return
      with self._lock:
        if self._sid != sid:   # la sesion cambio mientras se validaba
          return
        self._t_entrada = self._reloj()
        k = d["k"]
        if k == "ack":
          self._avisar(("ack", sid, d["n"]))
        elif k == "ev":
          self._avisar(("ev", sid, d["ev"]))
        elif k == "cfg":
          self._sup = d.get("sup", self._sup)
          self._q = d.get("q", self._q)
          self._avisar(("inicio", sid, self._sup, self._q))
        elif k == "fin":
          self._terminar("parada")
    except Exception:
      cloudlog.exception("[Orbit] pantalla remota: entrada fallo")

  def tick(self) -> None:
    """Caducidad, duracion maxima y OrbitRemoteOff. Lo llama el PantallaSender a ~20 Hz."""
    with self._lock:
      if not self._sid:
        return
      ahora = self._reloj()
      if ahora - self._t_entrada > CADUCIDAD_S:
        self._terminar("caducada")
        return
      if ahora - self._t_inicio > DURACION_MAXIMA_S:
        self._terminar("duracion_maxima")
        return
      if ahora - self._t_remoto < REMOTO_OFF_CADA_S:
        return
      self._t_remoto = ahora
    if self._params is None:
      from openpilot.common.params import Params
      self._params = Params()
    if remoto_apagado(self._params):
      self.detener("remoto_off")


_sesion: SesionPantalla | None = None
_sesion_lock = threading.Lock()


def sesion() -> SesionPantalla:
  global _sesion
  with _sesion_lock:
    if _sesion is None:
      _sesion = SesionPantalla()
    return _sesion


def _abrir_cereal():
  """(enviar_ctl(texto), leer_ui() -> [(sid, ancho, alto, superficie, jpeg, estado, solo_ver)]).

  Se llama DENTRO del hilo del PantallaSender: los sockets son suyos y de nadie mas.
  """
  pm = messaging.PubMaster(['orbitPantallaCtl'])
  sock = messaging.sub_sock('orbitPantalla', conflate=False)

  def enviar(texto: str) -> None:
    m = messaging.new_message('orbitPantallaCtl')
    m.orbitPantallaCtl.json = texto
    pm.send('orbitPantallaCtl', m)

  def leer() -> list:
    fuera = []
    for ev in messaging.drain_sock(sock):
      p = ev.orbitPantalla
      fuera.append((p.sid, p.ancho, p.alto, p.superficie, bytes(p.jpeg), p.estado, p.soloVer))
    return fuera

  return enviar, leer


def _json(d: dict) -> str:
  return json.dumps(d, separators=(",", ":"))


class PantallaSender:
  """Hilo daemon: unico dueno de orbitPantallaCtl, del socket de orbitPantalla y del
  publish de orbit/v2/scr/<d>. Estilo CameraSender: `mqtt_client` y `dongle_id` son
  atributos publicos que MQTTEnvioGeneral reasigna en caliente."""

  def __init__(self, mqtt_client, dongle_id, sesion_=None, reloj=time.monotonic, abrir_cereal=_abrir_cereal):
    self.mqtt_client = mqtt_client
    self.dongle_id = dongle_id
    self._sesion = sesion_ if sesion_ is not None else sesion()
    self._reloj = reloj
    self._abrir = abrir_cereal
    # Solo se publica por el enlace autenticado (Funnel). En legacy (1883 anonimo) el token
    # no es secreto: ni fotogramas ni estado. Lo fija MQTTEnvioGeneral; por defecto cerrado.
    self.enlace_seguro = False
    self._enviar = None
    self._leer = None
    self.stop_event = threading.Event()
    self.thread = None
    self._reset("", "", CALIDAD_DEFECTO)

  def _reset(self, sid, sup, q) -> None:
    ahora = self._reloj()
    self._sid, self._sup, self._q = sid, sup, q
    self._n = 0             # ultimo publicado
    self._ultimo_ack = 0
    self._pendiente = None  # (ancho, alto, superficie, jpeg, solo_ver) mas reciente sin publicar
    self._sv = False        # la ui dice que esta en marcha: solo ver (ultimo mensaje de la ui)
    self._w = self._h = 0
    self._t_frame = -1e9
    self._t_activa = ahora
    self._t_vivo = ahora
    self._t_ui = ahora
    self._ui_avisado = False

  # ------------------------------------------------------------------ salidas

  def _ctl(self, d: dict) -> None:
    try:
      self._enviar(_json(d))
    except Exception:
      cloudlog.exception("[Orbit] pantalla remota: no se pudo publicar orbitPantallaCtl")

  def _mqtt(self, cabecera: dict, jpeg: bytes = b"") -> bool:
    c = self.mqtt_client
    try:
      if c is None or not self.enlace_seguro or not c.is_connected():
        return False
      r = c.publish(TOPIC_SCR.format(self.dongle_id), empaquetar(cabecera, jpeg), qos=0, retain=False)
      return getattr(r, "rc", 0) == 0
    except Exception:
      cloudlog.exception("[Orbit] pantalla remota: publish fallo")
      return False

  def _estado(self, sid, e, motivo="", sup=None) -> None:
    cab = {"k": "e", "sid": sid, "e": e, "motivo": motivo, "sup": self._sup if sup is None else sup,
           "w": self._w, "h": self._h, "ts": ahora_epoch_ms()}
    if e == "activa" and self._sv:
      cab["sv"] = 1
    self._mqtt(cab)

  # ------------------------------------------------------------------ bucle

  def _avisos(self) -> None:
    while True:
      try:
        aviso = self._sesion.salida.get_nowait()
      except queue.Empty:
        return
      tipo, sid = aviso[0], aviso[1]
      if tipo == "inicio":
        if sid != self._sid:
          self._reset(sid, aviso[2], aviso[3])
          self._estado(sid, "activa")
        else:
          self._sup, self._q = aviso[2], aviso[3]
        self._ctl({"k": "inicio", "sid": sid, "sup": self._sup, "q": self._q})
      elif tipo == "fin":
        _, sid, sup, motivo, error = aviso
        self._ctl({"k": "fin", "sid": sid})
        self._estado(sid, "error" if error else "fin", motivo, sup)
        if sid == self._sid:
          self._reset("", "", CALIDAD_DEFECTO)
      elif sid != self._sid:
        continue   # aviso de una sesion que ya no es la actual
      elif tipo == "ev":
        self._ctl({"k": "ev", "sid": sid, "ev": aviso[2]})
      elif tipo == "ack":
        n = aviso[2]
        if n <= self._n:   # un ack de algo no publicado se ignora
          self._ultimo_ack = max(self._ultimo_ack, n)

  def _ui(self, ahora) -> None:
    for sid, ancho, alto, superficie, jpeg, estado, solo_ver in self._leer():
      self._t_ui = ahora
      self._ui_avisado = False
      if not self._sid or sid != self._sid:
        continue
      self._sv = bool(solo_ver)
      if estado:
        self._sesion.detener(estado, sid=sid, error=True)
      elif jpeg:
        self._pendiente = (ancho, alto, superficie, jpeg, self._sv)

  def _paso(self) -> None:
    if self._enviar is None:
      self._enviar, self._leer = self._abrir()
    self._sesion.tick()
    ahora = self._reloj()
    self._ui(ahora)
    self._avisos()
    if self._sid and self._sid != self._sesion.sid:
      # Otro PantallaSender (reinicio del hilo del manager) se llevo el aviso de fin o de
      # reemplazo: esta sesion ya no existe, no se sigue publicando.
      self._reset("", "", CALIDAD_DEFECTO)
    if not self._sid:
      self._pendiente = None
      return

    if (self._pendiente is not None and (self._n + 1) - self._ultimo_ack > VENTANA_ACKS
        and ahora - self._t_frame >= ACK_PERDIDO_S):
      # QoS 0: si se pierden los fotogramas en vuelo (la app reconecto su MQTT, p. ej. al
      # renovar la credencial) sus acks no llegaran nunca. Sin esto el comma esperaria para
      # siempre y la app se quedaria con la ultima imagen congelada (`activa` la mantiene viva).
      self._ultimo_ack = self._n
    if self._pendiente is not None and (self._n + 1) - self._ultimo_ack <= VENTANA_ACKS:
      ancho, alto, superficie, jpeg, solo_ver = self._pendiente
      n = self._n + 1
      cab = {"k": "f", "sid": self._sid, "n": n, "w": ancho, "h": alto, "sup": superficie, "ts": ahora_epoch_ms()}
      if solo_ver:
        cab["sv"] = 1
      if self._mqtt(cab, jpeg):
        self._n = n
        self._w, self._h = ancho, alto
        self._t_frame = ahora
        self._pendiente = None

    if ahora - max(self._t_frame, self._t_activa) >= ACTIVA_CADA_S:
      self._t_activa = ahora
      self._estado(self._sid, "activa")
    if ahora - self._t_vivo >= VIVO_UI_CADA_S:
      self._t_vivo = ahora
      if ahora - self._t_ui >= UI_REINICIADA_S:
        # Una ui reiniciada no tiene sid e ignora `vivo`: solo vuelve con `inicio`
        # (idempotente en la ui con el mismo sid).
        self._ctl({"k": "inicio", "sid": self._sid, "sup": self._sup, "q": self._q})
      else:
        self._ctl({"k": "vivo", "sid": self._sid})
    if not self._ui_avisado and ahora - self._t_ui >= UI_SIN_RESPUESTA_S:
      self._ui_avisado = True
      self._estado(self._sid, "error", "ui_sin_respuesta")

  def run(self) -> None:
    self._sesion.reemitir()
    while not self.stop_event.is_set():
      try:
        self._paso()
      except Exception:
        cloudlog.exception("[Orbit] pantalla remota: fallo en el bucle")
        if self._enviar is None:
          self.stop_event.wait(1.0)   # cereal no abre: no girar al 100 %
      self.stop_event.wait(PERIODO_S)

  def start(self) -> None:
    self.thread = threading.Thread(target=self.run, daemon=True, name="OrbitPantallaSender")
    self.thread.start()

  def stop(self) -> None:
    self.stop_event.set()
    if self.thread is not None:
      self.thread.join(timeout=2)
