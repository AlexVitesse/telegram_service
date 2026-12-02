"""
Panel de clientes para el equipo de Sentinel: GET /panel en la API (ngrok).

Quien usa la alarma, quien no, cuanto lleva sin usarla y por que llamarle.
Cruza tres fuentes:
  - Firebase Auth: alta de la cuenta y ultima vez que abrio la app.
  - RTDB: centrales, duenos, familia, sensores, ultima telemetria, horarios.
  - uso.py (SQLite): armados, alarmas y caidas desde el 1-dic-2026.

Login: usuario y contrasena del navegador (HTTP Basic sobre el HTTPS de
ngrok). Cuentas en .env: PANEL_USUARIOS="juan:clave1,beto:clave2". Sin esa
variable el panel no existe (404).
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import html
import json
import logging
import os
import re
import time
import unicodedata
from typing import Dict, List, Optional

from aiohttp import web

import uso

logger = logging.getLogger(__name__)

DIA = 86400
_CORREO = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")
_fallos: Dict[str, List[float]] = {}  # ip -> instantes de login fallido


def _cuentas() -> Dict[str, str]:
    out = {}
    for par in os.getenv("PANEL_USUARIOS", "").split(","):
        usuario, _, clave = par.strip().partition(":")
        if usuario and clave:
            out[usuario] = clave
    return out


def autorizado(cabecera: str, ip: str, ahora: Optional[float] = None) -> Optional[str]:
    """Usuario si la cabecera Basic es buena; None si no. Bloquea la IP tras 10 fallos en 15 min."""
    ahora = ahora or time.time()
    recientes = [t for t in _fallos.get(ip, []) if ahora - t < 900]
    _fallos[ip] = recientes
    if len(recientes) >= 10:
        return None
    usuario = clave = ""
    if cabecera.startswith("Basic "):
        try:
            usuario, _, clave = base64.b64decode(cabecera[6:]).decode("utf-8").partition(":")
        except Exception:
            pass
    buena = _cuentas().get(usuario)
    if buena and hmac.compare_digest(clave.encode(), buena.encode()):
        return usuario
    recientes.append(ahora)
    return None


def _seg(ts) -> Optional[int]:
    try:
        ts = float(ts or 0)
    except (TypeError, ValueError):
        return None
    if ts > 1e11:
        ts /= 1000
    return int(ts) if ts > 0 else None


def _usuarios_auth() -> Dict[str, dict]:
    from firebase_admin import auth
    out = {}
    for u in auth.list_users().iterate_all():
        m = u.user_metadata
        out[u.uid] = {
            "email": u.email or "",
            "alta": _seg(m.creation_timestamp),
            # last_refresh se mueve mientras la app esta abierta; last_sign_in solo al entrar.
            "app": _seg(m.last_refresh_timestamp or m.last_sign_in_timestamp),
        }
    return out


def _correo(*opciones) -> str:
    """El primer correo con forma valida: en la RTDB hay campos con basura."""
    return next((c.strip() for c in opciones if isinstance(c, str) and _CORREO.match(c.strip())), "")


def armar_filas(esp32: dict, usuarios: dict, auth: dict, horarios: dict,
                resumen: dict, ahora: float, entregas: Optional[list] = None) -> dict:
    """Todo lo que ensena el panel. Sin E/S, para poder probarlo."""
    con_horario = {
        mac
        for h in (horarios or {}).values() if isinstance(h, dict)
        for mac in (h.get("devices") or {})
    }
    centrales = []
    for mac, n in (esp32 or {}).items():
        if not isinstance(n, dict):
            continue
        dueno = str(n.get("ownerUid") or "")
        miembros = list((n.get("miembros") or {}).keys())
        u = usuarios.get(dueno) or {}
        a = auth.get(dueno) or {}
        tele = n.get("Telemetry") if isinstance(n.get("Telemetry"), dict) else {}
        visto = _seg(tele.get("timestamp"))
        sensores = [s for s in (n.get("Sensors") or {}).values() if isinstance(s, dict)]
        r = resumen.get(mac, {})
        ult_armado = (r.get("ultimo") or {}).get("armado")
        app = max([x for x in [(auth.get(i) or {}).get("app") for i in [dueno, *miembros]] if x] or [0]) or None
        rssi = tele.get("wifi_rssi")

        if not visto or ahora - visto > DIA:
            estado = "sin_conexion"
        elif ult_armado and ahora - ult_armado <= 7 * DIA:
            estado = "activo"
        elif ult_armado and ahora - ult_armado <= 30 * DIA:
            estado = "riesgo"
        else:
            estado = "dormido"

        motivos = []
        if estado == "sin_conexion":
            motivos.append("Sin conexión" + (f" hace {int((ahora - visto) / DIA)} días" if visto else ", nunca reportó"))
        if r.get("falsas_30d", 0) >= 2:
            motivos.append(f"{r['falsas_30d']} falsas alarmas")
        if r.get("caidas_30d", 0) >= 10:
            motivos.append(f"Se cae seguido ({r['caidas_30d']}×)")
        if isinstance(rssi, (int, float)) and rssi < -80:
            motivos.append(f"WiFi débil ({rssi} dBm)")
        if not sensores:
            motivos.append("Sin sensores")
        caidos = [s.get("name") or "?" for s in sensores if s.get("authorized") and not s.get("online")]
        if caidos:
            motivos.append("Sensores sin señal: " + ", ".join(map(str, caidos)))
        if n.get("Pendientes"):
            motivos.append(f"{len(n['Pendientes'])} sensor por autorizar")
        if not (u.get("telegram_id") or n.get("Telegram_ID")):
            motivos.append("Sin Telegram")
        if app and ahora - app > 30 * DIA:
            motivos.append(f"Sin abrir la app {int((ahora - app) / DIA)} días")

        centrales.append({
            "mac": mac,
            # Sin ownerUid: nodo que nadie reclamo (o basura: MAC cortada, dos MACs con coma).
            "registrada": bool(dueno),
            "nombre": n.get("Nombre") or mac,
            "cliente": u.get("userName") or a.get("email") or "(sin dueño)",
            "email": _correo(a.get("email"), u.get("email")),
            "telegram": str(u.get("telegram_id") or n.get("Telegram_ID") or ""),
            "alta": a.get("alta"),
            "estado": estado,
            "armada": bool(n.get("Estado")),
            "visto": visto,
            "rssi": rssi,
            "ult_armado": ult_armado,
            "ult_alarma": (r.get("ultimo") or {}).get("alarma"),
            "app": app,
            "armados_7d": r.get("armados_7d", 0),
            "armados_30d": r.get("armados_30d", 0),
            "pulso": r.get("pulso", [0] * 30),
            "fuentes_30d": r.get("fuentes_30d", {}),
            "alarmas_30d": r.get("alarmas_30d", 0),
            "falsas_30d": r.get("falsas_30d", 0),
            "caidas_30d": r.get("caidas_30d", 0),
            "min_fuera_30d": r.get("min_fuera_30d", 0),
            "sensores": len(sensores),
            "familia": max(0, len(miembros) - (dueno in miembros)),
            "horario": mac in con_horario,
            "motivos": motivos,
        })

    # Cuentas: cada persona una vez, con las centrales donde es duena o familiar.
    suyas: Dict[str, list] = {}
    for c in centrales:
        n = esp32[c["mac"]]
        dueno = str(n.get("ownerUid") or "")
        if dueno:
            suyas.setdefault(dueno, []).append({"mac": c["mac"], "rol": "dueno"})
        for m in (n.get("miembros") or {}):
            if m != dueno:
                suyas.setdefault(m, []).append({"mac": c["mac"], "rol": "familia"})
    cuentas = []
    for uid in sorted(set(usuarios or {}) | set(auth or {})):
        u = (usuarios or {}).get(uid)
        u = u if isinstance(u, dict) else {}
        a = (auth or {}).get(uid) or {}
        cuentas.append({
            "uid": uid,
            "cliente": u.get("userName") or a.get("email") or uid,
            "email": _correo(a.get("email"), u.get("email")),
            "telegram": str(u.get("telegram_id") or ""),
            "alta": a.get("alta"),
            "app": a.get("app"),
            "centrales": suyas.get(uid, []),
        })
    return {"centrales": centrales, "cuentas": cuentas,
            "entregas": cruzar_entregas(entregas or [], cuentas)}


def _tokens(texto: str) -> set:
    """Palabras de 3+ letras sin acentos: 'Jesús Arias' y 'jesus.arias.condor@...' comparten jesus, arias."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return {w for w in re.split(r"[^a-z]+", t) if len(w) >= 3}


def cruzar_entregas(entregas: list, cuentas: list) -> list:
    """A cada entrega le pone la cuenta de la app cuyo nombre o correo contiene su nombre y apellido.

    ponytail: cruce por nombre, sin MAC ni correo en el Excel; solo si hay UNA cuenta que coincide
    y el nombre tiene 2+ palabras ('condor' a secas coincidiria con media flota).
    """
    fichas = [(c["uid"], _tokens(c["cliente"]) | _tokens(c["email"])) for c in cuentas]
    out = []
    for e in entregas:
        nombre = _tokens(e.get("nombre"))
        hits = [uid for uid, t in fichas if nombre <= t] if len(nombre) >= 2 else []
        out.append({**e, "uid": hits[0] if len(hits) == 1 else None})
    return out


ENTREGAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "entregas.json")


def _leer_entregas() -> list:
    """entregas.json (fuera de git: nombres de clientes), sacado del Excel de entregas de Pedro."""
    try:
        with open(ENTREGAS, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def _leer(firebase) -> dict:
    ref = firebase.db.reference
    datos = armar_filas(
        ref("ESP32").get() or {},
        ref("Usuarios").get() or {},
        _usuarios_auth(),
        ref("Horarios").get() or {},
        uso.resumen(),
        time.time(),
        _leer_entregas(),
    )
    datos["registro_desde"] = uso.desde()
    datos["encuestas"] = uso.encuestas()
    datos["generado"] = int(time.time())
    return datos


async def manejar(request: web.Request, firebase, ip: str) -> web.Response:
    if not _cuentas():
        raise web.HTTPNotFound()
    usuario = autorizado(request.headers.get("Authorization", ""), ip)
    if not usuario:
        return web.Response(status=401, text="Acceso solo para el equipo de Sentinel.",
                            headers={"WWW-Authenticate": 'Basic realm="Panel Sentinel", charset="UTF-8"'})
    try:
        datos = await asyncio.to_thread(_leer, firebase)
    except Exception as e:
        logger.exception("Panel: no se pudieron leer los datos")
        return web.Response(status=503, text=f"No se pudieron leer los datos: {type(e).__name__}")
    logger.info("Panel abierto por %s", usuario)
    # </ dentro de un <script> cerraria la etiqueta: se escapa.
    js = json.dumps(datos, ensure_ascii=False).replace("</", "<\\/")
    pagina = PLANTILLA.replace("__DATOS__", js).replace("__USUARIO__", html.escape(usuario))
    return web.Response(text=pagina, content_type="text/html",
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


async def mensaje(request: web.Request, bot, ip: str) -> web.Response:
    """POST /panel/mensaje {"telegram", "texto"}: escribe al cliente con el bot.

    Un enlace tg://user?id= no abre nada si el cliente no es contacto tuyo; el
    bot si puede escribirle, porque el cliente ya le hablo al vincularse.
    La cabecera X-Panel obliga a preflight y el CORS no da Allow-Credentials:
    otra pagina no puede mandar mensajes con la sesion del navegador.
    """
    if not _cuentas():
        raise web.HTTPNotFound()
    usuario = autorizado(request.headers.get("Authorization", ""), ip)
    if not usuario or request.headers.get("X-Panel") != "1":
        return web.json_response({"error": "No autorizado"}, status=401)
    try:
        cuerpo = await request.json()
    except Exception:
        return web.json_response({"error": "JSON inválido"}, status=400)
    chat = str(cuerpo.get("telegram") or "").strip()
    texto = str(cuerpo.get("texto") or "").strip()
    if not chat.lstrip("-").isdigit() or not texto or len(texto) > 1500:
        return web.json_response({"error": "Falta el chat o el texto (máx. 1500)"}, status=400)
    try:
        await bot.application.bot.send_message(chat_id=chat, text=f"💬 Equipo Sentinel:\n\n{texto}")
    except Exception as e:
        logger.warning("Panel: %s no pudo escribir a %s: %s", usuario, chat, e)
        return web.json_response({"error": f"Telegram no lo entregó: {e}"}, status=502)
    logger.info("Panel: %s escribió por Telegram a %s", usuario, chat)
    return web.json_response({"ok": True})


#: Lo que el equipo puede cambiar de una entrega desde el panel; lo demas viene del Excel.
CAMBIOS = ("No ha solicitado", "Solicitó cambio", "Cambio entregado")


def editar_entrega(i: int, nombre: str, cambios: dict, usuario: str,
                   ruta: str = None, ahora: Optional[float] = None) -> dict:
    """Cambia `cambio`, `situacion` y `retro` de la entrega i y guarda. Lanza ValueError / LookupError.

    `nombre` tiene que coincidir con el de la fila i: si otro la movio (o se recargo el Excel)
    entre que se abrio el panel y se guardo, no se pisa la fila equivocada.
    """
    ruta = ruta or ENTREGAS
    with open(ruta, encoding="utf-8") as f:
        lista = json.load(f)
    if not (0 <= i < len(lista)) or lista[i].get("nombre") != nombre:
        raise LookupError("La lista cambió. Recarga el panel.")
    e = lista[i]
    if "cambio" in cambios:
        if cambios["cambio"] not in CAMBIOS:
            raise ValueError("Cambio no válido")
        e["cambio"] = cambios["cambio"]
    for campo in ("situacion", "retro"):
        if campo in cambios:
            e[campo] = str(cambios[campo] or "").strip()[:300]
    e["editado"] = {"por": usuario, "ts": int(ahora or time.time())}
    # Escribir aparte y renombrar: un corte a medias no deja el JSON roto.
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lista, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ruta)
    return e


async def entrega(request: web.Request, ip: str) -> web.Response:
    """POST /panel/entrega {"i", "nombre", "cambio"?, "situacion"?, "retro"?}. Mismo login que /panel/mensaje."""
    if not _cuentas():
        raise web.HTTPNotFound()
    usuario = autorizado(request.headers.get("Authorization", ""), ip)
    if not usuario or request.headers.get("X-Panel") != "1":
        return web.json_response({"error": "No autorizado"}, status=401)
    try:
        cuerpo = await request.json()
        i = int(cuerpo["i"])
    except Exception:
        return web.json_response({"error": "Petición no válida"}, status=400)
    try:
        # ponytail: sin candado; el panel lo usan 2 personas y una edicion tarda milisegundos.
        e = editar_entrega(i, str(cuerpo.get("nombre") or ""), cuerpo, usuario)
    except LookupError as x:
        return web.json_response({"error": str(x)}, status=409)
    except ValueError as x:
        return web.json_response({"error": str(x)}, status=400)
    except FileNotFoundError:
        return web.json_response({"error": "Falta entregas.json en el servidor"}, status=404)
    logger.info("Panel: %s editó la entrega de %s", usuario, e.get("nombre"))
    return web.json_response({"ok": True, "entrega": e})


PLANTILLA = r"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex">
<meta name="theme-color" content="#141210">
<link rel="icon" href="data:image/webp;base64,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">
<title>Sentinel Guard · Clientes</title>
<style>
/* Familia visual: Vision UI Dashboard (vidrio con degradado, radio 20) en negro cálido y naranja.
   Siempre oscuro. Espacio 4·8·12·16·20·24. Letra 12·14·16·20.
   Color: naranja/ámbar = marca y armados (el dato), verde/amarillo claro/gris = estado,
   rojo frío = solo «hay que llamar» (el rojo del logo es marca y no cuenta).
   Sobre naranja el texto va en negro (--sobre): el blanco no llega a AA. */
:root{color-scheme:dark;
 --logo:url(data:image/webp;base64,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);
 --hi:#fff;--tx:#ece8e4;--tx2:#b0a8a0;
 --acento:#ff7a1a;--acento2:#ffb020;--sobre:#141210;--enlace:#ffa25c;--ok:#01b574;--amarillo:#ffe066;
 --rojo:#ff3b3b;--rojo-tx:#ff5c5c;
 --vidrio:linear-gradient(127deg,rgba(26,25,24,.94) 19%,rgba(20,19,18,.55) 76%);
 --velo:rgba(255,255,255,.06);--linea:rgba(255,255,255,.08);--gris:#5c5650}
*{box-sizing:border-box}[hidden]{display:none!important}
html{scroll-padding-top:16px}
body{margin:0;min-height:100vh;background:#0b0b0d;color:var(--tx);touch-action:manipulation;-webkit-tap-highlight-color:rgba(255,122,26,.2);
 font:14px/1.5 "Plus Jakarta Sans","Plus Jakarta Display","Segoe UI Variable Display","Segoe UI",system-ui,-apple-system,Roboto,sans-serif;-webkit-font-smoothing:antialiased}
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;background:
 radial-gradient(50vw 50vh at 85% 0%,rgba(255,122,26,.10),transparent 70%),
 radial-gradient(50vw 60vh at 15% 100%,rgba(255,176,32,.05),transparent 70%),
 linear-gradient(159deg,#141210 14%,#0e0d0d 56%,#0b0b0d 86%)}
:focus-visible{outline:2px solid var(--acento2);outline-offset:2px}
button,input,select{font:inherit;color:inherit}
h1,h2,h3,p,dl,dd,ul{margin:0;padding:0}
h1,h2,h3{text-wrap:balance}
small{font-size:12px;color:var(--tx2)}.mu{color:var(--tx2)}
b{font-weight:700}
a{color:var(--enlace);text-decoration:none}a:hover{text-decoration:underline}
.num{font-variant-numeric:tabular-nums}
.salto{position:absolute;left:-999px}.salto:focus{left:16px;top:16px;z-index:30;background:#fff;color:#141210;padding:8px 12px;border-radius:8px}
.tj{background:var(--vidrio);backdrop-filter:blur(120px);-webkit-backdrop-filter:blur(120px);border-radius:20px;padding:16px;min-width:0}
h3{font-size:16px;line-height:1.25;font-weight:700;color:var(--hi);letter-spacing:-.01em}
.cap{font-size:12px;font-weight:500;color:var(--tx2)}
svg.ic{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex:none}
.logoi{display:inline-block;width:27px;height:32px;background:var(--logo) center/contain no-repeat;flex:none}

/* Barra lateral */
.lado{position:fixed;left:16px;top:16px;bottom:16px;width:232px;display:flex;flex-direction:column;padding:16px 12px;overflow:hidden;z-index:5;transition:width .28s cubic-bezier(.2,.8,.2,1)}
.nav a span.t,.logo .t{white-space:nowrap;transition:opacity .2s}
.pliega{margin-top:auto;display:flex;align-items:center;gap:12px;padding:8px 12px;border:0;border-radius:16px;background:none;color:var(--tx2);cursor:pointer;font-size:12px;font-weight:500;white-space:nowrap}
.pliega:hover{background:var(--velo);color:var(--hi)}
.pliega .cu{width:32px;height:32px;display:grid;place-items:center;flex:none}
.pliega svg{transition:transform .28s}
body.mini .lado{width:80px}
body.mini .lado .t{opacity:0;pointer-events:none}
body.mini .pliega svg{transform:rotate(180deg)}
body.mini .nav a,body.mini .pliega{width:56px}
body.mini .nav .n{position:absolute;margin:0;left:44px;top:2px;min-width:18px;height:18px;padding:0 4px;font-size:11px}
body.mini .logo{justify-content:flex-start;padding-left:14px}
.nav a{position:relative}
.logo{display:flex;align-items:center;justify-content:flex-start;padding-left:12px;gap:12px;font-size:12px;font-weight:700;letter-spacing:.16em;color:var(--hi);padding-bottom:16px;margin-bottom:12px;
 border-bottom:1px solid transparent;border-image:linear-gradient(90deg,transparent,rgba(224,225,226,.6),transparent) 1}
.nav{display:grid;gap:4px}
.nav a{display:flex;align-items:center;gap:12px;padding:8px 12px;border-radius:16px;color:var(--tx2);font-weight:500;white-space:nowrap}
.nav [aria-current]{color:var(--hi);font-weight:700}
.nav a:hover{background:var(--velo);text-decoration:none}
.nav .cu{width:32px;height:32px;border-radius:12px;background:#24211e;display:grid;place-items:center;color:var(--acento);flex:none}
.nav [aria-current]{background:#24211e}
.nav [aria-current] .cu{background:var(--acento);color:var(--sobre)}
.nav .n{margin-left:auto;font-size:12px;font-weight:700;min-width:24px;height:24px;padding:0 8px;border-radius:12px;display:grid;place-items:center;background:var(--rojo);color:var(--sobre)}
.ayuda{margin-top:24px;border-radius:16px;padding:12px 16px;background:linear-gradient(127deg,rgba(255,122,26,.34),rgba(255,176,32,.12) 60%,rgba(20,19,18,.9));color:#fff;font-size:12px}
.ayuda b{display:block;margin-bottom:4px}
.glosa>span{display:flex;align-items:center;gap:8px;margin-top:4px}
.glosa .tira{width:16px;height:16px;grid-template-columns:12px;padding:2px;border-radius:4px;background:#0d0c0c;flex:none}
.glosa.fila-g{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12px;color:var(--tx2);margin-top:12px}

/* Cuerpo */
.cuerpo{margin-left:264px;padding:16px 16px 32px 0;max-width:1640px;transition:margin-left .28s cubic-bezier(.2,.8,.2,1)}
body.mini .cuerpo{margin-left:112px}
.top{display:flex;align-items:center;gap:16px;padding:0 4px 16px}
.top .logoi{display:none}
.migas{font-size:12px;color:var(--tx2)}.migas b{color:var(--hi);font-weight:500}
.top h1{font-size:24px;line-height:1.2;font-weight:800;color:var(--hi);letter-spacing:-.02em}
.buscar{margin-left:auto;position:relative;display:flex;align-items:center}
.buscar .lupa{position:absolute;left:0;top:0;width:40px;height:40px;border:0;border-radius:14px;background:none;color:var(--tx2);cursor:pointer;display:grid;place-items:center;z-index:1}
.buscar .lupa:hover{color:var(--hi)}
.buscar input{width:40px;height:40px;padding:0 0 0 40px;border-radius:14px;border:1px solid transparent;background:#191817;color:var(--hi);font-size:14px;cursor:pointer;transition:width .3s cubic-bezier(.2,.8,.2,1),border-color .2s,padding .3s}
.buscar.abierto input{width:280px;padding-right:12px;border-color:rgba(255,122,26,.5);cursor:text}
.buscar input:not(:focus):not(:placeholder-shown){border-color:rgba(226,232,240,.3)}
.buscar kbd{position:absolute;right:10px;font:600 11px/1 inherit;color:var(--tx2);border:1px solid var(--gris);border-radius:6px;padding:3px 6px;opacity:0;transition:opacity .2s;pointer-events:none}
.buscar.abierto input:placeholder-shown+kbd{opacity:1}
.buscar input::placeholder{color:var(--tx2)}
.yo{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--tx2);white-space:nowrap;line-height:1.3}
.yo>div{display:grid}
.yo b{color:var(--hi);font-weight:600;font-size:14px}
.yo .av{width:32px;height:32px;border-radius:12px;background:#24211e;display:grid;place-items:center;color:var(--acento)}
.fil{display:grid;gap:16px;margin-bottom:16px}
.kpis{grid-template-columns:repeat(4,1fr)}
.f2{grid-template-columns:6fr 3fr 3fr}
.f3{grid-template-columns:7fr 5fr}

/* KPI */
.kpi{display:flex;align-items:center;gap:12px;padding:12px 16px}
.kpi>div:first-child{min-width:0;flex:1}
.kpi .v{font-size:28px;font-weight:800;color:var(--hi);line-height:1.1;letter-spacing:-.02em;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-top:4px}
.kpi .v small{font-weight:600;letter-spacing:0}
.kpi .ok{color:var(--ok)}.kpi .mal{color:var(--rojo-tx)}
.cuad{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,var(--acento),var(--acento2));display:grid;place-items:center;color:var(--sobre);flex:none}
.cuad svg{width:20px;height:20px}

/* Bienvenida + reparto */
.hola{position:relative;overflow:hidden;display:grid;grid-template-columns:1fr auto;gap:4px 16px;align-content:space-between}
.hola::before{content:"";position:absolute;inset:0;pointer-events:none;background:
 radial-gradient(50% 120% at 100% 0%,rgba(255,122,26,.32),transparent 70%),radial-gradient(40% 90% at 85% 100%,rgba(255,176,32,.14),transparent 70%)}
.hola>*{position:relative}
.hola h2{font-size:24px;line-height:1.2;font-weight:800;color:var(--hi);letter-spacing:-.02em;margin:4px 0}
.hola .pie{grid-column:1/-1;margin-top:12px}
.reparto{display:flex;gap:4px;height:8px}
.reparto i{border-radius:4px;min-width:8px}
.reparto .activo{background:var(--ok)}.reparto .riesgo{background:var(--amarillo)}
.reparto .dormido{background:rgba(255,255,255,.4)}
.reparto .sin_conexion{background:repeating-linear-gradient(135deg,rgba(255,255,255,.5) 0 2px,transparent 2px 5px);box-shadow:inset 0 0 0 1px rgba(255,255,255,.4)}
.leyenda{display:flex;flex-wrap:wrap;gap:4px;margin:4px 0 -4px -8px}
.leyenda a{display:inline-flex;align-items:center;gap:8px;padding:4px 8px;border-radius:8px;color:var(--tx);font-size:12px}
.leyenda a:hover{background:var(--velo);text-decoration:none}
.leyenda b{color:var(--hi);font-size:14px}
.btn{display:inline-flex;align-items:center;gap:8px;height:36px;padding:0 16px;border-radius:12px;border:1px solid rgba(226,232,240,.3);background:none;color:var(--hi);cursor:pointer;font-size:12px;font-weight:700;white-space:nowrap}
.btn:hover{background:var(--velo);text-decoration:none}
.btn.pri{background:var(--acento);border-color:transparent;color:var(--sobre)}
.btn.pri:hover{background:#ff9240}
.btn[aria-pressed=true]{background:rgba(1,181,116,.2);border-color:var(--ok)}

/* Estado: forma + color. Nunca rojo. */
.est{display:inline-block;width:10px;height:10px;border-radius:50%;flex:none}
.est.activo{background:var(--ok)}
.est.riesgo{border:2px solid var(--amarillo);background:linear-gradient(90deg,var(--amarillo) 50%,transparent 50%)}
.est.dormido{border:2px solid var(--tx2)}
.est.sin_conexion{border:2px solid var(--tx2);background:linear-gradient(135deg,transparent 40%,var(--tx2) 40% 60%,transparent 60%)}

/* Medidores */
.med{display:flex;align-items:center;gap:16px}
.anillo{position:relative;width:96px;height:96px;flex:none}
.anillo svg{width:100%;height:100%;transform:rotate(-90deg)}
.anillo circle{fill:none;stroke-width:14;stroke-linecap:round}
.anillo .cen{position:absolute;inset:0;display:grid;place-content:center}
.anillo .cen b{font-size:20px;font-weight:800;color:var(--hi);letter-spacing:-.02em}
.med .dat{min-width:0;display:grid;gap:4px}
.med .dat p{font-size:12px;color:var(--tx2)}.med .dat p b{color:var(--hi)}

/* Área */
.sub{font-size:12px;font-weight:500;color:var(--tx2);margin-top:4px}.sub b{color:var(--ok)}
.area{position:relative;height:148px;margin:16px 0 0 28px}
.area svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.area .yy{position:absolute;right:100%;margin-right:8px;font-size:12px;color:var(--tx2);transform:translateY(-50%)}
.area .cols{position:absolute;top:0;bottom:0;left:-1.72%;right:-1.72%;display:flex}
.area .cols i{flex:1;position:relative}
.area .cols i:hover::after{content:"";position:absolute;left:50%;top:0;bottom:0;border-left:1px dashed var(--acento2)}
.area .cols i.sr{background:repeating-linear-gradient(135deg,rgba(255,255,255,.06) 0 2px,transparent 2px 6px)}
.eje{display:flex;justify-content:space-between;font-size:12px;color:var(--tx2);margin-top:4px}
.area+.eje{margin-left:28px}

/* Barras verticales (por dónde arman) */
.panel{border-radius:16px;padding:12px 12px 8px;margin-top:12px;background:linear-gradient(127deg,rgba(255,122,26,.4),rgba(255,176,32,.12) 45%,rgba(20,19,18,.74) 90%)}
.vb{display:flex;gap:8px;height:72px}
.vb>div{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:4px}
.vb i{width:40%;max-width:56px;min-width:16px;border-radius:6px 6px 2px 2px;background:#fff;min-height:4px}
.vb b{font-size:12px;line-height:1;color:var(--hi)}
.vbl{display:flex;gap:8px;margin-top:4px}
.vbl span{flex:1;text-align:center;font-size:12px;color:var(--tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.minis{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-top:12px}
.minis .cap{white-space:nowrap}
.minis b{display:block;font-size:20px;font-weight:800;line-height:1.2;color:var(--hi);margin-bottom:4px}
.prog{height:4px;border-radius:2px;background:#33302c;overflow:hidden}
.prog u{display:block;height:100%;border-radius:2px;background:var(--acento)}

/* Tablas */
.cab{display:flex;gap:8px 16px;flex-wrap:wrap;align-items:center;margin-bottom:8px}
.cab .der{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.tabs{display:flex;gap:4px;flex-wrap:wrap}
.tab{display:inline-flex;align-items:center;gap:8px;padding:0 12px;height:32px;border-radius:12px;border:0;background:none;color:var(--tx2);font-size:12px;font-weight:500;cursor:pointer}
.tab:hover{background:var(--velo)}
.tab[aria-pressed=true]{background:var(--acento);color:var(--sobre)}
.tab .n{font-weight:700}
.campo{height:32px;padding:0 8px;border-radius:12px;border:1px solid rgba(226,232,240,.3);background:#191817;color:var(--hi);font-size:12px}
.th,.fila{display:grid;grid-template-columns:minmax(150px,1.1fr) 268px 72px minmax(170px,1.5fr) 124px;gap:16px;align-items:center;padding:8px 4px}
.th{font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx2);border-bottom:1px solid var(--gris)}
.th .ejet{display:flex;justify-content:space-between;text-transform:none;letter-spacing:0}
.fila{border-bottom:1px solid var(--linea);cursor:pointer;line-height:18px;min-height:52px}
.mas{display:inline-block;margin-left:8px;padding:0 6px;border-radius:6px;background:var(--velo);color:var(--tx2);font-size:11px;font-weight:600;vertical-align:1px}
.fila:last-child{border-bottom:0}
.fila:hover{background:rgba(255,255,255,.05)}
.fila.sel{background:rgba(255,122,26,.14)}
.fila.hecho>*{opacity:.6}
.quien{display:flex;align-items:center;gap:12px;min-width:0}
.quien a{display:grid;min-width:0;color:inherit}.quien a:hover{text-decoration:none}.quien a:hover b{text-decoration:underline}
.quien b{color:var(--hi);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.quien small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* La tira: un cuadro por día; alineadas entre filas forman el mapa de uso de la flota */
.tira{display:grid;grid-template-columns:repeat(30,1fr);gap:2px;height:16px}
.tira i{border-radius:2px;background:rgba(255,255,255,.08)}
.tira .c1{background:#8f400c}.tira .c2{background:var(--acento)}.tira .c3{background:#ffd27a}
.tira .sr{background:none;box-shadow:inset 0 0 0 1px var(--linea)}
.tira .off{background:repeating-linear-gradient(135deg,rgba(255,255,255,.34) 0 1.5px,transparent 1.5px 4px)}
.sil b{display:block;color:var(--hi);font-weight:700}
.sil .prog{margin-top:4px}
.raz{min-width:0;display:grid}
.mot{color:var(--tx);font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mot.urg{color:var(--rojo-tx);font-weight:600}
.raz small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cto{display:flex;gap:4px;flex-wrap:wrap}
.ct{width:32px;height:32px;border-radius:10px;border:1px solid var(--linea);background:none;color:var(--tx2);cursor:pointer;display:grid;place-items:center}
.ct:hover{color:var(--sobre);background:var(--acento);border-color:transparent}
.pop{position:fixed;z-index:25;width:320px;padding:16px;border-radius:16px;background:#1e1c1a;box-shadow:0 16px 48px rgba(0,0,0,.6);border:1px solid var(--linea);transform-origin:top right;animation:sale .18s cubic-bezier(.2,.8,.2,1)}
@keyframes sale{from{opacity:0;transform:scale(.96) translateY(-4px)}}
.pop h4{margin:0;font-size:14px;font-weight:700;color:var(--hi)}.pop .mu{font-size:12px;overflow-wrap:anywhere}
.pop .acc{margin-top:12px}.pop textarea{width:100%;margin-top:12px;min-height:96px;padding:8px 12px;border-radius:12px;border:1px solid rgba(226,232,240,.3);background:#141210;color:var(--hi);font:inherit;resize:vertical}
.pop .et{display:grid;gap:4px;margin-top:12px;font-size:12px;color:var(--tx2)}.pop .et textarea{margin-top:0;min-height:64px}.pop .et .campo{width:100%;height:36px}
.sit{display:flex;align-items:center;justify-content:space-between;gap:8px}.sit .ct{flex:none}
.mot.ok{color:var(--ok)}
.pop .res{margin-top:8px;font-size:12px}.pop .res.ok{color:var(--ok)}.pop .res.mal{color:var(--rojo-tx)}
.vacio{padding:24px;text-align:center;color:var(--tx2)}
.sc .th,.sc .fila{grid-template-columns:minmax(140px,1fr) minmax(120px,1fr) minmax(140px,1fr);cursor:default}
.sc .fila:hover{background:none}
.cu-t .th,.cu-t .fila{grid-template-columns:minmax(170px,1.2fr) minmax(220px,2fr) 96px 104px 124px}
.en-t .th,.en-t .fila{grid-template-columns:minmax(160px,1.1fr) minmax(150px,1fr) 112px minmax(180px,1.6fr) minmax(130px,1fr)}
.sc small{display:block;color:var(--tx2);font-size:12px}
.chips{display:flex;flex-wrap:wrap;gap:4px}
.ec-t .th,.ec-t .fila{grid-template-columns:minmax(160px,1.1fr) 96px minmax(200px,2fr) 104px 124px}
.ec-t .fila.mala{box-shadow:inset 3px 0 var(--rojo);padding-left:12px}
.est5{color:var(--acento2);letter-spacing:1px;white-space:nowrap}.est5 i{font-style:normal;color:var(--gris)}
.barras{display:grid;gap:6px;max-width:min(420px,100%);margin:4px 0 16px}
.bar{display:grid;grid-template-columns:72px minmax(0,1fr) 24px;gap:12px;align-items:center;font-size:12px}
.pista{height:8px;border-radius:4px;background:var(--velo);overflow:hidden}.pista b{display:block;height:100%;background:linear-gradient(90deg,var(--acento),var(--acento2))}
.chip{display:inline-flex;align-items:center;gap:6px;padding:2px 8px;border-radius:10px;background:rgba(255,255,255,.06);font-size:12px;color:inherit;text-decoration:none;white-space:nowrap}
.sc a.chip{text-decoration:none}
a.chip:hover{background:rgba(255,122,26,.2)}
.chip i{font-style:normal;color:var(--tx2)}

/* Ficha: cajón a la derecha */
.velo{position:fixed;inset:0;z-index:9;background:rgba(0,0,0,.6);display:none}
.ficha{position:fixed;top:16px;right:16px;bottom:16px;width:400px;max-width:calc(100vw - 32px);z-index:10;overflow:auto;overscroll-behavior:contain;padding:20px;display:none;
 background:linear-gradient(127deg,rgba(28,26,25,.98),rgba(20,19,18,.97));box-shadow:-16px 0 48px rgba(0,0,0,.5)}
body.abierta .ficha,body.abierta .velo{display:block}
.ficha .estl{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--tx2)}
.ficha .x{position:absolute;top:12px;right:12px;width:32px;height:32px;border-radius:12px;border:0;background:var(--velo);cursor:pointer;display:grid;place-items:center}
.ficha .x:hover{background:rgba(255,255,255,.14)}
.ficha h2{font-size:24px;line-height:1.2;font-weight:800;letter-spacing:-.02em;color:var(--hi);margin-top:4px;overflow-wrap:anywhere;padding-right:32px}
.acc{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.ficha section{margin-top:16px;padding-top:12px;border-top:1px solid var(--linea)}
.ficha h3{font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx2)}
.cifra{font-size:28px;line-height:1.1;font-weight:800;letter-spacing:-.02em;color:var(--hi);margin-top:4px}.cifra small{font-weight:500;letter-spacing:0;margin-left:8px}
.razs{list-style:none;display:grid;gap:4px;margin-top:8px}
.razs li{display:flex;gap:8px;align-items:baseline;color:var(--tx)}
.razs li::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--gris);flex:none;transform:translateY(-2px)}
.razs li.urg{color:var(--hi)}.razs li.urg::before{background:var(--rojo)}
.bars{display:flex;align-items:stretch;gap:2px;margin-top:8px;border-bottom:1px solid var(--gris)}
.bars i{flex:1;position:relative;min-width:0}
.bars i::after{content:"";position:absolute;left:12%;right:12%;bottom:0;height:var(--h);background:linear-gradient(var(--acento2),var(--acento));border-radius:3px 3px 0 0}
.bars i:hover{background:var(--velo)}
.bars i.sr{background:repeating-linear-gradient(135deg,rgba(255,255,255,.06) 0 2px,transparent 2px 6px)}
.hb{display:grid;gap:4px;margin-top:8px}
.hb>div{display:grid;grid-template-columns:104px 1fr 28px;gap:8px;align-items:center;font-size:12px}
.hb span{color:var(--tx2)}.hb b{text-align:right;color:var(--hi)}
.datos{display:grid;grid-template-columns:1fr 1fr;gap:8px 16px;margin-top:8px}
.datos dt{font-size:12px;color:var(--tx2)}
.datos dd{color:var(--hi)}.datos dd small{display:block}
.wifi{display:inline-flex;align-items:flex-end;gap:2px;height:12px;margin-right:8px}
.wifi i{width:3px;border-radius:1px;background:var(--gris)}.wifi i.on{background:#fff}
.wifi i:nth-child(1){height:3px}.wifi i:nth-child(2){height:6px}.wifi i:nth-child(3){height:9px}.wifi i:nth-child(4){height:12px}

.nota{margin:0 0 16px;padding:8px 16px;border-radius:12px;background:var(--velo);color:var(--tx);font-size:12px}
.tip{position:fixed;z-index:20;pointer-events:none;padding:4px 8px;border-radius:8px;font-size:12px;white-space:nowrap;background:#fff;color:#141210;font-weight:500;box-shadow:0 4px 12px rgba(0,0,0,.4)}

@media (max-width:1320px){.kpis{grid-template-columns:1fr 1fr}.f2{grid-template-columns:1fr 1fr}.f2 .hola{grid-column:1/-1}.f3{grid-template-columns:1fr}}
@media (max-width:1100px){
 /* La barra lateral pasa a barra inferior */
 .pliega{display:none}.lado .t{opacity:1!important}body.mini .cuerpo{margin-left:0}
 .lado,body.mini .lado{top:auto;left:0;right:0;bottom:0;width:auto;border-radius:20px 20px 0 0;padding:8px 8px calc(8px + env(safe-area-inset-bottom));background:#161514;overflow:visible}
 .logo,.ayuda{display:none}
 .nav{grid-template-columns:repeat(6,1fr)}
 .nav a{flex-direction:column;gap:4px;padding:4px;font-size:12px;line-height:1.25;text-align:center;position:relative}
 .nav [aria-current]{background:none}
 .nav .n{position:absolute;top:0;left:50%;margin-left:8px;min-width:20px;height:20px;padding:0 4px}
 .nav .corto{display:inline}.nav .largo{display:none}
 .cuerpo{margin-left:0;padding:16px 16px 96px}
 .top .logoi{display:block}
 .ficha{bottom:16px}}
@media (min-width:1101px){.nav .corto{display:none}}
@media (max-width:760px){
 .top{flex-wrap:wrap;gap:12px}
 .buscar.abierto{position:absolute;left:16px;right:16px;z-index:6}.buscar.abierto input{width:100%}.yo #act{display:none}
 .kpis{gap:8px}.kpi{padding:12px}.kpi .v small{width:100%}
 .f2{grid-template-columns:1fr}
 .hola{grid-template-columns:1fr}.hola .btn{justify-self:start;margin-top:8px}
 .minis{grid-template-columns:1fr 1fr;gap:12px 16px}
 .cab .der{margin-left:0;width:100%}.tabs{flex-wrap:nowrap;overflow-x:auto;max-width:100%}.tab{flex:none}
 .th{display:none}
 .fila{grid-template-columns:minmax(0,1fr) auto;gap:8px 12px;padding:12px 0}
 .fila .tira{grid-column:1/-1;grid-row:2}
 .fila .sil{grid-column:2;grid-row:1;text-align:right}.fila .sil .prog{display:none}
 .fila .raz{grid-column:1}.fila .cto{grid-column:2;justify-content:flex-end}
 .sc .fila{grid-template-columns:1fr;gap:4px}.sc .fila .cto{grid-column:1;justify-content:flex-start}}
@media (prefers-reduced-motion:no-preference){.tab,.fila,.nav a,.btn,.ct{transition:background-color .15s,color .15s}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style></head><body>
<a class="salto" href="#principal">Saltar al contenido</a>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
 <linearGradient id="g-ok" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#01b574"/><stop offset="1" stop-color="#7be0a8"/></linearGradient>
 <linearGradient id="g-az" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ff7a1a"/><stop offset="1" stop-color="#ffb020"/></linearGradient>
 <linearGradient id="g-ar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff7a1a" stop-opacity=".55"/><stop offset="1" stop-color="#ff7a1a" stop-opacity="0"/></linearGradient>
</defs></svg>
<aside class="tj lado">
 <div class="logo"><span class="logoi" role="img" aria-label="Logo de Sentinel Guard"></span><span class="t" translate="no">SENTINEL GUARD</span></div>
 <nav class="nav" id="nav" aria-label="Vistas">
  <a href="#resumen"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/></svg></span><span class="t">Resumen</span></a>
  <a href="#llamar"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h4l2 5-2.500 1.500a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/></svg></span><span class="t">Por llamar</span><span class="n num" id="nav-n" hidden></span></a>
  <a href="#centrales"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/></svg></span><span class="t">Centrales</span></a>
  <a href="#cuentas"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="8" r="4"/><path d="M2 21a8 8 0 0 1 13-6M17 16l5 5M22 16l-5 5"/></svg></span><span class="t">Cuentas</span></a>
  <a href="#entregas"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7l9-4 9 4-9 4zM3 7v10l9 4 9-4V7M12 11v10"/></svg></span><span class="t">Entregas</span></a>
  <a href="#encuestas"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l2.700 5.800 6.300.700-4.700 4.300 1.300 6.200L12 17l-5.600 3 1.300-6.200L3 9.500l6.300-.700z"/></svg></span><span class="t">Encuestas</span></a>
 </nav>
 <button class="pliega" id="pliega" aria-label="Plegar menú"><span class="cu"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg></span><span class="t">Plegar menú</span></button>
</aside>
<div class="cuerpo">
<header class="top">
 <span class="logoi" aria-hidden="true"></span>
 <div><div class="migas"><span translate="no">Sentinel Guard</span> / <b id="miga"></b></div><h1 id="tit"></h1></div>
 <div class="buscar" id="buscar"><button class="lupa" id="lupa" aria-label="Buscar (tecla /)"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg></button>
  <input id="q" name="q" type="search" autocomplete="off" spellcheck="false" placeholder="Cliente, correo o central" aria-label="Buscar cliente, correo o central"><kbd>/</kbd></div>
 <div class="yo"><span class="av"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg></span><div><b id="yo"></b><span id="act"></span></div></div>
</header>
<main id="principal">
<div id="nota"></div>

<div id="v-resumen">
 <section class="fil kpis" id="kpis" aria-label="Indicadores"></section>
 <section class="fil f2" id="f2" aria-label="Estado de la flota"></section>
 <section class="fil f3" id="f3" aria-label="Uso en 30 días"></section>
 <section class="tj" aria-labelledby="t-top">
  <div class="cab"><h3 id="t-top">Los más urgentes</h3><div class="der"><a class="btn" href="#llamar" id="ver-cola"></a></div></div>
  <div class="th tabla" aria-hidden="true"></div><div id="l-top"></div>
  <div class="glosa fila-g" aria-hidden="true"></div>
 </section>
</div>

<section class="tj" id="v-llamar" aria-label="Cola de llamadas" hidden>
 <div class="cab"><div><h3>Por urgencia</h3><div class="sub" id="s-cola"></div></div>
  <div class="der"><select class="campo ord" aria-label="Ordenar"></select></div></div>
 <div class="th tabla" aria-hidden="true"></div><div id="l-llamar"></div>
 <div class="glosa fila-g" aria-hidden="true"></div>
</section>

<section class="tj" id="v-centrales" aria-label="Centrales" hidden>
 <div class="cab"><div class="tabs" id="tabs" role="toolbar" aria-label="Filtrar por estado"></div>
  <div class="der"><select class="campo ord" aria-label="Ordenar"></select></div></div>
 <div class="th tabla" aria-hidden="true"></div><div id="l-centrales"></div>
 <div class="glosa fila-g" aria-hidden="true"></div>
</section>

<section class="tj sc cu-t" id="v-cuentas" aria-label="Cuentas" hidden>
 <div class="cab"><div class="tabs" id="tabs-cu" role="toolbar" aria-label="Filtrar cuentas"></div></div>
 <div class="th" aria-hidden="true"><span>Cliente</span><span>Centrales</span><span>Alta</span><span>Abrió la app</span><span>Contacto</span></div>
 <div id="l-cuentas"></div>
</section>

<section class="tj sc en-t" id="v-entregas" aria-label="Entregas" hidden>
 <div class="cab"><div><h3 id="n-en"></h3><div class="sub">Lista de Pedro. El lápiz cambia la situación. «Cuenta» enlaza con la app cuando el nombre coincide.</div></div></div>
 <div class="th" aria-hidden="true"><span>Cliente</span><span>Equipo</span><span>Cambio</span><span>Situación</span><span>Cuenta</span></div>
 <div id="l-entregas"></div>
</section>

<section class="tj sc ec-t" id="v-encuestas" aria-label="Encuestas" hidden>
 <div class="cab"><div><h3 id="n-ec"></h3><div class="sub">La app pregunta cada 30 días. Con 2★ o menos llega aviso por Telegram.</div></div></div>
 <div class="barras" id="barras"></div>
 <div class="th" aria-hidden="true"><span>Cliente</span><span>Calificación</span><span>Comentario</span><span>Fecha</span><span>Contacto</span></div>
 <div id="l-encuestas"></div>
</section>
</main>
</div>
<div class="velo" id="velo"></div>
<aside class="tj ficha" id="ficha" aria-label="Ficha de la central"></aside>
<div class="tip" id="tip" hidden></div>
<div class="pop" id="pop" role="dialog" aria-label="Contactar o editar" hidden></div>
<script>
const D=__DATOS__,AHORA=D.generado,DIA=86400,REG=D.registro_desde;
// Registradas = con dueño. Las sin dueño (no reclamadas o nodos rotos) no cuentan en resumen ni cola.
const TODAS=D.centrales,C=TODAS.filter(r=>r.registrada),SD=TODAS.filter(r=>!r.registrada),CU=D.cuentas||[],EN=D.entregas||[],EC=D.encuestas||[];
const PORMAC=Object.fromEntries(TODAS.map(r=>[r.mac,r]));
// Con menos de 30 días de registro, «no ha armado» puede ser solo falta de datos.
const JOVEN=!REG||AHORA-REG<30*DIA,DREG=REG?Math.floor((AHORA-REG)/DIA):0;
const NOM={activo:"Activa",riesgo:"En riesgo",dormido:"Dormida",sin_conexion:"Sin conexión"};
const NOMS={activo:"Activas",riesgo:"En riesgo",dormido:"Dormidas",sin_conexion:"Sin conexión"};
const FU={remote:"App o Telegram",schedule:"Horario",keypad:"Teclado",alexa:"Alexa","?":"Otro"};
const VISTAS={resumen:["Resumen","Resumen de la flota"],llamar:["Por llamar","Cola de llamadas"],centrales:["Centrales","Centrales registradas"],cuentas:["Cuentas","Cuentas de la app"],entregas:["Entregas","Equipos entregados"],encuestas:["Encuestas","Satisfacción de clientes"]};
const URG=/sin conexión|falsas|sin señal|se cae/i;
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const pl=(n,s,p)=>`${n} ${n===1?s:p}`;
const suma=a=>a.reduce((s,n)=>s+n,0);
const pct=(a,b)=>b?Math.round(a/b*100):0;
const fecha=t=>new Date(t*1000).toLocaleDateString("es-MX",{day:"numeric",month:"short"});
const dias=t=>Math.max(0,Math.floor((AHORA-t)/DIA));
const hace=t=>{if(!t)return "Nunca";const d=dias(t);return d<1?"Hoy":d===1?"Ayer":`Hace ${d} días`};
const dia=i=>i===29?"Hoy":fecha(AHORA-(29-i)*DIA);
const sinReg=i=>JOVEN&&29-i>DREG;
const ico=d=>`<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;

// «Contactado»: se guarda en este navegador y caduca a los 7 días.
// ponytail: localStorage, no se comparte entre Juan y el dueño; pasar a SQLite si hace falta.
const LS="sentinel-panel-contactados";let HECHOS={};
try{HECHOS=JSON.parse(localStorage.getItem(LS))||{}}catch(e){}
const hecho=r=>Date.now()/1000-(HECHOS[r.mac]||0)<7*DIA;

function razones(r){const a=[];
 if(r.estado!=="sin_conexion"){
  if(r.ult_armado&&dias(r.ult_armado)>7)a.push({t:`No arma hace ${dias(r.ult_armado)} días`,u:r.estado==="dormido"});
  else if(!r.ult_armado&&!JOVEN)a.push({t:"Nunca ha armado",u:true})}
 r.motivos.forEach(m=>a.push({t:m,u:URG.test(m)}));
 return a.sort((x,y)=>y.u-x.u)}
TODAS.forEach(r=>{r.pulso=r.pulso&&r.pulso.length===30?r.pulso:Array(30).fill(0);
 r.sil=r.ult_armado?dias(r.ult_armado):null;r.off=r.visto?dias(r.visto):30;r.R=razones(r);
 r.p=({sin_conexion:100,dormido:25,riesgo:15,activo:0}[r.estado])+(r.falsas_30d>=2?60:0)+(r.caidas_30d>=10?30:0)
  +r.R.filter(x=>x.u).length*10+r.R.length*3});
const cuenta=e=>C.filter(r=>r.estado===e).length;
const pendientes=()=>C.filter(r=>r.R.length&&!hecho(r));
// Contacto: mailto no abre nada sin app de correo y tg://user?id= no abre a quien no es tu contacto.
// Correo: copiar o abrir Gmail. Telegram: lo manda el bot de Sentinel (POST /panel/mensaje).
const KS=[];
const IC_M='<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',IC_T='<path d="M21 4L3 11l6 2 2 6 3-4 5 4z"/><path d="M9 13l12-9"/>';
const contacto=r=>{const k=KS.push(r)-1;return [r.email&&`<button class="ct" data-c="correo" data-k="${k}" aria-label="Correo a ${esc(r.cliente)}" data-tip="${esc(r.email)}">${ico(IC_M)}</button>`,
 r.telegram&&`<button class="ct" data-c="tg" data-k="${k}" aria-label="Telegram a ${esc(r.cliente)}" data-tip="Escribir por el bot">${ico(IC_T)}</button>`].filter(Boolean).join("")||'<span class="mu" style="font-size:12px">Sin contacto</span>'};
const pop=$("pop");
const IC_E='<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M14 6l4 4"/>';
function editar(b){const i=+b.dataset.ed,e=EN[i],cam=/^solicit/i.test(e.cambio||"")?"Solicitó cambio":/entregado/i.test(e.cambio||"")?"Cambio entregado":"No ha solicitado";
 pop.innerHTML=`<h4>${esc(e.nombre)}</h4><p class="mu">${esc(e.equipo||"")}</p>
  <label class="et">Cambio<select class="campo" id="e-cam">${["No ha solicitado","Solicitó cambio","Cambio entregado"].map(o=>`<option${o===cam?" selected":""}>${o}</option>`).join("")}</select></label>
  <label class="et">Situación<textarea id="e-sit" maxlength="300">${esc(e.situacion||"")}</textarea></label>
  <label class="et">Retroalimentación<input class="campo" id="e-ret" maxlength="300" value="${esc(e.retro||"")}"></label>
  <div class="acc"><button class="btn pri" id="env">Guardar</button><button class="btn" id="can">Cancelar</button></div><p class="res" id="res" role="status"></p>`;
 pop.hidden=false;const b2=b.getBoundingClientRect();
 pop.style.left=Math.max(8,Math.min(innerWidth-pop.offsetWidth-8,b2.right-pop.offsetWidth))+"px";
 pop.style.top=(b2.bottom+pop.offsetHeight+8>innerHeight?Math.max(8,b2.top-pop.offsetHeight-8):b2.bottom+8)+"px";
 const res=(t,ok)=>{$("res").textContent=t;$("res").className="res "+(ok?"ok":"mal")};
 $("e-sit").focus();$("can").onclick=()=>pop.hidden=true;
 $("env").onclick=async()=>{$("env").disabled=true;res("Guardando…",true);
  try{const q=await fetch("panel/entrega",{method:"POST",headers:{"Content-Type":"application/json","X-Panel":"1"},
    body:JSON.stringify({i,nombre:e.nombre,cambio:$("e-cam").value,situacion:$("e-sit").value,retro:$("e-ret").value})});
   const j=await q.json().catch(()=>({}));
   if(q.ok){Object.assign(e,j.entrega);res("✓ Guardado",true);setTimeout(()=>{pop.hidden=true;listas()},700)}
   else{res(j.error||"No se pudo guardar",false);$("env").disabled=false}}
  catch(x){res("Sin conexión con el servidor",false);$("env").disabled=false}}}
function contactar(b){const r=KS[b.dataset.k],tg=b.dataset.c==="tg",sal=`Hola ${(r.cliente||"").split(" ")[0]}, te escribimos del equipo de Sentinel Guard. `;
 pop.innerHTML=tg?`<h4>Telegram a ${esc(r.cliente)}</h4><p class="mu">Lo envía el bot de Sentinel; la respuesta le llega al bot.</p>
  <textarea id="txt" maxlength="1500">${esc(sal)}</textarea><div class="acc"><button class="btn pri" id="env">Enviar</button><button class="btn" id="can">Cancelar</button></div><p class="res" id="res" role="status"></p>`
 :`<h4>Correo a ${esc(r.cliente)}</h4><p class="mu">${esc(r.email)}</p><div class="acc">
  <a class="btn pri" target="_blank" rel="noopener" href="https://mail.google.com/mail/?view=cm&to=${encodeURIComponent(r.email)}&su=${encodeURIComponent("Tu alarma Sentinel")}&body=${encodeURIComponent(sal)}">Abrir en Gmail</a>
  <button class="btn" id="cop">Copiar correo</button><a class="btn" href="mailto:${esc(r.email)}?subject=${encodeURIComponent("Tu alarma Sentinel")}">App de correo</a></div><p class="res" id="res" role="status"></p>`;
 pop.hidden=false;const b2=b.getBoundingClientRect();
 pop.style.left=Math.max(8,Math.min(innerWidth-pop.offsetWidth-8,b2.right-pop.offsetWidth))+"px";
 pop.style.top=(b2.bottom+pop.offsetHeight+8>innerHeight?Math.max(8,b2.top-pop.offsetHeight-8):b2.bottom+8)+"px";
 const res=(t,ok)=>{$("res").textContent=t;$("res").className="res "+(ok?"ok":"mal")};
 if(tg){$("txt").focus();$("can").onclick=()=>pop.hidden=true;
  $("env").onclick=async()=>{const t=$("txt").value.trim();if(!t)return;$("env").disabled=true;res("Enviando…",true);
   try{const q=await fetch("panel/mensaje",{method:"POST",headers:{"Content-Type":"application/json","X-Panel":"1"},body:JSON.stringify({telegram:r.telegram,texto:t})});
    const j=await q.json().catch(()=>({}));if(q.ok){res("✓ Enviado",true);setTimeout(()=>pop.hidden=true,1200)}else{res(j.error||"No se pudo enviar",false);$("env").disabled=false}}
   catch(e){res("Sin conexión con el servidor",false);$("env").disabled=false}}}
 else $("cop").onclick=()=>navigator.clipboard.writeText(r.email).then(()=>res("✓ Copiado",true),()=>res("No se pudo copiar",false))}

const tira=r=>`<span class="tira" aria-hidden="true">${r.pulso.map((n,i)=>{const off=29-i<r.off;
 return `<i class="${n?"c"+Math.min(3,n):off?"off":sinReg(i)?"sr":""}" data-tip="${esc(dia(i)+" · "+(n?pl(n,"armado","armados"):off?"sin conexión":sinReg(i)?"sin registro":"no armó"))}"></i>`}).join("")}</span>`;
const barras=(p,alto)=>{const m=Math.max(1,...p);return `<div class="bars" style="height:${alto}px">${p.map((n,i)=>
 `<i class="${sinReg(i)?"sr":""}" style="--h:${n?Math.max(6,Math.round(n/m*100)):0}%" data-tip="${esc(dia(i)+" · "+(sinReg(i)?"sin registro":n?pl(n,"armado","armados"):"no armó"))}"></i>`).join("")}</div>
 <div class="eje"><span>${dia(0)}</span><span>${dia(15)}</span><span>hoy</span></div>`};
const anillo=(p,g)=>{const L=2*Math.PI*70;return `<div class="anillo"><svg viewBox="0 0 160 160" aria-hidden="true">
 <circle cx="80" cy="80" r="70" stroke="#2a2725"/>${p?`<circle cx="80" cy="80" r="70" stroke="url(#${g})" stroke-dasharray="${L*p/100} ${L}"/>`:""}</svg>
 <div class="cen"><b class="num">${p}&nbsp;%</b></div></div>`};
function area(p,tip){const W=600,H=200,m=Math.max(1,...p),x=i=>(i*W/29).toFixed(1),y=n=>(H-n/m*(H-12)).toFixed(1);
 let d=`M0 ${y(p[0])}`;for(let i=1;i<30;i++){const c=((+x(i-1)+ +x(i))/2).toFixed(1);d+=`C${c} ${y(p[i-1])} ${c} ${y(p[i])} ${x(i)} ${y(p[i])}`}
 const yy=[0,Math.round(m/2),m].filter((v,i,a)=>a.indexOf(v)===i);
 return `<div class="area"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">
 ${yy.map(v=>`<path d="M0 ${y(v)}H${W}" stroke="#5c5650" stroke-dasharray="4 4" vector-effect="non-scaling-stroke" opacity=".6"/>`).join("")}
 <path d="${d}V${H}H0Z" fill="url(#g-ar)"/><path d="${d}" fill="none" stroke="#ff8c2b" stroke-width="3" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>
 ${yy.map(v=>`<span class="yy num" style="top:${y(v)/H*100}%">${v}</span>`).join("")}
 <div class="cols">${p.map((n,i)=>`<i class="${sinReg(i)?"sr":""}" data-tip="${esc(dia(i)+" · "+(sinReg(i)?"sin registro":tip(n,i)))}"></i>`).join("")}</div></div>
 <div class="eje"><span>${dia(0)}</span><span>${dia(7)}</span><span>${dia(15)}</span><span>${dia(22)}</span><span>hoy</span></div>`}

// Lo que no cambia con la navegación: se pinta una vez.
function fijo(){
 const E=["activo","riesgo","dormido","sin_conexion"],T=C.length,con=T-cuenta("sin_conexion");
 const F=Array.from({length:30},(_,i)=>suma(C.map(r=>r.pulso[i]))),Q=Array.from({length:30},(_,i)=>C.filter(r=>r.pulso[i]).length);
 const sem=suma(F.slice(23)),ant=suma(F.slice(16,23));
 const fu={};C.forEach(r=>Object.entries(r.fuentes_30d||{}).forEach(([k,n])=>fu[k]=(fu[k]||0)+n));
 const fus=Object.entries(fu).sort((a,b)=>b[1]-a[1]).map(([k,n])=>[FU[k]||k,n]),tf=suma(fus.map(f=>f[1])),mf=Math.max(1,...fus.map(f=>f[1]));
 const sl=[["Hoy o ayer",r=>r.sil!=null&&r.sil<=1],["2 a 7 días",r=>r.sil>1&&r.sil<=7],["8 a 30 días",r=>r.sil>7&&r.sil<=30],
  ["Más de 30",r=>r.sil>30||r.sil==null]].map(([t,f])=>[t,C.filter(f).length]);
 $("f2").innerHTML=`
 <div class="tj hola"><div><div class="cap">Hola, __USUARIO__</div><h2 id="h-tit"></h2><p class="mu" id="h-sub" hidden></p></div>
  <a class="btn pri" href="#llamar">Ir a la cola →</a>
  <div class="pie"><div class="reparto" role="img" aria-label="${E.map(e=>`${NOMS[e]}: ${cuenta(e)}`).join(", ")}">${E.filter(cuenta).map(e=>`<i class="${e}" style="flex:${cuenta(e)}" data-tip="${NOMS[e]}: ${cuenta(e)}"></i>`).join("")}</div>
  <div class="leyenda">${E.map(e=>`<a href="#centrales" data-f="${e}"><span class="est ${e}"></span><b class="num">${cuenta(e)}</b>${NOMS[e]}</a>`).join("")}</div></div></div>
 <div class="tj med">${anillo(pct(cuenta("activo"),T),"g-ok")}<div class="dat"><h3>Flota activa</h3><div class="cap">Armaron en 7 días</div>
  <p><b class="num">${cuenta("activo")}</b> activas · <b class="num">${cuenta("riesgo")+cuenta("dormido")}</b> sin usar</p></div></div>
 <div class="tj med">${anillo(pct(con,T),"g-az")}<div class="dat"><h3>Conectadas</h3><div class="cap">Reportaron en 24&nbsp;h</div>
  <p><b class="num">${con}</b> en línea · <b class="num">${T-con}</b> sin conexión</p></div></div>`;
 $("f3").innerHTML=`
 <div class="tj"><h3>Armados de la flota</h3>
  <div class="sub"><span class="num" style="color:#fff;font-weight:700">${suma(F)}</span> en 30 días · ${sem} esta semana${ant&&!sinReg(16)?` <b class="num" style="${sem<ant?"color:var(--tx2)":""}">(${sem>=ant?"+":"−"}${Math.abs(pct(sem-ant,ant))}&nbsp;%)</b> contra la anterior`:""}</div>
  ${area(F,(n,i)=>`${pl(n,"armado","armados")} en ${pl(Q[i],"central","centrales")}`)}</div>
 <div class="tj"><h3>Por dónde arman</h3>
  <div class="sub">${fus.length?`<b>${pct(fus[0][1],tf)}&nbsp;%</b> por ${esc(fus[0][0].toLowerCase())}`:"Aún no hay datos"}</div>
  <div class="panel">${fus.length?`<div class="vb">${fus.map(([t,n])=>`<div data-tip="${esc(t)}: ${pl(n,"armado","armados")}"><b class="num">${n}</b><i style="height:${Math.max(6,n/mf*76)}%"></i></div>`).join("")}</div>
   <div class="vbl">${fus.map(([t])=>`<span>${esc(t)}</span>`).join("")}</div>`:'<div class="vacio">Sin armados registrados.</div>'}</div>
  <div class="minis" role="group" aria-label="Cuánto llevan sin armar">${sl.map(([t,n])=>`<div><div class="cap">${t}</div><b class="num">${n}</b><div class="prog"><u style="width:${pct(n,T)}%"></u></div></div>`).join("")}</div></div>`;
 const g=[["","Día sin armar"],["c1","1 armado"],["c2","2"],["c3","3 o más"],["off","Central sin conexión"]].concat(JOVEN?[["sr","Antes del registro"]]:[])
  .map(([c,t])=>`<span><span class="tira"><i class="${c}"></i></span>${t}</span>`).join("");
 document.querySelectorAll(".glosa").forEach(el=>el.innerHTML=g);
 document.querySelectorAll(".th.tabla").forEach(el=>el.innerHTML=`<span>Cliente · central</span>
  <span class="ejet"><span>${dia(0)}</span><span>ARMADOS POR DÍA</span><span>hoy</span></span><span>Sin armar</span><span>Por qué llamar</span><span>Contacto</span>`);
 document.querySelectorAll(".ord").forEach(el=>el.innerHTML='<option value="p">Orden: prioridad</option><option value="sil">Más tiempo sin armar</option><option value="alarmas_30d">Más alarmas</option><option value="cliente">Cliente A–Z</option>');
 if(JOVEN)$("nota").innerHTML=`<p class="nota">Registro desde el ${REG?fecha(REG):"día de hoy"}: hasta cumplir 30 días, «no arma» aún no cuenta para la cola.</p>`;
 $("yo").textContent="__USUARIO__";
 $("act").textContent="Datos de las "+new Date(AHORA*1000).toLocaleTimeString("es-MX",{hour:"2-digit",minute:"2-digit"});
 $("n-en").textContent=`${pl(EN.length,"entrega","entregas")} · ${EN.filter(e=>e.uid).length} con cuenta en la app`;
}

// Navegación por hash: #vista o #vista/MAC (la ficha). Un #MAC a secas abre esa central.
let vista="resumen",sel=null,filtro="todos",filtroCu="todas",orden="p";
function ruta(){let [v,m]=decodeURIComponent(location.hash.slice(1)).split("/");
 if(!VISTAS[v]){m=v;v=PORMAC[m]?"centrales":"resumen"}
 vista=v;sel=PORMAC[m]?m:null;pinta()}
const ir=h=>{if(location.hash===h)ruta();else location.hash=h};

function kpis(){
 const n=pendientes().length,T=C.length,ac=cuenta("activo"),al=suma(C.map(r=>r.alarmas_30d)),fa=suma(C.map(r=>r.falsas_30d));
 const k=(t,v,x,cls,d)=>`<div class="tj kpi"><div><div class="cap">${t}</div><div class="v num">${v}<small class="${cls}">${x}</small></div></div><div class="cuad">${ico(d)}</div></div>`;
 $("kpis").innerHTML=
  k("Centrales activas",ac,`${pct(ac,T)}&nbsp;% de ${T}`,"ok",'<path d="M12 3l8 3v6c0 4.500-3.200 8-8 9-4.800-1-8-4.500-8-9V6z"/><path d="M9 12l2 2 4-4"/>')+
  k("Por llamar",n,n?"pendientes":"al día",n?"mal":"ok",'<path d="M5 4h4l2 5-2.500 1.500a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"/>')+
  k("Alarmas en 30 días",al,`en ${pl(C.filter(r=>r.alarmas_30d).length,"central","centrales")}`,"",'<path d="M6 16v-5a6 6 0 1 1 12 0v5l2 2H4zM10 21h4"/>')+
  k("Falsas alarmas",fa,al?`${pct(fa,al)}&nbsp;% del total`:"sin alarmas","",'<circle cx="12" cy="12" r="9"/><path d="M6 6l12 12"/>');
 $("nav-n").textContent=n;$("nav-n").hidden=!n;
 const ya=C.filter(r=>r.R.length&&hecho(r)).length;
 $("h-tit").textContent=n?`${n} ${n===1?"cliente espera":"clientes esperan"} tu llamada`:T?"Nadie espera tu llamada":"Todavía no hay centrales";
 $("h-sub").textContent=ya?`✓ ${ya} ${ya===1?"contactado":"contactados"} esta semana`:"";$("h-sub").hidden=!ya;
 $("s-cola").innerHTML=`${pl(n,"pendiente","pendientes")}${ya?` · <b>✓ ${ya}</b> ${ya===1?"contactado":"contactados"} esta semana`:""}`;
 $("ver-cola").textContent=`Ver todos (${n}) →`;
}
const ordenar=F=>{const o=orden,v=r=>o==="cliente"?r.cliente.toLowerCase():o==="sil"?-(r.sil??(JOVEN?-1:999)):o==="p"?-(r.p-(hecho(r)?1000:0)):-r[o];
 return F.sort((a,b)=>{const x=v(a),y=v(b);return x<y?-1:x>y?1:0})};
const filas=(F,vacio)=>F.map(r=>`<div class="fila${r.mac===sel?" sel":""}${hecho(r)?" hecho":""}">
  <span class="quien"><span class="est ${r.estado}" title="${NOM[r.estado]}"></span><a href="#${vista}/${encodeURIComponent(r.mac)}"><b>${esc(r.cliente)}</b><small>${esc(r.nombre)} · ${NOM[r.estado].toLowerCase()}</small></a></span>
  ${tira(r)}
  <span class="sil num">${r.sil==null?"<b>—</b><small>sin registro</small>":`<b>${r.sil<1?"Hoy":r.sil+"&nbsp;d"}</b><div class="prog"><u style="width:${Math.min(100,r.sil/30*100)}%;background:${r.sil>7?"#fff":"var(--acento)"}"></u></div>`}</span>
  <span class="raz">${r.R.length?`<span class="mot${r.R[0].u&&!hecho(r)?" urg":""}">${esc(r.R[0].t)}${r.R.length>1?`<span class="mas" data-tip="${esc(r.R.slice(1).map(x=>x.t).join(" · "))}">+${r.R.length-1}</span>`:""}</span>${hecho(r)?`<small>✓ Contactado el ${fecha(HECHOS[r.mac])}</small>`:""}`
   :`<span class="mu">Nada pendiente</span>`}</span>
  <span class="cto">${contacto(r)}</span></div>`).join("")||`<div class="vacio">${vacio}</div>`;
function listas(){
 const q=$("q").value.toLowerCase(),ok=r=>!q||[r.cliente,r.email,r.nombre,r.mac].join(" ").toLowerCase().includes(q);
 const nada=q?"Nada coincide con la búsqueda.":"Nadie en esta lista.";
 document.querySelectorAll(".ord").forEach(el=>el.value=orden);
 if(vista==="resumen"){const o=orden;orden="p";$("l-top").innerHTML=filas(ordenar(pendientes()).slice(0,5),"Cola vacía: nadie espera tu llamada.");orden=o}
 if(vista==="llamar")$("l-llamar").innerHTML=filas(ordenar(C.filter(r=>r.R.length&&ok(r))),q?nada:"Cola vacía: nadie espera tu llamada.");
 if(vista==="centrales"){
  $("tabs").innerHTML=[["todos","Todas",C.length],...["activo","riesgo","dormido","sin_conexion"].map(e=>[e,NOMS[e],cuenta(e)]),["sin_dueno","Sin dueño",SD.length]]
   .map(([k,t,n])=>`<button class="tab" data-f="${k}" aria-pressed="${filtro===k}"${k==="sin_dueno"?' data-tip="Nadie la ha reclamado en la app, o es un registro roto (MAC cortada)"':""}>${t}<span class="n num">${n}</span></button>`).join("");
  $("l-centrales").innerHTML=filas(ordenar(filtro==="sin_dueno"?SD.filter(ok):C.filter(r=>(filtro==="todos"||r.estado===filtro)&&ok(r))),nada)}
 if(vista==="cuentas"){
  const okc=c=>!q||[c.cliente,c.email,...c.centrales.map(x=>PORMAC[x.mac].nombre+" "+x.mac)].join(" ").toLowerCase().includes(q);
  const F={todas:()=>true,con:c=>c.centrales.length,sin:c=>!c.centrales.length};
  $("tabs-cu").innerHTML=[["todas","Todas"],["con","Con central"],["sin","Sin central"]]
   .map(([k,t])=>`<button class="tab" data-fc="${k}" aria-pressed="${filtroCu===k}">${t}<span class="n num">${CU.filter(F[k]).length}</span></button>`).join("");
  $("l-cuentas").innerHTML=CU.filter(c=>F[filtroCu](c)&&okc(c)).sort((a,b)=>b.centrales.length-a.centrales.length||a.cliente.localeCompare(b.cliente)).map(c=>`<div class="fila">
   <span class="quien"><span><b>${esc(c.cliente)}</b><small>${esc(c.email||"sin correo")}</small></span></span>
   <span class="chips">${c.centrales.map(x=>{const r=PORMAC[x.mac];return `<a class="chip" href="#centrales/${encodeURIComponent(x.mac)}"><span class="est ${r.estado}" title="${NOM[r.estado]}"></span>${esc(r.nombre)}${x.rol==="familia"?"<i>familiar</i>":""}</a>`}).join("")||'<span class="mu">Sin central</span>'}</span>
   <span>${c.alta?fecha(c.alta):"—"}</span><span>${hace(c.app)}</span><span class="cto">${contacto(c)}</span></div>`).join("")||`<div class="vacio">${nada}</div>`}
 if(vista==="encuestas"){
  const porUid=Object.fromEntries(CU.map(c=>[c.uid,c])),E=EC.filter(e=>!q||[e.comentario,(porUid[e.uid]||{}).cliente,(porUid[e.uid]||{}).email].join(" ").toLowerCase().includes(q));
  // Ultima respuesta de cada cuenta: el promedio no lo inflan los que contestan mas veces.
  const ult=Object.values(Object.fromEntries([...EC].reverse().map(e=>[e.uid,e]))),n=[0,0,0,0,0,0];ult.forEach(e=>n[e.estrellas]++);
  const prom=ult.length?(ult.reduce((a,e)=>a+e.estrellas,0)/ult.length).toFixed(1):"—",mx=Math.max(1,...n);
  $("n-ec").textContent=`${prom} ★ · ${pl(ult.length,"cliente","clientes")}`;
  $("barras").innerHTML=[5,4,3,2,1].map(k=>`<div class="bar"><span class="est5">${"★".repeat(k)}<i>${"★".repeat(5-k)}</i></span><span class="pista"><b style="width:${n[k]/mx*100}%"></b></span><span class="num">${n[k]}</span></div>`).join("");
  $("l-encuestas").innerHTML=E.map(e=>{const c=porUid[e.uid]||{cliente:e.uid,centrales:[]};return `<div class="fila${e.estrellas<=2?" mala":""}">
   <span class="quien"><span><b>${esc(c.cliente)}</b><small>${esc(c.email||"")}</small></span></span>
   <span class="est5">${"★".repeat(e.estrellas)}<i>${"★".repeat(5-e.estrellas)}</i></span>
   <span>${esc(e.comentario)||'<span class="mu">Sin comentario</span>'}</span>
   <span>${fecha(e.ts)}<small>${esc(e.plataforma)} ${esc(e.version)}</small></span>
   <span class="cto">${c.uid?contacto(c):""}</span></div>`}).join("")||`<div class="vacio">${q?nada:"Todavía no hay respuestas."}</div>`}
 if(vista==="entregas"){
  const oke=e=>!q||Object.values(e).join(" ").toLowerCase().includes(q),porUid=Object.fromEntries(CU.map(c=>[c.uid,c]));
  $("l-entregas").innerHTML=EN.filter(oke).map(e=>{const c=porUid[e.uid];return `<div class="fila">
   <span class="quien"><span><b>${esc(e.nombre)}</b><small>${esc(e.siglas||"")}</small></span></span>
   <span>${esc(e.equipo||"—")}<small>${e.cuantos?pl(e.cuantos,"equipo","equipos"):""}</small></span>
   <span>${/^solicit/i.test(e.cambio||"")?'<span class="mot urg">Pidió cambio</span>':/entregado/i.test(e.cambio||"")?'<span class="mot ok">Cambiado</span>':'<span class="mu">No</span>'}</span>
   <span class="sit"><span>${esc(e.situacion||"—")}${e.retro?`<small>Retro: ${esc(e.retro)}</small>`:""}${e.editado?`<small>Editó ${esc(e.editado.por)} · ${fecha(e.editado.ts)}</small>`:""}</span>
    <button class="ct" data-ed="${EN.indexOf(e)}" aria-label="Editar entrega de ${esc(e.nombre)}" data-tip="Editar">${ico(IC_E)}</button></span>
   <span>${c?`<a class="chip" href="#cuentas" data-q="${esc(c.email||c.cliente)}">${esc(c.cliente)} · ${pl(c.centrales.length,"central","centrales")}</a>`:'<span class="mu">Sin cuenta</span>'}</span></div>`}).join("")
   ||`<div class="vacio">${q?nada:"Falta cargar entregas.json en el servidor."}</div>`}}

function ficha(){
 const r=PORMAC[sel],el=$("ficha");
 const fus=Object.entries(r.fuentes_30d||{}).sort((a,b)=>b[1]-a[1]).map(([k,n])=>[FU[k]||k,n]),mf=Math.max(1,...fus.map(f=>f[1]));
 const w=r.rssi==null?0:r.rssi>-60?4:r.rssi>-70?3:r.rssi>=-80?2:1,h=hecho(r);
 const dato=(t,v,x)=>`<div><dt>${t}</dt><dd>${v}${x?`<small>${x}</small>`:""}</dd></div>`;
 el.innerHTML=`<button class="x" id="cerrar" aria-label="Cerrar ficha">${ico('<path d="M6 6l12 12M18 6L6 18"/>')}</button>
 <div class="estl"><span class="est ${r.estado}"></span>${NOM[r.estado]} · ${r.armada?"armada ahora":"desarmada"}</div>
 <h2>${esc(r.cliente)}</h2><small>${esc(r.nombre)}${r.nombre!==r.mac?" · "+esc(r.mac):""}${r.alta?" · cliente desde "+fecha(r.alta):""}</small>
 <div class="acc">${r.email?`<button class="btn pri" data-c="correo" data-k="${KS.push(r)-1}">${ico(IC_M)}Correo</button>`:""}
  ${r.telegram?`<button class="btn${r.email?"":" pri"}" data-c="tg" data-k="${KS.push(r)-1}">${ico(IC_T)}Telegram</button>`:""}
  <button class="btn" id="marca" aria-pressed="${h}">${h?"✓ Contactado":"Marcar contactado"}</button></div>
 <small style="display:block;margin-top:8px">${r.email?esc(r.email):r.telegram?"":"Sin correo ni Telegram registrados."}</small>
 <section><h3>Por qué llamar</h3>${r.R.length?`<ul class="razs">${r.R.map(x=>`<li class="${x.u?"urg":""}">${esc(x.t)}</li>`).join("")}</ul>`:'<p class="mu" style="margin-top:8px">Nada pendiente. Usa la alarma con normalidad.</p>'}</section>
 <section><h3>Armados · 30 días</h3>
  <div class="cifra num">${r.armados_30d}<small>${r.armados_7d} esta semana · último: ${hace(r.ult_armado).toLowerCase()}</small></div>
  ${r.armados_30d?barras(r.pulso,48):""}
  ${fus.length?`<div class="hb">${fus.map(([t,n])=>`<div><span>${esc(t)}</span><div class="prog"><u style="width:${n/mf*100}%"></u></div><b class="num">${n}</b></div>`).join("")}</div>`:""}</section>
 <section><h3>Señales</h3><dl class="datos">
  ${dato("Última conexión",hace(r.visto),r.visto?fecha(r.visto):"")}
  ${dato("WiFi",r.rssi==null?"Sin dato":`<span class="wifi" aria-hidden="true">${[1,2,3,4].map(i=>`<i class="${i<=w?"on":""}"></i>`).join("")}</span>${esc(r.rssi)}&nbsp;dBm`,r.caidas_30d?pl(r.caidas_30d,"caída","caídas")+(r.min_fuera_30d?` · ${r.min_fuera_30d}&nbsp;min fuera`:""):"sin caídas en 30 días")}
  ${dato("Abrió la app",hace(r.app),r.app?fecha(r.app):"")}
  ${dato("Alarmas",r.alarmas_30d,r.falsas_30d?pl(r.falsas_30d,"probable falsa","probables falsas"):r.ult_alarma?"última: "+hace(r.ult_alarma).toLowerCase():"")}
  ${dato("Sensores",r.sensores)}
  ${dato("Familia",r.familia?pl(r.familia,"familiar","familiares"):"Solo el dueño",r.horario?"con horario programado":"sin horario")}
 </dl></section>`;
 $("marca").onclick=()=>{if(h)delete HECHOS[r.mac];else HECHOS[r.mac]=Math.floor(Date.now()/1000);
  try{localStorage.setItem(LS,JSON.stringify(HECHOS))}catch(e){}pinta();$("marca").focus()};
 $("cerrar").onclick=cerrar;
 if(!document.body.classList.contains("abierta")){document.body.classList.add("abierta");$("cerrar").focus()}}
const cerrar=()=>ir("#"+vista);

function pinta(){
 for(const k in VISTAS)$("v-"+k).hidden=k!==vista;
 document.querySelectorAll("#nav a").forEach(a=>a.getAttribute("href")==="#"+vista?a.setAttribute("aria-current","page"):a.removeAttribute("aria-current"));
 $("miga").textContent=VISTAS[vista][0];$("tit").textContent=VISTAS[vista][1];document.title=VISTAS[vista][0]+" · Sentinel Guard";
 kpis();listas();
 if(sel)ficha();else document.body.classList.remove("abierta")}

addEventListener("hashchange",ruta);
document.addEventListener("click",e=>{
 const c=e.target.closest("[data-c]");if(c){contactar(c);return}
 const ed=e.target.closest("[data-ed]");if(ed){editar(ed);return}
 if(!pop.hidden&&!e.target.closest("#pop"))pop.hidden=true;
 const f=e.target.closest("[data-f]");if(f){filtro=f.dataset.f;if(f.tagName==="BUTTON")listas()}
 const fc=e.target.closest("[data-fc]");if(fc){filtroCu=fc.dataset.fc;listas()}
 const dq=e.target.closest("[data-q]");if(dq){$("q").value=dq.dataset.q;busca.classList.add("abierto");filtroCu="todas"}
 const fila=e.target.closest(".fila");
 if(fila&&!e.target.closest("a,button")){const a=fila.querySelector(".quien a");if(a)ir(a.getAttribute("href"))}});
document.addEventListener("change",e=>{if(e.target.classList.contains("ord")){orden=e.target.value;listas()}});
$("velo").onclick=cerrar;
$("q").oninput=()=>{if(vista!=="resumen")listas();else if($("q").value){filtro="todos";ir("#centrales")}};
addEventListener("keydown",e=>{
 if(e.key==="Escape"){if(!pop.hidden){pop.hidden=true;return}if(document.activeElement===$("q")){$("q").blur();return}if(sel)cerrar()}
 if(e.key==="/"&&!/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)){e.preventDefault();abreBusca()}});
const busca=$("buscar"),abreBusca=()=>{busca.classList.add("abierto");$("q").focus()};
$("lupa").onclick=abreBusca;$("q").onfocus=()=>busca.classList.add("abierto");
$("q").onblur=()=>{if(!$("q").value)busca.classList.remove("abierto")};
// Menú plegable: se recuerda; en pantallas angostas arranca plegado.
const LM="sentinel-panel-mini";let mini=localStorage.getItem(LM);
document.body.classList.toggle("mini",mini==null?innerWidth<1440:mini==="1");
$("pliega").onclick=()=>{const m=document.body.classList.toggle("mini");try{localStorage.setItem(LM,m?"1":"0")}catch(e){}
 $("pliega").setAttribute("aria-label",m?"Desplegar menú":"Plegar menú")};
document.querySelectorAll("#nav a").forEach(a=>a.dataset.tipMini=a.textContent.trim().replace(/\d+$/,""));
const tip=$("tip");
document.addEventListener("mouseover",e=>{const t=e.target.closest&&(e.target.closest("[data-tip]")||(document.body.classList.contains("mini")&&e.target.closest("[data-tip-mini]")));if(!t){tip.hidden=true;return}
 tip.textContent=t.dataset.tip||t.dataset.tipMini;tip.hidden=false;const b=t.getBoundingClientRect();
 tip.style.left=Math.min(innerWidth-tip.offsetWidth-8,Math.max(8,b.left+b.width/2-tip.offsetWidth/2))+"px";
 tip.style.top=Math.max(4,b.top-tip.offsetHeight-8)+"px"});
fijo();ruta();
</script></body></html>"""
