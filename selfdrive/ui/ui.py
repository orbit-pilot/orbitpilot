#!/usr/bin/env python3
import os
import time

from cereal import messaging
from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware import TICI
from openpilot.common.realtime import Priority, config_realtime_process, set_core_affinity
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.main import MainLayout
from openpilot.selfdrive.ui.mici.layouts.main import MiciMainLayout
from openpilot.selfdrive.ui.ui_state import ui_state

BIG_UI = gui_app.big_ui()


def main():
  cores = {5, }
  # above plannerd and radard
  config_realtime_process(0, Priority.CTRL_HIGH)

  gui_app.init_window("UI")
  if BIG_UI:
    MainLayout()
  else:
    MiciMainLayout()

  # [ORBIT] Pantalla remota (captura + toques desde el movil). ORBIT_PANTALLA=0 la desactiva.
  pantalla = None
  if os.getenv("ORBIT_PANTALLA", "1") != "0":
    try:
      from openpilot.selfdrive.ui.orbit_pantalla import PantallaRemota
      pantalla = PantallaRemota()
      gui_app.add_post_frame_hook(pantalla.gancho)
    except Exception:
      cloudlog.exception("orbit pantalla: no se pudo iniciar")
      pantalla = None

  pm = messaging.PubMaster(['uiDebug'])
  for should_render, frame_time, cpu_time in gui_app.render():
    extra_start = time.monotonic()
    ui_state.update()

    if should_render:
      # reaffine after power save offlines our core
      if TICI and os.sched_getaffinity(0) != cores:
        try:
          set_core_affinity(list(cores))
        except OSError:
          pass

      if pantalla is not None:
        try:
          pantalla.dibujar_indicador()
        except Exception:
          cloudlog.exception("orbit pantalla: fallo al dibujar el indicador, se deja de dibujar")
          pantalla = None   # la captura sigue en el gancho; solo se pierde la pildora

      extra_cpu = time.monotonic() - extra_start
      msg = messaging.new_message('uiDebug')
      msg.uiDebug.cpuTimeMillis = (cpu_time + extra_cpu) * 1000
      msg.uiDebug.frameTimeMillis = frame_time * 1000
      pm.send('uiDebug', msg)


if __name__ == "__main__":
  main()
