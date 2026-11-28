"""Prueba de trabajo (PoW): buscar un nonce cuyo hash quede bajo el objetivo.

Es el algoritmo MINAR de consenso_blockchain.pdf §2.1: probar nonces hasta
que SHA256(SHA256(encabezado ‖ nonce)) ≤ objetivo, y abandonar si mientras
tanto llega un bloque válido de otro nodo.
"""

import hashlib
import secrets
import time

from . import bloques

INTENTOS_POR_TANDA = 4000


def minar(bloque, objetivo, debe_parar):
    """Devuelve (nonce, hash) o None si `debe_parar()` pidió abandonar.

    El nonce inicial es aleatorio para que dos nodos no recorran los mismos
    valores.
    """
    base = bloques.base_encabezado(bloque)
    nonce = secrets.randbelow(2 ** 32)
    while True:
        for _ in range(INTENTOS_POR_TANDA):
            primer = hashlib.sha256(base + str(nonce).encode("ascii")).digest()
            resultado = hashlib.sha256(primer).hexdigest()
            if int(resultado, 16) <= objetivo:
                return nonce, resultado
            nonce += 1
        if debe_parar():
            return None
        time.sleep(0)       # cede el turno a los hilos de red
