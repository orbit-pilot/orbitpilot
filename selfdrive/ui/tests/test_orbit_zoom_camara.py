"""El zoom de la camara de carretera cubre la Vista 3X (2160x1080) con cualquier sensor y calibracion.

Sin GL ni ventana: se llama a _calc_frame_matrix con un self falso y el rect destino se calcula
igual que CameraView._render.
"""
from types import SimpleNamespace

import pyray as rl
import pytest

from openpilot.common.transformations.camera import DEVICE_CAMERAS, view_frame_from_device_frame
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.ui import UI_BORDER_SIZE
from openpilot.selfdrive.ui.onroad import augmented_road_view as arv

W, H = 2160, 1080
CALIBRACIONES = {"centrada": (0., 0.)} | {f"yaw{y:+}_pitch{p:+}": (y, p) for y in (-0.08, 0.08) for p in (-0.05, 0.05)}


def _destino(m, rect):
  # igual que CameraView._render
  sx, sy = rect.width * m[0, 0], rect.height * m[1, 1]
  x = rect.x + (rect.width - sx) / 2 + m[0, 2] * rect.width / 2
  y = rect.y + (rect.height - sy) / 2 + m[1, 2] * rect.height / 2
  return x, y, sx, sy


def _calcular(monkeypatch, device_sensor, cam, calib):
  monkeypatch.setattr(arv, "ui_state", SimpleNamespace(sm=SimpleNamespace(recv_frame={"liveCalibration": 1})))
  yaw, pitch = CALIBRACIONES[calib]
  if calib == "centrada":
    vc = view_frame_from_device_frame
  else:
    vc = view_frame_from_device_frame @ rot_from_euler([0., pitch, yaw])
  rect = rl.Rectangle(0, 0, W, H)
  falso = SimpleNamespace(
    _content_rect=rl.Rectangle(UI_BORDER_SIZE, UI_BORDER_SIZE, W - 2 * UI_BORDER_SIZE, H - 2 * UI_BORDER_SIZE),
    device_camera=DEVICE_CAMERAS[device_sensor], stream_type=cam,
    view_from_calib=vc, view_from_wide_calib=vc,
    _matrix_cache_key=None, _cached_matrix=None,
    model_renderer=SimpleNamespace(set_transform=lambda _: None),
  )
  return arv.AugmentedRoadView._calc_frame_matrix(falso, rect), rect, falso


@pytest.mark.parametrize("calib", CALIBRACIONES)
@pytest.mark.parametrize("cam", [arv.ROAD_CAM, arv.WIDE_CAM])
@pytest.mark.parametrize("device_sensor", list(DEVICE_CAMERAS))
def test_la_imagen_cubre_el_contenido(monkeypatch, device_sensor, cam, calib):
  if cam == arv.WIDE_CAM and not DEVICE_CAMERAS[device_sensor].ecam.focal_length:
    pytest.skip("el neo no tiene camara ancha")
  m, rect, _ = _calcular(monkeypatch, device_sensor, cam, calib)
  x, y, w, h = _destino(m, rect)
  b, e = UI_BORDER_SIZE, 1e-6
  assert x <= b + e and y <= b + e and x + w >= W - b - e and y + h >= H - b - e, (x, y, w, h)


@pytest.mark.parametrize("calib", CALIBRACIONES)
@pytest.mark.parametrize("device_sensor", [("tizi", "ar0231"), ("tici", "ox03c10")])
def test_el_3x_sigue_en_zoom_1_1(monkeypatch, device_sensor, calib):
  m, _, falso = _calcular(monkeypatch, device_sensor, arv.ROAD_CAM, calib)
  cx = falso.device_camera.fcam.intrinsics[0, 2]
  assert m[0, 0] == pytest.approx(1.1 * 2 * cx / (W - 2 * UI_BORDER_SIZE), abs=0, rel=1e-12)
