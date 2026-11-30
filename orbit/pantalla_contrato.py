"""Contrato de la pantalla remota, compartido por el manager (MQTT) y el proceso ui.

Fuente de verdad: docs/superpowers/specs/2026-12-01-orbit-pantalla-remota-design.md, seccion 4.
Python puro (sin raylib ni paho) para que lo importen los dos procesos y los tests.
"""
import json
import struct

TOPIC_SCR = "orbit/v2/scr/{}"      # comma -> app: fotogramas y estado (binario, QoS 0)
TOPIC_SCRIN = "orbit/v2/scrin/{}"  # app -> comma: entradas JSON (QoS 0)

ESPEJO = "espejo"   # la pantalla fisica tal cual
GRANDE = "grande"   # interfaz 3X virtual, dibujada fuera de pantalla
SUPERFICIES = (ESPEJO, GRANDE)

# calidad -> (escala sobre el tamano logico, calidad JPEG, fps maximos)
CALIDADES = {
  "ahorro": (0.4, 55, 4),
  "normal": (0.5, 65, 8),
  "alta": (0.75, 75, 12),
}
CALIDAD_DEFECTO = "normal"
FPS_MAX_GRANDE_MICI = 5   # protege el refresco de la pantalla fisica del comma 4

ANCHO_GRANDE, ALTO_GRANDE = 2160, 1080   # tamano logico de la interfaz 3X

MAGIA = b"OS"
VERSION_CABLE = 1
MAX_ENTRADA = 8 * 1024
MAX_EVENTOS = 64


def superficie_auto(tipo_dispositivo: str) -> str:
  """`auto` = espejo en el 3X (tici/tizi), interfaz 3X virtual en el comma 4 y en el PC."""
  return ESPEJO if tipo_dispositivo in ("tici", "tizi") else GRANDE


def fps_max(calidad: str, superficie: str, tipo_dispositivo: str) -> int:
  fps = CALIDADES.get(calidad, CALIDADES[CALIDAD_DEFECTO])[2]
  if superficie == GRANDE and tipo_dispositivo == "mici":
    fps = min(fps, FPS_MAX_GRANDE_MICI)
  return fps


def empaquetar(cabecera: dict, jpeg: bytes = b"") -> bytes:
  """Mensaje de `orbit/v2/scr/<d>`: magia, version, longitud de cabecera (u16 BE), JSON, JPEG."""
  cab = json.dumps(cabecera, separators=(",", ":"), ensure_ascii=False).encode()
  return MAGIA + bytes((VERSION_CABLE,)) + struct.pack(">H", len(cab)) + cab + jpeg


def desempaquetar(datos: bytes) -> tuple[dict, bytes]:
  """Inverso de empaquetar. Lanza ValueError si el mensaje no es de este contrato."""
  if len(datos) < 5 or datos[:2] != MAGIA or datos[2] != VERSION_CABLE:
    raise ValueError("no es un mensaje de pantalla v1")
  n = struct.unpack(">H", datos[3:5])[0]
  if len(datos) < 5 + n:
    raise ValueError("cabecera truncada")
  return json.loads(datos[5:5 + n]), datos[5 + n:]
