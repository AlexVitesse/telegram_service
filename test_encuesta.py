#!/usr/bin/env python3
"""Encuesta de satisfaccion (#363): POST /encuesta -> uso.db y aviso con <=2 estrellas.

    python test_encuesta.py
"""
import asyncio
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import uso
from config import config
from test_api_server import con_api, pedir


def main():
    uso.RUTA = os.path.join(tempfile.mkdtemp(), "uso.db")
    config.telegram.admin_chat_id = "999"
    fb = SimpleNamespace(db=SimpleNamespace(reference=lambda ruta: SimpleNamespace(
        get=lambda: {"userName": "Ana_Pérez"})))
    enviado = AsyncMock()

    async def p(url, api):
        api._bot.send_message = enviado
        r = lambda cuerpo, token="bueno": pedir(url, token=token, cuerpo=cuerpo, ruta="/encuesta")
        assert (await r({"estrellas": 5}, token=None))[0] == 401
        for malo in ({"estrellas": 0}, {"estrellas": 6}, {"estrellas": "5"}, {"estrellas": True}, {}):
            assert (await r(malo))[0] == 400, malo
        assert await r({"estrellas": 2, "comentario": "suena sola", "version": "8.2.2",
                        "plataforma": "android"}) == (200, {"ok": True})
        assert (await r({"estrellas": 1}))[0] == 200  # doble toque: no cuenta ni avisa otra vez
    asyncio.run(con_api(fb, "u1", p))

    e = uso.encuestas()
    assert len(e) == 1 and e[0]["estrellas"] == 2 and e[0]["comentario"] == "suena sola", e
    assert enviado.await_count == 1, enviado.await_args_list
    chat, texto = enviado.await_args.args[:2]
    assert chat == "999" and "Ana\\_Pérez" in texto and "suena sola" in texto, texto
    print("test_encuesta OK")


if __name__ == "__main__":
    main()
