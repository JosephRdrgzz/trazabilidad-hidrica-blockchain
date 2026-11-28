"""Primitivas criptográficas: SHA-256, firma ECDSA (secp256k1) y árbol de Merkle.

Qué responde: ¿este dato es el mismo que se firmó?, ¿lo firmó quien dice?,
¿esta transacción está dentro de este bloque?

Referencias del curso: blockchain_artesanal.pdf (hash y firma),
seguridad_wallets.pdf (ECDSA sobre secp256k1), compromisos.pdf y
aplicaciones_compromiso.pdf (Merkle y sus trampas).
"""

import hashlib
import json

from ecdsa import SECP256k1, BadSignatureError, SigningKey, VerifyingKey
from ecdsa.keys import MalformedPointError
from ecdsa.util import sigdecode_string, sigencode_string_canonize

ORDEN = SECP256k1.order


# ---------------------------------------------------------------- hash

def sha256(datos):
    return hashlib.sha256(datos).digest()


def sha256_hex(datos):
    return hashlib.sha256(datos).hexdigest()


def doble_sha256_hex(datos):
    """SHA256(SHA256(x)), como en la condición de minado del curso."""
    return hashlib.sha256(hashlib.sha256(datos).digest()).hexdigest()


def json_canonico(objeto):
    """Convierte un diccionario a bytes siempre de la misma forma.

    Llaves ordenadas y sin espacios: así dos computadoras distintas obtienen
    exactamente los mismos bytes y, por lo tanto, el mismo hash.
    """
    return json.dumps(objeto, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


# ---------------------------------------------------------------- firmas

def generar_llave():
    """Llave privada nueva (usa el generador seguro del sistema)."""
    return SigningKey.generate(curve=SECP256k1)


def llave_desde_entero(d):
    return SigningKey.from_secret_exponent(d, curve=SECP256k1)


def publica_hex(sk):
    """Llave pública comprimida (33 bytes) en hexadecimal."""
    return sk.get_verifying_key().to_string("compressed").hex()


def es_publica_valida(publica):
    """True si el texto es una llave pública comprimida válida de secp256k1."""
    try:
        VerifyingKey.from_string(bytes.fromhex(publica), curve=SECP256k1)
        return isinstance(publica, str) and len(publica) == 66
    except (MalformedPointError, ValueError, TypeError, AssertionError):
        return False


def firmar(sk, mensaje):
    """Firma ECDSA del SHA-256 del mensaje.

    El número k se deriva de forma determinista (RFC 6979), que es la defensa
    que recomienda el curso contra el reúso de k. La firma se entrega en forma
    «canónica» (s ≤ n/2): en ECDSA (r, s) y (r, n−s) valen ambas, y así cada
    mensaje tiene una sola firma aceptable (sin maleabilidad).
    """
    firma = sk.sign_deterministic(mensaje, hashfunc=hashlib.sha256,
                                  sigencode=sigencode_string_canonize)
    return firma.hex()


def verificar_firma(publica, mensaje, firma):
    """True sólo si la firma es válida. Nunca lanza excepción."""
    try:
        vk = VerifyingKey.from_string(bytes.fromhex(publica), curve=SECP256k1)
        firma = bytes.fromhex(firma)
        _r, s = sigdecode_string(firma, ORDEN)
        if s > ORDEN // 2:
            return False                # forma no canónica: se rechaza
        return vk.verify(firma, mensaje, hashfunc=hashlib.sha256,
                         sigdecode=sigdecode_string)
    except (BadSignatureError, MalformedPointError, ValueError, TypeError,
            AssertionError):
        return False


# ---------------------------------------------------------------- Merkle
# Precauciones que señala el curso:
#  - prefijo 0x00 para hojas y 0x01 para nodos internos (evita confundir una
#    hoja con un nodo: ataque de segunda preimagen);
#  - si un nivel tiene un número impar de nodos, el último SUBE tal cual, no
#    se duplica (duplicarlo permite dos listas distintas con la misma raíz).

def _hoja(id_hex):
    return sha256(b"\x00" + bytes.fromhex(id_hex))


def _nodo(izquierdo, derecho):
    return sha256(b"\x01" + izquierdo + derecho)


def _subir_nivel(nivel):
    siguiente = []
    for i in range(0, len(nivel) - 1, 2):
        siguiente.append(_nodo(nivel[i], nivel[i + 1]))
    if len(nivel) % 2 == 1:
        siguiente.append(nivel[-1])
    return siguiente


def raiz_merkle(ids):
    """Raíz de Merkle de una lista de identificadores (hex de 32 bytes)."""
    if not ids:
        return sha256_hex(b"")
    nivel = [_hoja(i) for i in ids]
    while len(nivel) > 1:
        nivel = _subir_nivel(nivel)
    return nivel[0].hex()


def prueba_merkle(ids, posicion):
    """Camino de hashes hermanos desde la hoja `posicion` hasta la raíz.

    Cada paso es [lado, hash]: lado "I" si el hermano va a la izquierda,
    "D" si va a la derecha.
    """
    if not 0 <= posicion < len(ids):
        raise ValueError("Posición fuera de la lista")
    nivel = [_hoja(i) for i in ids]
    camino = []
    while len(nivel) > 1:
        es_ultimo_sin_pareja = len(nivel) % 2 == 1 and posicion == len(nivel) - 1
        if not es_ultimo_sin_pareja:
            if posicion % 2 == 0:
                camino.append(["D", nivel[posicion + 1].hex()])
            else:
                camino.append(["I", nivel[posicion - 1].hex()])
        posicion //= 2
        nivel = _subir_nivel(nivel)
    return camino


def verificar_prueba_merkle(id_hex, camino, raiz):
    """True si la hoja, subiendo por el camino, llega a la raíz dada."""
    try:
        actual = _hoja(id_hex)
        for lado, hermano in camino:
            hermano = bytes.fromhex(hermano)
            if lado == "I":
                actual = _nodo(hermano, actual)
            elif lado == "D":
                actual = _nodo(actual, hermano)
            else:
                return False
        return actual.hex() == raiz
    except (ValueError, TypeError):
        return False
