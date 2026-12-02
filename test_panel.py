"""Panel de clientes: login, semaforo y motivos. python -m pytest test_panel.py"""
import base64
import json
import os
import sys
import time

import panel

AHORA = int(time.time())  # la muestra sale con la fecha de hoy
DIA = 86400


def _basic(u, c):
    return "Basic " + base64.b64encode(f"{u}:{c}".encode()).decode()


def test_login(monkeypatch):
    monkeypatch.setenv("PANEL_USUARIOS", "juan:secreta, beto:otra")
    panel._fallos.clear()
    assert panel.autorizado(_basic("juan", "secreta"), "1.1.1.1") == "juan"
    assert panel.autorizado(_basic("beto", "otra"), "1.1.1.1") == "beto"
    assert panel.autorizado(_basic("juan", "mala"), "1.1.1.1") is None
    assert panel.autorizado("", "1.1.1.1") is None
    assert panel.autorizado("Basic !!!", "1.1.1.1") is None


def test_bloqueo_tras_10_fallos(monkeypatch):
    monkeypatch.setenv("PANEL_USUARIOS", "juan:secreta")
    panel._fallos.clear()
    for _ in range(10):
        panel.autorizado(_basic("juan", "x"), "2.2.2.2", AHORA)
    assert panel.autorizado(_basic("juan", "secreta"), "2.2.2.2", AHORA) is None
    assert panel.autorizado(_basic("juan", "secreta"), "3.3.3.3", AHORA) == "juan"
    assert panel.autorizado(_basic("juan", "secreta"), "2.2.2.2", AHORA + 901) == "juan"


def datos_ejemplo():
    esp32 = {
        "AA_01": {"Nombre": "Casa Pérez", "ownerUid": "u1", "Estado": True, "Telegram_ID": "111",
                  "miembros": {"u1": {}, "u4": {}},
                  "Telemetry": {"timestamp": (AHORA - 60) * 1000, "wifi_rssi": -60},
                  "Sensors": {"s1": {"name": "Puerta", "authorized": True, "online": True}}},
        "AA_02": {"Nombre": "Tienda López", "ownerUid": "u2",
                  "Telemetry": {"timestamp": AHORA - 60, "wifi_rssi": -85},
                  "Sensors": {"s1": {"name": "PIR", "authorized": True, "online": False}},
                  "Pendientes": {"s9": {}}},
        "AA_03": {"Nombre": "Bodega", "ownerUid": "u3",
                  "Telemetry": {"timestamp": AHORA - 5 * DIA}},
    }
    usuarios = {
        "u1": {"userName": "Ana Pérez", "Dispositivos": ["AA_01"], "telegram_id": "111"},
        "u2": {"userName": "Luis López", "Dispositivos": ["AA_02"]},
        "u3": {"userName": "Bodegas SA", "Dispositivos": ["AA_03"]},
        "u4": {"userName": "Hijo Pérez", "Dispositivos": []},
        "u5": {"userName": "Sin central", "email": "no es correo"},
    }
    auth = {
        "u1": {"email": "ana@mail.com", "alta": AHORA - 90 * DIA, "app": AHORA - 2 * DIA},
        "u2": {"email": "luis@mail.com", "alta": AHORA - 60 * DIA, "app": AHORA - 45 * DIA},
        "u4": {"email": "hijo@mail.com", "alta": AHORA - 30 * DIA, "app": AHORA - DIA},
        "u5": {"email": "sin.central@gmail.com", "alta": AHORA - 3 * DIA, "app": None},
    }
    horarios = {"k": {"devices": {"AA_01": True}}}
    resumen = {
        "AA_01": {"ultimo": {"armado": AHORA - DIA}, "armados_7d": 5, "armados_30d": 20,
                  "fuentes_30d": {"schedule": 15, "keypad": 5},
                  "pulso": [0, 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 1, 1, 0, 2, 1, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0, 1, 2, 1, 1]},
        "AA_02": {"ultimo": {"armado": AHORA - 40 * DIA, "alarma": AHORA - 3 * DIA},
                  "alarmas_30d": 3, "falsas_30d": 3, "caidas_30d": 12,
                  "pulso": [0] * 30},
    }
    # Relleno para que la muestra (python test_panel.py x.html) parezca una flota real.
    # (mac, central, cliente, pulso, fuentes, dias sin conexion, rssi, alarmas, falsas, caidas, telegram, app hace dias, sensores)
    lab = [2 if i % 7 < 5 else 1 for i in range(30)]
    alt = [1 if i % 3 else 0 for i in range(30)]
    extras = [
        ("AA_04", "Farmacia San Rafael", "Marta Rojas", lab, {"schedule": .7, "keypad": .3}, 0, -55, 1, 0, 1, True, 1, [("Puerta", True), ("PIR", True)]),
        ("AA_05", "Casa Hernández", "Jorge Hernández", alt, {"remote": 1}, 0, -66, 0, 0, 0, True, 0, [("Puerta", True)]),
        ("AA_06", "Taller Ortiz", "Raúl Ortiz", alt[:18] + [0] * 12, {"keypad": .8, "remote": .2}, 0, -71, 0, 0, 3, True, 14, [("Portón", True)]),
        ("AA_07", "Consultorio Vega", "Dra. Vega", lab[:10] + [0] * 20, {"schedule": 1}, 0, -63, 0, 0, 0, False, 22, [("Puerta", True), ("Ventana", True)]),
        ("AA_08", "Depto. Ríos", "Carla Ríos", [1, 0, 0, 2, 0, 1, 0, 0, 1, 1, 0, 0, 3, 0, 1, 0, 0, 2, 0, 0, 1, 0, 1, 0, 0, 2, 0, 1, 0, 1], {"alexa": .6, "remote": .4}, 0, -58, 4, 2, 2, True, 0, [("Puerta", True)]),
        ("AA_09", "Papelería Luna", "Sofía Luna", [0] * 30, {}, 0, -69, 0, 0, 1, True, 50, [("Puerta", True)]),
        ("AA_10", "Casa Mendoza", "Iván Mendoza", alt[:18] + [0] * 12, {"remote": 1}, 12, -77, 1, 0, 6, True, 13, [("Puerta", True), ("PIR", True)]),
        ("AA_11", "Oficina Castro", "Castro y Asociados", [3 if i % 7 < 5 else 0 for i in range(27)] + [3, 3, 3], {"schedule": .9, "remote": .1}, 0, -52, 2, 0, 0, True, 0, [("Puerta", True), ("PIR", True), ("Bodega", True)]),
        ("AA_12", "Rancho El Encino", "Pedro Salas", [1 if i % 2 else 0 for i in range(30)], {"remote": .5, "keypad": .5}, 0, -84, 1, 1, 18, True, 3, [("Portón", True), ("Establo", False)]),
        ("AA_13", "Casa Navarro", "Elena Navarro", [0] * 30, {}, 0, -61, 0, 0, 0, True, 1, []),
    ]
    for n, (mac, central, cliente, pulso, fu, fuera, rssi, al, fa, ca, tg, app, sens) in enumerate(extras):
        uid = f"x{n}"
        esp32[mac] = {"Nombre": central, "ownerUid": uid, "Estado": bool(pulso[-1]),
                      "Telemetry": {"timestamp": AHORA - 60 - fuera * DIA, "wifi_rssi": rssi},
                      "Sensors": {f"s{i}": {"name": s, "authorized": True, "online": ok} for i, (s, ok) in enumerate(sens)}}
        usuarios[uid] = {"userName": cliente, "Dispositivos": [mac], "telegram_id": str(500 + n) if tg else ""}
        auth[uid] = {"email": "".join(c for c in cliente.split()[-1].lower() if c.isalpha()).translate(str.maketrans("áéíóú", "aeiou")) + f"{n}@gmail.com", "alta": AHORA - (6 if not sens else 80 + 15 * n) * DIA, "app": AHORA - app * DIA}
        total = sum(pulso)
        sin_armar = next((d for d in range(30) if pulso[29 - d]), None)
        resumen[mac] = {"ultimo": {"armado": AHORA - (52 if mac == "AA_09" else sin_armar) * DIA - 3600} if total or mac == "AA_09" else {},
                        "armados_7d": sum(pulso[23:]), "armados_30d": total, "pulso": pulso,
                        "fuentes_30d": {k: round(total * v) for k, v in fu.items()} if total else {},
                        "alarmas_30d": al, "falsas_30d": fa, "caidas_30d": ca, "min_fuera_30d": ca * 4}
        if al:
            resumen[mac]["ultimo"]["alarma"] = AHORA - 4 * DIA
    horarios["k2"] = {"devices": {"AA_04": True, "AA_07": True, "AA_11": True}}
    return esp32, usuarios, auth, horarios, resumen


def test_semaforo_y_motivos():
    d = panel.armar_filas(*datos_ejemplo(), AHORA)
    c = {r["mac"]: r for r in d["centrales"]}
    assert c["AA_01"]["estado"] == "activo"
    assert c["AA_01"]["motivos"] == []
    assert c["AA_01"]["familia"] == 1 and c["AA_01"]["horario"]
    assert c["AA_01"]["app"] == AHORA - DIA  # el familiar abrio la app despues que el dueno
    assert c["AA_02"]["estado"] == "dormido"
    m = " | ".join(c["AA_02"]["motivos"])
    for trozo in ("3 falsas alarmas", "Se cae seguido", "-85 dBm", "PIR",
                  "por autorizar", "Sin Telegram", "Sin abrir la app 45"):
        assert trozo in m, (trozo, m)
    assert c["AA_03"]["estado"] == "sin_conexion"
    assert "hace 5 días" in c["AA_03"]["motivos"][0]
    cu = {x["uid"]: x for x in d["cuentas"]}
    assert cu["u5"]["centrales"] == []
    assert cu["u4"]["centrales"] == [{"mac": "AA_01", "rol": "familia"}]
    assert cu["u1"]["centrales"] == [{"mac": "AA_01", "rol": "dueno"}]


def test_sin_dueno_y_entregas():
    esp32, usuarios, auth, horarios, resumen = datos_ejemplo()
    esp32["AA_0"] = {"Nombre": "AA_0"}  # MAC cortada, nadie la reclamo
    entregas = [{"nombre": "Ana Pérez"}, {"nombre": "Ana"}, {"nombre": "condor"}, {"nombre": "Nadie Conocido"}]
    d = panel.armar_filas(esp32, usuarios, auth, horarios, resumen, AHORA, entregas)
    c = {r["mac"]: r for r in d["centrales"]}
    assert c["AA_01"]["registrada"] and not c["AA_0"]["registrada"]
    assert [e["uid"] for e in d["entregas"]] == ["u1", None, None, None]
    # sin acentos y por correo: 'Jesus Arias' -> jesus.arias.condor@gmail.com
    cu = [{"uid": "j", "cliente": "jesus.arias.condor@gmail.com", "email": "jesus.arias.condor@gmail.com"}]
    assert panel.cruzar_entregas([{"nombre": "Jesús Arias"}], cu)[0]["uid"] == "j"


if __name__ == "__main__":
    # python test_panel.py <salida.html>: pagina de muestra con datos falsos.
    esp32, *resto = datos_ejemplo()
    esp32["AA_9"] = {"Nombre": "AA_9"}
    d = panel.armar_filas(esp32, *resto, AHORA, [
        {"siglas": "APP", "nombre": "Ana Pérez", "cambio": "solicito cambio", "equipo": "1 version", "cuantos": 1, "situacion": "en posesion y no instalado", "retro": ""},
        {"siglas": "RN", "nombre": "Rosa Nieto", "cambio": "No a solicitado", "equipo": "kit 6", "cuantos": 1, "situacion": "instalado", "retro": "si"}])
    d.update(registro_desde=AHORA - 45 * DIA, generado=AHORA)
    pag = panel.PLANTILLA.replace("__DATOS__", json.dumps(d, ensure_ascii=False)).replace("__USUARIO__", "juan")
    open(sys.argv[1], "w", encoding="utf-8").write(pag)


def test_ruta_completa(monkeypatch):
    """La pagina sale por aiohttp: 404 sin cuentas, 401 sin clave, 200 con clave y sin inyeccion."""
    import asyncio
    import aiohttp
    from aiohttp import web

    datos = panel.armar_filas(*datos_ejemplo(), AHORA)
    datos["centrales"][0]["cliente"] = "</script><script>alert(1)</script>"
    datos.update(registro_desde=None, generado=AHORA)
    monkeypatch.setattr(panel, "_leer", lambda fb: datos)
    panel._fallos.clear()

    async def probar():
        app = web.Application()
        app.router.add_get("/panel", lambda r: panel.manejar(r, None, "9.9.9.9"))
        runner = web.AppRunner(app)
        await runner.setup()
        sitio = web.TCPSite(runner, "127.0.0.1", 0)
        await sitio.start()
        puerto = sitio._server.sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{puerto}/panel"
        try:
            async with aiohttp.ClientSession() as s:
                monkeypatch.delenv("PANEL_USUARIOS", raising=False)
                assert (await s.get(url)).status == 404
                monkeypatch.setenv("PANEL_USUARIOS", "juan:secreta")
                r = await s.get(url)
                assert r.status == 401 and "Basic" in r.headers["WWW-Authenticate"]
                r = await s.get(url, headers={"Authorization": _basic("juan", "secreta")})
                html = await r.text()
                assert r.status == 200 and "Casa Pérez" in html
                assert "</script><script>alert" not in html
        finally:
            await runner.cleanup()

    asyncio.run(probar())


def test_correo_valido():
    assert panel._correo("dra.@mail", "  ana@gmail.com ") == "ana@gmail.com"
    assert panel._correo("", None, "x@y") == ""


def test_mensaje_por_telegram(monkeypatch):
    """Sin X-Panel no envia (CSRF); con todo en regla lo manda el bot."""
    import asyncio
    from types import SimpleNamespace
    import aiohttp
    from aiohttp import web

    enviados = []

    async def send_message(chat_id, text):
        enviados.append((chat_id, text))

    bot = SimpleNamespace(application=SimpleNamespace(bot=SimpleNamespace(send_message=send_message)))
    monkeypatch.setenv("PANEL_USUARIOS", "juan:secreta")
    panel._fallos.clear()

    async def probar():
        app = web.Application()
        app.router.add_post("/panel/mensaje", lambda r: panel.mensaje(r, bot, "9.9.9.8"))
        runner = web.AppRunner(app)
        await runner.setup()
        sitio = web.TCPSite(runner, "127.0.0.1", 0)
        await sitio.start()
        url = f"http://127.0.0.1:{sitio._server.sockets[0].getsockname()[1]}/panel/mensaje"
        h = {"Authorization": _basic("juan", "secreta")}
        try:
            async with aiohttp.ClientSession() as s:
                assert (await s.post(url, json={"telegram": "123", "texto": "hola"}, headers=h)).status == 401
                h["X-Panel"] = "1"
                assert (await s.post(url, json={"telegram": "abc", "texto": "hola"}, headers=h)).status == 400
                assert (await s.post(url, json={"telegram": "123", "texto": "hola"}, headers=h)).status == 200
        finally:
            await runner.cleanup()

    asyncio.run(probar())
    assert enviados == [("123", "💬 Equipo Sentinel:\n\nhola")]


def test_editar_entrega(tmp_path):
    ruta = str(tmp_path / "entregas.json")
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump([{"nombre": "Ana", "cambio": "No a solicitado", "situacion": "x", "retro": "", "equipo": "kit"},
                   {"nombre": "Luis", "cambio": "solicito cambio", "situacion": "y", "retro": ""}], f)
    e = panel.editar_entrega(1, "Luis", {"cambio": "Cambio entregado", "situacion": "  instalado  ", "i": 1},
                             "juan", ruta=ruta, ahora=AHORA)
    assert e["cambio"] == "Cambio entregado" and e["situacion"] == "instalado"
    assert e["editado"] == {"por": "juan", "ts": AHORA}
    with open(ruta, encoding="utf-8") as f:
        guardado = json.load(f)
    assert guardado[1] == e and guardado[0]["situacion"] == "x"  # la otra fila intacta
    for i, nombre, cambios, error in ((0, "Luis", {}, LookupError), (9, "Ana", {}, LookupError),
                                      (0, "Ana", {"cambio": "otra cosa"}, ValueError)):
        try:
            panel.editar_entrega(i, nombre, cambios, "juan", ruta=ruta)
            assert False, (i, nombre)
        except error:
            pass
