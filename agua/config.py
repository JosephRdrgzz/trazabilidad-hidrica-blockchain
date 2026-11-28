"""Archivos de configuración: génesis (quién está autorizado) y red (IP y puertos).

Lo único que comparten las tres computadoras es:
  config/genesis.json  llaves PÚBLICAS autorizadas y parámetros de la cadena
  config/red.json      IP y puerto de cada nodo
No hay base de datos ni servicios externos.
"""

import json
import os
import re
from pathlib import Path

from . import cripto

ROLES = ("nodo", "autoridad", "auditor", "sensor_valvula", "sensor_caudal",
         "sensor_sabotaje", "sensor_energia")


def es_concesion(texto):
    """Identificador de concesión: mayúsculas, dígitos y guiones (p. ej. CONC-001)."""
    return isinstance(texto, str) and re.match(r"[A-Z0-9-]{1,32}\Z", texto) is not None


def cargar_json(ruta):
    """Lee un archivo JSON. ValueError si no es JSON válido."""
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (RecursionError, UnicodeDecodeError):
        raise ValueError(f"{ruta} no es JSON válido") from None


def guardar_json(ruta, objeto):
    """Escribe a un archivo temporal y lo renombra: nunca queda a medias."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(objeto, indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    os.replace(temporal, ruta)


def crear_contexto(genesis):
    """Revisa el génesis y arma el diccionario que usan todas las reglas.

    contexto = {genesis, id_red, objetivo, autorizados{publica: ficha}, ...}
    """
    try:
        bits = genesis["bits_dificultad"]
        intervalo = genesis["intervalo_heartbeat"]
        maximo = genesis["max_tx_bloque"]
        lista = genesis["autorizados"]
        vigencia = genesis["vigencia_tx"]
        if type(vigencia) is not int or vigencia < 60:
            raise ValueError("vigencia_tx inválida (mínimo 60 segundos)")
        if type(bits) is not int or not 1 <= bits <= 40:
            raise ValueError("bits_dificultad debe estar entre 1 y 40")
        if type(intervalo) is not int or intervalo < 1:
            raise ValueError("intervalo_heartbeat inválido")
        if type(maximo) is not int or not 1 <= maximo <= 1000:
            raise ValueError("max_tx_bloque inválido")
        if not isinstance(genesis["red"], str) or type(genesis["creado"]) is not int:
            raise ValueError("red o fecha de creación inválidas")
        autorizados = {}
        for ficha in lista:
            if not isinstance(ficha.get("nombre"), str) or not ficha["nombre"]:
                raise ValueError("Hay una llave sin nombre en el génesis")
            if not cripto.es_publica_valida(ficha["publica"]):
                raise ValueError(f"La llave pública de {ficha['nombre']} no es válida")
            if ficha["rol"] not in ROLES:
                raise ValueError(f"Rol desconocido: {ficha['rol']}")
            if ficha["publica"] in autorizados:
                raise ValueError("Llave pública repetida en el génesis")
            if ficha["rol"].startswith("sensor_") and not es_concesion(ficha.get("concesion")):
                raise ValueError(f"El sensor {ficha['nombre']} no tiene una concesión válida")
            autorizados[ficha["publica"]] = ficha
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Génesis incompleto: {error}") from None
    return {
        "genesis": genesis,
        "id_red": cripto.sha256_hex(cripto.json_canonico(genesis)),
        "objetivo": (1 << (256 - bits)) - 1,
        "autorizados": autorizados,
        "intervalo_heartbeat": intervalo,
        "max_tx_bloque": maximo,
        "vigencia_tx": vigencia,
        # Sólo las redes de demostración permiten «reiniciar la cadena».
        "modo_demo": genesis.get("modo_demo") is True,
    }


def cargar_contexto(base):
    ruta = Path(base) / "config" / "genesis.json"
    if not ruta.exists():
        raise ValueError(f"Falta {ruta}. Revisa el README (paso «génesis»).")
    return crear_contexto(cargar_json(ruta))


def cargar_red(base):
    """Devuelve {nombre: (host, puerto)} leído de config/red.json."""
    ruta = Path(base) / "config" / "red.json"
    if not ruta.exists():
        raise ValueError(f"Falta {ruta}. Copia config/red.ejemplo.json y pon sus IP.")
    try:
        nodos = cargar_json(ruta)["nodos"]
        red = {}
        for nombre, datos in nodos.items():
            puerto = datos["puerto"]
            if type(puerto) is not int or not 1 <= puerto <= 65535:
                raise ValueError(f"Puerto inválido para {nombre}")
            red[nombre] = (str(datos["host"]), puerto)
        return red
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"config/red.json mal formado: {error}") from None


def nombre_de(contexto, publica):
    """Nombre legible de una llave pública (o sus primeros caracteres)."""
    if not isinstance(publica, str):
        return "?"
    ficha = contexto["autorizados"].get(publica)
    return ficha["nombre"] if ficha else (publica[:10] + "…" if publica else "génesis")
