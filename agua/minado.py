"""Prueba de trabajo (PoW): buscar un nonce cuyo hash quede bajo el objetivo.

Es el algoritmo MINAR de consenso_blockchain.pdf §2.1: probar nonces hasta
que SHA256(SHA256(encabezado ‖ nonce)) ≤ objetivo, y abandonar si mientras
tanto llega un bloque válido de otro nodo.
"""

import math
import secrets
import time

from . import bloques

INTENTOS_POR_TANDA = 4000


def medir_hashes_por_segundo(segundos=0.6):
    """Cuántos intentos de minado por segundo hace ESTA computadora (un proceso)."""
    base = b"calibracion|" * 12
    intentos = 0
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < segundos:
        for nonce in range(2000):
            int(bloques.hash_con_nonce(base, nonce), 16)
        intentos += 2000
    return intentos / (time.perf_counter() - inicio)


def bits_recomendados(hashes_por_segundo, mineros=3, segundos_por_bloque=4):
    """Dificultad para que, entre todos los mineros, salga un bloque cada pocos segundos.

    Con `bits` de dificultad hacen falta en promedio 2^bits intentos
    (consenso_blockchain.pdf: E[intentos] = 1/θ). Se despeja:
        2^bits ≈ hashes/s × mineros × segundos por bloque.
    """
    intentos = max(2.0, hashes_por_segundo * mineros * segundos_por_bloque)
    return max(12, min(30, round(math.log2(intentos))))


def minar(bloque, objetivo, debe_parar):
    """Devuelve (nonce, hash) o None si `debe_parar()` pidió abandonar.

    El nonce inicial es aleatorio para que dos nodos no recorran los mismos
    valores.
    """
    base = bloques.base_encabezado(bloque)
    nonce = secrets.randbelow(2 ** 32)
    while True:
        for _ in range(INTENTOS_POR_TANDA):
            resultado = bloques.hash_con_nonce(base, nonce)
            if int(resultado, 16) <= objetivo:
                return nonce, resultado
            nonce += 1
        if debe_parar():
            return None
        time.sleep(0)       # cede el turno a los hilos de red
