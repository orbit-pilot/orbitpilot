# ORBIT · Pantalla remota (la interfaz del 3X en el móvil)

Fecha: 2026-12-01. Estado: diseño aprobado por encargo nocturno (el usuario pidió implementarlo
sin preguntas; las decisiones tomadas sin consulta están en la sección 10 para revisarlas).

## 1. Qué se pide

- **comma 4**: su pantalla es enana (536x240). En la app debe poder verse **la interfaz del 3X**
  (2160x1080), viva, como si el móvil fuese la pantalla de un 3X, con todos sus botones funcionando.
- **comma 3X**: la app debe poder ver **su pantalla en tiempo real** (espejo) y tocarla: lo que se
  cambie desde el móvil se cambia en el comma.

Criterio de éxito: desde la app, en un comma 4, se abre la vista 3X, se navega a Ajustes, se cambia
un ajuste y el comma lo aplica (su Param cambia). En un 3X, la app ve lo mismo que su pantalla y un
toque en el móvil hace lo mismo que un toque en el comma.

## 2. Enfoque elegido

**La interfaz la sigue dibujando el código real de openpilot, en el propio comma.** El proceso `ui`
captura fotogramas, los comprime a JPEG y los publica por MQTT. La app los pinta y devuelve los
toques, que se inyectan en la interfaz como si fueran del táctil.

Dos superficies, una sola tubería:

| Superficie | Qué se ve | Por defecto en |
|---|---|---|
| `espejo` | La pantalla física tal cual (misma navegación que el comma). | comma 3X (tici/tizi) |
| `grande` | Una interfaz 3X **virtual** e independiente, dibujada fuera de pantalla dentro del mismo proceso `ui`. | comma 4 (mici) y PC |

Las dos valen en los dos modelos (la app deja elegir): `grande` en un 3X da una segunda interfaz 3X
independiente; `espejo` en un comma 4 enseña su pantalla pequeña.

### Por qué no otras opciones (descartadas tras medir)

- **Rehacer la interfaz del 3X en Flutter**: la interfaz de este fork tiene ~15 paneles de ajustes
  de sunnypilot + ORBIT y una vista de conducción con decenas de capas. Duplicarla es inmantenible y
  nunca tendría "todos y cada uno de los botones".
- **Un segundo proceso que dibuje la UI grande en el comma**: el backend de raylib del comma
  (`rcore_comma.c`, DRM/GBM/EGL) exige ser maestro DRM o recibir el fd del display; no hay modo sin
  pantalla. No se puede abrir una segunda ventana.
- **Dibujar en el servidor con los datos del coche**: habría que reenviar decenas de servicios cereal
  y fingir Params, red y actualizaciones en el servidor. Frágil y caro.

### Prueba de viabilidad (hecha en el PC, 2026-12-01)

Proceso mici (536x240) con `MiciMainLayout` en pantalla y un `MainLayout` grande construido con pila
de navegación, ticks y ratón propios, dibujado en un `RenderTexture` de 1080x540 (escala 0,5):
render correcto del home ORBIT grande, toques inyectados que abren diálogos **solo** en la pila
virtual (la pila mici no cambia), JPEG q70 de 10-45 KB, codificación 1-10 ms en el PC.

## 3. Arquitectura

```
 app (Flutter)                broker mosquitto (dynsec)             comma
 ─────────────                ─────────────────────────             ─────
 POST /api/devices/<d>/pantalla ──► backend ── verbo `screen` ──► orbit/v2/cmd/<d>
                                    (dueño, auditoría, token)        │ CommandRouter (REMOTE_OFF, TTL)
                                                                     ▼ handle_screen
                                                     manager: SesionPantalla + PantallaSender (hilo)
                                                       │ cereal orbitPantallaCtl (JSON)   ▲ cereal orbitPantalla (JPEG)
                                                       ▼                                  │
                                                     proceso ui: PantallaRemota (captura + inyección)
 suscribe orbit/v2/scr/<d>  ◄──────────────── publica fotogramas (QoS 0) ◄─ PantallaSender
 publica  orbit/v2/scrin/<d> ───────────────► MQTTComandos.on_message ──► SesionPantalla (token)
```

### 3.1 Piezas por repositorio

**Firmware (openpilot, rama `orbit-pantalla`)**

| Fichero | Papel |
|---|---|
| `cereal/custom.capnp`, `cereal/log.capnp`, `cereal/services.py` | `CustomReserved11/12` pasan a `OrbitPantalla` y `OrbitPantallaCtl` (mismos IDs de struct, mismos ordinales @137/@138). Servicios `orbitPantalla` (no se loguea, `QueueSize.BIG`: msgq aborta con mensajes de más de 1/3 de la cola) y `orbitPantallaCtl` (no se loguea). |
| `orbit/pantalla_remota.py` (nuevo) | Lado manager: formato del cable, validación de entradas, `SesionPantalla` (estado, token, caducidad, control de flujo) y `PantallaSender` (hilo: cereal ⇄ MQTT). Sin dependencias de raylib. |
| `orbit/command_spec.py`, `orbit/mqtt_comandos.py` | Verbo `screen` + `handle_screen`; suscripción y despacho de `orbit/v2/scrin/<d>`. |
| `orbit/mqtt_envio_general.py` | Arranca y para `PantallaSender` con el cliente MQTT compartido (como `CameraSender`). |
| `system/ui/lib/application.py` | Gancho post-frame (`add_post_frame_hook`) y textura principal activable en caliente (para `espejo`). |
| `selfdrive/ui/orbit_pantalla.py` (nuevo) | Lado ui: recibe control, captura, codifica JPEG en un hilo, inyecta toques, dibuja el indicador "pantalla compartida". |
| `selfdrive/ui/orbit_superficie.py` (nuevo) | `SuperficieGrande`: aísla el `MainLayout` grande (pila, ticks, ratón, tamaño, `big_ui`, PubMaster, lecturas directas de raylib) y lo dibuja en su FBO. |
| `selfdrive/ui/ui.py` | Crea `PantallaRemota`, registra el gancho y pinta el indicador. |

**Backend (ORBIT-IoV)**

| Fichero | Papel |
|---|---|
| `backend/server/commands.py` | Verbo `screen` en la tabla espejo del contrato (modo observador, TTL 10 s, args). |
| `backend/main.py` (ruta) | `POST /api/devices/<d>/pantalla`: dueño, `https_required`, límite de ritmo, genera `sid` y `token`, publica el verbo, audita **sin el token**. |
| `backend/server/mqtt_acl.py` | Dispositivo: publica `orbit/v2/scr/{d}`, lee `orbit/v2/scrin/{d}`. Usuario: lee `orbit/v2/scr/{d}` y **publica** `orbit/v2/scrin/{d}` solo en sus coches (no el comodín de superadmin). |

**App (ORBIT-IoV/app)**

| Fichero | Papel |
|---|---|
| `lib/services/mqtt_service.dart` | `publicar(topic, bytes)` y suscripción binaria a un topic suelto (sin `json.decode`). |
| `lib/services/pantalla_remota_service.dart` (nuevo) | Sesión: REST de arranque, suscripción, acks, keepalive, toques por lotes, parada. |
| `lib/screens/pantalla/pantalla_remota_screen.dart` (nuevo) | Pantalla completa apaisada: imagen, gestos, barra (volver, superficie, calidad, estado). |
| `lib/screens/device_detail_screen.dart` | Botón de entrada ("Vista 3X" en comma 4, "Pantalla del comma" en 3X). |

## 4. Contratos (fuente única de verdad)

### 4.1 Topics MQTT

| Topic | Quién publica | Quién lee | QoS | Retain |
|---|---|---|---|---|
| `orbit/v2/scr/<dongle>` | comma | app (dueños) | 0 | no |
| `orbit/v2/scrin/<dongle>` | app (dueños) | comma | 0 | no |

El backend **no** se suscribe a ninguno de los dos (no carga la ingesta).

### 4.2 Verbo `screen` (backend → comma por `orbit/v2/cmd/<d>`)

- `mode_min = observador`, `gates = 0`, `arma_actuador = False`, `toca_plano = False`, TTL 10 s,
  sin límites de onroad (vale parado y en marcha), `handler_name = "handle_screen"`.
- `args`:
  - `action`: `"start"` | `"stop"` (obligatorio).
  - `surface`: `"auto"` | `"espejo"` | `"grande"` (opcional, por defecto `"auto"`).
  - `quality`: `"ahorro"` | `"normal"` | `"alta"` (opcional, por defecto `"normal"`).
  - `sid`: 8-16 caracteres `[0-9a-f]` (obligatorio). Identificador PÚBLICO de la sesión.
  - `token`: exactamente 32 caracteres `[0-9a-f]` (obligatorio con `start`). Capacidad SECRETA.
- Con `OrbitRemoteOff` activo el router ya rechaza con `REMOTE_OFF` (no se toca).
- `start` sustituye a cualquier sesión previa (la previa termina con motivo `reemplazada`).
- `auto` = `espejo` en tici/tizi, `grande` en mici y PC.
- El ACK `applied` lleva en `detail` la superficie efectiva: `"surface=grande"`.

### 4.3 Fotogramas y estado (`orbit/v2/scr/<d>`, binario)

```
byte 0-1  : b"OS"                         (magia)
byte 2    : 1                             (versión)
byte 3-4  : uint16 big-endian = N         (longitud de la cabecera)
byte 5..  : N bytes de JSON UTF-8 compacto (cabecera)
resto     : JPEG (vacío en mensajes de estado)
```

Cabecera de fotograma: `{"k":"f","sid":"…","n":123,"w":1080,"h":540,"sup":"grande","ts":<ms epoch>}`.
En marcha lleva además `"sv":1` (solo ver: el comma no atiende toques; la app no debe ofrecerlos).

Cabecera de estado: `{"k":"e","sid":"…","e":"activa"|"fin"|"error","motivo":"…","sup":"…","w":…,"h":…,"ts":…}`.
- `activa`: al arrancar y cada 3 s mientras no haya fotogramas nuevos (la pantalla no cambia):
  la app sabe que la sesión sigue viva. Lleva `"sv":1` si el último mensaje de la ui era en marcha.
- `fin`, motivos: `parada`, `caducada`, `reemplazada`, `remoto_off`, `duracion_maxima`.
- `error`, motivos: `superficie_no_disponible`, `ui_sin_respuesta`.

### 4.4 Entradas (`orbit/v2/scrin/<d>`, JSON UTF-8, ≤ 8 KB)

Todas llevan `"v":1` y `"tk":"<token>"`. El comma descarta en silencio lo que no cuadre (token
distinto por comparación de tiempo constante, sesión inactiva, tamaño, JSON roto).

- `{"k":"vivo"}`: keepalive, cada 5 s. Sin ninguna entrada válida en 15 s la sesión caduca.
- `{"k":"ack","n":123}`: fotograma `n` pintado. Control de flujo (4.5).
- `{"k":"ev","ev":[["d",x,y,t],["m",x,y,t],…,["u",x,y,t]]}`: toques. `d`=apoya, `m`=mueve, `u`=levanta.
  `x`,`y` normalizados a [0,1] sobre la imagen. `t` = ms relativos dentro del lote (≥ 0, crecientes).
  Máximo 64 eventos por lote.
- `{"k":"cfg","q":"ahorro"|"normal"|"alta","sup":"espejo"|"grande"}`: cambia calidad o superficie en caliente (campos opcionales).
- `{"k":"fin"}`: termina la sesión.

### 4.5 Control de flujo y calidad

- El comma publica el fotograma `n` solo si `n - ultimo_ack <= 2`. Si no, guarda solo el más reciente
  (los intermedios se tiran). Así nunca se acumula retraso en redes lentas.
- Fotogramas idénticos (CRC32 de los píxeles) no se envían; en su lugar, estado `activa` cada 3 s.
  Aun así, cada 6 s sin cambios se manda un fotograma completo: con QoS 0 el último puede perderse
  y la app se quedaría con una imagen desfasada.
- Un JPEG de más de 1 000 000 bytes se recodifica una vez con calidad −25; si sigue sin caber, ese
  fotograma se descarta (log con límite de ritmo). `orbitPantalla` va en `QueueSize.BIG`.

| Calidad | Escala (sobre 2160x1080) | JPEG | fps máx. |
|---|---|---|---|
| `ahorro` | 0,4 → 864x432 | 55 | 4 |
| `normal` | 0,5 → 1080x540 | 65 | 8 |
| `alta` | 0,75 → 1620x810 | 75 | 12 |

- `grande` en mici: tope de 5 fps (protege el refresco de la pantalla física del comma 4).
- `espejo` usa la escala sobre el tamaño lógico de la pantalla física (536x240 en mici → máx. 1,0).

### 4.6 cereal (entre procesos del comma)

```capnp
struct OrbitPantalla @0xc2243c65e0340384 {   # ui -> manager
  sid @0 :Text;  seq @1 :UInt32;  ancho @2 :UInt16;  alto @3 :UInt16;
  superficie @4 :Text;  jpeg @5 :Data;  tCapturaMs @6 :UInt64;  estado @7 :Text;
  soloVer @8 :Bool;       # en marcha: la ui no inyecta toques remotos
}
struct OrbitPantallaCtl @0x9ccdc8676701b412 { # manager -> ui
  json @0 :Text;
}
```

JSON de `OrbitPantallaCtl`:
- `{"k":"inicio","sid":…,"sup":"espejo"|"grande","q":…}`: activa o reconfigura.
- `{"k":"vivo","sid":…}`: cada 2 s mientras haya sesión. Si la ui pasa 10 s sin recibirlo, deja de
  capturar sola (el hilo del manager murió). Si el manager lleva ≥ 4 s sin nada de la ui, en vez de
  `vivo` manda `inicio` cada 2 s hasta que vuelva: una ui reiniciada no tiene sid e ignora `vivo`
  (`inicio` con el mismo sid es idempotente en la ui).
- Si el `sid` del PantallaSender ya no es el de la sesión (otro sender, tras reiniciarse el hilo del
  manager, se llevó el aviso de fin), deja de publicar.
- `{"k":"ev","sid":…,"ev":[[fase,x,y,t],…]}`: toques ya validados (coordenadas normalizadas).
- `{"k":"fin","sid":…}`.

En sentido contrario, si la pantalla no cambia, la ui manda cada 2 s un `OrbitPantalla` con `jpeg`
vacío (latido). Si el manager pasa 10 s sin nada de la ui con una sesión activa, publica el estado
`error` con motivo `ui_sin_respuesta`, sin cerrar la sesión: la ui puede volver tras reiniciarse.

El token **nunca** llega al proceso ui: lo valida el manager.

## 5. Proceso ui: captura e inyección

- **Gancho post-frame** en `GuiApplication.render()`, después de `end_drawing()` (y también en la rama
  de pantalla apagada). Ahí no hay ningún frame abierto, así que se puede usar `begin_texture_mode`.
- **`espejo`**: al activarse se crea en caliente la textura principal (`gui_app._render_texture`), así
  el frame físico queda en un FBO; se reescala al FBO de salida y se lee. Al terminar se libera (si no
  existía antes). Los toques se añaden a la cola del `MouseState` físico (ranura 0).
- **`grande`**: `SuperficieGrande` se construye la primera vez que hace falta y vive para siempre (con
  el GC apagado, destruirla dejaría ciclos). Dentro de su contexto se intercambian en `gui_app`:
  `_nav_stack`, `_nav_stack_ticks`, `_nav_stack_widgets_to_render=1`, `_mouse_events`,
  `_last_mouse_event`, `_width/_height=2160x1080`, `_scale=escala`, y `big_ui` devuelve `True`.
  Durante la construcción, `messaging.PubMaster` es un sustituto mudo (si no, el segundo publicador de
  `bookmarkButton` del proceso le quitaría el canal al de la ui física). Durante el render,
  `rl.get_mouse_position`, `rl.is_mouse_button_down` y `rl.get_mouse_wheel_move` devuelven el puntero
  virtual **solo en el hilo de render** (el hilo del táctil físico llama a las mismas funciones).
  Los `ServerMonitor` creados por la superficie se pausan sin sesión.
- **Captura**: dibujar al FBO de salida, `rl.load_image_from_texture`, copiar bytes, `rl.unload_image`.
  CRC32; si cambió, a una cola de 1 (se descarta si el codificador va ocupado). Hilo codificador:
  `PIL.Image.frombuffer("RGBX", …, "raw", "RGBX", 0, -1)` (voltea gratis) → JPEG → `PubMaster`.
- **Mientras hay sesión** el comma no se duerme (`device._reset_interactive_timeout()` cada segundo):
  si no, la ui no pinta y los widgets ignoran toques (`device.awake`).
- **Indicador** en la pantalla física: píldora "Pantalla en el móvil" (3X arriba al centro; mici
  punto + texto corto). Transparencia: el conductor sabe que alguien ve o toca su comma.
- **Fallo**: cualquier excepción en la superficie termina la sesión (`error`/`superficie_no_disponible`),
  restaura el estado de `gui_app` y raylib, y deja la superficie desactivada hasta reiniciar la ui.
  La ui física nunca se cae por esto.
- **GC apagado**: nada de ciclos por frame. Test con `gc.disable()` + N capturas + `gc.collect() == 0`.

## 6. Seguridad

- Arrancar sesión: solo el dueño (`require_device_owner`), por HTTPS, con límite de ritmo, auditado
  (el `token` se guarda redactado). El comma la rechaza si el interruptor local `OrbitRemoteOff` está
  activo; si se activa durante una sesión, la sesión termina (`remoto_off`) en ≤ 1 s.
- Toques: el broker solo deja publicar en `scrin` a los dueños del coche; el comma además exige el
  `token` de la sesión activa (32 hex, aleatorio, solo lo conocen el backend, el comma y la app que la
  abrió). El `sid` es público (va en cada fotograma); el `token`, nunca.
- **Solo con conexión segura.** En el listener legacy (1883, anónimo) cualquiera puede leer
  `orbit/v2/cmd/<d>`, así que ahí el token no sería secreto. El comma rechaza `screen start` con
  motivo `INSECURE_LINK` si su enlace MQTT no es el autenticado (Funnel con credencial), y
  `PantallaSender` no publica nada en legacy. El rol anónimo del broker no tiene ningún permiso sobre
  `scr` ni `scrin`.
- Una sesión cada vez por coche. Caduca a los 15 s sin entradas válidas. Duración máxima 2 h.
- **En marcha (`started`) la pantalla remota es solo ver**: la ui no inyecta ningún toque remoto
  (ni espejo ni grande) y marca los fotogramas con `soloVer` (`"sv":1` en el cable).
- **Parado funciona todo salvo lo que concede autoridad sobre los actuadores, que exige un toque
  físico.** Los toques remotos entran como `MouseEventRemoto` (subclase de `MouseEvent`). Un widget
  con `_solo_toque_fisico = True` no los ve, ni él ni nada de lo que pinta dentro
  (`gui_app.mouse_events` los oculta mientras se pinta), y lo que empuja a la pila al tocarlo (su
  diálogo de confirmar) hereda la marca. Marcados: Aceptar del aviso de petición de modo (3X) y su
  deslizador (mici); los selectores de modo de volante (3X entero, mici los modos distintos de Comma)
  y sus diálogos; la confirmación de armar el banco (3X y mici); envío y red de la Jetson (3X y
  mici) y sus teclados. Bajar autoridad (rechazar, volver a Comma en mici, desarmar, valores seguros,
  desarmar todo) sigue valiendo en remoto.
- `MQTTComandos` ignora `scrin` en legacy tras haber usado Funnel, y el log de depuración guarda los
  `cmd` con `args.token` redactado.
- Privacidad: los fotogramas no se guardan en ningún sitio (ni rlog, ni backend, ni disco).

## 7. Rendimiento y riesgos conocidos

- 3X `espejo` en `normal`: una lectura de 1080x540 por fotograma (≤ 8 fps) + JPEG en otro hilo.
- comma 4 `grande`: dibujar la UI grande cuesta CPU en el proceso ui; con tope de 5 fps puede haber
  algún tirón en la pantalla pequeña mientras dura la sesión. Sin sesión, coste cero.
- Memoria: la superficie grande carga sus texturas la primera vez (decenas de MB). Se queda cargada.
- Ancho de banda (`normal`, vista de conducción): ~40-80 KB por fotograma, ≤ 8 fps → ≤ 640 KB/s
  como máximo; en ajustes casi 0 (fotogramas idénticos no se mandan).
- Sin probar en hardware real (no hay comma esta noche): verificado en el PC con la UI real.

## 8. Pruebas

- Firmware: formato del cable, validación de entradas y token, caducidad, control de flujo,
  verbo `screen` en el contrato y en el router; render en subproceso (mici + superficie grande,
  toques que cambian un Param real; espejo); fugas con GC apagado.
- Backend: ruta (dueño, no dueño, dispositivo sin soporte, redacción del token), ACL de dynsec.
- App: análisis estático sin avisos, tests del formato del cable, del mapeo de coordenadas y de la
  sesión con un MQTT falso.
- Extremo a extremo en el PC: broker + backend locales, ui real del PC + hilos ORBIT, cliente que
  hace de app (REST + MQTT): ver fotogramas, tocar, comprobar el Param.

## 9. Fuera de alcance (v1)

- Vídeo H.264/WebRTC (JPEG basta para v1; WebRTC sería la v2 para la vista de conducción fluida).
- Audio, teclado físico, multitáctil (pinza).
- Varias sesiones simultáneas en un coche.

## 10. Decisiones tomadas sin consultar (revisar por la mañana)

1. Píxeles reales de la UI del comma en vez de rehacerla en Flutter (sección 2).
2. Superficie por defecto: `espejo` en 3X, `grande` en comma 4; la app deja cambiarla.
3. El interruptor local `OrbitRemoteOff` bloquea también ver la pantalla (no solo tocarla).
4. ~~Se permite tocar en marcha~~ Revisado tras la revisión de seguridad: en marcha solo ver, y lo
   que concede autoridad exige un toque físico (sección 6).
5. El comma mantiene la pantalla encendida y muestra un indicador mientras dura la sesión.
6. Firmware en rama `orbit-pantalla` (no en `orbit-master`) hasta que el usuario lo pruebe: así no
   llega solo a los coches de Javier por el espejo de SICUEM.
7. Backend y app en la rama `pantalla-remota` de ORBIT-IoV, sin fusionar ni desplegar: subir a
   `orbit-master` y desplegar en producción necesita el visto bueno del usuario.
8. Solo con enlace seguro (Funnel): en legacy no hay pantalla remota (`INSECURE_LINK`), y el
   anónimo del 1883 deja de leer `orbit/v2/cmd/<d>` de los coches con credencial Funnel.
9. El superadmin ve la pantalla solo de sus coches (no la de todos).
