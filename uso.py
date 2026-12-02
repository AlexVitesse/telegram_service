"""
Registro de uso de las centrales para el panel del equipo (/panel).

Antes del 1-dic los armados, desarmados y alarmas solo quedaban en el log
rotativo y se perdian en unos dias: no habia forma de saber quien usa la
alarma. Aqui se guarda una fila por evento en SQLite (un archivo en el VPS).

Lo que ya esta en la RTDB (ultima telemetria, sensores, duenos) NO se copia:
el panel lo lee de alli.
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Dict, Optional

RUTA = os.getenv("USO_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "uso.db"))

#: Alarma que se desarma antes de esto se cuenta como probable falsa alarma.
FALSA_SEG = 120

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS eventos (
    ts       INTEGER NOT NULL,
    mac      TEXT    NOT NULL,
    tipo     TEXT    NOT NULL,   -- armado | desarmado | alarma | alarma_fin | reinicio | reconexion
    fuente   TEXT    NOT NULL DEFAULT '',  -- remote | schedule | keypad | alexa | ...
    dato     INTEGER,            -- reconexion: segundos sin conexion
    event_id TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_eventos_mac_ts ON eventos (mac, ts);
-- QoS 1 entrega "al menos una vez": el mismo event_id puede llegar dos veces.
CREATE UNIQUE INDEX IF NOT EXISTS ux_eventos_id ON eventos (mac, event_id) WHERE event_id != '';
-- Encuesta de satisfaccion de la app (#363): una fila por respuesta.
CREATE TABLE IF NOT EXISTS encuestas (
    ts         INTEGER NOT NULL,
    uid        TEXT    NOT NULL,
    estrellas  INTEGER NOT NULL CHECK (estrellas BETWEEN 1 AND 5),
    comentario TEXT    NOT NULL DEFAULT '',
    version    TEXT    NOT NULL DEFAULT '',
    plataforma TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_encuestas_uid_ts ON encuestas (uid, ts);
"""

#: Una respuesta por cuenta en este plazo: la app pregunta cada 30 dias, y un
#: doble toque o un reintento no debe contar dos veces.
ENCUESTA_MIN_SEG = 20 * 3600

#: eventType del firmware -> tipo del registro. Lo demas no se guarda.
_TIPOS = {
    "system_armed": "armado",
    "system_disarmed": "desarmado",
    "alarm_triggered": "alarma",
    "door_open": "alarma",
    "alarm_stopped": "alarma_fin",
    "system_boot": "reinicio",
}


def _con(ruta: str = None) -> sqlite3.Connection:
    # Una conexion por llamada: se usa desde el hilo de MQTT y desde el de la
    # API, y sqlite3 no deja compartir conexiones entre hilos.
    c = sqlite3.connect(ruta or RUTA, timeout=5)
    c.executescript(_ESQUEMA)
    return c


def registrar_evento(mac: str, event_type: str, data: Optional[dict] = None,
                     ts: Optional[int] = None, event_id: str = "", ruta: str = None) -> bool:
    """Guarda un evento MQTT. Devuelve False si no es de los que interesan."""
    tipo = _TIPOS.get(str(event_type))
    if not tipo or not mac:
        return False
    fuente = str((data or {}).get("source") or "")
    # Cada armado remoto publica dos system_armed (al empezar y al vencer el
    # tiempo de salida, este con "local"); y un reinicio re-anuncia el estado
    # con "boot". Ninguno de los dos es un uso.
    if tipo in ("armado", "desarmado") and fuente in ("local", "boot"):
        return False
    # Central sin hora todavia (sin NTP): manda segundos desde que arranco.
    if not ts or ts < 1_600_000_000:
        ts = time.time()
    with _con(ruta) as c:
        c.execute(
            "INSERT OR IGNORE INTO eventos (ts, mac, tipo, fuente, event_id) VALUES (?,?,?,?,?)",
            (int(ts), mac, tipo, fuente, event_id or ""),
        )
    return True


def registrar_reconexion(mac: str, segundos_fuera: int, ruta: str = None) -> None:
    with _con(ruta) as c:
        c.execute(
            "INSERT INTO eventos (ts, mac, tipo, dato) VALUES (?,?,?,?)",
            (int(time.time()), mac, "reconexion", int(segundos_fuera or 0)),
        )


def guardar_encuesta(uid: str, estrellas: int, comentario: str = "", version: str = "",
                     plataforma: str = "", ahora: Optional[float] = None, ruta: str = None) -> bool:
    """Guarda una respuesta. False si la cuenta ya contesto hace menos de ENCUESTA_MIN_SEG."""
    ahora = int(ahora or time.time())
    with _con(ruta) as c:
        if c.execute("SELECT 1 FROM encuestas WHERE uid = ? AND ts > ?",
                     (uid, ahora - ENCUESTA_MIN_SEG)).fetchone():
            return False
        c.execute(
            "INSERT INTO encuestas (ts, uid, estrellas, comentario, version, plataforma) VALUES (?,?,?,?,?,?)",
            (ahora, uid, int(estrellas), comentario, version, plataforma),
        )
    return True


def encuestas(ruta: str = None) -> list:
    """Todas las respuestas, la mas reciente primero (pocas: una por cliente al mes)."""
    with _con(ruta) as c:
        filas = c.execute(
            "SELECT ts, uid, estrellas, comentario, version, plataforma FROM encuestas ORDER BY ts DESC"
        ).fetchall()
    return [dict(zip(("ts", "uid", "estrellas", "comentario", "version", "plataforma"), f)) for f in filas]


def desde(ruta: str = None) -> Optional[int]:
    """Desde cuando hay registro (el primer evento), o None."""
    with _con(ruta) as c:
        return c.execute("SELECT MIN(ts) FROM eventos").fetchone()[0]


def resumen(ahora: Optional[float] = None, ruta: str = None) -> Dict[str, dict]:
    """
    Por central: ultimo armado, armados en 7 y 30 dias, por donde arma,
    alarmas, falsas alarmas y caidas de conexion en 30 dias.
    """
    ahora = int(ahora or time.time())
    hace30, hace7 = ahora - 30 * 86400, ahora - 7 * 86400
    with _con(ruta) as c:
        ultimos = c.execute(
            "SELECT mac, tipo, MAX(ts) FROM eventos GROUP BY mac, tipo"
        ).fetchall()
        filas = c.execute(
            "SELECT mac, ts, tipo, fuente, dato FROM eventos WHERE ts >= ? ORDER BY mac, ts",
            (hace30,),
        ).fetchall()

    out: Dict[str, dict] = {}

    def de(mac):
        return out.setdefault(mac, {
            "ultimo": {}, "armados_7d": 0, "armados_30d": 0, "fuentes_30d": {},
            "alarmas_30d": 0, "falsas_30d": 0, "caidas_30d": 0, "min_fuera_30d": 0,
            "pulso": [0] * 30,  # armados por dia, de hace 29 dias (0) a hoy (29)
        })

    for mac, tipo, ts in ultimos:
        de(mac)["ultimo"][tipo] = ts

    alarma_abierta: Dict[str, int] = {}
    for mac, ts, tipo, fuente, dato in filas:
        r = de(mac)
        if tipo == "armado":
            r["armados_30d"] += 1
            r["armados_7d"] += ts >= hace7
            r["pulso"][min(29, max(0, 29 - (ahora - ts) // 86400))] += 1
            r["fuentes_30d"][fuente or "?"] = r["fuentes_30d"].get(fuente or "?", 0) + 1
        elif tipo == "alarma":
            r["alarmas_30d"] += 1
            alarma_abierta[mac] = ts
        elif tipo == "desarmado" and mac in alarma_abierta:
            # Ojo: mismo cliente, alarma y desarmado en menos de 2 min.
            # ponytail: heuristica; un intruso real que desarma rapido cuenta igual.
            if ts - alarma_abierta.pop(mac) <= FALSA_SEG:
                r["falsas_30d"] += 1
        elif tipo == "reconexion":
            r["caidas_30d"] += 1
            r["min_fuera_30d"] += round((dato or 0) / 60)
    return out


if __name__ == "__main__":
    # Autoprueba: python uso.py
    import tempfile
    tmp = os.path.join(tempfile.mkdtemp(), "t.db")
    t0 = int(time.time()) - 3600
    assert registrar_evento("AA", "system_armed", {"source": "keypad"}, t0, "1-1", ruta=tmp)
    assert registrar_evento("AA", "system_armed", {"source": "keypad"}, t0, "1-1", ruta=tmp)  # duplicado QoS1
    assert not registrar_evento("AA", "system_armed", {"source": "local"}, t0 + 60, ruta=tmp)
    assert not registrar_evento("AA", "wifi_connected", {}, t0, ruta=tmp)
    registrar_evento("AA", "alarm_triggered", {}, t0 + 100, ruta=tmp)
    registrar_evento("AA", "system_disarmed", {"source": "remote"}, t0 + 150, ruta=tmp)  # falsa
    registrar_evento("AA", "system_armed", {"source": "schedule"}, t0 - 10 * 86400, ruta=tmp)
    registrar_reconexion("AA", 600, ruta=tmp)
    r = resumen(ruta=tmp)["AA"]
    assert r["armados_30d"] == 2 and r["armados_7d"] == 1, r
    assert r["fuentes_30d"] == {"keypad": 1, "schedule": 1}, r
    assert r["alarmas_30d"] == 1 and r["falsas_30d"] == 1, r
    assert r["caidas_30d"] == 1 and r["min_fuera_30d"] == 10, r
    assert r["ultimo"]["armado"] == t0
    assert r["pulso"][29] == 1 and r["pulso"][19] == 1 and sum(r["pulso"]) == 2, r["pulso"]
    assert guardar_encuesta("u1", 2, "suena sola", "8.2.2", "android", ahora=t0, ruta=tmp)
    assert not guardar_encuesta("u1", 5, ahora=t0 + 60, ruta=tmp)  # doble toque
    assert guardar_encuesta("u1", 4, ahora=t0 + 30 * 86400, ruta=tmp)
    e = encuestas(ruta=tmp)
    assert [x["estrellas"] for x in e] == [4, 2] and e[1]["comentario"] == "suena sola", e
    print("uso.py OK")
