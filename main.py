#!/usr/bin/env python3
"""
Servicio Bridge MQTT-Telegram para Sistema de Alarma
====================================================
Nueva arquitectura: ESP32 publica eventos, Python maneja usuarios y notificaciones.
Usa Firebase para buscar chats autorizados por deviceId.

Funcionalidades:
- Recibe eventos del ESP32 via MQTT (dispositivos/eventos)
- Busca en Firebase los chats autorizados para el deviceId
- Envia notificaciones a los usuarios autorizados via Telegram
- Recibe comandos de Telegram, verifica permisos en Firebase
- Publica comandos al topic MQTT especifico del dispositivo

Uso:
    python main.py
"""
import asyncio
import logging
import os
import signal
import sys
import time as _time
from typing import Dict, Any, Optional

import dns_respaldo
import uso
dns_respaldo.activar()  # antes que Firebase/Telegram: si el DNS del router falla, resuelve por DoH

from config import config
from device_manager import DeviceManager
from mqtt_handler import MqttHandler
from telegram_bot import TelegramBot, teclado_alarma, teclado_autorizar
from api_server import ApiSenti
from scheduler import scheduler
from fcm_handler import FCMHandler

from firebase_manager import firebase_manager
from mqtt_protocol import MqttEvent, MqttTelemetry, EventType, Command, escape_md

# Configurar logging con rotación automática
from logging.handlers import RotatingFileHandler

# Paths para comunicación con admin_bot
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(_BASE_DIR, ".service.pid")
PAUSE_FLAG = os.path.join(_BASE_DIR, ".pause_flag")

logging.basicConfig(
    level=logging.DEBUG if config.debug else logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(
            config.log_file,
            maxBytes=10 * 1024 * 1024,  # 10 MB por archivo
            backupCount=3,              # Mantener 3 archivos anteriores
            encoding='utf-8'
        )
    ]
)
# httpx registra en INFO cada peticion con su URL completa, y en la API de
# Telegram la URL lleva el token del bot (api.telegram.org/bot<TOKEN>/...):
# quedaba escrito en alarm_service.log cada pocos segundos.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


class AlarmBridgeService:
    """Servicio principal que conecta MQTT con Telegram"""

    def __init__(self):
        self.device_manager = DeviceManager(firebase_manager)
        self.mqtt = MqttHandler(self.device_manager, firebase_manager)
        self.telegram = TelegramBot(self.device_manager, firebase_manager)
        self.fcm = FCMHandler(firebase_manager)  # Push notifications
        self.api = None
        self.running = False
        self._loop = None
        self.firebase_available = False
        self._connection_monitor_task = None
        self._alarm_reminder_task = None
        self._firebase_monitor_task = None
        # Marca por dispositivo de la última acción arm/disarm lanzada por horario.
        # Cuando el ESP32 responde con source="remote", lo reemplazamos por "schedule"
        # {device_id: ("arm"|"disarm", timestamp)}
        self._pending_scheduled: dict = {}

        # Registrar callbacks de MQTT
        self._setup_mqtt_callbacks()

        # Configurar scheduler
        self._setup_scheduler()

        # Conectar bot de Telegram con MQTT
        self.telegram.set_mqtt_handler(self.mqtt)

    def _setup_mqtt_callbacks(self):
        """Configura los callbacks para eventos MQTT"""
        self.mqtt.on_event(self._handle_event)
        self.mqtt.on_telemetry(self._handle_telemetry)
        self.mqtt.on_reconnect(self._handle_device_reconnect)

    def _setup_scheduler(self):
        """Configura el scheduler de horarios automaticos"""
        scheduler.on_arm(self._scheduled_arm)
        scheduler.on_disarm(self._scheduled_disarm)
        scheduler.on_reminder(self._scheduled_reminder)

    def _state_is_fresh(self, device_id: str, max_age: float = 90.0) -> bool:
        """
        ¿El estado armado/desarmado que tenemos de este dispositivo es reciente?
        Solo sirve para omitir comandos redundantes: ante la duda se manda el
        comando, perder un armado por un dato viejo es peor que duplicar un aviso.
        """
        # ponytail: ventana fija de 90s (telemetria llega cada ~20-30s).
        # Si cambia la cadencia de telemetria, derivarla de ahi.
        info = self.device_manager.get_device_info(device_id) if self.device_manager else None
        if not info:
            return False
        return (_time.time() - info.get("last_telemetry_time", 0)) < max_age

    def _horario_sobre_caida(self, device_id: str, cmd: str) -> bool:
        """
        True si la central lleva rato caida: el comando no se manda. Tampoco
        se encola: armar horas despues, al reconectar, sorprenderia al dueño.
        """
        desde = self._caida_desde(device_id)
        if not desde:
            return False
        from datetime import datetime
        logger.warning(
            f"Horario omitido ({cmd}): {device_id} sin conexión desde "
            f"{datetime.fromtimestamp(desde):%d-%m %H:%M}"
        )
        return True

    def _caida_desde(self, device_id: str) -> float:
        """caida_desde, sembrando antes la central si el servidor no la conoce."""
        if not self.device_manager:
            return 0
        if self.device_manager.get_device_info(device_id) is None:
            try:
                self._sembrar_centrales_caidas([device_id])
            except Exception as e:
                logger.error(f"No se pudo sembrar {device_id}: {e}")
        return self.device_manager.caida_desde(device_id)

    def _sembrar_centrales_caidas(self, ids=None):
        """
        Las centrales con horario que ya estaban calladas al arrancar quedan
        como caidas (ver DeviceManager.sembrar_caida). Solo las de horario: un
        ID viejo y truncado de otra central taparia por prefijo a la real.
        Tambien se llama en el momento del horario: el de una central puede
        llegar de Firebase despues del arranque (23-oct, 6C_C8_40_4F_C7).
        """
        todos = firebase_manager._get_all_devices() or {}
        limite = _time.time() - 90
        for device_id in ids or list(scheduler.configs):
            t = (todos.get(device_id) or {}).get("Telemetry")
            if not isinstance(t, dict):
                continue
            try:
                ts = float(t.get("timestamp") or 0)
            except (TypeError, ValueError):
                continue
            ts = ts / 1000 if ts > 1e11 else ts
            if 0 < ts < limite:
                self.device_manager.sembrar_caida(device_id, ts, t.get("armed", False))
                logger.info(f"{device_id} ya estaba sin conexión (última telemetría {_time.strftime('%d-%m %H:%M', _time.localtime(ts))})")

    async def _scheduled_arm(self, device_id: str):
        """Callback para activacion automatica programada"""
        # El ESP32 tiene su propio horario en NVS y puede haberse armado solo en
        # este mismo minuto: repetir el comando duplicaria el evento y el aviso.
        if self._state_is_fresh(device_id) and self.device_manager.is_armed(device_id):
            logger.info(f"Activacion automatica omitida: {device_id} ya está armado")
            return

        if self._horario_sobre_caida(device_id, "arm"):
            return

        logger.info(f"Activacion automatica programada para {device_id}")

        # Marcar que esta acción es por horario para que el event handler
        # use source="schedule" en vez de "remote" y no duplique push.
        # El ESP32 responderá con SYSTEM_ARMED (source="remote").
        self._pending_scheduled[device_id] = ("arm", _time.time())
        self.mqtt.send_arm(device_id)

    async def _scheduled_disarm(self, device_id: str):
        """Callback para desactivacion automatica programada"""
        if self._state_is_fresh(device_id) and not self.device_manager.is_armed(device_id):
            logger.info(f"Desactivacion automatica omitida: {device_id} ya está desarmado")
            return

        if self._horario_sobre_caida(device_id, "disarm"):
            return

        logger.info(f"Desactivacion automatica programada para {device_id}")

        self._pending_scheduled[device_id] = ("disarm", _time.time())
        self.mqtt.send_disarm(device_id, source="schedule")

    async def _scheduled_reminder(self, device_id: str, action: str, minutes: int):
        """
        Callback para recordatorio de accion programada.
        Solo notifica a los chats privados del dispositivo dueño del horario.
        """
        cfg = scheduler.cfg(device_id)
        # Con el equipo en el texto el usuario sabe de cual es, y dos
        # recordatorios a la misma hora dejan de ser texto identico (el
        # anti-spam de 15 s de Telegram se comia el segundo).
        lugar = escape_md(firebase_manager.get_device_location(device_id) or device_id)
        caida = self._caida_desde(device_id)
        if caida:
            # "Se activara en 5 min" seria mentira. Uno al dia: con dos
            # horarios serian cuatro avisos iguales.
            from datetime import datetime
            hoy = datetime.now().strftime("%Y-%m-%d")
            estado = self.device_manager.get_device_info(device_id) or {}
            if estado.get("aviso_horario_caida") == hoy:
                return
            estado["aviso_horario_caida"] = hoy
            hora = cfg.format_on_time() if action == "on" else cfg.format_off_time()
            msg = (
                f"⚠️ *CENTRAL SIN CONEXIÓN*\n📍 {lugar}\n\n"
                f"No se sabe de ella desde el {datetime.fromtimestamp(caida):%d/%m %H:%M}.\n"
                f"El servidor no puede {'activarla' if action == 'on' else 'desactivarla'} a las {hora}.\n"
                "Revisa que esté encendida y con internet."
            )
        elif action == "on":
            msg = (
                f"⏰ *RECORDATORIO*\n📍 {lugar}\n\n"
                f"🔒 Se *activará* en {minutes} minutos\n"
                f"Hora: {cfg.format_on_time()}"
            )
        else:
            msg = (
                f"⏰ *RECORDATORIO*\n📍 {lugar}\n\n"
                f"🔓 Se *desactivará* en {minutes} minutos\n"
                f"Hora: {cfg.format_off_time()}"
            )

        enviados = 0
        for chat_id in self._get_authorized_chats(device_id):
            # Solo chats privados (ID positivo); los grupos no reciben recordatorio
            if int(chat_id) < 0:
                continue
            # Quien apago los avisos de armado tampoco quiere su recordatorio.
            if not firebase_manager.quiere_aviso_telegram(chat_id, "conexion" if caida else "armado"):
                continue
            if self._loop and self.telegram.is_running():
                asyncio.run_coroutine_threadsafe(
                    self.telegram.send_message(chat_id, msg, "Markdown", has_keyboard=True),
                    self._loop
                )
                enviados += 1

        logger.info(f"⏰ [{device_id}] recordatorio enviado a {enviados} chat(s) privado(s)")

    def _handle_event(self, event: MqttEvent):
        """
        Maneja eventos recibidos del ESP32.
        Delega al TelegramBot para manejar lógica de bengala y notificaciones.
        También envía push notifications a la App.
        """
        logger.info(f"[{event.device_id}] Evento recibido: {event.event_type}")

        if event.event_type == EventType.PENDING_AUTHORIZATION:
            self._sensor_pendiente(event)
            return

        # Log adicional para eventos de alarma
        if event.event_type == EventType.ALARM_TRIGGERED:
            logger.info(f"🚨 [MAIN] ALARM_TRIGGERED de {event.device_id}")
            logger.info(f"🚨 [MAIN] loop={self._loop}, telegram_running={self.telegram.is_running() if self.telegram else False}")

        # Detectar si este evento arm/disarm fue originado por el scheduler
        # El ESP32 reporta source="remote" pero nosotros sabemos que fue por horario
        pending = self._pending_scheduled.get(event.device_id)
        if pending and (_time.time() - pending[1]) < 30:
            if (event.event_type == EventType.SYSTEM_ARMED and pending[0] == "arm") or \
               (event.event_type == EventType.SYSTEM_DISARMED and pending[0] == "disarm"):
                logger.info(f"⏰ Evento {event.event_type} detectado como acción de HORARIO (reemplazando source)")
                event.data["source"] = "schedule"
                del self._pending_scheduled[event.device_id]

        # Panel del equipo (/panel): quien usa la alarma. Un fallo aqui no
        # puede tapar el aviso.
        try:
            uso.registrar_evento(event.device_id, event.event_type, event.data,
                                 event.timestamp or None, event.event_id)
        except Exception as e:
            logger.error(f"[{event.device_id}] No se pudo registrar el uso: {e}")

        # Delegar al TelegramBot que tiene la lógica de confirmación de bengala
        if self._loop and self.telegram.is_running():
            asyncio.run_coroutine_threadsafe(
                self.telegram.handle_mqtt_event(event),
                self._loop
            )

        # Enviar push notification a la App
        self._send_push_for_event(event)

    def _handle_telemetry(self, telemetry: MqttTelemetry):
        """Maneja telemetria recibida del ESP32"""
        logger.debug(
            f"[{telemetry.device_id}] Telemetria: armed={telemetry.armed}, "
            f"rssi={telemetry.wifi_rssi}dBm, heap={telemetry.heap_free}"
        )

    def _tiempo_fuera(self, device_id: str) -> str:
        """'Estuvo sin conexión 18 min (04:42 – 05:00)…' o '' si no se sabe."""
        desde = self.device_manager.devices_state.get(device_id, {}).get("offline_desde", 0)
        if not desde:
            return ""
        from datetime import datetime
        ahora = _time.time()
        minutos = max(1, round((ahora - desde) / 60))
        if minutos < 60:
            dur, fmt = f"{minutos} min", "%H:%M"
        elif minutos < 1440:
            dur, fmt = f"{round(minutos / 60)} h", "%H:%M"
        else:
            # Desde que se siembran las caidas al arrancar hay vueltas de dias.
            dias = round(minutos / 1440)
            dur, fmt = f"{dias} día{'s' if dias > 1 else ''}", "%d/%m %H:%M"
        de, a = (datetime.fromtimestamp(t).strftime(fmt) for t in (desde, ahora))
        return f"\nEstuvo sin conexión {dur} ({de} – {a}). En ese rato no llegaban sus avisos."

    def _handle_device_reconnect(self, device_id: str):
        """Maneja reconexión de un dispositivo"""
        try:
            desde = self.device_manager.devices_state.get(device_id, {}).get("offline_desde", 0)
            uso.registrar_reconexion(device_id, _time.time() - desde if desde else 0)
        except Exception as e:
            logger.error(f"[{device_id}] No se pudo registrar la reconexión: {e}")
        # Obtener ubicación desde Firebase (más confiable)
        location = firebase_manager.get_device_location(device_id) or "Desconocida"

        # Si no se le dijo "sin conexion" (caida masiva), tampoco "reconectado".
        # El cambio de estado mientras estuvo fuera si se avisa: eso es de su casa.
        if self.device_manager.devices_state.get(device_id, {}).pop("aviso_retenido", False):
            logger.info(f"Dispositivo {device_id} reconectado tras caida masiva - sin aviso al usuario")
            try:
                self._avisar_cambio_sin_conexion(device_id, location)
            except Exception as e:
                logger.error(f"[{device_id}] No se pudo avisar del cambio sin conexion: {e}")
            return

        logger.info(f"Dispositivo {device_id} reconectado - notificando usuarios")

        message = (
            "🟢 *DISPOSITIVO RECONECTADO*\n\n"
            f"📍 Ubicación: {location}\n"
            f"📱 ID: `{device_id}`\n\n"
            "El dispositivo ha restablecido la conexión."
            f"{self._tiempo_fuera(device_id)}"
        )
        self._schedule_telegram_broadcast_for_device(
            device_id, message, familia="conexion"
        )
        # Va antes de set_armed_state en el mismo hilo: un fallo aqui no puede
        # dejar sin sincronizar el estado de esta telemetria.
        try:
            self._avisar_cambio_sin_conexion(device_id, location)
        except Exception as e:
            logger.error(f"[{device_id}] No se pudo avisar del cambio sin conexion: {e}")

    def _avisar_cambio_sin_conexion(self, device_id: str, location: str):
        """
        Si la central vuelve con otro estado del que tenia al irse, avisa.

        Se llama antes de que la telemetria de reconexion actualice el estado,
        asi que `devices_state` aun guarda el de antes de perder la red.
        """
        antes = self.device_manager.devices_state.get(device_id, {}).get("is_armed")
        telemetria = self.mqtt.last_telemetry.get(device_id)
        if antes is None or telemetria is None or telemetria.armed == antes:
            return
        armado = telemetria.armed
        cfg = scheduler.configs.get(device_id)
        hora = cfg.format_on_time() if armado and cfg and cfg.enabled else None
        logger.warning(f"[{device_id}] Cambio de estado sin conexion: armado={armado} (horario={hora})")

        aviso = self.fcm.create_cambio_sin_conexion_notification(location, armado, device_id, hora)
        self._schedule_telegram_broadcast_for_device(
            device_id, f"*{aviso.title}*\n\n{aviso.body}", familia="armado"
        )
        if self.fcm.is_available():
            self.fcm.send_to_device_users(device_id, aviso)

    async def _monitor_device_connections(self):
        """Tarea que monitorea la conexión de dispositivos periódicamente"""
        # Esperar 60 segundos antes de empezar a monitorear
        # para dar tiempo a que los dispositivos envíen telemetría inicial
        await asyncio.sleep(60)
        en_caida_masiva = False
        # El testamento llega en el hilo de paho: despierta esta vuelta ya.
        despertar = asyncio.Event()
        loop = asyncio.get_running_loop()
        self.mqtt.on_desconexion = lambda: loop.call_soon_threadsafe(despertar.set)

        while self.running:
            try:
                # Verificar dispositivos offline (90 segundos sin telemetría).
                # Sin broker el VPS no oye a nadie: la culpa es nuestra, no del
                # internet de cada casa. Al volver, mqtt_handler da la gracia.
                if not self.mqtt.connected:
                    await asyncio.sleep(30)
                    continue
                offline_devices = self.device_manager.check_offline_devices(timeout_seconds=90)
                self._refrescar_en_linea()

                # Varias centrales calladas a la vez = el broker va mal aunque el
                # VPS siga conectado (14-oct 04:42: ~11 avisos falsos a 3 casas).
                # A los usuarios no se les avisa; el vigia lee estas dos lineas
                # del log y avisa al admin por el bot VISOR.
                # ponytail: la primera central que se calla si avisa a su
                # usuario (aun no hay otra con quien compararla).
                calladas = self.device_manager.calladas_a_la_vez(timeout_seconds=90)
                masiva = len(calladas) >= 2
                if masiva and not en_caida_masiva:
                    logger.warning(
                        f"Caida masiva: {len(calladas)} centrales sin conexion a la vez "
                        f"({', '.join(calladas)}); probable fallo del broker, no se avisa a los usuarios"
                    )
                elif not masiva and en_caida_masiva:
                    logger.info("Caida masiva terminada")
                en_caida_masiva = masiva
                if not masiva:
                    offline_devices += self.device_manager.soltar_retenidos()

                for device_data in offline_devices:
                    device_id = device_data.get("id", "desconocido")
                    if masiva:
                        device_data["aviso_retenido"] = True
                        logger.warning(f"Dispositivo {device_id} sin conexion (caida masiva, aviso retenido)")
                        continue
                    # Obtener ubicación desde Firebase (más confiable)
                    location = firebase_manager.get_device_location(device_id) or "Desconocida"

                    logger.warning(f"Dispositivo {device_id} sin conexión - notificando usuarios")

                    message = (
                        "🔴 *DISPOSITIVO SIN CONEXIÓN*\n\n"
                        f"📍 Ubicación: {location}\n"
                        f"📱 ID: `{device_id}`\n\n"
                        "⚠️ El dispositivo ha dejado de responder.\n"
                        "Verifique la conexión a internet o alimentación."
                    )
                    self._schedule_telegram_broadcast_for_device(
                        device_id, message, familia="conexion"
                    )

                    # También enviar push notification
                    self._send_push_device_offline(device_id, location)

            except Exception as e:
                logger.error(f"Error monitoreando conexiones: {e}")

            # Verificar cada 30 segundos, o al momento si llega un testamento
            try:
                await asyncio.wait_for(despertar.wait(), timeout=30)
                await asyncio.sleep(self.device_manager.GRACIA_TESTAMENTO_S)
            except asyncio.TimeoutError:
                pass
            despertar.clear()

    def _refrescar_en_linea(self):
        """
        La app da una central por caida a los 90 s del ultimo
        `ESP32/{id}/Telemetry/timestamp`. Con telemetria cada 2 min eso la haria
        parpadear, y hay apps instaladas que no se pueden cambiar: el VPS, que
        sabe por el testamento que sigue conectada, refresca la hora cada 30 s.
        """
        existentes = firebase_manager._get_all_devices() or {}
        ahora = int(_time.time())
        for device_id in self.device_manager.vivas_con_testamento():
            if device_id in existentes:  # no recrear el nodo de un equipo borrado
                firebase_manager.update_data(f"ESP32/{device_id}/Telemetry", {"timestamp": ahora})

    async def _send_alarm_reminders(self):
        """
        Tarea que envía recordatorios periódicos cuando hay alarmas activas.
        Solo aplica cuando is_alarming=True (alarma sonando), NO cuando se pierde conexión.
        Los recordatorios solo se envían a chats privados, NO a grupos.
        """
        # Esperar 30 segundos antes de empezar
        await asyncio.sleep(30)

        while self.running:
            try:
                # Obtener dispositivos que están en alarma y necesitan recordatorio (cada 60s)
                alarming_devices = self.device_manager.get_alarming_devices(reminder_interval_seconds=60)

                for device_data in alarming_devices:
                    device_id = device_data.get("id", "desconocido")

                    # Obtener ubicación desde Firebase (más confiable)
                    display_name = firebase_manager.get_device_location(device_id) or device_id

                    # Verificar el modo de bengala del dispositivo
                    bengala_mode = self.device_manager.get_bengala_mode(device_id)

                    logger.info(f"Enviando recordatorio de alarma activa para {device_id} (bengala_mode={bengala_mode})")

                    # Solo preguntar por bengala si está en modo pregunta (bengala_mode=1)
                    if bengala_mode == 1:
                        # Modo pregunta: incluir botones de bengala
                        message = (
                            "🚨 *ALARMA SIGUE ACTIVA*\n\n"
                            f"📍 *{display_name}*"
                        )
                        keyboard = teclado_alarma(device_id, con_bengala=True)
                    else:
                        # Modo automático (bengala_mode=0): solo botones de dejar armado y desactivar
                        message = (
                            "🚨 *ALARMA SIGUE ACTIVA*\n\n"
                            f"📍 *{display_name}*"
                        )
                        keyboard = teclado_alarma(device_id, con_bengala=False)

                    # Enviar solo a chats privados (no a grupos)
                    self._schedule_telegram_reminder_private_only(device_id, message, keyboard)

            except Exception as e:
                logger.error(f"Error enviando recordatorios de alarma: {e}")

            # Verificar cada 15 segundos (el interval real de 60s lo controla get_alarming_devices)
            await asyncio.sleep(15)

    async def _monitor_firebase_listener(self):
        """Tarea que monitorea la salud del listener de Firebase y reconecta si es necesario"""
        # Esperar 2 minutos antes de empezar a monitorear
        await asyncio.sleep(120)

        while self.running:
            try:
                if self.firebase_available:
                    # Verificar si el listener está saludable
                    if not firebase_manager.check_listener_health():
                        logger.warning("Listener de Firebase desconectado - reconectando...")
                        if firebase_manager.reconnect_listeners():
                            logger.info("Listener de Firebase reconectado exitosamente")
                        else:
                            logger.error("Fallo la reconexión del listener de Firebase")

            except Exception as e:
                logger.error(f"Error monitoreando listener de Firebase: {e}")

            # Verificar cada 60 segundos
            await asyncio.sleep(60)

    def _duenos(self, device_id: str) -> list:
        """Chats privados del dueño: autorizar un sensor es dejarle disparar la alarma, no va al grupo."""
        return [c for c in firebase_manager.get_authorized_chats(device_id) if firebase_manager.es_dueno(device_id, c)]

    def _a_los_duenos(self, device_id: str, texto: str, teclado=None):
        if not (self._loop and self.telegram.is_running()):
            return
        for chat in self._duenos(device_id):
            asyncio.run_coroutine_threadsafe(
                self.telegram.send_message(chat, texto, "Markdown", reply_markup=teclado, skip_anti_spam=True),
                self._loop,
            )

    def _sensor_pendiente(self, event: MqttEvent):
        """
        Sensor LoRa nuevo en cuarentena (firmware de Pedro): se apunta en
        `Pendientes` para la app y se avisa al dueño UNA vez, con push y con
        botones en Telegram. La central lo repite en cada `ON`; el resto, al log.
        """
        device_id = event.device_id
        sensor = str((event.data or {}).get("sensorId") or "")
        tipo = str((event.data or {}).get("sensorType") or "")
        if not firebase_manager.anotar_pendiente(device_id, sensor, tipo):
            logger.info(f"[{device_id}] {sensor} sigue en cuarentena (ya avisado)")
            return
        location = firebase_manager.get_device_location(device_id) or device_id
        logger.info(f"[{device_id}] Sensor nuevo en cuarentena: {sensor} ({tipo}); se avisa al dueño")
        if self.fcm.is_available():
            # Solo al dueño: un miembro de familia no puede autorizar sensores.
            self.fcm.send_to_device_users(
                device_id, self.fcm.create_sensor_pending_notification(sensor, location, device_id),
                solo_dueno=True)
        self._a_los_duenos(
            device_id,
            f"🆕 *Sensor nuevo en {escape_md(location)}*\n\n"
            f"`{sensor}` pide permiso para disparar la alarma. "
            "Mientras no lo autorices, la central lo ignora.\n\n"
            "Autorízalo solo si lo acabas de instalar tú.",
            teclado_autorizar(device_id, sensor),
        )

    def _pedir_autorizacion(self, device_id: str, sensor: str):
        """Desde la app (Pendientes/{id}/autorizar) o el botón de Telegram."""
        self.mqtt.send_command(Command.AUTHORIZE_DEVICE.value, {"sensorId": sensor},
                               device_id=device_id, queue_if_offline=True)

    def _orden_de_sensor(self, device_id: str, sensor: str, orden: str, nombre: Optional[str] = None):
        """Desde la app (Sensors/{id}/borrar|renombrar) o el botón de Telegram."""
        if orden == "borrar":
            self.mqtt.send_command(Command.REMOVE_DEVICE.value, {"sensorId": sensor},
                                   device_id=device_id, queue_if_offline=True)
        elif orden == "renombrar" and nombre:
            self.mqtt.send_command(Command.RENAME_DEVICE.value, {"sensorId": sensor, "name": nombre},
                                   device_id=device_id, queue_if_offline=True)

    def _sensor_ack(self, orden: str, device_id: str, sensor: str, ok: bool, motivo: str = ""):
        """
        cmd_ack de authorize/remove/rename. Se avisa SIEMPRE al dueño en privado
        (nunca al grupo): si alguien con su teléfono borra un sensor, se entera.
        """
        location = escape_md(firebase_manager.get_device_location(device_id) or device_id)
        if orden == Command.AUTHORIZE_DEVICE.value:
            firebase_manager.quitar_pendiente(device_id, sensor)
            texto = (f"✅ Sensor `{sensor}` autorizado en *{location}*. Ya puede disparar la alarma." if ok else
                     # Manual 3.0: maximo 5 modulos vinculados en total.
                     f"⚠️ *{location}* ya tiene el máximo de 5 módulos vinculados. "
                     f"Elimina uno con /sensores para poder agregar `{sensor}`." if motivo == "tope" else
                     # Se reinició o llegó al tope de 5 pendientes: lo olvidó.
                     f"⚠️ *{location}* ya no tiene a `{sensor}` en espera. "
                     "Apaga y enciende el sensor para que vuelva a pedir permiso.")
        elif orden == Command.REMOVE_DEVICE.value:
            firebase_manager.quitar_pendiente(device_id, sensor)
            texto = (f"🗑 Sensor `{sensor}` eliminado de *{location}*. Ya no vigila esa zona." if ok else
                     f"⚠️ *{location}* no tiene el sensor `{sensor}`: no había nada que eliminar.")
        else:
            texto = (f"✏️ Sensor `{sensor}` renombrado en *{location}*." if ok else
                     f"⚠️ *{location}* no tiene el sensor `{sensor}`: no se pudo renombrar.")
        logger.info(f"[{device_id}] {orden} de {sensor}: {'ok' if ok else 'rechazada'}")
        self._a_los_duenos(device_id, texto)

    _VERBO_ORDEN = {"arm": "armó", "disarm": "desarmó", "panic": "pidió pánico en"}

    def _avisar_orden_miembro(self, mac: str, dueno: str, nombre: str, accion: str, ts: int, local: bool):
        """
        Aviso obligatorio al dueño: un miembro de familia armó, desarmó o pidió
        pánico (#124 C2). Sin preferencias ni rate limit; la hora es la de la
        orden (`ts`), que puede llegar tarde si el teléfono estaba sin red.
        """
        if not self.fcm.is_available():
            return
        from datetime import datetime
        from fcm_handler import NotificationType, PushNotification
        central = (firebase_manager._nodo(mac) or {}).get("Nombre") or mac
        try:
            hora = datetime.fromtimestamp(ts / 1000).strftime("%H:%M")
        except (TypeError, ValueError, OverflowError, OSError):
            # ts fuera de rango: el aviso al dueño sale igual, con la hora de llegada
            hora = datetime.now().strftime("%H:%M")
        texto = f"{nombre} {self._VERBO_ORDEN.get(accion, accion)} {central} a las {hora}"
        if local:
            texto += " (desde la red de la casa)"
        self.fcm.send_to_user(dueno, PushNotification(
            title=central, body=texto,
            data={"device_id": mac, "action": "view_status", "accion": accion},
            notification_type=NotificationType.MIEMBRO_ACCION,
        ))

    def _avisar_sos(self, device_id: str):
        """
        SOS pedido desde la app: aviso al grupo de Telegram de la central.

        Decision del 15-oct: solo al grupo (`Group_ID`); sin grupo no se avisa a
        nadie. Sale del VPS, asi que llega aunque la central no tenga internet
        (por ejemplo, desde el telefono con datos moviles). Corre en el hilo del
        listener de Firebase: el envio va al loop del bot.
        """
        datos = (firebase_manager._get_all_devices() or {}).get(device_id) or {}
        grupo = str(datos.get("Group_ID") or "").strip()
        if not grupo:
            logger.info(f"🆘 [{device_id}] SOS de la app sin grupo de Telegram: no se avisa a nadie")
            return
        from datetime import datetime
        nombre = datos.get("Nombre") or device_id
        hora = datetime.now().strftime("%H:%M")
        msg = f"🆘 SOS pedido desde la app en {nombre} a las {hora}."
        if not self.mqtt.is_device_online(device_id):
            msg += "\n⚠️ La central está sin conexión: la sirena NO va a sonar."
        msg += "\nSi es una emergencia, llamen al 911."
        if self._loop and self.telegram.is_running():
            asyncio.run_coroutine_threadsafe(
                self.telegram.send_message(grupo, msg, skip_anti_spam=True), self._loop
            )
            logger.info(f"🆘 [{device_id}] SOS de la app avisado al grupo")
        else:
            logger.error(f"🆘 [{device_id}] SOS de la app: el bot no esta listo, el grupo NO fue avisado")

    def _get_authorized_chats(self, device_id: str):
        """
        Los chats a los que hay que NOTIFICAR algo de este dispositivo.

        Todos los que llaman a esto estan mandando avisos -recordatorios,
        reconexiones, alarmas-, asi que aqui se aplica el interruptor de canal
        `alertas/telegram`: quien lo apago esta diciendo "por Telegram no", y
        eso vale tambien para las alarmas. Filtrarlo en cada llamante era
        garantizar que alguno se quedaria sin filtrar, y de hecho los
        recordatorios de alarma lo estaban.

        Lo que NO se decide aqui es la familia (armado / conexion): eso lo sabe
        cada llamante y lo pasa aparte.
        """
        if not self.firebase_available:
            logger.warning("Firebase no está disponible, no se pueden obtener los chats autorizados.")
            return []

        chats = firebase_manager.get_authorized_chats(device_id)
        return [
            c for c in chats
            if firebase_manager.quiere_aviso_telegram(c, None, device_id)
        ]

    def _schedule_telegram_broadcast_for_device(
        self, device_id: str, message: str, familia: str = None
    ):
        """
        Envia un mensaje a todos los chats autorizados para un dispositivo.

        `familia` marca los avisos que el usuario puede apagar desde la app
        ("conexion", "armado"). Sin `familia`, el mensaje sale siempre: es lo
        que hace falta para las alarmas, que no se apagan.
        """
        if not self._loop or not self.telegram.is_running():
            return

        chat_ids = self._get_authorized_chats(device_id)

        for chat_id in chat_ids:
            # El interruptor de canal ya lo aplico _get_authorized_chats; aqui
            # solo queda la familia.
            if familia and not firebase_manager.quiere_aviso_telegram(chat_id, familia, device_id):
                continue
            asyncio.run_coroutine_threadsafe(
                self.telegram.send_message(
                    chat_id,
                    message,
                    "Markdown",
                    has_keyboard=True
                ),
                self._loop
            )

    def _schedule_telegram_broadcast_with_buttons(self, device_id: str, message: str, reply_markup, notification_message: str = None):
        """Envia un mensaje con botones inline a chats privados y solo notificación a grupos"""
        if not self._loop or not self.telegram.is_running():
            return

        chat_ids = self._get_authorized_chats(device_id)

        for chat_id in chat_ids:
            # Los grupos tienen chat_id negativo - solo enviar notificación sin botones
            is_group = int(chat_id) < 0

            if is_group:
                # A grupos: solo notificación sin botones de acción
                msg = notification_message if notification_message else message.replace("🔥 ¿Disparar bengala?", "")
                asyncio.run_coroutine_threadsafe(
                    self.telegram.send_message(chat_id, msg, "Markdown", has_keyboard=True),
                    self._loop
                )
            else:
                # A chats privados: mensaje completo con botones
                asyncio.run_coroutine_threadsafe(
                    self.telegram.send_message(chat_id, message, "Markdown", reply_markup=reply_markup),
                    self._loop
                )

    def _schedule_telegram_reminder_private_only(self, device_id: str, message: str, reply_markup):
        """Envia recordatorio solo a chats privados (no a grupos)"""
        if not self._loop or not self.telegram.is_running():
            return

        chat_ids = self._get_authorized_chats(device_id)

        for chat_id in chat_ids:
            # Solo enviar a chats privados (ID positivo)
            is_group = int(chat_id) < 0
            if not is_group:
                asyncio.run_coroutine_threadsafe(
                    # skip_anti_spam=True porque recordatorios de alarma son críticos
                    self.telegram.send_message(chat_id, message, "Markdown", reply_markup=reply_markup, skip_anti_spam=True),
                    self._loop
                )
                logger.debug(f"⚠️ Recordatorio de alarma enviado a {chat_id}")

    def _schedule_telegram_broadcast_private_only(self, device_id: str, message: str):
        """Envia un mensaje de texto solo a chats privados (no a grupos)"""
        if not self._loop or not self.telegram.is_running():
            logger.warning("⏰ No se puede enviar recordatorio: loop o telegram no disponible")
            return

        if not device_id:
            logger.warning("⏰ No se puede enviar recordatorio: device_id es None")
            return

        chat_ids = self._get_authorized_chats(device_id)
        logger.debug(f"⏰ Chats autorizados para {device_id}: {chat_ids}")

        if not chat_ids:
            logger.warning(f"⏰ No hay chats autorizados para dispositivo {device_id}")
            return

        private_count = 0
        for chat_id in chat_ids:
            # Solo enviar a chats privados (ID positivo)
            is_group = int(chat_id) < 0
            if not is_group:
                private_count += 1
                asyncio.run_coroutine_threadsafe(
                    self.telegram.send_message(
                        chat_id,
                        message,
                        "Markdown",
                        has_keyboard=True
                    ),
                    self._loop
                )

        logger.info(f"⏰ Recordatorio enviado a {private_count} chat(s) privado(s)")

    def _schedule_telegram_message(
        self,
        chat_id: str,
        message: str,
        parse_mode: str = "",
        has_keyboard: bool = False
    ):
        """Programa el envio de un mensaje de Telegram a un chat especifico"""
        if self._loop and self.telegram.is_running():
            asyncio.run_coroutine_threadsafe(
                self.telegram.send_message(
                    chat_id,
                    message,
                    parse_mode,
                    has_keyboard=has_keyboard
                ),
                self._loop
            )

    # ========================================
    # Push Notifications (FCM)
    # ========================================

    def _segundos_de_salida(self, device_id: str) -> Optional[int]:
        """
        El tiempo de salida de esa central, o None si todavia no se sabe.

        No se clava a 60: es configurable por equipo y el aviso tiene que decir
        el numero de verdad. `device_exit_time` lo mantiene `mqtt_handler` con
        cada telemetria, asi que aqui no hay consulta ninguna.

        None es un caso real -telemetria aun no recibida tras arrancar-, y el
        texto lo resuelve sin inventarse un numero.
        """
        origen = getattr(self.mqtt, "device_exit_time", None) or {}
        for guardado, segundos in origen.items():
            if guardado.startswith(device_id) or device_id.startswith(guardado):
                return int(segundos) if segundos else None
        return None

    def _send_push_for_event(self, event: MqttEvent):
        """
        Envía push notification a la App basado en el tipo de evento.
        Se ejecuta en paralelo con las notificaciones de Telegram.
        """
        if not self.fcm.is_available():
            return

        try:
            device_id = event.device_id
            location = firebase_manager.get_device_location(device_id) or "Dispositivo"

            notification = None

            # Crear notificación según tipo de evento
            if event.event_type == EventType.ALARM_TRIGGERED:
                sensor_name = event.data.get("sensorName", "Sensor")
                notification = self.fcm.create_alarm_notification(
                    device_location=location,
                    sensor_name=sensor_name,
                    device_id=device_id
                )

            elif event.event_type == EventType.SYSTEM_ARMED:
                source = event.data.get("source", "Sistema")

                # OJO con "local": NO significa "lo armo alguien desde la casa".
                # Sale de `handleLocalArming` en el firmware, que es la funcion
                # del tiempo de salida, asi que aqui quiere decir "vencio la
                # cuenta atras y ya esta protegida". El nombre viene de que esa
                # misma funcion sirve al armado por boton fisico. Es un mal
                # nombre y es estable: se traduce aqui y no se reflashea por el.
                #
                # Una orden remota publica los DOS: "remote" al recibirla y
                # "local" ~tiempo_bomba segundos despues.
                if source == "boot":
                    notification = self.fcm.create_reinicio_notification(
                        device_location=location, armado=True, device_id=device_id
                    )
                elif source in ("remote", "schedule"):
                    # El horario tambien empieza con cuenta atras (el firmware
                    # publica "schedule" y luego "local"), y `_pending_scheduled`
                    # reetiqueta como "schedule" la orden remota del horario.
                    notification = self.fcm.create_arming_notification(
                        device_location=location,
                        segundos=self._segundos_de_salida(device_id),
                        device_id=device_id
                    )
                elif source == "local":
                    notification = self.fcm.create_protected_notification(
                        device_location=location,
                        device_id=device_id
                    )
                else:
                    # keypad, alexa: arman al momento, sin cuenta atras, y su
                    # texto de siempre ya es cierto.
                    source_traducido = {
                        "keypad": "Teclado",
                        "alexa": "Alexa"
                    }.get(source, source)
                    notification = self.fcm.create_armed_notification(
                        device_location=location,
                        source=source_traducido,
                        device_id=device_id
                    )

            elif event.event_type == EventType.SYSTEM_DISARMED:
                source = event.data.get("source", "Sistema")
                if source == "boot":
                    # La central arranco desarmada y lo anuncia. Esta es la
                    # mitad peligrosa del fallo: si la base decia "armado", el
                    # cliente veia protegida una casa que no lo estaba.
                    notification = self.fcm.create_reinicio_notification(
                        device_location=location, armado=False, device_id=device_id
                    )
                else:
                    # Traducir sources del ESP32 a español
                    source_traducido = {
                        "schedule": "Horario",
                        "remote": "Remoto",
                        "local": "Local",
                        "keypad": "Teclado",
                        "alexa": "Alexa"
                    }.get(source, source)
                    notification = self.fcm.create_disarmed_notification(
                        device_location=location,
                        source=source_traducido,
                        device_id=device_id
                    )

            elif event.event_type == EventType.BENGALA_ACTIVATED:
                notification = self.fcm.create_bengala_notification(
                    device_location=location,
                    device_id=device_id
                )

            elif event.event_type == EventType.SENSOR_OFFLINE:
                sensor_name = event.data.get("sensorName", "Sensor")
                notification = self.fcm.create_sensor_offline_notification(
                    sensor_name=sensor_name,
                    device_location=location,
                    device_id=device_id
                )

            elif event.event_type == EventType.MOVEMENT_DETECTED:
                sensor_name = event.data.get("sensorName", "Sensor")
                sensor_location = event.data.get("location", "")
                notification = self.fcm.create_movement_notification(
                    sensor_name=sensor_name,
                    sensor_location=sensor_location,
                    device_location=location,
                    device_id=device_id
                )

            elif event.event_type == EventType.DOOR_OPEN:
                sensor_name = event.data.get("sensorName", "Sensor")
                sensor_location = event.data.get("location", "")
                notification = self.fcm.create_door_notification(
                    sensor_name=sensor_name,
                    sensor_location=sensor_location,
                    device_location=location,
                    device_id=device_id
                )

            # Enviar notificación si se creó una
            if notification:
                nota = event.nota_atrasado()
                if nota:
                    notification.body = f"{notification.body}. {nota}"
                    # La app lo lee de aquí; el texto queda de respaldo.
                    notification.data["atrasado"] = "1"
                sent = self.fcm.send_to_device_users(device_id, notification)
                if sent > 0:
                    logger.info(f"Push enviado a {sent} usuarios para evento {event.event_type}")

        except Exception as e:
            logger.error(f"Error enviando push notification: {e}")

    def _send_push_device_offline(self, device_id: str, location: str):
        """Envía push notification cuando un dispositivo se desconecta"""
        if not self.fcm.is_available():
            return

        try:
            notification = self.fcm.create_device_offline_notification(
                device_location=location,
                device_id=device_id
            )
            self.fcm.send_to_device_users(device_id, notification)
        except Exception as e:
            logger.error(f"Error enviando push de dispositivo offline: {e}")

    def _send_push_scheduled_arm(self):
        """Envía push notification cuando el sistema se arma por horario"""
        if not self.fcm.is_available():
            return

        try:
            # Obtener todos los dispositivos conocidos para enviar push
            all_device_ids = self.device_manager.get_all_device_ids() if self.device_manager else []

            if not all_device_ids and self.mqtt:
                all_device_ids = [self.mqtt.device_id] if self.mqtt.device_id else []

            for device_id in all_device_ids:
                location = firebase_manager.get_device_location(device_id) or "Sistema"
                notification = self.fcm.create_armed_notification(
                    device_location=location,
                    source="Horario",  # Traducido
                    device_id=device_id
                )
                sent = self.fcm.send_to_device_users(device_id, notification)
                if sent > 0:
                    logger.info(f"Push de armado por horario enviado a {sent} usuarios ({device_id})")

        except Exception as e:
            logger.error(f"Error enviando push de armado por horario: {e}")

    def _send_push_scheduled_disarm(self):
        """Envía push notification cuando el sistema se desarma por horario"""
        if not self.fcm.is_available():
            return

        try:
            # Obtener todos los dispositivos conocidos para enviar push
            all_device_ids = self.device_manager.get_all_device_ids() if self.device_manager else []

            if not all_device_ids and self.mqtt:
                all_device_ids = [self.mqtt.device_id] if self.mqtt.device_id else []

            for device_id in all_device_ids:
                location = firebase_manager.get_device_location(device_id) or "Sistema"
                notification = self.fcm.create_disarmed_notification(
                    device_location=location,
                    source="Horario",  # Traducido
                    device_id=device_id
                )
                sent = self.fcm.send_to_device_users(device_id, notification)
                if sent > 0:
                    logger.info(f"Push de desarmado por horario enviado a {sent} usuarios ({device_id})")

        except Exception as e:
            logger.error(f"Error enviando push de desarmado por horario: {e}")

    async def start_async(self):
        """Inicia el servicio de forma asincrona"""
        logger.info("=" * 50)
        logger.info("Iniciando Alarm Bridge Service")
        logger.info("=" * 50)

        # Inicializar Firebase
        self.firebase_available = firebase_manager.initialize()
        if self.firebase_available:
            logger.info("Firebase inicializado correctamente")
        else:
            logger.warning("Firebase no disponible, usando almacenamiento local")

        if self.firebase_available:
            try:
                self._sembrar_centrales_caidas()
            except Exception as e:
                logger.error(f"No se pudieron sembrar las centrales caidas: {e}")

        # Conectar a MQTT
        if not self.mqtt.connect():
            logger.error("No se pudo conectar a MQTT")
            return False

        self.mqtt.start()

        # Iniciar bot de Telegram
        await self.telegram.start()

        # Iniciar scheduler
        await scheduler.start()

        # Iniciar listener de comandos de la App en Firebase
        if self.firebase_available: # Only start if Firebase is connected
            firebase_manager.on_sos = self._avisar_sos
            firebase_manager.on_orden_miembro = self._avisar_orden_miembro
            firebase_manager.on_autorizar = self._pedir_autorizacion
            firebase_manager.on_sensor_orden = self._orden_de_sensor
            self.mqtt.on_sensor_ack = self._sensor_ack
            firebase_manager.start_app_command_listener(self.mqtt)

        self.running = True
        self._loop = asyncio.get_event_loop()

        # Iniciar tarea de monitoreo de conexiones
        self._connection_monitor_task = asyncio.create_task(
            self._monitor_device_connections()
        )

        # Iniciar tarea de recordatorios de alarma activa
        self._alarm_reminder_task = asyncio.create_task(
            self._send_alarm_reminders()
        )

        # Iniciar tarea de monitoreo de listener de Firebase
        if self.firebase_available:
            self._firebase_monitor_task = asyncio.create_task(
                self._monitor_firebase_listener()
            )

        # Endpoint HTTP de Senti. En este mismo proceso a proposito: la
        # KnowledgeBase construye sus embeddings al cargar y no tiene sentido
        # pagarlos dos veces ni tener dos copias en memoria.
        if config.api.enabled:
            self.api = ApiSenti(self.telegram, firebase_manager, self.fcm)
            await self.api.start()

        # Escribir PID file para admin_bot
        try:
            with open(PID_FILE, "w") as f:
                f.write(str(os.getpid()))
            logger.info(f"PID {os.getpid()} escrito en {PID_FILE}")
        except Exception as e:
            logger.warning(f"No se pudo escribir PID file: {e}")

        logger.info("Servicio iniciado correctamente")
        logger.info(f"Broker MQTT: {config.mqtt.broker}:{config.mqtt.port}")
        logger.info(f"TLS: {'Habilitado' if config.mqtt.use_tls else 'Deshabilitado'}")
        logger.info(f"Device ID: {config.device_id or 'Auto-detectar'}")
        logger.info(f"Firebase: {'Conectado' if self.firebase_available else 'No disponible'}")
        logger.info(f"Bot Token: {config.telegram.bot_token[:20]}...")
        activos = sum(1 for c in scheduler.configs.values() if c.enabled)
        logger.info(f"Scheduler: {activos} horario(s) activo(s) de {len(scheduler.configs)} dispositivo(s)")

        return True

    async def stop_async(self):
        """Detiene el servicio de forma asincrona"""
        logger.info("Deteniendo servicio...")
        self.running = False

        if getattr(self, "api", None):
            await self.api.stop()

        # Cancelar tarea de monitoreo de conexiones
        if self._connection_monitor_task:
            self._connection_monitor_task.cancel()
            try:
                await self._connection_monitor_task
            except asyncio.CancelledError:
                pass

        # Cancelar tarea de recordatorios de alarma
        if self._alarm_reminder_task:
            self._alarm_reminder_task.cancel()
            try:
                await self._alarm_reminder_task
            except asyncio.CancelledError:
                pass

        # Cancelar tarea de monitoreo de Firebase
        if self._firebase_monitor_task:
            self._firebase_monitor_task.cancel()
            try:
                await self._firebase_monitor_task
            except asyncio.CancelledError:
                pass

        await scheduler.stop()
        await self.telegram.stop()
        self.mqtt.stop()

        # Limpiar PID file
        try:
            if os.path.exists(PID_FILE):
                os.remove(PID_FILE)
        except OSError:
            pass

        logger.info("Servicio detenido")

    async def run_async(self):
        """Ejecuta el servicio principal"""
        if not await self.start_async():
            return

        try:
            # Mantener el servicio corriendo
            _paused = False
            while self.running:
                if os.path.exists(PAUSE_FLAG):
                    if not _paused:
                        logger.warning("Servicio PAUSADO por admin_bot (flag detectado)")
                        self.mqtt.stop()
                        _paused = True
                else:
                    if _paused:
                        logger.info("Servicio REANUDADO por admin_bot (flag eliminado)")
                        self.mqtt.connect()
                        self.mqtt.start()
                        _paused = False
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            logger.info("Servicio cancelado")
        finally:
            # Con tope: un stop que se cuelga (Telegram, scheduler) no puede dejar
            # el proceso vivo y conectado al broker.
            try:
                await asyncio.wait_for(self.stop_async(), timeout=15)
            except asyncio.TimeoutError:
                logger.error("La parada ordenada tardo mas de 15 s; se sale igual")


async def main_async():
    """Punto de entrada asincrono"""
    service = AlarmBridgeService()

    # Manejar senales de shutdown
    loop = asyncio.get_event_loop()

    def signal_handler():
        logger.info("Senal de terminacion recibida")
        service.running = False

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, signal_handler)
        except NotImplementedError:
            # Windows no soporta add_signal_handler
            pass

    await service.run_async()


def main():
    """Punto de entrada principal"""
    codigo = 0
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        logger.info("Interrupcion de teclado")
    except Exception as e:
        logger.error(f"Error fatal: {e}")
        codigo = 1
    # Hilos que no son daemon (MQTT, listener de Firebase) dejaban vivo el
    # proceso tras salir de aqui: con SIGTERM no moria ni en 20 s, y tras un
    # "Error fatal" (puerto 8765 ocupado) seguia conectado al broker con el
    # mismo id que la instancia buena, echandose uno al otro (3-nov).
    logging.shutdown()
    os._exit(codigo)


if __name__ == "__main__":
    main()
