"""Transacciones y bloques: cómo se crean y cómo se verifican.

Qué responde: ¿esta transacción está bien formada, firmada por quien debe y
con permiso para ese tipo de evento?, ¿este bloque es íntegro?

El bloque es el de blockchain_artesanal.pdf (idx, t, tx, hash_anterior, firma)
más los campos del encabezado de consenso_blockchain.pdf (raíz de Merkle,
objetivo y nonce).
"""

import re
import secrets
import time

from . import cripto
from .config import es_concesion

# Quién puede emitir cada tipo de transacción (capa de «políticas» del curso:
# una firma válida no basta, la llave debe tener permiso para ESE tipo).
PERMISOS = {
    "AsignarCuota": "autoridad",
    "Suspender": "autoridad",
    "Reactivar": "autoridad",
    "AnclarDocumento": "autoridad",
    "ValvulaAbierta": "sensor_valvula",
    "ValvulaCerrada": "sensor_valvula",
    "ConsumoRegistrado": "sensor_caudal",
    "SabotajeDetectado": "sensor_sabotaje",
    "Heartbeat": "sensor_energia",
    "DesconexionSospechosa": "auditor",
}

# Acciones críticas: además de la Autoridad debe firmar el Auditor.
CRITICAS = ("AsignarCuota", "Suspender", "Reactivar")
ROL_COFIRMANTE = "auditor"

CAMPOS_TX = {"red", "tipo", "concesion", "emisor", "nonce", "t", "datos", "firmas"}
CAMPOS_BLOQUE = {"idx", "t", "hash_anterior", "raiz_merkle", "objetivo", "nonce",
                 "minero", "firma", "hash", "txs"}
ENTERO_MAXIMO = 2 ** 53

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_HEX66 = re.compile(r"[0-9a-f]{66}\Z")
_HEX128 = re.compile(r"[0-9a-f]{128}\Z")


def _es_entero(valor, minimo, maximo):
    return type(valor) is int and minimo <= valor <= maximo


def _es_texto(valor, maximo):
    return isinstance(valor, str) and 1 <= len(valor) <= maximo and valor.isprintable()


def _es_hex(valor, patron):
    return isinstance(valor, str) and patron.match(valor) is not None


# ---------------------------------------------------------------- transacciones

def _validar_datos(tipo, datos):
    """Cada tipo de transacción acepta exactamente ciertos datos."""
    if not isinstance(datos, dict):
        raise ValueError("Los datos deben ser un diccionario")
    llaves = set(datos)
    if tipo == "AsignarCuota":
        bien = (llaves == {"cuota_m3", "periodo"}
                and _es_entero(datos["cuota_m3"], 1, 10 ** 9)
                and _es_texto(datos["periodo"], 20))
    elif tipo in ("Suspender", "Reactivar"):
        bien = llaves == {"motivo"} and _es_texto(datos["motivo"], 200)
    elif tipo == "AnclarDocumento":
        bien = (llaves == {"nombre", "sha256"} and _es_texto(datos["nombre"], 120)
                and _es_hex(datos["sha256"], _HEX64))
    elif tipo == "ValvulaAbierta":
        bien = llaves == {"apertura"} and _es_entero(datos["apertura"], 1, 100)
    elif tipo == "ValvulaCerrada":
        bien = llaves == set()
    elif tipo == "ConsumoRegistrado":
        bien = (llaves == {"litros", "lpm"}
                and _es_entero(datos["litros"], 1, 10 ** 12)
                and _es_entero(datos["lpm"], 0, 10 ** 9))
    elif tipo == "SabotajeDetectado":
        bien = llaves == {"causa"} and datos["causa"] in ("carcasa", "magnetico")
    elif tipo == "Heartbeat":
        bien = llaves == {"energia"} and datos["energia"] is True
    elif tipo == "DesconexionSospechosa":
        bien = (llaves == {"ultimo_heartbeat"}
                and _es_entero(datos["ultimo_heartbeat"], 0, ENTERO_MAXIMO))
    else:
        raise ValueError(f"Tipo de transacción desconocido: {tipo}")
    if not bien:
        raise ValueError(f"Datos inválidos para {tipo}")


def validar_forma_tx(tx):
    """Revisa campos y tipos. No revisa firmas."""
    if not isinstance(tx, dict) or set(tx) != CAMPOS_TX:
        raise ValueError("La transacción no tiene los campos esperados")
    if not _es_hex(tx["red"], _HEX64):
        raise ValueError("Identificador de red inválido")
    if not isinstance(tx["tipo"], str) or tx["tipo"] not in PERMISOS:
        raise ValueError("Tipo de transacción desconocido")
    if not es_concesion(tx["concesion"]):
        raise ValueError("Identificador de concesión inválido")
    if not _es_hex(tx["emisor"], _HEX66):
        raise ValueError("Llave del emisor inválida")
    if not _es_entero(tx["nonce"], 0, ENTERO_MAXIMO):
        raise ValueError("Nonce inválido")
    if not _es_entero(tx["t"], 0, ENTERO_MAXIMO):
        raise ValueError("Sello de tiempo inválido")
    _validar_datos(tx["tipo"], tx["datos"])
    firmas = tx["firmas"]
    if not isinstance(firmas, list) or not 1 <= len(firmas) <= 2:
        raise ValueError("Debe haber una o dos firmas")
    for firma in firmas:
        if (not isinstance(firma, dict) or set(firma) != {"firmante", "firma"}
                or not _es_hex(firma["firmante"], _HEX66)
                or not _es_hex(firma["firma"], _HEX128)):
            raise ValueError("Firma mal formada")


def mensaje_tx(tx):
    """Lo que se firma: la transacción completa, legible, sin las firmas.

    Incluye `red` y `nonce`, así que una firma no sirve en otra cadena ni
    puede reutilizarse (seguridad_wallets.pdf: chain_id y nonce de cuenta).
    """
    return cripto.json_canonico({k: v for k, v in tx.items() if k != "firmas"})


def id_tx(tx):
    return cripto.sha256_hex(mensaje_tx(tx))


def nonce_nuevo(anterior=0):
    """Número que el emisor no ha usado antes.

    Reloj en milisegundos más tres dígitos al azar: aunque la misma llave
    firme dos transacciones en el mismo milisegundo (o desde dos procesos),
    no coinciden. Siempre es mayor que `anterior`.
    """
    return max(int(time.time() * 1000) * 1000 + secrets.randbelow(1000), anterior + 1)


def crear_tx(contexto, tipo, concesion, datos, sk, nonce=None, t=None):
    """Arma y firma una transacción con la llave `sk`."""
    tx = {
        "red": contexto["id_red"],
        "tipo": tipo,
        "concesion": concesion,
        "emisor": cripto.publica_hex(sk),
        "nonce": nonce_nuevo() if nonce is None else nonce,
        "t": int(time.time()) if t is None else t,
        "datos": datos,
        "firmas": [],
    }
    tx["firmas"].append({"firmante": tx["emisor"],
                         "firma": cripto.firmar(sk, mensaje_tx(tx))})
    validar_forma_tx(tx)
    return tx


def cofirmar_tx(tx, sk):
    """Devuelve una copia de la transacción con la segunda firma agregada."""
    if len(tx["firmas"]) != 1:
        raise ValueError("La transacción ya tiene dos firmas")
    copia = dict(tx)
    copia["firmas"] = list(tx["firmas"]) + [
        {"firmante": cripto.publica_hex(sk), "firma": cripto.firmar(sk, mensaje_tx(tx))}]
    return copia


def verificar_tx(tx, contexto, permitir_parcial=False):
    """Verificación completa de una transacción aislada.

    Rechaza (ValueError) si: está mal formada, es de otra red, el emisor no
    está autorizado, su rol no permite ese tipo, o alguna firma no es válida.
    Las acciones críticas exigen además la firma de un Auditor.

    Devuelve "completa", o "parcial" si es una acción crítica a la que sólo le
    falta la firma del Auditor (y `permitir_parcial` es True).
    """
    validar_forma_tx(tx)
    if tx["red"] != contexto["id_red"]:
        raise ValueError("La transacción es de otra red")
    ficha = contexto["autorizados"].get(tx["emisor"])
    if ficha is None:
        raise ValueError("Emisor no autorizado (su llave no está en el génesis)")
    if ficha["rol"] != PERMISOS[tx["tipo"]]:
        raise ValueError(f"{ficha['nombre']} (rol {ficha['rol']}) no puede emitir {tx['tipo']}")
    if ficha["rol"].startswith("sensor_") and ficha["concesion"] != tx["concesion"]:
        raise ValueError("El sensor no pertenece a esa concesión")
    mensaje = mensaje_tx(tx)
    firmas = tx["firmas"]
    if firmas[0]["firmante"] != tx["emisor"]:
        raise ValueError("La primera firma debe ser la del emisor")
    if not cripto.verificar_firma(tx["emisor"], mensaje, firmas[0]["firma"]):
        raise ValueError("Firma del emisor inválida (¿transacción alterada?)")
    if tx["tipo"] not in CRITICAS:
        if len(firmas) != 1:
            raise ValueError("Esta transacción lleva una sola firma")
        return "completa"
    if len(firmas) == 1:
        if permitir_parcial:
            return "parcial"
        raise ValueError(f"{tx['tipo']} requiere también la firma del Auditor")
    cofirmante = contexto["autorizados"].get(firmas[1]["firmante"])
    if cofirmante is None or cofirmante["rol"] != ROL_COFIRMANTE:
        raise ValueError("La segunda firma debe ser de un Auditor autorizado")
    if not cripto.verificar_firma(firmas[1]["firmante"], mensaje, firmas[1]["firma"]):
        raise ValueError("Firma del Auditor inválida")
    return "completa"


# ---------------------------------------------------------------- bloques

def hash_bloque(bloque):
    """SHA256(SHA256(encabezado ‖ nonce)): la condición de minado del curso.

    Las transacciones entran al hash a través de la raíz de Merkle.
    """
    return hash_con_nonce(base_encabezado(bloque), bloque["nonce"])


def hash_con_nonce(base, nonce):
    """Única definición del hash de minado; la usan el minero y el verificador."""
    return cripto.doble_sha256_hex(base + str(nonce).encode("ascii"))


def base_encabezado(bloque):
    """Encabezado sin el nonce (lo que no cambia mientras se mina)."""
    encabezado = {
        "idx": bloque["idx"],
        "t": bloque["t"],
        "hash_anterior": bloque["hash_anterior"],
        "raiz_merkle": bloque["raiz_merkle"],
        "objetivo": bloque["objetivo"],
        "minero": bloque["minero"],
    }
    return cripto.json_canonico(encabezado) + b"|"


def objetivo_hex(contexto):
    return f"{contexto['objetivo']:064x}"


def trabajo(bloque):
    """Trabajo esperado para minar el bloque: 2^256 / (objetivo + 1)."""
    return 2 ** 256 // (int(bloque["objetivo"], 16) + 1)


def bloque_genesis(contexto):
    """Bloque 0: igual en todos los nodos. Su raíz ancla el archivo génesis."""
    bloque = {
        "idx": 0,
        "t": contexto["genesis"]["creado"],
        "hash_anterior": "0" * 64,
        "raiz_merkle": contexto["id_red"],
        "objetivo": objetivo_hex(contexto),
        "nonce": 0,
        "minero": "",
        "firma": "",
        "txs": [],
    }
    bloque["hash"] = hash_bloque(bloque)
    return bloque


def encabezado_de(bloque):
    """Copia del bloque sin las transacciones (para reportes)."""
    return {k: v for k, v in bloque.items() if k != "txs"}


def validar_encabezado(bloque, contexto):
    """Revisa hash, prueba de trabajo, minero autorizado y firma del minero."""
    campos = CAMPOS_BLOQUE - {"txs"}
    if not isinstance(bloque, dict) or not campos <= set(bloque):
        raise ValueError("El bloque no tiene los campos esperados")
    if not _es_entero(bloque["idx"], 1, ENTERO_MAXIMO):
        raise ValueError("Número de bloque inválido")
    if not _es_entero(bloque["t"], 0, ENTERO_MAXIMO):
        raise ValueError("Sello de tiempo del bloque inválido")
    if not _es_entero(bloque["nonce"], 0, 2 ** 64):
        raise ValueError("Nonce del bloque inválido")
    for campo in ("hash_anterior", "raiz_merkle", "objetivo", "hash"):
        if not _es_hex(bloque[campo], _HEX64):
            raise ValueError(f"Campo {campo} inválido")
    if not _es_hex(bloque["minero"], _HEX66) or not _es_hex(bloque["firma"], _HEX128):
        raise ValueError("Minero o firma del bloque mal formados")
    if bloque["objetivo"] != objetivo_hex(contexto):
        raise ValueError("El objetivo de dificultad no es el de esta red")
    if bloque["hash"] != hash_bloque(bloque):
        raise ValueError("El hash no corresponde al contenido del bloque")
    if int(bloque["hash"], 16) > contexto["objetivo"]:
        raise ValueError("Prueba de trabajo insuficiente")
    ficha = contexto["autorizados"].get(bloque["minero"])
    if ficha is None or ficha["rol"] != "nodo":
        raise ValueError("El minero no es un nodo autorizado")
    if not cripto.verificar_firma(bloque["minero"], bytes.fromhex(bloque["hash"]),
                                  bloque["firma"]):
        raise ValueError("Firma del minero inválida")


def validar_bloque(bloque, contexto):
    """Integridad de un bloque visto de forma aislada.

    No revisa el enlace con el bloque anterior ni las reglas de la concesión;
    eso lo hace la cadena, que conoce al padre y el estado.
    """
    if not isinstance(bloque, dict) or set(bloque) != CAMPOS_BLOQUE:
        raise ValueError("El bloque no tiene los campos esperados")
    validar_encabezado(bloque, contexto)
    txs = bloque["txs"]
    if not isinstance(txs, list) or not 1 <= len(txs) <= contexto["max_tx_bloque"]:
        raise ValueError("Número de transacciones inválido")
    ids = []
    for tx in txs:
        verificar_tx(tx, contexto)
        ids.append(id_tx(tx))
    if len(set(ids)) != len(ids):
        raise ValueError("Transacción repetida dentro del bloque")
    if bloque["raiz_merkle"] != cripto.raiz_merkle(ids):
        raise ValueError("La raíz de Merkle no corresponde a las transacciones")
