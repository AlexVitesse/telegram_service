# Changelog — telegram_service (VPS)

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/). Una entrada por día de despliegue,
con los commits de `main`. Lo más reciente, arriba.

## 2026-12-17 — `7ca947a..ca463dc` (en producción ≈15:11 CST) — tiempo de sirena y horario con `source`

### Agregado
- Tiempo de sirena (17-dic): la app escribe `TiempoSirena` (minutos, 0 = hasta que la apaguen, 0..240) y el VPS
  manda `set_siren_time {"min"}` a la central (encolado si está sin conexión), en cambio directo y en patch.

### Cambiado
- Encuesta: si falta `TELEGRAM_ADMIN_CHAT_ID`, el aviso de 2★ o menos deja un warning en el log en vez de perderse
  en silencio.

## 2026-12-02 — `831f62d..7ca947a` (en producción ≈19:50 CST) — entregas editables en el panel

### Agregado
- `/panel` → Entregas: lápiz por fila para cambiar «Cambio» (No ha solicitado / Solicitó cambio / Cambio entregado),
  «Situación» y «Retroalimentación». `POST /panel/entrega` (mismo login y cabecera `X-Panel` que `/panel/mensaje`)
  guarda en `entregas.json` (escritura atómica) con quién y cuándo editó; si la fila no coincide con el nombre, 409.
  Volver a convertir el Excel con `entregas_desde_excel.py` pisa estas ediciones.

## 2026-12-02 — `7f8bfbe..831f62d` (en producción ≈15:06 CST) — encuesta de satisfacción (#363)

### Agregado
- `POST /encuesta` (token de Firebase): `{"estrellas": 1-5, "comentario"?, "version"?, "plataforma"?}` → tabla
  `encuestas` de `uso.db`. Una respuesta por cuenta cada 20 h (un doble toque no cuenta dos veces). Con 2★ o menos
  avisa por Telegram a `TELEGRAM_ADMIN_CHAT_ID` con el nombre y el comentario.
- `/panel`: vista «Encuestas» con promedio (última respuesta de cada cliente), barras 5★→1★ y la lista con
  comentario y contacto; las de 2★ o menos marcadas en rojo.

## Sin desplegar (rama `dev`) — panel: cuentas y entregas

### Cambiado
- `/panel`: «Centrales» muestra solo las registradas (con dueño); las sin dueño (no reclamadas o nodos rotos con
  MAC cortada) van a la pestaña «Sin dueño» y ya no cuentan en resumen ni cola. «Cuentas sin central» pasa a
  «Cuentas»: cada persona una vez, con sus centrales (dueño o familiar), alta y última vez en la app.

### Agregado
- Vista «Entregas»: la lista de equipos entregados de Pedro (`entregas.json`, fuera de git), con enlace a la cuenta
  de la app cuando el nombre coincide. `entregas_desde_excel.py` convierte su Excel.

## 2026-12-02 — `75e0572..3e5c165` (en producción 11:43 CST) — panel de clientes

### Agregado
- Registro de uso (`uso.py`, SQLite `uso.db`, ruta en `USO_DB`): armados y desarmados con su fuente (sin los
  duplicados `local`/`boot`), alarmas, fin de alarma, reinicios y reconexiones con segundos fuera. Dedup por
  `event_id` (QoS 1). Lo llena `main.py` (`_handle_event`, `_handle_device_reconnect`). Empieza vacío: no hay
  histórico anterior.
- `GET /panel`: tablero del equipo (HTTP Basic, cuentas en `PANEL_USUARIOS=juan:clave,...`; sin la variable, 404;
  10 fallos en 15 min bloquean la IP). Vistas Resumen, Por llamar, Centrales y Cuentas sin central; ficha por
  central; semáforo activa/en riesgo/dormida/sin conexión y motivos para llamar. Cruza Firebase Auth, RTDB y `uso.db`.
- `POST /panel/mensaje {"telegram","texto"}`: el equipo escribe al cliente con el bot («💬 Equipo Sentinel: …»).
  Exige la cabecera `X-Panel: 1` (protección CSRF). La respuesta del cliente le llega al bot.
- `test_panel.py` (6 pruebas).

## 2026-11-30 — `cb438f5..6f6f847` (en producción: 75db6d6 11:19, 3be98d5 12:12, fdcdf0f 13:48, 466ee19 ~15:05, 6f6f847 15:20 CST; reglas RTDB de #314 publicadas)

### Agregado
- Permisos por persona (#314): Familia o Administrador, que elige el dueño con `POST /equipos/miembros/rol`
  (`miembros/{uid}/rol` = `familia` | `admin`, aviso push a la persona). Administrador: además horarios, bengala,
  modo y sensores, en Telegram (`centrales_ajustes`, `puede_ajustar`) y en la app (reglas RTDB). Invitar, quitar,
  cambiar permisos, editar la central y aprobar `/join_` siguen siendo solo del dueño. `test_roles.py`; 84 casos de
  reglas en el emulador. KB 12 y 05.
- Modo local para familiares (#283): la llave de familia que manda la central (`key_fam`) se guarda en
  `ESP32/{mac}/LocalFam`, que leen los miembros; la del dueño sigue solo en `Locales/{mac}`. Al quitar a un miembro se
  pide `local_rotate {"familia": true}` (el firmware anterior ignora el argumento y rota todo, como antes). KB 12.
- Traspaso con código de alta (#260): `/equipos/reclamar` acepta `codigo`; si su SHA-256 coincide con el que mandó
  la central (evento `codigo_alta`, 15 min) se gasta y se traspasa; si aún no llegó, 409 (la app reintenta); si no
  coincide, 403. Una central con firmware 2026.11.26+ ya no se traspasa sin código («Actualiza la app»); las de
  firmware anterior siguen con la ventana de 15 min. `test_codigo_alta.py`.
- Telegram para familiares de la app (#308): un miembro de "Personas con acceso" con su Telegram vinculado usa
  `/on`, `/off`, `/status` y `/disparo` (y Senti para armar, desarmar y estado) en esa central. Va por el mismo camino
  que la `Orden` de la app, con aviso al dueño; lo demás responde "solo el dueño". `/help` muestra solo lo suyo. Los
  avisos de la central le siguen llegando en la app, no por Telegram. KB 12 y 05 al día. `test_telegram_familia.py`.

### Cambiado
- El "Usuario 2" de Telegram (`Telegram_ID_2`, el de `/join_`) queda como Familia (#314): arma, desarma, ve el
  estado, `/disparo`, sus avisos y los botones de la alarma; horarios, bengala, modo y sensores ya no ("solo el dueño
  o un administrador"). Hay que avisar a los clientes que lo usaban para eso.
- `/status`: con firmware nuevo el horario cuenta como activo si lo está cualquiera de la lista (`horarios_activos`,
  #309); con firmware anterior sigue `auto_schedule_enabled`. Se guarda también en `Telemetry`.
- Sensores nuevos (#313): «Ignorar» en Telegram marca `Pendientes/{id}/ignorado` en vez de solo cambiar el texto; no
  vuelve a avisar y se autoriza después con `/sensores` o en la app («Ignorados»). KB 04 y 14.

### Arreglado
- El aviso de Chat ID inválido (relleno como «1234») sale una vez por valor, no en cada lectura de chats.
- `test_botones_alarma.py` vuelve a pasar y entra en la suite del despliegue.

### Revertido
- `8b14890` (#309, margen de 5 s tras un `system_armed` «local»): estuvo de ~15:05 a 15:20. Al armar por la red
  local la central manda el INICIO de la cuenta también con «local», y la telemetría de la cuenta puso `Estado=False`
  unos 55 s (solo LORA Test). Revertido en `6f6f847`.

- `/sensores`: un sensor sin autorizar sale «⏳ … (sin autorizar)» y uno ignorado «⏳ … (ignorado)»; antes salían en
  verde como los autorizados (#313).
- Senti: «¿Cómo agrego un sensor?», «¿Qué puede hacer un familiar administrador?» y «¿Cómo deshago un sensor que
  ignoré?» contestaban «no encontré información» o algo equivocado. Eran títulos de la KB (14 y 12) que la búsqueda
  no relacionaba con la pregunta.
- Sensor de puerta (#341, reporte de Pedro): `door_open` entra como `alarm_triggered`. Antes la puerta hacía
  sonar la central pero en Telegram solo llegaba «Puerta/ventana abierta», sin pregunta de bengala (la central se
  quedaba esperando), sin botones ni recordatorios y sin Alarming. `test_bengala_nombres.py`.
- Una telemetría hecha durante la cuenta de salida (`armed=false` a propósito) que llegaba tarde podía marcar como
  desarmada una central armada: pasado el margen, medido con la hora del VPS, llamaba a `set_armed_state(False)`, que
  escribe `Estado` (#309; el 25-nov dejó `Telemetry.armed=false` en LORA Test; el 26-nov se midieron 37 s de
  retraso en el banco). Ahora se mira la hora de la central: si la telemetría es de antes del último armado o
  desarmado + tiempo de salida + 5 s, no toca el estado ni el campo `armed`. `test_telemetria_tardia.py`.
- `/horarios on` y «activa el horario» por Senti se deshacían solos (#315): el `update()` del bot en `/Horarios`
  llega al listener como `patch` en "/" con rutas planas, se tomaba por el árbol entero y el horario recién habilitado
  quedaba "huérfano": deshabilitado y mandado así a la central. Ahora solo un `put` en la raíz vale como árbol
  completo. `test_horario_patch.py`.
- Vincular Telegram borra el "sin cuenta" que el bot guardaba 5 min de ese chat (#308).
- Senti: los modelos gpt-oss de Groq van con `reasoning_effort="low"`; el razonamiento se comía `max_tokens` y Groq
  devolvía vacío (24-nov). Segundo modelo de Groq de respaldo con su propio tope de tokens/minuto
  (`GROQ_FALLBACK_MODEL`, por defecto `openai/gpt-oss-120b`) antes de caer a Ollama: el 429 del plan gratuito
  dejaba a Senti «no disponible» (#311).

## 2026-11-24 — desde `950d03d` (en producción)

### Agregado
- Bot: `/modo auto`, `/modo pregunta` y `/sensores`, como el Manual alarma 3.0; siguen `/auto`, `/preguntar` y
  `/sensors` (`4f10edf`).
- Aviso al dueño cuando la central rechaza un módulo por el tope de 5 vinculados (`cmd_ack` con `motivo: "tope"`)
  (`d77a7b8`).
- KB de Senti: instalar la app, vincular Telegram desde la app, cambiar la red WiFi, SOS sin conexión, seguridad de
  la bengala y demás temas del Manual 3.0 (`aba092f`, `854a801`).
- KB de familia con las preguntas tal cual las hace el cliente: cuánto dura el código, si un familiar cambia
  horarios, código de la app frente a `/join_` de Telegram y un apartado propio para salir de una central compartida
  (Senti lo ponía dentro de "Personas con acceso" y decía que avisaba al dueño; no avisa).
- KB: qué es Senti y que no necesita configuración (antes "¿cómo configuro a Senti?" traía la configuración de la
  central) (`f606570`).
- Pruebas: `test_cache_eventos.py`, `test_comandos_manual3.py`, prueba anti-jerga en la KB, casos nuevos en las
  baterías de emulador (reglas 60, familia 25, vinculación 22).

### Cambiado
- La llave del modo local se guarda en `Locales/{mac}` (solo la lee el dueño); la copia en `ESP32/{mac}/Local` queda
  solo para centrales sin miembros (`af50c99`).
- `LOCAL_ROTATE` no caduca y se reenvía cada 10 min hasta el `cmd_ack` de la central (`9d15596`).
- `/start` de Telegram vincula por una ficha aleatoria de la cuenta (`Usuarios/{uid}/enlaceTelegram`); el uid a pelo
  solo vale para cuentas sin centrales ni membresías (`639307c`).
- KB y prompts de Senti en lenguaje de cliente (sin servidor, Python, MQTT, Firebase…) y con la redacción del Manual
  3.0, que es la referencia oficial (`aba092f`, `854a801`); botón de ventas «Más info» sin MQTT/TLS (`23b3b27`).

### Arreglado
- La caché del listener aplica los eventos por ruta completa: un cambio en `miembros/{uid}` dejaba la lista de
  miembros rota (`950d03d`).
- El aviso al dueño de una orden de familia sale aunque el `ts` no sea representable (`950d03d`).
- Quitar a un miembro se puede reintentar sin dejar Usuario 2 de Telegram, llave vieja ni códigos a medio canjear
  (`6bf5c9f`).
- Una orden de miembro que no se pudo publicar por MQTT ya no se da por hecha (`2a6611b`).
- Senti: un JSON inválido de Groq también prueba el Ollama de respaldo (`c07e998`).

## 2026-11-23 — `4436824..68a1ce0` (en producción por partes, última 14:47 CST)

### Agregado
- Familia #124 F1: invitar (QR 15 min o código de 24 h, un solo uso), unirse, quitar, salir, `Orden` de miembros con
  aviso al dueño y push autoritativo (`21ed520`).
- KB de familia para la app 8.2 (`823ce07`).
- Senti: Ollama local del VPS como última reserva (`fb9d883`).
- Baterías contra el emulador: reglas F0 (`4436824`), familia y vinculación (`76f7631`).

### Cambiado
- Senti con Groq de principal (`openai/gpt-oss-20b`) y Ollama local de respaldo; fuera Ollama Cloud (`fb9d883`,
  `68a1ce0`).

### Arreglado
- 503 en traspaso/quitar/salir por transacciones con `None` (`fd43650`).
- El traspaso borra también `Orden` (`60fc417`).

## Anteriores

Changelogs previos, en texto: [CHANGELOG_2026-09-02.txt](CHANGELOG_2026-09-02.txt),
[CHANGELOG_2026-09-01.txt](CHANGELOG_2026-09-01.txt), [CHANGELOG_2026-01-15.txt](CHANGELOG_2026-01-15.txt).
Entre septiembre y el 22-nov no se llevó changelog: ver `git log` y los resúmenes de sesión del proyecto.
