"""TiempoSirena (17-dic): validacion y que _avisar_tiempo_fuera_de_rango siga
siendo estatico (la auditoria de Codex reprodujo un TypeError al moverlo)."""
from firebase_manager import FirebaseManager as F
from mqtt_handler import COMANDOS_CONFIG
from mqtt_protocol import Command

m = F._minutos_sirena
assert m(30) == 30 and m(0) == 0 and m(240) == 240 and m(30.0) == 30
assert m(0.5) is None and m(241) is None and m(-1) is None
assert m(True) is None and m("5") is None and m(None) is None
F._avisar_tiempo_fuera_de_rango("AA_BB", 60)   # no debe lanzar TypeError
assert Command.SET_SIREN_TIME.value in COMANDOS_CONFIG   # no caduca a las 24 h
print("test_tiempo_sirena: OK")
