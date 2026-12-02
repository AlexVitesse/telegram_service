"""Excel de entregas de Pedro -> entregas.json para el panel (/panel, vista Entregas).

Uso: python entregas_desde_excel.py "entrga de 2v SG.xlsx" [entregas.json]
Lee, en la hoja «Control de equipos», la primera tabla con encabezado «Siglas | Nombre | solicitud de cambio | que modulos tienen | ...».
El JSON lleva nombres de clientes: va fuera de git; subirlo al VPS con scp.
OJO: desde el 2-dic el equipo edita cambio/situacion/retro en el panel (se guardan en este mismo JSON).
Volver a convertir el Excel y subirlo PISA esas ediciones: bajar antes el JSON del VPS si hay que conservarlas.
"""
import json
import sys

import openpyxl


def leer(ruta: str) -> list:
    out, cols = [], None
    hojas = openpyxl.load_workbook(ruta, data_only=True).worksheets
    # La hoja «Control de equipos»; las otras son respuestas del formulario o la tabla repetida.
    hoja = next(h for h in hojas if "control" in h.title.lower())
    for fila in hoja.iter_rows(values_only=True):
        celdas = [str(c).strip() if c is not None else "" for c in fila]
        if "Siglas" in celdas:
            if cols:  # segunda tabla (la de «que modulos requiere»): se ignora
                break
            cols = {c.lower(): i for i, c in enumerate(celdas) if c}
            continue
        if not cols or not celdas[cols["nombre"]]:
            continue
        dato = lambda clave: celdas[cols[clave]] if clave in cols else ""
        if not dato("siglas"):  # fila de producto (KIT 6 ...) al pie de la tabla
            continue
        cuantos = dato("cuantos entregados")
        out.append({
            "siglas": dato("siglas") if dato("siglas") not in ("lugares", "-") else "",
            "nombre": dato("nombre"),
            "cambio": dato("solicitud de cambio"),
            "equipo": dato("que modulos tienen"),
            "cuantos": int(float(cuantos)) if cuantos.replace(".", "", 1).isdigit() else None,
            "situacion": dato("actulmente"),
            "retro": dato("retroalimentacion"),
        })
    return out


if __name__ == "__main__":
    datos = leer(sys.argv[1])
    destino = sys.argv[2] if len(sys.argv) > 2 else "entregas.json"
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    print(f"{len(datos)} entregas -> {destino}")
