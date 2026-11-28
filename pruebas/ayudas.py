"""Utilidades compartidas por las pruebas: una red de juguete en memoria."""

import socket
import time

from agua import bloques, cripto, minado
from agua.config import crear_contexto

CONCESION = "CONC-001"
NODOS = ("joseph", "vazquez", "pinto")
SENSORES = ("sensor_valvula", "sensor_caudal", "sensor_sabotaje", "sensor_energia")


def crear_mundo(bits=8, intervalo_heartbeat=30, demo=False):
    """Devuelve (contexto, llaves) con 3 nodos, autoridad, auditor y 4 sensores."""
    llaves = {}
    fichas = []
    for nombre in NODOS:
        llaves[f"nodo-{nombre}"] = cripto.generar_llave()
        fichas.append({"nombre": f"nodo-{nombre}", "rol": "nodo",
                       "publica": cripto.publica_hex(llaves[f"nodo-{nombre}"])})
    for rol in ("autoridad", "auditor"):
        llaves[rol] = cripto.generar_llave()
        fichas.append({"nombre": rol, "rol": rol, "publica": cripto.publica_hex(llaves[rol])})
    for rol in SENSORES:
        llaves[rol] = cripto.generar_llave()
        fichas.append({"nombre": rol, "rol": rol, "publica": cripto.publica_hex(llaves[rol]),
                       "concesion": CONCESION})
    genesis = {"red": "agua-pruebas", "creado": int(time.time()) - 10, "bits_dificultad": bits,
               "intervalo_heartbeat": intervalo_heartbeat, "max_tx_bloque": 50, "vigencia_tx": 3600,
               "autorizados": fichas}
    if demo:
        genesis["modo_demo"] = True
    return crear_contexto(genesis), llaves


class Reloj:
    """Nonces y sellos de tiempo crecientes y predecibles para las pruebas."""

    def __init__(self):
        self.nonce = 0
        self.t = int(time.time()) - 5

    def siguiente(self):
        self.nonce += 1
        return self.nonce


def tx(contexto, llaves, reloj, tipo, datos, rol, t=None):
    return bloques.crear_tx(contexto, tipo, CONCESION, datos, llaves[rol],
                            nonce=reloj.siguiente(), t=reloj.t if t is None else t)


def tx_cuota(contexto, llaves, reloj, m3=1000):
    """AsignarCuota con las dos firmas (Autoridad + Auditor)."""
    propuesta = tx(contexto, llaves, reloj, "AsignarCuota",
                   {"cuota_m3": m3, "periodo": "2026-12"}, "autoridad")
    return bloques.cofirmar_tx(propuesta, llaves["auditor"])


def minar_bloque(contexto, llaves, padre, txs, nodo="nodo-joseph", t=None):
    """Arma, mina y firma un bloque sobre `padre` (sin pasar por un Nodo)."""
    sk = llaves[nodo]
    bloque = {
        "idx": padre["idx"] + 1,
        "t": max(int(time.time()), padre["t"]) if t is None else t,
        "hash_anterior": padre["hash"],
        "raiz_merkle": cripto.raiz_merkle([bloques.id_tx(x) for x in txs]),
        "objetivo": bloques.objetivo_hex(contexto),
        "nonce": 0,
        "minero": cripto.publica_hex(sk),
        "firma": "",
        "txs": txs,
    }
    bloque["nonce"], bloque["hash"] = minado.minar(bloque, contexto["objetivo"], lambda: False)
    bloque["firma"] = cripto.firmar(sk, bytes.fromhex(bloque["hash"]))
    return bloque


def puertos_libres(cuantos):
    """Pide al sistema puertos TCP libres en 127.0.0.1."""
    sockets = []
    for _ in range(cuantos):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        sockets.append(s)
    puertos = [s.getsockname()[1] for s in sockets]
    for s in sockets:
        s.close()
    return puertos


def esperar(condicion, segundos=20, pausa=0.05):
    """Espera a que `condicion()` sea verdadera. Devuelve si se cumplió."""
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return True
        time.sleep(pausa)
    return condicion()
